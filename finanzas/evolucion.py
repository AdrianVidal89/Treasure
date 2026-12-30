"""Evolución en una VENTANA de meses, no en un año natural.

La pantalla miraba siempre de enero a diciembre: el 1 de enero el gráfico, las
medias y la lista de meses se quedaban vacíos aunque detrás hubiera un año
entero de datos. Aquí los meses se numeran seguidos (`t = año · 12 + mes − 1`),
así que diciembre y enero son vecinos como cualquier otro par, y un año natural
es solo otra ventana.

Toda ventana son trece puntos: el primero es la REFERENCIA (hace doce meses, o
el diciembre anterior) y los otros doce, el periodo. Así «lo que ha cambiado en
doce meses» son doce meses de verdad.

Tres lecturas de lo que se tiene, de menos a más:

  · liquidez    cuentas, ahorro y depósitos;
  · patrimonio  lo anterior y lo invertido (patrimonio FINANCIERO);
  · total       lo anterior y las casas, a su valor menos lo que se debe.
"""
import datetime
from decimal import Decimal

from . import hipoteca_propiedad
from .models import FondoFamiliar, HistorialPropiedad, Propiedad
from .peticion import ANIO_MAX, ANIO_MIN

CERO = Decimal('0')
METRICAS = ('liquidez', 'patrimonio', 'total')
MESES = ['', 'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
         'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']


def t_de(año, mes):
    return año * 12 + mes - 1


def de_t(t):
    """(año, mes) de un mes numerado."""
    return t // 12, t % 12 + 1


def corto(t):
    año, mes = de_t(t)
    return f'{MESES[mes][:3]} {año}'


class Ventana:
    """Los trece meses que se miran. `año` es None en los últimos 12 meses."""

    def __init__(self, año=None, hoy=None):
        hoy = hoy or datetime.date.today()
        self.hoy_t = t_de(hoy.year, hoy.month)
        self.año = año
        fin = t_de(año, 12) if año else self.hoy_t
        self.ts = list(range(fin - 12, fin + 1))

    @classmethod
    def de_peticion(cls, valor, hoy=None):
        """La de la URL: un año que ya haya empezado, o los últimos 12 meses
        (también si lo escrito no es un año)."""
        hoy = hoy or datetime.date.today()
        try:
            año = int(valor)
        except (TypeError, ValueError):
            año = None
        if año is not None and not (ANIO_MIN <= año <= min(ANIO_MAX, hoy.year)):
            año = None
        return cls(año, hoy)

    @property
    def pasados(self):
        """Los que ya han llegado (el mes en curso incluido)."""
        return [t for t in self.ts if t <= self.hoy_t]


def flujos_de(hogar, ts):
    """{t: flujo} con la regla de los meses cerrados, leyendo una vez el hogar
    aunque la ventana cruce de año."""
    from .cierres import flujos_del_anio
    from .distribucion import DatosReparto

    datos = DatosReparto(hogar)
    por_año = {}
    for t in ts:
        año, mes = de_t(t)
        por_año.setdefault(año, []).append(mes)
    return {
        t_de(año, mes): flujo
        for año, meses in por_año.items()
        for mes, flujo in flujos_del_anio(hogar, año, meses=meses, datos=datos).items()
    }


# ── Las casas ────────────────────────────────────────────────────────────────

class Casas:
    """Lo que valen las casas, netas de hipoteca, en cualquier mes.

    Nadie tasa su casa cada mes: un mes sin apuntar vale lo último que se
    apuntó, y los de antes de la primera tasación, esa primera. Se marca
    (`valor_de`) para que se vea que es un dato de otro mes. Lo que se debe no
    se arrastra si la hipoteca está declarada: sale de su cuadro. Antes de
    comprarla, la casa no existe."""

    def __init__(self, hogar, hoy=None):
        self.hoy = hoy or datetime.date.today()
        self.propiedades = list(
            Propiedad.objects.filter(hogar=hogar, activo=True).order_by('nombre'))
        self.historial = {}
        for h in HistorialPropiedad.objects.filter(
                propiedad__in=self.propiedades).order_by('año', 'mes'):
            self.historial.setdefault(h.propiedad_id, {})[t_de(h.año, h.mes)] = h

    def _celda(self, p, t):
        apuntes = self.historial.get(p.id, {})
        compra = t_de(p.fecha_compra.year, p.fecha_compra.month)
        h = apuntes.get(t)
        if h is None and t < compra:
            return None
        if t == t_de(self.hoy.year, self.hoy.month):
            # Hoy, lo mismo que dicen Propiedades y el inicio.
            return {'propiedad': p, 'valor': p.valor_actual, 'deuda': p.deuda_actual,
                    'neto': p.patrimonio_neto, 'apuntado': h is not None, 'valor_de': ''}
        if t > t_de(self.hoy.year, self.hoy.month):
            # Lo que viene: al valor de hoy (nadie sabe lo que subirá) y con
            # la hipoteca bajando según su cuadro.
            deuda = hipoteca_propiedad.deuda_fin_de_mes(p, *de_t(t))
            if deuda is None:
                deuda = p.deuda_actual
            return {'propiedad': p, 'valor': p.valor_actual, 'deuda': deuda,
                    'neto': p.valor_actual - deuda, 'apuntado': False, 'valor_de': ''}
        de = t
        if h is None:
            if not apuntes:
                return None
            previos = [x for x in apuntes if x < t]
            de = max(previos) if previos else min(apuntes)
            h = apuntes[de]
        deuda = hipoteca_propiedad.deuda_fin_de_mes(p, *de_t(t))
        if deuda is None:
            deuda = h.deuda_hipotecaria
        return {'propiedad': p, 'valor': h.valor_mercado, 'deuda': deuda,
                'neto': h.valor_mercado - deuda, 'apuntado': de == t,
                'valor_de': '' if de == t else corto(de)}

    def del_mes(self, t):
        return [c for c in (self._celda(p, t) for p in self.propiedades) if c]

    def compras(self, ts):
        """{t: [nombres]} de las compradas en esos meses."""
        salida = {}
        for p in self.propiedades:
            t = t_de(p.fecha_compra.year, p.fecha_compra.month)
            if t in ts:
                salida.setdefault(t, []).append(p.nombre)
        return salida


# ── La lectura de la ventana ─────────────────────────────────────────────────

def _valores(hogar, ts, datos, casas):
    """{t: {metrica: valor|None}} y el último mes con saldos (o None).

    Un mes sin ningún saldo apuntado no tiene cifra, ni siquiera la de las
    casas: un total sin las cuentas no sería un total."""
    from .views_evolucion import (
        _fecha_corte_mes, _saldos_liquidez_patrimonio, saldos_del_mes,
        valor_depositos_hogar,
    )
    con_saldo = {t_de(s.año, s.mes) for s in datos.saldos}
    if not con_saldo and datos.depositos:
        # Quien solo tiene depósitos no apunta nada: se valoran solos. Con
        # cuentas, en cambio, un mes con solo los depósitos sería una caída.
        con_saldo = {t for t in ts if valor_depositos_hogar(
            hogar, _fecha_corte_mes(*de_t(t)), datos=datos)}
    ultimo = max((t for t in ts if t in con_saldo), default=None)
    valores = {}
    for t in ts:
        if t not in con_saldo:
            valores[t] = dict.fromkeys(METRICAS)
            continue
        año, mes = de_t(t)
        # Sin saldo apuntado, una cartera vale su precio de mercado: solo se
        # sabe el de hoy, así que solo en el último mes.
        liquidez, patrimonio = _saldos_liquidez_patrimonio(
            saldos_del_mes(hogar, año, mes, datos=datos), hogar=hogar,
            fecha_depositos=_fecha_corte_mes(año, mes),
            incluir_mercado=t == ultimo, datos=datos)
        valores[t] = {
            'liquidez': liquidez, 'patrimonio': patrimonio,
            'total': patrimonio + sum((c['neto'] for c in casas.del_mes(t)), CERO),
        }
    return valores, ultimo


def _plan(ts, valores, flujos, metrica):
    """Dónde decía el presupuesto que se estaría, desde el primer mes con
    datos. El total no tiene: el presupuesto no sabe lo que valdrá una casa."""
    base = next((t for t in ts if valores[t][metrica] is not None), None)
    if metrica == 'total' or base is None:
        return {}
    from .views_evolucion import _delta_esperado_mes
    acumulado = valores[base][metrica]
    plan = {base: acumulado}
    for t in ts:
        if t > base:
            acumulado += _delta_esperado_mes(flujos[t])[0 if metrica == 'liquidez' else 1]
            plan[t] = acumulado
    return plan


MESES_PREVISTOS = 12


def prever(hogar, lectura):
    """Lo que se espera tener cada mes, hasta dentro de un año.

    Parte del último mes con saldos y suma, mes a mes, lo que Distribución
    dice que quedará: con sus pagas extra, sus gastos de una vez al año y los
    ingresos que cambian. En el total, además, lo que baja la hipoteca; las
    casas siguen valiendo lo de hoy. Solo mirando los últimos 12 meses: un año
    natural se lee tal como fue. Devuelve [] si no hay de dónde partir."""
    from .views_evolucion import _delta_esperado_mes

    v, base_t = lectura['ventana'], lectura['saldos_de']
    if v.año or base_t is None:
        return []
    base = lectura['metricas']
    ts = list(range(base_t + 1, v.hoy_t + MESES_PREVISTOS + 1))
    flujos = flujos_de(hogar, ts)
    casas = lectura['casas']
    # Una casa comprada después de esos saldos aún no se ha descontado de las
    # cuentas: contarla sería tener la casa y también el dinero.
    ids = {c['propiedad'].id for c in casas.del_mes(base_t)}

    def neto(t):
        return sum((c['neto'] for c in casas.del_mes(t) if c['propiedad'].id in ids), CERO)

    liquidez, patrimonio = base['liquidez']['valor'], base['patrimonio']['valor']
    filas = []
    for t in ts:
        mas_liquidez, mas_patrimonio = _delta_esperado_mes(flujos[t])
        liquidez += mas_liquidez
        patrimonio += mas_patrimonio
        filas.append({
            't': t, 'año': t // 12, 'mes': t % 12 + 1, 'nombre': corto(t),
            'queda': mas_patrimonio, 'liquidez': liquidez,
            'patrimonio': patrimonio, 'total': patrimonio + neto(t),
        })
    return filas


def _frase_prevision(metrica, lectura, prevision):
    if not prevision:
        return ''
    fin, hoy = prevision[-1], lectura['metricas'][metrica]['valor']
    cambio = fin[metrica] - hoy
    detalle = {
        'liquidez': '',
        'patrimonio': ' Las inversiones, sin contar lo que suban o bajen.',
        'total': ' Las casas, a su valor de hoy y con la hipoteca bajando.',
    }[metrica]
    año, mes = de_t(fin['t'])
    return (f'Si se cumple Distribución, en {MESES[mes]} de {año} habrá {_euros(fin[metrica])}, '
            f'{_euros(abs(cambio))} {"más" if cambio >= 0 else "menos"} que ahora.{detalle}')


def _euros(v):
    from .templatetags.custom_filters import euro
    return euro(v, 0)


def _frase(metrica, resumen, compras, casas_neto):
    if metrica == 'total':
        return f'De ello, {_euros(casas_neto)} son las casas, ya sin lo que se debe.' if casas_neto else ''
    partes = []
    diferencia = resumen['frente_al_plan']
    if diferencia is not None:
        partes.append(f'{_euros(abs(diferencia))} por '
                      f'{"encima" if diferencia >= 0 else "debajo"} de lo que decía el presupuesto.')
    if compras:
        nombres = ' y '.join(n for t in sorted(compras) for n in compras[t])
        partes.append(f'Ahí dentro está la compra de {nombres} ({corto(max(compras))}): '
                      'ese dinero no se ha ido, se ve en Patrimonio total.')
    return ' '.join(partes)


def leer(hogar, ventana, datos=None, flujos=None):
    """Todo lo que enseña Evolución de esa ventana, menos las tarjetas."""
    from .analisis_evolucion import analizar_ventana
    from .views_evolucion import DatosSaldos

    datos = datos or DatosSaldos(hogar)
    casas = Casas(hogar)
    flujos = flujos if flujos is not None else flujos_de(hogar, ventana.ts[1:])
    valores, ultimo = _valores(hogar, ventana.pasados, datos, casas)
    for t in ventana.ts:
        valores.setdefault(t, dict.fromkeys(METRICAS))

    # Lo que se tiene: el último mes con saldos de la ventana. Mirando los
    # últimos 12 meses, si no hay ninguno, el último que se conozca.
    actual_t, actual = ultimo, valores.get(ultimo)
    if ultimo is None and ventana.año is None:
        previo = datos.ultimo_mes_con_saldos(*de_t(ventana.hoy_t))
        if previo:
            actual_t = t_de(*previo)
            actual = _valores(hogar, [actual_t], datos, casas)[0][actual_t]

    compras = casas.compras(ventana.pasados[1:])
    casas_neto = sum((c['neto'] for c in casas.del_mes(actual_t)), CERO) if actual_t else CERO
    metricas = {}
    for m in METRICAS:
        serie = [valores[t][m] for t in ventana.ts]
        plan = _plan(ventana.ts, valores, flujos, m)
        base = next((t for t in ventana.ts if valores[t][m] is not None), None)
        medible = base is not None and ultimo > base
        r = {
            'valor': actual[m] if actual else None,
            'cambio': valores[ultimo][m] - valores[base][m] if medible else None,
            'desde': '' if not medible else (
                'en 12 meses' if ultimo - base == 12 else f'desde {corto(base)}'),
            'frente_al_plan': valores[ultimo][m] - plan[ultimo] if medible and ultimo in plan else None,
        }
        r['frase'] = _frase(m, r, compras, casas_neto)
        r['serie'] = serie
        r['plan'] = [plan.get(t) for t in ventana.ts]
        metricas[m] = r

    analisis = analizar_ventana(
        {t: (v['liquidez'], v['patrimonio']) for t, v in valores.items()},
        flujos, ventana.pasados,
        base_liquidez=metricas['liquidez']['valor'] or CERO,
        base_patrimonio=metricas['patrimonio']['valor'] or CERO,
        excluir=set(compras),
    )
    analisis['sin_contar'] = [
        f'{corto(t)}, por la compra de {" y ".join(n)}' for t, n in sorted(compras.items())]

    return {
        'ventana': ventana, 'datos': datos, 'casas': casas, 'flujos': flujos,
        'valores': valores, 'compras': compras, 'metricas': metricas,
        'analisis': analisis, 'saldos_de': actual_t,
    }


def grafico(lectura, prevision=()):
    """Las series, listas para el navegador. Con previsión, el eje sigue más
    allá de hoy y su línea sale del último saldo que se conoce."""
    v = lectura['ventana']
    ts = v.ts + [p['t'] for p in prevision if p['t'] > v.ts[-1]]
    previsto = {p['t']: p for p in prevision}

    def f(x):
        return float(x) if x is not None else None

    def serie(m, r):
        esperado = {t: p[m] for t, p in previsto.items()}
        if previsto:
            esperado[lectura['saldos_de']] = r['valor']
        cola = [None] * (len(ts) - len(v.ts))
        return {'real': [f(x) for x in r['serie']] + cola, 'plan': [f(x) for x in r['plan']] + cola,
                'previsto': [f(esperado.get(t)) for t in ts],
                'frase': r['frase'], 'frase_prevista': _frase_prevision(m, lectura, prevision)}

    return {
        'meses': [{'corto': MESES[de_t(t)[1]][:3], 'largo': f'{MESES[de_t(t)[1]]} {de_t(t)[0]}',
                   'año': de_t(t)[0]} for t in ts],
        'compras': [' y '.join(lectura['compras'].get(t, [])) for t in ts],
        # Meses en los que alguna casa va con el valor de otro mes.
        'estimado': [
            t <= v.hoy_t and any(c['valor_de'] for c in lectura['casas'].del_mes(t)) for t in ts],
        **{m: serie(m, r) for m, r in lectura['metricas'].items()},
    }


def meses(hogar, lectura):
    """Las tarjetas mes a mes, de la más nueva a la más vieja."""
    from .views_evolucion import _depositos_del_hogar, celdas_del_mes, saldos_del_mes

    v, datos, valores = lectura['ventana'], lectura['datos'], lectura['valores']
    todos = list(FondoFamiliar.objects.filter(hogar=hogar).order_by('orden', 'nombre'))
    depositos = _depositos_del_hogar(hogar, datos)

    filas = []
    for t in v.pasados:
        referencia = t == v.ts[0]
        sin_datos = valores[t]['liquidez'] is None
        if referencia and (v.año or sin_datos):
            continue
        año, mes = de_t(t)
        saldos = saldos_del_mes(hogar, año, mes, datos=datos)
        # Una cuenta archivada sigue contando en los meses en que tuvo dinero.
        con_dinero = {s.fondo_id for s in saldos if s.saldo}
        celdas, celdas_depositos, _, _ = celdas_del_mes(
            hogar, año, mes, depositos=depositos, saldos=saldos,
            fondos=[f for f in todos if f.activo or f.id in con_dinero])
        # Con un mes por apuntar, a la vista las cuentas que tenían dinero y
        # con cuánto; las vacías, plegadas.
        previo = datos.ultimo_mes_con_saldos(*de_t(t - 1)) if sin_datos else None
        previos = {s.fondo_id: s.saldo for s in saldos_del_mes(hogar, *previo, datos=datos)} if previo else {}
        for c in celdas:
            c['antes'] = previos.get(c['fondo'].id) or None
            c['vacia'] = bool((previos or not sin_datos) and not c['saldo_valor'] and not c['antes'])
        antes = valores.get(t - 1)
        flujo = lectura['flujos'].get(t)
        filas.append({
            't': t, 'año': año, 'mes': mes, 'nombre': f'{MESES[mes].capitalize()} {año}',
            'en_curso': t == v.hoy_t, 'sin_datos': sin_datos,
            'previo': corto(t_de(*previo)) if previo else '',
            'celdas': [c for c in celdas if not c['vacia']],
            'vacias': [c for c in celdas if c['vacia']],
            'celdas_depositos': [c for c in celdas_depositos if c['valor']],
            'casas': lectura['casas'].del_mes(t),
            'ingreso': (flujo['ingreso_base_hogar'] or None) if flujo else None,
            'compras': lectura['compras'].get(t, []),
            'cifras': [{
                'metrica': m, 'valor': valores[t][m],
                'cambio': valores[t][m] - antes[m]
                if not sin_datos and antes and antes[m] is not None else None,
            } for m in METRICAS],
        })
    filas.reverse()
    return filas


def años_con_datos(datos, hoy=None):
    """Los años que se pueden elegir: del primero con saldos al de hoy, y uno
    antes, para quien quiera apuntar hacia atrás."""
    hoy = hoy or datetime.date.today()
    primero = min((s.año for s in datos.saldos if s.año >= ANIO_MIN), default=hoy.year)
    return list(range(hoy.year, max(min(primero, hoy.year) - 1, ANIO_MIN) - 1, -1))
