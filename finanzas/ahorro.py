"""Lo que sobra en el mes, y cuánto de eso se manda a ahorrar.

    ahorro (lo que sobra) = ingresos − gastos

se desglosa por el sitio en el que acaba cada euro. Un destino es ahorro si el
dinero llegó con un envío marcado «para ahorrar»; el tipo de fondo no lo
decide. `apartado` es lo que suman esos, y `sin_destino`, lo demás.

Funciona igual con un flujo en vivo y con la foto de un mes cerrado: solo
usa claves que guardan las dos (ver `cierres.CLAVES_DETALLE`).
"""

from decimal import Decimal

_CERO = Decimal('0')
_CENT = Decimal('0.01')

# Cómo se enseña cada clase de destino.
CLASES = {
    'ahorro': 'Ahorro',
    'inversion': 'Inversión',
    'colchon': 'Se queda en una cuenta',
    'en_cuenta': 'Se queda en la cuenta de cada uno',
    'aparte': 'No se reparte',
    'sin_fondo': 'Gastos que no paga ningún fondo',
    'falta': 'Falta por cubrir',
}


def _attr(obj, nombre, defecto=''):
    if isinstance(obj, dict):
        return obj.get(nombre, defecto)
    return getattr(obj, nombre, defecto)


def sale_de_liquidez(d):
    """Lo que el mes manda a inversión y deja de ser dinero disponible: todo,
    menos lo que va a un fondo marcado como disponible. La marca es la de hoy
    también en los meses cerrados, igual que los saldos con los que se compara."""
    total = d['total_inversion']
    disponibles = d.get('fondos_disponibles')
    if disponibles:
        total -= sum(((fa.get('total_aportacion_neta') or _CERO) - (fa.get('ingreso_aparte') or _CERO)
                      for fa in d.get('fondos_aportaciones') or []
                      if _attr(fa.get('fondo'), 'id', None) in disponibles), _CERO)
    return total


def desglose_ahorro(d):
    """Devuelve el ahorro del mes y a dónde va cada euro.

    `destinos` suma exactamente el ahorro: lo que va a cada fondo de ahorro o
    inversión, lo que sobra en un fondo de gastos, lo que se queda en la
    cuenta de alguien, y en negativo los gastos que no tienen fondo (se
    pagarán de alguno de esos sitios) o lo que falta para cubrir un fondo.

    Lo que entra es TODO lo que entra, también lo que no se reparte (el
    alquiler que se lleva aparte): no se distribuye, pero es dinero del hogar
    que no se gasta, y se enseña como un destino más.
    """
    fuera = d.get('total_fuera_reparto_mes')
    if fuera is None:
        # Fotos de meses cerrados antes de guardar lo del mes.
        fuera = d.get('total_fuera_reparto') or _CERO
    ingreso = (d.get('ingreso_base_hogar') or _CERO) + fuera
    gastos = d.get('total_gastos_all') or _CERO
    ahorro = ingreso - gastos

    destinos = []
    for i in d.get('ingresos_fuera_reparto') or []:
        importe = i.get('importe_mes', i.get('importe')) or _CERO
        if abs(importe) < _CENT:
            continue
        destinos.append({
            'nombre': f"{i.get('fuente', 'Ingreso')} de {i.get('miembro', '')}".strip(),
            'color': '', 'cuenta': '',
            'clase': 'aparte',
            'importe': importe,
        })
    for r in d.get('ahorro_reservas') or []:
        destinos.append({'nombre': r['nombre'], 'color': r.get('color') or '', 'cuenta': '',
                         'clase': 'ahorro', 'ahorro': True, 'importe': r['importe']})
    cubiertos = _CERO
    for fa in d.get('fondos_aportaciones') or []:
        fondo = fa.get('fondo')
        tipo = _attr(fondo, 'tipo_fondo', 'comun')
        # Lo que no se reparte también está en la cuenta, pero ya se ha contado.
        neta = (fa.get('total_aportacion_neta') or _CERO) - (fa.get('ingreso_aparte') or _CERO)
        cub = fa.get('gastos_cubiertos') or _CERO
        # Un fondo puede pagar también gastos personales: esos no son de los
        # del hogar que se buscan abajo como «sin fondo».
        cub_hogar = fa.get('gastos_hogar_cubiertos')
        cubiertos += cub if cub_hogar is None else cub_hogar

        base = {
            'nombre': _attr(fondo, 'nombre', 'Fondo'),
            'color': _attr(fondo, 'color', '') or '',
            'cuenta': _attr(fondo, 'cuenta_asociada', '') or '',
        }
        if fa.get('ahorro_marcado') is not None:
            queda = neta - cub
            marcado = max(min(fa['ahorro_marcado'], queda), _CERO)
            resto = queda - marcado
            invertido = tipo == 'inversion'
            if marcado >= _CENT:
                destinos.append({**base, 'clase': 'inversion' if invertido else 'ahorro',
                                 'ahorro': True, 'importe': marcado})
            if abs(resto) >= _CENT:
                destinos.append({**base, 'importe': resto, 'clase': (
                    'falta' if resto < 0 else 'inversion' if invertido
                    else 'en_cuenta' if fa.get('cobra') else 'colchon')})
            continue

        # Foto de un mes cerrado cuando el ahorro lo decidía el tipo de fondo.
        if fa.get('cobra'):
            # La cuenta donde cobra alguien: lo que queda es suyo.
            importe = neta - cub
            clase = 'en_cuenta' if importe > 0 else 'falta'
        elif tipo == 'inversion':
            clase, importe = 'inversion', neta - cub
        elif tipo == 'ahorro':
            clase, importe = 'ahorro', neta - cub
        elif cub > 0:
            # Un fondo que paga gastos: lo que le sobra es ahorro que se queda
            # allí; si le falta, es dinero que tendrá que salir de otro sitio.
            importe = neta - cub
            clase = 'colchon' if importe > 0 else 'falta'
        else:
            # Una cuenta que no paga nada (Bankinter, una cuenta remunerada):
            # lo que entra se guarda.
            clase, importe = 'ahorro', neta

        if abs(importe) < _CENT:
            continue
        destinos.append({**base, 'clase': clase, 'importe': importe,
                         'ahorro': clase in ('ahorro', 'inversion')})

    sin_fondo = (d.get('gastos_hogar_total') or _CERO) - cubiertos
    if sin_fondo >= _CENT:
        destinos.append({
            'nombre': CLASES['sin_fondo'], 'color': '', 'cuenta': '',
            'clase': 'sin_fondo', 'importe': -sin_fondo,
        })

    resto = ahorro - sum((x['importe'] for x in destinos), _CERO)
    if abs(resto) >= _CENT:
        destinos.append({
            'nombre': CLASES['en_cuenta'] if resto > 0 else CLASES['falta'],
            'color': '', 'cuenta': '',
            'clase': 'en_cuenta' if resto > 0 else 'falta',
            'importe': resto,
        })

    positivos = sorted((x for x in destinos if x['importe'] > 0), key=lambda x: -x['importe'])
    negativos = sorted((x for x in destinos if x['importe'] <= 0), key=lambda x: x['importe'])
    bruto = sum((x['importe'] for x in positivos), _CERO)

    def pct(v, base):
        return round(float(v / base * 100), 1) if base > 0 else 0.0

    for x in positivos:
        # Peso dentro de lo que se aparta (para la barra) y sobre lo que entra.
        x['pct_barra'] = pct(x['importe'], bruto)
        x['pct_ingreso'] = pct(x['importe'], ingreso)
    for x in negativos:
        x['pct_ingreso'] = pct(-x['importe'], ingreso)

    inversion = sum((x['importe'] for x in positivos if x['clase'] == 'inversion'), _CERO)
    apartado = sum((x['importe'] for x in positivos if x.get('ahorro')), _CERO)
    from .distribucion import clasificar_salud
    return {
        'semaforo': clasificar_salud(pct(ahorro, ingreso))[0],
        'ingreso': ingreso,
        'gastos': gastos,
        'ahorro': ahorro,
        'inversion': inversion,
        'apartado': apartado,
        'sin_destino': bruto - apartado,
        'a_ahorro': [x for x in positivos if x.get('ahorro')],
        'a_otros': [x for x in positivos if not x.get('ahorro')],
        'tasa': pct(ahorro, ingreso),
        'pct_gastos': pct(gastos, ingreso) if ahorro >= 0 else 100.0,
        'pct_ahorro': pct(max(ahorro, _CERO), ingreso),
        'aportado': bruto,
        'destinos': positivos,
        'restas': negativos,
        'en_numeros_rojos': ahorro < 0,
    }
