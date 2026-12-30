from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import JsonResponse
from decimal import Decimal, InvalidOperation
import datetime

from django.db import transaction
from django.urls import reverse

from . import costes_activo
from .models import FuenteIngreso, DestinoIngreso, LineaSituacion, SituacionEspecial
from .distribucion import MESES
from .peticion import ANIO_MAX, ANIO_MIN
from .fiscal import calcular_neto_anual


def _num_pagas_de(request):
    """Número de pagas del formulario.

    El selector ofrece "Personalizado...", que se envía como `num_pagas=custom`;
    en ese caso el número real viene en el campo de al lado. Sin esto, elegir
    esa opción reventaba al guardar (int('custom'))."""
    valor = (request.POST.get('num_pagas') or '').strip()
    if valor == 'custom':
        valor = (request.POST.get('num_pagas_custom') or '').strip()
    try:
        return max(1, int(valor))
    except (TypeError, ValueError):
        return 12


# ── Situaciones especiales: una baja, una reducción de jornada… ──────────────

def _periodo(s):
    fin = f'{MESES[s.hasta.month]} de {s.hasta.year}'
    if s.desde == s.hasta:
        return f'solo {fin}'
    año = '' if s.desde.year == s.hasta.year else f' de {s.desde.year}'
    return f'de {MESES[s.desde.month]}{año} a {fin}'


def _datos_situaciones(grupos):
    """Lo que necesita la ventana de alta: los ingresos de cada persona y lo
    que ya hay puesto en cada situación."""
    return {
        'personas': {g['miembro'].user_id: [{
            'id': i['fuente'].id, 'nombre': i['fuente'].nombre,
            'mensual': i['fuente'].es_mensual_recurrente,
            'normal': float(i['neto_mensual_base'] if i['fuente'].es_mensual_recurrente else i['neto_por_cobro']),
        } for i in g['fuentes']] for g in grupos},
        'situaciones': {x['s'].id: {
            'persona': x['s'].usuario_id, 'nombre': x['s'].nombre, 'mes': x['s'].desde.month,
            'anio': x['s'].desde.year, 'meses': x['s'].meses,
            'lineas': {li.fuente_id: float(li.importe) for li in x['lineas']},
        } for g in grupos for x in g['situaciones']},
    }


def _hogar_de(request):
    profile = getattr(request.user, 'userprofile', None)
    return profile.hogar if profile else None


def _a_persona(usuario_id):
    return redirect(f"{reverse('finanzas:listar_ingresos')}#persona-{usuario_id}")


@login_required
@require_POST
def guardar_situacion(request):
    """Alta o cambio de una situación especial, con lo que se cobra de cada
    ingreso mientras dura."""
    hogar = _hogar_de(request)
    if not hogar:
        return redirect('dashboard')
    p = request.POST
    situacion = None
    if p.get('situacion_id'):
        situacion = get_object_or_404(SituacionEspecial, id=p['situacion_id'], hogar=hogar)
        usuario_id = situacion.usuario_id
    else:
        usuario_id = get_object_or_404(hogar.miembros, user_id=p.get('usuario_id') or 0).user_id

    try:
        desde = datetime.date(int(p.get('anio', '')), int(p.get('mes', '')), 1)
        meses = int(p.get('meses', ''))
        if not (1 <= meses <= 120 and ANIO_MIN <= desde.year <= ANIO_MAX):
            raise ValueError
        fin = desde.year * 12 + desde.month - 1 + meses - 1
        hasta = datetime.date(fin // 12, fin % 12 + 1, 1)
        lineas = {}
        for f in FuenteIngreso.objects.filter(hogar=hogar, usuario_id=usuario_id, activo=True):
            modo = p.get(f'modo_{f.id}')
            if modo == 'nada':
                lineas[f.id] = Decimal('0')
            elif modo == 'otro':
                importe = Decimal((p.get(f'importe_{f.id}') or '').replace(',', '.'))
                if not importe.is_finite() or not 0 <= importe < 10 ** 8:
                    raise ValueError
                lineas[f.id] = importe
    except (ValueError, InvalidOperation):
        messages.error(request, "Revisa las fechas y los importes: falta alguno o no es válido.")
        return _a_persona(usuario_id)
    if not lineas:
        messages.error(request, "Di qué ingreso cambia: si todos siguen igual, no hay nada que guardar.")
        return _a_persona(usuario_id)

    with transaction.atomic():
        situacion = situacion or SituacionEspecial(hogar=hogar, usuario_id=usuario_id)
        situacion.nombre = (p.get('nombre') or '').strip()[:100] or 'Situación especial'
        situacion.desde, situacion.hasta = desde, hasta
        situacion.save()
        situacion.lineas.all().delete()
        for fuente_id, importe in lineas.items():
            LineaSituacion.objects.create(situacion=situacion, fuente_id=fuente_id, importe=importe)
    messages.success(request, f"«{situacion.nombre}» guardada, {_periodo(situacion)}.")
    return _a_persona(usuario_id)


@login_required
@require_POST
def eliminar_situacion(request, situacion_id):
    hogar = _hogar_de(request)
    if not hogar:
        return redirect('dashboard')
    situacion = get_object_or_404(SituacionEspecial, id=situacion_id, hogar=hogar)
    situacion.delete()
    messages.success(request, f"«{situacion.nombre}» quitada: vuelve lo de siempre.")
    return _a_persona(situacion.usuario_id)


@login_required
def listar_ingresos(request):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        messages.error(request, "Necesitas pertenecer a un hogar.")
        return redirect('dashboard')

    hogar = profile.hogar

    # Crear destinos predefinidos si no existen
    for nombre in DestinoIngreso.PREDEFINIDOS:
        DestinoIngreso.objects.get_or_create(
            hogar=hogar, nombre=nombre,
            defaults={'es_predefinido': True}
        )

    miembros = hogar.miembros.select_related('user').all()
    ingresos_por_miembro = []
    situaciones = {}
    for s in SituacionEspecial.objects.filter(hogar=hogar).prefetch_related('lineas__fuente'):
        situaciones.setdefault(s.usuario_id, []).append(s)
    hoy = datetime.date.today()
    este_mes = hoy.replace(day=1)

    total_mensual_hogar = Decimal('0')
    total_ponderado_hogar = Decimal('0')
    total_anual_hogar = Decimal('0')
    # Parte del mensual que está declarada pero queda fuera del reparto del mes
    # (p. ej. el alquiler de un piso que se gestiona aparte).
    total_fuera_reparto_hogar = Decimal('0')

    for miembro in miembros:
        fuentes = FuenteIngreso.objects.filter(
            usuario=miembro.user, hogar=hogar, activo=True
        ).select_related('destino')

        total_mensual = Decimal('0')
        total_ponderado = Decimal('0')
        total_anual = Decimal('0')
        total_fuera_reparto = Decimal('0')
        fuentes_detalle = []


        for f in fuentes:
            bruto_anual = f.importe_anual_bruto
            estimado_anual = f.importe_anual_estimado

            if f.es_bruto and bruto_anual > 0:
                resultado = calcular_neto_anual(bruto_anual, f.pais_fiscal)
                ratio_neto = resultado['neto'] / bruto_anual if bruto_anual > 0 else Decimal('1')

                # Base mensual neta = base bruta * ratio
                neto_mensual_base = round(f.importe_mensual_base * ratio_neto, 2)
                # Ponderado neto = estimado anual * ratio / 12
                neto_mensual_ponderado = round(estimado_anual * ratio_neto / Decimal('12'), 2)
                # Neto anual
                neto_anual = round(estimado_anual * ratio_neto, 2)
                # Neto por cobro (lo que llega cada vez)
                neto_por_cobro = round(f.importe_neto_por_cobro * ratio_neto, 2)

                tipo_efectivo = resultado['tipo_efectivo']
                irpf = resultado['irpf']
                ss = resultado['ss']
            else:
                neto_mensual_base = f.importe_mensual_base
                neto_mensual_ponderado = f.importe_mensual_ponderado
                neto_anual = estimado_anual
                neto_por_cobro = f.importe_neto_por_cobro
                tipo_efectivo = Decimal('0')
                irpf = Decimal('0')
                ss = Decimal('0')

            fuentes_detalle.append({
                'fuente': f,
                'neto_mensual_base': neto_mensual_base,
                'neto_mensual_ponderado': neto_mensual_ponderado,
                'neto_anual': neto_anual,
                'neto_por_cobro': neto_por_cobro,
                'tipo_efectivo': tipo_efectivo,
                'irpf': irpf,
                'ss': ss,
            })

            if f.es_mensual_recurrente and f.incluir_en_mensual:
                total_mensual += neto_mensual_base
                if not f.incluir_en_distribucion:
                    total_fuera_reparto += neto_mensual_base
            total_ponderado += neto_mensual_ponderado
            total_anual += neto_anual

        total_mensual_hogar += total_mensual
        total_ponderado_hogar += total_ponderado
        total_anual_hogar += total_anual
        total_fuera_reparto_hogar += total_fuera_reparto

        ingresos_por_miembro.append({
            'miembro': miembro,
            'fuentes': fuentes_detalle,
            'situaciones': [{
                's': s, 'cuando': _periodo(s), 'pasada': s.hasta < este_mes,
                'ahora': s.cubre(hoy.year, hoy.month),
                'lineas': [li for li in s.lineas.all() if li.fuente.activo],
            } for s in situaciones.get(miembro.user_id, [])],
            'total_mensual': total_mensual,
            'total_ponderado': total_ponderado,
            'total_anual': total_anual,
            'total_fuera_reparto': total_fuera_reparto,
            'total_reparto': total_mensual - total_fuera_reparto,
        })

    destinos = DestinoIngreso.objects.filter(hogar=hogar, activo=True)

    return render(request, 'finanzas/ingresos/listar.html', {
        'ingresos_por_miembro': ingresos_por_miembro,
        'total_mensual_hogar': total_mensual_hogar,
        'total_ponderado_hogar': total_ponderado_hogar,
        'total_anual_hogar': total_anual_hogar,
        'total_fuera_reparto_hogar': total_fuera_reparto_hogar,
        'total_reparto_hogar': total_mensual_hogar - total_fuera_reparto_hogar,
        'destinos': destinos,
        'situaciones_datos': _datos_situaciones(ingresos_por_miembro),
        'meses': list(enumerate(MESES))[1:],
        'hoy': hoy,
        'hogar': hogar,
    })

@login_required
def crear_ingreso(request):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        return redirect('dashboard')

    hogar = profile.hogar
    miembros = hogar.miembros.select_related('user').all()
    destinos = DestinoIngreso.objects.filter(hogar=hogar, activo=True)

    if request.method == 'POST':
        usuario_id = request.POST.get('usuario_id')
        nombre = request.POST.get('nombre', '').strip()
        tipo = request.POST.get('tipo', 'fijo')
        modo_entrada = request.POST.get('modo_entrada', 'anual')
        importe_declarado = request.POST.get('importe_declarado')
        es_bruto = request.POST.get('es_bruto') == 'true'
        pais_fiscal = request.POST.get('pais_fiscal', 'ES')
        num_pagas = _num_pagas_de(request)
        meses_pagas_extras = request.POST.get('meses_pagas_extras', '6,12')
        periodicidad = request.POST.get('periodicidad', 'mensual')
        meses_cobro_list = request.POST.getlist('meses_cobro')
        meses_cobro = ','.join(meses_cobro_list) if meses_cobro_list else ''
        porcentaje_variabilidad = request.POST.get('porcentaje_variabilidad') or '0'
        incluir_en_mensual = 'incluir_en_mensual' in request.POST
        incluir_en_distribucion = 'incluir_en_distribucion' in request.POST
        destino_id = request.POST.get('destino_id') or None

        if not nombre or not importe_declarado:
            messages.error(request, "Nombre e importe son obligatorios.")
        else:
            from django.contrib.auth.models import User
            usuario = get_object_or_404(User, id=usuario_id)

            fuente = FuenteIngreso.objects.create(
                usuario=usuario,
                hogar=hogar,
                nombre=nombre,
                tipo=tipo,
                modo_entrada=modo_entrada,
                importe_declarado=Decimal(importe_declarado),
                es_bruto=es_bruto,
                pais_fiscal=pais_fiscal,
                num_pagas=num_pagas,
                meses_pagas_extras=meses_pagas_extras,
                periodicidad=periodicidad,
                meses_cobro=meses_cobro,
                porcentaje_variabilidad=Decimal(porcentaje_variabilidad),
                incluir_en_mensual=incluir_en_mensual,
                incluir_en_distribucion=incluir_en_distribucion,
                destino_id=int(destino_id) if destino_id else None,
            )
            # Imputar el ingreso a un activo (el alquiler ES de ese piso) es lo
            # que permite balancear después lo que cuesta con lo que deja.
            costes_activo.asignar(
                fuente, costes_activo.resolver(hogar, request.POST.get('activo') or ''),
            )
            fuente.save(update_fields=['vehiculo', 'propiedad'])
            messages.success(request, f"Ingreso '{nombre}' creado.")
            return redirect('finanzas:listar_ingresos')

    return render(request, 'finanzas/ingresos/crear.html', {
        'miembros': miembros,
        'destinos': destinos,
        'hogar': hogar,
        'grupos_activos': costes_activo.opciones(hogar),
    })

@login_required
def editar_ingreso(request, ingreso_id):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        return redirect('dashboard')

    hogar = profile.hogar
    fuente = get_object_or_404(FuenteIngreso, id=ingreso_id, hogar=hogar)
    miembros = hogar.miembros.select_related('user').all()
    destinos = DestinoIngreso.objects.filter(hogar=hogar, activo=True)

    if request.method == 'POST':
        fuente.usuario_id = request.POST.get('usuario_id')
        fuente.nombre = request.POST.get('nombre', '').strip()
        fuente.tipo = request.POST.get('tipo', 'fijo')
        fuente.modo_entrada = request.POST.get('modo_entrada', 'anual')
        fuente.importe_declarado = Decimal(request.POST.get('importe_declarado', '0'))
        fuente.es_bruto = request.POST.get('es_bruto') == 'true'
        fuente.pais_fiscal = request.POST.get('pais_fiscal', 'ES')
        fuente.num_pagas = _num_pagas_de(request)
        fuente.meses_pagas_extras = request.POST.get('meses_pagas_extras', '6,12')
        fuente.periodicidad = request.POST.get('periodicidad', 'mensual')
        meses_cobro_list = request.POST.getlist('meses_cobro')
        fuente.meses_cobro = ','.join(meses_cobro_list) if meses_cobro_list else ''
        porcentaje_var = request.POST.get('porcentaje_variabilidad') or '0'
        fuente.porcentaje_variabilidad = Decimal(porcentaje_var)
        fuente.incluir_en_mensual = 'incluir_en_mensual' in request.POST
        fuente.incluir_en_distribucion = 'incluir_en_distribucion' in request.POST
        destino_id = request.POST.get('destino_id')
        fuente.destino_id = int(destino_id) if destino_id else None
        costes_activo.asignar(
            fuente, costes_activo.resolver(hogar, request.POST.get('activo') or ''),
        )
        fuente.save()
        messages.success(request, f"Ingreso '{fuente.nombre}' actualizado.")
        return redirect('finanzas:listar_ingresos')

    from .models import MESES_CHOICES
    return render(request, 'finanzas/ingresos/editar.html', {
        'fuente': fuente,
        'miembros': miembros,
        'destinos': destinos,
        'hogar': hogar,
        'meses': MESES_CHOICES,
        'grupos_activos': costes_activo.opciones(hogar),
    })

@login_required
@require_POST
def eliminar_ingreso(request, ingreso_id):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        return redirect('dashboard')

    fuente = get_object_or_404(FuenteIngreso, id=ingreso_id, hogar=profile.hogar)
    nombre = fuente.nombre
    fuente.delete()
    messages.success(request, f"Ingreso '{nombre}' eliminado.")
    return redirect('finanzas:listar_ingresos')


@login_required
def crear_destino(request):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        return redirect('dashboard')

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        if nombre:
            DestinoIngreso.objects.get_or_create(
                hogar=profile.hogar, nombre=nombre,
                defaults={'es_predefinido': False}
            )
            messages.success(request, f"Destino '{nombre}' creado.")
        else:
            messages.error(request, "El nombre no puede estar vacío.")

    return redirect('finanzas:listar_ingresos')


@login_required
def simular_neto(request):
    """Endpoint AJAX para calcular neto en tiempo real."""
    bruto = request.GET.get('bruto', '0')
    pais = request.GET.get('pais', 'ES')

    try:
        resultado = calcular_neto_anual(Decimal(bruto), pais)
        return JsonResponse({
            'success': True,
            'neto': float(resultado['neto']),
            'irpf': float(resultado['irpf']),
            'ss': float(resultado['ss']),
            'tipo_efectivo': float(resultado['tipo_efectivo']),
            'neto_mensual': float(resultado['neto'] / 12),
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})