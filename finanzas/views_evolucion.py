import datetime
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db import models
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404

from .models import FondoFamiliar, SaldoRealFondo, IngresoRealMes, Propiedad, HistorialPropiedad
from . import hipoteca_propiedad
from .colores import color_valido
from .peticion import anio_valido

MESES_NOMBRES = [
    '', 'Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun',
    'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic',
]
MESES_COMPLETOS = [
    '', 'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
    'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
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
    - Liquidez : fondos comun + ahorro (saldos manuales) + depósitos.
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
        if s.fondo.tipo_fondo in ('comun', 'ahorro'):
            liquidez += s.saldo
            patrimonio += s.saldo
        elif s.fondo.tipo_fondo == 'inversion':
            patrimonio += s.saldo
            inversion_con_saldo.add(s.fondo_id)

    if hogar and incluir_mercado:
        for f in FondoFamiliar.objects.filter(
            hogar=hogar, tipo_fondo='inversion', activo=True
        ).exclude(id__in=inversion_con_saldo).exclude(id__in=fondos_con_deposito):
            valor = f.valor_cartera
            if valor:
                patrimonio += Decimal(str(valor))

    # Depósitos: dinero disponible → suman en LIQUIDEZ (y por tanto en patrimonio).
    if hogar and fecha_depositos is not None:
        total_dep = valor_depositos_hogar(hogar, fecha_depositos, datos=datos)
        liquidez += total_dep
        patrimonio += total_dep

    return liquidez, patrimonio

def _flujos_por_mes(hogar, año):
    """Calcula (una sola vez) el motor de distribución para los 12 meses.
    Se reutiliza tanto para el resumen como para el ingreso derivado de cada
    fila, evitando recalcular calcular_flujos por duplicado.

    Los meses ya CERRADOS no se sirven en vivo: se leen de su cierre (ver
    `cierres.py`). Evolución es el registro de lo que pasó, así que subir hoy
    el sueldo no puede cambiar lo que ingresaste en meses pasados; el mes en
    curso y los futuros sí siguen el motor en vivo."""
    from .cierres import flujos_del_anio
    return flujos_del_anio(hogar, año)


def _liquidez_patrimonio_por_mes(hogar, año, datos=None):
    """Devuelve {mes: (liquidez|None, patrimonio|None)} para 1..12 a partir de los
    saldos reales registrados por el usuario (sin fallback a precio de mercado:
    ese fallback solo tiene sentido para "hoy", no para meses pasados). El valor
    de los depósitos SÍ se añade al patrimonio de cada mes (está bien definido a
    cualquier fecha por su interés)."""
    datos = datos or DatosSaldos(hogar)
    resultado = {}
    for mes in range(1, 13):
        saldos_mes = saldos_del_mes(hogar, año, mes, datos=datos)
        if not saldos_mes:
            resultado[mes] = (None, None)
        else:
            liquidez, patrimonio = _saldos_liquidez_patrimonio(
                saldos_mes, hogar=hogar, fecha_depositos=_fecha_corte_mes(año, mes),
                incluir_mercado=False, datos=datos)
            resultado[mes] = (liquidez, patrimonio)
    return resultado


def _delta_esperado_mes(d):
    """Incremento esperado de liquidez y patrimonio en un mes, a partir del
    presupuesto (motor de distribución):

      ahorrado = ingresos del mes − TODOS los gastos del mes (fijos, variables,
                 anuales/prorrateados...). Es cuánto NO se gasta ese mes.

      · Patrimonio crece por todo lo ahorrado: lo que va a inversión sigue
        siendo patrimonio, solo cambia de forma.
      · Liquidez crece por lo ahorrado que se queda líquido, es decir
        ahorrado − lo que sale hacia fondos de inversión.
    """
    ahorrado = d['ingreso_base_hogar'] - d['total_gastos_all']
    delta_patrimonio = ahorrado
    delta_liquidez = ahorrado - d['total_inversion']
    return delta_liquidez, delta_patrimonio


def _calcular_resumen(hogar, año, flujos_por_mes, datos=None):
    hoy = datetime.date.today()
    datos = datos or DatosSaldos(hogar)

    datos_por_mes = _liquidez_patrimonio_por_mes(hogar, año, datos)

    # --- Saldo real último mes con datos ---
    ultimo_mes_con_datos = None
    for mes in range(hoy.month if año == hoy.year else 12, 0, -1):
        if datos_por_mes[mes][0] is not None or datos_por_mes[mes][1] is not None:
            ultimo_mes_con_datos = mes
            break

    liquidez_actual = Decimal('0')
    patrimonio_actual = Decimal('0')
    if ultimo_mes_con_datos:
        saldos_actual = saldos_del_mes(hogar, año, ultimo_mes_con_datos, datos=datos)
        liquidez_actual, patrimonio_actual = _saldos_liquidez_patrimonio(
            saldos_actual, hogar=hogar,
            fecha_depositos=_fecha_corte_mes(año, ultimo_mes_con_datos), datos=datos)
        # El fallback a precio de mercado (hogar=...) puede diferir del valor
        # crudo guardado en datos_por_mes; usamos el "actual" enriquecido como
        # punto real de ese mes para que la tarjeta y el gráfico coincidan.
        datos_por_mes[ultimo_mes_con_datos] = (liquidez_actual, patrimonio_actual)
    elif año == hoy.year:
        # Año recién estrenado y sin nada apuntado todavía: el dinero no ha
        # desaparecido el 1 de enero. Se enseña lo último que se sabe (el
        # cierre del año anterior) hasta que se registre el primer mes.
        ultimo_conocido = datos.ultimo_mes_con_saldos(año - 1, 12)
        if ultimo_conocido:
            liquidez_actual, patrimonio_actual = _saldos_liquidez_patrimonio(
                saldos_del_mes(hogar, *ultimo_conocido, datos=datos), hogar=hogar,
                fecha_depositos=_fecha_corte_mes(*ultimo_conocido), datos=datos)

    # --- Crecimiento YTD: actual − Enero del MISMO año ---
    # Enero se valora igual que cualquier otro mes: con sus depósitos. Antes se
    # sumaban solo los saldos apuntados, así que el crecimiento del año llevaba
    # dentro el valor entero de los depósitos, como si se hubiera ahorrado.
    tiene_enero = datos_por_mes[1][0] is not None
    liquidez_enero, patrimonio_enero = datos_por_mes[1] if tiene_enero else (Decimal('0'), Decimal('0'))

    crecimiento_liquidez_ytd = (liquidez_actual - liquidez_enero) if tiene_enero else None
    crecimiento_patrimonio_ytd = (patrimonio_actual - patrimonio_enero) if tiene_enero else None

    # --- Trayectoria esperada según presupuesto, anclada al primer mes con
    #     datos reales (normalmente enero) y proyectada mes a mes sumando el
    #     ahorro/inversión previstos. Así "esperado" y "actual" son
    #     comparables (ambos son foto de patrimonio, no un flujo suelto). ---
    mes_base = next((m for m in range(1, 13) if datos_por_mes[m][0] is not None), None)

    ahorro_esperado_actual = None
    patrimonio_esperado_actual = None
    diff_liquidez = None
    diff_patrimonio = None
    comparacion_valida = False

    if mes_base and ultimo_mes_con_datos:
        base_liq, base_pat = datos_por_mes[mes_base]
        acum_liq = Decimal('0')
        acum_pat = Decimal('0')
        for m in range(mes_base + 1, ultimo_mes_con_datos + 1):
            dl, dp = _delta_esperado_mes(flujos_por_mes[m])
            acum_liq += dl
            acum_pat += dp
        ahorro_esperado_actual = base_liq + acum_liq
        patrimonio_esperado_actual = base_pat + acum_pat
        diff_liquidez = liquidez_actual - ahorro_esperado_actual
        diff_patrimonio = patrimonio_actual - patrimonio_esperado_actual
        # Solo es una comparación significativa si hay más de un mes de histórico.
        comparacion_valida = ultimo_mes_con_datos > mes_base

    return {
        # Los saldos de los doce meses ya con el último enriquecido, para que
        # el gráfico y el análisis no los vuelvan a calcular.
        'datos_por_mes': datos_por_mes,
        'liquidez_actual': liquidez_actual,
        'patrimonio_financiero_actual': patrimonio_actual,
        'liquidez_enero': liquidez_enero,
        'patrimonio_enero': patrimonio_enero,
        'tiene_enero': tiene_enero,
        'crecimiento_liquidez_ytd': crecimiento_liquidez_ytd,
        'crecimiento_patrimonio_ytd': crecimiento_patrimonio_ytd,
        'ahorro_esperado_actual': ahorro_esperado_actual,
        'patrimonio_esperado_actual': patrimonio_esperado_actual,
        'diff_liquidez': diff_liquidez,
        'diff_patrimonio': diff_patrimonio,
        'comparacion_valida': comparacion_valida,
        'mes_base': mes_base,
        'mes_base_nombre': MESES_NOMBRES[mes_base] if mes_base else '',
        'ultimo_mes_con_datos': ultimo_mes_con_datos,
        'ultimo_mes_nombre': MESES_NOMBRES[ultimo_mes_con_datos] if ultimo_mes_con_datos else '',
    }


def _analizar_ritmo(año, datos_por_mes, flujos_por_mes, resumen):
    """Medias, medianas y proyecciones a partir de lo real (ver
    `analisis_evolucion.py`)."""
    from .analisis_evolucion import analizar
    return analizar(
        datos_por_mes, flujos_por_mes, año,
        base_liquidez=resumen['liquidez_actual'],
        base_patrimonio=resumen['patrimonio_financiero_actual'],
    )


def _serie_evolucion(hogar, año, flujos_por_mes, resumen, datos_por_mes=None):
    """Construye las series para el gráfico en términos de AHORRO ACUMULADO
    desde el mes base (normalmente enero), no de patrimonio absoluto.

    Motivo: sobre valores absolutos (p. ej. 130k–170k) la diferencia entre lo
    esperado y lo real (unos pocos miles) es invisible. Midiendo el ahorro
    acumulado desde el inicio del año, ambas líneas arrancan en 0 y el eje Y va
    de 0 a lo que se espera ahorrar en todo el año, con lo que la desviación se
    ve con claridad.

    Cada serie incluye además el valor absoluto correspondiente (para tooltips)
    y `esperado_anual`, el ahorro previsto para el año completo (tope del eje)."""
    if datos_por_mes is None:
        datos_por_mes = resumen['datos_por_mes']

    mes_base = resumen['mes_base']

    def f(v):
        return float(v) if v is not None else None

    # Ahorro esperado acumulado (relativo al mes base) para cada mes 1..12.
    esperado_rel_liq = [None] * 12
    esperado_rel_pat = [None] * 12
    esperado_abs_liq = [None] * 12
    esperado_abs_pat = [None] * 12
    esperado_anual_liq = 0.0
    esperado_anual_pat = 0.0

    real_rel_liq = [None] * 12
    real_rel_pat = [None] * 12
    real_abs_liq = [f(datos_por_mes[m][0]) for m in range(1, 13)]
    real_abs_pat = [f(datos_por_mes[m][1]) for m in range(1, 13)]

    if mes_base:
        base_liq, base_pat = datos_por_mes[mes_base]
        base_liq = base_liq or Decimal('0')
        base_pat = base_pat or Decimal('0')

        esperado_rel_liq[mes_base - 1] = 0.0
        esperado_rel_pat[mes_base - 1] = 0.0
        esperado_abs_liq[mes_base - 1] = f(base_liq)
        esperado_abs_pat[mes_base - 1] = f(base_pat)

        acum_liq = Decimal('0')
        acum_pat = Decimal('0')
        for m in range(mes_base + 1, 13):
            dl, dp = _delta_esperado_mes(flujos_por_mes[m])
            acum_liq += dl
            acum_pat += dp
            esperado_rel_liq[m - 1] = f(acum_liq)
            esperado_rel_pat[m - 1] = f(acum_pat)
            esperado_abs_liq[m - 1] = f(base_liq + acum_liq)
            esperado_abs_pat[m - 1] = f(base_pat + acum_pat)
        esperado_anual_liq = f(acum_liq) or 0.0
        esperado_anual_pat = f(acum_pat) or 0.0

        # Real relativo = valor real − base (solo donde hay dato real).
        for i in range(12):
            if real_abs_liq[i] is not None:
                real_rel_liq[i] = real_abs_liq[i] - f(base_liq)
            if real_abs_pat[i] is not None:
                real_rel_pat[i] = real_abs_pat[i] - f(base_pat)

    hoy = datetime.date.today()
    mes_actual_idx = (hoy.month - 1) if año == hoy.year else None

    return {
        'meses': MESES_NOMBRES[1:],
        'mes_base_idx': (mes_base - 1) if mes_base else None,
        'mes_actual_idx': mes_actual_idx,
        'ultimo_real_idx': (resumen['ultimo_mes_con_datos'] - 1) if resumen['ultimo_mes_con_datos'] else None,
        'liquidez': {
            'esperado': esperado_rel_liq, 'real': real_rel_liq,
            'esperado_abs': esperado_abs_liq, 'real_abs': real_abs_liq,
            'esperado_anual': esperado_anual_liq,
        },
        'patrimonio': {
            'esperado': esperado_rel_pat, 'real': real_rel_pat,
            'esperado_abs': esperado_abs_pat, 'real_abs': real_abs_pat,
            'esperado_anual': esperado_anual_pat,
        },
    }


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
            if f.tipo_fondo in ('comun', 'ahorro'):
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


def _construir_tabla(hogar, año, flujos_por_mes, datos=None):
    datos = datos or DatosSaldos(hogar)
    fondos = list(FondoFamiliar.objects.filter(hogar=hogar, activo=True).order_by('orden', 'nombre'))
    hoy = datetime.date.today()
    meses_mostrados = list(range(1, min(hoy.month + 1, 13))) if año == hoy.year else list(range(1, 13))
    depositos = _depositos_del_hogar(hogar, datos)

    filas = []
    # Enero también tiene mes anterior: diciembre del año pasado, si se apuntó.
    prev_liquidez = None
    saldos_diciembre = saldos_del_mes(hogar, año - 1, 12, datos=datos)
    if saldos_diciembre:
        _, _, liq_dic, _ = celdas_del_mes(
            hogar, año - 1, 12, fondos=fondos, depositos=depositos, saldos=saldos_diciembre,
        )
        prev_liquidez = liq_dic if liq_dic > 0 else None
    for mes in meses_mostrados:
        celdas_fondos, celdas_depositos, liquidez_mes, patrimonio_mes = celdas_del_mes(
            hogar, año, mes, fondos=fondos, depositos=depositos,
            saldos=saldos_del_mes(hogar, año, mes, datos=datos),
        )

        # El ingreso del mes se DERIVA de Distribución (suma de ingresos reales
        # del mes, con los ajustes aplicados allí), no se introduce a mano.
        ingreso_mes = flujos_por_mes[mes]['ingreso_base_hogar']

        if prev_liquidez is not None and liquidez_mes > 0:
            ahorro_neto = liquidez_mes - prev_liquidez
        else:
            ahorro_neto = None

        if liquidez_mes > 0:
            prev_liquidez = liquidez_mes

        filas.append({
            'mes': mes,
            'mes_nombre': MESES_NOMBRES[mes],
            'celdas': celdas_fondos,
            'celdas_depositos': celdas_depositos,
            'ingreso_mes': ingreso_mes if ingreso_mes and ingreso_mes > 0 else None,
            'liquidez': liquidez_mes if liquidez_mes > 0 else None,
            'patrimonio': patrimonio_mes if patrimonio_mes > 0 else None,
            'ahorro_neto': ahorro_neto,
        })

    filas.reverse()
    return fondos, filas


def _estado_json(resumen, filas, grafico, analisis):
    """Serializa el estado recalculado para refrescar la vista sin recargar."""
    def f(valor):
        return float(valor) if valor is not None else None

    return {
        'resumen': {
            'liquidez_actual': f(resumen['liquidez_actual']),
            'patrimonio_financiero_actual': f(resumen['patrimonio_financiero_actual']),
            'crecimiento_liquidez_ytd': f(resumen['crecimiento_liquidez_ytd']),
            'crecimiento_patrimonio_ytd': f(resumen['crecimiento_patrimonio_ytd']),
            'tiene_enero': resumen['tiene_enero'],
            'ahorro_esperado_actual': f(resumen['ahorro_esperado_actual']),
            'patrimonio_esperado_actual': f(resumen['patrimonio_esperado_actual']),
            'diff_liquidez': f(resumen['diff_liquidez']),
            'diff_patrimonio': f(resumen['diff_patrimonio']),
            'comparacion_valida': resumen['comparacion_valida'],
            'mes_base_nombre': resumen['mes_base_nombre'],
            'ultimo_mes_nombre': resumen['ultimo_mes_nombre'],
        },
        'meses': {
            fila['mes']: {
                'liquidez': f(fila['liquidez']),
                'patrimonio': f(fila['patrimonio']),
                'ahorro_neto': f(fila['ahorro_neto']),
                'ingreso': f(fila['ingreso_mes']),
                # Cada saldo, para repintar los que se arrastran: apuntar o
                # borrar uno puede hacer que los demás del mes pasen a
                # arrastrarse o dejen de hacerlo.
                'saldos': {
                    c['fondo'].id: {
                        'valor': f(c['saldo_valor']),
                        'arrastrado_de': c.get('arrastrado_de') or '',
                    }
                    for c in fila['celdas'] if not c['auto_deposito']
                },
            }
            for fila in filas
        },
        'grafico': grafico,
        'analisis': analisis,
    }


def _calcular_estado_json(hogar, año):
    flujos_por_mes = _flujos_por_mes(hogar, año)
    datos = DatosSaldos(hogar)
    resumen = _calcular_resumen(hogar, año, flujos_por_mes, datos)
    datos_por_mes = resumen['datos_por_mes']
    _, filas = _construir_tabla(hogar, año, flujos_por_mes, datos)
    grafico = _serie_evolucion(hogar, año, flujos_por_mes, resumen, datos_por_mes)
    analisis = _analizar_ritmo(año, datos_por_mes, flujos_por_mes, resumen)
    return _estado_json(resumen, filas, grafico, analisis)


def _construir_tabla_propiedades(hogar, año):
    propiedades = list(Propiedad.objects.filter(hogar=hogar, activo=True).order_by('nombre'))
    hoy = datetime.date.today()
    meses_mostrados = list(range(1, min(hoy.month + 1, 13))) if año == hoy.year else list(range(1, 13))

    historial_qs = HistorialPropiedad.objects.filter(
        propiedad__hogar=hogar, año=año
    ).select_related('propiedad')
    hist_map = {(h.propiedad_id, h.mes): h for h in historial_qs}

    filas = []
    for mes in meses_mostrados:
        celdas = []
        total_neto = Decimal('0')
        tiene_datos = False
        for p in propiedades:
            h = hist_map.get((p.id, mes))
            deuda = h.deuda_hipotecaria if h else None
            if h:
                # Con hipoteca declarada, la deuda del mes es la del cuadro.
                del_cuadro = hipoteca_propiedad.deuda_fin_de_mes(p, año, mes)
                deuda = del_cuadro if del_cuadro is not None else deuda
            neto = (h.valor_mercado - deuda) if h else None
            if neto is not None:
                total_neto += neto
                tiene_datos = True
            celdas.append({
                'propiedad': p,
                'historial': h,
                'valor': h.valor_mercado if h else None,
                'deuda': deuda,
                'neto': neto,
            })
        filas.append({
            'mes': mes,
            'mes_nombre': MESES_NOMBRES[mes],
            'celdas': celdas,
            'total_neto': total_neto if tiene_datos else None,
        })

    filas.reverse()
    return propiedades, filas


def _ingresos_por_miembro(flujos_por_mes, año, hoy=None):
    """Ingreso neto REAL de cada miembro mes a mes, de enero hasta el mes en
    curso, para el gráfico pequeño de ingresos por persona.

    Solo cuenta lo que ya ha pasado: los meses futuros saldrían del
    presupuesto y el total del año sería una previsión, no lo ingresado. Se
    dejan como hueco para que las barras sigan alineadas con su mes.

    En los meses cerrados manda la foto del cierre (`cierres.py`), que guarda
    lo que ingresó cada uno: es exactamente lo que enseña Distribución para
    ese mes, con lo declarado tal cual. Solo si un mes no tuviera esa foto se
    cuadra con el total registrado, y aun así sin tocar lo declarado."""
    from finanzas.templatetags.custom_filters import color_usuario
    from .cierres import mes_cerrado, _cuadrar_ingresos

    hoy = hoy or datetime.date.today()
    if año > hoy.year:
        return {'miembros': [], 'total': Decimal('0'), 'num_meses': 0}
    ultimo_mes = hoy.month if año == hoy.year else 12

    por_uid = {}
    for mes in range(1, ultimo_mes + 1):
        flujo = flujos_por_mes.get(mes, {})
        datos = flujo.get('datos_miembros', [])
        suma = sum((dm['ingreso_base'] or Decimal('0') for dm in datos), Decimal('0'))
        registrado = flujo.get('ingreso_base_hogar')
        if (mes_cerrado(año, mes, hoy) and not flujo.get('detalle_congelado')
                and registrado is not None and suma > 0 and registrado != suma):
            datos = [dict(dm) for dm in datos]
            _cuadrar_ingresos({'datos_miembros': datos}, registrado)
        valores = {dm['miembro'].user.id: dm['ingreso_base'] or Decimal('0') for dm in datos}
        for dm in datos:
            user = dm['miembro'].user
            fila = por_uid.setdefault(user.id, {
                'nombre': user.first_name or user.username,
                'color': color_usuario(user.id),
                'meses': [None] * 12,
            })
            fila['meses'][mes - 1] = valores[user.id]

    filas = list(por_uid.values())
    if not filas:
        return {'miembros': [], 'total': Decimal('0'), 'num_meses': 0}
    maximo_mes = max((v for f in filas for v in f['meses'] if v is not None), default=Decimal('0'))
    total_hogar = sum((v for f in filas for v in f['meses'] if v is not None), Decimal('0'))
    for f in filas:
        f['total'] = sum((v for v in f['meses'] if v is not None), Decimal('0'))
        f['media'] = f['total'] / ultimo_mes
        f['pct'] = round(float(f['total'] / total_hogar * 100)) if total_hogar else 0
        f['barras'] = [
            {'mes': MESES_NOMBRES[i + 1], 'valor': v, 'futuro': v is None,
             'alto': round(float(v / maximo_mes * 100), 1) if v and maximo_mes else 0}
            for i, v in enumerate(f['meses'])
        ]
    filas.sort(key=lambda f: -f['total'])
    return {
        'miembros': filas, 'total': total_hogar, 'num_meses': ultimo_mes,
        'hasta_mes': MESES_COMPLETOS[ultimo_mes],
    }


@login_required
def vista_evolucion(request):
    profile, hogar = _get_hogar(request)
    if not hogar:
        messages.error(request, "Necesitas pertenecer a un hogar.")
        return redirect('dashboard')

    hoy = datetime.date.today()
    año = anio_valido(request.GET.get('año'))

    flujos_por_mes = _flujos_por_mes(hogar, año)
    datos = DatosSaldos(hogar)
    resumen = _calcular_resumen(hogar, año, flujos_por_mes, datos)
    datos_por_mes = resumen['datos_por_mes']
    fondos, filas = _construir_tabla(hogar, año, flujos_por_mes, datos)
    propiedades, filas_propiedades = _construir_tabla_propiedades(hogar, año)
    grafico = _serie_evolucion(hogar, año, flujos_por_mes, resumen, datos_por_mes)
    analisis = _analizar_ritmo(año, datos_por_mes, flujos_por_mes, resumen)
    años_disponibles = [hoy.year - 1, hoy.year, hoy.year + 1]
    ingresos_miembros = _ingresos_por_miembro(flujos_por_mes, año)

    return render(request, 'finanzas/evolucion/vista.html', {
        'hogar': hogar,
        'profile': profile,
        'resumen': resumen,
        'fondos': fondos,
        'filas': filas,
        'propiedades': propiedades,
        'filas_propiedades': filas_propiedades,
        'grafico': grafico,
        'analisis': analisis,
        'año_actual': año,
        'años': años_disponibles,
        'ingresos_miembros': ingresos_miembros,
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
                return JsonResponse({'ok': True, 'valor': None, 'estado': _calcular_estado_json(hogar, año)})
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
                return JsonResponse({'ok': True, 'valor': float(saldo), 'estado': _calcular_estado_json(hogar, año)})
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
        tipo_fondo = request.POST.get('tipo_fondo', 'ahorro')
        color = color_valido(request.POST.get('color'))
        cuenta = request.POST.get('cuenta_asociada', '').strip()

        if not nombre:
            messages.error(request, "El nombre es obligatorio.")
        else:
            max_orden = FondoFamiliar.objects.filter(hogar=hogar).count()
            FondoFamiliar.objects.get_or_create(
                hogar=hogar, nombre=nombre,
                defaults={
                    'tipo_fondo': tipo_fondo,
                    'color': color,
                    'cuenta_asociada': cuenta,
                    'orden': max_orden,
                }
            )
            messages.success(request, f"Fondo '{nombre}' creado.")

    return redirect('finanzas:vista_evolucion')