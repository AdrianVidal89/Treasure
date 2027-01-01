"""Una inversión que se puede vender cuando se quiera cuenta como dinero
disponible si se marca en Fondos; las demás siguen en Invertido."""
import datetime
from decimal import Decimal as D

from django.urls import reverse

from extractos.cuadre import _lado_evolucion

from .ahorro import sale_de_liquidez
from .cierres import congelar_mes, flujo_del_mes
from .distribucion import calcular_flujos
from .models import CierreMensual, SaldoRealFondo
from .tests_para_ahorro import Base
from .views_evolucion import (_delta_esperado_mes, _saldos_liquidez_patrimonio,
                              celdas_del_mes, saldos_del_mes)


class DisponibleTests(Base):
    def setUp(self):
        super().setUp()
        self.hoy = datetime.date.today()
        self.acciones = self.fondo('Acciones', 'acciones')
        for f, v in ((self.conjunta, '1000'), (self.cartera, '30000'), (self.acciones, '11000')):
            self.saldo(f, v)
        self.client.force_login(self.user)

    def saldo(self, fondo, valor, fecha=None):
        fecha = fecha or self.hoy
        SaldoRealFondo.objects.create(fondo=fondo, año=fecha.year, mes=fecha.month, saldo=D(valor))

    def marcar(self, fondo, si=True):
        fondo.disponible = si
        fondo.save()

    def cifras(self):
        """(disponible, total) por los dos caminos, que tienen que coincidir."""
        a, m = self.hoy.year, self.hoy.month
        uno = celdas_del_mes(self.hogar, a, m)[2:]
        self.assertEqual(uno, _saldos_liquidez_patrimonio(
            saldos_del_mes(self.hogar, a, m), hogar=self.hogar, fecha_depositos=self.hoy))
        return uno

    def test_solo_la_marcada_pasa_a_disponible_y_el_total_no_cambia(self):
        self.assertEqual(self.cifras(), (D('1000'), D('42000')))
        self.marcar(self.cartera)
        self.assertEqual(self.cifras(), (D('31000'), D('42000')))
        self.marcar(self.cartera, False)
        self.assertEqual(self.cifras(), (D('1000'), D('42000')))

    def test_se_marca_y_se_desmarca_desde_fondos(self):
        url = reverse('finanzas:editar_fondo', args=[self.cartera.id])
        datos = {'nombre': 'Cartera', 'producto': 'cartera_gestionada', 'color': '#2f6fe0'}
        self.client.post(url, {**datos, 'disponible': '1'})
        self.cartera.refresh_from_db()
        self.assertTrue(self.cartera.disponible)
        resp = self.client.get(reverse('finanzas:listar_fondos'))
        self.assertEqual((resp.context['liquidez_fondos'], resp.context['invertido_fondos']),
                         (D('31000'), D('11000')))
        self.assertContains(resp, 'Cuenta como disponible</span>', count=1)
        self.client.post(url, datos)
        self.cartera.refresh_from_db()
        self.assertFalse(self.cartera.disponible)

    def test_al_pasar_a_cuenta_se_quita_la_marca(self):
        self.marcar(self.cartera)
        self.cartera.producto = 'cuenta'
        self.cartera.save(update_fields=['producto'])
        self.cartera.refresh_from_db()
        self.assertEqual((self.cartera.tipo_fondo, self.cartera.disponible), ('comun', False))

    def test_mandar_dinero_a_una_marcada_no_baja_lo_disponible(self):
        self.regla(self.conjunta, '2000')
        self.regla(self.cartera, '200', ahorro=True)
        self.regla(self.acciones, '50')
        f = calcular_flujos(self.hogar)
        self.assertEqual(sale_de_liquidez(f), D('250'))
        antes = _delta_esperado_mes(f)
        self.marcar(self.cartera)
        f, _ = self.calcula()
        self.assertEqual((f['total_inversion'], sale_de_liquidez(f)), (D('250'), D('50')))
        self.assertEqual(_delta_esperado_mes(f), (antes[0] + 200, antes[1]))

    def test_en_un_mes_cerrado_vale_la_marca_de_hoy(self):
        self.regla(self.cartera, '200')
        pasado = self.hoy.replace(day=1) - datetime.timedelta(days=1)
        # Fuera la foto que se hizo al dar de alta el hogar, aún sin reglas.
        CierreMensual.objects.all().delete()
        congelar_mes(self.hogar, pasado.year, pasado.month)
        self.assertEqual(sale_de_liquidez(flujo_del_mes(self.hogar, pasado.month, pasado.year)), D('200'))
        self.marcar(self.cartera)
        f = flujo_del_mes(self.hogar, pasado.month, pasado.year)
        self.assertTrue(f['mes_cerrado'])
        self.assertEqual(sale_de_liquidez(f), D('0'))

    def test_el_cuadre_la_cuenta_pero_no_la_empareja_con_un_banco(self):
        pasado = self.hoy.replace(day=1) - datetime.timedelta(days=1)
        self.saldo(self.conjunta, '31000', pasado)
        self.marcar(self.cartera)
        evo = _lado_evolucion(self.hogar, self.hoy.year, self.hoy.month)
        # El dinero solo ha cambiado de sitio: no se ha gastado nada.
        self.assertEqual(evo['ahorro'], D('0'))
        fila = next(f for f in evo['filas'] if f['nombre'] == 'Cartera')
        self.assertEqual((fila['liquido'], fila['invertido']), (True, True))

    def test_inicio_y_simulador_dicen_lo_mismo(self):
        self.marcar(self.cartera)
        resp = self.client.get(reverse('dashboard'))
        self.assertEqual({c['clase']: c['importe'] for c in resp.context['composicion']},
                         {'liquidez': D('31000'), 'inversion': D('11000')})
        resp = self.client.get(reverse('finanzas:simulador_vivienda'))
        self.assertEqual(resp.context['capital_liquidez'], D('31000'))
