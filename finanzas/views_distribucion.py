import datetime
import json
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import JsonResponse
from django.db import transaction
from django.urls import reverse
from decimal import Decimal

from .models import (
    ReglaReparto, FondoFamiliar, SubsobreFondo,
    FuenteIngreso, AjusteIngresoMensual, PartidaGasto,
)
from .distribucion import calcular_resumen_anual
from .mapa import ingresos_en_otras, mapa_del_dinero
from .peticion import anio_valido
from .colores import color_valido
from .signals import _congelar_antes_de_cambiar
from .views_fondos import _gastos_con_cuenta

MESES = [
    (1, 'Enero'), (2, 'Febrero'), (3, 'Marzo'), (4, 'Abril'),
    (5, 'Mayo'), (6, 'Junio'), (7, 'Julio'), (8, 'Agosto'),
    (9, 'Septiembre'), (10, 'Octubre'), (11, 'Noviembre'), (12, 'Diciembre'),
]


def _get_hogar_o_redirect(request):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        messages.error(request, "Necesitas pertenecer a un hogar.")
        return None, None
    return profile, profile.hogar


# ---------------------------------------------------------------------------
# Vista principal
# ---------------------------------------------------------------------------

@login_required
def vista_distribucion(request):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    hoy = datetime.date.today()
    try:
        mes = int(request.GET.get('mes', hoy.month))
        if not (1 <= mes <= 12):
            mes = hoy.month
    except (ValueError, TypeError):
        mes = hoy.month
    anio = anio_valido(request.GET.get('anio'))

    # Un mes ya cerrado no se recalcula: se lee de su cierre (ver cierres.py).
    from .cierres import flujo_del_mes
    datos = flujo_del_mes(hogar, mes, anio)
    fondos = FondoFamiliar.objects.filter(hogar=hogar, activo=True)
    # Fondos por los que este mes no pasa nada: se listan aparte para que el
    # bloque de resultado no se llene de tarjetas a cero.
    fondos_quietos = [
        fa['fondo'] for fa in datos['fondos_aportaciones']
        if not (fa['total_aportacion_base'] or fa['gastos_cubiertos']
                or fa['total_cascada_saliente'])
    ]
    reglas = ReglaReparto.objects.filter(
        hogar=hogar, activo=True
    ).select_related('fondo', 'usuario').order_by('orden')
    miembros = hogar.miembros.select_related('user').all()

    # Un mes cerrado se enseña tal y como se repartió: sus reglas salen de la
    # foto y no se pueden tocar desde aquí. Cambiar una regla vale de ahora en
    # adelante, nunca hacia atrás.
    solo_lectura = bool(datos.get('mes_cerrado') and datos.get('detalle_congelado'))
    if solo_lectura:
        reglas = datos.get('reglas_aplicadas', [])
    else:
        movido = {r['id']: r['este_mes'] for r in datos.get('reglas_aplicadas', [])}
        reglas = list(reglas)
        for regla in reglas:
            regla.este_mes = movido.get(regla.id, [])
            regla.aplica_este_mes = regla.solo_mes is None or regla.solo_mes == mes

    gastos_hogar = PartidaGasto.objects.filter(
        hogar=hogar, activo=True, responsable__isnull=True
    ).exclude(periodicidad='puntual').select_related('categoria', 'fondo_asignado')

    # Las cuentas en el orden en que pasa el dinero: primero donde se cobra,
    # luego las que reciben de ellas. Las fotos antiguas no lo guardan.
    posicion = {fid: i for i, fid in enumerate(datos.get('orden_cuentas') or [])}
    datos['fondos_aportaciones'].sort(
        key=lambda fa: posicion.get(getattr(fa['fondo'], 'id', None), len(posicion)))

    for dm in datos['datos_miembros']:
        # Lo que no guardaban las fotos de antes.
        dm.setdefault('gastos_en_cuenta', dm.get('gastos_individuales') or Decimal('0'))
        dm.setdefault('queda_en_cuenta', dm['libre_base'] + (dm.get('ingreso_fuera') or Decimal('0')))
    cuenta_de = {
        dm['miembro'].user.id: dm['cuenta'].nombre
        for dm in datos['datos_miembros'] if dm.get('cuenta')
    }
    for regla in reglas:
        origen = cuenta_de.get(regla['usuario_id'] if isinstance(regla, dict) else regla.usuario_id, '')
        if isinstance(regla, dict):
            regla['cuenta_origen'] = origen
        else:
            regla.cuenta_origen = origen

    nombres = {fa['fondo'].id: fa['fondo'].nombre for fa in datos['fondos_aportaciones']}
    fuentes = [] if solo_lectura else list(
        FuenteIngreso.objects.filter(hogar=hogar, activo=True).order_by('nombre'))
    # Dónde cobra cada uno: en cualquier cuenta, también en la conjunta.
    donde_cobra = [{
        'dm': dm,
        'elegida': getattr(dm.get('cuenta'), 'id', None),
        'fuentes': [f for f in fuentes if f.usuario_id == dm['miembro'].user.id],
        'otras': any(f.cuenta_id and f.cuenta_id != getattr(dm.get('cuenta'), 'id', None)
                     for f in fuentes if f.usuario_id == dm['miembro'].user.id),
        'en_otras': ingresos_en_otras(dm, nombres),
    } for dm in datos['datos_miembros']]

    # Los movimientos que este mes no mueven nada también se listan: si no,
    # se crea uno y parece que no se ha guardado.
    activos = {ss['id'] for fa in datos['fondos_aportaciones'] for ss in fa['subsobres']}
    movimientos_parados = [] if solo_lectura else [
        ss for ss in SubsobreFondo.objects.filter(fondo__hogar=hogar, activo=True)
        .select_related('fondo', 'fondo_destino')
        .prefetch_related('partidas_vinculadas', 'partidas_excluidas__categoria')
        if ss.id not in activos
    ]
    for ss in movimientos_parados:
        ss.gastos_ids = [p.id for p in ss.elegidas]
        ss.menos_ids = [p.id for p in ss.excluidas]

    # Para elegir gastos uno a uno al mandar dinero: qué suma cada uno, en qué
    # bloque está y qué cuenta lo paga ahora.
    gastos_a_elegir = {} if solo_lectura else {
        'bloques': [{'id': b, 'nombre': n, 'total': float(datos.get('limites_bloque', {}).get(b) or 0)}
                    for b, n in SubsobreFondo._meta.get_field('bloque').choices],
        'gastos': [{'id': g.id, 'nombre': g.nombre, 'bloque': g.tipo_bloque,
                    'categoria': g.categoria.nombre if g.categoria else '',
                    'importe': float(g.importe_mensual), 'paga': g.paga_id}
                   for g in _gastos_con_cuenta(hogar, fondos)],
    }

    anios = [anio - 1, anio, anio + 1]

    from .ahorro import desglose_ahorro
    from .saldo_previsto import saldos_previstos
    previstos = saldos_previstos(hogar, anio, mes, datos['fondos_aportaciones'])
    for fa in datos['fondos_aportaciones']:
        fa['previsto'] = previstos.get(getattr(fa['fondo'], 'id', None))

    # Fotos de meses cerrados antes de que se guardara la lista: se rehace con
    # lo que sí quedó, lo que estaba fuera del reparto.
    if 'ingresos_a_decidir' not in datos:
        datos['ingresos_a_decidir'] = [
            dict(i, importe_mes=i.get('importe_mes', i.get('importe')), en_reparto=False)
            for i in datos.get('ingresos_fuera_reparto') or []
        ]

    # De dónde puede salir dinero: de donde cobra alguien salen sus reglas
    # (p…); de las demás cuentas, los movimientos (c…).
    cobra_alguien = {fa['fondo'].id: fa['cobra_uid'] for fa in datos['fondos_aportaciones'] if fa.get('cobra_uid')}
    origenes = [{'valor': f'p{cobra_alguien[f.id]}' if f.id in cobra_alguien else f'c{f.id}', 'nombre': f.nombre}
                for f in fondos if f.tipo_fondo != 'inversion']
    origenes += [{'valor': f"p{dm['miembro'].user.id}",
                  'nombre': f"Lo que cobra {dm['miembro'].user.first_name or dm['miembro'].user.username}"}
                 for dm in datos['datos_miembros'] if not dm.get('cuenta')]

    return render(request, 'finanzas/distribucion/vista.html', {
        'mapa': mapa_del_dinero(datos),
        'gastos_a_elegir': gastos_a_elegir,
        'origenes': origenes,
        'hay_movimientos': bool(activos or movimientos_parados),
        'hogar': hogar,
        'd': datos,
        'ah': desglose_ahorro(datos),
        'fondos': fondos,
        'fondos_quietos': fondos_quietos,
        'donde_cobra': donde_cobra,
        'cuentas_de_cobro': [f for f in fondos if f.tipo_fondo != 'inversion'],
        'movimientos_parados': movimientos_parados,
        'reglas': reglas,
        'solo_lectura': solo_lectura,
        'mes_hoy_nombre': MESES[hoy.month - 1][1],
        'miembros': miembros,
        'gastos_hogar': gastos_hogar,
        'profile': profile,
        'meses': MESES,
        'bloques_gasto': SubsobreFondo._meta.get_field('bloque').choices,
        'mes_actual': mes,
        'anio_actual': anio,
        'anios': anios,
    })


# ---------------------------------------------------------------------------
# Resumen anual
# ---------------------------------------------------------------------------

@login_required
def vista_resumen_anual(request):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    anio = anio_valido(request.GET.get('anio'))
    resumen = calcular_resumen_anual(hogar, anio=anio)
    anios = [anio - 1, anio, anio + 1]

    return render(request, 'finanzas/distribucion/resumen_anual.html', {
        'hogar': hogar,
        'resumen': resumen,
        'anio_actual': anio,
        'anios': anios,
        'profile': profile,
    })


# ---------------------------------------------------------------------------
# Ajuste inline de ingreso variable
# ---------------------------------------------------------------------------

@login_required
def ajustar_ingreso_mes(request):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    mes = anio = 0
    if request.method == 'POST':
        try:
            fuente_id = int(request.POST.get('fuente_id', 0))
            mes = int(request.POST.get('mes', 0))
            anio = int(request.POST.get('anio', 0))
            importe_raw = request.POST.get('importe_real', '').strip()
        except (ValueError, TypeError):
            messages.error(request, "Datos inválidos.")
            return redirect('finanzas:vista_distribucion')

        fuente = get_object_or_404(FuenteIngreso, id=fuente_id, hogar=hogar)

        if not importe_raw:
            AjusteIngresoMensual.objects.filter(
                fuente=fuente, mes=mes, **{'año': anio}
            ).delete()
            messages.success(request, f"Ajuste de '{fuente.nombre}' eliminado.")
        else:
            try:
                importe_real = Decimal(importe_raw)
            except Exception:
                messages.error(request, "Importe inválido.")
                return redirect(f"/finanzas/distribucion/?mes={mes}&anio={anio}")

            nota = request.POST.get('nota', '').strip()
            _, created = AjusteIngresoMensual.objects.update_or_create(
                fuente=fuente, mes=mes, **{'año': anio},
                defaults={'importe_real': importe_real, 'nota': nota}
            )
            accion = 'creado' if created else 'actualizado'
            messages.success(request, f"Ingreso de '{fuente.nombre}' {accion}: €{importe_real}")

    return redirect(f"/finanzas/distribucion/?mes={mes}&anio={anio}")


@login_required
def decidir_reparto_ingreso(request, ingreso_id):
    """El último paso del reparto: si un ingreso (el alquiler) entra a
    repartirse o se queda aparte. Cuenta en «lo que entra» en los dos casos."""
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    mes = request.POST.get('mes', '')
    anio = request.POST.get('anio', '')
    if request.method == 'POST':
        fuente = get_object_or_404(FuenteIngreso, id=ingreso_id, hogar=hogar)
        fuente.incluir_en_distribucion = request.POST.get('repartir') == '1'
        fuente.save(update_fields=['incluir_en_distribucion'])
        if fuente.incluir_en_distribucion:
            messages.success(request, f"'{fuente.nombre}' entra en el reparto.")
        else:
            messages.success(request, f"'{fuente.nombre}' se queda fuera del reparto.")

    return redirect(f"/finanzas/distribucion/?mes={mes}&anio={anio}#paso-aparte")


@login_required
@require_POST
def elegir_cuenta_ingreso(request, ingreso_id):
    """En qué cuenta se cobra un ingreso concreto (vacío = la de su titular)."""
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    fuente = get_object_or_404(FuenteIngreso, id=ingreso_id, hogar=hogar)
    fondo_id = request.POST.get('fondo_id') or ''
    fuente.cuenta = get_object_or_404(
        FondoFamiliar.objects.exclude(tipo_fondo='inversion'), id=fondo_id, hogar=hogar, activo=True,
    ) if fondo_id.isdigit() else None
    fuente.save(update_fields=['cuenta'])
    donde = f"«{fuente.cuenta.nombre}»" if fuente.cuenta else 'la cuenta de su titular'
    messages.success(request, f"'{fuente.nombre}' se cobra en {donde}.")
    return redirect(reverse('finanzas:vista_distribucion') + '#paso-reparte')


@login_required
@require_POST
def elegir_cuenta_nomina(request):
    """En qué cuenta cobra una persona (o en ninguna de las apuntadas)."""
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    uid = request.POST.get('usuario_id') or ''
    miembro = next((m for m in hogar.miembros.select_related('user') if str(m.user_id) == uid), None)
    if miembro is None:
        messages.error(request, "Esa persona no es de tu hogar.")
        return redirect('finanzas:vista_distribucion')
    nombre = miembro.user.first_name or miembro.user.username

    fondo_id = request.POST.get('fondo_id') or ''
    elegida = get_object_or_404(
        FondoFamiliar.objects.exclude(tipo_fondo='inversion'), id=fondo_id, hogar=hogar, activo=True,
    ) if fondo_id.isdigit() else None
    # En una cuenta suya salen de ahí sus reglas; en otra, el dinero es de la cuenta.
    propia = elegida if elegida and elegida.tipo_fondo == 'comun' and elegida.propietario_id == miembro.user_id else None

    # Con save() y no update(): la señal guarda antes la foto de los meses cerrados.
    for f in FondoFamiliar.objects.filter(hogar=hogar, propietario=miembro.user, recibe_nomina=True):
        if propia is None or f.id != propia.id:
            f.recibe_nomina = False
            f.save(update_fields=['recibe_nomina'])
    # Lo compartido no pasa por save(): la foto se pide a mano.
    _congelar_antes_de_cambiar(hogar)
    miembro.user.cobra_en_compartida.set([elegida] if elegida and not propia else [])
    if elegida and not propia:
        messages.success(request, f"{nombre} cobra en «{elegida.nombre}»: su dinero entra directo ahí.")
    elif propia:
        propia.recibe_nomina = True
        propia.save(update_fields=['recibe_nomina'])
        messages.success(request, f"{nombre} cobra en «{elegida.nombre}»: ahí se queda lo de sus gastos y se reparte el resto.")
    else:
        messages.success(request, f"{nombre} ya no tiene marcada la cuenta donde cobra.")
    return redirect(reverse('finanzas:vista_distribucion') + '#paso-reparte')


# ---------------------------------------------------------------------------
# CRUD fondos
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# CRUD reglas
# ---------------------------------------------------------------------------

def _tipo_regla_valido(tipo):
    return tipo if tipo in dict(ReglaReparto.TIPO_REGLA_CHOICES) else 'porcentaje'


@login_required
def crear_regla(request):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        tipo = _tipo_regla_valido(request.POST.get('tipo_regla'))
        fondo_id = request.POST.get('fondo_id') or None
        usuario_id = request.POST.get('usuario_id') or None
        color = color_valido(request.POST.get('color'))
        solo_mes_raw = request.POST.get('solo_mes', '')
        solo_mes = int(solo_mes_raw) if solo_mes_raw.isdigit() else None

        try:
            porcentaje = Decimal(request.POST.get('porcentaje', '0') or '0')
            importe_fijo = Decimal(request.POST.get('importe_fijo', '0') or '0')
        except Exception:
            messages.error(request, "Importe inválido.")
            return redirect('finanzas:vista_distribucion')

        if not nombre:
            messages.error(request, "El nombre es obligatorio.")
        elif tipo == 'cubrir_fondo' and not fondo_id:
            messages.error(request, "Para cubrir un fondo hay que elegir cuál.")
        else:
            fondo = FondoFamiliar.objects.filter(id=fondo_id, hogar=hogar).first() if fondo_id else None
            max_orden = ReglaReparto.objects.filter(hogar=hogar).count()
            ReglaReparto.objects.create(
                hogar=hogar, nombre=nombre, tipo_regla=tipo,
                fondo=fondo, usuario_id=usuario_id,
                porcentaje=porcentaje, importe_fijo=importe_fijo,
                color=color, orden=max_orden, solo_mes=solo_mes,
                para_ahorro=request.POST.get('para_ahorro') == '1',
            )
            messages.success(request, f"Regla '{nombre}' creada.")

    return redirect('finanzas:vista_distribucion')


@login_required
def editar_regla(request, regla_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    regla = get_object_or_404(ReglaReparto, id=regla_id, hogar=hogar)

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        tipo = _tipo_regla_valido(request.POST.get('tipo_regla'))
        fondo_id = request.POST.get('fondo_id') or None
        usuario_id = request.POST.get('usuario_id') or None
        color = color_valido(request.POST.get('color'))

        try:
            porcentaje = Decimal(request.POST.get('porcentaje', '0') or '0')
            importe_fijo = Decimal(request.POST.get('importe_fijo', '0') or '0')
        except Exception:
            messages.error(request, "Importe inválido.")
            return redirect('finanzas:vista_distribucion')

        if not nombre:
            messages.error(request, "El nombre es obligatorio.")
        elif tipo == 'cubrir_fondo' and not fondo_id:
            messages.error(request, "Para cubrir un fondo hay que elegir cuál.")
        else:
            regla.nombre = nombre
            regla.tipo_regla = tipo
            regla.fondo = FondoFamiliar.objects.filter(id=fondo_id, hogar=hogar).first() if fondo_id else None
            regla.usuario_id = usuario_id if usuario_id else None
            regla.porcentaje = porcentaje
            regla.importe_fijo = importe_fijo
            if 'para_ahorro' in request.POST:
                regla.para_ahorro = request.POST['para_ahorro'] == '1'
            regla.color = color
            solo_mes_raw = request.POST.get('solo_mes', '')
            regla.solo_mes = int(solo_mes_raw) if solo_mes_raw.isdigit() else None
            regla.save()
            messages.success(request, f"Regla '{nombre}' actualizada.")

    return redirect('finanzas:vista_distribucion')


@login_required
@require_POST
def eliminar_regla(request, regla_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    regla = get_object_or_404(ReglaReparto, id=regla_id, hogar=hogar)
    nombre = regla.nombre
    regla.delete()
    messages.success(request, f"Regla '{nombre}' eliminada.")
    return redirect('finanzas:vista_distribucion')


@login_required
@require_POST
def marcar_ahorro(request, que, envio_id):
    """Un envío pasa a ser para ahorrar o para usar, desde su propia línea."""
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    if que == 'regla':
        envio = get_object_or_404(ReglaReparto, id=envio_id, hogar=hogar)
    else:
        envio = get_object_or_404(SubsobreFondo, id=envio_id, fondo__hogar=hogar)
    envio.para_ahorro = request.POST.get('para_ahorro') == '1'
    envio.save(update_fields=['para_ahorro'])
    messages.success(request, f"«{envio.nombre}» es para {'ahorrar' if envio.para_ahorro else 'usar'}.")
    return redirect(reverse('finanzas:vista_distribucion') + '#paso-reparte')


@login_required
def reordenar_reglas(request):
    """Persiste el nuevo orden de aplicación de las reglas de reparto (drag & drop)."""
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return JsonResponse({'ok': False, 'error': 'sin_hogar'}, status=403)

    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'metodo_no_permitido'}, status=405)

    try:
        ids = json.loads(request.body).get('ids', [])
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'payload_invalido'}, status=400)

    reglas_por_id = {r.id: r for r in ReglaReparto.objects.filter(hogar=hogar, id__in=ids)}
    if len(reglas_por_id) != len(set(ids)):
        return JsonResponse({'ok': False, 'error': 'reglas_desconocidas'}, status=400)

    for i, regla_id in enumerate(ids):
        regla = reglas_por_id[int(regla_id)]
        if regla.orden != i:
            regla.orden = i
            regla.save(update_fields=['orden'])

    return JsonResponse({'ok': True})


# ---------------------------------------------------------------------------
# CRUD subsobres
# ---------------------------------------------------------------------------

def _llega_a(hogar, desde_id, hasta_id, sin_id=None):
    """¿El dinero que sale de una cuenta puede acabar en la otra?"""
    pares = {}
    for ss in SubsobreFondo.objects.filter(
            fondo__hogar=hogar, activo=True, fondo_destino__isnull=False).exclude(id=sin_id):
        pares.setdefault(ss.fondo_id, set()).add(ss.fondo_destino_id)
    vistos, por_ver = set(), [desde_id]
    while por_ver:
        actual = por_ver.pop()
        if actual == hasta_id:
            return True
        if actual not in vistos:
            vistos.add(actual)
            por_ver.extend(pares.get(actual, ()))
    return False


def _ids(request, campo):
    return {int(x) for x in request.POST.get(campo, '').split(',') if x.isdecimal()}


@transaction.atomic
def _guardar_movimiento(request, hogar, fondo, ss=None):
    """Crea o cambia un movimiento entre cuentas con lo que trae el formulario."""
    nombre = request.POST.get('nombre', '').strip()
    destino_id = request.POST.get('fondo_destino_id') or ''
    destino = (FondoFamiliar.objects.filter(id=destino_id, hogar=hogar).first()
               if destino_id.isdigit() else None)
    solo_mes_raw = request.POST.get('solo_mes', '')

    # Un solo origen del importe: guardar dos deja una cifra de adorno que no
    # se aplica y que al leer la ficha parece la buena.
    modo = request.POST.get('modo_importe', '')
    calculo = modo if modo in dict(SubsobreFondo.CALCULO_CHOICES) else ''
    bloque = request.POST.get('bloque', '') if modo == 'bloque' else ''
    if bloque not in dict(SubsobreFondo._meta.get_field('bloque').choices):
        bloque = ''

    try:
        importe = Decimal(request.POST.get('importe_manual', '0') or '0')
        porcentaje = Decimal(request.POST.get('porcentaje', '0') or '0')
        if not (importe.is_finite() and porcentaje.is_finite()):
            raise ValueError
    except (ArithmeticError, ValueError):
        messages.error(request, "Importe inválido.")
        return

    # Los gastos elegidos uno a uno, o los que se quitan del bloque.
    gastos = _gastos_con_cuenta(hogar, list(FondoFamiliar.objects.filter(hogar=hogar, activo=True)))
    elegidos = menos = []
    if modo == 'gastos':
        ids = _ids(request, 'partida_ids')
        elegidos = van = [g for g in gastos if g.id in ids]
        if not van:
            messages.error(request, "Marca al menos un gasto.")
            return
    elif bloque:
        ids = _ids(request, 'menos_ids')
        del_bloque = [g for g in gastos if g.tipo_bloque == bloque]
        menos = [g for g in del_bloque if g.id in ids]
        van = [g for g in del_bloque if g.id not in ids]
        if menos and not van:
            messages.error(request, "Has quitado todos los gastos del bloque: no quedaría nada que mandar.")
            return
    else:
        van = []

    if destino and destino.id == fondo.id:
        messages.error(request, "La cuenta de destino tiene que ser otra.")
        return
    if calculo and not destino:
        messages.error(request, "Elige a qué cuenta va el dinero.")
        return
    if calculo == 'porcentaje' and not 0 < porcentaje <= 100:
        messages.error(request, "El porcentaje tiene que estar entre 0 y 100.")
        return
    if calculo and _llega_a(hogar, destino.id, fondo.id, sin_id=ss.id if ss else None):
        messages.error(request, f"«{destino.nombre}» ya manda dinero a «{fondo.nombre}»: "
                                "sería dar vueltas al mismo dinero.")
        return

    if not nombre:
        nombre = f"A {destino.nombre}"[:100] if destino else 'Reserva'
    nuevo = ss is None
    if nuevo:
        ss = SubsobreFondo(orden=SubsobreFondo.objects.filter(fondo=fondo).count())
        ss.tipo = 'libre'
    tipo = request.POST.get('tipo')
    if tipo in dict(SubsobreFondo.TIPO_CHOICES):
        ss.tipo = tipo
    ss.fondo = fondo
    ss.nombre = nombre
    ss.calculo = calculo
    ss.porcentaje = porcentaje if calculo == 'porcentaje' else Decimal('0')
    ss.bloque = bloque
    ss.importe_manual = importe if not (bloque or calculo or elegidos) and importe > 0 else None
    ss.fondo_destino = destino
    if 'para_ahorro' in request.POST:
        ss.para_ahorro = request.POST['para_ahorro'] == '1'
    ss.solo_mes = int(solo_mes_raw) if solo_mes_raw.isdigit() and 1 <= int(solo_mes_raw) <= 12 else None
    # Guarda antes la foto de los meses cerrados (signals.py), así que lo que
    # viene detrás ya no los toca.
    ss.save()
    if modo:
        ss.partidas_vinculadas.set(elegidos)
        ss.partidas_excluidas.set(menos)
    # Mandar el dinero de un gasto que sigue pagando la cuenta de origen lo
    # contaría dos veces: si se pide, pasa a pagarlo la de destino.
    pasan = [g.id for g in van if g.paga_id == fondo.id] if destino and request.POST.get('que_los_pague') else []
    if pasan:
        _congelar_antes_de_cambiar(hogar)
        PartidaGasto.objects.filter(id__in=pasan).update(fondo_asignado=destino)
    messages.success(request, f"Movimiento «{nombre}» {'añadido' if nuevo else 'actualizado'}."
                     + (f" {len(pasan)} gasto{'s' if len(pasan) != 1 else ''} "
                        f"{'pasan' if len(pasan) != 1 else 'pasa'} a pagarse desde «{destino.nombre}»." if pasan else ''))


@login_required
def crear_subsobres(request, fondo_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    fondo = get_object_or_404(FondoFamiliar, id=fondo_id, hogar=hogar)
    if request.method == 'POST':
        _guardar_movimiento(request, hogar, fondo)
    return redirect('finanzas:vista_distribucion')


@login_required
@require_POST
def editar_subsobres(request, subsobres_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    ss = get_object_or_404(SubsobreFondo, id=subsobres_id, fondo__hogar=hogar)
    origen_id = request.POST.get('fondo_origen_id') or ''
    fondo = get_object_or_404(FondoFamiliar, id=origen_id, hogar=hogar) if origen_id.isdigit() else ss.fondo
    _guardar_movimiento(request, hogar, fondo, ss)
    return redirect('finanzas:vista_distribucion')


@login_required
@require_POST
def eliminar_subsobres(request, subsobres_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    ss = get_object_or_404(SubsobreFondo, id=subsobres_id, fondo__hogar=hogar)
    nombre = ss.nombre
    ss.delete()
    messages.success(request, f"Distribución interna '{nombre}' eliminada.")
    return redirect('finanzas:vista_distribucion')
