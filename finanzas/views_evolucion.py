import datetime
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db import models
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404

from .ahorro import sale_de_liquidez
from .models import FondoFamiliar, SaldoRealFondo, IngresoRealMes, PRODUCTO_CHOICES
from .colores import color_valido
from .views_fondos import producto_valido

MESES_NOMBRES = [
    '', 'Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun',
    'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic',
]


def _get_hogar(request):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        return None, None
    return profile, profile.hogar


class DatosSaldos:
    """Los saldos apuntados y los depósitos del hogar, leídos UNA vez.

    Evolución valora el mismo hogar en doce meses distintos, y las mismas
    filas sirven para los doce: se leen aquí y se reparten. Igual que
    `DatosReparto`, es la foto de una petición y no se guarda."""

    def __init__(self, hogar):
        from .models import Inversion
        self.saldos = list(
            SaldoRealFondo.objects.filter(fondo__hogar=hogar).select_related('fondo')
        )
        self.depositos = list(
            Inversion.objects
            .filter(usuario__userprofile__hogar=hogar, tipo='DEPOSITO')
            .prefetch_related('movimientos')
        )

    def ultimo_mes_con_saldos(self, año, mes):
        """El último (año, mes) hasta `año/mes` INCLUIDO con algún saldo."""
        return max(
            ((s.año, s.mes) for s in self.saldos if (s.año, s.mes) <= (año, mes)),
            default=None,
        )


def valor_depositos_hogar(hogar, hasta, solo_sin_fondo=False, datos=None):
    """Suma del valor de los depósitos del hogar a la fecha `hasta`. Un depósito
    es dinero disponible: cuenta como LIQUIDEZ, y su valor se calcula solo (sin
    que el usuario registre su saldo mes a mes).

    `solo_sin_fondo`: excluye los depósitos vinculados a un fondo, cuyo valor ya
    entra a través del saldo de ese fondo (evita contarlos dos veces)."""
    if datos is not None:
        depositos = datos.depositos
    else:
        from .models import Inversion
        depositos = (
            Inversion.objects
            .filter(usuario__userprofile__hogar=hogar, tipo='DEPOSITO')
            .prefetch_related('movimientos')
        )
    return sum((
        inv.deposito_estado(hasta=hasta)['valor'] for inv in depositos
        if not (solo_sin_fondo and inv.fondo_id)
    ), Decimal('0'))


def saldos_del_mes(hogar, año, mes, datos=None):
    """Los saldos con los que se valora un mes: los registrados y, para cada
    fondo activo que ese mes no tiene, el último que se registró antes.

    Un hueco no es un cero. Si en septiembre apuntas todas las cuentas menos la
    de la provisión, esa cuenta no se ha quedado vacía: simplemente no la has
    mirado. Contarla como 0 € restaba su saldo entero del ahorro del mes —y lo
    devolvía, inflado, el mes en el que volvías a apuntarla—. Se arrastra el
    último saldo conocido, y la pantalla lo marca para que se vea que es un
    dato viejo. Una cuenta que de verdad se ha vaciado se apunta a 0.

    Solo se arrastra en un mes que ya tiene algún saldo: un mes sin ninguno
    sigue siendo un mes sin datos, no una copia del anterior.

    Los arrastrados son `SaldoRealFondo` sin guardar con `arrastrado_de =
    (año, mes)` del saldo del que vienen.
    """
    if datos is not None:
        todos = [s for s in datos.saldos if (s.año, s.mes) <= (año, mes)]
    else:
        todos = list(
            SaldoRealFondo.objects
            .filter(fondo__hogar=hogar)
            .filter(models.Q(año__lt=año) | models.Q(año=año, mes__lte=mes))
            .select_related('fondo')
        )
    propios = [s for s in todos if s.año == año and s.mes == mes]
    if not propios:
        return []
    con_saldo = {s.fondo_id for s in propios}
    ultimo = {}
    for s in todos:
        if s.fondo_id in con_saldo or not s.fondo.activo:
            continue
        previo = ultimo.get(s.fondo_id)
        if previo is None or (s.año, s.mes) > (previo.año, previo.mes):
            ultimo[s.fondo_id] = s
    arrastrados = []
    for s in ultimo.values():
        copia = SaldoRealFondo(fondo=s.fondo, año=año, mes=mes, saldo=s.saldo, nota=s.nota)
        copia.arrastrado_de = (s.año, s.mes)
        arrastrados.append(copia)
    return propios + arrastrados


def _fecha_corte_mes(año, mes):
    """Fecha a la que valorar un mes: su último día, pero nunca en el futuro.
    Evolución registra lo REAL, así que el mes en curso se valora a día de hoy
    (si no, el depósito mostraría interés proyectado por encima del saldo real
    que has indicado)."""
    import calendar
    fin = datetime.date(año, mes, calendar.monthrange(año, mes)[1])
    hoy = datetime.date.today()
    return min(fin, hoy)


def _saldos_liquidez_patrimonio(saldos_qs, hogar=None, fecha_depositos=None,
                                incluir_mercado=True, datos=None):
    """
    Devuelve (liquidez, patrimonio).
    - Liquidez : cuentas (saldos manuales) + depósitos + inversiones marcadas
      como disponibles (`FondoFamiliar.es_liquido`).
    - Patrimonio: liquidez + fondos inversion.
        · Saldo manual registrado tiene prioridad.
        · Si `incluir_mercado` y no hay saldo manual → valor_cartera (precio mercado real).
        · Si `fecha_depositos`, se suma el valor de los depósitos a esa fecha.
          Un depósito vinculado a un fondo aporta su valor a través del saldo de
          ese fondo, así que aquí solo se suman los que no tienen fondo.
    """
    liquidez = Decimal('0')
    patrimonio = Decimal('0')
    inversion_con_saldo = set()
    fondos_con_deposito = set()

    if hogar and fecha_depositos is not None:
        if datos is not None:
            fondos_con_deposito = {d.fondo_id for d in datos.depositos if d.fondo_id}
        else:
            from .models import Inversion
            fondos_con_deposito = set(
                Inversion.objects
                .filter(usuario__userprofile__hogar=hogar, tipo='DEPOSITO', fondo__isnull=False)
                .values_list('fondo_id', flat=True)
            )

    for s in saldos_qs:
        # Si el fondo lo alimenta un depósito, su valor real lo aporta el
        # depósito (abajo): ignoramos el saldo manual para no duplicar.
        if s.fondo_id in fondos_con_deposito:
            continue
        patrimonio += s.saldo
        if s.fondo.es_liquido:
            liquidez += s.saldo
        if s.fondo.tipo_fondo == 'inversion':
            inversion_con_saldo.add(s.fondo_id)

    if hogar and incluir_mercado:
        for f in FondoFamiliar.objects.filter(
            hogar=hogar, tipo_fondo='inversion', activo=True
        ).exclude(id__in=inversion_con_saldo).exclude(id__in=fondos_con_deposito):
            valor = f.valor_cartera
            if valor:
                patrimonio += Decimal(str(valor))
                if f.es_liquido:
                    liquidez += Decimal(str(valor))

    # Depósitos: dinero disponible → suman en LIQUIDEZ (y por tanto en patrimonio).
    if hogar and fecha_depositos is not None:
        total_dep = valor_depositos_hogar(hogar, fecha_depositos, datos=datos)
        liquidez += total_dep
        patrimonio += total_dep

    return liquidez, patrimonio

def _delta_esperado_mes(d):
    """Incremento esperado de liquidez y patrimonio en un mes, a partir del
    presupuesto (motor de distribución):

      ahorrado = ingresos del mes − TODOS los gastos del mes (fijos, variables,
                 anuales/prorrateados...). Es cuánto NO se gasta ese mes.

      · Patrimonio crece por todo lo ahorrado: lo que va a inversión sigue
        siendo patrimonio, solo cambia de forma.
      · Liquidez crece por lo ahorrado que se queda líquido, es decir
        ahorrado − lo que sale hacia inversiones que no cuentan como disponibles.
    """
    ahorrado = d['ingreso_base_hogar'] - d['total_gastos_all']
    delta_patrimonio = ahorrado
    delta_liquidez = ahorrado - sale_de_liquidez(d)
    return delta_liquidez, delta_patrimonio


def _depositos_del_hogar(hogar, datos=None):
    """Depósitos del hogar, separados en los que alimentan un fondo y los
    sueltos.

    Su valor se calcula solo (no se introduce a mano) y es dinero disponible →
    cuenta como LIQUIDEZ. Si el depósito está vinculado a un fondo, su valor
    RELLENA el saldo de ese fondo (así hereda sus reglas/transferencias en
    Distribución y no se cuenta dos veces); si no lo está, aparece como tarjeta
    propia."""
    depositos = (datos or DatosSaldos(hogar)).depositos
    por_fondo, sueltos = {}, []
    for dep in depositos:
        if dep.fondo_id:
            por_fondo.setdefault(dep.fondo_id, []).append(dep)
        else:
            sueltos.append(dep)
    return por_fondo, sueltos


def celdas_del_mes(hogar, año, mes, fondos=None, depositos=None, saldos=None):
    """El valor de cada fondo y depósito en un mes, y la liquidez y el
    patrimonio que suman. Es la tarjeta del mes de Evolución, y el cuadre con
    los extractos la usa tal cual para no tener una segunda versión de la cifra.

    Devuelve (celdas_fondos, celdas_depositos, liquidez, patrimonio)."""
    if fondos is None:
        fondos = list(FondoFamiliar.objects.filter(hogar=hogar, activo=True).order_by('orden', 'nombre'))
    depositos_por_fondo, depositos_sueltos = depositos or _depositos_del_hogar(hogar)
    if saldos is None:
        saldos = saldos_del_mes(hogar, año, mes)
    saldos_map = {s.fondo_id: s for s in saldos}

    mes_fin = _fecha_corte_mes(año, mes)
    celdas_fondos = []
    liquidez_mes = Decimal('0')
    patrimonio_mes = Decimal('0')
    for f in fondos:
        sr = saldos_map.get(f.id)
        deps_fondo = depositos_por_fondo.get(f.id) or []
        if deps_fondo:
            # El valor lo aportan los depósitos vinculados (automático).
            valor = sum((d.deposito_estado(hasta=mes_fin)['valor'] for d in deps_fondo), Decimal('0'))
            celdas_fondos.append({
                'fondo': f,
                'saldo_real': sr,
                'saldo_valor': valor if valor > 0 else None,
                'auto_deposito': True,
                'depositos': deps_fondo,
            })
        else:
            valor = sr.saldo if sr else None
            arrastrado_de = getattr(sr, 'arrastrado_de', None)
            celdas_fondos.append({
                'fondo': f,
                # El arrastrado no está registrado: al editar la celda se
                # parte de vacío, no de un saldo que no existe.
                'saldo_real': None if arrastrado_de else sr,
                'saldo_valor': valor,
                'auto_deposito': False,
                'arrastrado': bool(arrastrado_de),
                'arrastrado_de': (
                    f'{MESES_NOMBRES[arrastrado_de[1]].lower()}'
                    + ('' if arrastrado_de[0] == año else f' {arrastrado_de[0]}')
                ) if arrastrado_de else '',
            })
        if valor:
            if f.es_liquido:
                liquidez_mes += valor
            patrimonio_mes += valor

    # Depósitos sin fondo vinculado: tarjeta propia, cuentan como liquidez.
    celdas_depositos = []
    for dep in depositos_sueltos:
        estado = dep.deposito_estado(hasta=mes_fin)
        valor_dep = estado['valor']
        celdas_depositos.append({
            'deposito': dep,
            'valor': valor_dep if valor_dep > 0 else None,
            'interes': estado['interes'],
        })
        liquidez_mes += valor_dep
        patrimonio_mes += valor_dep

    return celdas_fondos, celdas_depositos, liquidez_mes, patrimonio_mes


def ingresos_por_miembro(flujos, ts, hoy=None):
    """Ingreso neto REAL de cada miembro en los meses `ts` (numerados como en
    `evolucion.py`), para el gráfico pequeño de ingresos por persona.

    Solo cuenta lo que ya ha pasado: los meses futuros saldrían del
    presupuesto y el total sería una previsión, no lo ingresado. Se dejan como
    hueco para que las barras sigan alineadas con su mes.

    En los meses cerrados manda la foto del cierre (`cierres.py`), que guarda
    lo que ingresó cada uno: es exactamente lo que enseña Distribución para
    ese mes, con lo declarado tal cual. Solo si un mes no tuviera esa foto se
    cuadra con el total registrado, y aun así sin tocar lo declarado."""
    from finanzas.templatetags.custom_filters import color_usuario
    from .cierres import mes_cerrado, _cuadrar_ingresos
    from .evolucion import corto, de_t, t_de

    hoy = hoy or datetime.date.today()
    pasados = [t for t in ts if t <= t_de(hoy.year, hoy.month)]
    por_uid = {}
    for t in pasados:
        flujo = flujos.get(t, {})
        datos = flujo.get('datos_miembros', [])
        suma = sum((dm['ingreso_base'] or Decimal('0') for dm in datos), Decimal('0'))
        registrado = flujo.get('ingreso_base_hogar')
        if (mes_cerrado(*de_t(t), hoy) and not flujo.get('detalle_congelado')
                and registrado is not None and suma > 0 and registrado != suma):
            datos = [dict(dm) for dm in datos]
            _cuadrar_ingresos({'datos_miembros': datos}, registrado)
        for dm in datos:
            user = dm['miembro'].user
            fila = por_uid.setdefault(user.id, {
                'nombre': user.first_name or user.username,
                'color': color_usuario(user.id),
                'meses': dict.fromkeys(ts),
            })
            fila['meses'][t] = dm['ingreso_base'] or Decimal('0')

    filas = list(por_uid.values())
    if not filas:
        return {'miembros': [], 'total': Decimal('0'), 'num_meses': 0}
    maximo = max((v for f in filas for v in f['meses'].values() if v is not None), default=Decimal('0'))
    for f in filas:
        f['total'] = sum((v for v in f['meses'].values() if v is not None), Decimal('0'))
        f['media'] = f['total'] / len(pasados)
    total = sum((f['total'] for f in filas), Decimal('0'))
    for f in filas:
        f['pct'] = round(float(f['total'] / total * 100)) if total else 0
        f['barras'] = [
            {'mes': corto(t), 'valor': v, 'futuro': v is None,
             'alto': round(float(v / maximo * 100), 1) if v and maximo else 0}
            for t, v in f['meses'].items()
        ]
    filas.sort(key=lambda f: -f['total'])
    return {
        'miembros': filas, 'total': total, 'num_meses': len(pasados),
        'desde': corto(pasados[0]), 'hasta': corto(pasados[-1]),
    }


@login_required
def vista_evolucion(request):
    from . import evolucion

    profile, hogar = _get_hogar(request)
    if not hogar:
        messages.error(request, "Necesitas pertenecer a un hogar.")
        return redirect('dashboard')

    ventana = evolucion.Ventana.de_peticion(request.GET.get('año'))
    lectura = evolucion.leer(hogar, ventana)
    meses = evolucion.meses(hogar, lectura)
    prevision = evolucion.prever(hogar, lectura)
    return render(request, 'finanzas/evolucion/vista.html', {
        'productos': PRODUCTO_CHOICES,
        'hogar': hogar,
        'profile': profile,
        'ventana': ventana,
        'metricas': lectura['metricas'],
        'saldos_de': evolucion.corto(lectura['saldos_de']) if lectura['saldos_de'] else '',
        'grafico': evolucion.grafico(lectura, prevision),
        'prevision': prevision,
        'analisis': lectura['analisis'],
        'meses': meses,
        'por_apuntar': next((m for m in meses if m['en_curso'] and m['sin_datos']), None),
        'años': evolucion.años_con_datos(lectura['datos']),
        'ingresos_miembros': ingresos_por_miembro(lectura['flujos'], ventana.ts[1:]),
        'aqui': request.get_full_path(),
    })


@login_required
def registrar_saldo_fondo(request):
    profile, hogar = _get_hogar(request)
    if not hogar:
        return redirect('dashboard')

    es_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if request.method == 'POST':
        try:
            fondo_id = int(request.POST.get('fondo_id', 0))
            mes = int(request.POST.get('mes', 0))
            año = int(request.POST.get('año', 0))
            saldo_raw = request.POST.get('saldo', '').strip()
        except (ValueError, TypeError):
            if es_ajax:
                return JsonResponse({'ok': False, 'error': 'Datos inválidos.'}, status=400)
            messages.error(request, "Datos inválidos.")
            return redirect('finanzas:vista_evolucion')

        fondo = get_object_or_404(FondoFamiliar, id=fondo_id, hogar=hogar)

        if not saldo_raw:
            SaldoRealFondo.objects.filter(fondo=fondo, año=año, mes=mes).delete()
            if es_ajax:
                return JsonResponse({'ok': True, 'valor': None})
            messages.success(request, f"Saldo de '{fondo.nombre}' eliminado.")
        else:
            from decimal import InvalidOperation
            try:
                saldo = Decimal(saldo_raw.replace(',', '.'))
            except InvalidOperation:
                if es_ajax:
                    return JsonResponse({'ok': False, 'error': 'Importe inválido.'}, status=400)
                messages.error(request, "Importe inválido.")
                return redirect(f"/finanzas/evolucion/?año={año}")

            nota = request.POST.get('nota', '').strip()
            _, created = SaldoRealFondo.objects.update_or_create(
                fondo=fondo, año=año, mes=mes,
                defaults={'saldo': saldo, 'nota': nota},
            )
            if es_ajax:
                return JsonResponse({'ok': True, 'valor': float(saldo)})
            accion = 'registrado' if created else 'actualizado'
            messages.success(request, f"'{fondo.nombre}' {mes}/{año}: €{saldo} {accion}.")

    año_redirect = request.POST.get('año', datetime.date.today().year)
    return redirect(f"/finanzas/evolucion/?año={año_redirect}")


@login_required
def registrar_ingreso_mes(request):
    profile, hogar = _get_hogar(request)
    if not hogar:
        return redirect('dashboard')

    es_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if request.method == 'POST':
        try:
            mes = int(request.POST.get('mes', 0))
            año = int(request.POST.get('año', 0))
            importe_raw = request.POST.get('importe', '').strip()
        except (ValueError, TypeError):
            if es_ajax:
                return JsonResponse({'ok': False, 'error': 'Datos inválidos.'}, status=400)
            messages.error(request, "Datos inválidos.")
            return redirect('finanzas:vista_evolucion')

        if not importe_raw:
            IngresoRealMes.objects.filter(hogar=hogar, año=año, mes=mes).delete()
            if es_ajax:
                return JsonResponse({'ok': True, 'valor': None})
        else:
            from decimal import InvalidOperation
            try:
                importe = Decimal(importe_raw.replace(',', '.'))
            except InvalidOperation:
                if es_ajax:
                    return JsonResponse({'ok': False, 'error': 'Importe inválido.'}, status=400)
                messages.error(request, "Importe inválido.")
                return redirect(f"/finanzas/evolucion/?año={año}")

            nota = request.POST.get('nota', '').strip()
            IngresoRealMes.objects.update_or_create(
                hogar=hogar, año=año, mes=mes,
                defaults={'importe': importe, 'nota': nota},
            )
            if es_ajax:
                return JsonResponse({'ok': True, 'valor': float(importe)})

    año_redirect = request.POST.get('año', datetime.date.today().year)
    return redirect(f"/finanzas/evolucion/?año={año_redirect}")


@login_required
def crear_fondo_evolucion(request):
    profile, hogar = _get_hogar(request)
    if not hogar:
        return redirect('dashboard')

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        color = color_valido(request.POST.get('color'))
        cuenta = request.POST.get('cuenta_asociada', '').strip()

        if not nombre:
            messages.error(request, "El nombre es obligatorio.")
        else:
            max_orden = FondoFamiliar.objects.filter(hogar=hogar).count()
            FondoFamiliar.objects.get_or_create(
                hogar=hogar, nombre=nombre,
                defaults={
                    'producto': producto_valido(request.POST.get('producto')),
                    'color': color,
                    'cuenta_asociada': cuenta,
                    'orden': max_orden,
                }
            )
            messages.success(request, f"Fondo '{nombre}' creado.")

    return redirect('finanzas:vista_evolucion')