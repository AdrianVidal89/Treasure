"""Fondos: el ecosistema de cuentas del hogar.

Un fondo se define una vez y se toca poco, así que vive en Gestión, junto a
Ingresos y Gastos, y no dentro de Distribución. Aquí se define QUÉ fondos hay y
QUÉ gastos cubre cada uno; Distribución se ocupa de CÓMO se reparte el dinero
entre ellos cada mes.

La asignación de gastos se hace siempre desde el fondo ("este fondo cubre estos
gastos"), que es la dirección que eligió el usuario: un gasto lo paga un fondo,
y es el fondo el que se mira para saber si le llega.
"""

import datetime
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.shortcuts import render, redirect, get_object_or_404

from .models import FondoFamiliar, PartidaGasto, Inversion, PRODUCTO_CHOICES
from .colores import color_valido


def _get_hogar_o_redirect(request):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        messages.error(request, "Necesitas pertenecer a un hogar.")
        return None, None
    return profile, profile.hogar


def _propietario_de_post(request, hogar):
    """Devuelve el User propietario indicado en el POST, validando que sea
    miembro del hogar. Vacío = fondo compartido (None)."""
    pid = (request.POST.get('propietario_id') or '').strip()
    if not pid:
        return None
    return next(
        (m.user for m in hogar.miembros.select_related('user').all() if str(m.user_id) == pid),
        None,
    )


def producto_valido(valor):
    """El producto del formulario, o cuenta corriente si no es ninguno."""
    return valor if valor in {p for _, grupo in PRODUCTO_CHOICES for p, _ in grupo} else 'cuenta'


# Qué detalles tiene cada producto. El formulario solo enseña los suyos y al
# guardar se vacían los demás: un depósito no se queda con la comisión de la
# cartera que fue antes.
DETALLES = {
    'interes': ('remunerada', 'deposito'),
    'vencimiento': ('deposito',),
    'comision': ('cartera_gestionada', 'gestion_activa', 'indexado', 'etf', 'cuenta_activos', 'otra_inversion'),
    'riesgo': ('cartera_gestionada', 'gestion_activa', 'indexado', 'etf', 'otra_inversion'),
    'isin': ('gestion_activa', 'indexado', 'etf', 'acciones', 'otra_inversion'),
    # En el orden del desplegable: todas las inversiones, y ninguna cuenta.
    'disponible': tuple(p for p, _ in PRODUCTO_CHOICES[1][1]),
}


def _detalles_de_post(request, producto):
    """Los detalles del producto. ValueError, con el aviso, si alguno no vale."""
    datos = {}
    for campo, productos in DETALLES.items():
        crudo = (request.POST.get(campo) or '').strip() if producto in productos else ''
        if campo == 'disponible':
            datos[campo] = bool(crudo)
        elif campo == 'isin':
            datos[campo] = crudo.upper()[:20]
        elif not crudo:
            datos[campo] = None
        elif campo == 'vencimiento':
            try:
                datos[campo] = datetime.date.fromisoformat(crudo)
            except ValueError:
                raise ValueError('La fecha de vencimiento no es válida.')
        elif campo == 'riesgo':
            if crudo not in set('1234567'):
                raise ValueError('El riesgo va de 1 a 7.')
            datos[campo] = int(crudo)
        else:
            try:
                numero = Decimal(crudo.replace(',', '.'))
            except ArithmeticError:
                numero = Decimal('NaN')
            if not numero.is_finite() or not 0 <= numero <= 100:
                raise ValueError('Los porcentajes tienen que estar entre 0 y 100.')
            datos[campo] = numero
    datos['notas'] = (request.POST.get('notas') or '').strip()[:300]
    return datos


def _gastos_con_cuenta(hogar, fondos):
    """Los gastos del presupuesto con la cuenta que paga cada uno, con el mismo
    criterio que el motor de distribución: `paga_id` es esa cuenta (o None) y
    `automatico` dice que va ahí por ser de su dueño, no porque se asignara."""
    nomina = {}
    for f in fondos:
        if f.recibe_nomina and f.propietario_id and f.tipo_fondo == 'comun':
            nomina.setdefault(f.propietario_id, f.id)
    for f in fondos:
        if f.tipo_fondo != 'inversion':
            for u in f.cobran.all():
                nomina.setdefault(u.id, f.id)
    activos = {f.id for f in fondos}
    gastos = list(
        PartidaGasto.objects.filter(hogar=hogar, activo=True)
        .exclude(periodicidad='puntual')
        .select_related('categoria', 'fondo_asignado', 'responsable')
        .order_by('categoria__nombre', 'nombre')
    )
    for g in gastos:
        g.paga_id = g.fondo_asignado_id if g.fondo_asignado_id in activos else None
        g.automatico = False
        if not g.paga_id and g.responsable_id in nomina:
            g.paga_id = nomina[g.responsable_id]
            g.automatico = True
    return gastos


@login_required
def listar_fondos(request):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    fondos = list(
        FondoFamiliar.objects.filter(hogar=hogar, activo=True)
        .select_related('propietario')
        .order_by('orden', 'nombre')
    )

    # Todos los gastos y la cuenta que los paga. Los personales los paga la
    # cuenta en la que cobra su dueño, salvo que se hayan asignado a otra.
    gastos = _gastos_con_cuenta(hogar, fondos)
    gastos_por_fondo = {}
    for g in gastos:
        if g.paga_id:
            gastos_por_fondo.setdefault(g.paga_id, []).append(g)

    # Lo que tiene cada fondo: el último saldo apuntado en Evolución (o el
    # valor automático de su depósito). Es la pregunta de esta pantalla:
    # dónde vive el dinero y cuánto hay en cada sitio.
    import datetime as _dt
    from .views_evolucion import celdas_del_mes
    from .saldo_previsto import _ultimo_mes_con_saldos, MESES as _MESES
    _hoy = _dt.date.today()
    _mes_saldos = _ultimo_mes_con_saldos(hogar, _hoy.year + (_hoy.month == 12), (_hoy.month % 12) + 1)
    saldo_de = {}
    if _mes_saldos:
        celdas, _, liquidez_fondos, patrimonio_fondos = celdas_del_mes(hogar, *_mes_saldos, fondos=fondos)
        saldo_de = {c['fondo'].id: c for c in celdas}
    else:
        liquidez_fondos = patrimonio_fondos = None
    fondos_data = []
    for f in fondos:
        cubiertos = gastos_por_fondo.get(f.id, [])
        celda = saldo_de.get(f.id) or {}
        fondos_data.append({
            'saldo': celda.get('saldo_valor'),
            'saldo_viejo': celda.get('arrastrado_de', ''),
            'fondo': f,
            'invertido': f.tipo_fondo == 'inversion',
            'cobran': ' y '.join(u.first_name or u.username for u in f.cobran.all()),
            'gastos': cubiertos,
            'total_gastos': sum((g.importe_mensual for g in cubiertos), Decimal('0')),
        })

    # Primero donde cobra cada uno, luego las cuentas que pagan gastos y al
    # final las que solo guardan dinero. Dentro de cada grupo, el orden de siempre.
    fondos_data.sort(key=lambda x: (x['invertido'], not (x['fondo'].recibe_nomina or x['cobran']), not x['gastos']))

    sin_asignar = [g for g in gastos if not g.paga_id and not g.responsable_id]
    # Los personales de quien no tiene marcada la cuenta donde cobra: salen de
    # su dinero, así que no son un agujero, pero conviene saber de qué cuenta.
    personales_sin_cuenta = [g for g in gastos if not g.paga_id and g.responsable_id]

    # Depósitos: capital con valor automático. No son fondos, pero forman parte
    # del ecosistema y se vinculan a uno para recibir reparto.
    depositos_data = []
    depositos_total = Decimal('0')
    for dep in (Inversion.objects
                .filter(usuario__userprofile__hogar=hogar, tipo='DEPOSITO')
                .select_related('fondo')
                .prefetch_related('movimientos')
                .order_by('nombre')):
        estado = dep.deposito_estado()
        depositos_data.append({'obj': dep, **estado})
        depositos_total += estado['valor']

    return render(request, 'finanzas/fondos/listar.html', {
        'hogar': hogar,
        'fondos_data': fondos_data,
        'gastos': gastos,
        'personales_sin_cuenta': personales_sin_cuenta,
        'cuentas_de_pago': [f for f in fondos if f.puede_pagar],
        'productos': PRODUCTO_CHOICES,
        'detalles_producto': DETALLES,
        'gastos_sin_asignar': sin_asignar,
        'total_sin_asignar': sum((g.importe_mensual for g in sin_asignar), Decimal('0')),
        'miembros': hogar.miembros.select_related('user').all(),
        'depositos_data': depositos_data,
        'depositos_total': depositos_total,
        'hay_invertido_disponible': any(f.es_liquido and f.tipo_fondo == 'inversion' for f in fondos),
        'saldos_mes': (_MESES[_mes_saldos[1]] + ' ' + str(_mes_saldos[0])) if _mes_saldos else '',
        'liquidez_fondos': liquidez_fondos,
        'invertido_fondos': patrimonio_fondos - liquidez_fondos if liquidez_fondos is not None else None,
    })


@login_required
def crear_fondo(request):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        producto = producto_valido(request.POST.get('producto'))
        try:
            detalles = _detalles_de_post(request, producto)
        except ValueError as e:
            messages.error(request, str(e))
            return redirect('finanzas:listar_fondos')
        color = color_valido(request.POST.get('color'))
        cuenta = request.POST.get('cuenta_asociada', '').strip()
        propietario = _propietario_de_post(request, hogar)

        if not nombre:
            messages.error(request, "El nombre es obligatorio.")
        else:
            max_orden = FondoFamiliar.objects.filter(hogar=hogar).count()
            FondoFamiliar.objects.get_or_create(
                hogar=hogar, nombre=nombre,
                defaults={
                    'producto': producto,
                    **detalles,
                    'color': color,
                    'cuenta_asociada': cuenta,
                    'propietario': propietario,
                    'orden': max_orden,
                }
            )
            messages.success(request, f"Fondo '{nombre}' creado.")

    return redirect('finanzas:listar_fondos')


@login_required
def editar_fondo(request, fondo_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    fondo = get_object_or_404(FondoFamiliar, id=fondo_id, hogar=hogar)

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        producto = producto_valido(request.POST.get('producto'))
        try:
            detalles = _detalles_de_post(request, producto)
        except ValueError as e:
            messages.error(request, str(e))
            return redirect('finanzas:listar_fondos')
        color = color_valido(request.POST.get('color'))
        cuenta = request.POST.get('cuenta_asociada', '').strip()

        if not nombre:
            messages.error(request, "El nombre es obligatorio.")
        else:
            fondo.nombre = nombre
            fondo.producto = producto
            for campo, valor in detalles.items():
                setattr(fondo, campo, valor)
            fondo.color = color
            fondo.cuenta_asociada = cuenta
            anterior = fondo.propietario_id
            fondo.propietario = _propietario_de_post(request, hogar)
            if not fondo.puede_pagar or fondo.propietario_id != anterior:
                # Deja de ser la cuenta donde cobraba quien la tenía.
                fondo.recibe_nomina = False
            fondo.save()
            messages.success(request, f"Fondo '{nombre}' actualizado.")

    return redirect('finanzas:listar_fondos')


@login_required
@require_POST
def eliminar_fondo(request, fondo_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    fondo = get_object_or_404(FondoFamiliar, id=fondo_id, hogar=hogar)
    nombre = fondo.nombre
    fondo.delete()
    messages.success(request, f"Fondo '{nombre}' eliminado.")
    return redirect('finanzas:listar_fondos')


def _congelar_cerrados(hogar):
    """`update()` no dispara las señales que guardan la foto de los meses
    cerrados antes de un cambio: se hace aquí a mano."""
    from .signals import _congelar_antes_de_cambiar
    _congelar_antes_de_cambiar(hogar)


@login_required
@require_POST
def asignar_gasto_a_fondo(request, partida_id):
    """Un gasto suelto a su cuenta, desde la lista de los que faltan."""
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    partida = get_object_or_404(PartidaGasto, id=partida_id, hogar=hogar)
    fondo_id = request.POST.get('fondo_id') or ''
    if fondo_id.isdigit():
        fondo = get_object_or_404(FondoFamiliar, id=fondo_id, hogar=hogar, activo=True)
        partida.fondo_asignado = fondo
        partida.save(update_fields=['fondo_asignado'])
        messages.success(request, f"'{partida.nombre}' lo paga ahora '{fondo.nombre}'.")
    return redirect('finanzas:listar_fondos')


@login_required
def asignar_gastos_fondo(request, fondo_id):
    """Qué gastos del hogar cubre este fondo. La lista que llega es la
    definitiva: lo que no venga marcado se desasigna."""
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    fondo = get_object_or_404(FondoFamiliar, id=fondo_id, hogar=hogar)

    if request.method == 'POST':
        ids_seleccionados = [
            int(x) for x in request.POST.getlist('partida_ids') if x.isdigit()
        ]

        _congelar_cerrados(hogar)
        PartidaGasto.objects.filter(
            hogar=hogar, fondo_asignado=fondo, activo=True
        ).exclude(periodicidad='puntual').exclude(id__in=ids_seleccionados).update(fondo_asignado=None)

        if ids_seleccionados:
            PartidaGasto.objects.filter(
                id__in=ids_seleccionados, hogar=hogar, activo=True
            ).update(fondo_asignado=fondo)

        messages.success(request, f"Gastos que cubre '{fondo.nombre}' actualizados.")

    return redirect('finanzas:listar_fondos')


@login_required
@require_POST
def desasignar_gasto_fondo(request, partida_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    partida = get_object_or_404(PartidaGasto, id=partida_id, hogar=hogar)
    partida.fondo_asignado = None
    partida.save(update_fields=['fondo_asignado'])
    messages.success(request, f"'{partida.nombre}' ya no lo cubre ningún fondo.")
    return redirect('finanzas:listar_fondos')
