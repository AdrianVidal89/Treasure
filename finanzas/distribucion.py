"""
Motor de distribución de Treasure.

Flujo:
  1. Ingresos: base mensual + puntuales del mes; en una situación especial (una
     baja), lo que diga ella; y por encima de todo, AjusteIngresoMensual
  2. Gastos: los de cada persona, y los de la cuenta en la que cobra, restan
     de su libre antes que ninguna regla (se quedan en su cuenta)
  3. Reglas de reparto → aportaciones a fondos
  4. Subsobres / cascada entre fondos (filtrados por solo_mes), de la cuenta
     que recibe a la que va detrás: «todo lo que sobre» necesita ese orden
  5. Qué es ahorro: lo dice cada envío (`para_ahorro`), no el fondo al que va.
     Lo que llega a un fondo de inversión suma a la inversión; lo demás, si no
     se marcó como ahorro, queda libre.
  6. KPIs y transferencias
"""
from decimal import Decimal
import datetime

from .models import (
    FuenteIngreso, PartidaGasto, ReglaReparto,
    FondoFamiliar, SubsobreFondo, AjusteIngresoMensual,
    SituacionEspecial,
)
from .fiscal import calcular_neto_anual

MESES = ['', 'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
         'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']


# ---------------------------------------------------------------------------
# Datos del hogar, leídos una sola vez
# ---------------------------------------------------------------------------

class DatosReparto:
    """Todo lo que el motor necesita de la base de datos, cargado UNA vez.

    Calcular un mes son unas pocas consultas; calcular un año eran doce veces
    esas consultas para leer exactamente lo mismo, porque lo único que cambia
    de un mes a otro son los ajustes declarados. Quien recorre varios meses
    crea este objeto y se lo pasa a `calcular_flujos`; quien pide uno solo no
    tiene que saber que existe.

    Es una foto del momento en que se crea: no se guarda entre peticiones ni
    se reutiliza después de escribir en la base de datos."""

    def __init__(self, hogar):
        self.hogar = hogar
        self.miembros = list(hogar.miembros.select_related('user'))

        partidas = list(
            PartidaGasto.objects.filter(hogar=hogar, activo=True)
            .select_related('categoria', 'responsable', 'fondo_asignado')
        )
        # Los puntuales no son gasto del mes: suman al aporte a la reserva de
        # los anuales en los meses que se aparta para ellos (PASO 4).
        self.partidas = [p for p in partidas if p.periodicidad != 'puntual']
        self.puntuales = [p for p in partidas if p.periodicidad == 'puntual']

        self.reglas = list(
            ReglaReparto.objects.filter(hogar=hogar, activo=True)
            .select_related('fondo', 'usuario').order_by('orden')
        )
        self.fondos = list(FondoFamiliar.objects.filter(hogar=hogar, activo=True).prefetch_related('cobran'))
        self.subsobres = list(
            SubsobreFondo.objects.filter(fondo__hogar=hogar, activo=True)
            .select_related('fondo', 'fondo_destino')
            .prefetch_related('partidas_vinculadas', 'partidas_excluidas__categoria')
        )
        # Los techos del presupuesto por bloque, UNA vez para todos los
        # subsobres: los que siguen a un bloque preguntan por aquí.
        from . import presupuesto
        self.limites_bloque = (
            presupuesto.por_bloque(hogar, partidas=self.partidas) if self.subsobres else {}
        )

        self._fuentes = {}
        for f in FuenteIngreso.objects.filter(hogar=hogar, activo=True):
            self._fuentes.setdefault(f.usuario_id, []).append(f)
        self._ajustes = {}
        self._situaciones = list(
            SituacionEspecial.objects.filter(hogar=hogar).prefetch_related('lineas'))

    def fuentes_de(self, user_id, en_reparto=None):
        fuentes = self._fuentes.get(user_id, [])
        if en_reparto is None:
            return fuentes
        return [f for f in fuentes if f.incluir_en_distribucion == en_reparto]

    def ajuste(self, fuente, mes, anio):
        """Lo declarado en una fuente para un mes, o None."""
        if anio not in self._ajustes:
            self._ajustes[anio] = {
                (a.fuente_id, a.mes): a
                for a in AjusteIngresoMensual.objects.filter(
                    fuente__hogar=self.hogar, **{'año': anio}
                )
            }
        return self._ajustes[anio].get((fuente.id, mes))

    def situaciones_de(self, user_id, mes, anio):
        """Las situaciones especiales de una persona ese mes."""
        return [s for s in self._situaciones if s.usuario_id == user_id and s.cubre(anio, mes)]

    def especial(self, fuente, mes, anio):
        """Lo que se cobra de una fuente por una situación especial, o None si
        ese mes es normal. Si se pisan dos, manda la que empezó después."""
        importe = None
        for s in self.situaciones_de(fuente.usuario_id, mes, anio):
            for linea in s.lineas.all():
                if linea.fuente_id == fuente.id:
                    importe = linea.importe
        return importe


# ---------------------------------------------------------------------------
# Helpers de ingreso
# ---------------------------------------------------------------------------

def _neto_fuente_mes(f, mes, anio, usar_ajuste=True, datos=None):
    bruto_anual = f.importe_anual_bruto
    estimado_anual = f.importe_anual_estimado

    if f.es_bruto and bruto_anual > 0:
        resultado = calcular_neto_anual(bruto_anual, f.pais_fiscal)
        ratio = resultado['neto'] / bruto_anual
    else:
        ratio = Decimal('1')

    pond = round(estimado_anual * ratio / Decimal('12'), 2)

    ajuste = None
    if usar_ajuste:
        if datos is not None:
            ajuste = datos.ajuste(f, mes, anio)
        else:
            ajuste = AjusteIngresoMensual.objects.filter(
                fuente=f, mes=mes, **{'año': anio}
            ).first()
    if ajuste and ajuste.importe_real is not None:
        return ajuste.importe_real, pond, True

    especial = datos.especial(f, mes, anio) if datos is not None else None
    if especial == 0:
        return Decimal('0'), pond, False

    if especial is not None and f.es_mensual_recurrente:
        base_mensual = especial
    elif f.es_mensual_recurrente and f.incluir_en_mensual:
        base_mensual = round(f.importe_mensual_base * ratio, 2)
    else:
        base_mensual = Decimal('0')

    extra_mes = Decimal('0')
    if f.modo_entrada == 'anual' and f.num_pagas > 12:
        if mes in f.pagas_extras_meses:
            extra_mes += round(f.importe_paga_extra * ratio, 2)
    elif f.modo_entrada == 'periodo' and f.periodicidad != 'mensual':
        if mes in f.cobro_meses:
            extra_mes += especial if especial is not None else round(f.importe_declarado * ratio, 2)

    return base_mensual + extra_mes, pond, False


def _base_del_mes(f, mes, anio, datos):
    """La base mensual de una fuente ESE mes: la de siempre o, en una
    situación especial, la suya."""
    especial = datos.especial(f, mes, anio)
    if especial is None:
        return _neto_fuente_base(f)[0]
    return especial if f.es_mensual_recurrente else Decimal('0')


def _neto_fuente_base(f):
    bruto_anual = f.importe_anual_bruto
    estimado_anual = f.importe_anual_estimado

    if f.es_bruto and bruto_anual > 0:
        resultado = calcular_neto_anual(bruto_anual, f.pais_fiscal)
        ratio = resultado['neto'] / bruto_anual
        base = round(f.importe_mensual_base * ratio, 2) if f.es_mensual_recurrente and f.incluir_en_mensual else Decimal('0')
        pond = round(estimado_anual * ratio / Decimal('12'), 2)
    else:
        base = f.importe_mensual_base if f.es_mensual_recurrente and f.incluir_en_mensual else Decimal('0')
        pond = f.importe_mensual_ponderado

    return base, pond


# ---------------------------------------------------------------------------
# Motor principal
# ---------------------------------------------------------------------------

def clasificar_salud(tasa):
    """Devuelve (semaforo, texto) a partir de una tasa de ahorro (en %)."""
    if tasa >= 20:
        return 'verde', 'Excelente salud financiera'
    elif tasa >= 10:
        return 'amarillo', 'Salud financiera aceptable'
    elif tasa >= 0:
        return 'naranja', 'Margen ajustado'
    return 'rojo', 'Gastas más de lo que ingresas'


def orden_de_cuentas(ids, pares):
    """Las cuentas en el orden en que pasa el dinero: ninguna antes que las que
    le mandan. `pares` son (origen, destino). Si dos se mandan dinero la una a
    la otra no hay orden posible y van al final, tal como venían."""
    pares = {(o, d) for o, d in pares if o != d and o in ids and d in ids}
    orden, pendientes = [], list(ids)
    while pendientes:
        libres = [i for i in pendientes
                  if not any(d == i and o in pendientes for o, d in pares)]
        if not libres:
            return orden + pendientes
        orden.extend(libres)
        pendientes = [i for i in pendientes if i not in libres]
    return orden


def calcular_flujos(hogar, mes=None, anio=None, datos=None):
    """El reparto de un mes. `datos` es un `DatosReparto` ya cargado, para no
    volver a leer lo mismo cuando se recorren varios meses."""
    hoy = datetime.date.today()
    mes = mes or hoy.month
    anio = anio or hoy.year

    datos = datos or DatosReparto(hogar)
    miembros = datos.miembros
    partidas = datos.partidas
    fondos = datos.fondos
    reglas = [r for r in datos.reglas if r.solo_mes is None or r.solo_mes == mes]
    # Subsobres: filtrar por solo_mes igual que las reglas
    subsobres = [s for s in datos.subsobres if s.solo_mes is None or s.solo_mes == mes]
    limites_bloque = datos.limites_bloque

    # Los gastos puntuales planificados (la boda de abril): no son gasto, pero
    # mientras se aparta para ellos el aporte a la reserva de los anuales sube
    # su cuota. El movimiento que sigue al bloque de anuales la recoge sola.
    puntuales = [p for p in datos.puntuales if p.ahorra_en(anio, mes)]
    aporte_puntuales = sum((p.importe_mensual for p in puntuales), Decimal('0'))
    if aporte_puntuales and subsobres:
        limites_bloque = dict(limites_bloque)
        limites_bloque['anual'] = (limites_bloque.get('anual') or Decimal('0')) + aporte_puntuales

    # =========================================================
    # PASO 1: Ingresos
    # =========================================================
    datos_miembros = {}
    total_base_hogar = Decimal('0')
    total_pond_hogar = Decimal('0')
    total_base_puro_hogar = Decimal('0')
    # Las fuentes fuera del reparto no se distribuyen, pero SÍ son ingreso del
    # hogar: el dashboard da la foto general y ahí tienen que estar. Se llevan
    # aparte para poder decir en el reparto qué se está dejando fuera y por qué.
    fuera_reparto = []
    total_fuera_reparto = Decimal('0')
    total_fuera_reparto_mes = Decimal('0')
    # Los ingresos sobre los que se decide si entran o no en el reparto: los
    # que ya están fuera y los que pertenecen a una casa (el alquiler), aunque
    # hoy se repartan.
    a_decidir = []

    for m in miembros:
        # Las fuentes marcadas como fuera del reparto siguen declaradas (total
        # anual, IRPF, informes), pero no son dinero que el hogar distribuya:
        # no entran aquí ni en la proporción con la que se cubren los gastos.
        fuentes = datos.fuentes_de(m.user_id, en_reparto=True)
        ing_base = Decimal('0')
        ing_pond = Decimal('0')
        ing_base_puro = Decimal('0')
        extras_mes = []
        ajustes_mes = []
        por_fuente = []

        for f in fuentes:
            b, p, tiene_ajuste = _neto_fuente_mes(f, mes, anio, datos=datos)
            if f.propiedad_id:
                a_decidir.append({
                    'id': f.id, 'fuente': f.nombre, 'uid': m.user.id,
                    'miembro': m.user.first_name or m.user.username,
                    'importe_mes': b, 'en_reparto': True,
                })
            b_base = _base_del_mes(f, mes, anio, datos)
            # Lo cobrado por cada fuente y lo que se preveía: si un mes cerrado
            # se corrige después, se cambia solo esa fuente (ver cierres.py).
            por_fuente.append({
                'ponderado': p, 'cuenta_id': f.cuenta_id,
                'id': f.id, 'nombre': f.nombre, 'importe': b, 'declarado': tiene_ajuste,
                'previsto': _neto_fuente_mes(f, mes, anio, usar_ajuste=False, datos=datos)[0] if tiene_ajuste else b,
            })

            if tiene_ajuste:
                ajustes_mes.append({
                    'fuente_id': f.id, 'fuente': f.nombre,
                    'importe_ajustado': b, 'importe_base': b_base,
                })
            else:
                extra = b - b_base
                if extra > 0:
                    extras_mes.append({'fuente': f.nombre, 'importe': extra})

            ing_base += b
            ing_pond += p
            ing_base_puro += b_base

        # Lo que entra de verdad también incluye lo que no se reparte: cuenta
        # en «lo que entra» y en el ahorro del mes, y es en el último paso
        # (las transferencias) donde se decide si se reparte o se queda aparte.
        fuera_miembro = []
        for f in datos.fuentes_de(m.user_id, en_reparto=False):
            base = _base_del_mes(f, mes, anio, datos)
            del_mes, _, declarado = _neto_fuente_mes(f, mes, anio, datos=datos)
            item = {
                'id': f.id, 'cuenta_id': f.cuenta_id,
                'fuente': f.nombre,
                'miembro': m.user.first_name or m.user.username,
                'uid': m.user.id,
                'importe': base,
                'importe_mes': del_mes,
                'declarado': declarado,
            }
            fuera_reparto.append(item)
            fuera_miembro.append(item)
            total_fuera_reparto += base
            total_fuera_reparto_mes += del_mes
        ingreso_fuera = sum((i['importe_mes'] for i in fuera_miembro), Decimal('0'))
        a_decidir.extend({
            'id': i['id'], 'fuente': i['fuente'], 'uid': i['uid'], 'miembro': i['miembro'],
            'importe_mes': i['importe_mes'], 'en_reparto': False,
        } for i in fuera_miembro)

        fuentes_lista = [{'id': f.id, 'nombre': f.nombre} for f in fuentes]
        if fuentes_lista and len(ajustes_mes) == len(fuentes_lista):
            origen_ingreso = 'declarado'
        elif ajustes_mes:
            origen_ingreso = 'mixto'
        else:
            origen_ingreso = 'previsto'

        datos_miembros[m.user.id] = {
            'miembro': m,
            'ingreso_base': ing_base,
            'ingreso_ponderado': ing_pond,
            'extras_mes': extras_mes,
            'ajustes_mes': ajustes_mes,
            'fuentes': fuentes_lista,
            # Para declarar lo cobrado en el mes vale cualquier fuente, también
            # la que no se reparte.
            'fuentes_declarables': fuentes_lista + [
                {'id': i['id'], 'nombre': i['fuente']} for i in fuera_miembro
            ],
            'fuera_reparto': fuera_miembro,
            'ingreso_fuera': ingreso_fuera,
            'ingreso_total': ing_base + ingreso_fuera,
            'por_fuente': por_fuente,
            'origen_ingreso': origen_ingreso,
            'situaciones': [{'nombre': s.nombre, 'hasta': f'{MESES[s.hasta.month]} de {s.hasta.year}'}
                            for s in datos.situaciones_de(m.user_id, mes, anio)],
            'gastos_individuales': Decimal('0'),
            'aportacion_hogar_informativa': Decimal('0'),
            'proporcion': Decimal('0'),
            'aportaciones_fondos': [],
            'libre_base': ing_base,
            'libre_ponderado': ing_pond,
        }
        total_base_hogar += ing_base
        total_pond_hogar += ing_pond
        total_base_puro_hogar += ing_base_puro

    # =========================================================
    # PASO 2: Gastos
    # =========================================================
    gastos_hogar_total = Decimal('0')
    total_gastos_ind = Decimal('0')
    gastos_por_fondo = {}

    # La cuenta en la que cobra cada uno, y de quién es cada una de esas.
    cuenta_de = {}
    for f in fondos:
        if (f.recibe_nomina and f.tipo_fondo == 'comun'
                and f.propietario_id in datos_miembros and f.propietario_id not in cuenta_de):
            cuenta_de[f.propietario_id] = f
    duenio_de = {f.id: uid for uid, f in cuenta_de.items()}
    # Quien cobra en una cuenta que no es solo suya: el dinero es de la cuenta
    # desde que entra, así que esa persona no tiene un «libre» propio.
    compartida_de = {}
    for f in fondos:
        if f.tipo_fondo == 'inversion':
            continue
        for u in f.cobran.all():
            if u.id in datos_miembros and u.id not in cuenta_de:
                compartida_de.setdefault(u.id, f)
    ids_fondos = {f.id for f in fondos}
    for uid, dm in datos_miembros.items():
        dm['cuenta'] = cuenta_de.get(uid) or compartida_de.get(uid)
        dm['compartida'] = uid in compartida_de
        dm['gastos_en_cuenta'] = Decimal('0')
        dm['num_gastos_en_cuenta'] = 0
        dm['apartado'] = Decimal('0')
        dm['recibido'] = Decimal('0')

    for p in partidas:
        mensual = p.importe_mensual
        personal = p.responsable_id in datos_miembros if p.responsable_id else False
        # Un gasto personal lo paga la cuenta de su dueño, salvo que se haya
        # asignado a otra a propósito.
        paga = p.fondo_asignado_id if p.fondo_asignado_id in ids_fondos else None
        if personal and not paga and datos_miembros[p.responsable_id]['cuenta']:
            paga = datos_miembros[p.responsable_id]['cuenta'].id

        if personal:
            total_gastos_ind += mensual
        else:
            gastos_hogar_total += mensual

        # Sale del libre de alguien si lo paga la cuenta donde cobra, o si es
        # suyo y no lo paga ningún fondo.
        quien = duenio_de.get(paga) if paga else (p.responsable_id if personal else None)
        if quien is not None:
            dm = datos_miembros[quien]
            dm['libre_base'] -= mensual
            dm['libre_ponderado'] -= mensual
            dm['gastos_en_cuenta'] += mensual
            dm['num_gastos_en_cuenta'] += 1
        if personal and (paga is None or duenio_de.get(paga) == p.responsable_id):
            datos_miembros[p.responsable_id]['gastos_individuales'] += mensual

        if paga:
            gastos_por_fondo.setdefault(paga, []).append({
                'id': p.id,
                'nombre': p.nombre,
                'importe_mensual': mensual,
                'categoria': p.categoria.nombre if p.categoria else '',
                'personal': personal,
            })

    total_gastos_all = total_gastos_ind + gastos_hogar_total

    for uid, dm in datos_miembros.items():
        if total_base_hogar > 0:
            prop = dm['ingreso_base'] / total_base_hogar
        else:
            prop = Decimal('1') / Decimal(str(len(datos_miembros))) if datos_miembros else Decimal('0')
        dm['proporcion'] = round(prop * 100, 1)
        dm['aportacion_hogar_informativa'] = round(gastos_hogar_total * prop, 2)

    # =========================================================
    # PASO 3: Reglas de reparto → fondos
    # =========================================================
    fondos_aportaciones = {f.id: {
        'fondo': f,
        'total_aportacion_base': Decimal('0'),
        'total_aportacion_pond': Decimal('0'),
        'aportantes': [],
        'total_cascada_saliente': Decimal('0'),
        'subsobres': [],
        'gastos_asignados': gastos_por_fondo.get(f.id, []),
        'gastos_cubiertos': sum(g['importe_mensual'] for g in gastos_por_fondo.get(f.id, [])),
        # Los del presupuesto común: para saber cuáles no paga ningún fondo.
        'gastos_hogar_cubiertos': sum(
            (g['importe_mensual'] for g in gastos_por_fondo.get(f.id, []) if not g['personal']),
            Decimal('0')),
        'cobra': '', 'cobra_uid': None, 'ingreso_nomina': Decimal('0'),
        'ingreso_aparte': Decimal('0'),
        'entradas': [], 'salidas': [],
        # Lo que llega y lo que sale marcado como ahorro.
        'entra_ahorro': Decimal('0'), 'sale_ahorro': Decimal('0'),
    } for f in fondos}
    # Lo marcado como ahorro que no va a ninguna cuenta («se queda reservado»).
    ahorro_reservas = []

    def _entra(fondo_id, importe_b, importe_p, origen, concepto, clase, ahorro=False):
        """Dinero que llega a una cuenta. Si es la de alguien, es suyo: puede
        seguir su camino con las reglas y movimientos que vengan después."""
        fa = fondos_aportaciones[fondo_id]
        fa['total_aportacion_base'] += importe_b
        fa['total_aportacion_pond'] += importe_p
        if ahorro:
            fa['entra_ahorro'] += importe_b
        if importe_b:
            fa['entradas'].append({
                'origen': origen, 'concepto': concepto, 'importe': importe_b, 'clase': clase,
            })
        if fondo_id in duenio_de:
            dm = datos_miembros[duenio_de[fondo_id]]
            dm['libre_base'] += importe_b
            dm['libre_ponderado'] += importe_p
            dm['recibido'] += importe_b

    def _aportar(regla, uid, importe_b, importe_p):
        """Una regla mueve dinero de una persona a un fondo."""
        dm = datos_miembros[uid]
        cuenta = dm['cuenta']
        propia = bool(cuenta and regla.fondo_id == cuenta.id)
        if uid in compartida_de:
            if propia:
                return   # ya está todo ahí
            # Sale de la cuenta compartida; si es donde cobra otro, de lo suyo.
            fondos_aportaciones[cuenta.id]['total_cascada_saliente'] += importe_b
            paga = datos_miembros.get(duenio_de.get(cuenta.id))
        else:
            paga = dm
        if paga:
            paga['libre_base'] -= importe_b
            paga['libre_ponderado'] -= importe_p
        dm['aportaciones_fondos'].append({
            'regla': regla, 'fondo': regla.fondo, 'propia': propia,
            'importe_base': importe_b, 'importe_pond': importe_p,
        })
        if propia:
            # «Deja 300 € en mi cuenta»: no se transfiere nada, pero las reglas
            # siguientes ya no cuentan con ese dinero.
            dm['apartado'] += importe_b
            if regla.para_ahorro:
                fondos_aportaciones[cuenta.id]['entra_ahorro'] += importe_b
            return
        user = dm['miembro'].user
        if cuenta and importe_b:
            fondos_aportaciones[cuenta.id]['salidas'].append({
                'destino': regla.fondo.nombre if regla.fondo else regla.nombre,
                'concepto': regla.nombre, 'importe': importe_b, 'ahorro': regla.para_ahorro,
            })
            if regla.para_ahorro:
                fondos_aportaciones[cuenta.id]['sale_ahorro'] += importe_b
        if regla.para_ahorro and importe_b and regla.fondo_id not in fondos_aportaciones:
            ahorro_reservas.append({'nombre': regla.nombre, 'color': regla.color, 'importe': importe_b})
        if regla.fondo_id and regla.fondo_id in fondos_aportaciones:
            _entra(regla.fondo_id, importe_b, importe_p,
                   cuenta.nombre if cuenta else (user.first_name or user.username),
                   regla.nombre, 'regla', regla.para_ahorro)
            fondos_aportaciones[regla.fondo_id]['aportantes'].append({
                'miembro': dm['miembro'],
                'importe_base': importe_b, 'importe_pond': importe_p,
            })

    # Los ingresos que se cobran en otra cuenta que no es la de su dueño (el
    # alquiler en la conjunta): entran directos ahí. Cuentan en lo que gana esa
    # persona, pero sus reglas no los mueven, porque no pasan por su cuenta.
    directos = {}
    aparte_directo = []
    for uid, dm in datos_miembros.items():
        user = dm['miembro'].user
        nombre = user.first_name or user.username
        propia = cuenta_de.get(uid)
        compartida = compartida_de.get(uid)
        dm['ingreso_otras'] = Decimal('0')   # de lo que se reparte
        dm['fuera_otras'] = Decimal('0')     # de lo que se queda aparte
        dm['cobra_fuera'] = []

        def _en_otra(f):
            otra = f['cuenta_id'] in fondos_aportaciones and not (propia and f['cuenta_id'] == propia.id)
            if not otra:
                f['cuenta_id'] = compartida.id if compartida else None
            return bool(f['cuenta_id'])

        for f in dm['por_fuente']:
            pond = f.pop('ponderado')
            if not _en_otra(f):
                continue
            dm['libre_base'] -= f['importe']
            dm['libre_ponderado'] -= pond
            dm['ingreso_otras'] += f['importe']
            _entra(f['cuenta_id'], f['importe'], pond, f"{f['nombre']} de {nombre}", f['nombre'], 'directo')
            if f['importe']:
                fondos_aportaciones[f['cuenta_id']]['entradas'][-1]['fuente_id'] = f['id']
            directos.setdefault(f['cuenta_id'], []).append((f, nombre))
        for f in dm['fuera_reparto']:
            if _en_otra(f):
                dm['fuera_otras'] += f['importe_mes']
                aparte_directo.append((f, nombre))
        for f, importe in [(f, f['importe']) for f in dm['por_fuente']] + [
                (dict(f, nombre=f['fuente']), f['importe_mes']) for f in dm['fuera_reparto']]:
            if f['cuenta_id'] and importe:
                dm['cobra_fuera'].append({
                    'nombre': f['nombre'], 'importe': importe,
                    'cuenta': fondos_aportaciones[f['cuenta_id']]['fondo'].nombre,
                })

    # Los movimientos entre fondos se calculan aquí, antes de las reglas, porque
    # una regla «cubrir fondo» necesita saber cuánto va a salir de cada fondo.
    importes_subsobres = [(ss, ss.importe_en(limites_bloque)) for ss in subsobres if not ss.calculo]
    ids_orden = orden_de_cuentas(
        [f.id for f in fondos], [(ss.fondo_id, ss.fondo_destino_id) for ss in subsobres])
    # Lo personal que paga la cuenta de su dueño no lo tiene que cubrir nadie más.
    gastos_a_cubrir = {
        fid: fa['gastos_hogar_cubiertos'] if fid in duenio_de else fa['gastos_cubiertos']
        for fid, fa in fondos_aportaciones.items()
    }
    necesidad_fondo = dict(gastos_a_cubrir)
    desglose_necesidad = {fid: {
        'gastos': gastos_a_cubrir[fid],
        'num_gastos': sum(1 for g in fa['gastos_asignados'] if not (fid in duenio_de and g['personal'])),
        'salidas': [], 'entradas': [],
    } for fid, fa in fondos_aportaciones.items()}
    for fid, cobros in directos.items():
        # Lo que ya entra solo en la cuenta no lo tiene que poner nadie.
        if fid in duenio_de:
            continue
        for f, nombre in cobros:
            if f['importe'] > 0:
                necesidad_fondo[fid] -= f['importe']
                desglose_necesidad[fid]['entradas'].append({
                    'nombre': f['nombre'], 'importe': f['importe'], 'origen': nombre,
                })
    for ss, importe in importes_subsobres:
        if importe <= 0:
            continue
        if ss.fondo_id in necesidad_fondo:
            necesidad_fondo[ss.fondo_id] += importe
            desglose_necesidad[ss.fondo_id]['salidas'].append({
                'nombre': ss.nombre, 'importe': importe,
                'destino': ss.fondo_destino.nombre if ss.fondo_destino else 'reserva',
            })
        if ss.fondo_destino_id in necesidad_fondo:
            necesidad_fondo[ss.fondo_destino_id] -= importe
            desglose_necesidad[ss.fondo_destino_id]['entradas'].append({
                'nombre': ss.nombre, 'importe': importe, 'origen': ss.fondo.nombre,
            })

    # «Lo que necesita la cuenta de destino», desde la última cuenta hacia
    # atrás: lo que necesita Provisión lo necesita también la que la alimenta.
    cubrir = [ss for ss in subsobres if ss.calculo == 'cubrir' and ss.fondo_destino_id in necesidad_fondo]
    for fid in reversed(ids_orden):
        for ss in cubrir:
            if ss.fondo_destino_id != fid or ss.fondo_id not in necesidad_fondo:
                continue
            importe = max(necesidad_fondo[fid], Decimal('0'))
            if importe <= 0:
                continue
            necesidad_fondo[fid] -= importe
            necesidad_fondo[ss.fondo_id] += importe
            desglose_necesidad[ss.fondo_id]['salidas'].append({
                'nombre': ss.nombre, 'importe': importe, 'destino': ss.fondo_destino.nombre,
            })
            desglose_necesidad[fid]['entradas'].append({
                'nombre': ss.nombre, 'importe': importe, 'origen': ss.fondo.nombre,
            })
            importes_subsobres.append((ss, importe))

    # Lo que ya se sabe que va a salir de la cuenta donde cobra alguien no lo
    # pueden repartir sus reglas.
    for ss, importe in importes_subsobres:
        if ss.fondo_id in duenio_de and importe > 0:
            dm = datos_miembros[duenio_de[ss.fondo_id]]
            dm['libre_base'] -= importe
            dm['libre_ponderado'] -= importe

    def _ya_puesto(fondo_id, dm):
        return sum(
            (ap['importe_base'] for ap in dm['aportaciones_fondos']
             if ap['fondo'] and ap['fondo'].id == fondo_id),
            Decimal('0'),
        )

    # El cálculo de cada fondo que se cubre «según ingresos», guardado para
    # enseñarlo: quien no se fíe puede comprobar la cuenta en pantalla.
    calculos_cubrir = {}

    def _calculo(fondo_id):
        if fondo_id not in calculos_cubrir:
            necesidad = max(necesidad_fondo[fondo_id], Decimal('0'))
            # Quien cobra en ese fondo ya lo ha puesto todo: lo que falte, entre
            # los demás.
            ponen = {uid: dm for uid, dm in datos_miembros.items()
                     if not (uid in compartida_de and compartida_de[uid].id == fondo_id)}
            total = sum((dm['ingreso_base'] for dm in ponen.values()), Decimal('0'))

            def _peso(dm):
                return dm['ingreso_base'] / total if total > 0 else Decimal('1') / len(ponen)

            calculos_cubrir[fondo_id] = {
                'fondo': fondos_aportaciones[fondo_id]['fondo'],
                'necesidad': necesidad,
                'desglose': desglose_necesidad[fondo_id],
                'filas': {uid: {
                    'uid': uid,
                    'nombre': dm['miembro'].user.first_name or dm['miembro'].user.username,
                    # El ingreso de ESE mes: el declarado si lo hay; si no, el previsto.
                    'ingreso': dm['ingreso_base'],
                    'origen_ingreso': dm['origen_ingreso'],
                    'pct': round(_peso(dm) * 100, 2),
                    'le_toca': round(necesidad * _peso(dm), 2),
                    'con_regla': False,
                } for uid, dm in ponen.items()},
                'total_ingreso': total,
            }
        return calculos_cubrir[fondo_id]

    def _parte_de_miembro(fondo_id, uid):
        """Lo que le toca poner a un miembro con una regla «cubrir fondo»: su
        parte de lo que necesita el fondo, según lo que ingresa este mes
        frente al hogar, menos lo que ya haya puesto en ese fondo."""
        if fondo_id not in fondos_aportaciones:
            return Decimal('0')
        if duenio_de.get(fondo_id) == uid:
            # Los gastos de su propia cuenta ya se han quedado en ella.
            return Decimal('0')
        fila = _calculo(fondo_id)['filas'].get(uid)
        if fila is None:
            return Decimal('0')
        fila['con_regla'] = True
        return max(fila['le_toca'] - _ya_puesto(fondo_id, datos_miembros[uid]), Decimal('0'))

    for regla in reglas:
        if regla.tipo_regla == 'cubrir_fondo' and not regla.usuario_id:
            # El hogar cubre lo que necesita el fondo y cada uno pone según su
            # ingreso: quien gana el doble pone el doble.
            for uid in datos_miembros:
                importe = _parte_de_miembro(regla.fondo_id, uid)
                _aportar(regla, uid, importe, importe)
            continue

        if regla.tipo_regla == 'resto' and not regla.usuario_id:
            # Cada uno manda lo que le queda libre: el sobrante va entero al fondo.
            for uid, dm in datos_miembros.items():
                if duenio_de.get(regla.fondo_id) == uid:
                    # Todos mandan lo suyo a la cuenta de uno: el dueño ya lo
                    # tiene allí.
                    continue
                _aportar(regla, uid, max(dm['libre_base'], Decimal('0')),
                         max(dm['libre_ponderado'], Decimal('0')))
            continue

        if regla.usuario_id and regla.usuario_id in datos_miembros:
            dm = datos_miembros[regla.usuario_id]
            libre_b = dm['libre_base']
            libre_p = dm['libre_ponderado']

            if regla.tipo_regla == 'cubrir_fondo':
                # Solo su parte de lo que necesita el fondo, según lo que
                # ingresa este mes frente al hogar, menos lo que ya ha puesto.
                importe_b = importe_p = _parte_de_miembro(regla.fondo_id, regla.usuario_id)
            elif regla.tipo_regla == 'resto':
                importe_b = max(libre_b, Decimal('0'))
                importe_p = max(libre_p, Decimal('0'))
            elif regla.tipo_regla == 'porcentaje':
                importe_b = round(libre_b * regla.porcentaje / 100, 2) if libre_b > 0 else Decimal('0')
                importe_p = round(libre_p * regla.porcentaje / 100, 2) if libre_p > 0 else Decimal('0')
            else:
                importe_b = regla.importe_fijo
                importe_p = regla.importe_fijo

            _aportar(regla, regla.usuario_id, importe_b, importe_p)
        else:
            libre_b_total = sum(dm['libre_base'] for dm in datos_miembros.values())
            libre_p_total = sum(dm['libre_ponderado'] for dm in datos_miembros.values())

            if regla.tipo_regla == 'porcentaje':
                total_b = round(libre_b_total * regla.porcentaje / 100, 2) if libre_b_total > 0 else Decimal('0')
                total_p = round(libre_p_total * regla.porcentaje / 100, 2) if libre_p_total > 0 else Decimal('0')
            else:
                total_b = regla.importe_fijo
                total_p = regla.importe_fijo

            # Un porcentaje de lo libre solo lo pone quien tiene libre propio.
            ponen = {uid: dm for uid, dm in datos_miembros.items()
                     if regla.tipo_regla != 'porcentaje' or uid not in compartida_de}
            total_ponen = sum((dm['ingreso_base'] for dm in ponen.values()), Decimal('0'))
            for uid, dm in ponen.items():
                if total_ponen > 0:
                    prop = dm['ingreso_base'] / total_ponen
                else:
                    prop = Decimal('1') / Decimal(str(len(ponen)))

                importe_b = round(total_b * prop, 2)
                importe_p = round(total_p * prop, 2)

                _aportar(regla, uid, importe_b, importe_p)

    # Cierre de cada cálculo: lo que acaba poniendo cada uno en el fondo (por
    # esta regla o por otras) y si el fondo queda cubierto.
    for fid, calc in calculos_cubrir.items():
        filas = list(calc['filas'].values())
        for fila in filas:
            if duenio_de.get(fid) == fila['uid']:
                # Es su cuenta: su parte ya se ha quedado en ella.
                fila['con_regla'] = True
                fila['aporta'] = fila['le_toca']
            else:
                fila['aporta'] = _ya_puesto(fid, datos_miembros[fila['uid']])
            fila['de_mas'] = max(fila['aporta'] - fila['le_toca'], Decimal('0'))
        calc['filas'] = filas
        calc['total_aporta'] = sum((f['aporta'] for f in filas), Decimal('0'))
        calc['sin_regla'] = [f['nombre'] for f in filas if not f['con_regla'] and f['le_toca'] > 0]
        calc['falta'] = max(calc['necesidad'] - calc['total_aporta'], Decimal('0'))
        calc['cuadra'] = calc['falta'] <= Decimal('0.05')

    # =========================================================
    # PASO 4: Subsobres / cascada (ya filtrados por solo_mes)
    # =========================================================
    transferencias_cascada = []

    # `importe_en` y no `importe_manual`: un movimiento puede seguir a un
    # bloque del presupuesto, y leyendo el campo a pelo se quedaba con la
    # cifra que se tecleó el día que se creó.
    fijos = {}
    for ss, importe in importes_subsobres:
        fijos.setdefault(ss.fondo_id, []).append((ss, importe))
    variables = {}
    for ss in subsobres:
        # Mandar el resto a ninguna parte (o a la misma cuenta) no mueve nada.
        if (ss.calculo in ('resto', 'porcentaje') and ss.fondo_destino_id in fondos_aportaciones
                and ss.fondo_destino_id != ss.fondo_id):
            variables.setdefault(ss.fondo_id, []).append(ss)

    def _mover(ss, importe, reservado=False):
        fa_origen = fondos_aportaciones[ss.fondo_id]
        if importe <= 0:
            return
        fa_origen['total_cascada_saliente'] += importe
        fa_origen['subsobres'].append({
            'id': ss.id,
            'nombre': ss.nombre,
            'tipo': ss.tipo,
            'importe': importe,
            'bloque': ss.bloque,
            'bloque_display': ss.get_bloque_display() if ss.bloque else '',
            'que_gastos': ss.que_gastos,
            'gastos_ids': [p.id for p in ss.elegidas],
            'menos_ids': [p.id for p in ss.excluidas],
            'calculo': ss.calculo,
            'porcentaje': ss.porcentaje,
            'fondo_destino': ss.fondo_destino,
            'solo_mes': ss.solo_mes,
            'solo_mes_display': ss.get_solo_mes_display() if ss.solo_mes else '',
            'para_ahorro': ss.para_ahorro,
        })
        fa_origen['salidas'].append({
            'destino': ss.fondo_destino.nombre if ss.fondo_destino else 'Reserva',
            'concepto': ss.nombre, 'importe': importe, 'ahorro': ss.para_ahorro,
        })
        if ss.para_ahorro:
            fa_origen['sale_ahorro'] += importe
            if ss.fondo_destino_id not in fondos_aportaciones:
                ahorro_reservas.append({'nombre': ss.nombre, 'color': ss.fondo.color, 'importe': importe})
        if ss.fondo_id in duenio_de and not reservado:
            dm = datos_miembros[duenio_de[ss.fondo_id]]
            dm['libre_base'] -= importe
            dm['libre_ponderado'] -= importe

        if ss.fondo_destino_id and ss.fondo_destino_id in fondos_aportaciones:
            _entra(ss.fondo_destino_id, importe, importe, ss.fondo.nombre, ss.nombre, 'movimiento',
                   ss.para_ahorro)

        transferencias_cascada.append({
            'subsobre_id': ss.id,
            'origen': ss.fondo.nombre,
            'destino': ss.fondo_destino.nombre if ss.fondo_destino else ss.nombre,
            'importe': importe, 'nombre': ss.nombre,
            'tipo': ss.tipo, 'color': ss.fondo.color,
        })

    def _sobra(fid):
        if fid in duenio_de:
            return datos_miembros[duenio_de[fid]]['libre_base']
        fa = fondos_aportaciones[fid]
        return fa['total_aportacion_base'] - fa['gastos_cubiertos'] - fa['total_cascada_saliente']

    for fid in ids_orden:
        for ss, importe in fijos.get(fid, []):
            _mover(ss, importe, reservado=True)
        # Los porcentajes, todos sobre lo mismo: lo que sobra tras pagar los
        # gastos y los importes sabidos. «Todo lo que sobre», siempre al final.
        base = max(_sobra(fid), Decimal('0'))
        for ss in variables.get(fid, []):
            if ss.calculo == 'porcentaje':
                _mover(ss, min(round(base * ss.porcentaje / 100, 2), max(_sobra(fid), Decimal('0'))))
        for ss in variables.get(fid, []):
            if ss.calculo == 'resto':
                _mover(ss, max(_sobra(fid), Decimal('0')))

    # La cuenta donde cobra alguien: entra lo que cobra, salen sus reglas.
    for uid, cuenta in cuenta_de.items():
        dm, fa = datos_miembros[uid], fondos_aportaciones[cuenta.id]
        fuera = dm['ingreso_fuera'] - dm['fuera_otras']
        nomina = dm['ingreso_base'] - dm['ingreso_otras']
        user = dm['miembro'].user
        fa['cobra'] = user.first_name or user.username
        fa['cobra_uid'] = uid
        fa['ingreso_nomina'] = nomina
        fa['ingreso_aparte'] = fuera
        fa['total_aportacion_base'] += nomina + fuera
        fa['total_aportacion_pond'] += dm['ingreso_ponderado'] + fuera
        fa['entradas'].insert(0, {
            'origen': fa['cobra'], 'concepto': 'Ingresos del mes',
            'importe': nomina + fuera, 'clase': 'ingreso',
        })
        fa['total_cascada_saliente'] += sum(
            (ap['importe_base'] for ap in dm['aportaciones_fondos'] if not ap['propia']), Decimal('0'))

    # Lo que no se reparte y se cobra en otra cuenta: está ahí, pero ningún
    # movimiento lo toca (por eso entra al final).
    for f, nombre in aparte_directo:
        fa = fondos_aportaciones[f['cuenta_id']]
        fa['ingreso_aparte'] += f['importe_mes']
        fa['total_aportacion_base'] += f['importe_mes']
        fa['total_aportacion_pond'] += f['importe_mes']
        if f['importe_mes']:
            fa['entradas'].append({
                'origen': f"{f['fuente']} de {nombre} (no se reparte)", 'concepto': f['fuente'],
                'importe': f['importe_mes'], 'clase': 'directo',
            })

    for fid, fa in fondos_aportaciones.items():
        fa['total_aportacion_neta'] = fa['total_aportacion_base'] - fa['total_cascada_saliente']
        fa['queda'] = fa['total_aportacion_neta'] - fa['gastos_cubiertos']
        # Lo ahorrado que se queda aquí: lo que solo pasa de largo se cuenta
        # donde acaba, y lo que al final se gasta no se ha ahorrado.
        fa['ahorro_marcado'] = max(min(
            fa['entra_ahorro'] - fa['sale_ahorro'], fa['queda'] - fa['ingreso_aparte']), Decimal('0'))

    # =========================================================
    # PASO 5: Ahorro, inversión y lo que queda libre
    # =========================================================
    total_ahorro = sum((r['importe'] for r in ahorro_reservas), Decimal('0'))
    total_inversion = Decimal('0')
    total_gastos_cubiertos = Decimal('0')
    libre_comun = Decimal('0')

    for fid, fa in fondos_aportaciones.items():
        tipo = fa['fondo'].tipo_fondo
        # Lo que no se reparte no cuenta como movido a ningún sitio.
        neta = fa['total_aportacion_neta'] - fa['ingreso_aparte']

        if tipo == 'inversion':
            total_inversion += neta
        else:
            marcado = fa['ahorro_marcado']
            total_ahorro += marcado
            cubiertos = fa['gastos_cubiertos']
            total_gastos_cubiertos += cubiertos
            resto = neta - cubiertos
            if fid in duenio_de:
                # Lo que queda en la cuenta de alguien ya cuenta como su libre;
                # solo falta lo que apartó allí con una regla.
                libre_comun += datos_miembros[duenio_de[fid]]['apartado'] - marcado
            else:
                libre_comun += max(resto, Decimal('0')) - marcado
            fa['libre_fondo'] = fa['queda']

    # =========================================================
    # PASO 6: KPIs
    # =========================================================
    libre_personal = sum(dm['libre_base'] for dm in datos_miembros.values())
    libre_total = libre_personal + libre_comun
    # Todo lo que no es gasto cuenta como ahorrado (ahorro + inversión + libre),
    # no solo lo que una regla empuja explícitamente a un fondo de ahorro/inversión.
    total_ahorrado = total_base_hogar - total_gastos_all

    tasa_ahorro = round(total_ahorrado / total_base_hogar * 100, 1) if total_base_hogar > 0 else Decimal('0')

    semaforo, semaforo_texto = clasificar_salud(tasa_ahorro)

    def pct(val):
        return round(float(val / total_base_hogar * 100), 1) if total_base_hogar > 0 else 0

    # =========================================================
    # PASO 7: Transferencias
    # =========================================================
    transferencias = []
    for uid, dm in datos_miembros.items():
        nombre = dm['miembro'].user.first_name or dm['miembro'].user.username
        for ap in dm['aportaciones_fondos']:
            if ap['importe_base'] > 0 and not ap['propia']:
                destino = ap['fondo'].nombre if ap['fondo'] else ap['regla'].nombre
                cuenta = ap['fondo'].cuenta_asociada if ap['fondo'] and ap['fondo'].cuenta_asociada else ''
                transferencias.append({
                    'origen': nombre, 'destino': destino, 'cuenta': cuenta,
                    'importe_base': ap['importe_base'], 'importe_pond': ap['importe_pond'],
                    'concepto': ap['regla'].nombre, 'tipo': 'fondo', 'color': ap['regla'].color,
                })
    for tc in transferencias_cascada:
        transferencias.append({
            'origen': f"Fondo: {tc['origen']}", 'destino': tc['destino'], 'cuenta': '',
            'importe_base': tc['importe'], 'importe_pond': tc['importe'],
            'concepto': tc['nombre'], 'tipo': 'cascada', 'color': tc['color'],
        })

    # Total aportado a fondos por cada miembro (para la barra del resumen) y
    # sus transferencias juntas por destino: dos reglas que van a la misma
    # cuenta son UNA transferencia en el banco.
    for uid, dm in datos_miembros.items():
        dm['aportaciones_total'] = sum(
            ap['importe_base'] for ap in dm['aportaciones_fondos'] if not ap['propia']
        )
        # Lo que no se reparte se queda en la cuenta de quien lo cobra.
        dm['queda_en_cuenta'] = dm['libre_base'] + dm['apartado'] + dm['ingreso_fuera'] - dm['fuera_otras']
        dm['pct_ingreso'] = (
            round(dm['ingreso_base'] / total_base_hogar * 100, 2) if total_base_hogar > 0 else Decimal('0')
        )
        por_destino = {}
        for ap in dm['aportaciones_fondos']:
            if ap['importe_base'] <= 0 or ap['propia']:
                continue
            clave = ('f', ap['fondo'].id) if ap['fondo'] else ('r', ap['regla'].id)
            t = por_destino.setdefault(clave, {
                'destino': ap['fondo'].nombre if ap['fondo'] else ap['regla'].nombre,
                'cuenta': (ap['fondo'].cuenta_asociada or '') if ap['fondo'] else '',
                'color': ap['fondo'].color if ap['fondo'] else ap['regla'].color,
                'importe': Decimal('0'), 'ahorro': Decimal('0'), 'conceptos': [],
            })
            t['importe'] += ap['importe_base']
            if ap['regla'].para_ahorro:
                t['ahorro'] += ap['importe_base']
            t['conceptos'].append(ap['regla'].nombre)
        dm['transferencias'] = list(por_destino.values())

    # Las reglas que se han aplicado este mes y lo que ha movido cada una, por
    # persona. Es lo que la pantalla enseña bajo cada regla y lo que queda en
    # la foto del mes al cerrarlo.
    movido = {}
    for dm in datos_miembros.values():
        user = dm['miembro'].user
        for ap in dm['aportaciones_fondos']:
            if ap['importe_base'] > 0:
                movido.setdefault(ap['regla'].id, []).append({
                    'uid': user.id,
                    'nombre': user.first_name or user.username,
                    'importe': ap['importe_base'],
                })
    reglas_aplicadas = [{
        'id': r.id, 'nombre': r.nombre, 'color': r.color, 'tipo_regla': r.tipo_regla,
        'porcentaje': r.porcentaje, 'importe_fijo': r.importe_fijo,
        'fondo_id': r.fondo_id, 'fondo': r.fondo,
        'usuario_id': r.usuario_id, 'usuario': r.usuario,
        'solo_mes': r.solo_mes, 'get_solo_mes_display': r.get_solo_mes_display() if r.solo_mes else '',
        'para_ahorro': r.para_ahorro,
        'este_mes': movido.get(r.id, []), 'aplica_este_mes': True,
    } for r in reglas]

    return {
        'mes': mes, 'anio': anio, 'mes_nombre': _nombre_mes(mes),
        'reglas_aplicadas': reglas_aplicadas,

        'datos_miembros': list(datos_miembros.values()),
        'fondos_aportaciones': list(fondos_aportaciones.values()),
        'orden_cuentas': orden_de_cuentas(
            [f.id for f in fondos if f.id in duenio_de] + [f.id for f in fondos if f.id not in duenio_de],
            [(dm['cuenta'].id, ap['fondo'].id)
             for dm in datos_miembros.values() if dm['cuenta']
             for ap in dm['aportaciones_fondos'] if ap['fondo'] and ap['importe_base'] > 0]
            + [(ss.fondo_id, ss.fondo_destino_id) for ss in subsobres]),
        'transferencias': transferencias,
        'transferencias_cascada': transferencias_cascada,
        'calculos_cubrir': list(calculos_cubrir.values()),

        'ingreso_base_hogar': total_base_hogar,
        'ingreso_base_puro_hogar': total_base_puro_hogar,
        'ingreso_pond_hogar': total_pond_hogar,

        # Ingreso REAL del hogar: lo que se reparte más lo que se gestiona
        # aparte. Es la cifra del overview; el reparto sigue usando la de
        # arriba.
        'ingreso_total_hogar': total_base_puro_hogar + total_fuera_reparto,
        'ingresos_fuera_reparto': fuera_reparto,
        'total_fuera_reparto': total_fuera_reparto,
        # Lo mismo, pero lo que entra ESTE mes (con lo declarado y los cobros
        # que no son mensuales): es lo que suma a «lo que entra» del reparto.
        'total_fuera_reparto_mes': total_fuera_reparto_mes,
        'ingreso_entra_hogar': total_base_hogar + total_fuera_reparto_mes,
        'ingresos_a_decidir': a_decidir,

        'gastos_hogar_total': gastos_hogar_total,
        'total_gastos_individuales': total_gastos_ind,
        'total_gastos_all': total_gastos_all,
        'puntuales': [
            {'nombre': p.nombre, 'importe': p.importe, 'mensual': p.importe_mensual,
             'cuando': p.meses_pago_display}
            for p in puntuales
        ],
        'aporte_puntuales': aporte_puntuales,
        'limites_bloque': limites_bloque,
        'puntuales_en_aporte': any(ss.bloque == 'anual' for ss in subsobres),
        'total_gastos_cubiertos': total_gastos_cubiertos,

        'total_ahorro': total_ahorro,
        'ahorro_reservas': ahorro_reservas,
        'total_inversion': total_inversion,
        'fondos_disponibles': {f.id for f in fondos if f.es_liquido and f.tipo_fondo == 'inversion'},
        'libre_personal': libre_personal,
        'libre_comun': libre_comun,
        'libre_total': libre_total,

        'tasa_ahorro': tasa_ahorro,
        'semaforo': semaforo,
        'semaforo_texto': semaforo_texto,

        'pct_gastos': pct(total_gastos_all),
        'pct_ahorro': pct(total_ahorro),
        'pct_inversion': pct(total_inversion),
        'pct_libre': pct(libre_total),
    }


# ---------------------------------------------------------------------------
# Resumen anual
# ---------------------------------------------------------------------------

def ahorro_esperado(hogar, anio=None, datos=None):
    """Lo que el hogar debería ahorrar: ingresos menos gastos, en dos plazos.

    Se dan las dos cifras porque no dicen lo mismo:

    * MENSUAL: el ingreso recurrente del mes menos el gasto recurrente. Es el
      colchón que se genera un mes normal.
    * ANUAL: el ingreso de los doce meses —pagas extra incluidas— menos el
      gasto de los doce —provisiones de los gastos anuales incluidas—. La paga
      extra no llega todos los meses, así que sumarla al mensual daría una
      imagen falsa de lo que se ahorra cada mes; pero es dinero del año y sí
      cuenta en el total.
    """
    anio = anio or datetime.date.today().year
    datos = datos or DatosReparto(hogar)

    mensual_ingresos = Decimal('0')
    anual_ingresos = Decimal('0')
    extras = Decimal('0')
    for m in datos.miembros:
        for f in datos.fuentes_de(m.user_id):
            base, _ = _neto_fuente_base(f)
            mensual_ingresos += base
            # El anual se suma mes a mes con el mismo motor que usa el reparto:
            # así las pagas extra y los ingresos periódicos caen donde tocan.
            del_anio = sum(
                (_neto_fuente_mes(f, mes, anio, datos=datos)[0] for mes in range(1, 13)), Decimal('0'),
            )
            anual_ingresos += del_anio
            extras += del_anio - base * 12

    partidas = datos.partidas
    mensual_gastos = sum((p.importe_mensual for p in partidas), Decimal('0'))
    anual_gastos = sum((p.importe_anual for p in partidas), Decimal('0'))

    return {
        'anio': anio,
        'ingresos_mensuales': mensual_ingresos,
        'gastos_mensuales': mensual_gastos,
        'mensual': mensual_ingresos - mensual_gastos,
        'ingresos_anuales': anual_ingresos,
        'gastos_anuales': anual_gastos,
        'anual': anual_ingresos - anual_gastos,
        'extras_anuales': extras,
    }


def calcular_resumen_anual(hogar, anio=None):
    anio = anio or datetime.date.today().year
    resumen = {
        'anio': anio, 'meses': [],
        'total_ingresos': Decimal('0'), 'total_gastos': Decimal('0'),
        'total_ahorro': Decimal('0'), 'total_inversion': Decimal('0'),
        'total_libre': Decimal('0'),
    }

    from .cierres import flujos_del_anio

    # Los meses ya cerrados se leen de su cierre, no se recalculan.
    flujos = flujos_del_anio(hogar, anio)
    for mes in range(1, 13):
        d = flujos[mes]
        resumen['meses'].append({
            'mes': mes, 'nombre': _nombre_mes(mes),
            'ingresos': d['ingreso_base_hogar'],
            'gastos': d['total_gastos_all'],
            'ahorro': d['total_ahorro'],
            'inversion': d['total_inversion'],
            'libre': d['libre_total'],
            'semaforo': d['semaforo'],
        })
        resumen['total_ingresos'] += d['ingreso_base_hogar']
        resumen['total_gastos'] += d['total_gastos_all']
        resumen['total_ahorro'] += d['total_ahorro']
        resumen['total_inversion'] += d['total_inversion']
        resumen['total_libre'] += d['libre_total']

    return resumen


def _nombre_mes(mes):
    nombres = [
        '', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
        'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'
    ]
    return nombres[mes] if 1 <= mes <= 12 else ''