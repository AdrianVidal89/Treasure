"""De qué cuenta es cada apunte, hasta cuándo está importada y si falta alguno.

Un extracto no dice de qué cuenta es, pero cada apunte trae su saldo, y el
saldo de uno es el punto de partida del siguiente. Siguiendo esa cadena salen
los TRAMOS: apuntes seguidos de una misma cuenta. Basta con decir una vez de
qué cuenta es un tramo; lo que se importe después lo hereda por continuidad.
Y si entre dos tramos de la misma cuenta el saldo da un salto, falta algo.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from .models import MovimientoBancario

CERO = Decimal('0')
UMBRAL = Decimal('1')      # por debajo son céntimos de intereses
DIAS_ENLACE = 45           # dos saldos iguales más separados no son el mismo
VENTANA = 75               # días hacia atrás que se miran en pantalla
DIAS_AL_DIA = 7


def tramos(movimientos):
    """Los tramos de `movimientos`, del más antiguo al más nuevo."""
    vistos, movs = set(), []
    for m in sorted(movimientos, key=lambda m: (m.fecha, m.pk)):
        if m.saldo is None or m.manual or m.es_parte:
            continue
        # El mismo apunte exportado en dos idiomas entra dos veces.
        clave = (m.fecha, m.importe, m.saldo)
        if clave not in vistos:
            vistos.add(clave)
            movs.append(m)

    padre = list(range(len(movs)))
    fondo = [m.fondo_id for m in movs]

    def raiz(i):
        while padre[i] != i:
            padre[i] = padre[padre[i]]
            i = padre[i]
        return i

    # Dos apuntes que tocan el mismo saldo en fechas cercanas son de la misma
    # cuenta. El cero no une: es el saldo de cualquier cuenta vacía.
    por_saldo = defaultdict(list)
    for i, m in enumerate(movs):
        for saldo in {m.saldo, m.saldo - m.importe}:
            if saldo:
                por_saldo[saldo].append(i)
    for indices in por_saldo.values():
        for a, b in zip(indices, indices[1:]):
            if (movs[b].fecha - movs[a].fecha).days > DIAS_ENLACE:
                continue
            ra, rb = raiz(a), raiz(b)
            if ra != rb and not (fondo[ra] and fondo[rb] and fondo[ra] != fondo[rb]):
                padre[rb] = ra
                fondo[ra] = fondo[ra] or fondo[rb]

    grupos = defaultdict(list)
    for i, m in enumerate(movs):
        grupos[raiz(i)].append(m)

    salida = []
    for r, lista in grupos.items():
        # Por cada saldo, cuántas veces se llega menos cuántas se sale: donde se
        # sale sin haber llegado empieza el tramo, y al revés, acaba.
        balance = defaultdict(int)
        for m in lista:
            balance[m.saldo] += 1
            balance[m.saldo - m.importe] -= 1
        inicios = [m.saldo - m.importe for m in lista if balance[m.saldo - m.importe] < 0]
        finales = [m.saldo for m in lista if balance[m.saldo] > 0]
        salida.append({
            'movimientos': lista, 'fondo_id': fondo[r],
            'desde': lista[0].fecha, 'hasta': lista[-1].fecha,
            'inicio': inicios[0] if inicios else lista[0].saldo - lista[0].importe,
            'fin': finales[-1] if finales else lista[-1].saldo,
        })
    return sorted(salida, key=lambda t: (t['desde'], t['hasta']))


def heredar(hogar):
    """Tras importar, cada apunte nuevo toma la cuenta del tramo al que sigue."""
    movs = list(MovimientoBancario.objects.filter(hogar=hogar, dividido_de__isnull=True, manual=False))
    if not any(m.fondo_id for m in movs):
        return
    todos = tramos(movs)
    # Un archivo con un hueco en medio son dos tramos: si el resto del archivo
    # es de una sola cuenta, este también.
    de_archivo = defaultdict(set)
    for t in todos:
        for m in t['movimientos']:
            if m.extracto_id and t['fondo_id']:
                de_archivo[m.extracto_id].add(t['fondo_id'])
    for t in todos:
        fondo = t['fondo_id']
        if not fondo:
            posibles = set()
            for m in t['movimientos']:
                posibles |= de_archivo.get(m.extracto_id, set())
            fondo = posibles.pop() if len(posibles) == 1 else None
        if fondo:
            _poner(hogar, t, fondo)


def _poner(hogar, tramo, fondo_id):
    ids = [m.pk for m in tramo['movimientos']]
    MovimientoBancario.objects.filter(hogar=hogar, pk__in=ids).exclude(
        fondo_id=fondo_id).update(fondo_id=fondo_id)


def nombrar(hogar, mov, fondo):
    """El tramo de `mov` es de esta cuenta. Devuelve cuántos apuntes tiene."""
    movs = list(MovimientoBancario.objects.filter(hogar=hogar, dividido_de__isnull=True, manual=False))
    for t in tramos(movs):
        if any(m.pk == mov.pk for m in t['movimientos']):
            _poner(hogar, t, fondo.pk)
            return len(t['movimientos'])
    return 0


def estado(todos, fondos, hasta):
    """Las cuentas a fecha `hasta`: último día importado, huecos y sin nombre."""
    desde = hasta - timedelta(days=VENTANA)
    # Lo anterior sirve para enlazar; avisar, solo de lo que toca a este mes.
    del_mes = hasta.replace(day=1)
    nombres = {f.pk: f for f in fondos}
    por_fondo, sin_nombre = defaultdict(list), []
    for t in tramos([m for m in todos if desde <= m.fecha <= hasta]):
        if t['fondo_id'] in nombres:
            por_fondo[t['fondo_id']].append(t)
        elif t['hasta'] >= del_mes and sum((abs(m.importe) for m in t['movimientos']), CERO) >= UMBRAL:
            sin_nombre.append({**t, 'id': t['movimientos'][-1].pk, 'num': len(t['movimientos'])})

    cuentas, huecos = [], []
    for pk, lista in por_fondo.items():
        ultimo = max(lista, key=lambda t: t['hasta'])
        cuentas.append({
            'fondo': nombres[pk], 'hasta': ultimo['hasta'],
            'atrasada': (hasta - ultimo['hasta']).days > DIAS_AL_DIA,
        })
        for a, b in zip(lista, lista[1:]):
            salto = b['inicio'] - a['fin']
            if b['desde'] >= del_mes and b['desde'] >= a['hasta'] and abs(salto) >= UMBRAL:
                huecos.append({'fondo': nombres[pk], 'importe': salto, 'desde': a['hasta'], 'hasta': b['desde']})
    return {
        'cuentas': sorted(cuentas, key=lambda c: c['hasta']),
        'atrasadas': [c for c in cuentas if c['atrasada']],
        'huecos': huecos, 'sin_nombre': sin_nombre,
    }
