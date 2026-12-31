"""El ahorro lo dice cada envío, no el fondo; el fondo dice qué producto es."""
import importlib
from decimal import Decimal as D

from django.apps import apps
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Hogar, UserProfile

from .ahorro import desglose_ahorro
from .distribucion import calcular_flujos
from .models import (CategoriaGasto, FondoFamiliar, FuenteIngreso, Inversion,
                     PartidaGasto, ReglaReparto, SubsobreFondo)


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('adri', password='x', first_name='Adri')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo', modo_entrada='anual',
            importe_declarado=D('60000'), es_bruto=False, num_pagas=12, activo=True)  # 5.000 al mes
        self.nomina = self.fondo('Nómina', propietario=self.user, recibe_nomina=True)
        self.conjunta = self.fondo('Conjunta')
        self.deposito = self.fondo('Depósito', 'deposito')
        self.cartera = self.fondo('Cartera', 'cartera_gestionada')
        self.cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Casa', tipo='fijo')
        PartidaGasto.objects.create(hogar=self.hogar, categoria=self.cat, nombre='Súper', importe=D('2000'),
                                    periodicidad='mensual', fondo_asignado=self.conjunta)

    def fondo(self, nombre, producto='cuenta', **kw):
        return FondoFamiliar.objects.create(hogar=self.hogar, nombre=nombre, producto=producto, **kw)

    def regla(self, fondo, importe, ahorro=False):
        return ReglaReparto.objects.create(
            hogar=self.hogar, usuario=self.user, fondo=fondo, nombre=f'A {fondo}', tipo_regla='fijo',
            importe_fijo=D(importe), para_ahorro=ahorro)

    def envio(self, de, a, importe, ahorro=False):
        return SubsobreFondo.objects.create(fondo=de, fondo_destino=a, nombre='Envío',
                                            importe_manual=D(importe), para_ahorro=ahorro)

    def calcula(self):
        f = calcular_flujos(self.hogar)
        ah = desglose_ahorro(f)
        self.assertEqual(sum(x['importe'] for x in ah['destinos'] + ah['restas']), ah['ahorro'])
        self.assertEqual(f['total_ahorro'] + f['total_inversion'] + f['libre_total'], ah['ahorro'])
        return f, ah


class AhorroPorEnvioTests(Base):
    def test_lo_decide_el_envio_y_no_el_fondo(self):
        self.regla(self.conjunta, '2000')
        r = self.regla(self.deposito, '500')
        f, ah = self.calcula()
        self.assertEqual((ah['ahorro'], ah['apartado'], f['total_ahorro']), (D('3000'), D('0'), D('0')))
        r.para_ahorro = True
        r.save()
        f, ah = self.calcula()
        self.assertEqual((ah['ahorro'], ah['apartado'], f['total_ahorro']), (D('3000'), D('500'), D('500')))
        self.assertEqual([x['nombre'] for x in ah['a_ahorro']], ['Depósito'])

    def test_en_una_misma_cuenta_solo_cuenta_lo_marcado(self):
        self.regla(self.conjunta, '2400')
        self.regla(self.conjunta, '300', ahorro=True)
        _, ah = self.calcula()
        self.assertEqual({x['ahorro'] if 'ahorro' in x else False: x['importe']
                          for x in ah['destinos'] if x['nombre'] == 'Conjunta'},
                         {True: D('300'), False: D('400')})

    def test_encadenado_no_se_cuenta_dos_veces(self):
        self.regla(self.conjunta, '2500', ahorro=True)
        self.envio(self.conjunta, self.deposito, '500', ahorro=True)
        f, ah = self.calcula()
        self.assertEqual((ah['apartado'], f['total_ahorro']), (D('500'), D('500')))

    def test_lo_que_se_gasta_no_es_ahorro(self):
        self.regla(self.conjunta, '2000', ahorro=True)
        _, ah = self.calcula()
        self.assertEqual(ah['apartado'], D('0'))

    def test_invertir_marcado_cuenta_como_ahorro_y_como_inversion(self):
        self.regla(self.conjunta, '2000')
        self.regla(self.cartera, '400', ahorro=True)
        f, ah = self.calcula()
        self.assertEqual((ah['apartado'], ah['inversion'], f['total_inversion']), (D('400'),) * 3)

    def test_reservado_en_la_misma_cuenta_y_apartado_en_la_propia(self):
        self.regla(self.conjunta, '2300')
        self.envio(self.conjunta, None, '300', ahorro=True)
        self.regla(self.nomina, '100', ahorro=True)
        f, ah = self.calcula()
        self.assertEqual((ah['apartado'], f['total_ahorro']), (D('400'), D('400')))

    def test_se_cambia_con_un_toque(self):
        r, e = self.regla(self.deposito, '500'), self.envio(self.conjunta, self.deposito, '10')
        self.client.force_login(self.user)
        for que, x in (('regla', r), ('movimiento', e)):
            url = reverse('finanzas:marcar_ahorro', args=[que, x.id])
            self.assertEqual(self.client.get(url).status_code, 405)
            self.client.post(url, {'para_ahorro': '1'})
            x.refresh_from_db()
            self.assertTrue(x.para_ahorro)
        self.assertContains(self.client.get(reverse('finanzas:vista_distribucion')), 'Mandado a ahorrar')

    def test_no_se_toca_lo_de_otro_hogar(self):
        r = self.regla(self.deposito, '500')
        otro = User.objects.create_user('otro', password='x')
        perfil, _ = UserProfile.objects.get_or_create(user=otro)
        perfil.hogar = Hogar.objects.create(nombre='Otra', creado_por=otro)
        perfil.save()
        self.client.force_login(otro)
        resp = self.client.post(reverse('finanzas:marcar_ahorro', args=['regla', r.id]), {'para_ahorro': '1'})
        self.assertEqual(resp.status_code, 404)

    def test_mandar_dinero_lo_guarda_y_editar_sin_decirlo_no_lo_borra(self):
        self.client.force_login(self.user)
        self.client.post(reverse('finanzas:crear_subsobres', args=[self.conjunta.id]), {
            'nombre': 'Hucha', 'modo_importe': 'fijo', 'importe_manual': '50',
            'fondo_destino_id': self.deposito.id, 'para_ahorro': '1'})
        ss = SubsobreFondo.objects.get(nombre='Hucha')
        self.assertTrue(ss.para_ahorro)
        self.client.post(reverse('finanzas:editar_subsobres', args=[ss.id]), {
            'nombre': 'Hucha', 'modo_importe': 'fijo', 'importe_manual': '60', 'fondo_destino_id': self.deposito.id})
        ss.refresh_from_db()
        self.assertEqual((ss.para_ahorro, ss.importe_manual), (True, D('60')))

    def test_la_foto_antigua_se_lee_como_entonces(self):
        self.regla(self.conjunta, '2000')
        self.regla(self.deposito, '500')
        f = calcular_flujos(self.hogar)
        for fa in f['fondos_aportaciones']:
            del fa['ahorro_marcado']
            fa['fondo'] = {'nombre': fa['fondo'].nombre,
                           'producto': 'deposito' if fa['fondo'] == self.deposito else 'comun'}
        self.assertEqual(desglose_ahorro(f)['apartado'], D('500'))


class ProductoTests(Base):
    def test_los_detalles_del_producto(self):
        self.client.force_login(self.user)
        datos = {'nombre': 'Delegada', 'producto': 'cartera_gestionada', 'comision': '0,75', 'riesgo': '4',
                 'interes': '3', 'notas': 'Perfil medio'}
        self.client.post(reverse('finanzas:crear_fondo'), datos)
        f = FondoFamiliar.objects.get(nombre='Delegada')
        self.assertEqual((f.comision, f.riesgo, f.interes, f.tipo_fondo, f.puede_pagar),
                         (D('0.75'), 4, None, 'inversion', False))
        resp = self.client.get(reverse('finanzas:listar_fondos'))
        self.assertContains(resp, 'riesgo 4 de 7')
        self.assertContains(resp, 'Perfil medio')
        self.client.post(reverse('finanzas:editar_fondo', args=[f.id]), {
            'nombre': 'Delegada', 'producto': 'deposito', 'interes': '2.5', 'vencimiento': '2027-05-12'})
        f.refresh_from_db()
        self.assertEqual((f.tipo_fondo, f.comision, f.interes), ('comun', None, D('2.5')))
        self.assertContains(self.client.get(reverse('finanzas:listar_fondos')), 'vence el 12/05/2027')

    def test_un_detalle_malo_no_se_guarda(self):
        self.client.force_login(self.user)
        for malo in ({'interes': 'NaN'}, {'interes': '200'}, {'vencimiento': 'ayer'}):
            self.client.post(reverse('finanzas:crear_fondo'), {'nombre': 'Malo', 'producto': 'deposito', **malo})
        self.assertFalse(FondoFamiliar.objects.filter(nombre='Malo').exists())


class TraduccionTests(Base):
    """La migración traduce lo que había sin mover las cifras."""

    def test_traduce_productos_y_envios(self):
        m = importlib.import_module('finanzas.migrations.0047_ahorro_en_los_envios')
        viejo = {'Banco - Cartera Delegada': 'ahorro', 'Banco - Deposito': 'ahorro',
                 'Banco - Fondo Gestion Activa': 'comun', 'Empresa.Acciones': 'inversion',
                 'SP500': 'inversion', 'Cuenta al 2': 'comun', 'Efectivo': 'comun',
                 'Otra - Cuenta Remunerada': 'comun', 'Cartera gestionada que paga': 'comun'}
        ids = {n: self.fondo(n).id for n in viejo}
        for n, t in viejo.items():
            FondoFamiliar.objects.filter(id=ids[n]).update(tipo_fondo=t, producto='')
        PartidaGasto.objects.create(hogar=self.hogar, categoria=self.cat, nombre='Luz', importe=D('1'),
                                    periodicidad='mensual', fondo_asignado_id=ids['Cartera gestionada que paga'])
        Inversion.objects.create(usuario=self.user, nombre='S&P', tipo='ETF', fondo_id=ids['SP500'])
        Inversion.objects.create(usuario=self.user, nombre='BK', tipo='DEPOSITO', fondo_id=ids['Cuenta al 2'],
                                 deposito_retencion_origen=True)
        dep = FondoFamiliar.objects.get(id=ids['Banco - Deposito'])
        ahorra, usa = self.regla(dep, '200'), self.regla(self.conjunta, '2000')
        fijo, bloque = self.envio(self.conjunta, dep, '5'), self.envio(self.conjunta, dep, '0')
        SubsobreFondo.objects.filter(id=bloque.id).update(bloque='anual')
        m.traducir(apps, None)
        self.assertEqual({n: FondoFamiliar.objects.get(id=i).producto for n, i in ids.items()}, {
            'Banco - Cartera Delegada': 'cartera_gestionada', 'Banco - Deposito': 'deposito',
            'Banco - Fondo Gestion Activa': 'gestion_activa', 'Empresa.Acciones': 'acciones',
            'SP500': 'etf', 'Cuenta al 2': 'remunerada', 'Efectivo': 'efectivo',
            'Otra - Cuenta Remunerada': 'remunerada', 'Cartera gestionada que paga': 'cuenta'})
        for x in (ahorra, usa, fijo, bloque):
            x.refresh_from_db()
        self.assertEqual([x.para_ahorro for x in (ahorra, usa, fijo, bloque)], [True, False, True, False])
