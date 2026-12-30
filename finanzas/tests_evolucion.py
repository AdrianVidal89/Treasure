"""Evolución mira una ventana de doce meses, y el 1 de enero es un día más."""
import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Hogar
from finanzas import evolucion
from finanzas.models import (
    FondoFamiliar, FuenteIngreso, Hipoteca, HistorialPropiedad, PartidaGasto, Propiedad, SaldoRealFondo,
)

D = Decimal
_date = datetime.date


class _Fecha(type(_date)):
    def __instancecheck__(cls, objeto):
        return isinstance(objeto, _date)


def en_fecha(año, mes, dia):
    """`datetime.date.today()` devuelve ese día."""
    falsa = _Fecha('date', (_date,), {'today': classmethod(lambda cls: _date(año, mes, dia))})
    return mock.patch('datetime.date', falsa)


class BaseEvolucion(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user('ana', password='x', first_name='Ana')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.ana)
        self.ana.userprofile.hogar = self.hogar
        self.ana.userprofile.save()
        self.cuenta = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        self.cartera = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Índice', tipo_fondo='inversion')
        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.ana, nombre='Nómina', tipo='fijo', modo_entrada='anual',
            importe_declarado=D('36000'), es_bruto=False, num_pagas=12)
        self.client.force_login(self.ana)

    def saldo(self, año, mes, importe, fondo=None):
        SaldoRealFondo.objects.create(fondo=fondo or self.cuenta, saldo=D(importe), mes=mes, **{'año': año})

    def año_entero(self, año=2026):
        """1.000 € más cada mes, de enero (1.000) a diciembre (12.000)."""
        for mes in range(1, 13):
            self.saldo(año, mes, 1000 * mes)

    def piso(self, compra, **extra):
        return Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso', fecha_compra=compra, precio_compra=D('100000'),
            **{'valor_actual': D('150000'), 'deuda_hipotecaria': D('60000'), **extra})

    def ver(self, fecha, **params):
        with en_fecha(*fecha):
            r = self.client.get(reverse('finanzas:vista_evolucion'), params)
        self.assertEqual(r.status_code, 200)
        return r


class CambioDeAñoTests(BaseEvolucion):
    def setUp(self):
        super().setUp()
        self.año_entero()

    def test_el_1_de_enero_se_ve_lo_mismo_que_la_vispera(self):
        vispera = self.ver((2026, 12, 31)).context
        enero = self.ver((2027, 1, 1)).context
        for m in evolucion.METRICAS:
            self.assertEqual(enero['metricas'][m]['valor'], vispera['metricas'][m]['valor'])
            self.assertEqual(enero['metricas'][m]['cambio'], D('11000'))
        # De enero de 2026 a enero de 2027, con el año entero dibujado.
        self.assertEqual(enero['grafico']['meses'][0]['largo'], 'enero 2026')
        self.assertEqual(enero['grafico']['meses'][12]['largo'], 'enero 2027')
        self.assertEqual(enero['grafico']['liquidez']['real'][:12], [1000.0 * m for m in range(1, 13)])
        self.assertIsNone(enero['grafico']['liquidez']['real'][12])

    def test_enero_sin_apuntar_se_avisa_y_no_es_una_caida(self):
        r = self.ver((2027, 1, 1))
        self.assertContains(r, 'Enero 2027 está sin apuntar')
        self.assertContains(r, 'Lo que ves es de dic 2026')
        enero = r.context['meses'][0]
        self.assertTrue(enero['sin_datos'])
        self.assertIsNone(enero['cifras'][0]['cambio'])
        # Con lo que había, para apuntar encima.
        self.assertEqual(enero['celdas'][0]['antes'], D('12000'))

    def test_diciembre_ya_cerrado_entra_en_el_ritmo(self):
        self.assertEqual(self.ver((2026, 12, 31)).context['analisis']['liquidez']['n_meses'], 10)
        a = self.ver((2027, 1, 1)).context['analisis']['liquidez']
        self.assertEqual(a['n_meses'], 11)
        self.assertEqual((a['meses'][-1]['año'], a['meses'][-1]['mes']), (2026, 12))
        self.assertAlmostEqual(a['real']['ahorro']['mediana'], 1000)

    def test_enero_se_mide_contra_diciembre(self):
        self.saldo(2027, 1, 12500)
        r = self.ver((2027, 2, 3)).context
        a = r['analisis']['liquidez']
        self.assertEqual((a['meses'][-1]['año'], a['meses'][-1]['mes'], a['meses'][-1]['ahorro']), (2027, 1, 500))
        enero = next(m for m in r['meses'] if (m['año'], m['mes']) == (2027, 1))
        self.assertEqual(enero['cifras'][0]['cambio'], D('500'))

    def test_el_año_que_acaba_se_sigue_pudiendo_elegir(self):
        r = self.ver((2027, 1, 1), año='2026')
        self.assertEqual(r.context['ventana'].año, 2026)
        self.assertEqual([m['mes'] for m in r.context['meses']], list(range(12, 0, -1)))
        self.assertEqual(r.context['años'][:2], [2027, 2026])

    def test_un_año_que_no_ha_empezado_son_los_ultimos_doce_meses(self):
        self.assertIsNone(self.ver((2026, 12, 31), año='2027').context['ventana'].año)

    def test_los_simuladores_no_pierden_la_media(self):
        for fecha in ((2026, 12, 31), (2027, 1, 1), (2027, 2, 15)):
            with self.subTest(fecha=fecha), en_fecha(*fecha):
                fuentes = self.client.get(reverse('finanzas:simulador_vivienda')).context['sim_data']['fuentes']
                self.assertTrue(fuentes['media']['disponible'])
                self.assertEqual(fuentes['mediana']['ahorro'], 1000)

    def test_diciembre_se_congela_y_enero_no(self):
        from finanzas.models import CierreMensual
        self.ver((2027, 1, 1))
        cierres = set(CierreMensual.objects.values_list('año', 'mes'))
        self.assertIn((2026, 12), cierres)
        self.assertNotIn((2027, 1), cierres)

    def test_las_demas_paginas_abren_el_1_de_enero(self):
        for nombre in ('dashboard', 'finanzas:vista_distribucion', 'finanzas:resumen_anual',
                       'finanzas:listar_fondos', 'finanzas:listar_gastos', 'finanzas:listar_propiedades'):
            with self.subTest(nombre=nombre), en_fecha(2027, 1, 1):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)


class PatrimonioTotalTests(BaseEvolucion):
    def serie(self, metrica='total', **ventana):
        lectura = evolucion.leer(self.hogar, evolucion.Ventana(hoy=_date(2026, 12, 30), **ventana))
        return dict(zip([evolucion.de_t(t) for t in lectura['ventana'].ts], lectura['metricas'][metrica]['serie'])), lectura

    def test_es_lo_financiero_mas_las_casas_sin_la_deuda(self):
        self.saldo(2026, 12, 5000)
        self.saldo(2026, 12, 3000, self.cartera)
        self.piso(_date(2020, 1, 1))
        with en_fecha(2026, 12, 30):
            m = self.serie()[1]['metricas']
        self.assertEqual([m[k]['valor'] for k in evolucion.METRICAS], [D('5000'), D('8000'), D('98000')])

    def test_un_mes_sin_tasar_vale_lo_ultimo_apuntado_y_se_marca(self):
        self.año_entero()
        piso = self.piso(_date(2020, 1, 1))
        for mes, valor in ((6, 140000), (10, 150000)):
            HistorialPropiedad.objects.create(propiedad=piso, mes=mes, valor_mercado=valor,
                                              deuda_hipotecaria=60000, **{'año': 2026})
        with en_fecha(2026, 12, 30):
            serie, lectura = self.serie()
            grafico = evolucion.grafico(lectura)
        self.assertEqual(serie[(2026, 2)], D('82000'))    # antes de la primera tasación, la primera
        self.assertEqual(serie[(2026, 8)], D('88000'))    # la de junio
        self.assertEqual(serie[(2026, 11)], D('101000'))  # la de octubre
        self.assertEqual([i for i, e in enumerate(grafico['estimado']) if not e], [6, 10, 12])

    def test_comprar_una_casa_no_es_gastar(self):
        for mes in range(1, 12):
            self.saldo(2026, mes, 50000 + 1000 * mes)
        self.saldo(2026, 12, 22000)  # 40.000 de entrada
        self.piso(_date(2026, 12, 29), valor_actual=D('100000'), deuda_hipotecaria=D('60000'))
        with en_fecha(2026, 12, 30):
            serie, lectura = self.serie()
            self.assertEqual(serie[(2026, 11)], D('61000'))
            self.assertEqual(serie[(2026, 12)], D('62000'))
            self.assertIn('compra de Piso', lectura['metricas']['liquidez']['frase'])
        with en_fecha(2027, 1, 1):
            a = evolucion.leer(self.hogar, evolucion.Ventana())['analisis']
        # Diciembre ya está cerrado, pero no cuenta como un mes normal.
        self.assertEqual(a['liquidez']['n_meses'], 10)
        self.assertAlmostEqual(a['liquidez']['real']['ahorro']['media'], 1000)
        self.assertEqual(a['sin_contar'], ['dic 2026, por la compra de Piso'])

    def test_la_deuda_no_cae_de_golpe_en_el_punto_de_partida(self):
        piso = self.piso(_date(2017, 3, 15))
        Hipoteca.objects.create(
            propiedad=piso, capital_inicial=D('180000'), fecha_firma=_date(2017, 3, 15), plazo_meses=360,
            tipo_inicial_pct=D('3'), saldo_conocido=D('80000'), saldo_conocido_fecha=_date(2026, 10, 1),
            cuota_conocida=D('700'))
        from finanzas.hipoteca_propiedad import deuda_fin_de_mes
        junio = deuda_fin_de_mes(piso, 2026, 6)
        self.assertGreater(junio, D('80000'))
        self.assertLess(junio, D('83000'))

    def test_una_cuenta_archivada_sigue_en_los_meses_en_que_tuvo_dinero(self):
        vieja = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Vieja', tipo_fondo='comun', activo=False)
        self.saldo(2026, 5, 700, vieja)
        self.saldo(2026, 5, 300)
        self.saldo(2026, 12, 900)
        with en_fecha(2026, 12, 30):
            filas = {f['mes']: f for f in evolucion.meses(self.hogar, self.serie()[1])}
        self.assertEqual(filas[5]['cifras'][0]['valor'], D('1000'))
        self.assertEqual({c['fondo'].nombre for c in filas[5]['celdas']}, {'Común', 'Vieja'})
        self.assertEqual({c['fondo'].nombre for c in filas[12]['celdas']}, {'Común'})

    def test_un_mes_con_solo_los_depositos_no_es_una_caida(self):
        from finanzas.models import Inversion, MovimientoInversion
        self.saldo(2026, 11, 5000)
        deposito = Inversion.objects.create(usuario=self.ana, nombre='Depósito', tipo='DEPOSITO',
                                            deposito_tipo_interes=D('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(inversion=deposito, fecha=_date(2026, 10, 1), tipo='COMPRA',
                                           cantidad=D('2000'), precio_unitario=D('1'))
        with en_fecha(2026, 12, 30):
            serie, lectura = self.serie('liquidez')
        self.assertIsNone(serie[(2026, 12)])
        self.assertEqual(lectura['metricas']['liquidez']['valor'], D('7000'))

    def test_apuntar_una_casa_vuelve_a_donde_estabas(self):
        piso = self.piso(_date(2020, 1, 1))
        datos = {'propiedad_id': piso.id, 'mes': 3, 'año': 2026, 'valor_mercado': '120000', 'deuda_hipotecaria': '1'}
        url = reverse('finanzas:registrar_historial_propiedad')
        self.assertEqual(self.client.post(url, {**datos, 'destino': '/finanzas/evolucion/?año=2026'}).url,
                         '/finanzas/evolucion/?a%C3%B1o=2026')
        self.assertEqual(self.client.post(url, {**datos, 'destino': 'https://malo.example/'}).url,
                         reverse('finanzas:vista_evolucion'))


class PrevisionTests(BaseEvolucion):
    """Los doce meses que vienen: el último saldo y lo que dice Distribución."""

    def setUp(self):
        super().setUp()
        self.saldo(2026, 11, 9000)
        self.saldo(2026, 12, 10000)
        # 3.000 € al mes de nómina, 1.000 € de gastos.
        PartidaGasto.objects.create(
            hogar=self.hogar, nombre='Casa', importe=D('1000'), periodicidad='mensual')

    def test_doce_meses_desde_el_ultimo_saldo(self):
        r = self.ver((2026, 12, 30)).context
        filas, g = r['prevision'], r['grafico']
        self.assertEqual([f['nombre'] for f in filas][::11], ['ene 2027', 'dic 2027'])
        self.assertEqual(filas[0]['liquidez'], D('12000'))
        self.assertEqual(filas[-1]['total'], D('34000'))
        self.assertEqual(len(g['meses']), 25)
        # La línea sale del último punto real y no pisa lo ya vivido.
        self.assertEqual(g['liquidez']['previsto'][11:14], [None, 10000.0, 12000.0])
        self.assertEqual(g['liquidez']['real'][12:14], [10000.0, None])
        self.assertIn('diciembre de 2027', g['liquidez']['frase_prevista'])

    def test_con_el_mes_sin_apuntar_ese_mes_tambien_se_espera(self):
        r = self.ver((2027, 1, 1)).context
        self.assertEqual([f['nombre'] for f in r['prevision']][::12], ['ene 2027', 'ene 2028'])
        self.assertEqual(r['grafico']['liquidez']['previsto'][11:13], [10000.0, 12000.0])

    def test_un_ingreso_de_un_mes_suelto_solo_sube_ese_mes(self):
        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.ana, nombre='Bonus', tipo='variable', modo_entrada='periodo',
            importe_declarado=D('5000'), es_bruto=False, num_pagas=1, periodicidad='anual', meses_cobro='3')
        filas = self.ver((2026, 12, 30)).context['prevision']
        self.assertEqual([f['queda'] for f in filas][:4], [D('2000'), D('2000'), D('7000'), D('2000')])

    def test_lo_que_se_invierte_no_es_liquidez(self):
        flujo = {'ingreso_base_hogar': D('3000'), 'total_gastos_all': D('1000'), 'total_inversion': D('500')}
        with en_fecha(2026, 12, 30):
            lectura = evolucion.leer(self.hogar, evolucion.Ventana())
            with mock.patch.object(evolucion, 'flujos_de', lambda h, ts: dict.fromkeys(ts, flujo)):
                fila = evolucion.prever(self.hogar, lectura)[-1]
        self.assertEqual((fila['liquidez'], fila['patrimonio']), (D('28000'), D('34000')))

    def test_en_el_total_la_hipoteca_baja_y_la_casa_vale_lo_de_hoy(self):
        piso = self.piso(_date(2020, 1, 1))
        Hipoteca.objects.create(
            propiedad=piso, capital_inicial=D('100000'), fecha_firma=_date(2020, 1, 1),
            plazo_meses=240, tipo_inicial_pct=D('2'))
        filas = self.ver((2026, 12, 30)).context['prevision']
        netos = [f['total'] - f['patrimonio'] for f in filas]
        self.assertEqual(netos, sorted(netos))
        self.assertGreater(netos[-1], netos[0])
        self.assertLess(netos[-1], D('150000'))

    def test_una_casa_comprada_despues_de_los_saldos_no_se_cuenta_dos_veces(self):
        self.piso(_date(2027, 1, 1))
        filas = self.ver((2027, 1, 2)).context['prevision']
        self.assertEqual(filas[-1]['total'], filas[-1]['patrimonio'])

    def test_un_año_natural_o_sin_saldos_no_llevan_prevision(self):
        r = self.ver((2026, 12, 30), año='2026').context
        self.assertEqual((r['prevision'], len(r['grafico']['meses'])), ([], 13))
        SaldoRealFondo.objects.all().delete()
        r = self.ver((2026, 12, 30))
        self.assertEqual(r.context['prevision'], [])
        self.assertNotContains(r, 'id="mas-previsto"')
