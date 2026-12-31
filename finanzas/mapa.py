"""El mapa del dinero de un mes: quién cobra, por qué cuentas pasa y dónde
acaba. Solo ordena lo que ya calculó `calcular_flujos` (o la foto de un mes
cerrado) para poder dibujarlo; aquí no se decide ningún importe."""
from decimal import Decimal

from .templatetags.custom_filters import color_usuario

_CERO = Decimal('0')
_NADA = Decimal('0.05')


def _nombre(dm):
    user = dm['miembro'].user
    return user.first_name or user.username


def ingresos_en_otras(dm, nombres):
    """Los ingresos de alguien que llegan a una cuenta que no es la suya."""
    filas = [(f['nombre'], f['importe'], f.get('cuenta_id')) for f in dm.get('por_fuente') or []]
    filas += [(f['fuente'], f.get('importe_mes') or _CERO, f.get('cuenta_id'))
              for f in dm.get('fuera_reparto') or []]
    return [{'nombre': n, 'importe': i, 'cuenta_id': c, 'cuenta': nombres[c]}
            for n, i, c in filas if c in nombres and i]


def mapa_del_dinero(datos):
    """Nodos, enlaces, avisos y transferencias, o None si es la foto de un mes
    que se cerró antes de que se guardara por dónde pasaba el dinero."""
    fas = datos['fondos_aportaciones']
    if any('entradas' not in fa or 'queda' not in fa for fa in fas):
        return None
    nombres = {fa['fondo'].id: fa['fondo'].nombre for fa in fas}
    id_de = {n: i for i, n in nombres.items()}
    enlaces, transferencias = {}, {}
    personas = {}
    nodos = []

    def une(origen, destino, importe):
        if origen != destino:
            enlaces[origen, destino] = enlaces.get((origen, destino), _CERO) + importe

    def transfiere(origen, destino, importe, quien, color, concepto, ahorro):
        t = transferencias.setdefault((origen, destino), {
            'origen': origen, 'destino': destino, 'quien': quien, 'color': color,
            'importe': _CERO, 'ahorro': _CERO, 'conceptos': []})
        t['importe'] += importe
        t['ahorro'] += ahorro
        if concepto and concepto not in t['conceptos']:
            t['conceptos'].append(concepto)

    for dm in datos['datos_miembros']:
        uid = dm['miembro'].user.id
        nodo = f'p{uid}'
        nombre = personas[uid] = _nombre(dm)
        cuenta = dm.get('cuenta')
        nodos.append({
            'id': nodo, 'tipo': 'persona', 'nombre': nombre, 'color': color_usuario(uid),
            'entra': dm.get('ingreso_total', dm['ingreso_base'] + (dm.get('ingreso_fuera') or _CERO)),
            'gastos': _CERO if cuenta else dm.get('gastos_en_cuenta') or _CERO,
            'queda': _CERO if cuenta else dm['queda_en_cuenta'],
        })
        for f in ingresos_en_otras(dm, nombres):
            une(nodo, f"c{f['cuenta_id']}", f['importe'])
        if not cuenta:
            for t in dm.get('transferencias') or []:
                if t['destino'] in id_de:
                    une(nodo, f"c{id_de[t['destino']]}", t['importe'])
                transfiere(nombre, t['destino'], t['importe'], '', color_usuario(uid), '',
                           t.get('ahorro') or _CERO)

    for fa in fas:
        fondo = fa['fondo']
        nodo = f'c{fondo.id}'
        if fa.get('cobra_uid') and fa.get('ingreso_nomina') is not None:
            une(f"p{fa['cobra_uid']}", nodo, sum(
                (e['importe'] for e in fa['entradas'] if e['clase'] == 'ingreso'), _CERO))
        for x in fa['salidas']:
            if x['destino'] in id_de:
                une(nodo, f"c{id_de[x['destino']]}", x['importe'])
                transfiere(fondo.nombre, x['destino'], x['importe'], fa.get('cobra') or '',
                           fondo.color, x.get('concepto', ''),
                           x['importe'] if x.get('ahorro') else _CERO)
        if fa['total_aportacion_base'] or fa['gastos_cubiertos'] or fa['total_cascada_saliente']:
            nodos.append({
                'id': nodo, 'tipo': 'cuenta', 'nombre': fondo.nombre, 'color': fondo.color,
                'entra': fa['total_aportacion_base'], 'gastos': fa['gastos_cubiertos'],
                'queda': fa['queda'],
            })

    enlaces = [{'de': a, 'a': b, 'importe': v} for (a, b), v in enlaces.items() if v > 0]

    # A qué altura del recorrido va cada uno: detrás de quien le manda dinero.
    nivel = {n['id']: 0 if n['tipo'] == 'persona' else 1 for n in nodos}
    for _ in nodos:   # con tantas vueltas como nodos basta, aunque haya un círculo
        for e in enlaces:
            if nivel[e['a']] <= nivel[e['de']] < len(nodos):
                nivel[e['a']] = nivel[e['de']] + 1
    usados = sorted(set(nivel.values()))
    for n in nodos:
        n['nivel'] = usados.index(nivel[n['id']])

    return {
        'dibujo': {
            'nodos': [{k: float(v) if isinstance(v, Decimal) else v for k, v in n.items()} for n in nodos],
            'enlaces': [dict(e, importe=float(e['importe'])) for e in enlaces],
        },
        'avisos': _avisos(datos, enlaces),
        'transferencias': list(transferencias.values()),
    }


def _avisos(datos, enlaces):
    """Lo que falta para que el mes cuadre, lo más gordo primero."""
    fas = datos['fondos_aportaciones']
    avisos = []

    def manda_a(origen):
        vistos, cola = set(), [origen]
        while cola:
            n = cola.pop()
            if n not in vistos:
                vistos.add(n)
                cola += [e['a'] for e in enlaces if e['de'] == n]
        return vistos

    for fa in sorted(fas, key=lambda x: x['queda']):
        falta = -fa['queda']
        if falta <= _NADA:
            continue
        aguas_abajo = manda_a(f"c{fa['fondo'].id}")
        # Solo una cuenta corriente a la que le sobre bastante: mandar desde
        # una hucha o desde donde cobra alguien es decisión suya.
        puede = [o for o in fas if getattr(o['fondo'], 'puede_pagar', o['fondo'].tipo_fondo == 'comun') and not o.get('cobra_uid')
                 and o['queda'] - (o.get('ingreso_aparte') or _CERO) >= falta
                 and f"c{o['fondo'].id}" not in aguas_abajo]
        avisos.append({
            'tipo': 'falta', 'cuenta': fa['fondo'], 'importe': falta,
            'desde': max(puede, key=lambda o: o['queda'])['fondo'] if puede else None,
        })
    for dm in datos['datos_miembros']:
        if not dm.get('cuenta') and (dm.get('gastos_en_cuenta') or _CERO) > 0:
            otras = {f['cuenta_id'] for f in ingresos_en_otras(
                dm, {fa['fondo'].id: fa['fondo'].nombre for fa in fas})}
            avisos.append({
                'tipo': 'sin_cobro', 'nombre': _nombre(dm), 'uid': dm['miembro'].user.id,
                'importe': dm['gastos_en_cuenta'],
                'cuenta': next((fa['fondo'] for fa in fas if fa['fondo'].id in otras), None)
                if len(otras) == 1 else None,
            })
    sin_cuenta = (datos.get('gastos_hogar_total') or _CERO) - sum(
        (fa.get('gastos_hogar_cubiertos') or _CERO for fa in fas), _CERO)
    if sin_cuenta > _NADA:
        avisos.append({'tipo': 'sin_cuenta', 'importe': sin_cuenta})
    return avisos
