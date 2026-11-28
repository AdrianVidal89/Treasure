import datetime
import json
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from decimal import Decimal

from .models import (
    ReglaReparto, FondoFamiliar, SubsobreFondo,
    FuenteIngreso, AjusteIngresoMensual, PartidaGasto,
)
from .distribucion import calcular_flujos, calcular_resumen_anual
from .colores import color_valido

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
        anio = int(request.GET.get('anio', hoy.year))
        if not (1 <= mes <= 12):
            mes = hoy.month
    except (ValueError, TypeError):
        mes, anio = hoy.month, hoy.year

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

    return render(request, 'finanzas/distribucion/vista.html', {
        'hogar': hogar,
        'd': datos,
        'ah': desglose_ahorro(datos),
        'fondos': fondos,
        'fondos_quietos': fondos_quietos,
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

    hoy = datetime.date.today()
    try:
        anio = int(request.GET.get('anio', hoy.year))
    except (ValueError, TypeError):
        anio = hoy.year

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
            regla.color = color
            solo_mes_raw = request.POST.get('solo_mes', '')
            regla.solo_mes = int(solo_mes_raw) if solo_mes_raw.isdigit() else None
            regla.save()
            messages.success(request, f"Regla '{nombre}' actualizada.")

    return redirect('finanzas:vista_distribucion')


@login_required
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

@login_required
def crear_subsobres(request, fondo_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    fondo = get_object_or_404(FondoFamiliar, id=fondo_id, hogar=hogar)

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        tipo = request.POST.get('tipo', 'libre')
        fondo_destino_id = request.POST.get('fondo_destino_id') or None
        solo_mes_raw = request.POST.get('solo_mes', '')
        solo_mes = int(solo_mes_raw) if solo_mes_raw.isdigit() else None

        # Seguir un bloque del presupuesto o teclear una cifra, pero no las dos:
        # guardar las dos deja un importe de adorno que no se aplica y que al
        # leer la ficha parece el bueno.
        bloque = request.POST.get('bloque', '') if request.POST.get('modo_importe') == 'bloque' else ''
        if bloque not in dict(SubsobreFondo._meta.get_field('bloque').choices):
            bloque = ''

        try:
            importe_manual = Decimal(request.POST.get('importe_manual', '0') or '0')
        except Exception:
            messages.error(request, "Importe inválido.")
            return redirect('finanzas:vista_distribucion')

        if not nombre:
            messages.error(request, "El nombre es obligatorio.")
        else:
            fondo_destino = FondoFamiliar.objects.filter(
                id=fondo_destino_id, hogar=hogar
            ).first() if fondo_destino_id else None

            max_orden = SubsobreFondo.objects.filter(fondo=fondo).count()
            SubsobreFondo.objects.create(
                fondo=fondo, nombre=nombre, tipo=tipo, bloque=bloque,
                importe_manual=None if bloque else (importe_manual if importe_manual > 0 else None),
                fondo_destino=fondo_destino, orden=max_orden,
                solo_mes=solo_mes,
            )
            if bloque:
                messages.success(
                    request,
                    f"«{nombre}» añadido: sigue al bloque de gastos y se actualiza "
                    "solo cuando lo cambies.",
                )
            else:
                messages.success(request, f"Distribución interna '{nombre}' añadida.")

    return redirect('finanzas:vista_distribucion')


@login_required
def eliminar_subsobres(request, subsobres_id):
    profile, hogar = _get_hogar_o_redirect(request)
    if not hogar:
        return redirect('dashboard')

    ss = get_object_or_404(SubsobreFondo, id=subsobres_id, fondo__hogar=hogar)
    nombre = ss.nombre
    ss.delete()
    messages.success(request, f"Distribución interna '{nombre}' eliminada.")
    return redirect('finanzas:vista_distribucion')
