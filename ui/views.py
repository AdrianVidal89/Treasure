import hashlib
import json

from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from datetime import datetime, date
from decimal import Decimal

from finanzas.models import (
    RegistroMensual, HistorialValorInversion,
    FuenteIngreso, FondoFamiliar, AjusteIngresoMensual, SaldoRealFondo,
    IngresoRealMes, Propiedad, HistorialPropiedad,
)
from finanzas.distribucion import (
    DatosReparto, ahorro_esperado, calcular_flujos, clasificar_salud,
)
from finanzas.views_evolucion import (
    DatosSaldos, _fecha_corte_mes, _saldos_liquidez_patrimonio, saldos_del_mes,
)
from core.models import UserProfile
from extractos.resumen import resumen_del_mes
from core.context_processors import TEMAS_VALIDOS

from django.db.models import Sum, F, FloatField, ExpressionWrapper


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _get_hogar(request):
    profile = getattr(request.user, 'userprofile', None)
    if not profile or not profile.hogar:
        return None, None
    return profile, profile.hogar


def _saludo():
    h = datetime.now().hour
    if h < 6:
        return 'Buenas noches'
    elif h < 13:
        return 'Buenos días'
    elif h < 20:
        return 'Buenas tardes'
    return 'Buenas noches'


NOMBRE_MES = [
    '', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
    'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre',
]


def _alerta_key(texto):
    return hashlib.md5(texto.encode()).hexdigest()[:12]


def _get_alertas(hogar, mes, anio, propiedades=None):
    alertas = []

    # Cada comprobación es UNA consulta para todo el hogar, no una por fuente,
    # fondo o casa: esto se pide desde todas las pantallas.
    con_ajuste = set(AjusteIngresoMensual.objects.filter(
        fuente__hogar=hogar, mes=mes, **{'año': anio}
    ).values_list('fuente_id', flat=True))
    fuentes_variable = FuenteIngreso.objects.filter(
        hogar=hogar, activo=True, tipo='variable',
    ).select_related('usuario')
    for fv in fuentes_variable:
        if fv.id not in con_ajuste:
            nombre_user = fv.usuario.first_name or fv.usuario.username
            texto = f'{nombre_user}: "{fv.nombre}" sin ajuste en {NOMBRE_MES[mes]}'
            alertas.append({
                'tipo': 'warning', 'icono': '✏️', 'texto': texto,
                'link': f'/finanzas/distribucion/?mes={mes}&anio={anio}',
                'link_text': 'Ajustar',
                'key': _alerta_key(texto),
            })

    con_saldo = SaldoRealFondo.objects.filter(año=anio, mes=mes, fondo__hogar=hogar)
    fondos_sin_saldo = list(
        FondoFamiliar.objects.filter(hogar=hogar, activo=True)
        .exclude(id__in=con_saldo.values('fondo_id'))
        .values_list('nombre', flat=True)
    )

    if fondos_sin_saldo:
        n = len(fondos_sin_saldo)
        nombres = ', '.join(fondos_sin_saldo[:3]) + (f' y {n - 3} más' if n > 3 else '')
        texto = f'{n} fondo{"s" if n > 1 else ""} sin saldo en {NOMBRE_MES[mes]}: {nombres}'
        alertas.append({
            'tipo': 'info', 'icono': '📊', 'texto': texto,
            'link': f'/finanzas/evolucion/?año={anio}',
            'link_text': 'Registrar',
            'key': _alerta_key(texto),
        })

    if propiedades is None:
        propiedades = Propiedad.objects.filter(hogar=hogar, activo=True)
    hoy_prop = date.today()
    con_historial = set(HistorialPropiedad.objects.filter(
        propiedad__hogar=hogar, año=hoy_prop.year, mes=hoy_prop.month,
    ).values_list('propiedad_id', flat=True))
    for prop in propiedades:
        if prop.id not in con_historial:
            texto = f'"{prop.nombre}": actualiza valor e hipoteca de {NOMBRE_MES[hoy_prop.month]}'
            alertas.append({
                'tipo': 'info', 'icono': '🏡', 'texto': texto,
                'link': f'/finanzas/evolucion/?año={hoy_prop.year}',
                'link_text': 'Evolución',
                'key': _alerta_key(texto),
            })

    if not IngresoRealMes.objects.filter(hogar=hogar, año=anio, mes=mes).exists():
        texto = f'Ingresos reales de {NOMBRE_MES[mes]} no registrados en Evolución'
        alertas.append({
            'tipo': 'info', 'icono': '💰', 'texto': texto,
            'link': f'/finanzas/evolucion/?año={anio}',
            'link_text': 'Registrar',
            'key': _alerta_key(texto),
        })

    return alertas


def _get_alertas_filtradas(request, hogar, mes, anio):
    alertas = _get_alertas(hogar, mes, anio)
    dismissed = set(request.session.get('dismissed_alerts', []))
    return [a for a in alertas if a['key'] not in dismissed]


# ─── Auth views ───────────────────────────────────────────────────────────────

def index(request):
    return redirect('dashboard')


def login_view(request):
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            login(request, form.get_user())
            return redirect('dashboard')
    else:
        form = AuthenticationForm()
    return render(request, 'ui/login.html', {'form': form, 'hide_navbar': True})


@require_POST
def logout_view(request):
    logout(request)
    return redirect('login')


# ─── Dashboard Command Center ────────────────────────────────────────────────

@login_required
def dashboard_view(request):
    profile, hogar = _get_hogar(request)

    # Sin hogar → pantalla de espera
    if not hogar:
        return render(request, 'core/sin_hogar.html')

    hoy = date.today()
    mes = hoy.month
    anio = hoy.year

    # ── 1. Motor de distribución (reutilizado, no duplicado) ──
    datos_reparto = DatosReparto(hogar)
    flujo = calcular_flujos(hogar, mes=mes, anio=anio, datos=datos_reparto)

    # ── 1b. Salud financiera sobre la base general ──
    # Tasa de ahorro = % del ingreso neto base que queda tras los gastos
    # recurrentes. Se calcula sobre el ingreso BASE (sin pagas extras ni
    # ajustes del mes) para que un mes con paga extra —o unas reglas de
    # ahorro de importe fijo— no disparen la tasa por encima del 100 %.
    # La base es el ingreso TOTAL del hogar, el mismo que enseña «Entra» más
    # abajo. Con la base del reparto salía otra cifra y la pantalla se
    # contradecía a sí misma: «gastas más de lo que ingresas» junto a un ahorro
    # esperado positivo, porque el alquiler que se gestiona aparte no contaba.
    ingreso_base = flujo['ingreso_total_hogar']
    gastos_recurrentes = flujo['total_gastos_all']
    if ingreso_base > 0:
        salud_tasa = round((ingreso_base - gastos_recurrentes) / ingreso_base * 100, 1)
    else:
        salud_tasa = Decimal('0')
    salud_semaforo, salud_texto = clasificar_salud(salud_tasa)

    # ── 2. Evolución: liquidez actual ──
    # Se reutiliza el mismo motor que la vista de Evolución para que el dashboard
    # no dé otra cifra: los depósitos son dinero disponible y cuentan como
    # liquidez (y el helper evita contarlos dos veces si están ligados a un fondo).
    # El último mes con saldos puede ser del año pasado: el 1 de enero nadie ha
    # apuntado nada todavía, y mirar solo el año en curso dejaba el patrimonio
    # a cero hasta el primer apunte.
    datos_saldos = DatosSaldos(hogar)
    ultimo_con_saldo = datos_saldos.ultimo_mes_con_saldos(anio, mes)
    saldos = saldos_del_mes(hogar, *ultimo_con_saldo, datos=datos_saldos) if ultimo_con_saldo else []
    # Sin saldos registrados aún los depósitos siguen siendo líquidos: se valoran
    # al mes en curso.
    liquidez_real, patrimonio_real = _saldos_liquidez_patrimonio(
        saldos, hogar=hogar, datos=datos_saldos,
        fecha_depositos=_fecha_corte_mes(*(ultimo_con_saldo or (anio, mes))),
    )
    mes_liquidez_nombre = None
    if ultimo_con_saldo:
        mes_liquidez_nombre = NOMBRE_MES[ultimo_con_saldo[1]]
        if ultimo_con_saldo[0] != anio:
            mes_liquidez_nombre += f' de {ultimo_con_saldo[0]}'

    # ── 3. Propiedades ──
    propiedades = list(Propiedad.objects.filter(hogar=hogar, activo=True))
    patrimonio_inmuebles = sum(p.patrimonio_neto for p in propiedades)

    # Capital líquido total del hogar = liquidez disponible: saldo de los fondos
    # (común + ahorro) del último mes con datos + el valor de los depósitos.
    capital_liquido_total = liquidez_real

    # Ahorro esperado: lo que debería quedar. Mensual y anual son cifras
    # distintas y las dos hacen falta — la paga extra no llega todos los meses,
    # pero es dinero del año.
    ahorro = ahorro_esperado(hogar, anio, datos=datos_reparto)

    # ── 4. El mes REAL, según tus movimientos ──
    # Lo de arriba es el plan; esto es lo que está pasando. Sale del mismo
    # panel que Extractos para que las dos pantallas digan las mismas cifras.
    real = resumen_del_mes(hogar, request)

    # Patrimonio neto del hogar entero y de qué está hecho: el dinero a mano,
    # lo invertido y lo que vale lo que tenéis en ladrillo menos lo que se debe.
    from finanzas.ahorro import desglose_ahorro
    from finanzas.salud import indicadores
    inversiones_patrimonio = max(patrimonio_real - liquidez_real, 0)
    patrimonio_total = patrimonio_real + patrimonio_inmuebles
    def _pct(v):
        return round(float(v) / float(patrimonio_total) * 100, 1) if patrimonio_total > 0 else 0
    composicion = [
        {'clase': 'liquidez', 'nombre': 'Dinero disponible', 'importe': liquidez_real,
         'pct': _pct(liquidez_real), 'enlace': '/finanzas/evolucion/'},
        {'clase': 'inversion', 'nombre': 'Inversiones', 'importe': inversiones_patrimonio,
         'pct': _pct(inversiones_patrimonio), 'enlace': '/finanzas/inversiones/'},
        {'clase': 'inmuebles', 'nombre': 'Casas (neto)', 'importe': patrimonio_inmuebles,
         'pct': _pct(patrimonio_inmuebles), 'enlace': '/finanzas/propiedades/'},
    ]
    composicion = [c for c in composicion if c['importe'] > 0]

    context = {
        'hogar': hogar,
        'profile': profile,
        'patrimonio_total': patrimonio_total,
        'composicion': composicion,
        'ah': desglose_ahorro(flujo),
        'salud': indicadores(
            hogar, liquidez=liquidez_real, inversiones=inversiones_patrimonio,
            ingreso_mensual=ahorro['ingresos_mensuales'], gasto_mensual=ahorro['gastos_mensuales'],
            tasa_ahorro=salud_tasa, propiedades=propiedades,
        ),
        'ahorro': ahorro,
        'real': real,
        'saludo': _saludo(),
        'mes': mes,
        'anio': anio,
        'mes_nombre': NOMBRE_MES[mes],
        'flujo': flujo,
        'salud_tasa': salud_tasa,
        'salud_semaforo': salud_semaforo,
        'salud_texto': salud_texto,
        'liquidez_real': liquidez_real,
        'patrimonio_real': patrimonio_real,
        'capital_liquido_total': capital_liquido_total,
        'patrimonio_inmuebles': patrimonio_inmuebles,
        'mes_liquidez_nombre': mes_liquidez_nombre,
    }
    return render(request, 'ui/dashboard.html', context)


# ─── Notification API ────────────────────────────────────────────────────────

@login_required
def api_notificaciones(request):
    profile, hogar = _get_hogar(request)
    if not hogar:
        return JsonResponse({'alertas': []})
    hoy = date.today()
    alertas = _get_alertas_filtradas(request, hogar, hoy.month, hoy.year)
    return JsonResponse({'alertas': alertas})


@login_required
@require_POST
def api_descartar_notificacion(request):
    profile, hogar = _get_hogar(request)
    if not hogar:
        return JsonResponse({'alertas': []})
    try:
        data = json.loads(request.body)
        key = data.get('key', '')
    except (json.JSONDecodeError, Exception):
        return JsonResponse({'error': 'invalid'}, status=400)

    dismissed = set(request.session.get('dismissed_alerts', []))
    dismissed.add(key)
    request.session['dismissed_alerts'] = list(dismissed)
    hoy = date.today()
    alertas = _get_alertas_filtradas(request, hogar, hoy.month, hoy.year)
    return JsonResponse({'alertas': alertas})


@login_required
@require_POST
def api_descartar_todas(request):
    profile, hogar = _get_hogar(request)
    if not hogar:
        return JsonResponse({'alertas': []})
    hoy = date.today()
    todas = _get_alertas(hogar, hoy.month, hoy.year)
    dismissed = set(request.session.get('dismissed_alerts', []))
    for a in todas:
        dismissed.add(a['key'])
    request.session['dismissed_alerts'] = list(dismissed)
    return JsonResponse({'alertas': []})


# ─── Legacy API (mantener por si acaso) ───────────────────────────────────────

@login_required
def datos_evolucion_financiera(request):
    categorias = request.GET.getlist('categorias[]')
    periodo = request.GET.get('periodo', '12')

    registros = RegistroMensual.objects.filter(usuario=request.user).order_by('anio', 'mes')

    if periodo != 'todos':
        try:
            periodo_int = int(periodo)
            registros = list(registros)[-periodo_int:]
        except ValueError:
            pass

    labels = [f"{r.mes:02d}/{r.anio}" for r in registros] if registros else []
    data = {}

    if registros:
        if 'total' in categorias:
            data['total'] = [float(r.patrimonio_total) for r in registros]
        if 'liquido' in categorias:
            data['liquido'] = [float(r.total_liquido) for r in registros]

    if 'inversiones' in categorias:
        historial_dict = {}
        for label in labels:
            mes_l, anio_l = map(int, label.split('/'))
            valor_mes = HistorialValorInversion.objects.filter(
                inversion__usuario=request.user,
                fecha__month=mes_l, fecha__year=anio_l
            ).annotate(
                valor_total=ExpressionWrapper(
                    F('valor_unitario') * F('cantidad_activos'),
                    output_field=FloatField()
                )
            ).aggregate(total_mes=Sum('valor_total'))['total_mes'] or 0.0
            historial_dict[label] = float(valor_mes)
        data['inversiones'] = [historial_dict.get(l, 0.0) for l in labels]

    return JsonResponse({'labels': labels, 'series': data, 'resumen_actual': {}})


# ─── Tema de la interfaz ──────────────────────────────────────────────────────

@login_required
def api_cambiar_tema(request):
    """Guarda el tema elegido en el perfil para que persista entre sesiones."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Método no permitido'}, status=405)

    try:
        payload = json.loads(request.body or '{}')
    except (ValueError, TypeError):
        payload = {}

    tema = payload.get('tema') or request.POST.get('tema')
    if tema not in TEMAS_VALIDOS:
        return JsonResponse({'ok': False, 'error': 'Tema desconocido'}, status=400)

    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    profile.tema = tema
    profile.save(update_fields=['tema'])

    return JsonResponse({'ok': True, 'tema': tema})
