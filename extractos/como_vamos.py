"""«Cómo vamos»: cuánto queda para el día a día y en qué partida se va.

No calcula ningún gasto: ordena lo que ya ha calculado el panel del mes. Los
recibos (fijos y anuales) van aparte, porque no son dinero que uno decida
gastar esta semana; si se pasan, ese exceso sí se resta de lo que queda.
"""
import calendar
import re
from datetime import date
from decimal import Decimal

from finanzas.models import ETIQUETAS_TIPO, FondoFamiliar, SaldoRealFondo

from . import cuentas

CERO = Decimal('0')
DIA_A_DIA = ('variable', 'discrecional')
# Puntos por delante del calendario a partir de los que una partida avisa.
MARGEN = 20
_CAJERO = re.compile(r'cajero|reintegro|retirada de efectivo|disposicion de efectivo|cash withdrawal|\batm\b', re.I)


def _fila(nombre, gastado, limite, transcurrido, **extra):
    limite = limite or CERO
    pct = float(gastado / limite * 100) if limite > 0 else 0
    if limite <= 0:
        estado = 'sin'
    elif gastado - limite >= 1:
        estado = 'mal'
    elif transcurrido < 100 and gastado > 0 and pct > transcurrido + MARGEN:
        estado = 'ojo'
    else:
        estado = 'bien'
    return {'nombre': nombre, 'gastado': gastado, 'limite': limite, 'queda': limite - gastado,
            'exceso': max(gastado - limite, CERO) if limite > 0 else CERO,
            'pct': pct, 'ancho': round(min(max(pct, 0), 100), 1), 'estado': estado, **extra}


def construir(hogar, todos, anio, mes, bloques, declaradas, limite_bloque, limite_categoria, techos, efectivo=None):
    hoy = date.today()
    dias = calendar.monthrange(anio, mes)[1]
    en_curso = (anio, mes) == (hoy.year, hoy.month)
    fin = date(anio, mes, dias)
    if (anio, mes) > (hoy.year, hoy.month):
        return None
    transcurrido = hoy.day / dias * 100 if en_curso else 100
    por_tipo = {b['tipo']: b for b in bloques}

    filas = []
    for tipo in DIA_A_DIA:
        gastado = {c['id']: c for c in por_tipo.get(tipo, {}).get('categorias', [])}
        nombres = {p.categoria_id: p.categoria.nombre for p in declaradas
                   if p.categoria_id and p.tipo_bloque == tipo}
        nombres.update({pk: c['nombre'] for pk, c in gastado.items()})
        if tipo in techos:
            filas.append(_fila(ETIQUETAS_TIPO[tipo], por_tipo.get(tipo, {}).get('medido', CERO),
                               limite_bloque.get(tipo), transcurrido, bloque=tipo))
        for pk, nombre in nombres.items():
            limite = limite_categoria.get(pk, CERO)
            # Con un techo para el bloque entero, sus categorías no tienen límite
            # que enseñar: ya cuentan en la fila del bloque.
            if tipo in techos and not limite:
                continue
            filas.append(_fila(nombre, gastado[pk]['medido'] if pk in gastado else CERO,
                               limite, transcurrido, categoria=pk, dentro=tipo in techos))
    sueltos = por_tipo.get('sin', {}).get('medido', CERO)
    if sueltos > 0:
        filas.append(_fila('Sin categorizar', sueltos, CERO, transcurrido, categoria='sin'))
    # El efectivo que falta por apuntar ya no está: sin restarlo, la cifra
    # grande diría que queda un dinero que se ha gastado.
    en_mano = efectivo['falta'] if efectivo else CERO
    if en_mano:
        filas.append(_fila('Efectivo sin apuntar', en_mano, CERO, transcurrido, efectivo=True))
    # Lo pasado primero, luego lo que no tiene límite y al final lo que va bien.
    orden = {'mal': 0, 'ojo': 1, 'sin': 2, 'bien': 3}
    filas.sort(key=lambda x: (orden[x['estado']], -x['exceso'], -x['pct'], -x['gastado']))

    limite = sum((limite_bloque.get(t, CERO) for t in DIA_A_DIA), CERO)
    gastado = sueltos + en_mano + sum((por_tipo[t]['medido'] for t in DIA_A_DIA if t in por_tipo), CERO)
    fijo = por_tipo.get('fijo', {})
    recibos = _fila('Recibos fijos', fijo.get('medido', CERO), limite_bloque.get('fijo'), 100)
    queda = limite - gastado - recibos['exceso']
    quedan_dias = (fin - hoy).days + 1 if en_curso else 0
    return {
        'hay': limite > 0,
        'en_curso': en_curso, 'dia': hoy.day if en_curso else dias, 'dias': dias, 'fin': fin,
        'transcurrido': round(transcurrido, 1), 'quedan_dias': quedan_dias,
        'queda': queda, 'queda_abs': abs(queda), 'limite': limite, 'gastado': gastado,
        'por_semana': queda * 7 / quedan_dias if queda > 0 and quedan_dias > 7 else None,
        'filas': filas, 'recibos': recibos,
        'aparte': _aparte(hogar, todos, anio, mes),
        'efectivo': efectivo,
        'cuentas': cuentas.estado(
            todos, FondoFamiliar.objects.filter(hogar=hogar, activo=True), min(fin, hoy)),
        'elegibles': [f for f in FondoFamiliar.objects.filter(hogar=hogar, activo=True, tipo_fondo='comun')
                      if f.producto != 'efectivo'],
    }


def _aparte(hogar, todos, anio, mes):
    """Lo que va fuera del mes (una obra, un bautizo), con su presupuesto."""
    salida = []
    for e in hogar.etiquetas.filter(aparte=True):
        suyos = [m for m in todos if m.cuenta_como_gasto
                 and (e in m.etiquetas.all() or (m.es_parte and e in _del_padre(m)))]
        total = sum((-m.importe_neto for m in suyos), CERO)
        del_mes = sum((-m.importe_neto for m in suyos if (m.fecha.year, m.fecha.month) == (anio, mes)), CERO)
        if del_mes or (e.presupuesto and total < e.presupuesto):
            salida.append({**_fila(e.nombre, total, e.presupuesto, 100), 'etiqueta': e, 'del_mes': del_mes})
    return salida


def _del_padre(m):
    cache = getattr(m.dividido_de, '_prefetched_objects_cache', {})
    return cache['etiquetas'] if 'etiquetas' in cache else m.dividido_de.etiquetas.all()


def efectivo_sin_apuntar(hogar, todos, anio, mes):
    """El efectivo que se ha ido y no está apuntado, según los saldos de Evolución."""
    antes = (anio - 1, 12) if mes == 1 else (anio, mes - 1)
    saldos = {}
    for s in SaldoRealFondo.objects.filter(
            fondo__hogar=hogar, fondo__producto='efectivo', fondo__activo=True, año__in={anio, antes[0]}):
        saldos.setdefault(s.fondo_id, {})[(s.año, s.mes)] = s.saldo
    pares = [(s[antes], s[(anio, mes)]) for s in saldos.values() if antes in s and (anio, mes) in s]
    if not pares:
        return None
    del_mes = [m for m in todos if (m.fecha.year, m.fecha.month) == (anio, mes) and not m.es_parte]
    sacado = sum((-m.importe for m in del_mes if m.importe < 0 and not m.manual and m.es_neutro
                  and _CAJERO.search(m.concepto)), CERO)
    apuntado = sum((-m.importe for m in del_mes if m.manual and m.importe < 0), CERO)
    ido = sum((a - b for a, b in pares), CERO) + sacado
    if ido - apuntado < 1:
        return None
    return {'ido': ido, 'apuntado': apuntado, 'falta': ido - apuntado}
