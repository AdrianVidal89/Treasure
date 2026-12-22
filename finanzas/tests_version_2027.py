"""Los fallos que se corrigieron al preparar la versión de 2027, uno a uno, y
los topes de consultas que evitan que las pantallas anuales vuelvan a
ralentizarse."""

import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Hogar
from extractos.models import ExtractoBancario, MovimientoBancario
from finanzas.models import (
    AjusteIngresoMensual, CategoriaGasto, CuentaBancaria, FondoFamiliar, FuenteIngreso,
    GrupoInversion, Inversion, MovimientoInversion, PartidaGasto, SaldoRealFondo,
    ValorActualInversion,
)


class BaseHogar(TestCase):
    def setUp(self):
        self.hogar = Hogar.objects.create(nombre='Casa')
        self.ana = self.crear_usuario('ana', 'admin')
        self.fondo = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        self.client.force_login(self.ana)
        self.anio = datetime.date.today().year

    def crear_usuario(self, nombre, rol):
        user = User.objects.create_user(nombre, password='x')
        user.userprofile.hogar = self.hogar
        user.userprofile.rol = rol
        user.userprofile.save()
        return user

    def nomina(self, **extra):
        return FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.ana, nombre='Nómina',
            tipo='fijo', modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, **extra)


class AnioNuevoTests(BaseHogar):
    """El 1 de enero nadie ha apuntado nada del año: el dinero sigue ahí."""

    def setUp(self):
        super().setUp()
        SaldoRealFondo.objects.create(
            fondo=self.fondo, saldo=Decimal('12345'), mes=12, **{'año': self.anio - 1})

    def test_el_dashboard_usa_el_ultimo_saldo_del_anio_anterior(self):
        r = self.client.get(reverse('dashboard'))
        self.assertEqual(r.context['liquidez_real'], Decimal('12345'))
        self.assertEqual(r.context['mes_liquidez_nombre'], f'Diciembre de {self.anio - 1}')

    def test_evolucion_tampoco_arranca_a_cero(self):
        r = self.client.get(reverse('finanzas:vista_evolucion'))
        self.assertEqual(r.context['resumen']['liquidez_actual'], Decimal('12345'))
        # Pero no se inventa un crecimiento del año: aún no hay con qué medirlo.
        self.assertIsNone(r.context['resumen']['crecimiento_liquidez_ytd'])

    def test_con_saldo_de_este_anio_manda_el_de_este_anio(self):
        SaldoRealFondo.objects.create(
            fondo=self.fondo, saldo=Decimal('500'), mes=1, **{'año': self.anio})
        r = self.client.get(reverse('dashboard'))
        self.assertEqual(r.context['liquidez_real'], Decimal('500'))
        self.assertEqual(r.context['mes_liquidez_nombre'], 'Enero')


class SoloLecturaTests(BaseHogar):
    def setUp(self):
        super().setUp()
        self.vera = self.crear_usuario('vera', 'viewer')
        self.client.force_login(self.vera)
        self.url = reverse('finanzas:eliminar_fondo', args=[self.fondo.id])

    def test_puede_mirar(self):
        for nombre in ('dashboard', 'finanzas:listar_fondos', 'finanzas:vista_distribucion'):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)

    def test_no_puede_borrar(self):
        r = self.client.post(self.url, follow=True)
        self.assertContains(r, 'solo lectura')
        self.assertTrue(FondoFamiliar.objects.filter(id=self.fondo.id).exists())

    def test_por_ajax_recibe_un_403_legible(self):
        r = self.client.post(self.url, headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual(r.status_code, 403)
        self.assertIn('solo lectura', r.json()['error'])

    def test_lo_suyo_si_lo_puede_cambiar(self):
        r = self.client.post(reverse('api_cambiar_tema'), {'tema': 'black'}, content_type='application/json')
        self.assertEqual(r.json(), {'ok': True, 'tema': 'black'})
        self.assertRedirects(self.client.post(reverse('logout')), reverse('login'))

    def test_un_miembro_sigue_pudiendo(self):
        self.client.force_login(self.crear_usuario('luis', 'miembro'))
        self.client.post(self.url)
        self.assertFalse(FondoFamiliar.objects.filter(id=self.fondo.id).exists())


class BorrarSoloPorPostTests(BaseHogar):
    """Abrir un enlace no puede borrar nada: ni un prefetch, ni un enlace trampa."""

    def test_abrir_la_direccion_no_borra(self):
        cuenta = CuentaBancaria.objects.create(usuario=self.ana, nombre='Nómina')
        fuente = self.nomina()
        for nombre, obj in (('finanzas:eliminar_cuenta', cuenta), ('finanzas:eliminar_fondo', self.fondo),
                            ('finanzas:eliminar_ingreso', fuente)):
            self.assertEqual(self.client.get(reverse(nombre, args=[obj.id])).status_code, 405)
            obj.refresh_from_db()
        self.assertEqual(self.client.get(reverse('logout')).status_code, 405)

    def test_desde_la_pantalla_si(self):
        cuenta = CuentaBancaria.objects.create(usuario=self.ana, nombre='Nómina')
        self.client.post(reverse('finanzas:eliminar_cuenta', args=[cuenta.id]))
        self.assertFalse(CuentaBancaria.objects.exists())


class DireccionesEscritasAManoTests(BaseHogar):
    def test_un_anio_imposible_no_rompe(self):
        for nombre, clave in (
            ('finanzas:vista_evolucion', 'año'), ('finanzas:vista_distribucion', 'anio'),
            ('finanzas:resumen_anual', 'anio'), ('finanzas:informe_hacienda', 'anio'),
            ('finanzas:listar_propiedades', 'anio'), ('finanzas:listar_vehiculos', 'anio'),
        ):
            for valor in ('99999', '0', '-3', 'abc'):
                with self.subTest(nombre=nombre, valor=valor):
                    self.assertEqual(self.client.get(reverse(nombre), {clave: valor}).status_code, 200)

    def test_una_cartera_que_no_es_un_numero(self):
        self.assertEqual(self.client.get(reverse('finanzas:listar'), {'cartera': 'abc'}).status_code, 200)

    def test_la_accion_masiva_no_manda_a_otra_web(self):
        r = self.client.post(reverse('finanzas:inversiones_accion_masiva'), {'next': 'https://malo.example/'})
        self.assertRedirects(r, reverse('finanzas:listar'), fetch_redirect_response=False)
        r = self.client.post(reverse('finanzas:inversiones_accion_masiva'), {'next': '/finanzas/inversiones/?cartera=3'})
        self.assertEqual(r.url, '/finanzas/inversiones/?cartera=3')


class InversionesTests(BaseHogar):
    def setUp(self):
        super().setUp()
        self.cartera = GrupoInversion.objects.create(usuario=self.ana, nombre='Largo plazo')
        self.inv = Inversion.objects.create(
            usuario=self.ana, nombre='Mundo', ticker='VWCE.DE', tipo='ETF', actualizable=True, moneda='EUR')
        MovimientoInversion.objects.create(
            inversion=self.inv, fecha=datetime.date(2025, 1, 10), tipo='COMPRA',
            cantidad=Decimal('10'), precio_unitario=Decimal('100'), grupo=self.cartera)
        ValorActualInversion.objects.create(inversion=self.inv, valor_unitario=Decimal('110'), fuente='Yahoo Finance')

    def editar(self, **cambios):
        from finanzas.forms import InversionForm
        form = InversionForm(instance=self.inv, usuario=self.ana, hogar=self.hogar)
        datos = {n: form[n].value() for n in form.fields}
        datos = {k: v for k, v in datos.items() if v not in (None, False)}
        datos.update(cambios)
        r = self.client.post(reverse('finanzas:editar', args=[self.inv.id]), datos)
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)

    def test_cambiar_el_nombre_no_borra_el_precio(self):
        self.editar(nombre='Mundo entero')
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.nombre, 'Mundo entero')
        self.assertEqual(ValorActualInversion.objects.get(inversion=self.inv).valor_unitario, Decimal('110'))

    def test_cambiar_el_ticker_si_lo_borra(self):
        self.editar(ticker='IWDA.AS')
        self.assertFalse(ValorActualInversion.objects.filter(inversion=self.inv).exists())

    def test_las_cifras_de_la_cartera(self):
        self.assertEqual(self.cartera.total_aportado, Decimal('1000'))
        self.assertEqual(self.cartera.valor_cartera, Decimal('1100'))
        self.assertEqual(self.cartera.rentabilidad, 10.0)
        self.assertEqual((self.cartera.num_activos, self.cartera.num_compras), (1, 1))


class SimuladorTests(BaseHogar):
    def test_un_techo_de_bloque_no_es_gasto_fijo(self):
        from finanzas.views_simuladores import _datos_financieros
        PartidaGasto.objects.create(
            hogar=self.hogar, nombre='Caprichos', bloque='discrecional', importe=Decimal('300'),
            periodicidad='mensual')
        datos = _datos_financieros(self.hogar)['sim_data']
        self.assertEqual((datos['gastos_desg_fijos'], datos['gastos_desg_variables']), (0, 300))


class ExtractosTests(BaseHogar):
    def setUp(self):
        super().setUp()
        for i, banco in enumerate(('Viejo', 'Nuevo')):
            e = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.ana, nombre_banco=banco)
            for importe in ('100', '-30', '-20'):
                MovimientoBancario.objects.create(
                    hogar=self.hogar, extracto=e, fecha=datetime.date(2026, 1, 5 + i),
                    concepto=f'{banco} {importe}', importe=Decimal(importe))

    def test_el_listado_trae_los_totales_y_el_mas_nuevo_primero(self):
        lista = list(ExtractoBancario.objects.filter(hogar=self.hogar).con_totales())
        self.assertEqual([e.nombre_banco for e in lista], ['Nuevo', 'Viejo'])
        with self.assertNumQueries(0):
            self.assertEqual([(e.total_ingresos, e.total_gastos) for e in lista], [(100, -50)] * 2)
        suelto = ExtractoBancario.objects.get(nombre_banco='Nuevo')
        self.assertEqual((suelto.total_ingresos, suelto.total_gastos), (100, -50))

    def test_el_detalle_de_un_extracto_se_abre(self):
        e = ExtractoBancario.objects.get(nombre_banco='Nuevo')
        self.assertContains(self.client.get(reverse('extractos:detalle', args=[e.id])), 'Nuevo -30')


class ConsultasPorPantallaTests(BaseHogar):
    """El número de consultas no puede crecer con los meses, las fuentes ni los
    fondos: es lo que hacía lentas las pantallas anuales."""

    def consultas(self, url):
        self.client.get(url)  # la primera visita congela los meses cerrados
        with CaptureQueriesContext(connection, ) as c:
            self.assertEqual(self.client.get(url).status_code, 200)
        return len(c)

    def poblar(self, n):
        cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre=f'Cat {n}', tipo='fijo')
        for i in range(n):
            f = self.nomina()
            AjusteIngresoMensual.objects.create(fuente=f, mes=1, importe_real=Decimal('2100'), **{'año': self.anio})
            PartidaGasto.objects.create(hogar=self.hogar, categoria=cat, nombre=f'G{n}-{i}', importe=Decimal('10'))
            fondo = FondoFamiliar.objects.create(hogar=self.hogar, nombre=f'F{n}-{i}', tipo_fondo='ahorro')
            for mes in (1, 2, 3):
                SaldoRealFondo.objects.create(fondo=fondo, saldo=100, mes=mes, **{'año': self.anio - 1})

    def test_no_crecen_con_los_datos(self):
        rutas = {n: reverse(n) for n in (
            'dashboard', 'finanzas:vista_evolucion', 'finanzas:resumen_anual',
            'finanzas:simulador_vivienda', 'finanzas:listar_gastos', 'api_notificaciones',
        )}
        self.poblar(2)
        antes = {n: self.consultas(u) for n, u in rutas.items()}
        self.poblar(5)
        despues = {n: self.consultas(u) for n, u in rutas.items()}
        self.assertEqual(antes, despues)
        self.assertLess(max(despues.values()), 50, despues)
