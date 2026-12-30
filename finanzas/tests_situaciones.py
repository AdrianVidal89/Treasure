"""Una temporada en la que alguien no cobra lo de siempre."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Hogar
from finanzas import evolucion
from finanzas.cierres import flujo_del_mes
from finanzas.distribucion import DatosReparto, ahorro_esperado, calcular_flujos
from finanzas.models import (
    AjusteIngresoMensual, CierreMensual, FuenteIngreso, LineaSituacion, SituacionEspecial,
)

D = Decimal
AÑO = datetime.date.today().year + 1


class SituacionesTests(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user('ana', password='x', first_name='Ana')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.ana)
        self.ana.userprofile.hogar = self.hogar
        self.ana.userprofile.save()
        self.nomina = self.fuente('Nómina', 2000)
        self.guardias = self.fuente('Guardias', 1500)
        self.extra = self.fuente('Extra', 1000, modo_entrada='periodo', periodicidad='semestral', meses_cobro='6,12')
        self.client.force_login(self.ana)

    def fuente(self, nombre, importe, **extra):
        return FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.ana, nombre=nombre, importe_declarado=D(importe), es_bruto=False,
            **{'modo_entrada': 'periodo', 'periodicidad': 'mensual', **extra})

    def situacion(self, desde, hasta, nombre='Baja', **lineas):
        s = SituacionEspecial.objects.create(
            hogar=self.hogar, usuario=self.ana, nombre=nombre,
            desde=datetime.date(*desde, 1), hasta=datetime.date(*hasta, 1))
        for fuente, importe in lineas.items():
            LineaSituacion.objects.create(situacion=s, fuente=getattr(self, fuente), importe=D(importe))
        return s

    def flujo(self, mes, año=AÑO):
        return calcular_flujos(self.hogar, mes=mes, anio=año)

    def entra(self, mes, año=AÑO):
        return self.flujo(mes, año)['ingreso_base_hogar']

    def test_solo_cambia_mientras_dura(self):
        self.situacion((AÑO, 2), (AÑO, 4), guardias=600)
        self.assertEqual([self.entra(m) for m in (1, 2, 4, 5)], [D('3500'), D('2600'), D('2600'), D('3500')])
        self.assertEqual(self.entra(2, AÑO + 1), D('3500'))

    def test_la_base_del_mes_tambien_y_no_parece_un_extra(self):
        self.situacion((AÑO, 2), (AÑO, 4), guardias=600, nomina=2500)
        d = self.flujo(2)
        self.assertEqual(d['ingreso_base_puro_hogar'], D('3100'))
        dm = d['datos_miembros'][0] if isinstance(d['datos_miembros'], list) else list(d['datos_miembros'].values())[0]
        self.assertEqual(dm['extras_mes'], [])
        self.assertEqual(dm['situaciones'], [{'nombre': 'Baja', 'hasta': f'abril de {AÑO}'}])

    def test_no_se_cobra(self):
        self.situacion((AÑO, 5), (AÑO, 6), guardias=0, extra=0)
        self.assertEqual([self.entra(5), self.entra(6), self.entra(12)], [D('2000'), D('2000'), D('4500')])

    def test_un_ingreso_no_mensual_cambia_solo_cuando_toca(self):
        self.situacion((AÑO, 5), (AÑO, 7), extra=400)
        self.assertEqual([self.entra(m) for m in (5, 6, 7)], [D('3500'), D('3900'), D('3500')])

    def test_la_paga_extra_de_un_anual_sigue(self):
        self.guardias.delete()
        self.extra.delete()
        FuenteIngreso.objects.filter(id=self.nomina.id).update(
            modo_entrada='anual', importe_declarado=D('28000'), num_pagas=14, meses_pagas_extras='6,12')
        self.situacion((AÑO, 5), (AÑO, 6), nomina=1500)
        self.assertEqual([self.entra(5), self.entra(6)], [D('1500'), D('3500')])

    def test_lo_declarado_manda(self):
        self.situacion((AÑO, 2), (AÑO, 2), guardias=600)
        AjusteIngresoMensual.objects.create(fuente=self.guardias, mes=2, importe_real=D('700'), **{'año': AÑO})
        self.assertEqual(self.entra(2), D('2700'))

    def test_si_se_pisan_manda_la_que_empezo_despues(self):
        self.situacion((AÑO, 3), (AÑO, 3), guardias=0)
        self.situacion((AÑO, 1), (AÑO, 6), guardias=600, nomina=2100)
        self.assertEqual([self.entra(2), self.entra(3)], [D('2700'), D('2100')])

    def test_un_ingreso_fuera_del_reparto_tambien(self):
        FuenteIngreso.objects.filter(id=self.guardias.id).update(incluir_en_distribucion=False)
        self.situacion((AÑO, 2), (AÑO, 2), guardias=600)
        self.assertEqual(self.flujo(1)['ingreso_total_hogar'] - self.flujo(2)['ingreso_total_hogar'], D('900'))

    def test_cruza_de_año_y_llega_a_la_prevision(self):
        self.situacion((AÑO, 12), (AÑO + 1, 1), guardias=0)
        ts = [evolucion.t_de(AÑO, 11), evolucion.t_de(AÑO, 12), evolucion.t_de(AÑO + 1, 1), evolucion.t_de(AÑO + 1, 2)]
        flujos = evolucion.flujos_de(self.hogar, ts)
        self.assertEqual([flujos[t]['ingreso_base_hogar'] for t in ts], [D('3500'), D('3000'), D('2000'), D('3500')])

    def test_el_mes_normal_no_cambia_pero_el_año_si(self):
        antes = ahorro_esperado(self.hogar, AÑO)
        self.situacion((AÑO, 2), (AÑO, 3), guardias=500)
        despues = ahorro_esperado(self.hogar, AÑO)
        self.assertEqual(despues['mensual'], antes['mensual'])
        self.assertEqual(antes['anual'] - despues['anual'], D('2000'))

    def test_los_meses_cerrados_no_se_tocan(self):
        hoy = datetime.date.today()
        t = evolucion.t_de(hoy.year, hoy.month) - 1
        año, mes = evolucion.de_t(t)
        # Sin la foto que se hizo al ir dando de alta los ingresos.
        CierreMensual.objects.all().delete()
        self.situacion((año, mes), (hoy.year, hoy.month), guardias=0)
        self.assertTrue(CierreMensual.objects.filter(hogar=self.hogar, mes=mes, **{'año': año}).exists())
        normal = D('4500') if mes in (6, 12) else D('3500')
        self.assertEqual(flujo_del_mes(self.hogar, mes, año)['ingreso_base_hogar'], normal)

    # ── La pantalla ──

    def guardar(self, **datos):
        return self.client.post(reverse('finanzas:guardar_situacion'), {
            'usuario_id': self.ana.id, 'nombre': 'Baja maternal', 'mes': 11, 'anio': AÑO, 'meses': 4,
            f'modo_{self.nomina.id}': 'igual', f'modo_{self.guardias.id}': 'otro',
            f'importe_{self.guardias.id}': '600.50', f'modo_{self.extra.id}': 'nada', **datos})

    def test_crear_cambiar_y_quitar(self):
        r = self.guardar()
        self.assertTrue(r.url.endswith(f'#persona-{self.ana.id}'))
        s = SituacionEspecial.objects.get()
        self.assertEqual((s.desde, s.hasta, s.meses), (datetime.date(AÑO, 11, 1), datetime.date(AÑO + 1, 2, 1), 4))
        self.assertEqual({li.fuente_id: li.importe for li in s.lineas.all()},
                         {self.guardias.id: D('600.50'), self.extra.id: D('0')})
        self.assertContains(self.client.get(reverse('finanzas:listar_ingresos')), 'Baja maternal')
        self.assertContains(self.client.get(reverse('finanzas:vista_distribucion'), {'mes': 12, 'anio': AÑO}),
                            f'Baja maternal · hasta febrero de {AÑO + 1}')

        self.guardar(situacion_id=s.id, meses=1, **{f'modo_{self.extra.id}': 'igual'})
        s = SituacionEspecial.objects.get()
        self.assertEqual((s.meses, s.lineas.count()), (1, 1))

        self.client.post(reverse('finanzas:eliminar_situacion', args=[s.id]))
        self.assertEqual(SituacionEspecial.objects.count(), 0)
        self.assertEqual(self.entra(11), D('3500'))

    def test_lo_que_no_vale_no_se_guarda(self):
        for malo in ({'meses': 0}, {'meses': ''}, {'mes': 13}, {'anio': 'x'},
                     {f'importe_{self.guardias.id}': ''}, {f'importe_{self.guardias.id}': '-5'},
                     {f'importe_{self.guardias.id}': 'NaN'},
                     {f'modo_{self.guardias.id}': 'igual', f'modo_{self.extra.id}': 'igual'}):
            self.guardar(**malo)
            self.assertEqual(SituacionEspecial.objects.count(), 0, malo)

    def test_no_se_toca_lo_de_otro_hogar(self):
        s = self.situacion((AÑO, 2), (AÑO, 2), guardias=0)
        luis = User.objects.create_user('luis', password='x')
        luis.userprofile.hogar = Hogar.objects.create(nombre='Otra', creado_por=luis)
        luis.userprofile.save()
        self.client.force_login(luis)
        self.assertEqual(self.guardar().status_code, 404)
        self.assertEqual(self.guardar(situacion_id=s.id).status_code, 404)
        self.assertEqual(self.client.post(reverse('finanzas:eliminar_situacion', args=[s.id])).status_code, 404)

    def test_las_situaciones_se_leen_una_vez_para_todo_el_año(self):
        self.situacion((AÑO, 2), (AÑO, 4), guardias=600)
        datos = DatosReparto(self.hogar)
        calcular_flujos(self.hogar, mes=1, anio=AÑO, datos=datos)
        with self.assertNumQueries(0):
            calcular_flujos(self.hogar, mes=2, anio=AÑO, datos=datos)
