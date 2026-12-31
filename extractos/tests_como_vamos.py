"""Cómo vamos: lo que queda por partida, lo que va aparte y lo que falta."""
import calendar
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Hogar
from finanzas.models import CategoriaGasto, FondoFamiliar, PartidaGasto, SaldoRealFondo

from . import cuentas
from .models import Etiqueta, MovimientoBancario


class Base(TestCase):
    # Un mes ya pasado: el resultado no depende del día en que se ejecute.
    anio, mes = 2026, 3

    def setUp(self):
        self.user = User.objects.create_user('ana', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        self.user.userprofile.hogar = self.hogar
        self.user.userprofile.save()
        self.client.force_login(self.user)
        self.fijo = self.cat('Luz fija', 'fijo', 100)
        self.super_ = self.cat('Súper', 'variable', 400)
        self.cenas = self.cat('Cenas', 'discrecional', 200)

    def cat(self, nombre, tipo, limite=None):
        c = CategoriaGasto.objects.create(hogar=self.hogar, nombre=nombre, tipo=tipo)
        if limite:
            PartidaGasto.objects.create(hogar=self.hogar, categoria=c, nombre=nombre, importe=D(limite),
                                        periodicidad='mensual')
        return c

    def mov(self, importe, cat=None, dia=5, concepto=None, saldo=None, fecha=None, **kw):
        return MovimientoBancario.objects.create(
            hogar=self.hogar, fecha=fecha or date(self.anio, self.mes, dia), importe=D(str(importe)),
            concepto=concepto or f'x{MovimientoBancario.objects.count()}', categoria=cat,
            saldo=None if saldo is None else D(str(saldo)), **kw)

    def panel(self, **q):
        r = self.client.get(reverse('extractos:listar'), {'anio': self.anio, 'mes': self.mes, **q})
        self.assertEqual(r.status_code, 200)
        return r.context['panel']

    def fila(self, nombre, lista='filas'):
        return next(x for x in self.panel()['como'][lista] if x['nombre'] == nombre)


class PartidasTests(Base):
    def test_lo_que_queda_es_del_dia_a_dia_sin_los_recibos(self):
        self.mov(-60, self.fijo)
        self.mov(-150, self.super_)
        cv = self.panel()['como']
        self.assertEqual((cv['limite'], cv['gastado'], cv['queda']), (D('600'), D('150'), D('450')))
        self.assertEqual(self.fila('Cenas')['queda'], D('200'))   # sin gastar también sale

    def test_las_barras_llevan_punto_decimal(self):
        # «33,3%» no es CSS: el navegador lo ignora y la barra sale llena.
        self.mov(-133.2, self.super_)
        r = self.client.get(reverse('extractos:listar'), {'anio': self.anio, 'mes': self.mes})
        self.assertContains(r, 'style="width:33.3%;"')

    def test_si_los_recibos_se_pasan_se_resta(self):
        self.mov(-130, self.fijo)
        self.assertEqual(self.panel()['como']['queda'], D('570'))

    def test_lo_peor_va_primero(self):
        otra = self.cat('Taxis', 'discrecional')
        self.mov(-390, self.super_)
        self.mov(-250, self.cenas)
        self.mov(-20, otra)
        self.mov(-5)
        cv = self.panel()['como']
        self.assertEqual([(x['nombre'], x['estado']) for x in cv['filas']],
                         [('Cenas', 'mal'), ('Taxis', 'sin'), ('Sin categorizar', 'sin'), ('Súper', 'bien')])
        self.assertEqual(cv['gastado'], D('665'))

    def test_con_techo_de_bloque(self):
        PartidaGasto.objects.create(hogar=self.hogar, bloque='discrecional', nombre='Techo', importe=D('900'),
                                    periodicidad='mensual')
        self.mov(-100, self.cat('Taxis', 'discrecional'))
        cv = self.panel()['como']
        self.assertEqual((cv['limite'], cv['gastado']), (D('1300'), D('100')))
        self.assertNotIn('Taxis', [x['nombre'] for x in cv['filas']])

    def test_el_mes_en_curso_reparte_por_semanas_y_avisa_del_ritmo(self):
        dia = date(2026, 3, 10)
        self.mov(-300, self.super_, dia=2)
        with mock.patch('extractos.como_vamos.date', wraps=date) as d:
            d.today.return_value = dia
            cv = self.panel()['como']
        self.assertEqual(cv['quedan_dias'], 22)
        self.assertEqual(round(cv['por_semana']), round(D('300') * 7 / 22))
        self.assertEqual(next(x for x in cv['filas'] if x['nombre'] == 'Súper')['estado'], 'ojo')

    def test_con_filtros_o_el_anio_entero_no_sale(self):
        self.mov(-10, self.super_)
        for q in ({'mes': 'all'}, {'categoria': self.super_.id}, {'q': 'x'}):
            self.assertIsNone(self.panel(**q)['como'])
        r = self.client.get(reverse('extractos:listar'), {'anio': self.anio, 'mes': self.mes})
        self.assertContains(r, 'data-vista="como"')


class AparteTests(Base):
    def setUp(self):
        super().setUp()
        self.obra = Etiqueta.objects.create(hogar=self.hogar, nombre='Obra', aparte=True, presupuesto=D('1000'))

    def test_no_cuenta_en_el_mes_y_si_en_lo_suyo(self):
        self.mov(-50, self.super_)
        m = self.mov(-700, self.super_)
        m.etiquetas.add(self.obra)
        p = self.panel()
        self.assertEqual((p['kpi_gasto_abs'], p['total_aparte'], p['num_traspasos_periodo']), (D('50'), D('700'), 0))
        x = p['como']['aparte'][0]
        self.assertEqual((x['gastado'], x['queda'], x['del_mes']), (D('700'), D('300'), D('700')))
        # Filtrando por ella sí se ve su total.
        self.assertEqual(self.panel(etiqueta=self.obra.id)['kpi_gasto_abs'], D('700'))
        # Sigue siendo gasto para la ficha de la casa.
        m.refresh_from_db()
        self.assertTrue(m.cuenta_como_gasto)
        r = self.client.get(reverse('extractos:desglose_categoria'),
                            {'anio': self.anio, 'mes': self.mes, 'categoria': self.super_.id})
        self.assertEqual(r.context['total'], D('50'))

    def test_quitar_desmarcar_o_borrar_la_devuelve_al_mes(self):
        m = self.mov(-700, self.super_)

        def aparte():
            m.refresh_from_db()
            return m.aparte
        m.etiquetas.add(self.obra)
        self.assertTrue(aparte())
        m.etiquetas.remove(self.obra)
        self.assertFalse(aparte())
        m.etiquetas.add(self.obra)
        self.client.post(reverse('extractos:etiquetas'), {
            'accion': 'editar', 'etiqueta_id': self.obra.id, 'nombre': 'Obra', 'color': '#112233'})
        self.assertFalse(aparte())
        self.client.post(reverse('extractos:etiquetas'), {
            'accion': 'editar', 'etiqueta_id': self.obra.id, 'nombre': 'Obra', 'aparte': '1', 'presupuesto': '1500,5'})
        self.obra.refresh_from_db()
        self.assertEqual((aparte(), self.obra.presupuesto), (True, D('1500.50')))
        self.obra.delete()
        self.assertFalse(aparte())

    def test_un_cobro_repartido_lleva_sus_partes(self):
        from .reparto import crear_partes
        m = self.mov(-100, self.super_)
        crear_partes(m, [{'importe': D('-60'), 'categoria': self.super_}, {'importe': D('-40'), 'categoria': self.cenas}])
        m.etiquetas.add(self.obra)
        p = self.panel()
        self.assertEqual((p['kpi_gasto_abs'], p['como']['aparte'][0]['gastado']), (D('0'), D('100')))

    def test_un_presupuesto_malo_no_se_guarda(self):
        for malo in ('-5', 'NaN', 'hola'):
            self.client.post(reverse('extractos:etiquetas'), {
                'accion': 'crear', 'nombre': 'Mala', 'aparte': '1', 'presupuesto': malo})
        self.assertFalse(Etiqueta.objects.filter(nombre='Mala').exists())


class CuentasTests(Base):
    def setUp(self):
        super().setUp()
        self.a = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Banco A')
        self.b = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Banco B')

    def cadena(self, inicio, *pasos, **kw):
        saldo, salida = D(str(inicio)), []
        for dia, importe in pasos:
            saldo += D(str(importe))
            salida.append(self.mov(importe, dia=dia, saldo=saldo, **kw))
        return salida

    def test_separa_cuentas_por_su_saldo_aunque_vuelva_al_mismo(self):
        a = self.cadena(1000, (1, -50), (1, 200), (1, -200), (3, -10))
        b = self.cadena(77, (1, -5), (2, -7))
        t = cuentas.tramos(a + b)
        self.assertEqual(sorted((len(x['movimientos']), x['inicio'], x['fin']) for x in t),
                         [(2, D('77'), D('65')), (4, D('1000'), D('940'))])

    def test_nombrar_heredar_y_avisar_del_hueco(self):
        primero = self.cadena(1000, (1, -50), (2, -10))
        self.cadena(818, (4, -18))    # faltan 122 entre medias
        url = reverse('extractos:nombrar_cuenta', args=[primero[0].pk])
        self.client.post(url, {'fondo_id': self.a.pk})
        est = self.panel()['como']['cuentas']
        self.assertEqual((len(est['sin_nombre']), est['huecos']), (1, []))
        self.client.post(reverse('extractos:nombrar_cuenta', args=[est['sin_nombre'][0]['id']]), {'fondo_id': self.a.pk})
        est = self.panel()['como']['cuentas']
        self.assertEqual([h['importe'] for h in est['huecos']], [D('-122')])
        self.assertTrue(est['atrasadas'])       # llega al día 4 de un mes acabado
        nuevo = self.mov(-100, dia=28, saldo=700)
        cuentas.heredar(self.hogar)
        nuevo.refresh_from_db()
        self.assertEqual(nuevo.fondo_id, self.a.pk)
        self.assertFalse(self.panel()['como']['cuentas']['atrasadas'])

    def test_solo_avisa_de_lo_del_mes_que_se_mira(self):
        self.mov(-10, fecha=date(2026, 2, 10), saldo=90)
        self.assertEqual(self.panel()['como']['cuentas']['sin_nombre'], [])

    def test_el_mismo_apunte_dos_veces_no_es_un_hueco(self):
        x = self.cadena(500, (1, -20), (2, -30))
        self.mov(-30, dia=2, saldo=450, concepto='en otro idioma')
        cuentas.nombrar(self.hogar, x[0], self.a)
        self.assertEqual(self.panel()['como']['cuentas']['huecos'], [])

    def test_no_se_nombra_lo_de_otro_hogar(self):
        otro = Hogar.objects.create(nombre='Otra', creado_por=self.user)
        ajeno = FondoFamiliar.objects.create(hogar=otro, nombre='Ajeno')
        m = self.cadena(10, (1, -1))[0]
        r = self.client.post(reverse('extractos:nombrar_cuenta', args=[m.pk]), {'fondo_id': ajeno.pk})
        self.assertEqual(r.status_code, 404)

    def test_efectivo_sin_apuntar(self):
        caja = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Caja', producto='efectivo')
        for mes, saldo in ((2, 2000), (3, 800)):
            SaldoRealFondo.objects.create(fondo=caja, año=2026, mes=mes, saldo=D(saldo))
        self.mov(-200, self.super_, manual=True)
        neutra = CategoriaGasto.objects.create(hogar=self.hogar, nombre='T', tipo='traspaso', computo='neutro')
        self.mov(-300, neutra, concepto='REINTEGRO CAJERO')
        cv = self.panel()['como']
        self.assertEqual(cv['efectivo'], {'ido': D('1500'), 'apuntado': D('200'), 'falta': D('1300')})
        p = self.panel()
        self.assertEqual((p['kpi_gasto_abs'], p['presupuesto']['gastado'], p['presupuesto']['ritmo']['llevado_hoy']),
                         (D('1500'), D('1500'), 1500.0))
        self.assertEqual(self.panel(categoria=self.super_.id)['kpi_gasto_abs'], D('200'))
        # Cuenta en lo gastado: 200 apuntados y 1.300 sin apuntar, de 600.
        self.assertEqual((cv['gastado'], cv['queda']), (D('1500'), D('-900')))
        self.assertEqual(self.fila('Efectivo sin apuntar')['gastado'], D('1300'))
