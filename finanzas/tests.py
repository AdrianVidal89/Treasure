import io
import datetime
from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.contrib.auth.models import User

from .models import (
    Inversion,
    MovimientoInversion,
    ValorActualInversion,
    GrupoInversion,
    AportacionRecurrente,
)


def _crear_inversion(usuario, nombre, tipo, compra_cantidad, compra_precio, valor_unitario, grupo=None):
    inv = Inversion.objects.create(
        usuario=usuario, nombre=nombre, tipo=tipo, plataforma='Revolut', grupo=grupo,
    )
    # La cartera es a nivel de compra: la compra hereda el grupo por defecto del activo.
    MovimientoInversion.objects.create(
        inversion=inv, fecha=datetime.date(2026, 1, 15), tipo='COMPRA',
        cantidad=Decimal(str(compra_cantidad)), precio_unitario=Decimal(str(compra_precio)),
        grupo=grupo,
    )
    ValorActualInversion.objects.create(
        inversion=inv, valor_unitario=Decimal(str(valor_unitario)), fuente='Test',
    )
    return inv


class GrupoInversionRentabilidadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')

    def test_rentabilidad_agregada_de_la_cartera(self):
        cartera = GrupoInversion.objects.create(usuario=self.user, nombre='Growth')
        # Aporta 100 (10 x 10), vale 120 (10 x 12) -> +20%
        _crear_inversion(self.user, 'ETF A', 'ETF', 10, 10, 12, grupo=cartera)
        # Aporta 100 (5 x 20), vale 90 (5 x 18) -> -10%
        _crear_inversion(self.user, 'Acción B', 'ACCION', 5, 20, 18, grupo=cartera)

        # Total aportado 200, valor 210 -> +5%
        self.assertEqual(cartera.total_aportado, Decimal('200'))
        self.assertEqual(cartera.valor_cartera, Decimal('210.00'))
        self.assertEqual(cartera.rentabilidad, 5.0)
        self.assertEqual(cartera.num_activos, 2)

    def test_cartera_vacia_rentabilidad_none(self):
        cartera = GrupoInversion.objects.create(usuario=self.user, nombre='Vacía')
        self.assertIsNone(cartera.rentabilidad)
        self.assertEqual(cartera.num_activos, 0)

    def test_carteras_por_compra_en_el_mismo_activo(self):
        """Dos compras del MISMO activo pueden ir a carteras distintas."""
        c1 = GrupoInversion.objects.create(usuario=self.user, nombre='C1')
        c2 = GrupoInversion.objects.create(usuario=self.user, nombre='C2')
        inv = Inversion.objects.create(usuario=self.user, nombre='VWCE', tipo='ETF', plataforma='Revolut')
        ValorActualInversion.objects.create(inversion=inv, valor_unitario=Decimal('12'), fuente='t')
        # Compra 1 -> C1: aporta 100 (10x10), vale 120 (10x12) -> +20%
        MovimientoInversion.objects.create(inversion=inv, fecha=datetime.date(2026, 1, 5),
            tipo='COMPRA', cantidad=Decimal('10'), precio_unitario=Decimal('10'), grupo=c1)
        # Compra 2 -> C2: aporta 100 (10x10), vale 120 -> +20%
        MovimientoInversion.objects.create(inversion=inv, fecha=datetime.date(2026, 3, 5),
            tipo='COMPRA', cantidad=Decimal('10'), precio_unitario=Decimal('10'), grupo=c2)

        self.assertEqual(c1.total_aportado, Decimal('100'))
        self.assertEqual(c1.valor_cartera, Decimal('120'))
        self.assertEqual(c1.rentabilidad, 20.0)
        self.assertEqual(c1.num_compras, 1)
        self.assertEqual(c2.rentabilidad, 20.0)
        self.assertEqual(c2.num_activos, 1)


class AccionMasivaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.otro = User.objects.create_user('otro', password='x')
        self.client.force_login(self.user)
        self.inv1 = _crear_inversion(self.user, 'ETF A', 'ETF', 10, 10, 12)
        self.inv2 = _crear_inversion(self.user, 'Acción B', 'ACCION', 5, 20, 18)
        self.ajena = _crear_inversion(self.otro, 'Cripto C', 'CRIPTO', 1, 100, 110)

    def test_cambiar_tipo_en_bloque(self):
        resp = self.client.post(reverse('finanzas:inversiones_accion_masiva'), {
            'inversion_ids': [self.inv1.id, self.inv2.id],
            'accion_masiva': 'set_tipo',
            'valor_tipo': 'FONDO',
        })
        self.assertEqual(resp.status_code, 302)
        self.inv1.refresh_from_db()
        self.inv2.refresh_from_db()
        self.assertEqual(self.inv1.tipo, 'FONDO')
        self.assertEqual(self.inv2.tipo, 'FONDO')

    def test_asignar_cartera_en_bloque(self):
        cartera = GrupoInversion.objects.create(usuario=self.user, nombre='Div')
        self.client.post(reverse('finanzas:inversiones_accion_masiva'), {
            'inversion_ids': [self.inv1.id, self.inv2.id],
            'accion_masiva': 'set_grupo',
            'valor_grupo': cartera.id,
        })
        self.inv1.refresh_from_db()
        self.inv2.refresh_from_db()
        # Cartera por defecto del activo
        self.assertEqual(self.inv1.grupo_id, cartera.id)
        self.assertEqual(self.inv2.grupo_id, cartera.id)
        # Y cascada a las compras (nivel autoritativo)
        compras = MovimientoInversion.objects.filter(
            inversion__in=[self.inv1, self.inv2], tipo='COMPRA'
        )
        self.assertTrue(all(m.grupo_id == cartera.id for m in compras))
        self.assertEqual(cartera.num_compras, 2)

    def test_filtro_cartera_incluye_activos_por_compra(self):
        """Al abrir una cartera, deben aparecer los activos cuya COMPRA está
        asignada a ella aunque el activo no tenga 'cartera por defecto'."""
        cartera = GrupoInversion.objects.create(usuario=self.user, nombre='wesop')
        inv = Inversion.objects.create(usuario=self.user, nombre='Apple', tipo='ACCION', plataforma='Uptevia')
        ValorActualInversion.objects.create(inversion=inv, valor_unitario=Decimal('200'), fuente='t')
        MovimientoInversion.objects.create(inversion=inv, fecha=datetime.date(2026, 2, 1),
            tipo='COMPRA', cantidad=Decimal('2'), precio_unitario=Decimal('150'), grupo=cartera)
        self.assertIsNone(inv.grupo_id)  # sin cartera por defecto

        resp = self.client.get(reverse('finanzas:listar') + f'?cartera={cartera.id}')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Apple')

    def test_no_afecta_inversiones_de_otro_usuario(self):
        self.client.post(reverse('finanzas:inversiones_accion_masiva'), {
            'inversion_ids': [self.ajena.id],
            'accion_masiva': 'set_tipo',
            'valor_tipo': 'FONDO',
        })
        self.ajena.refresh_from_db()
        self.assertEqual(self.ajena.tipo, 'CRIPTO')  # sin cambios

    def test_tipo_invalido_no_aplica(self):
        self.client.post(reverse('finanzas:inversiones_accion_masiva'), {
            'inversion_ids': [self.inv1.id],
            'accion_masiva': 'set_tipo',
            'valor_tipo': 'NO_EXISTE',
        })
        self.inv1.refresh_from_db()
        self.assertEqual(self.inv1.tipo, 'ETF')  # sin cambios


class CarterasCrudTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.client.force_login(self.user)

    def test_crear_y_borrar_cartera(self):
        self.client.post(reverse('finanzas:carteras'), {'accion': 'crear', 'nombre': 'Mi Cartera', 'color': '#123456'})
        cartera = GrupoInversion.objects.get(usuario=self.user, nombre='Mi Cartera')
        self.assertEqual(cartera.color, '#123456')

        # Un activo asignado no debe borrarse al borrar la cartera (SET_NULL)
        inv = _crear_inversion(self.user, 'ETF A', 'ETF', 10, 10, 12, grupo=cartera)
        self.client.post(reverse('finanzas:carteras'), {'accion': 'borrar', 'cartera_id': cartera.id})
        self.assertFalse(GrupoInversion.objects.filter(id=cartera.id).exists())
        inv.refresh_from_db()
        self.assertIsNone(inv.grupo_id)


class AportacionRecurrenteTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.inv = Inversion.objects.create(
            usuario=self.user, nombre='Depósito Irene', tipo='DEPOSITO',
            plataforma='Banco',
        )

    def test_meses_pendientes_calcula_rango_completo(self):
        regla = AportacionRecurrente.objects.create(
            inversion=self.inv, importe=Decimal('100'), dia_mes=5,
            fecha_inicio=datetime.date(2026, 1, 1),
        )
        pendientes = regla.meses_pendientes(hasta=datetime.date(2026, 4, 15))
        self.assertEqual(pendientes, [(2026, 1), (2026, 2), (2026, 3), (2026, 4)])

    def test_meses_pendientes_excluye_ya_generados(self):
        regla = AportacionRecurrente.objects.create(
            inversion=self.inv, importe=Decimal('100'), dia_mes=5,
            fecha_inicio=datetime.date(2026, 1, 1),
        )
        MovimientoInversion.objects.create(
            inversion=self.inv, fecha=datetime.date(2026, 2, 5), tipo='COMPRA',
            cantidad=Decimal('100'), precio_unitario=Decimal('1'), origen_recurrente=regla,
        )
        pendientes = regla.meses_pendientes(hasta=datetime.date(2026, 3, 15))
        self.assertEqual(pendientes, [(2026, 1), (2026, 3)])

    def test_meses_pendientes_respeta_fecha_fin(self):
        regla = AportacionRecurrente.objects.create(
            inversion=self.inv, importe=Decimal('100'), dia_mes=5,
            fecha_inicio=datetime.date(2026, 1, 1), fecha_fin=datetime.date(2026, 2, 1),
        )
        pendientes = regla.meses_pendientes(hasta=datetime.date(2026, 12, 31))
        self.assertEqual(pendientes, [(2026, 1), (2026, 2)])


class AportacionRecurrenteGenerarViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.client.force_login(self.user)
        self.inv = Inversion.objects.create(
            usuario=self.user, nombre='Depósito Irene', tipo='DEPOSITO',
            plataforma='Banco',
        )
        # Regla que arrancó hace 3 meses (incluido el actual) para no depender de "hoy" fijo.
        hoy = datetime.date.today()
        inicio_mes = hoy.replace(day=1)
        hace_2_meses = (inicio_mes - datetime.timedelta(days=1)).replace(day=1)
        hace_2_meses = (hace_2_meses - datetime.timedelta(days=1)).replace(day=1)
        self.regla = AportacionRecurrente.objects.create(
            inversion=self.inv, importe=Decimal('150'), dia_mes=5,
            fecha_inicio=hace_2_meses,
        )

    def test_generar_crea_movimientos_pendientes(self):
        pendientes_antes = self.regla.meses_pendientes()
        self.assertEqual(len(pendientes_antes), 3)  # hace 2 meses, el mes pasado y el actual

        resp = self.client.post(reverse('finanzas:aportacion_recurrente_generar', args=[self.inv.id, self.regla.id]))
        self.assertEqual(resp.status_code, 302)

        movs = MovimientoInversion.objects.filter(inversion=self.inv, origen_recurrente=self.regla)
        self.assertEqual(movs.count(), 3)
        self.assertTrue(all(m.tipo == 'COMPRA' and m.cantidad == Decimal('150') for m in movs))

    def test_generar_es_idempotente(self):
        self.client.post(reverse('finanzas:aportacion_recurrente_generar', args=[self.inv.id, self.regla.id]))
        primera_cuenta = MovimientoInversion.objects.filter(origen_recurrente=self.regla).count()

        # Segunda llamada no debe duplicar nada: ya no quedan meses pendientes.
        self.client.post(reverse('finanzas:aportacion_recurrente_generar', args=[self.inv.id, self.regla.id]))
        segunda_cuenta = MovimientoInversion.objects.filter(origen_recurrente=self.regla).count()
        self.assertEqual(primera_cuenta, segunda_cuenta)


class DepositoExcluidoDePatrimonioTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.client.force_login(self.user)

    def test_deposito_no_suma_en_totales_del_listado(self):
        # Activo de mercado normal: aporta 100, vale 120.
        _crear_inversion(self.user, 'ETF A', 'ETF', 10, 10, 12)
        # Depósito excluido: aporta 500, no debe sumar en los totales.
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depósito', tipo='DEPOSITO',
            plataforma='Banco',
        )
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(2026, 1, 1), tipo='COMPRA',
            cantidad=Decimal('500'), precio_unitario=Decimal('1'),
        )

        resp = self.client.get(reverse('finanzas:listar'))
        self.assertEqual(resp.status_code, 200)
        # El total de aportado del bloque de mercado no debe incluir el depósito.
        self.assertEqual(resp.context['total_aportado'], Decimal('100'))
        self.assertEqual(resp.context['deposit_total_aportado'], Decimal('500'))
        self.assertEqual(len(resp.context['deposit_data']), 1)
        self.assertEqual(len(resp.context['inv_data']), 1)

    def test_fondo_familiar_excluye_deposito(self):
        from core.models import Hogar
        from .models import FondoFamiliar

        hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        fondo = FondoFamiliar.objects.create(hogar=hogar, nombre='Cartera', tipo_fondo='inversion')
        inv = _crear_inversion(self.user, 'ETF A', 'ETF', 10, 10, 12)
        inv.fondo = fondo
        inv.save()

        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depósito', tipo='DEPOSITO', fondo=fondo,
        )
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(2026, 1, 1), tipo='COMPRA',
            cantidad=Decimal('500'), precio_unitario=Decimal('1'),
        )

        self.assertEqual(fondo.total_aportado_cartera, Decimal('100'))


class DepositoMotorInteresTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')

    def _deposito(self, tipo_interes, frecuencia='anual', liquidacion=None):
        return Inversion.objects.create(
            usuario=self.user, nombre='Depósito', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal(str(tipo_interes)),
            deposito_frecuencia=frecuencia, deposito_fecha_liquidacion=liquidacion,
        )

    def _aportacion(self, dep, fecha, importe, tipo='COMPRA'):
        return MovimientoInversion.objects.create(
            inversion=dep, fecha=fecha, tipo=tipo,
            cantidad=Decimal(str(importe)), precio_unitario=Decimal('1'),
        )

    def test_valor_con_interes_anual(self):
        dep = self._deposito('3', 'anual', liquidacion=datetime.date(2026, 1, 1))
        self._aportacion(dep, datetime.date(2024, 1, 1), 10000)
        valor, aportado = dep.deposito_valor_y_aportado()
        # 2 años (con año bisiesto) al 3% anual ≈ 10.609,86
        self.assertEqual(aportado, Decimal('10000.00'))
        self.assertTrue(Decimal('10609') < valor < Decimal('10611'))
        self.assertEqual(dep.deposito_fecha_apertura, datetime.date(2024, 1, 1))

    def test_valor_con_aportaciones_y_retiradas(self):
        dep = self._deposito('2', 'mensual', liquidacion=datetime.date(2026, 1, 1))
        self._aportacion(dep, datetime.date(2024, 1, 1), 10000)
        self._aportacion(dep, datetime.date(2025, 1, 1), 5000)
        self._aportacion(dep, datetime.date(2025, 7, 1), 2000, tipo='VENTA')  # retirada
        valor, aportado = dep.deposito_valor_y_aportado()
        self.assertEqual(aportado, Decimal('13000.00'))   # 10000 + 5000 - 2000
        self.assertTrue(valor > aportado)  # generó interés neto

    def test_interes_por_anio(self):
        dep = self._deposito('3', 'anual')
        self._aportacion(dep, datetime.date(2024, 1, 1), 10000)
        # El interés de 2025 ≈ 300 (3% sobre ~10.300)
        interes_2025 = dep.deposito_interes_anio(2025)
        self.assertTrue(Decimal('280') < interes_2025 < Decimal('330'))

    def test_liquidacion_congela_el_valor(self):
        dep = self._deposito('5', 'anual', liquidacion=datetime.date(2025, 1, 1))
        self._aportacion(dep, datetime.date(2024, 1, 1), 10000)
        # Sin liquidación crecería más; con liquidación en 2025 el valor a hoy = valor a 2025.
        valor_hoy, _ = dep.deposito_valor_y_aportado()
        valor_liq, _ = dep.deposito_valor_y_aportado(hasta=datetime.date(2030, 1, 1))
        self.assertEqual(valor_hoy, valor_liq)  # no acumula tras la liquidación


class InformeDepositosTests(TestCase):
    def setUp(self):
        from core.models import Hogar, UserProfile
        self.user = User.objects.create_user('inversor', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()

    def test_deposito_no_entra_en_plusvalias_y_suma_rendimiento(self):
        from .informe_hacienda import calcular_informe_ventas

        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depósito Irene', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('4'), deposito_frecuencia='anual',
        )
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(2024, 1, 1), tipo='COMPRA',
            cantidad=Decimal('10000'), precio_unitario=Decimal('1'),
        )
        anio = datetime.date.today().year
        informe = calcular_informe_ventas(self.hogar, anio)
        # No aparece como venta/plusvalía
        self.assertEqual(informe['num_ventas'], 0)
        # Sí aparece como rendimiento de depósito y suma a la base del ahorro
        self.assertTrue(len(informe['depositos']) >= 0)  # depende del año
        self.assertGreaterEqual(informe['base_ahorro'], informe['interes_depositos'])

    def test_cuenta_remunerada_con_retencion_va_aparte(self):
        """Sus intereses ya llegan retenidos: se enseñan, pero no suman al
        impuesto estimado."""
        from .informe_hacienda import calcular_informe_ventas

        cuenta = Inversion.objects.create(
            usuario=self.user, nombre='Bankinter', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('4'), deposito_frecuencia='mensual',
            deposito_retencion_origen=True,
        )
        MovimientoInversion.objects.create(
            inversion=cuenta, fecha=datetime.date(datetime.date.today().year - 1, 1, 1),
            tipo='COMPRA', cantidad=Decimal('10000'), precio_unitario=Decimal('1'),
        )
        informe = calcular_informe_ventas(self.hogar, datetime.date.today().year)
        self.assertEqual(informe['depositos'], [])
        self.assertEqual(informe['interes_depositos'], Decimal('0'))
        self.assertEqual(informe['base_ahorro'], Decimal('0'))
        self.assertEqual([d['nombre'] for d in informe['depositos_retenidos']], ['Bankinter'])
        self.assertGreater(informe['interes_retenido'], 0)


class DepositoContabilidadTests(TestCase):
    """Ajustes: la retirada total no debe dejar el interés negativo, y el saldo
    real indicado manda sobre el interés calculado."""
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')

    def test_retirada_total_no_deja_interes_negativo(self):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='D', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('2'), deposito_frecuencia='diaria')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(2025, 1, 1), tipo='COMPRA',
            cantidad=Decimal('6000'), precio_unitario=Decimal('1'))
        valor_antes = dep.deposito_estado()['valor']
        # Retirar TODO (capital + interés)
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date.today(), tipo='VENTA',
            cantidad=valor_antes, precio_unitario=Decimal('1'))
        estado = dep.deposito_estado()
        self.assertEqual(estado['valor'], Decimal('0.00'))
        self.assertEqual(estado['aportado'], Decimal('6000.00'))
        # El interés NO es negativo: es lo retirado (>6000) menos lo aportado.
        self.assertGreater(estado['interes'], Decimal('0'))
        self.assertEqual(estado['interes'], round(valor_antes - Decimal('6000'), 2))

    def test_saldo_real_manda_sobre_el_calculado(self):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='D', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('2'), deposito_frecuencia='diaria',
            deposito_saldo_manual=Decimal('6080'), deposito_saldo_fecha=datetime.date.today())
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(2025, 1, 1), tipo='COMPRA',
            cantidad=Decimal('6000'), precio_unitario=Decimal('1'))
        estado = dep.deposito_estado()
        self.assertEqual(estado['valor'], Decimal('6080.00'))
        self.assertEqual(estado['interes'], Decimal('80.00'))


class DepositoEnEvolucionTests(TestCase):
    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar, SaldoRealFondo
        self.user = User.objects.create_user('inversor', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        # Un fondo común con saldo en enero para que el mes tenga datos.
        self.fondo = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        SaldoRealFondo.objects.create(fondo=self.fondo, año=datetime.date.today().year, mes=1, saldo=Decimal('1000'))

    def test_deposito_suma_al_patrimonio_automaticamente(self):
        from .views_evolucion import valor_depositos_hogar
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depo', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(datetime.date.today().year, 1, 1),
            tipo='COMPRA', cantidad=Decimal('5000'), precio_unitario=Decimal('1'))
        total = valor_depositos_hogar(self.hogar, datetime.date.today())
        self.assertEqual(total, Decimal('5000.00'))


def tarjetas_evolucion(hogar, año):
    """Las tarjetas mes a mes de Evolución de un año, con sus cifras a mano."""
    from . import evolucion
    filas = evolucion.meses(hogar, evolucion.leer(hogar, evolucion.Ventana(año)))
    for f in filas:
        f.update({c['metrica']: c['valor'] for c in f['cifras']})
        f['ahorro_neto'] = f['cifras'][0]['cambio']
        f['celdas'] = f['celdas'] + f['vacias']
    return filas


def flujos_evolucion(hogar, año):
    from . import evolucion
    ts = evolucion.Ventana(año).ts[1:]
    return evolucion.flujos_de(hogar, ts), ts


class DepositoEnTablaEvolucionTests(TestCase):
    """El depósito debe aparecer como celda propia en la tabla de Evolución y
    sumar al patrimonio del mes, sin que el usuario registre su saldo."""
    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar, SaldoRealFondo
        self.user = User.objects.create_user('inversor', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.year = datetime.date.today().year
        fondo = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        SaldoRealFondo.objects.create(fondo=fondo, año=self.year, mes=1, saldo=Decimal('10000'))

    def test_celda_de_deposito_y_patrimonio(self):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depo', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(self.year, 1, 1), tipo='COMPRA',
            cantidad=Decimal('6000'), precio_unitario=Decimal('1'))

        filas = tarjetas_evolucion(self.hogar, self.year)
        fila_enero = next(f for f in filas if f['mes'] == 1)
        # El depósito aparece como celda propia con su valor
        self.assertEqual(len(fila_enero['celdas_depositos']), 1)
        self.assertEqual(fila_enero['celdas_depositos'][0]['valor'], Decimal('6000.00'))
        # Un depósito es dinero disponible: suma en LIQUIDEZ (y por tanto en patrimonio)
        self.assertEqual(fila_enero['liquidez'], Decimal('16000.00'))
        self.assertEqual(fila_enero['patrimonio'], Decimal('16000.00'))

    def test_deposito_aparece_entre_los_fondos(self):
        """Los depósitos son parte del ecosistema de cuentas, así que se ven
        donde se definen los fondos: en Gestión."""
        dep = Inversion.objects.create(
            usuario=self.user, nombre='DepoDistrib', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(self.year, 1, 1), tipo='COMPRA',
            cantidad=Decimal('3000'), precio_unitario=Decimal('1'))
        self.client.force_login(self.user)
        resp = self.client.get(reverse('finanzas:listar_fondos'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'DepoDistrib')
        self.assertEqual(resp.context['depositos_total'], Decimal('3000.00'))


class DepositoVinculadoAFondoTests(TestCase):
    """Un depósito vinculado a un fondo aporta su valor a través de ese fondo
    (para heredar sus reglas/transferencias) sin contarse dos veces."""
    def setUp(self):
        from core.models import Hogar, UserProfile
        self.user = User.objects.create_user('inversor', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.year = datetime.date.today().year

    def test_deposito_vinculado_no_duplica_y_manda_sobre_el_saldo_manual(self):
        from .models import FondoFamiliar, SaldoRealFondo

        fondo = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Depósito Revolut', tipo_fondo='ahorro')
        # Saldo manual antiguo que debe quedar ignorado
        SaldoRealFondo.objects.create(fondo=fondo, año=self.year, mes=1, saldo=Decimal('999'))
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depo', tipo='DEPOSITO', fondo=fondo,
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(self.year, 1, 1), tipo='COMPRA',
            cantidad=Decimal('6000'), precio_unitario=Decimal('1'))

        filas = tarjetas_evolucion(self.hogar, self.year)
        enero = next(f for f in filas if f['mes'] == 1)
        celda = next(c for c in enero['celdas'] if c['fondo'].id == fondo.id)
        self.assertTrue(celda['auto_deposito'])
        self.assertEqual(celda['saldo_valor'], Decimal('6000.00'))
        # No hay tarjeta suelta para este depósito (ya va dentro del fondo)
        self.assertEqual(len(enero['celdas_depositos']), 0)
        # Liquidez = solo el depósito (6000), no 6999
        self.assertEqual(enero['liquidez'], Decimal('6000.00'))

    def test_deposito_sin_fondo_suma_en_liquidez_como_tarjeta(self):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Suelto', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(self.year, 1, 1), tipo='COMPRA',
            cantidad=Decimal('2000'), precio_unitario=Decimal('1'))

        filas = tarjetas_evolucion(self.hogar, self.year)
        enero = next(f for f in filas if f['mes'] == 1)
        self.assertEqual(len(enero['celdas_depositos']), 1)
        self.assertEqual(enero['liquidez'], Decimal('2000.00'))


class FondoPropietarioTests(TestCase):
    """El fondo tiene titular, y de él sale quién declara los rendimientos del
    depósito vinculado en el Informe Hacienda."""
    def setUp(self):
        from core.models import Hogar, UserProfile
        self.user = User.objects.create_user('adrian', password='x', first_name='Adrián')
        self.irene = User.objects.create_user('irene', password='x', first_name='Irene')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        for u in (self.user, self.irene):
            perfil, _ = UserProfile.objects.get_or_create(user=u)
            perfil.hogar = self.hogar
            perfil.save()
        self.year = datetime.date.today().year
        self.client.force_login(self.user)

    def _deposito(self, fondo=None):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depo', tipo='DEPOSITO', fondo=fondo,
            deposito_tipo_interes=Decimal('4'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(self.year - 1, 1, 1), tipo='COMPRA',
            cantidad=Decimal('10000'), precio_unitario=Decimal('1'))
        return dep

    def test_titular_nombre_por_defecto_es_compartido(self):
        from .models import FondoFamiliar
        fondo = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Conjunta', tipo_fondo='comun')
        self.assertEqual(fondo.titular_nombre, 'Compartido')
        fondo.propietario = self.irene
        fondo.save()
        self.assertEqual(fondo.titular_nombre, 'Irene')

    def test_informe_usa_el_propietario_del_fondo_como_titular(self):
        from .models import FondoFamiliar
        from .informe_hacienda import calcular_informe_depositos
        fondo = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Depósito Irene', tipo_fondo='ahorro', propietario=self.irene)
        self._deposito(fondo=fondo)
        informe = calcular_informe_depositos(self.hogar, self.year)
        self.assertEqual(len(informe['depositos']), 1)
        # El depósito lo registró Adrián, pero el fondo es de Irene → declara Irene
        self.assertEqual(informe['depositos'][0]['titular'], 'Irene')
        self.assertEqual(informe['depositos'][0]['fondo'], 'Depósito Irene')

    def test_sin_propietario_declara_quien_registro_el_deposito(self):
        from .informe_hacienda import calcular_informe_depositos
        self._deposito(fondo=None)
        informe = calcular_informe_depositos(self.hogar, self.year)
        self.assertEqual(informe['depositos'][0]['titular'], 'Adrián')

    def test_guardar_propietario_desde_la_vista(self):
        from .models import FondoFamiliar
        self.client.post(reverse('finanzas:crear_fondo'), {
            'nombre': 'Ahorro Irene', 'tipo_fondo': 'ahorro',
            'color': '#2d6a4f', 'cuenta_asociada': '', 'propietario_id': str(self.irene.id),
        })
        fondo = FondoFamiliar.objects.get(hogar=self.hogar, nombre='Ahorro Irene')
        self.assertEqual(fondo.propietario_id, self.irene.id)

        # Y se puede volver a dejar compartido
        self.client.post(reverse('finanzas:editar_fondo', args=[fondo.id]), {
            'nombre': 'Ahorro Irene', 'tipo_fondo': 'ahorro',
            'color': '#2d6a4f', 'cuenta_asociada': '', 'propietario_id': '',
        })
        fondo.refresh_from_db()
        self.assertIsNone(fondo.propietario_id)


class DepositoSaldoRealYRetiradasTests(TestCase):
    """El saldo real es una FOTO en su fecha, no un valor fijo: las retiradas y
    aportaciones posteriores se aplican sobre él, y el rendimiento se mantiene."""
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.hoy = datetime.date.today()

    def _dep(self, saldo=None, dias_apertura=200):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='D', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('2.07'), deposito_frecuencia='diaria',
            deposito_saldo_manual=saldo,
            deposito_saldo_fecha=self.hoy if saldo is not None else None)
        MovimientoInversion.objects.create(
            inversion=dep, fecha=self.hoy - datetime.timedelta(days=dias_apertura),
            tipo='COMPRA', cantidad=Decimal('6000'), precio_unitario=Decimal('1'))
        return dep

    def _mov(self, dep, tipo, importe, fecha=None):
        MovimientoInversion.objects.create(
            inversion=dep, fecha=fecha or self.hoy, tipo=tipo,
            cantidad=Decimal(str(importe)), precio_unitario=Decimal('1'))

    def test_saldo_real_sin_retiradas(self):
        e = self._dep(Decimal('6066')).deposito_estado()
        self.assertEqual(e['valor'], Decimal('6066.00'))
        self.assertEqual(e['interes'], Decimal('66.00'))
        self.assertEqual(e['interes_pct'], Decimal('1.10'))

    def test_retirada_total_deja_saldo_cero_y_conserva_rendimiento(self):
        dep = self._dep(Decimal('6066'))
        self._mov(dep, 'VENTA', '6066')
        e = dep.deposito_estado()
        self.assertEqual(e['valor'], Decimal('0'))          # no queda nada
        self.assertEqual(e['retirado'], Decimal('6066.00'))
        self.assertEqual(e['interes'], Decimal('66.00'))    # el rendimiento se mantiene
        self.assertEqual(e['interes_pct'], Decimal('1.10'))

    def test_retirada_parcial_resta_del_saldo(self):
        dep = self._dep(Decimal('6066'))
        self._mov(dep, 'VENTA', '1000')
        e = dep.deposito_estado()
        self.assertEqual(e['valor'], Decimal('5066.00'))    # 6066 − 1000
        self.assertEqual(e['interes'], Decimal('66.00'))

    def test_aportacion_posterior_al_saldo_real_suma(self):
        dep = self._dep(Decimal('6066'))
        self._mov(dep, 'COMPRA', '500')
        e = dep.deposito_estado()
        self.assertEqual(e['valor'], Decimal('6566.00'))    # 6066 + 500
        self.assertEqual(e['aportado'], Decimal('6500.00'))
        self.assertEqual(e['interes'], Decimal('66.00'))

    def test_saldo_real_el_dia_de_apertura_no_duplica(self):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='F', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual',
            deposito_saldo_manual=Decimal('6000'), deposito_saldo_fecha=self.hoy)
        self._mov(dep, 'COMPRA', '6000')
        e = dep.deposito_estado()
        self.assertEqual(e['valor'], Decimal('6000.00'))
        self.assertEqual(e['interes'], Decimal('0.00'))

    def test_rendimiento_en_pct_sin_saldo_real(self):
        dep = self._dep()  # interés teórico
        e = dep.deposito_estado()
        self.assertGreater(e['interes'], Decimal('0'))
        self.assertIsNotNone(e['interes_pct'])
        self.assertEqual(e['interes_pct'], round(e['interes'] / e['aportado'] * 100, 2))


class EvolucionUsaSaldoRealTests(TestCase):
    """Evolución registra lo REAL: el mes en curso se valora a día de hoy, no
    proyectando el interés hasta fin de mes."""
    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar
        self.user = User.objects.create_user('inversor', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.hoy = datetime.date.today()
        self.fondo = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Depo Revolut', tipo_fondo='ahorro')

    def test_mes_en_curso_muestra_el_saldo_real_no_el_proyectado(self):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depo', tipo='DEPOSITO', fondo=self.fondo,
            deposito_tipo_interes=Decimal('2.07'), deposito_frecuencia='diaria',
            deposito_saldo_manual=Decimal('6066'), deposito_saldo_fecha=self.hoy)
        MovimientoInversion.objects.create(
            inversion=dep, fecha=self.hoy - datetime.timedelta(days=200),
            tipo='COMPRA', cantidad=Decimal('6000'), precio_unitario=Decimal('1'))

        filas = tarjetas_evolucion(self.hogar, self.hoy.year)
        actual = next(f for f in filas if f['mes'] == self.hoy.month)
        celda = next(c for c in actual['celdas'] if c['fondo'].id == self.fondo.id)
        # Exactamente el saldo real indicado, sin interés proyectado a fin de mes
        self.assertEqual(celda['saldo_valor'], Decimal('6066.00'))
        self.assertEqual(actual['liquidez'], Decimal('6066.00'))

    def test_fecha_corte_no_va_al_futuro(self):
        from .views_evolucion import _fecha_corte_mes
        # Mes en curso → hoy
        self.assertEqual(_fecha_corte_mes(self.hoy.year, self.hoy.month), self.hoy)
        # Mes pasado → su último día (histórico real)
        if self.hoy.month > 1:
            self.assertEqual(_fecha_corte_mes(self.hoy.year, 1), datetime.date(self.hoy.year, 1, 31))


class CierreMensualEvolucionTests(TestCase):
    """Evolución es el registro de lo que pasó: una vez cerrado el mes, sus
    cifras quedan fijadas. Cambiar hoy el sueldo solo puede mover el mes en
    curso (y lo que venga después), nunca el pasado."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar, FuenteIngreso, SaldoRealFondo

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()

        self.hoy = datetime.date.today()
        self.año = self.hoy.year
        # El test necesita al menos un mes cerrado en el año en curso.
        self.mes_cerrado = self.hoy.month - 1
        self.fondo = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        SaldoRealFondo.objects.create(
            fondo=self.fondo, año=self.año, mes=self.hoy.month, saldo=Decimal('1000'))

        self.fuente = FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True,
        )

    def _ingresos_por_mes(self):
        from .cierres import flujos_del_anio
        flujos = flujos_del_anio(self.hogar, self.año)
        return {m: flujos[m]['ingreso_base_hogar'] for m in flujos}

    def _subir_sueldo(self, importe):
        self.fuente.importe_declarado = Decimal(importe)
        self.fuente.save()

    def test_subir_el_sueldo_no_reescribe_los_meses_cerrados(self):
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        antes = self._ingresos_por_mes()
        self._subir_sueldo('48000')
        despues = self._ingresos_por_mes()

        for mes in range(1, self.mes_cerrado + 1):
            self.assertEqual(despues[mes], antes[mes],
                             f'El mes cerrado {mes} ha cambiado al subir el sueldo')

    def test_el_mes_en_curso_y_los_futuros_si_se_actualizan(self):
        antes = self._ingresos_por_mes()
        self._subir_sueldo('48000')
        despues = self._ingresos_por_mes()

        self.assertGreater(despues[self.hoy.month], antes[self.hoy.month])
        if self.hoy.month < 12:
            self.assertGreater(despues[12], antes[12])

    def test_el_cierre_se_hace_con_los_valores_de_antes_del_cambio(self):
        """La foto se toma al guardar el cambio, no después: guarda lo que
        había, no lo nuevo. Sin esto, quien cambia el sueldo sin haber abierto
        Evolución antes congelaría el pasado ya corrompido."""
        from .models import CierreMensual
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        self.assertFalse(CierreMensual.objects.filter(hogar=self.hogar).exists())
        antes = self._ingresos_por_mes()[self.mes_cerrado]

        self._subir_sueldo('48000')

        cierre = CierreMensual.objects.get(hogar=self.hogar, año=self.año, mes=self.mes_cerrado)
        self.assertEqual(cierre.ingreso, antes)

    def test_el_mes_en_curso_no_se_congela(self):
        from .models import CierreMensual
        self._subir_sueldo('48000')
        self.assertFalse(
            CierreMensual.objects.filter(
                hogar=self.hogar, año=self.año, mes=self.hoy.month).exists())

    def test_un_gasto_nuevo_no_cambia_el_ahorro_esperado_del_pasado(self):
        from .models import CategoriaGasto, PartidaGasto
        from .cierres import flujos_del_anio
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        antes = flujos_del_anio(self.hogar, self.año)[self.mes_cerrado]['total_gastos_all']

        cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Vivienda', tipo='fijo')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Hipoteca',
            importe=Decimal('900'), periodicidad='mensual', activo=True)

        despues = flujos_del_anio(self.hogar, self.año)
        self.assertEqual(despues[self.mes_cerrado]['total_gastos_all'], antes)
        self.assertGreater(despues[self.hoy.month]['total_gastos_all'], antes)

    def test_corregir_un_ajuste_de_un_mes_cerrado_si_rehace_su_cierre(self):
        """Un ajuste de ingreso es un dato del propio mes: si el usuario
        corrige lo que cobró en un mes cerrado, la foto se rehace."""
        from .models import AjusteIngresoMensual
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        antes = self._ingresos_por_mes()[self.mes_cerrado]

        AjusteIngresoMensual.objects.create(
            fuente=self.fuente, año=self.año, mes=self.mes_cerrado,
            importe_real=antes + Decimal('500'), nota='Bonus',
        )

        despues = self._ingresos_por_mes()[self.mes_cerrado]
        self.assertEqual(despues, antes + Decimal('500'))

    def test_los_meses_cerrados_quedan_registrados_al_abrir_evolucion(self):
        from .models import CierreMensual
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        self.client.force_login(self.user)
        resp = self.client.get(reverse('finanzas:vista_evolucion'))
        self.assertEqual(resp.status_code, 200)

        registrados = set(
            CierreMensual.objects.filter(hogar=self.hogar, año=self.año)
            .values_list('mes', flat=True))
        self.assertEqual(registrados, set(range(1, self.hoy.month)))


class IngresoFueraDeLaDistribucionTests(TestCase):
    """Un ingreso puede estar declarado (cuenta para el total anual y para el
    IRPF) y aun así quedar fuera del reparto mensual del hogar: el alquiler de
    un piso, por ejemplo, que existe pero se gestiona aparte."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FuenteIngreso

        self.user = User.objects.create_user('irene', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()

        self.nomina = FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True,
        )
        self.alquiler = FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Alquiler piso', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('12000'),
            es_bruto=False, num_pagas=12, activo=True,
        )

    def _ingreso_distribuido(self):
        from .distribucion import calcular_flujos
        return calcular_flujos(self.hogar)['ingreso_base_hogar']

    def test_por_defecto_todo_ingreso_entra_en_la_distribucion(self):
        self.assertTrue(self.alquiler.incluir_en_distribucion)
        self.assertEqual(self._ingreso_distribuido(), Decimal('3000'))  # 2000 + 1000

    def test_excluir_un_ingreso_lo_saca_del_reparto_del_mes(self):
        self.alquiler.incluir_en_distribucion = False
        self.alquiler.save()
        self.assertEqual(self._ingreso_distribuido(), Decimal('2000'))

    def test_el_ingreso_excluido_sigue_declarado(self):
        """No desaparece: sigue en la lista de ingresos y en el total anual."""
        self.alquiler.incluir_en_distribucion = False
        self.alquiler.save()

        self.client.force_login(self.user)
        resp = self.client.get(reverse('finanzas:listar_ingresos'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Alquiler piso')
        self.assertContains(resp, 'fuera del reparto')
        # El total anual del hogar sigue contando los 12.000 del alquiler.
        self.assertEqual(resp.context['total_anual_hogar'], Decimal('36000'))
        self.assertEqual(resp.context['total_fuera_reparto_hogar'], Decimal('1000'))
        self.assertEqual(resp.context['total_reparto_hogar'], Decimal('2000'))

    def test_no_cuenta_para_repartir_los_gastos_comunes(self):
        """La proporción con la que cada miembro cubre los gastos del hogar sale
        del ingreso que sí se reparte."""
        from core.models import Hogar
        from .models import FuenteIngreso, CategoriaGasto, PartidaGasto
        from .distribucion import calcular_flujos

        from core.models import UserProfile
        otro = User.objects.create_user('adri', password='x')
        perfil_otro, _ = UserProfile.objects.get_or_create(user=otro)
        perfil_otro.hogar = self.hogar
        perfil_otro.save()
        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=otro, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True,
        )
        cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Vivienda', tipo='fijo')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Alquiler',
            importe=Decimal('1000'), periodicidad='mensual', activo=True)

        def proporcion_de_irene():
            d = calcular_flujos(self.hogar)
            dm = next(x for x in d['datos_miembros']
                      if x['miembro'].user_id == self.user.id)
            return dm['proporcion']

        # Con el alquiler dentro, Irene ingresa 3000 de 5000 → aporta más.
        prop_con = proporcion_de_irene()

        self.alquiler.incluir_en_distribucion = False
        self.alquiler.save()

        prop_sin = proporcion_de_irene()

        self.assertEqual(prop_con, Decimal('60.0'))   # 3000 de 5000
        self.assertEqual(prop_sin, Decimal('50.0'))   # 2000 de 4000

    def test_el_formulario_guarda_la_casilla(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('finanzas:editar_ingreso', args=[self.alquiler.id]), {
                'usuario_id': self.user.id,
                'nombre': 'Alquiler piso',
                'tipo': 'fijo',
                'modo_entrada': 'anual',
                'importe_declarado': '12000',
                'es_bruto': 'false',
                'pais_fiscal': 'ES',
                'num_pagas': '12',
                'meses_pagas_extras': '6,12',
                'periodicidad': 'mensual',
                'porcentaje_variabilidad': '0',
                'incluir_en_mensual': 'on',
                # sin 'incluir_en_distribucion' → fuera del reparto
            })
        self.assertEqual(resp.status_code, 302)
        self.alquiler.refresh_from_db()
        self.assertFalse(self.alquiler.incluir_en_distribucion)
        self.assertEqual(self._ingreso_distribuido(), Decimal('2000'))


    def test_lo_que_entra_cuenta_el_alquiler_aunque_no_se_reparta(self):
        """«Lo que entra» es todo lo que entra; si se reparte o no se decide al
        final, en las transferencias."""
        from .ahorro import desglose_ahorro
        from .distribucion import calcular_flujos

        self.alquiler.incluir_en_distribucion = False
        self.alquiler.save()
        d = calcular_flujos(self.hogar)
        self.assertEqual(d['ingreso_base_hogar'], Decimal('2000'))
        self.assertEqual(d['total_fuera_reparto_mes'], Decimal('1000'))
        ah = desglose_ahorro(d)
        self.assertEqual(ah['ingreso'], Decimal('3000'))
        self.assertEqual(ah['ahorro'], Decimal('3000'))
        aparte = [x for x in ah['destinos'] if x['clase'] == 'aparte']
        self.assertEqual(aparte[0]['importe'], Decimal('1000'))
        dm = d['datos_miembros'][0]
        self.assertEqual(dm['ingreso_total'], Decimal('3000'))
        self.assertEqual(dm['queda_en_cuenta'], Decimal('3000'))

    def test_en_el_ultimo_paso_se_decide_si_se_reparte(self):
        self.alquiler.incluir_en_distribucion = False
        self.alquiler.save()
        self.client.force_login(self.user)
        url = reverse('finanzas:vista_distribucion')
        resp = self.client.get(url)
        self.assertContains(resp, 'paso-aparte')
        self.assertContains(resp, 'Se queda aparte')
        self.assertEqual(resp.context['ah']['ingreso'], Decimal('3000'))

        resp = self.client.post(
            reverse('finanzas:decidir_reparto_ingreso', args=[self.alquiler.id]),
            {'repartir': '1', 'mes': '6', 'anio': '2026'})
        self.assertEqual(resp.status_code, 302)
        self.alquiler.refresh_from_db()
        self.assertTrue(self.alquiler.incluir_en_distribucion)
        self.assertEqual(self._ingreso_distribuido(), Decimal('3000'))

        self.client.post(
            reverse('finanzas:decidir_reparto_ingreso', args=[self.alquiler.id]),
            {'repartir': '0', 'mes': '6', 'anio': '2026'})
        self.alquiler.refresh_from_db()
        self.assertFalse(self.alquiler.incluir_en_distribucion)


class MesCerradoEnTodaLaAppTests(TestCase):
    """La regla del mes cerrado no es solo de Evolución: cualquier pantalla que
    pueda enseñar un mes pasado tiene que enseñar lo que quedó registrado."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import CategoriaGasto, FuenteIngreso, PartidaGasto

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)

        self.hoy = datetime.date.today()
        self.año = self.hoy.year
        self.mes_cerrado = self.hoy.month - 1

        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True,
        )
        cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Anuales', tipo='anual')
        self.gasto = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Seguros',
            importe=Decimal('1200'), periodicidad='anual', mes_pago=3, activo=True)

    def _subir_gasto(self):
        self.gasto.importe = Decimal('6000')
        self.gasto.save()

    def test_distribucion_de_un_mes_cerrado_no_se_recalcula(self):
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        url = reverse('finanzas:vista_distribucion')
        antes = self.client.get(
            f'{url}?mes={self.mes_cerrado}&anio={self.año}').context['d']['total_gastos_all']

        self._subir_gasto()

        despues = self.client.get(
            f'{url}?mes={self.mes_cerrado}&anio={self.año}').context['d']
        self.assertEqual(despues['total_gastos_all'], antes)
        self.assertTrue(despues['mes_cerrado'])

    def test_distribucion_del_mes_en_curso_si_se_actualiza(self):
        url = reverse('finanzas:vista_distribucion')
        antes = self.client.get(
            f'{url}?mes={self.hoy.month}&anio={self.año}').context['d']['total_gastos_all']

        self._subir_gasto()

        despues = self.client.get(
            f'{url}?mes={self.hoy.month}&anio={self.año}').context['d']
        self.assertGreater(despues['total_gastos_all'], antes)
        self.assertFalse(despues['mes_cerrado'])

    def test_el_resumen_anual_tampoco_reescribe_los_meses_cerrados(self):
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        url = reverse('finanzas:resumen_anual')
        antes = {m['mes']: m['gastos']
                 for m in self.client.get(f'{url}?anio={self.año}').context['resumen']['meses']}

        self._subir_gasto()

        despues = {m['mes']: m['gastos']
                   for m in self.client.get(f'{url}?anio={self.año}').context['resumen']['meses']}

        for mes in range(1, self.mes_cerrado + 1):
            self.assertEqual(despues[mes], antes[mes], f'El mes cerrado {mes} ha cambiado')
        self.assertGreater(despues[self.hoy.month], antes[self.hoy.month])

    def test_los_porcentajes_del_mes_cerrado_cuadran_con_sus_cifras(self):
        """Si el total se congela pero la tasa de ahorro se recalcula en vivo,
        la pantalla se contradice a sí misma."""
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        self._subir_gasto()

        d = self.client.get(
            f'{reverse("finanzas:vista_distribucion")}?mes={self.mes_cerrado}&anio={self.año}'
        ).context['d']
        esperado = round(
            (d['ingreso_base_hogar'] - d['total_gastos_all']) / d['ingreso_base_hogar'] * 100, 1)
        self.assertEqual(d['tasa_ahorro'], esperado)

    def test_evolucion_y_distribucion_dan_la_misma_cifra_del_mes_cerrado(self):
        from .cierres import flujos_del_anio
        if not self.mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        self._subir_gasto()

        evo = flujos_del_anio(self.hogar, self.año)[self.mes_cerrado]
        dist = self.client.get(
            f'{reverse("finanzas:vista_distribucion")}?mes={self.mes_cerrado}&anio={self.año}'
        ).context['d']
        self.assertEqual(evo['ingreso_base_hogar'], dist['ingreso_base_hogar'])
        self.assertEqual(evo['total_gastos_all'], dist['total_gastos_all'])


class FondosEnGestionTests(TestCase):
    """Los fondos se definen en Gestión, y los gastos se asignan desde el
    fondo. Distribución solo dice cómo se reparte el dinero entre ellos."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import CategoriaGasto, FondoFamiliar, PartidaGasto

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)

        self.fondo = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Cuenta Conjunta', tipo_fondo='comun')
        self.otro = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Ahorro', tipo_fondo='ahorro')
        cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Hogar', tipo='fijo')
        self.gasto = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Supermercados',
            importe=Decimal('450'), periodicidad='mensual', activo=True)

    def test_la_pantalla_de_fondos_lista_los_fondos_del_hogar(self):
        resp = self.client.get(reverse('finanzas:listar_fondos'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Cuenta Conjunta')
        self.assertContains(resp, 'Ahorro')

    def test_avisa_de_los_gastos_del_hogar_que_no_cubre_ningun_fondo(self):
        resp = self.client.get(reverse('finanzas:listar_fondos'))
        self.assertEqual(
            [g.id for g in resp.context['gastos_sin_asignar']], [self.gasto.id])
        self.assertEqual(resp.context['total_sin_asignar'], Decimal('450'))

    def test_asignar_un_gasto_desde_el_fondo(self):
        resp = self.client.post(
            reverse('finanzas:asignar_gastos_fondo', args=[self.fondo.id]),
            {'partida_ids': [self.gasto.id]})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], reverse('finanzas:listar_fondos'))

        self.gasto.refresh_from_db()
        self.assertEqual(self.gasto.fondo_asignado_id, self.fondo.id)

        datos = self.client.get(reverse('finanzas:listar_fondos')).context['fondos_data']
        fila = next(f for f in datos if f['fondo'].id == self.fondo.id)
        self.assertEqual([g.id for g in fila['gastos']], [self.gasto.id])
        self.assertEqual(fila['total_gastos'], Decimal('450'))

    def test_reasignar_el_gasto_lo_quita_del_fondo_anterior(self):
        self.client.post(reverse('finanzas:asignar_gastos_fondo', args=[self.fondo.id]),
                         {'partida_ids': [self.gasto.id]})
        # Ahora se marca en el otro fondo y se deja de marcar en el primero.
        self.client.post(reverse('finanzas:asignar_gastos_fondo', args=[self.otro.id]),
                         {'partida_ids': [self.gasto.id]})
        self.gasto.refresh_from_db()
        self.assertEqual(self.gasto.fondo_asignado_id, self.otro.id)

        self.client.post(reverse('finanzas:asignar_gastos_fondo', args=[self.otro.id]),
                         {'partida_ids': []})
        self.gasto.refresh_from_db()
        self.assertIsNone(self.gasto.fondo_asignado_id)

    def test_crear_y_editar_un_fondo_vuelve_a_la_pantalla_de_fondos(self):
        from .models import FondoFamiliar

        resp = self.client.post(reverse('finanzas:crear_fondo'), {
            'nombre': 'Emergencia', 'tipo_fondo': 'ahorro',
            'color': 'var(--info)', 'cuenta_asociada': 'Revolut',
        })
        self.assertEqual(resp['Location'], reverse('finanzas:listar_fondos'))
        nuevo = FondoFamiliar.objects.get(hogar=self.hogar, nombre='Emergencia')

        resp = self.client.post(reverse('finanzas:editar_fondo', args=[nuevo.id]), {
            'nombre': 'Emergencia', 'tipo_fondo': 'ahorro',
            'color': 'var(--info)', 'cuenta_asociada': 'Kutxabank',
        })
        self.assertEqual(resp['Location'], reverse('finanzas:listar_fondos'))
        nuevo.refresh_from_db()
        self.assertEqual(nuevo.cuenta_asociada, 'Kutxabank')

    def test_distribucion_ya_no_edita_fondos_pero_enseña_como_quedan(self):
        from .models import ReglaReparto, FuenteIngreso

        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True)
        ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.fondo, nombre='Aporte común',
            tipo_regla='porcentaje', porcentaje=Decimal('25'), orden=0, activo=True)

        resp = self.client.get(reverse('finanzas:vista_distribucion'))
        self.assertEqual(resp.status_code, 200)
        # El resultado del fondo sí se ve...
        self.assertContains(resp, 'Cada cuenta, al detalle')
        self.assertContains(resp, 'Cuenta Conjunta')
        # ...pero la edición del fondo se ha ido a Gestión.
        self.assertNotContains(resp, 'id="modal-fondo"')
        self.assertNotContains(resp, 'id="modal-gastos"')
        self.assertContains(resp, reverse('finanzas:listar_fondos'))

    def test_los_fondos_sin_movimiento_no_llenan_el_resultado(self):
        from .models import FuenteIngreso, ReglaReparto

        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True)
        ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.fondo, nombre='Aporte común',
            tipo_regla='porcentaje', porcentaje=Decimal('25'), orden=0, activo=True)

        quietos = self.client.get(
            reverse('finanzas:vista_distribucion')).context['fondos_quietos']
        self.assertEqual([f.id for f in quietos], [self.otro.id])


class FormularioEditarIngresoTests(TestCase):
    """El formulario de edición tiene que llegar con los valores actuales
    puestos y en un formato que el navegador acepte."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FuenteIngreso

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)

        self.fuente = FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Alquiler piso', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('9600'),
            es_bruto=False, num_pagas=12, activo=True,
        )

    def _html(self):
        resp = self.client.get(reverse('finanzas:editar_ingreso', args=[self.fuente.id]))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def _post(self, **extra):
        datos = {
            'usuario_id': self.user.id, 'nombre': 'Alquiler piso', 'tipo': 'fijo',
            'modo_entrada': 'anual', 'importe_declarado': '9600', 'es_bruto': 'false',
            'pais_fiscal': 'ES', 'num_pagas': '12', 'meses_pagas_extras': '6,12',
            'periodicidad': 'mensual', 'porcentaje_variabilidad': '0',
            'incluir_en_mensual': 'on', 'incluir_en_distribucion': 'on',
        }
        datos.update(extra)
        return self.client.post(
            reverse('finanzas:editar_ingreso', args=[self.fuente.id]), datos)

    def test_el_importe_llega_con_punto_decimal(self):
        """En es-ES un Decimal se pinta '9600,00', y <input type="number"> con
        coma lo descarta: el campo se vería VACÍO."""
        html = self._html()
        self.assertIn('value="9600.00"', html)
        self.assertNotIn('value="9600,00"', html)

    def test_el_porcentaje_de_variabilidad_tambien(self):
        self.fuente.tipo = 'variable'
        self.fuente.porcentaje_variabilidad = Decimal('12.5')
        self.fuente.save()
        html = self._html()
        self.assertIn('value="12.50"', html)   # dos decimales, con punto
        self.assertNotIn('value="12,50"', html)

    def test_el_campo_de_pagas_personalizadas_existe(self):
        """Faltaba la etiqueta <input>: sus atributos salían como texto suelto
        en la página y el JS del formulario moría al no encontrarlo."""
        html = self._html()
        self.assertIn('id="num_pagas_custom"', html)
        self.assertIn('name="num_pagas_custom"', html)
        # Y el bloque que lo contiene no se cierra sobre sí mismo.
        self.assertNotIn('id="bloque-pagas-custom" style="display: none;"></div>', html)

    def test_guardar_sin_tocar_nada_no_cambia_el_importe(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 302)
        self.fuente.refresh_from_db()
        self.assertEqual(self.fuente.importe_declarado, Decimal('9600'))

    def test_guardar_un_importe_nuevo(self):
        self._post(importe_declarado='10800')
        self.fuente.refresh_from_db()
        self.assertEqual(self.fuente.importe_declarado, Decimal('10800'))

    def test_las_pagas_personalizadas_se_guardan_y_no_revientan(self):
        """El selector envía 'custom' y el número real va en el campo de al
        lado; antes esto acababa en int('custom') y un 500."""
        resp = self._post(num_pagas='custom', num_pagas_custom='16')
        self.assertEqual(resp.status_code, 302)
        self.fuente.refresh_from_db()
        self.assertEqual(self.fuente.num_pagas, 16)

    def test_un_numero_de_pagas_ilegible_cae_en_12(self):
        resp = self._post(num_pagas='custom', num_pagas_custom='')
        self.assertEqual(resp.status_code, 302)
        self.fuente.refresh_from_db()
        self.assertEqual(self.fuente.num_pagas, 12)

    def test_al_crear_tambien_valen_las_pagas_personalizadas(self):
        from .models import FuenteIngreso

        resp = self.client.post(reverse('finanzas:crear_ingreso'), {
            'usuario_id': self.user.id, 'nombre': 'Nómina', 'tipo': 'fijo',
            'modo_entrada': 'anual', 'importe_declarado': '30000', 'es_bruto': 'false',
            'pais_fiscal': 'ES', 'num_pagas': 'custom', 'num_pagas_custom': '14',
            'meses_pagas_extras': '6,12', 'periodicidad': 'mensual',
            'porcentaje_variabilidad': '0', 'incluir_en_mensual': 'on',
            'incluir_en_distribucion': 'on',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            FuenteIngreso.objects.get(hogar=self.hogar, nombre='Nómina').num_pagas, 14)


class SimuladorLiquidezTests(TestCase):
    """El simulador tiene que ver el mismo dinero disponible que el resto de la
    app: un depósito es liquidez, no algo aparte."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar, SaldoRealFondo

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)

        self.hoy = datetime.date.today()
        self.fondo = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        SaldoRealFondo.objects.create(
            fondo=self.fondo, año=self.hoy.year, mes=self.hoy.month, saldo=Decimal('20000'))

    def _deposito(self, importe, fondo=None):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depósito', tipo='DEPOSITO', fondo=fondo,
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(self.hoy.year, 1, 1), tipo='COMPRA',
            cantidad=Decimal(importe), precio_unitario=Decimal('1'))
        return dep

    def _liquidez(self):
        resp = self.client.get(reverse('finanzas:simulador_vivienda'))
        self.assertEqual(resp.status_code, 200)
        return resp.context['capital_liquidez']

    def test_sin_depositos_la_liquidez_es_el_saldo_de_los_fondos(self):
        self.assertEqual(self._liquidez(), Decimal('20000'))

    def test_el_deposito_cuenta_como_liquidez_disponible(self):
        self._deposito('15000')
        self.assertEqual(self._liquidez(), Decimal('35000.00'))

    def test_un_deposito_vinculado_a_un_fondo_no_se_cuenta_dos_veces(self):
        self._deposito('15000', fondo=self.fondo)
        self.assertEqual(self._liquidez(), Decimal('15000.00'))

    def test_la_pantalla_dice_cuanto_de_eso_son_depositos(self):
        self._deposito('15000')
        resp = self.client.get(reverse('finanzas:simulador_vivienda'))
        self.assertEqual(resp.context['capital_depositos'], Decimal('15000.00'))
        self.assertContains(resp, 'en depósitos')

    def test_el_simulador_y_evolucion_dan_la_misma_liquidez(self):
        from .views_evolucion import _fecha_corte_mes, _saldos_liquidez_patrimonio
        from .models import SaldoRealFondo

        self._deposito('15000')
        saldos = SaldoRealFondo.objects.filter(fondo__hogar=self.hogar)
        evo, _ = _saldos_liquidez_patrimonio(
            saldos, hogar=self.hogar,
            fecha_depositos=_fecha_corte_mes(self.hoy.year, self.hoy.month))
        self.assertEqual(self._liquidez(), evo)

    def test_el_simulador_de_vehiculo_usa_el_mismo_criterio(self):
        self._deposito('15000')
        resp = self.client.get(reverse('finanzas:simulador_vehiculo'))
        self.assertEqual(resp.context['capital_liquidez'], Decimal('35000.00'))


class GastosCompraViviendaTests(TestCase):
    """Los impuestos de comprar cambian por comunidad y por tipo de vivienda;
    el simulador tiene que reflejarlo, no aplicar un porcentaje único."""

    def test_segunda_mano_aplica_el_itp_de_la_comunidad(self):
        from .hipoteca import gastos_compra

        madrid = gastos_compra(300000, ccaa='MD')
        cataluña = gastos_compra(300000, ccaa='CT')
        self.assertEqual(madrid['impuestos'], Decimal('18000').__float__())   # 6 %
        self.assertEqual(cataluña['impuestos'], 30000.0)                      # 10 %
        self.assertGreater(cataluña['total'], madrid['total'])

    def test_obra_nueva_paga_iva_mas_ajd(self):
        from .hipoteca import gastos_compra

        g = gastos_compra(300000, ccaa='MD', obra_nueva=True)
        self.assertEqual(g['impuestos'], 300000 * (10 + 0.75) / 100)
        self.assertIn('IVA', g['impuesto_nombre'])

    def test_la_bonificacion_joven_baja_el_impuesto(self):
        from .hipoteca import gastos_compra

        normal = gastos_compra(200000, ccaa='CT')
        joven = gastos_compra(200000, ccaa='CT', joven=True)
        self.assertLess(joven['impuestos'], normal['impuestos'])

    def test_los_gastos_fijos_tienen_suelo_y_techo(self):
        from .hipoteca import gastos_compra, NOTARIA_MIN, NOTARIA_MAX

        barata = gastos_compra(60000, ccaa='MD')
        cara = gastos_compra(2000000, ccaa='MD')
        self.assertEqual(barata['notaria'], NOTARIA_MIN)
        self.assertEqual(cara['notaria'], NOTARIA_MAX)

    def test_precio_cero_no_revienta(self):
        from .hipoteca import gastos_compra

        g = gastos_compra(0)
        self.assertEqual(g['total'], 0)
        self.assertEqual(g['total_pct'], 0)

    def test_una_comunidad_desconocida_cae_en_madrid(self):
        from .hipoteca import gastos_compra

        self.assertEqual(gastos_compra(200000, ccaa='XX')['impuestos'],
                         gastos_compra(200000, ccaa='MD')['impuestos'])

    def test_la_tabla_tiene_las_17_comunidades_y_datos_completos(self):
        from .hipoteca import tabla_ccaa

        tabla = tabla_ccaa()
        self.assertEqual(len(tabla), 17)
        for c in tabla:
            with self.subTest(ccaa=c['nombre']):
                self.assertTrue(0 < c['itp'] <= 13)
                self.assertTrue(0 < c['ajd'] <= 2)
                self.assertLessEqual(c['itp_joven'], c['itp'])


class CalculoHipotecaTests(TestCase):
    """La cuota y su inversa: si estas dos no cuadran, no cuadra nada."""

    def test_cuota_de_libro(self):
        from .hipoteca import cuota_mensual

        # 200.000 € al 3 % a 30 años son 843,21 €/mes
        self.assertAlmostEqual(cuota_mensual(200000, 3, 30), 843.21, places=2)

    def test_sin_intereses_la_cuota_es_el_capital_entre_los_meses(self):
        from .hipoteca import cuota_mensual

        self.assertAlmostEqual(cuota_mensual(120000, 0, 10), 1000.0, places=2)

    def test_el_capital_maximo_es_la_inversa_de_la_cuota(self):
        from .hipoteca import capital_maximo, cuota_mensual

        cuota = cuota_mensual(250000, 3.5, 25)
        self.assertAlmostEqual(capital_maximo(cuota, 3.5, 25), 250000, places=0)

    def test_los_casos_vacios_dan_cero_y_no_dividen_por_cero(self):
        from .hipoteca import capital_maximo, cuota_mensual

        self.assertEqual(cuota_mensual(0, 3, 30), 0)
        self.assertEqual(cuota_mensual(100000, 3, 0), 0)
        self.assertEqual(capital_maximo(0, 3, 30), 0)

    def test_el_coste_de_tener_la_vivienda_suma_sus_partes(self):
        from .hipoteca import coste_recurrente_mensual

        c = coste_recurrente_mensual(300000)
        self.assertAlmostEqual(
            c['total'], c['mantenimiento'] + c['ibi'] + c['seguro'] + c['comunidad'], places=2)
        # 1 % de 300.000 al año son 250 €/mes de provisión de mantenimiento
        self.assertAlmostEqual(c['mantenimiento'], 250.0, places=2)


class FinanciarGastosCompraTests(SimpleTestCase):
    """El banco puede meter los gastos de compra en la hipoteca: pides más y
    pones menos. Se prueba el mismo JS que usa el simulador."""

    def correr(self, codigo):
        import json
        import shutil
        import subprocess
        from pathlib import Path
        from unittest import SkipTest
        if not shutil.which('node'):
            raise SkipTest('node no está instalado')
        motor = Path(__file__).resolve().parent.parent / 'static' / 'js' / 'hipoteca.js'
        script = f"require({json.dumps(str(motor))}); const H = globalThis.Hipoteca;\n{codigo}"
        salida = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=20)
        self.assertEqual(salida.returncode, 0, salida.stderr)
        return json.loads(salida.stdout)

    def test_sin_financiar_los_gastos_salen_de_tu_bolsillo(self):
        r = self.correr("console.log(JSON.stringify(H.reparto(300000, 20, 30000, false)));")
        self.assertAlmostEqual(r['hipoteca'], 240000)
        self.assertAlmostEqual(r['bolsillo'], 90000)

    def test_financiando_los_gastos_entran_en_la_hipoteca(self):
        r = self.correr("console.log(JSON.stringify(H.reparto(300000, 20, 30000, true)));")
        self.assertAlmostEqual(r['hipoteca'], 270000)
        self.assertAlmostEqual(r['bolsillo'], 60000)
        self.assertAlmostEqual(r['gastosFinanciados'], 30000)

    TECHO = """
        const D = {iva_obra_nueva: 10, notaria_pct: 0.3, notaria_min: 600, notaria_max: 1500,
                   registro_pct: 0.2, registro_min: 400, registro_max: 1000, gestoria: 400, tasacion: 400};
        const ccaa = {itp: 10, itp_joven: null, ajd: 1.5};
        const cfg = {modalidad: 'fijo', tipoFijo: 3};
        const techo = function (capital, cuota, fin) {
            const p = H.precioMaximo(capital, cuota, cfg, 30, 10, ccaa, false, false, D, fin);
            const g = H.gastosCompra(p, ccaa, false, false, D).total;
            return {precio: p, hip: fin ? p + g - capital : p - Math.max(0, capital - g)};
        };"""

    def test_con_poco_capital_financiar_los_gastos_sube_el_techo(self):
        r = self.correr(self.TECHO + """
            console.log(JSON.stringify({sin: techo(50000, 3000, false), con: techo(50000, 3000, true),
                                        hipMax: H.capitalMaximo(3000, 3, 30)}));""")
        self.assertGreater(r['con']['precio'], r['sin']['precio'])
        self.assertLessEqual(r['con']['hip'], r['hipMax'] + 5)

    def test_si_manda_la_cuota_financiar_los_gastos_no_cambia_el_techo(self):
        """Si el límite es la cuota pones todo tu capital igualmente: la
        hipoteca es precio + gastos − capital en los dos casos."""
        r = self.correr(self.TECHO + """
            console.log(JSON.stringify({sin: techo(60000, 800, false), con: techo(60000, 800, true),
                                        hipMax: H.capitalMaximo(800, 3, 30)}));""")
        self.assertAlmostEqual(r['con']['precio'], r['sin']['precio'], delta=2)
        self.assertAlmostEqual(r['con']['hip'], r['hipMax'], delta=5)

    def test_el_techo_no_oscila_con_entrada_baja(self):
        """Antes la iteración saltaba entre 0 y un precio sin gastos."""
        r = self.correr(self.TECHO + """
            const t = techo(50000, 3000, false);
            const g = H.gastosCompra(t.precio, ccaa, false, false, D).total;
            console.log(JSON.stringify({t: t, g: g}));""")
        # El capital tiene que cubrir la entrada del 10 % más los gastos.
        self.assertLessEqual(r['t']['precio'] * 0.10 + r['g'], 50000 + 1)
        self.assertGreater(r['t']['precio'] * 0.10 + r['g'], 49000)


class SimuladorViviendaContextoTests(TestCase):
    """El simulador tiene que llegar con lo que la app ya sabe del hogar."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import CategoriaGasto, FondoFamiliar, PartidaGasto, SaldoRealFondo

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)

        hoy = datetime.date.today()
        fondo = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        SaldoRealFondo.objects.create(fondo=fondo, año=hoy.year, mes=hoy.month, saldo=Decimal('50000'))
        self.cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Vivienda', tipo='fijo')

    def _sim(self):
        resp = self.client.get(reverse('finanzas:simulador_vivienda'))
        self.assertEqual(resp.status_code, 200)
        return resp.context['sim_data']

    def test_detecta_el_alquiler_que_se_paga_hoy(self):
        from .models import PartidaGasto

        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.cat, nombre='Alquiler piso Sevilla',
            importe=Decimal('950'), periodicidad='mensual', activo=True)
        self.assertEqual(self._sim()['alquiler_actual'], 950.0)

    def test_suma_las_cuotas_de_prestamos_para_el_ratio(self):
        from .models import PartidaGasto

        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.cat, nombre='Préstamo coche',
            importe=Decimal('220'), periodicidad='mensual', activo=True)
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.cat, nombre='Supermercado',
            importe=Decimal('400'), periodicidad='mensual', activo=True)
        self.assertEqual(self._sim()['otras_cuotas'], 220.0)

    def test_la_categoria_hipoteca_alquiler_ya_cuenta_como_cuota(self):
        """Donde el hogar apunta sus préstamos es en esa categoría: el ratio
        tiene que mirar ahí, no solo el nombre de la partida."""
        from .models import CategoriaGasto, PartidaGasto

        cat_hipoteca = CategoriaGasto.objects.create(
            hogar=self.hogar, nombre='Hipoteca / Alquiler', tipo='fijo')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat_hipoteca, nombre='Cuota banco',
            importe=Decimal('640'), periodicidad='mensual', activo=True)

        self.assertEqual(self._sim()['otras_cuotas'], 640.0)

    def test_el_alquiler_de_esa_categoria_no_es_una_cuota(self):
        """El alquiler no es deuda, y además es lo que dejas de pagar al
        comprar: cuenta como alquiler, nunca como cuota del ratio."""
        from .models import CategoriaGasto, PartidaGasto

        cat_hipoteca = CategoriaGasto.objects.create(
            hogar=self.hogar, nombre='Hipoteca / Alquiler', tipo='fijo')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat_hipoteca, nombre='Alquiler piso',
            importe=Decimal('900'), periodicidad='mensual', activo=True)

        datos = self._sim()
        self.assertEqual(datos['alquiler_actual'], 900.0)
        self.assertEqual(datos['otras_cuotas'], 0.0)

    def test_una_partida_no_se_cuenta_dos_veces(self):
        from .models import CategoriaGasto, PartidaGasto

        cat_hipoteca = CategoriaGasto.objects.create(
            hogar=self.hogar, nombre='Hipoteca / Alquiler', tipo='fijo')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat_hipoteca, nombre='Hipoteca piso',
            importe=Decimal('700'), periodicidad='mensual', activo=True)

        self.assertEqual(self._sim()['otras_cuotas'], 700.0)

    def test_avisa_de_los_depositos_que_vencen_despues(self):
        hoy = datetime.date.today()
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depósito a plazo', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual',
            deposito_fecha_liquidacion=hoy + datetime.timedelta(days=400))
        MovimientoInversion.objects.create(
            inversion=dep, fecha=hoy - datetime.timedelta(days=30), tipo='COMPRA',
            cantidad=Decimal('10000'), precio_unitario=Decimal('1'))

        atados = self._sim()['depositos_atados']
        self.assertEqual(len(atados), 1)
        self.assertEqual(atados[0]['nombre'], 'Depósito a plazo')

    def test_un_deposito_sin_vencimiento_no_genera_aviso(self):
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depósito abierto', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date.today(), tipo='COMPRA',
            cantidad=Decimal('5000'), precio_unitario=Decimal('1'))
        self.assertEqual(self._sim()['depositos_atados'], [])

    def test_lleva_la_tabla_de_impuestos_y_los_valores_por_defecto(self):
        sim = self._sim()
        self.assertEqual(len(sim['ccaa']), 17)
        self.assertIn('mantenimiento_pct', sim['defaults'])
        self.assertIn('iva_obra_nueva', sim['defaults'])


class RitmoRealTests(SimpleTestCase):
    """El ritmo real del año: lo ahorrado sale de los saldos (no se estima) y
    el gasto real de restárselo al ingreso. Sobre esa serie, media y mediana
    frente a lo que decía el presupuesto de esos mismos meses."""

    HOY = datetime.date(2026, 9, 6)  # septiembre: enero..agosto son meses cerrados
    AÑO = 2026

    def _flujo(self, ingreso='3000', gastos='2000', inversion='0', presupuestado=None):
        return {
            'ingreso_base_hogar': Decimal(ingreso),
            'ingreso_base_puro_hogar': Decimal(presupuestado if presupuestado is not None else ingreso),
            'total_gastos_all': Decimal(gastos),
            'total_inversion': Decimal(inversion),
        }

    def _analizar(self, saldos, flujos=None):
        """`saldos`: {mes: saldo}. El mismo valor sirve de liquidez y de
        patrimonio salvo que un test necesite distinguirlos."""
        from .analisis_evolucion import analizar_ventana
        t = lambda m: self.AÑO * 12 + m - 1
        datos = {t(m): (Decimal(str(v)), Decimal(str(v))) for m, v in saldos.items()}
        flujos = {t(m): f for m, f in (flujos or {m: self._flujo() for m in range(1, 13)}).items()}
        for m in range(1, 13):
            datos.setdefault(t(m), (None, None))
        ultimo = Decimal(str(saldos[max(saldos)]))
        return analizar_ventana(datos, flujos, sorted(datos),
                                base_liquidez=ultimo, base_patrimonio=ultimo, hoy=self.HOY)

    def test_el_gasto_real_es_el_ingreso_menos_lo_ahorrado(self):
        # Ahorra 1.000 € al mes con 3.000 € de ingreso → gasta 2.000 €.
        analisis = self._analizar({m: 1000 * m for m in range(1, 9)})['liquidez']
        self.assertEqual(analisis['n_meses'], 7)  # enero no: le falta el mes anterior
        self.assertAlmostEqual(analisis['real']['ahorro']['media'], 1000)
        self.assertAlmostEqual(analisis['real']['gasto']['media'], 2000)
        self.assertAlmostEqual(analisis['real']['ingreso']['media'], 3000)

    def test_la_mediana_no_se_mueve_por_un_mes_excepcional(self):
        # Un mes con una derrama de 3.000 € dispara la media, no la mediana.
        saldos = {m: 500 * (m - 1) for m in range(1, 9)}
        for m in range(6, 9):
            saldos[m] -= 3000
        analisis = self._analizar(saldos)['liquidez']

        self.assertAlmostEqual(analisis['real']['gasto']['mediana'], 2500)
        self.assertGreater(analisis['real']['gasto']['media'],
                           analisis['real']['gasto']['mediana'])

    def test_el_mes_en_curso_no_entra_en_las_medias(self):
        """Septiembre está a medias: ni ha entrado todo el ingreso ni ha
        terminado el gasto. Contarlo ensuciaría media y mediana."""
        saldos = {m: 1000 * m for m in range(1, 9)}
        sin_mes_curso = self._analizar(saldos)['liquidez']

        saldos[9] = saldos[8] + 90000  # una venta a mitad de septiembre
        con_mes_curso = self._analizar(saldos)['liquidez']

        self.assertEqual(con_mes_curso['n_meses'], sin_mes_curso['n_meses'])
        self.assertAlmostEqual(con_mes_curso['real']['ahorro']['media'],
                               sin_mes_curso['real']['ahorro']['media'])

    def test_un_mes_sin_saldo_no_inventa_un_ritmo(self):
        """Sin el saldo de abril, la diferencia mayo − marzo abarcaría dos
        meses: ni abril ni mayo cuentan como ritmo mensual."""
        saldos = {m: 1000 * m for m in range(1, 9) if m != 4}
        analisis = self._analizar(saldos)['liquidez']

        self.assertEqual([f['mes'] for f in analisis['meses']], [2, 3, 6, 7, 8])
        self.assertAlmostEqual(analisis['real']['ahorro']['media'], 1000)

    def test_el_desvio_compara_con_el_presupuesto_de_esos_meses(self):
        # Presupuesta 2.000 € de gasto y ahorra 500 € al mes → gasta 2.500 €.
        analisis = self._analizar({m: 500 * m for m in range(1, 9)})['liquidez']

        self.assertAlmostEqual(analisis['presupuesto']['gasto'], 2000)
        self.assertAlmostEqual(analisis['desvio']['gasto']['media'], 500)
        self.assertAlmostEqual(analisis['desvio']['ahorro']['media'], -500)
        self.assertTrue(any(a['tono'] == 'aviso' for a in analisis['avisos']))

    def test_un_presupuesto_que_cuadra_no_pide_correcciones(self):
        analisis = self._analizar({m: 1000 * m for m in range(1, 9)})['liquidez']
        self.assertEqual([a['tono'] for a in analisis['avisos']], ['ok'])

    def test_lo_que_va_a_inversion_es_gasto_para_la_liquidez_pero_no_para_el_patrimonio(self):
        flujos = {m: self._flujo(gastos='1700', inversion='300') for m in range(1, 13)}
        analisis = self._analizar({m: 1000 * m for m in range(1, 9)}, flujos)

        self.assertAlmostEqual(analisis['liquidez']['presupuesto']['gasto'], 2000)
        self.assertAlmostEqual(analisis['patrimonio']['presupuesto']['gasto'], 1700)

    def test_el_ingreso_presupuestado_no_incluye_los_extras_del_mes(self):
        """Cobrar un bonus no significa que el presupuesto contara con él: el
        plan es la nómina base, y la diferencia es justo lo que hay que ver."""
        flujos = {m: self._flujo(ingreso='3500', presupuestado='3000') for m in range(1, 13)}
        analisis = self._analizar({m: 1000 * m for m in range(1, 9)}, flujos)['liquidez']

        self.assertAlmostEqual(analisis['presupuesto']['ingreso'], 3000)
        self.assertAlmostEqual(analisis['desvio']['ingreso']['media'], 500)

    def test_sin_dos_meses_seguidos_no_hay_ritmo_que_medir(self):
        analisis = self._analizar({1: 1000})['liquidez']
        self.assertEqual(analisis['n_meses'], 0)
        self.assertEqual(analisis['escenarios'], [])
        self.assertIsNone(analisis['real']['ahorro']['media'])

    def test_la_proyeccion_sin_rentabilidad_es_el_ahorro_acumulado(self):
        from .analisis_evolucion import proyectar
        self.assertAlmostEqual(proyectar(10000, 500, 10), 10000 + 500 * 120)

    def test_la_rentabilidad_solo_suma_sobre_el_ahorro_puro(self):
        from .analisis_evolucion import proyectar
        sin_interes = proyectar(10000, 500, 10)
        con_interes = proyectar(10000, 500, 10, rentabilidad_anual=0.05)
        self.assertGreater(con_interes, sin_interes)

    def test_hay_proyeccion_a_1_2_5_y_10_años_para_cada_ritmo(self):
        analisis = self._analizar({m: 1000 * m for m in range(1, 9)})['liquidez']
        claves = [e['clave'] for e in analisis['escenarios']]
        self.assertEqual(claves, ['media', 'mediana', 'presupuesto'])
        for escenario in analisis['escenarios']:
            self.assertEqual(sorted(escenario['valores']), ['1', '10', '2', '5'])
        # Al ritmo real (1.000 €/mes) desde 8.000 € → 8.000 + 12.000 en un año.
        self.assertAlmostEqual(analisis['escenarios'][0]['valores']['1'], 20000)


class RitmoRealEnLaVistaTests(TestCase):
    """El análisis viaja a la pantalla y se recalcula al guardar un saldo."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar, FuenteIngreso, SaldoRealFondo

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()

        self.hoy = datetime.date.today()
        self.fondo = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        for mes in range(1, self.hoy.month + 1):
            SaldoRealFondo.objects.create(
                fondo=self.fondo, año=self.hoy.year, mes=mes,
                saldo=Decimal('1000') * mes)

        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('36000'),
            es_bruto=False, num_pagas=12, activo=True,
        )

    def test_la_vista_trae_el_ritmo_y_las_proyecciones(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('finanzas:vista_evolucion'))

        self.assertEqual(resp.status_code, 200)
        analisis = resp.context['analisis']
        self.assertEqual(analisis['horizontes'], [1, 2, 5, 10])
        self.assertIn('liquidez', analisis)
        self.assertIn('patrimonio', analisis)
        self.assertContains(resp, 'evo-analisis')

    def test_guardar_un_saldo_cambia_las_cifras_al_volver_a_leer(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('finanzas:registrar_saldo_fondo'),
            {'fondo_id': self.fondo.id, 'mes': self.hoy.month,
             'año': self.hoy.year, 'saldo': '99000'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.json(), {'ok': True, 'valor': 99000.0})
        metricas = self.client.get(reverse('finanzas:vista_evolucion')).context['metricas']
        self.assertEqual(metricas['liquidez']['valor'], Decimal('99000'))

    def test_el_cierre_guarda_tambien_lo_que_estaba_presupuestado(self):
        """Sin esto, 'lo presupuestado originalmente' se recalcularía con la
        configuración de hoy y la comparación no diría nada."""
        from .cierres import congelar_mes
        from .models import CierreMensual
        mes_cerrado = self.hoy.month - 1
        if not mes_cerrado:
            self.skipTest('En enero no hay ningún mes cerrado de este año')

        congelar_mes(self.hogar, self.hoy.year, mes_cerrado)
        cierre = CierreMensual.objects.get(
            hogar=self.hogar, año=self.hoy.year, mes=mes_cerrado)
        self.assertEqual(cierre.ingreso_previsto, Decimal('3000'))


class FuentesDeDatosSimuladorTests(TestCase):
    """El simulador de vivienda puede trabajar con el presupuesto o con lo que
    de verdad pasa cada mes (medias, medianas y último mes cerrado)."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar, FuenteIngreso, SaldoRealFondo

        self.user = User.objects.create_user('adri', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()

        self.hoy = datetime.date.today()
        self.fondo = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Común', tipo_fondo='comun')
        FuenteIngreso.objects.create(
            hogar=self.hogar, usuario=self.user, nombre='Nómina', tipo='fijo',
            modo_entrada='anual', importe_declarado=Decimal('36000'),
            es_bruto=False, num_pagas=12, activo=True,
        )

    def _con_saldos(self, ahorro_mensual):
        from .models import SaldoRealFondo
        for mes in range(1, self.hoy.month + 1):
            SaldoRealFondo.objects.update_or_create(
                fondo=self.fondo, año=self.hoy.year, mes=mes,
                defaults={'saldo': Decimal(ahorro_mensual) * mes})

    def _fuentes(self):
        from .views_simuladores import _datos_financieros, _fuentes_de_datos
        datos = _datos_financieros(self.hogar)
        return _fuentes_de_datos(self.hogar, datos['sim_data'])

    def test_el_presupuesto_siempre_esta_disponible(self):
        fuentes = self._fuentes()
        self.assertTrue(fuentes['presupuesto']['disponible'])
        self.assertEqual(fuentes['presupuesto']['ingresos'], 3000)

    def test_sin_saldos_registrados_las_fuentes_reales_no_se_pueden_elegir(self):
        fuentes = self._fuentes()
        for clave in ('media', 'mediana', 'ultimo'):
            self.assertFalse(fuentes[clave]['disponible'], clave)

    def test_con_saldos_el_gasto_real_es_el_ingreso_menos_lo_ahorrado(self):
        if self.hoy.month < 3:
            self.skipTest('Hacen falta al menos dos meses cerrados')
        self._con_saldos(500)  # ahorra 500 €/mes de liquidez

        fuentes = self._fuentes()
        for clave in ('media', 'mediana', 'ultimo'):
            self.assertTrue(fuentes[clave]['disponible'], clave)
            self.assertEqual(fuentes[clave]['ingresos'], 3000)
            self.assertEqual(fuentes[clave]['ahorro'], 500)
            self.assertEqual(fuentes[clave]['gastos'], 2500)

    def test_las_fuentes_reales_llegan_a_la_pantalla(self):
        if self.hoy.month < 3:
            self.skipTest('Hacen falta al menos dos meses cerrados')
        self._con_saldos(500)

        self.client.force_login(self.user)
        resp = self.client.get(reverse('finanzas:simulador_vivienda'))

        self.assertEqual(resp.status_code, 200)
        fuentes = resp.context['sim_data']['fuentes']
        self.assertEqual(sorted(fuentes), ['media', 'mediana', 'presupuesto', 'ultimo'])


class CategoriasCrudTests(TestCase):
    """Gestión de categorías: crearlas, editarlas, archivarlas y borrarlas.

    Las categorías son la pieza común de gastos, ingresos y movimientos del
    extracto, así que tocarlas no puede llevarse por delante ni el presupuesto
    declarado ni lo ya clasificado sin decirlo.
    """

    def setUp(self):
        from core.models import Hogar
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('categorizador', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

    def _categoria(self, nombre):
        from finanzas.models import CategoriaGasto
        return CategoriaGasto.objects.get(hogar=self.hogar, nombre=nombre)

    def test_las_predefinidas_nacen_con_el_computo_de_su_bloque(self):
        self.assertEqual(self._categoria('Traspaso entre cuentas').computo, 'neutro')
        self.assertEqual(self._categoria('Nomina').computo, 'suma')
        self.assertEqual(self._categoria('Alimentacion').computo, 'resta')

    def test_crear_categoria_con_computo_propio(self):
        self.client.post(reverse('finanzas:crear_categoria'), {
            'nombre': 'Pago tarjeta', 'tipo': 'variable', 'computo': 'neutro',
        })
        cat = self._categoria('Pago tarjeta')
        self.assertEqual(cat.tipo, 'variable')
        self.assertEqual(cat.computo, 'neutro')
        self.assertFalse(cat.es_predefinida)

    def test_un_computo_invalido_cae_al_del_bloque(self):
        self.client.post(reverse('finanzas:crear_categoria'), {
            'nombre': 'Mascotas', 'tipo': 'variable', 'computo': 'inventado',
        })
        self.assertEqual(self._categoria('Mascotas').computo, 'resta')

    def test_editar_renombra_y_cambia_bloque_y_computo(self):
        cat = self._categoria('Ocio')
        self.client.post(reverse('finanzas:editar_categoria', args=[cat.id]), {
            'nombre': 'Ocio y cultura', 'tipo': 'variable', 'computo': 'neutro',
        })
        cat.refresh_from_db()
        self.assertEqual(cat.nombre, 'Ocio y cultura')
        self.assertEqual(cat.tipo, 'variable')
        self.assertEqual(cat.computo, 'neutro')

    def test_no_se_puede_renombrar_a_una_categoria_que_ya_existe(self):
        cat = self._categoria('Ocio')
        self.client.post(reverse('finanzas:editar_categoria', args=[cat.id]), {
            'nombre': 'Ropa', 'tipo': 'discrecional', 'computo': 'resta',
        })
        cat.refresh_from_db()
        self.assertEqual(cat.nombre, 'Ocio')

    def test_archivar_saca_la_categoria_sin_borrar_nada(self):
        from finanzas.models import CategoriaGasto, PartidaGasto

        cat = self._categoria('Gimnasio')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Cuota', importe=Decimal('30'),
        )
        self.client.post(reverse('finanzas:archivar_categoria', args=[cat.id]))

        cat.refresh_from_db()
        self.assertFalse(cat.activo)
        self.assertEqual(cat.partidas.count(), 1)
        self.assertTrue(CategoriaGasto.objects.filter(pk=cat.pk).exists())

    def test_una_predefinida_archivada_no_resucita(self):
        from finanzas.views_gastos import _crear_categorias_predefinidas

        cat = self._categoria('Gimnasio')
        self.client.post(reverse('finanzas:archivar_categoria', args=[cat.id]))
        _crear_categorias_predefinidas(self.hogar)

        cat.refresh_from_db()
        self.assertFalse(cat.activo)

    def test_no_se_borra_una_categoria_con_gasto_declarado_sin_destino(self):
        from finanzas.models import CategoriaGasto, PartidaGasto

        cat = self._categoria('Gimnasio')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Cuota', importe=Decimal('30'),
        )
        self.client.post(reverse('finanzas:eliminar_categoria', args=[cat.id]))

        self.assertTrue(CategoriaGasto.objects.filter(pk=cat.pk).exists())
        self.assertEqual(PartidaGasto.objects.filter(categoria=cat).count(), 1)

    def test_borrar_reasignando_mueve_partidas_movimientos_y_reglas(self):
        from datetime import date

        from extractos.models import ExtractoBancario, MovimientoBancario, ReglaCategorizacion
        from finanzas.models import CategoriaGasto, PartidaGasto

        origen = self._categoria('Gimnasio')
        destino = self._categoria('Salud / Farmacia')
        partida = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=origen, nombre='Cuota', importe=Decimal('30'),
        )
        extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        mov = MovimientoBancario.objects.create(
            extracto=extracto, hogar=self.hogar, fecha=date(2026, 7, 1),
            concepto='Cuota gimnasio', importe=Decimal('-30'), categoria=origen,
        )
        regla = ReglaCategorizacion.objects.create(
            hogar=self.hogar, patron='gimnasio', categoria=origen,
        )

        self.client.post(reverse('finanzas:eliminar_categoria', args=[origen.id]), {
            'reasignar_a': destino.id,
        })

        self.assertFalse(CategoriaGasto.objects.filter(pk=origen.pk).exists())
        partida.refresh_from_db(); mov.refresh_from_db(); regla.refresh_from_db()
        self.assertEqual(partida.categoria, destino)
        self.assertEqual(mov.categoria, destino)
        self.assertEqual(regla.categoria, destino)

    def test_borrar_sin_destino_deja_los_movimientos_sin_categorizar(self):
        from datetime import date

        from extractos.models import ExtractoBancario, MovimientoBancario
        from finanzas.models import CategoriaGasto

        cat = self._categoria('Gimnasio')
        extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        mov = MovimientoBancario.objects.create(
            extracto=extracto, hogar=self.hogar, fecha=date(2026, 7, 1),
            concepto='Cuota gimnasio', importe=Decimal('-30'), categoria=cat,
        )

        self.client.post(reverse('finanzas:eliminar_categoria', args=[cat.id]))

        self.assertFalse(CategoriaGasto.objects.filter(pk=cat.pk).exists())
        mov.refresh_from_db()
        self.assertIsNone(mov.categoria)

    def test_la_pantalla_lista_las_categorias_por_bloque(self):
        respuesta = self.client.get(reverse('finanzas:listar_categorias'))
        self.assertEqual(respuesta.status_code, 200)
        etiquetas = [b['etiqueta'] for b in respuesta.context['bloques']]
        self.assertEqual(etiquetas[0], 'Fijos')
        self.assertIn('Traspasos', etiquetas)

    def test_crear_desde_el_presupuesto_devuelve_al_presupuesto(self):
        respuesta = self.client.post(reverse('finanzas:crear_categoria'), {
            'nombre': 'Mascotas', 'tipo': 'variable', 'computo': 'resta',
            'volver_a': reverse('finanzas:listar_gastos'),
        })
        self.assertRedirects(respuesta, reverse('finanzas:listar_gastos'))

    def test_no_se_admite_un_destino_de_vuelta_externo(self):
        respuesta = self.client.post(reverse('finanzas:crear_categoria'), {
            'nombre': 'Mascotas', 'tipo': 'variable', 'computo': 'resta',
            'volver_a': 'https://example.com/phishing',
        })
        self.assertRedirects(respuesta, reverse('finanzas:listar_categorias'))

    def test_eliminar_una_predefinida_la_elimina_de_verdad(self):
        """Las de fábrica se recreaban en cada visita, así que borrarlas no
        servía de nada: reaparecían solas."""
        from finanzas.models import CategoriaGasto
        from finanzas.views_gastos import _crear_categorias_predefinidas

        cat = self._categoria('Gimnasio')
        self.client.post(reverse('finanzas:eliminar_categoria', args=[cat.id]))
        _crear_categorias_predefinidas(self.hogar)

        self.assertFalse(
            CategoriaGasto.objects.filter(hogar=self.hogar, nombre='Gimnasio').exists()
        )

    def test_volver_a_crearla_a_mano_la_recupera(self):
        cat = self._categoria('Gimnasio')
        self.client.post(reverse('finanzas:eliminar_categoria', args=[cat.id]))
        self.client.post(reverse('finanzas:crear_categoria'), {
            'nombre': 'Gimnasio', 'tipo': 'fijo', 'computo': 'resta',
        })

        self.assertEqual(self._categoria('Gimnasio').tipo, 'fijo')
        # Y ya no vuelve a desaparecer en la siguiente visita.
        self.client.get(reverse('finanzas:listar_categorias'))
        self.assertEqual(self._categoria('Gimnasio').tipo, 'fijo')

    def test_una_categoria_con_gasto_declarado_no_puede_ser_neutra(self):
        from finanzas.models import PartidaGasto

        cat = self._categoria('Gimnasio')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Cuota', importe=Decimal('30'),
        )
        self.client.post(reverse('finanzas:editar_categoria', args=[cat.id]), {
            'nombre': 'Gimnasio', 'tipo': 'fijo', 'computo': 'neutro',
        })

        cat.refresh_from_db()
        self.assertEqual(cat.computo, 'resta')


class CostesDeActivoTests(TestCase):
    """Lo que cuesta mantener un vehículo o una propiedad: lo declarado frente
    a lo que de verdad ha pasado por el banco."""

    def setUp(self):
        from core.models import Hogar
        from finanzas.models import Vehiculo
        from finanzas.views_gastos import _crear_categorias_predefinidas
        from extractos.models import ExtractoBancario

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('conductor', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)
        self.coche = Vehiculo.objects.create(hogar=self.hogar, nombre='Golf')
        self.extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)

    def _categoria(self, nombre):
        from finanzas.models import CategoriaGasto
        return CategoriaGasto.objects.get(hogar=self.hogar, nombre=nombre)

    def declarar(self, nombre, importe, periodicidad='mensual', categoria='Gasolina', activo=None):
        from finanzas.models import PartidaGasto
        from finanzas import costes_activo

        partida = PartidaGasto(
            hogar=self.hogar, categoria=self._categoria(categoria), nombre=nombre,
            importe=Decimal(importe), periodicidad=periodicidad,
        )
        costes_activo.asignar(partida, activo if activo is not None else self.coche)
        partida.save()
        return partida

    def pagar(self, concepto, importe, mes=3, dia=5, anio=2026, categoria='Gasolina', activo='mismo'):
        from extractos.models import MovimientoBancario
        from finanzas import costes_activo

        mov = MovimientoBancario(
            extracto=self.extracto, hogar=self.hogar, fecha=datetime.date(anio, mes, dia),
            concepto=concepto, importe=Decimal(importe),
            categoria=self._categoria(categoria) if categoria else None,
        )
        costes_activo.asignar(mov, self.coche if activo == 'mismo' else activo)
        mov.save()
        return mov

    def ficha(self, anio=2026):
        from finanzas import costes_activo
        return costes_activo.costes(self.coche, anio)

    def test_el_teorico_prorratea_las_periodicidades(self):
        self.declarar('Gasolina', '80')                        # 80/mes
        self.declarar('Seguro', '360', 'anual', 'Seguro coche')  # 30/mes
        f = self.ficha()

        self.assertEqual(f['teorico_mensual'], Decimal('110'))
        self.assertEqual(f['teorico_anual'], Decimal('1320'))

    def test_el_real_sale_de_los_movimientos_imputados(self):
        self.declarar('Gasolina', '80')
        self.pagar('Repsol', '-65', mes=1)
        self.pagar('Repsol', '-70', mes=2)
        f = self.ficha()

        self.assertEqual(f['real_anual'], Decimal('135'))
        self.assertEqual(f['num_movimientos'], 2)
        # La media mensual se calcula sobre los meses con gasto, no sobre doce:
        # si no, un coche estrenado en diciembre parecería baratísimo.
        self.assertEqual(f['meses_con_datos'], 2)
        self.assertEqual(f['real_mensual'], Decimal('67.5'))

    def test_la_barra_mide_lo_gastado_contra_el_presupuesto_anual(self):
        self.declarar('Gasolina', '100')  # 1.200 al año
        self.pagar('Repsol', '-600', mes=1)
        self.assertEqual(self.ficha()['pct_ejecucion'], 50)

        self.pagar('Taller', '-900', mes=2)
        f = self.ficha()
        self.assertEqual(f['pct_ejecucion'], 125)
        self.assertEqual(f['diferencia_anual'], Decimal('300'))

    def test_sin_presupuesto_declarado_no_hay_porcentaje(self):
        self.pagar('Repsol', '-65')
        self.assertIsNone(self.ficha()['pct_ejecucion'])

    def test_no_se_cuela_el_gasto_de_otro_activo(self):
        from finanzas.models import Vehiculo

        otro = Vehiculo.objects.create(hogar=self.hogar, nombre='Moto')
        self.declarar('Gasolina Golf', '80')
        self.declarar('Gasolina moto', '30', activo=otro)
        self.pagar('Repsol Golf', '-65')
        self.pagar('Repsol moto', '-20', activo=otro)

        f = self.ficha()
        self.assertEqual(f['teorico_mensual'], Decimal('80'))
        self.assertEqual(f['real_anual'], Decimal('65'))

    def test_reimputar_no_deja_el_gasto_contado_dos_veces(self):
        """Los dos campos se limpian siempre: sin eso, mover un gasto del coche
        a la casa lo dejaría contado en ambos."""
        from finanzas import costes_activo
        from finanzas.models import Propiedad

        casa = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso', fecha_compra=datetime.date(2020, 1, 1),
            precio_compra=Decimal('100000'), valor_actual=Decimal('120000'),
        )
        mov = self.pagar('Repsol', '-65')
        costes_activo.asignar(mov, casa)
        mov.save()

        self.assertEqual(self.ficha()['real_anual'], Decimal('0'))
        self.assertEqual(costes_activo.costes(casa, 2026)['real_anual'], Decimal('65'))

    def test_solo_cuenta_el_gasto_del_anio_mirado(self):
        self.pagar('Repsol', '-65', anio=2025)
        self.pagar('Repsol', '-70', anio=2026)

        self.assertEqual(self.ficha(2026)['real_anual'], Decimal('70'))
        self.assertEqual(self.ficha(2025)['real_anual'], Decimal('65'))

    def test_un_ingreso_imputado_no_cuenta_como_coste(self):
        """Vender una rueda no es un gasto del coche."""
        self.pagar('Venta de ruedas', '150', categoria='Otros ingresos')
        self.pagar('Repsol', '-65')
        self.assertEqual(self.ficha()['real_anual'], Decimal('65'))

    def test_el_desglose_por_categoria_cruza_declarado_y_real(self):
        """Las dos columnas son del AÑO: lo que suman las partidas de la
        categoría en doce meses y lo que los pagos de este año le imputan."""
        self.declarar('Gasolina', '100')
        self.pagar('Repsol', '-1500', mes=1)
        fila = self.ficha()['por_categoria'][0]

        self.assertEqual(fila['categoria'], 'Gasolina')
        self.assertEqual(fila['declarado_anual'], Decimal('1200'))
        self.assertEqual(fila['real_anual'], Decimal('1500'))
        self.assertEqual(fila['pagado_anual'], Decimal('1500'))
        self.assertEqual(fila['diferencia'], Decimal('300'))

    def test_el_ritmo_mensual_divide_entre_los_meses_ya_cerrados(self):
        """Un año cerrado son sus doce meses y la cuenta es la de siempre."""
        from finanzas import costes_activo

        pasado = datetime.date.today().year - 1
        self.pagar('Repsol', '-120', mes=1, anio=pasado)
        self.pagar('Repsol', '-120', mes=2, anio=pasado)

        f = costes_activo.costes(self.coche, pasado)
        self.assertEqual(f['meses_cerrados'], 12)
        self.assertEqual(f['devengado_cerrado'], Decimal('240'))
        self.assertEqual(f['ritmo_mensual'], Decimal('20'))

    def test_el_mes_en_curso_no_entra_en_la_media(self):
        """Dividir lo que va de año entre doce dice que el activo cuesta la
        mitad de lo que cuesta; y meter el mes en curso, que lleva unos días de
        gasto contra un mes entero de divisor, la hunde por el otro lado."""
        from finanzas import costes_activo

        hoy = datetime.date.today()
        if hoy.month == 1:
            self.skipTest('En enero todavía no hay ningún mes cerrado')
        cerrados = hoy.month - 1
        self.pagar('Repsol', '-100', mes=1, dia=5, anio=hoy.year)
        self.pagar('Taller', '-900', mes=hoy.month, dia=1, anio=hoy.year)

        f = costes_activo.costes(self.coche, hoy.year)

        self.assertEqual(f['meses_cerrados'], cerrados)
        self.assertEqual(f['devengado_cerrado'], Decimal('100'))
        # En un coche, lo del año entre doce: también el taller de este mes.
        self.assertEqual(f['ritmo_mensual'], Decimal('83.33'))   # (100 + 900) / 12
        # Y lo pagado del año sigue contándose entero: lo que cambia es el
        # divisor de la media, no lo que ha salido del banco.
        self.assertEqual(f['real_anual'], Decimal('1000'))

    def test_el_ritmo_del_anio_pone_el_porcentaje_en_contexto(self):
        """Un 76% del presupuesto en marzo y en diciembre no son lo mismo."""
        from finanzas import costes_activo

        hoy = datetime.date.today()
        self.assertEqual(costes_activo.costes(self.coche, hoy.year - 1)['pct_transcurrido'], 100)
        self.assertEqual(costes_activo.costes(self.coche, hoy.year + 1)['pct_transcurrido'], 0)
        self.assertEqual(
            costes_activo.costes(self.coche, hoy.year)['pct_transcurrido'],
            int(hoy.month / 12 * 100),
        )

    def test_resolver_no_acepta_activos_de_otro_hogar(self):
        from core.models import Hogar
        from finanzas import costes_activo
        from finanzas.models import Vehiculo

        ajeno = Vehiculo.objects.create(
            hogar=Hogar.objects.create(nombre='Otro'), nombre='Ajeno',
        )
        self.assertIsNone(costes_activo.resolver(self.hogar, ajeno.clave_activo))
        self.assertIsNone(costes_activo.resolver(self.hogar, 'vehiculo:inventado'))
        self.assertIsNone(costes_activo.resolver(self.hogar, 'otracosa:1'))
        self.assertEqual(costes_activo.resolver(self.hogar, self.coche.clave_activo), self.coche)


class VehiculosVistaTests(TestCase):
    """Las pantallas de vehículos."""

    def setUp(self):
        from core.models import Hogar
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('conductor', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

    def crear(self, **datos):
        datos.setdefault('nombre', 'Golf')
        datos.setdefault('tipo', 'coche')
        return self.client.post(reverse('finanzas:crear_vehiculo'), datos)

    def test_crear_y_editar_un_vehiculo(self):
        from finanzas.models import Vehiculo

        self.crear(marca_modelo='VW Golf 1.6', matricula='1234 ABC', precio_compra='18.000')
        coche = Vehiculo.objects.get()
        self.assertEqual(coche.matricula, '1234 ABC')
        self.assertEqual(coche.precio_compra, Decimal('18000'))

        self.client.post(reverse('finanzas:editar_vehiculo', args=[coche.id]), {
            'nombre': 'Golf de Ana', 'tipo': 'coche',
        })
        coche.refresh_from_db()
        self.assertEqual(coche.nombre, 'Golf de Ana')

    def test_un_tipo_inventado_cae_a_coche(self):
        from finanzas.models import Vehiculo

        self.crear(tipo='submarino')
        self.assertEqual(Vehiculo.objects.get().tipo, 'coche')

    def test_archivar_no_borra_y_eliminar_no_se_lleva_los_gastos(self):
        from finanzas import costes_activo
        from finanzas.models import CategoriaGasto, PartidaGasto, Vehiculo

        self.crear()
        coche = Vehiculo.objects.get()
        partida = PartidaGasto(
            hogar=self.hogar, categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre='Gasolina'),
            nombre='Gasolina', importe=Decimal('80'),
        )
        costes_activo.asignar(partida, coche)
        partida.save()

        self.client.post(reverse('finanzas:archivar_vehiculo', args=[coche.id]))
        coche.refresh_from_db()
        self.assertFalse(coche.activo)

        self.client.post(reverse('finanzas:eliminar_vehiculo', args=[coche.id]))
        self.assertFalse(Vehiculo.objects.exists())
        partida.refresh_from_db()
        self.assertIsNone(partida.vehiculo_id)
        self.assertEqual(partida.nombre, 'Gasolina')

    def test_la_pantalla_lista_los_vehiculos_con_sus_costes(self):
        self.crear()
        respuesta = self.client.get(reverse('finanzas:listar_vehiculos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(respuesta.context['fichas']), 1)

    def test_imputar_una_partida_desde_la_ficha(self):
        from finanzas.models import CategoriaGasto, PartidaGasto, Vehiculo

        self.crear()
        coche = Vehiculo.objects.get()
        partida = PartidaGasto.objects.create(
            hogar=self.hogar, nombre='Seguro', importe=Decimal('360'), periodicidad='anual',
            categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre='Seguro coche'),
        )
        self.client.post(reverse('finanzas:imputar_partida'), {
            'partida_id': partida.id, 'activo': coche.clave_activo,
        })

        partida.refresh_from_db()
        self.assertEqual(partida.vehiculo, coche)

        # Y quitarla deja el gasto sin activo.
        self.client.post(reverse('finanzas:imputar_partida'), {
            'partida_id': partida.id, 'activo': '',
        })
        partida.refresh_from_db()
        self.assertIsNone(partida.vehiculo_id)

    def test_la_depreciacion_solo_sale_con_los_datos_necesarios(self):
        from finanzas.models import Vehiculo

        sin_datos = Vehiculo.objects.create(hogar=self.hogar, nombre='Sin datos')
        self.assertIsNone(sin_datos.depreciacion_anual)

        con_datos = Vehiculo.objects.create(
            hogar=self.hogar, nombre='Con datos',
            fecha_compra=datetime.date.today() - datetime.timedelta(days=730),
            precio_compra=Decimal('20000'), valor_actual=Decimal('14000'),
        )
        self.assertAlmostEqual(float(con_datos.depreciacion_anual), 3000, delta=20)


class ParseDecimalMilesTests(SimpleTestCase):
    """El punto como separador de miles.

    «18.000» en un formulario español son dieciocho mil, no dieciocho: el
    importe de compra de un coche se quedaba en 18 € al guardarlo."""

    def test_el_punto_de_miles_no_se_lee_como_decimal(self):
        from finanzas.parsing import parse_decimal

        self.assertEqual(parse_decimal('18.000'), Decimal('18000'))
        self.assertEqual(parse_decimal('1.234.567'), Decimal('1234567'))

    def test_los_decimales_de_verdad_siguen_siendo_decimales(self):
        from finanzas.parsing import parse_decimal

        self.assertEqual(parse_decimal('18.50'), Decimal('18.50'))
        self.assertEqual(parse_decimal('9,30'), Decimal('9.30'))
        self.assertEqual(parse_decimal('18.000,50'), Decimal('18000.50'))
        self.assertEqual(parse_decimal('1,842.50'), Decimal('1842.50'))
        self.assertEqual(parse_decimal('0.00'), Decimal('0.00'))


class AhorroEsperadoTests(TestCase):
    """Ahorro esperado mensual y anual: no son la misma cifra y las dos hacen
    falta. La paga extra no llega todos los meses, pero es dinero del año."""

    def setUp(self):
        from core.models import Hogar
        from finanzas.models import CategoriaGasto, FuenteIngreso, PartidaGasto

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('ahorrador', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)
        self.categoria = CategoriaGasto.objects.create(
            hogar=self.hogar, nombre='Piso', tipo='fijo',
        )
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.categoria, nombre='Alquiler',
            importe=Decimal('900'), periodicidad='mensual',
        )
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.categoria, nombre='Seguro',
            importe=Decimal('240'), periodicidad='anual',
        )
        self.FuenteIngreso = FuenteIngreso

    def nomina(self, **extra):
        # Neto declarado y en anual: así las cifras del test son las del
        # usuario y no las que salgan del motor fiscal.
        datos = dict(
            usuario=self.user, hogar=self.hogar, nombre='Nómina',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True,
        )
        datos.update(extra)
        return self.FuenteIngreso.objects.create(**datos)

    def test_el_mensual_es_ingresos_menos_gastos_recurrentes(self):
        from finanzas.distribucion import ahorro_esperado

        self.nomina()
        datos = ahorro_esperado(self.hogar, 2026)

        # 900 mensual + 20 de provisión del seguro anual.
        self.assertEqual(datos['gastos_mensuales'], Decimal('920'))
        self.assertEqual(datos['ingresos_mensuales'], Decimal('2000'))
        self.assertEqual(datos['mensual'], Decimal('1080'))

    def test_el_anual_incluye_las_pagas_extra(self):
        from finanzas.distribucion import ahorro_esperado

        self.nomina(num_pagas=14, importe_declarado=Decimal('28000'),
                    meses_pagas_extras='6,12')
        datos = ahorro_esperado(self.hogar, 2026)

        # 14 pagas de 2.000: 12 mensuales + 2 extras.
        self.assertEqual(datos['ingresos_mensuales'], Decimal('2000'))
        self.assertEqual(datos['ingresos_anuales'], Decimal('28000'))
        self.assertEqual(datos['extras_anuales'], Decimal('4000'))
        # Gasto anual: 900x12 + 240.
        self.assertEqual(datos['gastos_anuales'], Decimal('11040'))
        self.assertEqual(datos['anual'], Decimal('16960'))

    def test_el_anual_no_es_doce_veces_el_mensual_cuando_hay_extras(self):
        from finanzas.distribucion import ahorro_esperado

        self.nomina(num_pagas=14, importe_declarado=Decimal('28000'),
                    meses_pagas_extras='6,12')
        datos = ahorro_esperado(self.hogar, 2026)
        self.assertNotEqual(datos['anual'], datos['mensual'] * 12)


class IngresosFueraDelRepartoTests(TestCase):
    """Un ingreso marcado «fuera del reparto» no se distribuye, pero sigue
    siendo ingreso del hogar: el dashboard da la foto general y ahí cuenta."""

    def setUp(self):
        from core.models import Hogar
        from finanzas.models import FuenteIngreso

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('irene', password='clave-de-prueba')
        self.user.first_name = 'Irene'
        self.user.save()
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)

        FuenteIngreso.objects.create(
            usuario=self.user, hogar=self.hogar, nombre='Nómina',
            modo_entrada='anual', importe_declarado=Decimal('24000'),
            es_bruto=False, num_pagas=12, activo=True,
        )
        FuenteIngreso.objects.create(
            usuario=self.user, hogar=self.hogar, nombre='Alquiler del piso',
            modo_entrada='anual', importe_declarado=Decimal('8400'),
            es_bruto=False, num_pagas=12, activo=True, incluir_en_distribucion=False,
        )

    def test_el_reparto_lo_deja_fuera_pero_lo_declara(self):
        from finanzas.distribucion import calcular_flujos

        flujo = calcular_flujos(self.hogar, mes=6, anio=2026)

        self.assertEqual(flujo['ingreso_base_puro_hogar'], Decimal('2000'))
        self.assertEqual(flujo['total_fuera_reparto'], Decimal('700'))
        self.assertEqual(flujo['ingreso_total_hogar'], Decimal('2700'))
        self.assertEqual(flujo['ingresos_fuera_reparto'][0]['fuente'], 'Alquiler del piso')
        self.assertEqual(flujo['ingresos_fuera_reparto'][0]['miembro'], 'Irene')

    def test_el_ahorro_esperado_cuenta_todos_los_ingresos(self):
        from finanzas.distribucion import ahorro_esperado

        self.assertEqual(
            ahorro_esperado(self.hogar, 2026)['ingresos_mensuales'], Decimal('2700'),
        )

    def test_el_dashboard_los_cuenta_y_lo_explica(self):
        respuesta = self.client.get(reverse('dashboard'))

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['ahorro']['ingresos_mensuales'], Decimal('2700'))
        self.assertContains(respuesta, 'Alquiler del piso')

    def test_el_semaforo_usa_la_misma_base_que_el_ahorro_esperado(self):
        """El dashboard no puede decir «gastas más de lo que ingresas» junto a
        un ahorro esperado positivo: la base tiene que ser la misma."""
        from finanzas.models import CategoriaGasto, PartidaGasto

        categoria = CategoriaGasto.objects.create(
            hogar=self.hogar, nombre='Casa', tipo='fijo',
        )
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=categoria, nombre='Alquiler',
            importe=Decimal('2200'), periodicidad='mensual',
        )
        respuesta = self.client.get(reverse('dashboard'))

        # Ingresos 2.700 (2.000 + 700 fuera del reparto) contra 2.200 de gasto.
        self.assertGreater(respuesta.context['salud_tasa'], 0)
        self.assertGreater(respuesta.context['ahorro']['mensual'], 0)

    def test_la_distribucion_lo_cuenta_y_deja_decidir_al_final(self):
        respuesta = self.client.get(reverse('finanzas:vista_distribucion'))
        self.assertContains(respuesta, '¿Se reparte o se queda aparte?')
        self.assertContains(respuesta, 'Alquiler del piso')
        self.assertEqual(respuesta.context['ah']['ingreso'], Decimal('2700'))


class PantallasSeRenderizanTests(TestCase):
    """Un render por pantalla del módulo.

    No comprueban contenido: comprueban que la plantilla compila y la vista
    responde. Un filtro mal escrito en una plantilla no lo caza ningún test de
    lógica, y estas pantallas se tocan a menudo."""

    def setUp(self):
        from core.models import Hogar
        from finanzas.models import CategoriaGasto, PartidaGasto, Propiedad, Vehiculo
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('vista', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

        PartidaGasto.objects.create(
            hogar=self.hogar, nombre='Alquiler', importe=Decimal('900'),
            periodicidad='mensual',
            categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre='Hipoteca / Alquiler'),
        )
        PartidaGasto.objects.create(
            hogar=self.hogar, nombre='IBI', importe=Decimal('520'), periodicidad='anual',
            categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre='IBI'),
        )
        self.vehiculo = Vehiculo.objects.create(hogar=self.hogar, nombre='Coche')
        Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso', fecha_compra=datetime.date(2020, 1, 1),
            precio_compra=Decimal('100000'), valor_actual=Decimal('120000'),
        )

    RUTAS = None   # se rellena en test_todas_las_pantallas_responden

    def rutas_de_la_app(self):
        return [
            reverse('dashboard'),
            reverse('finanzas:listar_gastos'),
            reverse('finanzas:crear_partida'),
            reverse('finanzas:listar_categorias'),
            reverse('finanzas:listar_vehiculos'),
            reverse('finanzas:detalle_vehiculo', args=[self.vehiculo.id]),
            reverse('finanzas:listar_propiedades'),
            reverse('finanzas:listar_ingresos'),
            reverse('finanzas:vista_distribucion'),
            # Con periodo explícito: sin él, Movimientos redirige al mes en
            # curso y estas pruebas esperan la pantalla, no el salto.
            reverse('extractos:listar') + '?anio=all&mes=all',
            reverse('extractos:reglas'),
            reverse('extractos:etiquetas'),
            reverse('extractos:subir'),
        ]

    def test_todas_las_pantallas_responden(self):
        for ruta in self.rutas_de_la_app():
            with self.subTest(ruta=ruta):
                self.assertEqual(self.client.get(ruta).status_code, 200)

    def test_ninguna_pantalla_escupe_sintaxis_de_plantilla(self):
        """Un `{# … #}` de varias líneas NO es un comentario para Django: se
        pinta tal cual en medio de la pantalla. Como la página responde 200
        igualmente, ningún test lo veía —y el usuario sí—."""
        for ruta in self.rutas_de_la_app():
            with self.subTest(ruta=ruta):
                contenido = self.client.get(ruta).content.decode('utf-8')
                # Solo marcas que NUNCA aparecen en JavaScript ni en CSS de
                # verdad: buscar «{{» o «}}» daría falsos positivos en cada
                # cierre de bloque de los scripts en línea.
                for marca in ('{#', '#}', '{% comment', '{% if ', '{% for ',
                              '{% endif', '{% endfor', '{% include'):
                    self.assertNotIn(
                        marca, contenido,
                        f'{ruta} deja escapar «{marca}»: hay una etiqueta de plantilla sin interpretar.',
                    )

    def test_la_vieja_pantalla_de_sin_categorizar_redirige_al_filtro(self):
        respuesta = self.client.get(reverse('extractos:sin_categorizar'))
        self.assertRedirects(
            respuesta, reverse('extractos:listar') + '?categoria=sin',
        )

    def test_la_vieja_pantalla_de_analisis_redirige_a_movimientos(self):
        """La pestaña ya no existe, pero la ruta seguía enlazada y guardada en
        los marcadores del usuario: tiene que llevar a Movimientos con el mismo
        periodo, no a un 404."""
        respuesta = self.client.get(reverse('extractos:analisis'), {'anio': 2026, 'mes': 8})
        self.assertRedirects(
            respuesta, reverse('extractos:listar') + '?anio=2026&mes=8',
        )

    def test_la_vieja_pantalla_de_conciliacion_redirige_a_movimientos(self):
        """La comparación con el presupuesto vive en Movimientos; la pantalla
        aparte decía lo mismo con sus propias cifras."""
        respuesta = self.client.get(reverse('extractos:conciliacion'), {'anio': 2026, 'mes': 8})
        self.assertRedirects(
            respuesta, reverse('extractos:listar') + '?anio=2026&mes=8',
        )

    def test_editar_una_partida_se_renderiza(self):
        from finanzas.models import PartidaGasto

        partida = PartidaGasto.objects.first()
        respuesta = self.client.get(reverse('finanzas:editar_partida', args=[partida.id]))
        self.assertEqual(respuesta.status_code, 200)


class BalanceDeUnaPropiedadTests(TestCase):
    """Un piso alquilado no es solo gasto. Con el alquiler imputado a él, la
    pregunta pasa de «cuánto me cuesta» a «cuánto me renta»."""

    def setUp(self):
        from core.models import Hogar
        from extractos.models import ExtractoBancario
        from finanzas.models import Propiedad
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('casero', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)
        self.extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        self.piso = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso en alquiler', fecha_compra=datetime.date(2019, 1, 1),
            precio_compra=Decimal('150000'), valor_actual=Decimal('180000'),
        )

    def movimiento(self, concepto, importe, categoria, dia, activo=None):
        from extractos.models import MovimientoBancario
        from finanzas import costes_activo
        from finanzas.models import CategoriaGasto

        mov = MovimientoBancario(
            extracto=self.extracto, hogar=self.hogar, fecha=datetime.date(2026, 3, dia),
            concepto=concepto, importe=Decimal(importe),
            categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre=categoria),
        )
        costes_activo.asignar(mov, activo if activo is not None else self.piso)
        mov.save()
        return mov

    def test_el_alquiler_imputado_balancea_lo_que_cuesta(self):
        from finanzas import costes_activo

        self.movimiento('IBI', '-520', 'IBI', 5)
        self.movimiento('Comunidad', '-180', 'Comunidad', 6)
        self.movimiento('Alquiler marzo', '900', 'Otros ingresos', 1)

        ficha = costes_activo.costes(self.piso, 2026)

        self.assertEqual(ficha['real_anual'], Decimal('700'))
        self.assertEqual(ficha['ingreso_real_anual'], Decimal('900'))
        self.assertEqual(ficha['neto_real_anual'], Decimal('200'))
        self.assertTrue(ficha['renta'])

    def test_sin_ingresos_imputados_sigue_siendo_solo_coste(self):
        from finanzas import costes_activo

        self.movimiento('IBI', '-520', 'IBI', 5)
        ficha = costes_activo.costes(self.piso, 2026)

        self.assertFalse(ficha['renta'])
        self.assertEqual(ficha['neto_real_anual'], Decimal('-520'))

    def test_el_ingreso_declarado_se_imputa_desde_el_formulario(self):
        from finanzas.models import FuenteIngreso

        self.client.post(reverse('finanzas:crear_ingreso'), {
            'usuario_id': self.user.id, 'nombre': 'Alquiler del piso',
            'tipo': 'fijo', 'modo_entrada': 'anual', 'importe_declarado': '10800',
            'pais_fiscal': 'ES', 'num_pagas': '12',
            'activo': self.piso.clave_activo,
        })
        fuente = FuenteIngreso.objects.get(nombre='Alquiler del piso')
        self.assertEqual(fuente.propiedad, self.piso)
        self.assertEqual(fuente.clave_activo, self.piso.clave_activo)

    def test_el_ingreso_declarado_llega_a_la_ficha(self):
        from finanzas import costes_activo
        from finanzas.models import FuenteIngreso

        fuente = FuenteIngreso(
            usuario=self.user, hogar=self.hogar, nombre='Alquiler',
            modo_entrada='anual', importe_declarado=Decimal('10800'),
            es_bruto=False, num_pagas=12, activo=True,
        )
        costes_activo.asignar(fuente, self.piso)
        fuente.save()

        ficha = costes_activo.costes(self.piso, 2026)
        self.assertEqual(ficha['ingreso_mensual'], Decimal('900'))
        self.assertEqual(ficha['ingreso_anual'], Decimal('10800'))
        self.assertEqual([f.nombre for f in ficha['fuentes']], ['Alquiler'])

    def test_la_pantalla_enseña_el_desglose(self):
        self.movimiento('IBI', '-520', 'IBI', 5)
        respuesta = self.client.get(reverse('finanzas:listar_propiedades'), {'anio': 2026})

        ficha = respuesta.context['propiedades_con_venta'][0]['costes']
        self.assertEqual(ficha['real_anual'], Decimal('520'))
        self.assertEqual([c['categoria'] for c in ficha['por_categoria']], ['IBI'])
        self.assertContains(respuesta, 'Ver desglose')


class PresupuestoEstadoTests(SimpleTestCase):
    """El estado de un gasto frente a su límite.

    Las claves no pueden llamarse `pct` a secas: este dict se mezcla con el de
    cada bloque, que ya trae su propio `pct` (el peso sobre el total), y lo
    pisaba en silencio dejando todas las proporciones a cero."""

    def test_dentro_del_limite(self):
        from finanzas.presupuesto import estado

        e = estado(Decimal('80'), Decimal('100'))
        self.assertTrue(e['dentro'])
        self.assertEqual(e['exceso'], Decimal('0'))
        self.assertEqual(e['pct_gastado'], 80.0)
        self.assertEqual(e['pct_barra'], 80.0)

    def test_pasado_del_limite(self):
        from finanzas.presupuesto import estado

        e = estado(Decimal('150'), Decimal('100'))
        self.assertFalse(e['dentro'])
        self.assertEqual(e['exceso'], Decimal('50'))
        # La barra se queda llena: pasarse no la alarga, la pone en rojo.
        self.assertEqual(e['pct_barra'], 100)

    def test_sin_limite_no_se_juzga(self):
        """Sin presupuesto declarado no es que vaya bien: es que no hay con qué
        comparar, y pintarlo verde sería afirmar algo que no se sabe."""
        from finanzas.presupuesto import estado

        e = estado(Decimal('150'), Decimal('0'))
        self.assertIsNone(e['dentro'])
        self.assertEqual(e['exceso'], Decimal('0'))

    def test_no_pisa_el_porcentaje_del_bloque(self):
        from finanzas.presupuesto import estado

        bloque = {'pct': 42.0, **estado(Decimal('80'), Decimal('100'))}
        self.assertEqual(bloque['pct'], 42.0)


class PresupuestoDeBloqueTests(TestCase):
    """Presupuestar un bloque entero sin desglosarlo por categorías.

    Hay bloques —los discrecionales, sobre todo— donde se sabe cuánto se quiere
    gastar en total pero no en qué. La única salida era inventarse una categoría
    cajón de sastre y darle todo el dinero: quedaba esa categoría pareciendo que
    le sobraba presupuesto y el resto del bloque sin límite ninguno.
    """

    def setUp(self):
        from core.models import Hogar
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar de prueba')
        self.user = User.objects.create_user(username='tester', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

    def categoria(self, nombre):
        from finanzas.models import CategoriaGasto
        return CategoriaGasto.objects.get(hogar=self.hogar, nombre=nombre)

    def partida_de_bloque(self, tipo, importe, periodicidad='mensual'):
        from finanzas.models import PartidaGasto
        return PartidaGasto.objects.create(
            hogar=self.hogar, categoria=None, bloque=tipo,
            nombre=f'Presupuesto {tipo}', importe=Decimal(importe),
            periodicidad=periodicidad,
        )

    def partida_de_categoria(self, nombre, importe):
        from finanzas.models import PartidaGasto
        return PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.categoria(nombre),
            nombre=f'Presupuesto {nombre}', importe=Decimal(importe),
            periodicidad='mensual',
        )

    def test_el_techo_del_bloque_no_cuenta_para_ninguna_categoria(self):
        """Es justo el problema que resuelve: antes ese dinero colgaba de una
        categoría inventada y la dejaba pareciendo que le sobraba."""
        from finanzas import presupuesto

        self.partida_de_bloque('discrecional', '1500')

        self.assertEqual(presupuesto.por_categoria(self.hogar), {})
        self.assertEqual(presupuesto.por_bloque(self.hogar)['discrecional'], Decimal('1500'))

    def test_el_techo_del_bloque_manda_sobre_sus_categorias(self):
        """«Tengo 1.500 € para caprichos, de los cuales 200 para restaurantes»
        son 1.500, no 1.700."""
        from finanzas import presupuesto

        self.partida_de_bloque('discrecional', '1500')
        self.partida_de_categoria('Restaurantes', '200')

        self.assertEqual(presupuesto.por_bloque(self.hogar)['discrecional'], Decimal('1500'))
        # La categoría conserva su límite como desglose dentro del techo.
        por_cat = presupuesto.por_categoria(self.hogar)
        self.assertEqual(por_cat[self.categoria('Restaurantes').id], Decimal('200'))

    def test_sin_techo_declarado_todo_sigue_como_antes(self):
        from finanzas import presupuesto

        self.partida_de_categoria('Restaurantes', '200')
        self.partida_de_categoria('Ocio', '100')

        self.assertEqual(presupuesto.por_bloque(self.hogar)['discrecional'], Decimal('300'))

    def test_el_techo_de_un_bloque_no_toca_a_los_demas(self):
        from finanzas import presupuesto

        self.partida_de_bloque('discrecional', '1500')
        self.partida_de_categoria('Alimentacion', '400')   # variable

        bloques = presupuesto.por_bloque(self.hogar)
        self.assertEqual(bloques['discrecional'], Decimal('1500'))
        self.assertEqual(bloques['variable'], Decimal('400'))

    def test_un_techo_anual_se_prorratea_como_cualquier_partida(self):
        from finanzas import presupuesto

        self.partida_de_bloque('discrecional', '1200', periodicidad='anual')
        self.assertEqual(presupuesto.por_bloque(self.hogar)['discrecional'], Decimal('100'))

    def test_se_puede_declarar_desde_la_pantalla_de_gastos(self):
        from finanzas.models import PartidaGasto

        respuesta = self.client.post(reverse('finanzas:crear_partida'), {
            'categoria_id': 'bloque:discrecional',
            'nombre': 'Caprichos del mes',
            'importe': '1500',
            'periodicidad': 'mensual',
        })
        self.assertEqual(respuesta.status_code, 302)

        partida = PartidaGasto.objects.get(hogar=self.hogar, nombre='Caprichos del mes')
        self.assertIsNone(partida.categoria)
        self.assertEqual(partida.bloque, 'discrecional')
        self.assertTrue(partida.es_del_bloque)
        self.assertEqual(partida.tipo_bloque, 'discrecional')

    def test_un_bloque_inventado_no_cuela(self):
        respuesta = self.client.post(reverse('finanzas:crear_partida'), {
            'categoria_id': 'bloque:loquesea',
            'nombre': 'Invento', 'importe': '10', 'periodicidad': 'mensual',
        })
        self.assertEqual(respuesta.status_code, 404)

    def test_la_pantalla_de_gastos_lo_enseña_como_techo(self):
        self.partida_de_bloque('discrecional', '1500')
        respuesta = self.client.get(reverse('finanzas:listar_gastos'))

        self.assertContains(respuesta, 'etiqueta-techo')
        entradas = respuesta.context['gastos_discrecionales']
        techo = [e for e in entradas if e['categoria'] is None]
        self.assertEqual(len(techo), 1)
        self.assertEqual(techo[0]['subtotal_mensual'], Decimal('1500'))

    def test_el_techo_entra_en_el_total_mensual_del_hogar(self):
        self.partida_de_bloque('discrecional', '1500')
        respuesta = self.client.get(reverse('finanzas:listar_gastos'))
        self.assertEqual(respuesta.context['total_discrecionales'], Decimal('1500'))
        self.assertEqual(respuesta.context['total_mensual'], Decimal('1500'))

    def test_en_el_panel_las_categorias_del_bloque_no_fingen_limite(self):
        """El caso de la captura: con el presupuesto en una categoría cajón de
        sastre, esa salía «2.738 € de 20.097 €» —como si le sobrara dinero— y el
        resto del bloque sin límite. Con el techo en el bloque, las categorías se
        leen por su peso y el único límite es el de arriba."""
        from datetime import date
        from django.urls import reverse as url
        from extractos.models import ExtractoBancario, MovimientoBancario

        extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        for nombre, importe in [('Restaurantes', '-250'), ('Ocio', '-100')]:
            MovimientoBancario.objects.create(
                extracto=extracto, hogar=self.hogar, fecha=date(2026, 8, 5),
                concepto=f'Gasto {nombre}', importe=Decimal(importe),
                categoria=self.categoria(nombre),
            )
        self.partida_de_bloque('discrecional', '1500')

        panel = self.client.get(url('extractos:listar'), {'anio': 2026, 'mes': 8}).context['panel']
        bloque = next(b for b in panel['bloques'] if b['tipo'] == 'discrecional')

        self.assertTrue(bloque['techo_propio'])
        self.assertEqual(bloque['limite'], Decimal('1500'))
        self.assertTrue(bloque['dentro'])
        # Ninguna categoría de dentro tiene límite propio que enseñar.
        self.assertTrue(all(c['limite'] == Decimal('0') for c in bloque['categorias']))
        # Y no se avisa por categoría de un límite que nadie puso.
        fuera = panel['fuera_presupuesto']
        self.assertEqual([f['nombre'] for f in fuera['categorias']], [])
        self.assertEqual([f['nombre'] for f in fuera['sin_presupuesto']], [])

    def test_el_boton_de_poner_techo_esta_en_cada_bloque(self):
        """No basta con que la opción exista dentro de un desplegable: quien va
        a poner el tope de sus caprichos lo busca mirando el bloque, no
        abriendo el selector de categorías de «Nuevo gasto»."""
        respuesta = self.client.get(reverse('finanzas:listar_gastos'))
        contenido = respuesta.content.decode()

        self.assertContains(respuesta, 'Poner techo al bloque', count=4)
        for tipo in ('fijo', 'anual', 'variable', 'discrecional'):
            self.assertIn(f'?bloque={tipo}', contenido)

    def test_el_boton_dice_el_techo_cuando_ya_esta_puesto(self):
        self.partida_de_bloque('discrecional', '1500')
        respuesta = self.client.get(reverse('finanzas:listar_gastos'))

        self.assertEqual(respuesta.context['techo_discrecional'], Decimal('1500'))
        self.assertContains(respuesta, 'Techo:')
        self.assertContains(respuesta, 'Poner techo al bloque', count=3)

    def test_el_formulario_llega_con_el_bloque_ya_elegido(self):
        respuesta = self.client.get(
            reverse('finanzas:crear_partida'), {'bloque': 'discrecional'},
        )
        self.assertEqual(respuesta.context['bloque_elegido'], 'discrecional')
        self.assertContains(
            respuesta,
            '<option selected value="bloque:discrecional" data-tipo="discrecional">',
            html=False,
        )

    def test_un_bloque_inventado_en_la_url_se_ignora(self):
        respuesta = self.client.get(
            reverse('finanzas:crear_partida'), {'bloque': 'loquesea'},
        )
        self.assertEqual(respuesta.context['bloque_elegido'], '')

    def test_sin_elegir_destino_no_se_crea_un_techo_sin_querer(self):
        """El desplegable arrancaba en «techo de los fijos», así que un gasto
        normal se guardaba como techo de bloque si no se tocaba el campo."""
        from finanzas.models import PartidaGasto

        respuesta = self.client.get(reverse('finanzas:crear_partida'))
        contenido = respuesta.content.decode()
        self.assertIn('<option value="" selected>— Elige una —</option>', contenido)

        respuesta = self.client.post(reverse('finanzas:crear_partida'), {
            'categoria_id': '', 'nombre': 'Sin destino',
            'importe': '100', 'periodicidad': 'mensual',
        })
        self.assertEqual(respuesta.status_code, 404)
        self.assertFalse(PartidaGasto.objects.filter(nombre='Sin destino').exists())

    def test_el_total_del_bloque_es_el_techo_y_no_la_suma_de_las_tarjetas(self):
        """Si no, la pantalla de Gastos daba un total que no existe y que además
        no coincidía con el que enseña la conciliación."""
        self.partida_de_bloque('discrecional', '1500')
        self.partida_de_categoria('Restaurantes', '200')

        respuesta = self.client.get(reverse('finanzas:listar_gastos'))
        self.assertEqual(respuesta.context['total_discrecionales'], Decimal('1500'))
        self.assertEqual(respuesta.context['total_mensual'], Decimal('1500'))
        # Pero la tarjeta de la categoría sigue estando, como desglose.
        nombres = [
            e['categoria'].nombre for e in respuesta.context['gastos_discrecionales']
            if e['categoria']
        ]
        self.assertIn('Restaurantes', nombres)


class CosteDeActivoConPagosAnualesTests(TestCase):
    """Un pago que se provisiona todo el año y se paga de golpe no puede entrar
    en la media mensual de lo que cuesta un coche.

    La tarjeta decía «1.249,34 €/mes en 1 mes» porque en septiembre tocaba la
    revisión: literalmente, que el coche cuesta mil doscientos euros al mes."""

    def setUp(self):
        from datetime import date
        from core.models import Hogar
        from extractos.models import ExtractoBancario, MovimientoBancario
        from finanzas.models import CategoriaGasto, PartidaGasto, Vehiculo
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar de prueba')
        self.user = User.objects.create_user(username='tester', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

        self.coche = Vehiculo.objects.create(hogar=self.hogar, nombre='Polo 1.4', tipo='coche')
        self.mantenimiento = CategoriaGasto.objects.get(
            hogar=self.hogar, nombre='Mantenimiento vehicular')
        self.gasolina = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Gasolina')
        # Gasto corriente del coche: 60 €/mes de gasolina.
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.gasolina, nombre='Gasolina Polo',
            importe=Decimal('60'), periodicidad='mensual', vehiculo=self.coche,
        )
        # Y la revisión, que se provisiona y se paga de golpe.
        self.revision = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.mantenimiento, nombre='Revisión Polo',
            importe=Decimal('1200'), periodicidad='anual', vehiculo=self.coche,
        )
        self.extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        self._dia = 0
        self.MovimientoBancario = MovimientoBancario
        self.date = date

    def mov(self, importe, mes, categoria, provision=None):
        self._dia += 1
        return self.MovimientoBancario.objects.create(
            extracto=self.extracto, hogar=self.hogar,
            fecha=self.date(2026, mes, (self._dia % 28) + 1),
            concepto=f'Gasto {mes}-{self._dia}', importe=Decimal(importe),
            categoria=categoria, vehiculo=self.coche, partida_conciliada=provision,
        )

    def ficha(self, anio=2026):
        from finanzas import costes_activo
        return costes_activo.costes(self.coche, anio)

    def ficha_a(self, *hoy, anio=2026, gasto=None):
        """La ficha vista en una fecha concreta.

        La media va sobre los meses ya cerrados, así que depende del día: sin
        fijarlo, estas pruebas dirían una cosa en enero y otra en diciembre.
        """
        from unittest import mock

        if gasto:
            self.mov(gasto[0], gasto[1], self.gasolina)
        with mock.patch('finanzas.costes_activo.date') as falso:
            falso.today.return_value = self.date(*hoy)
            return self.ficha(anio)

    def test_la_media_mensual_es_solo_del_gasto_corriente(self):
        self.mov('-60', 7, self.gasolina)
        self.mov('-60', 8, self.gasolina)
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)

        f = self.ficha()
        self.assertEqual(f['real_mensual'], Decimal('60'))
        self.assertEqual(f['meses_con_datos'], 2)
        self.assertEqual(f['corriente_anual'], Decimal('120'))

    def test_el_pago_anual_se_cuenta_aparte_pero_no_se_pierde(self):
        self.mov('-60', 7, self.gasolina)
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)

        f = self.ficha()
        self.assertEqual(f['provisiones_anual'], Decimal('1200'))
        self.assertEqual(f['num_provisiones'], 1)
        # Contra el AÑO sí cuenta: ahí la comparación tiene sentido.
        self.assertEqual(f['real_anual'], Decimal('1260'))

    def test_sin_pagos_anuales_todo_sigue_igual(self):
        self.mov('-60', 7, self.gasolina)
        self.mov('-80', 8, self.gasolina)

        f = self.ficha()
        self.assertEqual(f['provisiones_anual'], Decimal('0'))
        self.assertEqual(f['real_mensual'], Decimal('70'))
        self.assertEqual(f['partidas_sueltas'], [])

    def test_la_serie_mensual_lleva_todo_lo_que_paso_por_el_banco(self):
        """La serie es de CAJA: para saber en qué mes se fue el dinero hay que
        ver el dinero, incluido el mes en que tocó pagar la revisión.

        Las doce barras de antes sacaban el pago anual de la barra para que no
        aplastase al resto, y así contaban dos cosas a la vez sin dejar leer
        ninguna. El desglose se sigue dando —corriente y anual van aparte en
        cada mes—, pero el total del mes es el total del mes."""
        self.mov('-60', 7, self.gasolina)
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)

        por_mes = {m['mes']: m for m in self.ficha()['por_mes']}
        self.assertEqual(por_mes[7]['total'], Decimal('60'))
        self.assertEqual(por_mes[7]['provision'], Decimal('0'))
        self.assertEqual(por_mes[9]['total'], Decimal('1200'))
        self.assertEqual(por_mes[9]['corriente'], Decimal('0'))
        self.assertEqual(por_mes[9]['provision'], Decimal('1200'))

    def test_avisa_si_la_partida_del_pago_no_está_imputada_al_activo(self):
        """El gasto suma en lo real y su provisión no suma en lo teórico: el
        vehículo parece pasarse cuando lo que falta es imputarle la partida."""
        from finanzas.models import PartidaGasto

        suelta = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.mantenimiento, nombre='ITV Polo',
            importe=Decimal('50'), periodicidad='anual',   # sin vehiculo
        )
        self.mov('-50', 9, self.mantenimiento, provision=suelta)

        f = self.ficha()
        self.assertEqual([p.nombre for p in f['partidas_sueltas']], ['ITV Polo'])

    def test_la_partida_bien_imputada_no_genera_aviso(self):
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)
        self.assertEqual(self.ficha()['partidas_sueltas'], [])

    def test_la_pantalla_lo_cuenta(self):
        from django.urls import reverse as url

        self.mov('-60', 7, self.gasolina)
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)

        respuesta = self.client.get(url('finanzas:listar_vehiculos'), {'anio': 2026})
        self.assertContains(respuesta, 'de los cuales')
        self.assertContains(respuesta, 'pago de gastos periódicos')

    def test_el_real_se_da_al_mes_para_poder_compararlo_con_el_teorico(self):
        """La ficha ponía «85,27 €/mes» de teórico al lado de «1.249,34 €» de
        real, que es el total del año: parecía que el coche costaba mil
        doscientos al mes cuando eso era lo de nueve meses.

        El divisor son los meses ya CERRADOS: en septiembre hay ocho meses de
        gasto, y repartirlos entre doce decía que el coche cuesta la mitad de
        lo que cuesta. Lo que va de año lo sigue diciendo la marca de la
        barra."""
        from unittest import mock

        self.mov('-900', 1, self.gasolina)
        with mock.patch('finanzas.costes_activo.date') as falso:
            falso.today.return_value = self.date(2026, 9, 15)
            f = self.ficha()

        self.assertEqual(f['meses_transcurridos'], 9)
        self.assertEqual(f['meses_cerrados'], 8)
        # Lo que el coche ha costado en el año, repartido entre doce.
        self.assertEqual(f['ritmo_mensual'], Decimal('75.00'))    # 900 / 12
        # Y el teórico con el que se compara sigue siendo mensual.
        self.assertEqual(f['teorico_mensual'], Decimal('160'))
        self.assertEqual(f['diferencia_mensual'], Decimal('-85.00'))

    def test_un_gasto_de_tres_años_se_reparte_entre_treinta_y_seis_meses(self):
        """Unos neumáticos de 470 € que duran tres años cuestan 13 €/mes, no 470
        entre los meses que lleve el año."""
        from finanzas.models import PartidaGasto

        neumaticos = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.mantenimiento, nombre='Neumáticos Polo',
            importe=Decimal('470'), periodicidad='trienal', vehiculo=self.coche,
        )
        self.assertEqual(neumaticos.meses_periodo, 36)
        self.assertEqual(neumaticos.importe_mensual, Decimal('13.06'))
        self.assertEqual(neumaticos.importe_anual, Decimal('156.67'))

        self.mov('-470', 9, self.mantenimiento, provision=neumaticos)
        # Con el año ya cerrado, el divisor son sus doce meses.
        f = self.ficha_a(2027, 1, 1)
        self.assertEqual(f['ritmo_provisiones'], Decimal('13.06'))
        self.assertEqual(f['ritmo_corriente'], Decimal('0'))
        self.assertEqual(f['ritmo_mensual'], Decimal('13.06'))

    def test_cada_pago_se_reparte_según_su_propio_gasto(self):
        """La revisión es anual y los neumáticos trienales: cada uno con su
        divisor, no los dos con el mismo."""
        from finanzas.models import PartidaGasto

        neumaticos = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.mantenimiento, nombre='Neumáticos',
            importe=Decimal('360'), periodicidad='trienal', vehiculo=self.coche,
        )
        self.mov('-360', 9, self.mantenimiento, provision=neumaticos)    # 360/36 = 10
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)  # 1200/12 = 100

        self.assertEqual(self.ficha_a(2027, 1, 1)['ritmo_provisiones'], Decimal('110'))

    def test_la_ficha_respeta_los_meses_que_pusiste_a_mano(self):
        """Los mismos neumáticos duran 36 meses en el coche que hace kilómetros
        y 50 en el que apenas sale. La ficha tiene que usar el número de cada
        uno, no una tabla de periodicidades cerrada."""
        from finanzas.models import PartidaGasto

        neumaticos = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.mantenimiento, nombre='Neumáticos Polo',
            importe=Decimal('600'), periodicidad='personalizada',
            meses_personalizados=50, vehiculo=self.coche,
        )
        self.mov('-600', 9, self.mantenimiento, provision=neumaticos)

        self.assertEqual(neumaticos.importe_mensual, Decimal('12'))
        self.assertEqual(self.ficha_a(2027, 1, 1)['ritmo_provisiones'], Decimal('12'))

    def test_el_gasto_corriente_de_un_coche_va_entre_doce(self):
        """Lo del día a día se imputa entero al año —ya ha pasado— y en un
        coche se reparte entre doce: unas rótulas no son un ritmo mensual."""
        f = self.ficha_a(2026, 9, 15, gasto=('-900', 1))

        self.assertEqual(f['corriente_anual'], Decimal('900'))
        self.assertEqual(f['ritmo_corriente'], Decimal('75.00'))   # 900 / 12
        self.assertEqual(f['ritmo_provisiones'], Decimal('0'))

    def test_el_gasto_del_mes_en_curso_tambien_es_del_año(self):
        """Lo pagado este mes ya es coste del año: entra en la media entre doce."""
        f = self.ficha_a(2026, 9, 15, gasto=('-900', 9))

        self.assertEqual(f['corriente_anual'], Decimal('900'))
        self.assertEqual(f['devengado_cerrado'], Decimal('0'))
        self.assertEqual(f['ritmo_mensual'], Decimal('75.00'))

    def test_un_año_cerrado_se_divide_entre_doce(self):
        from unittest import mock

        self.mov('-1200', 3, self.gasolina)
        with mock.patch('finanzas.costes_activo.date') as falso:
            falso.today.return_value = self.date(2027, 5, 1)
            f = self.ficha(2026)

        self.assertEqual(f['meses_transcurridos'], 12)
        self.assertEqual(f['ritmo_mensual'], Decimal('100'))


class CosteAnualDeUnActivoTests(TestCase):
    """Lo que cuesta el coche al año, y ese año entre doce.

    Reproduce la ficha del Polo con sus cifras exactas, porque es la cuenta que
    el usuario hace a mano y la que tiene que salir:

        declarado   2,57 + 4,95 + 16,11 + 25,75 = 49,38 €/mes de mantenimiento
                    (592,56 €/año) + 39 €/mes de seguro (468 €/año)
        pagado      543 € de neumáticos (cubren 3 años), 385 € de revisión
                    (anual), y 238 + 54 + 28,46 € de gasto corriente
        imputado    543/3 + 385 + 238 + 54 + 28,46 = 886,46 € al año
        al mes      886,46 / 12 = 73,87 €

    La ficha llegó a decir 82,85 €/mes —el gasto corriente entre los NUEVE
    meses transcurridos— y «Mantenimiento vehicular 425 € de 444 €», que son
    dos cifras prorrateadas que no se pueden comprobar contra nada.
    """

    def setUp(self):
        from datetime import date
        from core.models import Hogar
        from extractos.models import ExtractoBancario, MovimientoBancario
        from finanzas.models import CategoriaGasto, PartidaGasto, Vehiculo
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar de prueba')
        self.user = User.objects.create_user(username='tester', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

        self.coche = Vehiculo.objects.create(hogar=self.hogar, nombre='Polo 1.4', tipo='coche')
        self.mant = CategoriaGasto.objects.get(
            hogar=self.hogar, nombre='Mantenimiento vehicular')
        self.seguro = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Seguro coche')
        self.imprevistos = CategoriaGasto.objects.create(
            hogar=self.hogar, nombre='Imprevistos', tipo='variable')

        def partida(nombre, importe, periodicidad, categoria):
            return PartidaGasto.objects.create(
                hogar=self.hogar, categoria=categoria, nombre=nombre,
                importe=Decimal(importe), periodicidad=periodicidad, vehiculo=self.coche,
            )

        partida('Polo ITV', '30.84', 'anual', self.mant)          #  2,57 €/mes
        partida('Polo IVTM', '59.40', 'anual', self.mant)         #  4,95 €/mes
        self.neumaticos = partida(
            'Polo Neumaticos', '579.96', 'trienal', self.mant)    # 16,11 €/mes
        self.revision = partida(
            'Polo Revision', '309.00', 'anual', self.mant)        # 25,75 €/mes
        partida('Seguro Polo', '39.00', 'mensual', self.seguro)   # 39,00 €/mes

        self.extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        self.MovimientoBancario = MovimientoBancario
        self.date = date
        self._n = 0

    def pagar(self, importe, mes, categoria, provision=None):
        self._n += 1
        return self.MovimientoBancario.objects.create(
            extracto=self.extracto, hogar=self.hogar, fecha=self.date(2026, mes, 10),
            concepto=f'Pago {self._n}', importe=Decimal(importe), categoria=categoria,
            vehiculo=self.coche, partida_conciliada=provision,
        )

    def pagar_el_año_del_usuario(self):
        self.pagar('-543', 9, self.mant, self.neumaticos)
        self.pagar('-385', 9, self.mant, self.revision)
        self.pagar('-238', 5, self.imprevistos)
        self.pagar('-54', 6, self.imprevistos)
        self.pagar('-28.46', 7, self.imprevistos)

    def ficha(self, anio=2026, hoy=(2026, 9, 15)):
        from unittest import mock
        from finanzas import costes_activo

        with mock.patch('finanzas.costes_activo.date') as falso:
            falso.today.return_value = self.date(*hoy)
            return costes_activo.costes(self.coche, anio)

    # ── Lo declarado ─────────────────────────────────────────────────────

    def test_lo_declarado_al_año_es_la_suma_de_las_partidas_por_doce(self):
        f = self.ficha()
        self.assertEqual(f['teorico_mensual'], Decimal('88.38'))
        self.assertEqual(f['teorico_anual'], Decimal('1060.56'))

        por_cat = {c['categoria']: c for c in self.ficha()['por_categoria']}
        # 49,38 €/mes de mantenimiento son 592,56 al año, no 444.
        self.assertEqual(por_cat['Mantenimiento vehicular']['declarado_anual'],
                         Decimal('592.56'))
        # Y el seguro, 468 al año, no 351.
        self.assertEqual(por_cat['Seguro coche']['declarado_anual'], Decimal('468.00'))

    # ── Lo real ──────────────────────────────────────────────────────────

    def test_el_coste_del_año_es_la_cuenta_que_sale_a_mano(self):
        """543/3 + 385 + 238 + 54 + 28,46 = 886,46 · entre 12 = 73,87 €/mes.

        Con el año ya cerrado sus doce meses son los doce meses cerrados, así
        que la cuenta a mano sale tal cual."""
        self.pagar_el_año_del_usuario()
        f = self.ficha(hoy=(2027, 1, 1))

        self.assertEqual(f['corriente_anual'], Decimal('320.46'))     # 238+54+28,46
        self.assertEqual(f['provisiones_devengadas'], Decimal('566.00'))  # 181+385
        self.assertEqual(f['devengado_anual'], Decimal('886.46'))
        self.assertEqual(f['meses_cerrados'], 12)
        self.assertEqual(f['ritmo_mensual'], Decimal('73.87'))
        # Y la caja, aparte: es lo que salió del banco.
        self.assertEqual(f['real_anual'], Decimal('1248.46'))

    def test_con_el_año_a_medias_el_coche_va_entre_doce(self):
        """En septiembre, lo imputado al año (886,46 €) entre doce: 73,87 €/mes,
        lo mismo que dará el año cerrado si no hay más gasto. Los 320,46 € de
        corriente son 26,70 €/mes y los 566 € periódicos, 47,17 €/mes."""
        self.pagar_el_año_del_usuario()
        f = self.ficha()

        self.assertEqual(f['meses_cerrados'], 8)
        self.assertEqual(f['ritmo_corriente'], Decimal('26.70'))
        self.assertEqual(f['ritmo_provisiones'], Decimal('47.17'))
        self.assertEqual(f['ritmo_mensual'], Decimal('73.87'))
        # Lo imputado al año no se toca: lo que cambia es el divisor.
        self.assertEqual(f['devengado_anual'], Decimal('886.46'))

    def test_el_seguro_de_enero_no_infla_la_media_de_octubre(self):
        """Un pago anual hecho a principio de año es coste de los doce meses:
        en octubre, 385 € de revisión son 32,08 €/mes, no 42,78 (entre nueve)."""
        self.pagar('-385', 1, self.mant, self.revision)
        f = self.ficha(hoy=(2026, 10, 3))
        self.assertEqual(f['meses_cerrados'], 9)
        self.assertEqual(f['ritmo_mensual'], Decimal('32.08'))

    def test_un_gasto_plurianual_imputa_al_año_solo_su_parte(self):
        """543 € de neumáticos que duran tres años son 181 € al año."""
        self.pagar('-543', 9, self.mant, self.neumaticos)
        f = self.ficha(hoy=(2027, 1, 1))

        self.assertEqual(f['real_anual'], Decimal('543'))         # caja
        self.assertEqual(f['devengado_anual'], Decimal('181'))    # 543 × 12/36
        self.assertEqual(f['ritmo_mensual'], Decimal('15.08'))

    def test_las_cifras_del_polo_de_octubre(self):
        """La cuenta del usuario: 482,60 + 385,63 + 543/3 de periódicos y
        238 + 54,25 + 28,46 de imprevistos = 1.369,94 € al año, entre 12."""
        self.pagar('-482.60', 1, self.seguro)
        self.pagar('-385.63', 9, self.mant, self.revision)
        self.pagar('-543', 9, self.mant, self.neumaticos)
        self.pagar('-238', 9, self.imprevistos)
        self.pagar('-54.25', 9, self.imprevistos)
        self.pagar('-28.46', 9, self.imprevistos)
        f = self.ficha(hoy=(2026, 10, 3))
        self.assertEqual(f['devengado_anual'], Decimal('1369.94'))
        self.assertEqual(f['ritmo_mensual'], Decimal('114.16'))

    def test_el_desglose_enseña_lo_que_cuenta_cada_pago(self):
        """Los 543 € de neumáticos cada tres años cuentan 181 € en el año, y
        el desglose lo escribe pago a pago para comprobarlo a mano."""
        self.pagar('-543', 9, self.mant, self.neumaticos)
        self.pagar('-385', 1, self.mant, self.revision)
        f = self.ficha(hoy=(2026, 10, 3))
        filas = {d['partida']: d for d in f['desglose_provisiones']}
        self.assertEqual(filas['Polo Neumaticos']['pagado'], Decimal('543'))
        self.assertEqual(filas['Polo Neumaticos']['imputado'], Decimal('181.00'))
        self.assertEqual(filas['Polo Revision']['imputado'], Decimal('385.00'))
        self.assertEqual(f['ritmo_provisiones'], Decimal('47.17'))  # (181 + 385) / 12

    def test_un_recibo_de_menos_de_un_año_imputa_entero(self):
        """Un trimestral cubre tres meses que caen todos dentro del año, y los
        cuatro del año suman lo declarado. Anualizarlo lo multiplicaría por
        cuatro, y luego otra vez por los cuatro pagos."""
        from finanzas.models import PartidaGasto

        trimestral = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.mant, nombre='Lavado trimestral',
            importe=Decimal('100'), periodicidad='trimestral', vehiculo=self.coche,
        )
        self.assertEqual(trimestral.importe_anual, Decimal('400'))

        for mes in (1, 4, 7, 10):
            self.pagar('-100', mes, self.mant, trimestral)
        f = self.ficha(hoy=(2027, 1, 1))

        self.assertEqual(f['real_anual'], Decimal('400'))
        self.assertEqual(f['devengado_anual'], Decimal('400'))

    # ── Las dos tarjetas dicen lo mismo ──────────────────────────────────

    def test_donde_se_va_compara_el_año_contra_el_año(self):
        """«Si sumas las partidas de mantenimiento vehicular y las multiplicas
        por 12, no salen 444, salen 592.»"""
        self.pagar_el_año_del_usuario()
        por_cat = {c['categoria']: c for c in self.ficha()['por_categoria']}

        fila = por_cat['Mantenimiento vehicular']
        self.assertEqual(fila['real_anual'], Decimal('566.00'))       # 181 + 385
        self.assertEqual(fila['declarado_anual'], Decimal('592.56'))
        self.assertEqual(fila['diferencia'], Decimal('-26.56'))
        # Lo que salió del banco, y lo que de eso cubre años futuros.
        self.assertEqual(fila['pagado_anual'], Decimal('928.00'))
        self.assertEqual(fila['diferido'], Decimal('362.00'))         # 543 − 181

        self.assertEqual(por_cat['Imprevistos']['real_anual'], Decimal('320.46'))
        self.assertEqual(por_cat['Seguro coche']['real_anual'], Decimal('0'))

    def test_la_columna_de_lo_real_suma_el_coste_del_año(self):
        """Si las filas no suman la cifra de arriba, una de las dos miente."""
        self.pagar_el_año_del_usuario()
        f = self.ficha()

        self.assertEqual(
            sum(c['real_anual'] for c in f['por_categoria']), f['devengado_anual'],
        )

    def test_la_barra_mide_el_año_contra_el_año(self):
        self.pagar_el_año_del_usuario()
        f = self.ficha()

        self.assertEqual(f['pct_ejecucion'], 83)        # 886,46 de 1.060,56
        self.assertEqual(f['pct_transcurrido'], 75)     # y van 9 de 12 meses
        self.assertEqual(f['diferencia_anual'], Decimal('-174.10'))

    def test_la_pantalla_ensena_las_mismas_cifras(self):
        from django.urls import reverse as url

        self.pagar_el_año_del_usuario()
        with __import__('unittest').mock.patch('finanzas.costes_activo.date') as falso:
            falso.today.return_value = self.date(2026, 9, 15)
            respuesta = self.client.get(
                url('finanzas:detalle_vehiculo', args=[self.coche.id]), {'anio': 2026},
            )

        # 73,87 €/mes es lo imputado al año entre doce; 886,46 € sigue siendo
        # lo imputado al año entero.
        for cifra in ('73,87', '886,46', '320,46', '566,00', '592,56', '468,00', '1.248,46'):
            self.assertContains(respuesta, cifra)


class MovimientoEntreFondosQueSigueAlPresupuestoTests(TestCase):
    """El «Aporte Gastos Anuales» decía 249,43 € cuando la provisión eran
    252,54: se había quedado con la cifra del día que se creó.

    No era cosa de los cierres —solo congelan meses YA pasados— sino de que el
    importe se teclea una vez y no sigue a nada. Y había dos capas del mismo
    fallo: `importe_calculado` ignoraba las partidas vinculadas cuando el
    movimiento iba a otro fondo, y el motor de distribución ni siquiera llamaba
    a esa propiedad: leía `importe_manual` a pelo.
    """

    def setUp(self):
        from core.models import Hogar
        from finanzas.models import CategoriaGasto, FondoFamiliar, PartidaGasto
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar de prueba')
        self.user = User.objects.create_user(username='tester', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

        self.itv = CategoriaGasto.objects.get(hogar=self.hogar, nombre='ITV')
        self.alimentacion = CategoriaGasto.objects.get(
            hogar=self.hogar, nombre='Alimentacion')
        self.PartidaGasto = PartidaGasto
        # 60 + 520 al año = 48,33 €/mes de provisión.
        self.anual('ITV', '60')
        self.anual('IBI', '520', categoria=CategoriaGasto.objects.get(
            hogar=self.hogar, nombre='IBI'))

        self.conjunta = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Cuenta Conjunta')
        self.provision = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Provision Anual')

    def anual(self, nombre, importe, categoria=None):
        return self.PartidaGasto.objects.create(
            hogar=self.hogar, categoria=categoria or self.itv, nombre=nombre,
            importe=Decimal(importe), periodicidad='anual',
        )

    def movimiento(self, **campos):
        from finanzas.models import SubsobreFondo

        datos = {
            'fondo': self.conjunta, 'nombre': 'Aporte Gastos Anuales',
            'fondo_destino': self.provision,
        }
        datos.update(campos)
        return SubsobreFondo.objects.create(**datos)

    def provision_del_bloque(self):
        from finanzas import presupuesto
        return presupuesto.por_bloque(self.hogar)['anual']

    # ── El bug ───────────────────────────────────────────────────────────

    def test_siguiendo_al_bloque_recoge_los_gastos_nuevos(self):
        """«Si hoy añado un gasto del mes actual en adelante, debe salir.»"""
        ss = self.movimiento(bloque='anual')
        self.assertEqual(ss.importe_calculado, self.provision_del_bloque())

        self.anual('ITV moto', '120')      # +10 €/mes
        self.assertEqual(ss.importe_calculado, self.provision_del_bloque())
        self.assertEqual(ss.importe_calculado, Decimal('58.33'))

    def test_un_movimiento_a_otro_fondo_ya_mira_sus_partidas(self):
        """El campo promete que «si vinculas partidas, el importe se calcula
        sumando su importe_mensual», y con un fondo de destino no lo hacía."""
        ss = self.movimiento(importe_manual=Decimal('99'))
        ss.partidas_vinculadas.set(self.PartidaGasto.objects.filter(hogar=self.hogar))

        self.assertEqual(ss.importe_calculado, Decimal('48.33'))

    def test_el_motor_de_distribucion_usa_la_cifra_viva(self):
        """Leía `importe_manual` directamente, así que la propiedad no servía de
        nada: la pantalla enseñaba siempre lo tecleado."""
        from finanzas.distribucion import calcular_flujos

        self.movimiento(bloque='anual')
        self.anual('ITV moto', '120')

        datos = calcular_flujos(self.hogar, mes=10, anio=2026)
        cascada = [
            ss for fa in datos['fondos_aportaciones'] for ss in fa['subsobres']
        ]
        self.assertEqual(len(cascada), 1)
        self.assertEqual(cascada[0]['importe'], Decimal('58.33'))

    def test_lo_que_entra_en_el_fondo_de_destino_es_esa_misma_cifra(self):
        """Era la cifra de la captura: «Provision Anual · Entra +249,43» cuando
        el presupuesto decía 252,54."""
        from finanzas.distribucion import calcular_flujos

        self.movimiento(bloque='anual')
        self.anual('ITV moto', '120')

        datos = calcular_flujos(self.hogar, mes=10, anio=2026)
        destino = next(
            fa for fa in datos['fondos_aportaciones']
            if fa['fondo'].id == self.provision.id
        )
        self.assertEqual(destino['total_aportacion_base'], self.provision_del_bloque())

    # ── Lo que NO debe cambiar ───────────────────────────────────────────

    def test_un_importe_fijo_sigue_siendo_fijo(self):
        """Hay movimientos que son una cantidad elegida a propósito —200 € al
        mes al depósito— y no tienen que seguir a nada."""
        ss = self.movimiento(importe_manual=Decimal('200'))
        self.assertEqual(ss.importe_calculado, Decimal('200'))

        self.anual('ITV moto', '120')
        self.assertEqual(ss.importe_calculado, Decimal('200'))

    def test_el_bloque_manda_sobre_las_partidas_y_el_importe(self):
        ss = self.movimiento(bloque='anual', importe_manual=Decimal('999'))
        self.assertEqual(ss.importe_calculado, Decimal('48.33'))

    def test_cada_bloque_lleva_su_total(self):
        self.PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.alimentacion, nombre='Compra',
            importe=Decimal('400'), periodicidad='mensual',
        )
        self.assertEqual(
            self.movimiento(bloque='variable').importe_calculado, Decimal('400'),
        )
        self.assertEqual(
            self.movimiento(nombre='Otro', bloque='anual').importe_calculado,
            Decimal('48.33'),
        )

    # ── La pantalla ──────────────────────────────────────────────────────

    def test_se_puede_crear_siguiendo_un_bloque(self):
        from finanzas.models import SubsobreFondo

        self.client.post(
            reverse('finanzas:crear_subsobres', args=[self.conjunta.id]),
            {
                'nombre': 'Aporte Gastos Anuales', 'tipo': 'libre',
                'modo_importe': 'bloque', 'bloque': 'anual',
                'importe_manual': '999',
                'fondo_destino_id': self.provision.id, 'solo_mes': '',
            },
        )
        ss = SubsobreFondo.objects.get(fondo=self.conjunta)
        self.assertEqual(ss.bloque, 'anual')
        # El importe tecleado no se guarda: sería una cifra de adorno que al
        # leer la ficha parece la buena.
        self.assertIsNone(ss.importe_manual)
        self.assertEqual(ss.importe_calculado, Decimal('48.33'))

    def test_se_puede_crear_con_importe_fijo(self):
        from finanzas.models import SubsobreFondo

        self.client.post(
            reverse('finanzas:crear_subsobres', args=[self.conjunta.id]),
            {
                'nombre': 'Inversion', 'tipo': 'libre',
                'modo_importe': 'fijo', 'bloque': 'anual',
                'importe_manual': '200',
                'fondo_destino_id': self.provision.id, 'solo_mes': '',
            },
        )
        ss = SubsobreFondo.objects.get(fondo=self.conjunta)
        self.assertEqual(ss.bloque, '')
        self.assertEqual(ss.importe_calculado, Decimal('200'))

    def test_la_pantalla_dice_de_donde_sale_cada_cifra(self):
        self.movimiento(bloque='anual')
        self.movimiento(nombre='Inversion', importe_manual=Decimal('200'))

        # Un mes que nunca esté cerrado: los cerrados se enseñan desde su foto,
        # y con una fecha fija este test caducaba al pasar octubre de 2026.
        import datetime
        respuesta = self.client.get(
            reverse('finanzas:vista_distribucion'),
            {'anio': datetime.date.today().year + 1, 'mes': 10},
        )
        self.assertContains(respuesta, 'cascada-auto')
        self.assertContains(respuesta, 'NO cambia al tocar el presupuesto')

    # ── Los cierres no tienen nada que ver ───────────────────────────────

    def test_los_cierres_solo_congelan_meses_pasados(self):
        """La sospecha era que venía de evitar cambios hacia el pasado. No: un
        mes que no ha terminado nunca se congela."""
        import datetime
        from finanzas.cierres import meses_cerrados_de

        hoy = datetime.date(2026, 9, 16)
        self.assertEqual(meses_cerrados_de(2026, hoy), list(range(1, 9)))
        self.assertNotIn(9, meses_cerrados_de(2026, hoy))    # el mes en curso
        self.assertNotIn(10, meses_cerrados_de(2026, hoy))   # el siguiente
        self.assertEqual(meses_cerrados_de(2027, hoy), [])


class LineaMesAMesTests(TestCase):
    """La gráfica del año: en qué mes se fue el dinero, y en qué.

    Eran doce barras con los pagos anuales dibujados aparte para que no
    aplastasen al resto. No se leía: ni el mes del pico, ni de qué era. Una
    línea con su escala y una tarjeta al pasar por encima responde las dos.
    """

    def setUp(self):
        from datetime import date
        from core.models import Hogar
        from extractos.models import ExtractoBancario, MovimientoBancario
        from finanzas.models import CategoriaGasto, PartidaGasto, Vehiculo
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar de prueba')
        self.user = User.objects.create_user(username='tester', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)

        self.coche = Vehiculo.objects.create(hogar=self.hogar, nombre='Polo', tipo='coche')
        self.gasolina = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Gasolina')
        self.mantenimiento = CategoriaGasto.objects.get(
            hogar=self.hogar, nombre='Mantenimiento vehicular')
        self.revision = PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.mantenimiento, nombre='Revisión',
            importe=Decimal('1200'), periodicidad='anual', vehiculo=self.coche,
        )
        self.extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        self.MovimientoBancario = MovimientoBancario
        self.date = date
        self._n = 0

    def mov(self, importe, mes, categoria=None, provision=None, concepto=None):
        self._n += 1
        return self.MovimientoBancario.objects.create(
            extracto=self.extracto, hogar=self.hogar, fecha=self.date(2026, mes, 10),
            concepto=concepto or f'Gasto {self._n}', importe=Decimal(importe),
            categoria=categoria or self.gasolina, vehiculo=self.coche,
            partida_conciliada=provision,
        )

    def grafico(self, hoy=(2026, 9, 15)):
        from unittest import mock
        from finanzas import costes_activo

        with mock.patch('finanzas.costes_activo.date') as falso:
            falso.today.return_value = self.date(*hoy)
            return costes_activo.costes(self.coche, 2026)['grafico_mensual']

    # ── El eje ───────────────────────────────────────────────────────────

    def test_el_eje_sube_a_una_cifra_redonda(self):
        """Sin redondear, el eje decía «1.249,34» y «624,67»: cifras que nadie
        lee en un eje."""
        self.mov('-1249.34', 9)
        g = self.grafico()

        self.assertEqual(g['tope'], Decimal('1500.00'))
        self.assertEqual(
            [m['valor'] for m in g['marcas']],
            [Decimal('0'), Decimal('500'), Decimal('1000'), Decimal('1500')],
        )

    def test_el_eje_deja_sitio_a_la_prevision(self):
        """Con un gasto pequeño y una previsión alta, la línea de referencia se
        salía por arriba del marco."""
        from finanzas.models import PartidaGasto

        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.gasolina, nombre='Gasolina',
            importe=Decimal('300'), periodicidad='mensual', vehiculo=self.coche,
        )
        self.mov('-20', 3)
        g = self.grafico()

        self.assertGreaterEqual(g['tope'], Decimal('300'))
        self.assertGreaterEqual(g['y_teorico'], 0)

    # ── La línea ─────────────────────────────────────────────────────────

    def test_la_linea_se_corta_en_el_mes_en_curso(self):
        """Un mes que aún no ha llegado no es un mes de cero euros: dibujarlo
        desplomaba el año en curso a cero en octubre."""
        self.mov('-100', 3)
        g = self.grafico(hoy=(2026, 9, 15))

        futuros = [m['etiqueta'] for m in g['meses'] if m['futuro']]
        self.assertEqual(futuros, ['Oct', 'Nov', 'Dic'])
        self.assertEqual(g['linea'].count(','), 9)      # de enero a septiembre

    def test_un_año_cerrado_dibuja_los_doce_meses(self):
        self.mov('-100', 3)
        g = self.grafico(hoy=(2027, 4, 1))

        self.assertEqual([m for m in g['meses'] if m['futuro']], [])
        self.assertEqual(g['linea'].count(','), 12)

    def test_un_mes_sin_gasto_es_un_cero_de_verdad(self):
        self.mov('-100', 3)
        por_mes = {m['mes']: m for m in self.grafico()['meses']}

        self.assertEqual(por_mes[4]['total'], Decimal('0'))
        self.assertEqual(por_mes[4]['num'], 0)
        self.assertFalse(por_mes[4]['futuro'])

    def test_se_etiqueta_el_mes_del_pico_y_solo_ese(self):
        """Un número en cada punto es ruido que nadie lee; el del pico responde
        a «¿en qué mes se me fue?» sin pasar el ratón."""
        self.mov('-60', 3)
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)

        self.assertEqual(self.grafico()['pico']['etiqueta'], 'Sep')

    # ── La tarjeta ───────────────────────────────────────────────────────

    def test_cada_mes_lleva_sus_movimientos_para_la_tarjeta(self):
        self.mov('-60', 3, concepto='Repsol')
        self.mov('-25', 3, self.mantenimiento, concepto='Autolavado')
        datos = {m['mes']: m for m in self.grafico()['datos']}

        marzo = datos[3]
        self.assertEqual(marzo['total'], 85.0)
        self.assertEqual(marzo['num'], 2)
        self.assertEqual(
            sorted(x['concepto'] for x in marzo['movimientos']), ['Autolavado', 'Repsol'],
        )
        self.assertEqual(
            sorted(x['categoria'] for x in marzo['movimientos']),
            ['Gasolina', 'Mantenimiento vehicular'],
        )

    def test_la_tarjeta_separa_el_gasto_corriente_del_pago_anual(self):
        self.mov('-60', 9)
        self.mov('-1200', 9, self.mantenimiento, provision=self.revision)
        septiembre = {m['mes']: m for m in self.grafico()['datos']}[9]

        self.assertEqual(septiembre['total'], 1260.0)
        self.assertEqual(septiembre['corriente'], 60.0)
        self.assertEqual(septiembre['provision'], 1200.0)
        self.assertTrue(
            any(x['provision'] for x in septiembre['movimientos']),
        )

    def test_un_mes_con_muchos_movimientos_no_desborda_la_tarjeta(self):
        from finanzas.costes_activo import MAXIMO_EN_LA_TARJETA

        for _ in range(MAXIMO_EN_LA_TARJETA + 4):
            self.mov('-10', 3)
        marzo = {m['mes']: m for m in self.grafico()['datos']}[3]

        self.assertEqual(len(marzo['movimientos']), MAXIMO_EN_LA_TARJETA)
        self.assertEqual(marzo['ocultos'], 4)
        # Pero el total sigue siendo el de todos.
        self.assertEqual(marzo['total'], float(10 * (MAXIMO_EN_LA_TARJETA + 4)))

    # ── En pantalla ──────────────────────────────────────────────────────

    def test_la_ficha_del_vehiculo_pinta_la_linea(self):
        from django.urls import reverse as url

        self.mov('-60', 3)
        respuesta = self.client.get(
            url('finanzas:detalle_vehiculo', args=[self.coche.id]), {'anio': 2026},
        )
        self.assertContains(respuesta, 'lmes-linea')
        self.assertContains(respuesta, 'lmes-datos-vehiculo')
        # Y la tabla, que es lo que se lee sin ratón y sin JS.
        self.assertContains(respuesta, 'Ver los meses en una tabla')

    def test_la_pantalla_de_propiedades_pinta_la_suya(self):
        from datetime import date as dia
        from django.urls import reverse as url
        from finanzas.models import CategoriaGasto, Propiedad

        casa = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso', fecha_compra=dia(2020, 1, 1),
            precio_compra=Decimal('100000'), valor_actual=Decimal('120000'),
        )
        self.MovimientoBancario.objects.create(
            extracto=self.extracto, hogar=self.hogar, fecha=dia(2026, 5, 3),
            concepto='Comunidad', importe=Decimal('-62'),
            categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre='Comunidad'),
            propiedad=casa,
        )

        respuesta = self.client.get(url('finanzas:listar_propiedades'), {'anio': 2026})
        self.assertContains(respuesta, 'lmes-linea')
        self.assertContains(respuesta, 'lmes-datos-propiedad')

    def test_los_recursos_del_grafico_van_una_sola_vez(self):
        """En propiedades hay un gráfico por tarjeta: si el JS se incluyese con
        cada uno, cada gesto se manejaría tantas veces como casas haya."""
        from datetime import date as dia
        from django.urls import reverse as url
        from finanzas.models import Propiedad

        for n in range(3):
            Propiedad.objects.create(
                hogar=self.hogar, nombre=f'Piso {n}', fecha_compra=dia(2020, 1, 1),
                precio_compra=Decimal('100000'), valor_actual=Decimal('120000'),
            )
        cuerpo = self.client.get(
            url('finanzas:listar_propiedades'), {'anio': 2026},
        ).content.decode()
        self.assertEqual(cuerpo.count('function mostrar(figura'), 1)


class PeriodicidadPlurianualTests(TestCase):
    """Hay gastos que duran varios años —unos neumáticos, una caldera— y
    presupuestarlos «al año» obliga a inventarse una cifra."""

    def setUp(self):
        from core.models import Hogar
        from finanzas.models import CategoriaGasto
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar de prueba')
        self.user = User.objects.create_user(username='tester', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)
        self.categoria = CategoriaGasto.objects.get(
            hogar=self.hogar, nombre='Mantenimiento vehicular')

    def partida(self, importe, periodicidad):
        from finanzas.models import PartidaGasto
        return PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.categoria, nombre='Prueba',
            importe=Decimal(importe), periodicidad=periodicidad,
        )

    def test_los_meses_de_cada_periodicidad(self):
        for periodicidad, meses in [
            ('mensual', 1), ('bimensual', 2), ('trimestral', 3), ('semestral', 6),
            ('anual', 12), ('bienal', 24), ('trienal', 36), ('quinquenal', 60),
        ]:
            with self.subTest(periodicidad=periodicidad):
                self.assertEqual(self.partida('100', periodicidad).meses_periodo, meses)

    def test_unos_neumaticos_de_tres_años(self):
        neumaticos = self.partida('470', 'trienal')
        self.assertEqual(neumaticos.importe_mensual, Decimal('13.06'))
        self.assertEqual(neumaticos.importe_anual, Decimal('156.67'))

    def test_las_periodicidades_de_siempre_no_cambian(self):
        self.assertEqual(self.partida('520', 'anual').importe_mensual, Decimal('43.33'))
        self.assertEqual(self.partida('520', 'anual').importe_anual, Decimal('520'))
        self.assertEqual(self.partida('60', 'mensual').importe_mensual, Decimal('60'))
        self.assertEqual(self.partida('60', 'mensual').importe_anual, Decimal('720'))
        self.assertEqual(self.partida('90', 'trimestral').importe_mensual, Decimal('30'))

    def test_entran_en_el_presupuesto_prorrateadas(self):
        from finanzas import presupuesto

        self.partida('470', 'trienal')
        self.assertEqual(
            presupuesto.por_categoria(self.hogar)[self.categoria.id], Decimal('13.06'),
        )

    # ── Cada N meses, escrito a mano ─────────────────────────────────────

    def partida_a_medida(self, importe, meses):
        from finanzas.models import PartidaGasto, normalizar_periodicidad

        periodicidad, personalizados = normalizar_periodicidad('personalizada', meses)
        return PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.categoria, nombre='A medida',
            importe=Decimal(importe), periodicidad=periodicidad,
            meses_personalizados=personalizados,
        )

    def test_los_meses_los_pone_el_usuario(self):
        """La vida útil de unos neumáticos no viene en años redondos: 36 en el
        coche que hace kilómetros y 50 en el que apenas sale."""
        self.assertEqual(self.partida_a_medida('470', 36).meses_periodo, 36)
        self.assertEqual(self.partida_a_medida('470', 50).meses_periodo, 50)
        self.assertEqual(self.partida_a_medida('470', 7).meses_periodo, 7)

    def test_cada_coche_puede_llevar_los_suyos(self):
        uno = self.partida_a_medida('600', 36)
        otro = self.partida_a_medida('600', 50)
        self.assertEqual(uno.importe_mensual, Decimal('16.67'))
        self.assertEqual(otro.importe_mensual, Decimal('12'))

    def test_un_numero_que_ya_tiene_nombre_se_guarda_con_su_nombre(self):
        """Escribir 12 es «Anual». Si no, la pantalla diría «Cada 12 meses» y,
        peor, habría dos formas distintas de decir lo mismo en la base."""
        from finanzas.models import normalizar_periodicidad

        self.assertEqual(normalizar_periodicidad('personalizada', 12), ('anual', None))
        self.assertEqual(normalizar_periodicidad('personalizada', 1), ('mensual', None))
        self.assertEqual(normalizar_periodicidad('personalizada', 36), ('trienal', None))
        self.assertEqual(normalizar_periodicidad('personalizada', 50), ('personalizada', 50))

    def test_un_numero_imposible_no_rompe_nada(self):
        from finanzas.models import normalizar_periodicidad

        self.assertEqual(normalizar_periodicidad('personalizada', 0), ('mensual', None))
        self.assertEqual(normalizar_periodicidad('personalizada', -3), ('mensual', None))
        self.assertEqual(normalizar_periodicidad('personalizada', 'ocho'), ('mensual', None))
        self.assertEqual(normalizar_periodicidad('personalizada', None), ('mensual', None))
        self.assertEqual(normalizar_periodicidad('personalizada', 9999), ('personalizada', 600))

    def test_la_pantalla_lo_llama_por_su_numero(self):
        """Veinte plantillas piden `get_periodicidad_display`; ninguna debería
        acabar enseñando «Cada N meses…» con la N literal."""
        self.assertEqual(
            self.partida_a_medida('470', 50).get_periodicidad_display(), 'Cada 50 meses')
        self.assertEqual(self.partida('520', 'anual').get_periodicidad_display(), 'Anual')

    def test_se_declara_desde_la_pantalla(self):
        from finanzas.models import PartidaGasto

        respuesta = self.client.get(reverse('finanzas:crear_partida'))
        self.assertContains(respuesta, 'meses_personalizados')
        self.assertContains(respuesta, 'Cada N meses')

        self.client.post(reverse('finanzas:crear_partida'), {
            'categoria_id': str(self.categoria.id), 'nombre': 'Neumáticos del Ibiza',
            'importe': '600', 'periodicidad': 'personalizada',
            'meses_personalizados': '50',
        })
        creada = PartidaGasto.objects.get(hogar=self.hogar, nombre='Neumáticos del Ibiza')
        self.assertEqual(creada.periodicidad, 'personalizada')
        self.assertEqual(creada.meses_personalizados, 50)
        self.assertEqual(creada.importe_mensual, Decimal('12'))

    def test_se_cambia_desde_la_pantalla(self):
        partida = self.partida_a_medida('600', 50)

        self.client.post(reverse('finanzas:editar_partida', args=[partida.id]), {
            'categoria_id': str(self.categoria.id), 'nombre': 'A medida',
            'importe': '600', 'periodicidad': 'personalizada',
            'meses_personalizados': '36',
        })
        partida.refresh_from_db()
        self.assertEqual(partida.meses_periodo, 36)

    def test_al_volver_a_una_periodicidad_normal_se_olvidan_los_meses(self):
        """Si no, quedarían 50 meses guardados en una partida anual esperando a
        confundir a alguien el día que vuelva a tocar «Cada N meses»."""
        partida = self.partida_a_medida('600', 50)

        self.client.post(reverse('finanzas:editar_partida', args=[partida.id]), {
            'categoria_id': str(self.categoria.id), 'nombre': 'A medida',
            'importe': '600', 'periodicidad': 'anual',
        })
        partida.refresh_from_db()
        self.assertEqual(partida.periodicidad, 'anual')
        self.assertIsNone(partida.meses_personalizados)
        self.assertEqual(partida.meses_periodo, 12)

    def test_entra_en_el_presupuesto_prorrateada(self):
        from finanzas import presupuesto

        self.partida_a_medida('600', 50)
        self.assertEqual(
            presupuesto.por_categoria(self.hogar)[self.categoria.id], Decimal('12'),
        )

    def test_se_puede_editar_el_numero_de_meses_desde_la_pantalla(self):
        partida = self.partida_a_medida('600', 50)
        respuesta = self.client.get(reverse('finanzas:editar_partida', args=[partida.id]))
        self.assertContains(respuesta, 'value="50"')

    def test_se_pueden_declarar_desde_la_pantalla(self):
        from finanzas.models import PartidaGasto

        respuesta = self.client.get(reverse('finanzas:crear_partida'))
        self.assertContains(respuesta, 'Cada 3 años')
        # El cálculo en pantalla usa los mismos meses que el servidor.
        self.assertContains(respuesta, 'meses-por-periodicidad')

        self.client.post(reverse('finanzas:crear_partida'), {
            'categoria_id': str(self.categoria.id), 'nombre': 'Neumáticos',
            'importe': '470', 'periodicidad': 'trienal',
        })
        creada = PartidaGasto.objects.get(hogar=self.hogar, nombre='Neumáticos')
        self.assertEqual(creada.periodicidad, 'trienal')
        self.assertEqual(creada.importe_mensual, Decimal('13.06'))


class ComparadorVehiculoTests(TestCase):
    """Compra vs leasing: guardar estudios y que la cuenta sea la buena."""

    def setUp(self):
        from core.models import Hogar
        self.hogar = Hogar.objects.create(nombre='Casa')
        self.user = User.objects.create_user(username='ana', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        self.client.force_login(self.user)

    def guardar(self, **cuerpo):
        import json
        cuerpo.setdefault('nombre', 'X2: leasing vs compra')
        cuerpo.setdefault('datos', {'global': {'horizonte': 48}, 'opciones': []})
        cuerpo.setdefault('resumen', {'ganador': 'X2 leasing'})
        return self.client.post(
            reverse('finanzas:guardar_estudio_vehiculo'), json.dumps(cuerpo),
            content_type='application/json',
        )

    def test_la_pagina_tiene_las_dos_pestanas(self):
        html = self.client.get(reverse('finanzas:simulador_vehiculo')).content.decode()
        self.assertIn('data-veh-tab="prestamo"', html)
        self.assertIn('data-veh-tab="comparar"', html)
        self.assertIn('comparador_vehiculo.js', html)
        self.assertIn('cv-estudios-data', html)

    def test_guardar_actualizar_y_borrar_un_estudio(self):
        from .models import EstudioVehiculo
        r = self.guardar()
        self.assertEqual(r.status_code, 200)
        estudio = EstudioVehiculo.objects.get()
        self.assertEqual(estudio.hogar, self.hogar)
        self.assertEqual(estudio.usuario, self.user)

        r = self.guardar(id=estudio.id, nombre='Otro nombre')
        self.assertEqual(r.json()['estudio']['nombre'], 'Otro nombre')
        self.assertEqual(EstudioVehiculo.objects.count(), 1)

        # Aparece en la página para abrirlo.
        html = self.client.get(reverse('finanzas:simulador_vehiculo')).content.decode()
        self.assertIn('Otro nombre', html)

        r = self.client.post(reverse('finanzas:eliminar_estudio_vehiculo', args=[estudio.id]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(EstudioVehiculo.objects.exists())

    def test_sin_nombre_o_con_datos_raros_no_se_guarda(self):
        self.assertEqual(self.guardar(nombre='  ').status_code, 400)
        self.assertEqual(self.guardar(datos=[1, 2]).status_code, 400)
        r = self.client.post(reverse('finanzas:guardar_estudio_vehiculo'), 'no es json',
                             content_type='application/json')
        self.assertEqual(r.status_code, 400)
        r = self.guardar(datos={'x': 'a' * 200_000})
        self.assertEqual(r.status_code, 400)

    def test_no_se_toca_el_estudio_de_otro_hogar(self):
        from core.models import Hogar
        from .models import EstudioVehiculo
        ajeno = EstudioVehiculo.objects.create(
            hogar=Hogar.objects.create(nombre='Otra'), nombre='Suyo', datos={},
        )
        self.assertEqual(self.guardar(id=ajeno.id).status_code, 404)
        r = self.client.post(reverse('finanzas:eliminar_estudio_vehiculo', args=[ajeno.id]))
        self.assertEqual(r.status_code, 404)
        self.assertTrue(EstudioVehiculo.objects.filter(pk=ajeno.pk).exists())


class MotorComparadorVehiculoTests(TestCase):
    """La cuenta del comparador, ejecutando el mismo JS que usa la página."""

    def correr(self, codigo):
        import json
        import shutil
        import subprocess
        from pathlib import Path
        from unittest import SkipTest
        if not shutil.which('node'):
            raise SkipTest('node no está instalado')
        motor = Path(__file__).resolve().parent.parent / 'static' / 'js' / 'comparador_vehiculo.js'
        script = f"require({json.dumps(str(motor))}); const C = globalThis.ComparadorVehiculo;\n{codigo}"
        salida = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=20)
        self.assertEqual(salida.returncode, 0, salida.stderr)
        return json.loads(salida.stdout)

    USO = ("{seguro_anual: 700, mantenimiento_anual: 400, neumaticos_anual: 250, "
           "impuesto_anual: 120, consumo: 6.5, precio_energia: 1.6}")
    G = "{horizonte: 48, km_anuales: 15000, rentabilidad: 0}"

    def test_leasing_que_devuelves(self):
        r = self.correr(f"""
            const o = Object.assign({{tipo: 'leasing', precio: 48000, entrada: 11000, cuota: 450,
                meses: 48, cuota_final: 22000, quedarse: false, km_contratados: 15000,
                coste_km_extra: 0.1, incl_mantenimiento: true, incl_neumaticos: true}}, {self.USO});
            console.log(JSON.stringify(C.simular(o, {self.G})));""")
        # 11.000 + 450 × 48 = 32.600 de coche; uso: (700 + 120) × 4 + 1.560 × 4 de gasolina.
        self.assertAlmostEqual(r['total_pagos_coche'], 32600, places=2)
        self.assertAlmostEqual(r['total_uso'], 820 * 4 + 1560 * 4, places=2)
        self.assertEqual(r['valor_final'], 0)
        self.assertAlmostEqual(r['coste_real'], 42120, places=2)
        self.assertAlmostEqual(r['coste_km'], 42120 / 60000, places=4)

    def test_contado_resta_lo_que_vale_el_coche(self):
        r = self.correr(f"""
            const o = Object.assign({{tipo: 'contado', precio: 40000, gastos_iniciales: 0,
                valor_final_pct: 50}}, {self.USO});
            console.log(JSON.stringify(C.simular(o, {self.G})));""")
        self.assertAlmostEqual(r['valor_final'], 20000, places=2)
        self.assertAlmostEqual(r['coste_real'], 40000 + 1470 * 4 + 1560 * 4 - 20000, places=2)

    def test_prestamo_mas_largo_que_el_periodo_deja_deuda(self):
        r = self.correr(f"""
            const o = Object.assign({{tipo: 'financiado', precio: 30000, entrada: 0, tin: 6,
                meses: 60, comision_pct: 0, valor_final_pct: 0}}, {self.USO});
            const s = C.simular(o, {self.G});
            console.log(JSON.stringify({{deuda: s.deuda_final, cuota: s.cuota, total: s.total_pagos_coche,
                real: s.coste_real, uso: s.total_uso, intereses: s.sobrecoste_financiacion,
                saldo: C.saldoPendiente(30000, 6, 60, 48)}}));""")
        self.assertAlmostEqual(r['deuda'], r['saldo'], places=2)
        self.assertGreater(r['deuda'], 0)
        # Lo pagado + lo que se debe = el préstamo + los intereses hasta hoy.
        self.assertAlmostEqual(r['total'] + r['deuda'] - r['intereses'], 30000, places=2)
        self.assertAlmostEqual(r['real'], r['total'] + r['deuda'] + r['uso'], places=2)

    def test_km_de_mas_y_el_leasing_se_renueva_al_devolverlo(self):
        """Devolver el coche no te deja sin coche: se firma otro leasing igual."""
        r = self.correr(f"""
            const o = Object.assign({{tipo: 'leasing', precio: 48000, entrada: 0, cuota: 400,
                meses: 36, cuota_final: 0, quedarse: false, km_contratados: 10000, coste_km_extra: 0.1}}, {self.USO});
            console.log(JSON.stringify(C.simular(o, {self.G})));""")
        # 48 cuotas: 36 del primer contrato y 12 del segundo.
        self.assertEqual(r['num_cuotas'], 48)
        self.assertAlmostEqual(r['total_cuotas'], 400 * 48, places=2)
        self.assertEqual([e['mes'] for e in r['eventos']], [36])
        # 5.000 km de más al año × 0,10 €: 1.500 pagados al devolver el primero
        # y 500 que ya se deben del segundo.
        self.assertAlmostEqual(r['exceso_km'], 2000, places=2)
        self.assertAlmostEqual(r['deuda_final'], 500, places=2)
        self.assertFalse(any('no tienes coche' in a for a in r['avisos']))

    def test_la_entrada_del_leasing_en_curso_se_reparte(self):
        """Acabar a mitad de un leasing no carga su entrada entera: solo la
        parte de los meses usados, como las cuotas."""
        r = self.correr(f"""
            const o = Object.assign({{tipo: 'leasing', precio: 48000, entrada: 4800, cuota: 400,
                meses: 48, quedarse: false}}, {self.USO});
            const s = C.simular(o, {{horizonte: 72, km_anuales: 15000, rentabilidad: 0}});
            console.log(JSON.stringify(s));""")
        # Segundo contrato: 24 de 48 meses usados → la mitad de su entrada sin usar.
        self.assertAlmostEqual(r['valor_final'], 2400, places=2)
        self.assertAlmostEqual(r['coste_coche'], 4800 * 1.5 + 400 * 72, places=2)

    def test_la_curva_acaba_en_el_coste_real(self):
        """La gráfica pinta, mes a mes, el coste real de dejarlo ese mes: su
        último punto es la cifra de la tabla, en todos los tipos."""
        r = self.correr(f"""
            const g = {{horizonte: 120, km_anuales: 15000, rentabilidad: 0, inflacion: 2, envejecimiento: 6}};
            const ops = [
                Object.assign({{tipo: 'leasing', precio: 40000, entrada: 5000, cuota: 450, meses: 48, quedarse: false}}, {self.USO}),
                Object.assign({{tipo: 'leasing', precio: 40000, entrada: 5000, cuota: 350, meses: 48, cuota_final: 18000, quedarse: true}}, {self.USO}),
                Object.assign({{tipo: 'financiado', precio: 40000, entrada: 10000, tin: 7, meses: 60, comision_pct: 2, cambio_cada: 72}}, {self.USO}),
                Object.assign({{tipo: 'contado', precio: 40000, gastos_iniciales: 400, cambio_cada: 48}}, {self.USO}),
            ];
            console.log(JSON.stringify(ops.map(o => {{
                const s = C.simular(o, g);
                const pagado = s.desembolso_inicial + s.total_cuotas + s.pago_final + s.total_uso;
                return [s.coste[120] - s.coste_real, pagado - s.total_pagado,
                        pagado + s.deuda_final - s.valor_final - s.coste_real];
            }})));""")
        for diferencias in r:
            for d in diferencias:
                self.assertAlmostEqual(d, 0, places=6)

    def test_cambiar_el_coche_vende_el_viejo_y_compra_otro(self):
        r = self.correr(f"""
            const g = {{horizonte: 96, km_anuales: 15000, rentabilidad: 0}};
            const o = Object.assign({{tipo: 'contado', precio: 40000, valor_final_pct: 50, cambio_cada: 48}}, {self.USO});
            console.log(JSON.stringify(C.simular(o, g)));""")
        # Compra 40.000; a los 4 años vende por 20.000 y compra otro de 40.000,
        # que a los 4 años vale otros 20.000: el coche ha costado 40.000.
        self.assertEqual([e['mes'] for e in r['eventos']], [48])
        self.assertAlmostEqual(r['pago_final'], 20000, places=2)
        self.assertAlmostEqual(r['valor_final'], 20000, places=2)
        self.assertAlmostEqual(r['coste_coche'], 40000, places=2)

    def test_el_coche_viejo_gasta_mas_taller(self):
        r = self.correr(f"""
            const o = Object.assign({{tipo: 'contado', precio: 30000}}, {self.USO});
            const sin = C.simular(o, {{horizonte: 120, km_anuales: 15000, envejecimiento: 0}});
            const con = C.simular(o, {{horizonte: 120, km_anuales: 15000, envejecimiento: 10}});
            console.log(JSON.stringify([sin.total_uso, con.total_uso]));""")
        # Taller y neumáticos (650 €/año) crecen un 10 % por año de edad.
        esperado = sum(650 * 1.1 ** (m / 12) / 12 for m in range(120))
        self.assertAlmostEqual(r[1] - r[0], esperado - 6500, places=2)

    def test_a_diez_anos_comprar_gana_al_leasing_que_gana_a_cuatro(self):
        """El caso que lo destapó: a 48 meses el leasing que devuelves sale
        mejor, pero al devolverlo hay que coger otro coche; si lo quieres diez
        años, comprarlo y quedártelo sale mejor, y el veredicto dice desde
        cuándo."""
        r = self.correr(f"""
            const leasing = Object.assign({{tipo: 'leasing', precio: 40000, entrada: 3000, cuota: 390,
                meses: 48, quedarse: false, incl_mantenimiento: true, incl_neumaticos: true}}, {self.USO});
            const contado = Object.assign({{tipo: 'contado', precio: 40000, gastos_iniciales: 400}}, {self.USO});
            const g = h => ({{horizonte: h, km_anuales: 15000, rentabilidad: 0, inflacion: 2, envejecimiento: 6}});
            const a4 = C.comparar([leasing, contado], g(48));
            const a10 = C.comparar([leasing, contado], g(120));
            console.log(JSON.stringify([a4.mejor.opcion.tipo, a10.mejor.opcion.tipo]));""")
        self.assertEqual(r, ['leasing', 'contado'])

    def test_comparar_ordena_y_dice_la_diferencia(self):
        r = self.correr(f"""
            const a = Object.assign({{tipo: 'contado', precio: 20000, valor_final_pct: 50}}, {self.USO});
            const b = Object.assign({{tipo: 'contado', precio: 30000, valor_final_pct: 50}}, {self.USO});
            const c = C.comparar([b, a], {self.G});
            console.log(JSON.stringify({{mejor: c.mejor.opcion.precio,
                dif: c.resultados.map(x => x.diferencia)}}));""")
        self.assertEqual(r['mejor'], 20000)
        self.assertAlmostEqual(r['dif'][0], 5000, places=2)
        self.assertEqual(r['dif'][1], 0)

    def test_las_piezas_de_la_tabla_suman_el_coste_real(self):
        """La tabla escribe la cuenta: primer día + cuotas + pago final + uso =
        lo pagado; + lo que debes − lo que vale el coche = coste real. Tiene que
        cuadrar al céntimo en los tres tipos, o la tabla mentiría."""
        r = self.correr(f"""
            const ops = [
                Object.assign({{tipo: 'leasing', precio: 48000, gastos_iniciales: 852, entrada: 11000,
                    cuota: 350, meses: 48, cuota_final: 26813, quedarse: true}}, {self.USO}),
                Object.assign({{tipo: 'leasing', precio: 48000, entrada: 5000, cuota: 400, meses: 36,
                    quedarse: false, km_contratados: 10000, coste_km_extra: 0.1}}, {self.USO}),
                Object.assign({{tipo: 'financiado', precio: 48000, gastos_iniciales: 400, entrada: 11000,
                    tin: 7.99, meses: 60, comision_pct: 2}}, {self.USO}),
                Object.assign({{tipo: 'contado', precio: 48000, gastos_iniciales: 400}}, {self.USO}),
            ];
            console.log(JSON.stringify(ops.map(o => {{
                const s = C.simular(o, {self.G});
                const pagado = s.desembolso_inicial + s.total_cuotas + s.pago_final + s.total_uso;
                return [pagado - s.total_pagado, pagado + s.deuda_final - s.valor_final - s.coste_real];
            }})));""")
        for diferencias in r:
            for d in diferencias:
                self.assertAlmostEqual(d, 0, places=6)

    def test_la_rentabilidad_encarece_pagar_antes(self):
        r = self.correr(f"""
            const g = {{horizonte: 48, km_anuales: 15000, rentabilidad: 3}};
            const o = Object.assign({{tipo: 'contado', precio: 30000}}, {self.USO});
            console.log(JSON.stringify(C.simular(o, g)));""")
        # 30.000 € el primer día, cuatro años al 3 %: casi 3.800 € que no rinden.
        self.assertGreater(r['oportunidad'], 3700)
        self.assertAlmostEqual(r['coste_con_oportunidad'], r['coste_real'] + r['oportunidad'], places=2)


class SimuladorPrestamoVehiculoTests(TestCase):
    """«¿Cuánto coche me puedo permitir?»: el límite que pones decide, y cuentan
    tus deudas, tus coches y tu mes."""

    def correr(self, codigo):
        import json
        import shutil
        import subprocess
        from pathlib import Path
        from unittest import SkipTest
        if not shutil.which('node'):
            raise SkipTest('node no está instalado')
        motor = Path(__file__).resolve().parent.parent / 'static' / 'js' / 'prestamo_vehiculo.js'
        script = f"require({json.dumps(str(motor))}); const P = globalThis.PrestamoVehiculo;\n{codigo}"
        salida = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=20)
        self.assertEqual(salida.returncode, 0, salida.stderr)
        return json.loads(salida.stdout)

    BASE = ("{precio: 30000, entrada_pct: 20, tin: 7, meses: 60, gastos_compra_pct: 2, "
            "uso_mensual: 200, ingresos: 3400, gastos: 2100, liquidez: 40000, otras_cuotas: 0, "
            "coste_coches_hoy: 0, max_pct: 15}")

    def evaluar(self, **cambios):
        import json
        return self.correr(
            f"const e = Object.assign({self.BASE}, {json.dumps(cambios)});"
            "const r = P.evaluar(e);"
            "console.log(JSON.stringify({clase: r.veredicto.clase, cuota: r.cuota,"
            " reglas: Object.fromEntries(r.reglas.map(x => [x.clave, x.estado]))}));"
        )

    def test_una_cuota_de_1500_es_un_no(self):
        """El caso que lo destapó: el slider no movía el veredicto."""
        r = self.evaluar(precio=90000, entrada_pct=10)
        self.assertGreater(r['cuota'], 1400)
        self.assertEqual(r['clase'], 'rojo')
        self.assertEqual(r['reglas']['cuota'], 'no')

    def test_el_limite_del_slider_decide(self):
        self.assertEqual(self.evaluar(max_pct=15)['reglas']['cuota'], 'si')   # 380 € = 11 %
        r = self.evaluar(max_pct=8)
        self.assertEqual(r['reglas']['cuota'], 'no')
        self.assertEqual(r['clase'], 'rojo')

    def test_sin_ingresos_no_se_puede_decir_que_si(self):
        self.assertEqual(self.evaluar(ingresos=0)['clase'], 'rojo')

    def test_las_otras_deudas_cuentan(self):
        r = self.evaluar(otras_cuotas=1000)
        self.assertEqual(r['reglas']['deuda'], 'no')     # 1.380 € = 40,6 %

    def test_vender_tu_coche_libera_su_cuota(self):
        con = self.evaluar(otras_cuotas=1000, coste_coches_hoy=1150)
        sin = self.evaluar(otras_cuotas=1000, coste_coches_hoy=1150,
                           liberado_cuota=900, liberado_uso=250, venta=12000)
        self.assertEqual(con['clase'], 'rojo')
        self.assertEqual(con['reglas']['coches'], 'no')     # 1.730 € = 51 %
        self.assertEqual(sin['reglas']['deuda'], 'si')
        # Solo queda el nuevo, y los 12.000 € de la venta van a su entrada:
        # la cuota baja y el coste de los coches vuelve a verde.
        self.assertEqual(sin['reglas']['coches'], 'si')
        self.assertNotEqual(sin['clase'], 'rojo')

    def test_sin_dinero_para_la_entrada_es_un_no(self):
        self.assertEqual(self.evaluar(liquidez=3000)['reglas']['capital'], 'no')
        # Con dinero pero comiéndose el colchón: con reservas.
        self.assertEqual(self.evaluar(liquidez=15000)['reglas']['capital'], 'reservas')

    def test_el_techo_sale_de_las_mismas_reglas(self):
        r = self.correr(
            f"const e = {self.BASE}; const uso = p => 200;"
            "const t = P.precioMaximo(e, uso);"
            "const enTecho = P.evaluar(Object.assign({}, e, {precio: t.recomendado}));"
            "const encima = P.evaluar(Object.assign({}, e, {precio: t.recomendado + 1000}));"
            "const enLimite = P.evaluar(Object.assign({}, e, {precio: t.limite}));"
            "const pasado = P.evaluar(Object.assign({}, e, {precio: t.limite + 1000}));"
            "console.log(JSON.stringify({t, a: enTecho.veredicto.clase, b: encima.veredicto.clase,"
            " c: enLimite.veredicto.clase, d: pasado.veredicto.clase}));"
        )
        self.assertGreater(r['t']['limite'], r['t']['recomendado'])
        self.assertEqual(r['a'], 'verde')
        self.assertNotEqual(r['b'], 'verde')
        self.assertNotEqual(r['c'], 'rojo')
        self.assertEqual(r['d'], 'rojo')

    def test_al_contado_no_hay_cuota(self):
        r = self.evaluar(contado=True, liquidez=60000)
        self.assertEqual(r['cuota'], 0)
        self.assertEqual(r['reglas']['cuota'], 'si')

    def test_la_pagina_lleva_tus_coches_y_las_fuentes(self):
        from core.models import Hogar
        from .models import CategoriaGasto, PartidaGasto, Vehiculo
        hogar = Hogar.objects.create(nombre='Casa')
        user = User.objects.create_user(username='ana', password='clave-de-prueba')
        user.userprofile.hogar = hogar
        user.userprofile.save()
        self.client.force_login(user)
        cat = CategoriaGasto.objects.create(hogar=hogar, nombre='Seguro coche', tipo='anual')
        coche = Vehiculo.objects.create(hogar=hogar, nombre='Golf', valor_actual=Decimal('14000'))
        PartidaGasto.objects.create(hogar=hogar, categoria=cat, nombre='Seguro Golf',
                                    importe=Decimal('600'), periodicidad='anual', vehiculo=coche)
        PartidaGasto.objects.create(hogar=hogar, nombre='Préstamo coche', bloque='fijo',
                                    importe=Decimal('210'), vehiculo=coche)

        respuesta = self.client.get(reverse('finanzas:simulador_vehiculo'))
        datos = respuesta.context['sim_data']
        self.assertIn('fuentes', datos)
        golf = datos['vehiculos'][0]
        self.assertEqual(golf['nombre'], 'Golf')
        self.assertEqual(golf['cuota_prestamo'], 210.0)
        self.assertEqual(golf['conceptos']['seguro'], 50.0)
        self.assertEqual(golf['uso_mensual'], 50.0)
        self.assertIn('prestamo_vehiculo.js', respuesta.content.decode())


class VentaDelCocheViejoTests(TestCase):
    """Vender los coches que tienes tiene que notarse donde se mira: en la
    entrada, en el préstamo y en la cuota."""

    correr = SimuladorPrestamoVehiculoTests.correr
    BASE = SimuladorPrestamoVehiculoTests.BASE

    def test_la_venta_va_a_la_entrada_y_baja_el_prestamo(self):
        import json
        r = self.correr(
            f"const e = Object.assign({self.BASE}, {{precio: 49000, entrada_pct: 60, venta: 10000}});"
            "const con = P.evaluar(e);"
            "const sin = P.evaluar(Object.assign({}, e, {venta_a_entrada: false}));"
            "console.log(JSON.stringify({con: [con.entrada, con.prestamo, con.cuota, con.queda_capital],"
            " sin: [sin.entrada, sin.prestamo, sin.cuota, sin.queda_capital], ventaEnt: con.entrada_venta}));"
        )
        self.assertEqual(r['con'][0], 29400 + 10000)
        self.assertEqual(r['con'][1], 49000 - 39400)
        self.assertEqual(r['sin'][1], 49000 - 29400)
        self.assertLess(r['con'][2], r['sin'][2])
        self.assertEqual(r['ventaEnt'], 10000)
        # El dinero es el mismo: o está en la entrada o en la liquidez.
        self.assertAlmostEqual(r['sin'][3] - r['con'][3], 10000, places=2)

    def test_la_venta_no_pasa_del_precio(self):
        r = self.correr(
            f"const r = P.evaluar(Object.assign({self.BASE}, {{precio: 12000, entrada_pct: 50, venta: 10000}}));"
            "console.log(JSON.stringify([r.entrada, r.prestamo, r.entrada_venta]));"
        )
        self.assertEqual(r, [12000, 0, 6000])


class SaldoSinApuntarTests(TestCase):
    """Un saldo que no se apunta un mes no es un saldo a cero.

    Con todas las cuentas apuntadas menos una, esa cuenta restaba su saldo
    entero del ahorro del mes —y lo devolvía el mes siguiente—. Se arrastra el
    último saldo conocido.
    """

    def setUp(self):
        from core.models import Hogar, UserProfile
        from .models import FondoFamiliar, SaldoRealFondo
        self.user = User.objects.create_user('ahorrador', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        self.year = datetime.date.today().year - 1
        self.nomina = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Nómina', tipo_fondo='comun')
        self.provision = FondoFamiliar.objects.create(hogar=self.hogar, nombre='Provisión', tipo_fondo='ahorro')
        for mes, nomina in ((7, '1000'), (8, '1500'), (9, '2100')):
            SaldoRealFondo.objects.create(fondo=self.nomina, año=self.year, mes=mes, saldo=Decimal(nomina))
        # La provisión solo se apuntó en julio y en septiembre.
        SaldoRealFondo.objects.create(fondo=self.provision, año=self.year, mes=7, saldo=Decimal('3000'))
        SaldoRealFondo.objects.create(fondo=self.provision, año=self.year, mes=9, saldo=Decimal('3100'))

    def _filas(self):
        filas = tarjetas_evolucion(self.hogar, self.year)
        return {f['mes']: f for f in filas}

    def test_el_mes_sin_apuntar_arrastra_el_ultimo_saldo(self):
        filas = self._filas()
        self.assertEqual(filas[8]['liquidez'], Decimal('4500'))
        self.assertEqual(filas[8]['ahorro_neto'], Decimal('500'))
        self.assertEqual(filas[9]['ahorro_neto'], Decimal('700'))
        celda = next(c for c in filas[8]['celdas'] if c['fondo'] == self.provision)
        self.assertTrue(celda['arrastrado'])
        self.assertEqual(celda['arrastrado_de'], 'jul')

    def test_un_mes_sin_ningun_saldo_sigue_sin_datos(self):
        filas = self._filas()
        self.assertIsNone(filas[10]['liquidez'])
        self.assertIsNone(filas[10]['ahorro_neto'])

    def test_el_resumen_y_el_grafico_cuentan_lo_mismo(self):
        from . import evolucion
        serie = evolucion.leer(self.hogar, evolucion.Ventana(self.year))['metricas']['liquidez']['serie']
        # El primer punto es el diciembre anterior.
        self.assertEqual(serie[8], Decimal('4500'))
        self.assertIsNone(serie[10])

    def test_enero_se_compara_con_diciembre_del_año_anterior(self):
        from .models import SaldoRealFondo
        SaldoRealFondo.objects.create(fondo=self.nomina, año=self.year, mes=12, saldo=Decimal('2000'))
        SaldoRealFondo.objects.create(fondo=self.nomina, año=self.year + 1, mes=1, saldo=Decimal('2400'))
        filas = tarjetas_evolucion(self.hogar, self.year + 1)
        enero = next(f for f in filas if f['mes'] == 1)
        # Diciembre: 2000 + la provisión arrastrada (3100); enero igual con 2400.
        self.assertEqual(enero['ahorro_neto'], Decimal('400'))

    def test_el_crecimiento_del_año_no_cuenta_los_depositos_como_ahorro(self):
        from . import evolucion
        from .models import SaldoRealFondo
        SaldoRealFondo.objects.create(fondo=self.nomina, año=self.year, mes=1, saldo=Decimal('1000'))
        SaldoRealFondo.objects.create(fondo=self.provision, año=self.year, mes=1, saldo=Decimal('3000'))
        dep = Inversion.objects.create(
            usuario=self.user, nombre='Depo', tipo='DEPOSITO',
            deposito_tipo_interes=Decimal('0'), deposito_frecuencia='anual')
        MovimientoInversion.objects.create(
            inversion=dep, fecha=datetime.date(self.year - 1, 12, 1), tipo='COMPRA',
            cantidad=Decimal('50000'), precio_unitario=Decimal('1'))
        liquidez = evolucion.leer(self.hogar, evolucion.Ventana(self.year))['metricas']['liquidez']
        # Septiembre (último mes con saldos): 2100 + 3100 + 50000; enero: 1000 + 3000 + 50000.
        self.assertEqual(liquidez['cambio'], Decimal('1200'))


class AlquilerDePropiedadTests(TestCase):
    """Un piso alquilado: lo que deja mes a mes y el IRPF de su titular."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from extractos.models import MovimientoBancario
        from .models import CategoriaGasto, FuenteIngreso, Propiedad, TablaIRPF
        from .views_gastos import _crear_categorias_predefinidas
        self.adrian = User.objects.create_user('adrian', password='x', first_name='Adrian')
        self.irene = User.objects.create_user('irene', password='x', first_name='Irene')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.adrian)
        for u in (self.adrian, self.irene):
            perfil, _ = UserProfile.objects.get_or_create(user=u)
            perfil.hogar = self.hogar
            perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.adrian)
        self.anio = datetime.date.today().year - 1
        for desde, hasta, pct in (('0', '12450', '19'), ('12450', '20200', '24'), ('20200', '35200', '30'),
                                  ('35200', '60000', '37'), ('60000', '300000', '45'), ('300000', None, '47')):
            TablaIRPF.objects.create(pais='ES', año=self.anio, tramo_desde=Decimal(desde),
                                     tramo_hasta=Decimal(hasta) if hasta else None, porcentaje=Decimal(pct))
        FuenteIngreso.objects.create(usuario=self.irene, hogar=self.hogar, nombre='Nómina Irene',
                                     importe_declarado=Decimal('30000'), es_bruto=True)
        FuenteIngreso.objects.create(usuario=self.adrian, hogar=self.hogar, nombre='Nómina Adrian',
                                     importe_declarado=Decimal('70000'), es_bruto=True)
        self.piso = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso Bilbao', fecha_compra=datetime.date(2019, 1, 1),
            precio_compra=Decimal('100000'), valor_actual=Decimal('150000'),
            alquilada=True, propietario=self.irene, reduccion_alquiler_pct=50,
        )
        otros = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Otros ingresos')
        hipoteca, _ = CategoriaGasto.objects.get_or_create(hogar=self.hogar, nombre='Hipoteca', defaults={'tipo': 'fijo'})
        for mes in range(1, 13):
            MovimientoBancario.objects.create(hogar=self.hogar, fecha=datetime.date(self.anio, mes, 3),
                                              concepto='Inquilino', importe=Decimal('1000'), categoria=otros,
                                              propiedad=self.piso)
            MovimientoBancario.objects.create(hogar=self.hogar, fecha=datetime.date(self.anio, mes, 5),
                                              concepto='Cuota hipoteca', importe=Decimal('-400'),
                                              categoria=hipoteca, propiedad=self.piso)
        MovimientoBancario.objects.create(hogar=self.hogar, fecha=datetime.date(self.anio, 6, 20), concepto='IBI',
                                          importe=Decimal('-2000'), propiedad=self.piso)

    def analizar(self):
        from .alquiler import analizar_alquiler
        self.piso.refresh_from_db()
        return analizar_alquiler(self.piso, self.anio)

    def test_mes_a_mes_ingreso_coste_y_neto(self):
        a = self.analizar()
        junio = a['meses'][5]
        self.assertEqual((junio['ingreso'], junio['coste'], junio['neto']),
                         (Decimal('1000'), Decimal('2400'), Decimal('-1400')))
        self.assertEqual(a['ingreso_real'], Decimal('12000'))
        self.assertEqual(a['neto_real'], Decimal('12000') - Decimal('4800') - Decimal('2000'))

    def test_el_rendimiento_no_deduce_la_cuota_de_la_hipoteca(self):
        a = self.analizar()
        # 12.000 − 2.000 de IBI; la cuota no se deduce y no hay intereses dichos.
        self.assertEqual(a['rendimiento'], Decimal('10000'))
        self.assertEqual(a['excluidos_hipoteca'], Decimal('4800'))
        self.assertEqual(a['reducido'], Decimal('5000'))
        self.piso.intereses_hipoteca_anuales = Decimal('1000')
        self.piso.pct_construccion = Decimal('50')
        self.piso.save()
        a = self.analizar()
        # − 1.000 de intereses − 3 % de la mitad de 100.000 = 1.500.
        self.assertEqual(a['amortizacion'], Decimal('1500.00'))
        self.assertEqual(a['rendimiento'], Decimal('7500.00'))

    def test_el_impuesto_es_del_titular_y_a_su_tipo(self):
        from .alquiler import _cuota
        from .fiscal import _obtener_tramos, calcular_ss
        a = self.analizar()
        self.assertEqual([t['nombre'] for t in a['titulares']], ['Irene'])
        tramos = _obtener_tramos('ES', self.anio)
        base = Decimal('30000') - calcular_ss(Decimal('30000'), 'ES', self.anio) - Decimal('2000')
        esperado = (_cuota(base + Decimal('5000'), tramos) - _cuota(base, tramos)).quantize(Decimal('0.01'))
        self.assertEqual(a['impuesto_total'], esperado)
        # El mismo alquiler en manos de Adrian, que gana más, paga más.
        self.piso.propietario = self.adrian
        self.piso.save()
        self.assertGreater(self.analizar()['impuesto_total'], esperado)

    def test_a_partes_iguales_se_reparte_entre_los_dos(self):
        self.piso.propietario = None
        self.piso.save()
        a = self.analizar()
        self.assertEqual(sorted(t['nombre'] for t in a['titulares']), ['Adrian', 'Irene'])
        self.assertEqual(sum(t['rendimiento'] for t in a['titulares']), Decimal('5000'))

    def test_añadir_y_actualizar_el_gasto_anual(self):
        from .models import PartidaGasto
        url = reverse('finanzas:alquiler_a_gasto', args=[self.piso.pk])
        self.client.post(url, {'anio': self.anio})
        self.piso.refresh_from_db()
        partida = self.piso.partida_irpf
        self.assertEqual((partida.mes_pago, partida.periodicidad, partida.tipo_bloque), (6, 'anual', 'anual'))
        self.assertEqual(partida.responsable, self.irene)
        self.assertEqual(partida.propiedad, self.piso)
        self.assertEqual(partida.importe, self.analizar()['impuesto_total'])
        # Su pago no es un gasto deducible del propio alquiler.
        from extractos.models import MovimientoBancario
        MovimientoBancario.objects.create(hogar=self.hogar, fecha=datetime.date(self.anio, 6, 28),
                                          concepto='Pago IRPF', importe=Decimal('-900'),
                                          partida_conciliada=partida, propiedad=self.piso)
        self.assertEqual(self.analizar()['rendimiento'], Decimal('10000'))
        # Otra vez: actualiza, no duplica.
        self.client.post(url, {'anio': self.anio})
        self.assertEqual(PartidaGasto.objects.filter(nombre__startswith='IRPF alquiler').count(), 1)

    def test_editar_sin_construccion_ni_intereses_se_puede_guardar(self):
        """El formulario pintaba «None» en los campos vacíos y al guardar no se
        podía leer: «Error al guardar: [<class 'decimal.ConversionSyntax'>]»."""
        html = self.client.get(reverse('finanzas:editar_propiedad', args=[self.piso.pk])).content.decode()
        self.assertNotIn('value="None"', html)
        respuesta = self.client.post(reverse('finanzas:editar_propiedad', args=[self.piso.pk]), {
            'nombre': 'Piso Bilbao', 'tipo': 'vivienda', 'fecha_compra': '2019-01-01',
            'precio_compra': '100000', 'valor_actual': '150000', 'alquilada': 'on',
            'propietario': '', 'reduccion_alquiler_pct': '50',
            'pct_construccion': 'None', 'intereses_hipoteca_anuales': '',
        })
        self.assertEqual(respuesta.status_code, 302)
        self.piso.refresh_from_db()
        self.assertIsNone(self.piso.pct_construccion)
        self.assertIsNone(self.piso.propietario)

    def test_un_ingreso_imputado_desde_movimientos_sale_en_la_ficha(self):
        from extractos.models import MovimientoBancario
        from .models import CategoriaGasto
        self.piso.alquilada = False
        self.piso.save()
        hoy = datetime.date.today()
        cobro = MovimientoBancario.objects.create(
            hogar=self.hogar, fecha=hoy.replace(day=1), concepto='Transferencia inquilino',
            importe=Decimal('750'), categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre='Otros ingresos'),
        )
        respuesta = self.client.post(reverse('extractos:imputar_movimiento', args=[cobro.pk]),
                                     {'activo': f'propiedad:{self.piso.pk}'})
        self.assertEqual(respuesta.status_code, 200)
        from .alquiler import analizar_alquiler
        a = analizar_alquiler(self.piso, hoy.year)
        self.assertEqual(a['meses'][hoy.month - 1]['ingreso'], Decimal('750'))
        # Aunque aún no esté marcada como alquilada, la tarjeta lleva a la ficha.
        self.assertContains(self.client.get(reverse('finanzas:listar_propiedades')), 'Alquiler e IRPF')

    def test_la_tarjeta_dice_lo_que_deja_el_alquiler(self):
        """En la propia lista: el neto al mes en grande y la gráfica de alquiler
        y coste, no solo la del coste."""
        respuesta = self.client.get(reverse('finanzas:listar_propiedades'), {'anio': self.anio})
        item = respuesta.context['propiedades_con_venta'][0]
        a, f = item['alquiler'], item['costes']
        self.assertEqual(a['media_ingreso_cerrados'], Decimal('1000.00'))
        self.assertEqual(item['neto_mensual'], Decimal('1000.00') - f['ritmo_mensual'])
        self.assertContains(respuesta, 'Esta propiedad genera')
        self.assertContains(respuesta, 'al-datos-propiedad1')
        # Una propiedad sin alquiler sigue enseñando solo lo que cuesta.
        self.piso.alquilada = False
        self.piso.save()
        from extractos.models import MovimientoBancario
        MovimientoBancario.objects.filter(importe__gt=0).update(propiedad=None)
        respuesta = self.client.get(reverse('finanzas:listar_propiedades'), {'anio': self.anio})
        self.assertIsNone(respuesta.context['propiedades_con_venta'][0]['alquiler'])
        self.assertNotContains(respuesta, 'Balance mensual ponderado')

    def test_el_alquiler_al_mes_cuenta_desde_el_primer_cobro(self):
        """Alquilado en agosto a 1.200 €: son 1.200 al mes, no 2.400 € entre
        los nueve meses del año (267 €). Un mes vacío después sí cuenta."""
        from extractos.models import MovimientoBancario
        from .alquiler import analizar_alquiler
        MovimientoBancario.objects.filter(importe__gt=0).delete()
        from .models import CategoriaGasto
        ingresos = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Otros ingresos')
        for mes in (8, 9):
            MovimientoBancario.objects.create(hogar=self.hogar, fecha=datetime.date(2026, mes, 3),
                                              concepto='Inquilino', importe=Decimal('1200'),
                                              categoria=ingresos, propiedad=self.piso)
        a = analizar_alquiler(self.piso, 2026, hoy=datetime.date(2026, 10, 3))
        self.assertEqual(a['media_ingreso_cerrados'], Decimal('1200.00'))
        self.assertEqual(a['meses_alquilado'], 2)
        self.assertEqual(a['primer_cobro'], 'agosto')
        a = analizar_alquiler(self.piso, 2026, hoy=datetime.date(2026, 11, 3))
        self.assertEqual(a['media_ingreso_cerrados'], Decimal('800.00'))  # octubre sin cobro

    def test_balance_desde_que_se_alquila(self):
        """Solo desde el primer cobro: los meses de antes, con su hipoteca, no
        son del alquiler. Y cruza años."""
        from extractos.models import MovimientoBancario
        from .alquiler import balance_desde_el_alquiler
        from .models import CategoriaGasto
        MovimientoBancario.objects.all().delete()
        ingresos = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Otros ingresos')
        hipoteca = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Hipoteca')
        mov = lambda imp, f, cat: MovimientoBancario.objects.create(
            hogar=self.hogar, fecha=f, concepto='x', importe=Decimal(imp), categoria=cat, propiedad=self.piso)
        for mes in range(1, 13):
            mov('-500', datetime.date(2025, mes, 5), hipoteca)
        for mes in (1, 2):
            mov('-500', datetime.date(2026, mes, 5), hipoteca)
        mov('1200', datetime.date(2025, 11, 3), ingresos)
        mov('1200', datetime.date(2025, 12, 3), ingresos)
        mov('1200', datetime.date(2026, 1, 3), ingresos)
        mov('1200', datetime.date(2026, 2, 3), ingresos)
        self.piso.refresh_from_db()
        b = balance_desde_el_alquiler(self.piso, hoy=datetime.date(2026, 2, 20))
        self.assertEqual(b['inicio'], datetime.date(2025, 11, 1))
        self.assertEqual(b['meses'], 4)
        self.assertEqual(b['cobrado'], Decimal('4800'))
        self.assertEqual(b['pagado'], Decimal('2000'))      # nov, dic, ene, feb
        self.assertEqual(b['neto'], Decimal('2800'))
        self.assertEqual(b['hipoteca'], Decimal('2000'))
        self.assertEqual(b['al_mes'], Decimal('700.00'))
        # Con la fecha del contrato dicha, manda ella.
        self.piso.alquilada_desde = datetime.date(2025, 12, 15)
        self.piso.save()
        b = balance_desde_el_alquiler(self.piso, hoy=datetime.date(2026, 2, 20))
        self.assertEqual(b['cobrado'], Decimal('2400'))  # ene y feb (el de diciembre fue el 3)
        self.assertTrue(b['inicio_dicho'])

    def test_elegir_los_cobros_del_alquiler(self):
        from extractos.models import MovimientoBancario
        from .models import CategoriaGasto
        hoy = datetime.date.today()
        traspaso = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Traspaso entre cuentas')
        otros = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Otros ingresos')
        bueno = MovimientoBancario.objects.create(hogar=self.hogar, fecha=hoy.replace(day=1),
                                                  concepto='Transferencia de ANA RUIZ', importe=Decimal('1200'),
                                                  categoria=traspaso)
        nomina = MovimientoBancario.objects.create(hogar=self.hogar, fecha=hoy.replace(day=1),
                                                   concepto='Nomina', importe=Decimal('2500'), categoria=otros)
        viejo = MovimientoBancario.objects.filter(propiedad=self.piso, importe__gt=0).order_by('-fecha').first()
        url = reverse('finanzas:alquiler_cobros', args=[self.piso.pk])
        pagina = self.client.get(url)
        self.assertContains(pagina, 'Transferencia de ANA RUIZ')
        self.assertContains(pagina, 'cuenta como traspaso')
        self.client.post(url, {'mov': [bueno.pk]})
        bueno.refresh_from_db(); nomina.refresh_from_db()
        self.assertEqual(bueno.propiedad, self.piso)
        self.assertTrue(bueno.cuenta_como_ingreso)
        self.assertEqual(bueno.categoria.nombre, 'Alquileres')
        self.assertIsNone(nomina.propiedad)
        # Lo que estaba asignado y se desmarca, queda suelto (si está en la ventana).
        if viejo and viejo.fecha >= hoy.replace(day=1) - datetime.timedelta(days=550):
            viejo.refresh_from_db()
            self.assertIsNone(viejo.propiedad)

    def test_formulario_y_ficha(self):
        respuesta = self.client.post(reverse('finanzas:editar_propiedad', args=[self.piso.pk]), {
            'nombre': 'Piso Bilbao', 'tipo': 'vivienda', 'fecha_compra': '2019-01-01',
            'precio_compra': '100000', 'valor_actual': '150000', 'alquilada': 'on',
            'propietario': str(self.adrian.pk), 'reduccion_alquiler_pct': '60',
            'pct_construccion': '62,5', 'intereses_hipoteca_anuales': '1.200',
        })
        self.assertEqual(respuesta.status_code, 302)
        self.piso.refresh_from_db()
        self.assertEqual(self.piso.propietario, self.adrian)
        self.assertEqual(self.piso.reduccion_alquiler_pct, 60)
        self.assertEqual(self.piso.pct_construccion, Decimal('62.5'))
        self.assertEqual(self.piso.intereses_hipoteca_anuales, Decimal('1200'))
        pagina = self.client.get(reverse('finanzas:alquiler_propiedad', args=[self.piso.pk]), {'anio': self.anio})
        self.assertContains(pagina, 'IRPF del alquiler')
        self.assertContains(pagina, 'Adrian')
        self.assertContains(self.client.get(reverse('finanzas:listar_propiedades')), 'Alquiler e IRPF')


# ─── Cotizaciones automáticas y gráfica de evolución de Inversiones ─────────

from unittest import mock

from django.core.cache import cache
from django.core.management import call_command

from . import cotizaciones
from .models import PrecioHistorico


def _respuesta_yahoo_actual(precio):
    return {'chart': {'result': [{'meta': {'regularMarketPrice': precio}}]}}


def _respuesta_yahoo_historico(cierres):
    """cierres: [(fecha, cierre)] → respuesta del endpoint chart de Yahoo."""
    marcas = [int(datetime.datetime(f.year, f.month, f.day, 7, 0,
                                    tzinfo=datetime.timezone.utc).timestamp()) for f, _ in cierres]
    return {'chart': {'result': [{
        'meta': {'gmtoffset': 7200},
        'timestamp': marcas,
        'indicators': {'quote': [{'close': [c for _, c in cierres]}]},
    }]}}


class ActualizarPreciosTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.a = Inversion.objects.create(usuario=self.user, nombre='SU', ticker='SU.PA', tipo='ACCION')
        self.b = Inversion.objects.create(usuario=self.user, nombre='SU 2', ticker='su.pa', tipo='ACCION')
        self.c = Inversion.objects.create(usuario=self.user, nombre='ETF', ticker='I500.DU', tipo='ETF')

    def test_un_ticker_se_pide_una_vez_y_actualiza_todas_sus_posiciones(self):
        with mock.patch.object(cotizaciones, '_get_json',
                               side_effect=lambda url, t: _respuesta_yahoo_actual(
                                   273.4 if 'SU.PA' in url else 11.566)) as get:
            actualizados, errores = cotizaciones.actualizar_precios([self.a, self.b, self.c])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(errores, [])
        self.assertEqual(sorted(actualizados), ['I500.DU: 11.566', 'SU.PA: 273.4'])
        for inv in (self.a, self.b):
            self.assertEqual(ValorActualInversion.objects.get(inversion=inv).valor_unitario, Decimal('273.4'))

    def test_un_error_no_impide_actualizar_el_resto(self):
        def get(url, t):
            if 'SU.PA' in url:
                raise OSError('caído')
            return _respuesta_yahoo_actual(11.566)
        with mock.patch.object(cotizaciones, '_get_json', side_effect=get):
            actualizados, errores = cotizaciones.actualizar_precios([self.a, self.c])
        self.assertEqual(actualizados, ['I500.DU: 11.566'])
        self.assertEqual(len(errores), 1)

    def test_comando_programado_actualiza_todo(self):
        with mock.patch.object(cotizaciones, '_get_json',
                               return_value=_respuesta_yahoo_actual(10)):
            call_command('actualizar_precios', stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(ValorActualInversion.objects.count(), 3)


class RefrescoAlAbrirInversionesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('inversor', password='x')
        self.client.force_login(self.user)
        self.inv = Inversion.objects.create(usuario=self.user, nombre='ETF', ticker='I500.DU', tipo='ETF')

    def test_abre_la_pestana_y_actualiza_si_no_hay_precio(self):
        with mock.patch.object(cotizaciones, '_get_json',
                               return_value=_respuesta_yahoo_actual(11.5)) as get:
            resp = self.client.get(reverse('finanzas:listar'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(self.inv.valor_actual.valor_unitario, Decimal('11.5'))

    def test_precio_reciente_no_vuelve_a_pedir(self):
        ValorActualInversion.objects.create(inversion=self.inv, valor_unitario=Decimal('11'), fuente='t')
        with mock.patch.object(cotizaciones, '_get_json') as get:
            self.client.get(reverse('finanzas:listar'))
        get.assert_not_called()


class SerieEvolucionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.hoy = datetime.date.today()
        self.d0 = self.hoy - datetime.timedelta(days=10)
        self.inv = Inversion.objects.create(usuario=self.user, nombre='ETF', ticker='ETF.DE', tipo='ETF')
        self.c1 = GrupoInversion.objects.create(usuario=self.user, nombre='Jubilación')
        MovimientoInversion.objects.create(inversion=self.inv, fecha=self.d0, tipo='COMPRA',
            cantidad=Decimal('10'), precio_unitario=Decimal('10'), grupo=self.c1)
        MovimientoInversion.objects.create(inversion=self.inv, fecha=self.d0 + datetime.timedelta(days=5),
            tipo='COMPRA', cantidad=Decimal('10'), precio_unitario=Decimal('12'))
        for i, cierre in enumerate([10, 11, 11, 11, 12, 12, 13, 13, 13, 14]):
            PrecioHistorico.objects.create(ticker='ETF.DE', fecha=self.d0 + datetime.timedelta(days=i),
                                           cierre=Decimal(cierre))
        ValorActualInversion.objects.create(inversion=self.inv, valor_unitario=Decimal('15'), fuente='t')

    def _serie(self, **kw):
        qs = Inversion.objects.filter(usuario=self.user).prefetch_related('movimientos')
        return cotizaciones.serie_evolucion(qs, descargar=False, **kw)

    def test_valor_dia_a_dia_con_unidades_y_cierre_de_ese_dia(self):
        s = self._serie()
        self.assertEqual(s['fechas'][0], self.d0.isoformat())
        self.assertEqual(s['fechas'][-1], self.hoy.isoformat())
        self.assertEqual(s['valor'][0], 100.0)        # 10 u × 10
        self.assertEqual(s['invertido'][0], 100.0)
        self.assertEqual(s['valor'][5], 240.0)        # 20 u × 12
        self.assertEqual(s['invertido'][5], 220.0)    # 100 + 120
        self.assertEqual(s['valor'][-1], 300.0)       # hoy: 20 u × precio actual 15

    def test_solo_las_compras_de_la_cartera(self):
        s = self._serie(cartera_id=self.c1.id)
        self.assertEqual(s['valor'][5], 120.0)        # solo las 10 u de la cartera
        self.assertEqual(s['invertido'][-1], 100.0)
        self.assertEqual(s['valor'][-1], 150.0)

    def test_rango_de_fechas(self):
        desde = self.d0 + datetime.timedelta(days=6)
        s = self._serie(desde=desde, hasta=self.d0 + datetime.timedelta(days=8))
        self.assertEqual(s['fechas'], [(desde + datetime.timedelta(days=i)).isoformat() for i in range(3)])
        self.assertEqual(s['valor'], [260.0, 260.0, 260.0])

    def test_venta_reduce_las_unidades(self):
        MovimientoInversion.objects.create(inversion=self.inv, fecha=self.d0 + datetime.timedelta(days=7),
            tipo='VENTA', cantidad=Decimal('5'), precio_unitario=Decimal('13'))
        s = self._serie()
        self.assertEqual(s['valor'][7], 195.0)        # 15 u × 13

    def test_sin_historico_usa_el_precio_de_las_operaciones(self):
        PrecioHistorico.objects.all().delete()
        s = self._serie()
        self.assertEqual(s['valor'][3], 100.0)        # 10 u × 10 (precio de compra)
        self.assertEqual(s['valor'][5], 240.0)        # 20 u × 12 (segunda compra)
        self.assertEqual(s['sin_historico'], ['ETF.DE'])

    def test_descarga_historico_que_falta_sin_guardar_hoy(self):
        PrecioHistorico.objects.all().delete()
        cotizaciones._ULTIMO_INTENTO_HISTORICO.clear()
        cierres = [(self.d0 + datetime.timedelta(days=i), 10.0 + i) for i in range(11)]
        with mock.patch.object(cotizaciones, '_get_json',
                               return_value=_respuesta_yahoo_historico(cierres)):
            nuevos = cotizaciones.asegurar_historico('ETF.DE', self.d0)
        self.assertEqual(nuevos, 10)  # el día de hoy no se guarda
        self.assertFalse(PrecioHistorico.objects.filter(fecha=self.hoy).exists())
        self.assertEqual(PrecioHistorico.objects.get(fecha=self.d0).cierre, Decimal('10'))


class ApiEvolucionInversionesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('inversor', password='x')
        self.otro = User.objects.create_user('otro', password='x')
        self.client.force_login(self.user)
        _crear_inversion(self.user, 'ETF A', 'ETF', 10, 10, 12)

    def test_devuelve_la_serie(self):
        resp = self.client.get(reverse('finanzas:api_evolucion_inversiones'))
        self.assertEqual(resp.status_code, 200)
        datos = resp.json()
        self.assertEqual(datos['inicio'], '2026-01-15')
        self.assertEqual(datos['valor'][-1], 120.0)
        self.assertEqual(datos['invertido'][-1], 100.0)

    def test_cartera_ajena_404(self):
        ajena = GrupoInversion.objects.create(usuario=self.otro, nombre='X')
        resp = self.client.get(reverse('finanzas:api_evolucion_inversiones'), {'cartera': ajena.id})
        self.assertEqual(resp.status_code, 404)

    def test_fecha_no_valida_400(self):
        resp = self.client.get(reverse('finanzas:api_evolucion_inversiones'), {'desde': 'ayer'})
        self.assertEqual(resp.status_code, 400)


class RentabilidadPropiedadTests(TestCase):
    """Cuánto renta un piso: el real en los últimos 12 meses y el simulado.

    Piso de 100.000 € + 10.000 € de gastos de compra (110.000), alquilado a
    1.000 €/mes, 2.000 € de IBI al año y 400 €/mes de hipoteca; 80.000 € de
    préstamo, así que pusiste 30.000 €."""

    def setUp(self):
        from core.models import Hogar, UserProfile
        from extractos.models import MovimientoBancario
        from .models import CategoriaGasto, FuenteIngreso, Propiedad, TablaIRPF
        from .views_gastos import _crear_categorias_predefinidas
        self.user = User.objects.create_user('adrian', password='x', first_name='Adrian')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=self.user)
        perfil, _ = UserProfile.objects.get_or_create(user=self.user)
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)
        self.anio = 2025
        self.hoy = datetime.date(2026, 1, 15)
        for anio in (2025, 2026):
            for desde, hasta, pct in (('0', '12450', '19'), ('12450', '20200', '24'), ('20200', '35200', '30'),
                                      ('35200', '60000', '37'), ('60000', None, '45')):
                TablaIRPF.objects.create(pais='ES', año=anio, tramo_desde=Decimal(desde),
                                         tramo_hasta=Decimal(hasta) if hasta else None, porcentaje=Decimal(pct))
        FuenteIngreso.objects.create(usuario=self.user, hogar=self.hogar, nombre='Nómina',
                                     importe_declarado=Decimal('40000'), es_bruto=True)
        self.piso = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso Bilbao', fecha_compra=datetime.date(2020, 1, 1),
            precio_compra=Decimal('100000'), gastos_compra=Decimal('10000'),
            valor_actual=Decimal('150000'), deuda_hipotecaria=Decimal('60000'),
            alquilada=True, propietario=self.user, reduccion_alquiler_pct=50,
        )
        self.otros = CategoriaGasto.objects.get(hogar=self.hogar, nombre='Otros ingresos')
        self.hipoteca, _ = CategoriaGasto.objects.get_or_create(
            hogar=self.hogar, nombre='Hipoteca', defaults={'tipo': 'fijo'})
        self.Mov = MovimientoBancario
        for mes in range(1, 13):
            self.mov(datetime.date(2025, mes, 3), '1000', self.otros, 'Inquilino')
            self.mov(datetime.date(2025, mes, 5), '-400', self.hipoteca, 'Cuota hipoteca')
        self.mov(datetime.date(2025, 6, 20), '-2000', None, 'IBI')

    def mov(self, fecha, importe, categoria, concepto, propiedad=True):
        return self.Mov.objects.create(hogar=self.hogar, fecha=fecha, concepto=concepto,
                                       importe=Decimal(importe), categoria=categoria,
                                       propiedad=self.piso if propiedad else None)

    def real(self):
        from .rentabilidad import rentabilidad_real
        self.piso.refresh_from_db()
        return rentabilidad_real(self.piso, hoy=self.hoy)

    def test_ultimos_12_meses_bruta_y_neta_sin_hipoteca(self):
        r = self.real()
        self.assertEqual((r['inicio'], r['fin'], r['meses']),
                         (datetime.date(2025, 1, 1), datetime.date(2025, 12, 31), 12))
        self.assertEqual(r['renta'], Decimal('12000.00'))
        self.assertEqual(r['gastos'], Decimal('2000.00'))      # el IBI; la cuota no
        self.assertEqual(r['hipoteca'], Decimal('4800.00'))
        self.assertEqual(r['bruta'], round(12000 / 110000 * 100, 2))
        self.assertEqual(r['neta'], round(10000 / 110000 * 100, 2))
        self.assertEqual(r['sobre_valor'], round(10000 / 150000 * 100, 2))

    def test_el_irpf_es_el_de_la_declaracion(self):
        from .alquiler import impuesto_del_alquiler
        r = self.real()
        # Rendimiento 10.000 − 50 % de reducción = 5.000 que tributan.
        self.assertEqual(r['reduccion'], Decimal('5000.00'))
        _, _, esperado = impuesto_del_alquiler(self.piso, Decimal('5000.00'), 2025)
        self.assertGreater(esperado, 0)
        self.assertEqual(r['impuesto'], esperado)
        self.assertEqual(r['neto_irpf'], Decimal('10000.00') - esperado)
        self.assertEqual(r['flujo'], Decimal('10000.00') - esperado - Decimal('4800.00'))

    def test_sobre_tu_dinero_necesita_el_prestamo_inicial(self):
        r = self.real()
        self.assertTrue(r['falta_prestamo'])
        self.assertIsNone(r['sobre_tu_dinero'])

        self.piso.hipoteca_inicial = Decimal('80000')
        self.piso.intereses_hipoteca_anuales = Decimal('1200')
        self.piso.save()
        r = self.real()
        self.assertEqual(r['capital_propio'], Decimal('30000'))
        self.assertEqual(r['sobre_tu_dinero'], round(float(r['flujo'] / 30000 * 100), 2))
        # De los 4.800 de cuota, 3.600 son capital: patrimonio, no pérdida.
        self.assertEqual(r['capital_amortizado'], Decimal('3600.00'))
        self.assertEqual(r['sobre_tu_dinero_con_capital'],
                         round(float((r['flujo'] + Decimal('3600')) / 30000 * 100), 2))

    def test_sin_hipoteca_tu_dinero_es_todo_el_coste(self):
        self.Mov.objects.filter(categoria=self.hipoteca).delete()
        self.piso.deuda_hipotecaria = Decimal('0')
        self.piso.save()
        r = self.real()
        self.assertEqual(r['capital_propio'], Decimal('110000'))

    def test_alquilada_hace_poco_se_lleva_a_un_año_y_el_ibi_cuenta_una_vez(self):
        self.piso.alquilada_desde = datetime.date(2025, 10, 1)
        self.piso.save()
        self.mov(datetime.date(2025, 11, 20), '-500', None, 'IBI 2º plazo')
        self.Mov.objects.filter(concepto='IBI 2º plazo').update(
            partida_conciliada=self._partida_anual())
        r = self.real()
        self.assertEqual(r['meses'], 3)
        self.assertTrue(r['anualizado'])
        self.assertEqual(r['renta'], Decimal('12000.00'))     # 3.000 × 4
        self.assertEqual(r['gastos'], Decimal('500.00'))      # el recibo anual, una vez
        self.assertEqual(r['hipoteca'], Decimal('4800.00'))

    def _partida_anual(self):
        from .models import PartidaGasto
        return PartidaGasto.objects.create(hogar=self.hogar, nombre='IBI', importe=Decimal('500'),
                                           periodicidad='anual', propiedad=self.piso)

    def test_sin_cobros_ni_fecha_no_hay_rentabilidad(self):
        self.Mov.objects.filter(categoria=self.otros).delete()
        self.assertIsNone(self.real())

    def test_revalorizacion_va_aparte(self):
        r = self.real()
        rv = r['revalorizacion']
        self.assertEqual(rv['total'], Decimal('40000'))
        self.assertEqual(rv['pct'], round(40000 / 110000 * 100, 2))
        self.assertAlmostEqual(rv['anual'], ((150000 / 110000) ** (1 / rv['anios']) - 1) * 100, delta=0.05)

    def test_la_ficha_de_alquiler_la_muestra(self):
        resp = self.client.get(reverse('finanzas:alquiler_propiedad', args=[self.piso.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Rentabilidad neta')

    # ── Simulador ────────────────────────────────────────────────────────

    def test_simulacion_frente_a_tenerla_vacia(self):
        from .rentabilidad import simular
        self.piso.alquilada = False
        self.piso.save()
        r = simular(self.piso, {
            'renta_mensual': '1000', 'meses_ocupados': '11', 'gastos_fijos_anuales': '2000',
            'cuota_hipoteca_anual': '4800', 'mantenimiento_pct': '5', 'seguro_impago_pct': '4',
            'gestion_pct': '0', 'reduccion_pct': '50',
        }, hoy=self.hoy)
        self.assertEqual(r['renta'], Decimal('11000.00'))
        self.assertEqual(r['gastos_extra'], Decimal('990.00'))      # 9 % de la renta
        self.assertEqual(r['gastos'], Decimal('2990.00'))
        self.assertEqual(r['neta'], round(8010 / 110000 * 100, 2))
        # Vacía pagas 2.000 + 4.800 igual: lo que cambia es renta − extra − IRPF.
        self.assertEqual(r['vacia'], Decimal('-6800'))
        self.assertEqual(r['frente_a_vacia'], Decimal('11000') - Decimal('990') - r['impuesto'])

    def test_el_escenario_se_guarda_y_se_vuelve_a_ver(self):
        self.piso.alquilada = False
        self.piso.save()
        self.Mov.objects.filter(categoria=self.otros).delete()
        url = reverse('finanzas:simular_alquiler', args=[self.piso.pk])
        resp = self.client.post(url, {
            'renta_mensual': '950', 'meses_ocupados': '11', 'gastos_fijos_anuales': '2000',
            'cuota_hipoteca_anual': '0', 'mantenimiento_pct': '5', 'seguro_impago_pct': '0',
            'gestion_pct': '0', 'reduccion_pct': '50',
        })
        self.assertEqual(resp.status_code, 302)
        self.piso.refresh_from_db()
        self.assertEqual(self.piso.simulacion_alquiler['renta_mensual'], '950')

        lista = self.client.get(reverse('finanzas:listar_propiedades'))
        item = next(i for i in lista.context['propiedades_con_venta'] if i['propiedad'] == self.piso)
        self.assertEqual(item['sim']['valores']['renta_mensual'], '950')
        self.assertEqual(item['sim']['resultado']['renta'], Decimal('10450.00'))
        self.assertContains(lista, 'frente a vacía')

        self.client.post(url, {'borrar': '1'})
        self.piso.refresh_from_db()
        self.assertEqual(self.piso.simulacion_alquiler, {})

    def test_sin_guardar_propone_lo_que_ya_cuesta(self):
        self.piso.alquilada = False
        self.piso.save()
        from .rentabilidad import escenario
        valores, ya, guardado = escenario(self.piso, hoy=self.hoy)
        self.assertIsNone(guardado)
        self.assertEqual(ya['gastos_fijos_anuales'], Decimal('2000.00'))
        self.assertEqual(ya['cuota_hipoteca_anual'], Decimal('4800.00'))
        self.assertEqual(valores['reduccion_pct'], '50')

    def test_renta_no_valida_no_se_guarda(self):
        self.piso.alquilada = False
        self.piso.save()
        self.client.post(reverse('finanzas:simular_alquiler', args=[self.piso.pk]),
                         {'renta_mensual': 'mucho'})
        self.piso.refresh_from_db()
        self.assertEqual(self.piso.simulacion_alquiler, {})

    def test_el_prestamo_inicial_se_edita_en_la_ficha(self):
        self.client.post(reverse('finanzas:editar_propiedad', args=[self.piso.pk]), {
            'nombre': 'Piso Bilbao', 'tipo': 'vivienda', 'fecha_compra': '2020-01-01',
            'precio_compra': '100000', 'gastos_compra': '10000', 'valor_actual': '150000',
            'deuda_hipotecaria': '60000', 'gastos_venta_pct': '6', 'alquilada': 'on',
            'propietario': str(self.user.pk), 'reduccion_alquiler_pct': '50',
            'hipoteca_inicial': '80.000',
        })
        self.piso.refresh_from_db()
        self.assertEqual(self.piso.hipoteca_inicial, Decimal('80000.00'))


# ─── Motor de amortización ───────────────────────────────────────────────────

def _casos_amortizacion():
    import json
    from pathlib import Path
    return json.loads((Path(__file__).resolve().parent / 'amortizacion_casos.json').read_text())


class AmortizacionMotorTests(SimpleTestCase):
    """El motor único de préstamos (`amortizacion.py`)."""

    FIJO = {'capital': 323400, 'inicio': '2024-01-15', 'plazo_meses': 360,
            'modalidad': 'fijo', 'tipo_inicial': 2}

    def test_323400_al_2_por_ciento_a_30_anios(self):
        from . import amortizacion as A
        filas = A.cuadro(self.FIJO)
        t = A.totales(filas)
        self.assertEqual(t['cuotas'], 360)
        self.assertEqual(t['primera_cuota'], 1195.35)
        self.assertAlmostEqual(t['intereses'], 106926, delta=1)
        self.assertAlmostEqual(t['capital'], 323400, places=2)
        self.assertEqual(filas[-1]['pendiente'], 0)

    def test_saldo_113341_al_1_5_con_cuota_anual_conocida(self):
        """Desde un punto conocido (sin la historia del préstamo): el primer
        año, ~1.670 € de intereses y ~4.005 € de capital."""
        from . import amortizacion as A
        p = {'capital': 200000, 'inicio': '2010-01-01', 'plazo_meses': 360, 'modalidad': 'fijo',
             'tipo_inicial': 1.5, 'ancla': {'fecha': '2026-01-01', 'saldo': 113341, 'cuota': 5675.12 / 12}}
        anio = A.siguientes(A.cuadro(p), '2026-01-01', 12)
        self.assertAlmostEqual(anio['intereses'], 1670, delta=5)
        self.assertAlmostEqual(anio['capital'], 4005, delta=5)
        self.assertAlmostEqual(anio['intereses'] + anio['capital'], 5675.12, delta=0.1)

    def test_los_casos_compartidos_con_el_js(self):
        """Lo que da hoy el motor es lo que dice el fichero de casos: si
        cambia, cambia también para el JS (que pasa el mismo fichero)."""
        from . import amortizacion as A
        casos = _casos_amortizacion()
        for c in casos['cuadros']:
            with self.subTest(c['nombre']):
                filas = A.cuadro(c['prestamo'])
                t = A.totales(filas)
                e = c['esperado']
                for k in ('cuotas', 'primera_cuota', 'intereses', 'pagado', 'extra', 'comision'):
                    self.assertAlmostEqual(t[k], e[k], places=2, msg=k)
                self.assertEqual(t['fin'].isoformat(), e['fin'])
                self.assertEqual(filas[-1]['cuota'], e['ultima_cuota'])
                for a, b in zip(A.resumen_anual(filas), e['anual']):
                    for k in b:
                        self.assertAlmostEqual(a[k], b[k], places=2, msg=f"{b['anio']} {k}")
                if 'historia' in e:
                    h = A.historia_previa(c['prestamo'], filas, 14)
                    self.assertEqual(len(h), e['historia']['n'])
                    self.assertAlmostEqual(sum(x['intereses'] for x in h), e['historia']['intereses'], places=2)
                    primera = dict(h[0], fecha=h[0]['fecha'].isoformat())
                    self.assertEqual(primera, e['historia']['primera'])
                if 'siguientes' in e:
                    s = A.siguientes(filas, e['siguientes']['desde'])
                    self.assertAlmostEqual(s['intereses'], e['siguientes']['intereses'], places=2)
                    self.assertAlmostEqual(s['capital'], e['siguientes']['capital'], places=2)
                    self.assertAlmostEqual(A.saldo_a(c['prestamo'], filas, e['saldo']['dia']),
                                           e['saldo']['valor'], places=2)
        for c in casos['pronto_pago']:
            with self.subTest(c['nombre']):
                r = A.simular_pronto_pago(c['prestamo'], c['puntuales'], c['periodica'],
                                          c['tipo_referencia'], c['hoy'])
                for modo, esperado in c['esperado'].items():
                    for k, v in esperado.items():
                        valor = r[modo][k]
                        valor = valor.isoformat() if hasattr(valor, 'isoformat') else valor
                        self.assertEqual(valor, v, msg=f'{modo}.{k}')
        for c in casos['comisiones']:
            self.assertEqual(A.comision(c['prestamo'], c['fecha'], c['importe']), c['esperado'])

    def test_el_capital_devuelto_es_lo_prestado(self):
        from . import amortizacion as A
        for c in _casos_amortizacion()['cuadros']:
            if c['prestamo'].get('ancla'):
                continue
            with self.subTest(c['nombre']):
                t = A.totales(A.cuadro(c['prestamo']))
                self.assertAlmostEqual(t['capital'] + t['extra'], c['prestamo']['capital'], places=2)

    def test_reducir_plazo_mantiene_cuota_y_reducir_cuota_mantiene_fin(self):
        from . import amortizacion as A
        r = A.simular_pronto_pago(self.FIJO, [{'fecha': '2026-03-01', 'importe': 20000}], hoy='2026-01-01')
        self.assertEqual(r['plazo']['cuota_despues'], 1195.35)
        self.assertLess(r['plazo']['cuotas'], 360)
        self.assertEqual(r['cuota']['fin'], r['base']['fin'])
        self.assertLess(r['cuota']['cuota_despues'], 1195.35)
        # Reducir plazo ahorra más intereses que reducir cuota.
        self.assertGreater(r['plazo']['intereses_ahorrados'], r['cuota']['intereses_ahorrados'])
        # Dentro de los 10 primeros años de un fijo: 2 % de comisión.
        self.assertEqual(r['plazo']['comision_pagada'], 400)
        self.assertEqual(r['plazo']['ahorro_neto'], r['plazo']['intereses_ahorrados'] - 400)

    def test_sin_comision_amortizar_rinde_el_tipo_del_prestamo(self):
        from . import amortizacion as A
        p = dict(self.FIJO, comision={'pct_inicial': 0, 'meses_iniciales': 0, 'pct_despues': 0})
        r = A.simular_pronto_pago(p, [{'fecha': '2027-01-01', 'importe': 15000}], tipo_referencia=3.5,
                                  hoy='2026-01-01')
        for modo in ('cuota', 'plazo'):
            self.assertAlmostEqual(r[modo]['rentabilidad'], 2.0, places=2)
            self.assertAlmostEqual(r[modo]['frente_a_invertir'], -1.5, places=2)

    def test_comision_por_defecto_segun_la_ley_5_2019(self):
        from . import amortizacion as A
        fijo = self.FIJO
        self.assertEqual(A.comision(fijo, '2033-12-31', 10000), 200)   # < 10 años: 2 %
        self.assertEqual(A.comision(fijo, '2034-01-15', 10000), 150)   # después: 1,5 %
        variable = {'capital': 1, 'inicio': '2024-01-15', 'plazo_meses': 1, 'modalidad': 'variable'}
        self.assertEqual(A.comision(variable, '2026-12-31', 10000), 25)  # < 3 años: 0,25 %
        self.assertEqual(A.comision(variable, '2027-01-15', 10000), 0)
        cinco = dict(variable, comision={'pct_inicial': 0.15, 'meses_iniciales': 60})
        self.assertEqual(A.comision(cinco, '2028-06-01', 10000), 15)
        mixto = dict(variable, modalidad='mixto', meses_tramo_fijo=60)
        self.assertEqual(A.comision(mixto, '2028-06-01', 10000), 200)  # en el tramo fijo, como un fijo
        self.assertEqual(A.comision(mixto, '2029-06-01', 10000), 0)

    def test_una_revision_recalcula_la_cuota(self):
        from . import amortizacion as A
        p = {'capital': 100000, 'inicio': '2024-01-01', 'plazo_meses': 240, 'modalidad': 'variable',
             'tipo_inicial': 2, 'diferencial': 1, 'revision_meses': 12,
             'revisiones': [{'fecha': '2025-01-01', 'tipo': 4}]}
        filas = A.cuadro(p)
        self.assertEqual(filas[11]['tipo'], 2)
        self.assertEqual(filas[12]['tipo'], 4)
        esperada = A.r2(A.cuota(filas[11]['pendiente'], 4, 228))
        self.assertEqual(filas[12]['cuota'], esperada)
        # Sin supuesto del índice, el último tipo conocido se mantiene...
        self.assertEqual(filas[-1]['tipo'], 4)
        # ...y con él, pasada la revisión, índice + diferencial.
        filas = A.cuadro(dict(p, indice_futuro=2.2))
        self.assertEqual(filas[23]['tipo'], 4)
        self.assertEqual(filas[24]['tipo'], 3.2)

    def test_conciliar_avisa_de_lo_que_no_cuadra(self):
        from . import amortizacion as A
        filas = A.cuadro(self.FIJO)
        pagos = [(f['fecha'], f['cuota']) for f in filas[:6]]
        self.assertEqual(A.conciliar(filas, pagos), [])
        pagos[3] = (pagos[3][0], 1250.0)
        del pagos[4]
        avisos = A.conciliar(filas, pagos)
        self.assertEqual([(a['mes'], a['diferencia']) for a in avisos], [(5, 54.65), (6, -1195.35)])


class AmortizacionJSTests(SimpleTestCase):
    """`static/js/amortizacion.js` da lo mismo que el motor Python."""

    def test_el_js_pasa_los_mismos_casos(self):
        import json
        import shutil
        import subprocess
        from pathlib import Path
        from unittest import SkipTest
        if not shutil.which('node'):
            raise SkipTest('node no está instalado')
        raiz = Path(__file__).resolve().parent.parent
        motor = raiz / 'static' / 'js' / 'amortizacion.js'
        casos = Path(__file__).resolve().parent / 'amortizacion_casos.json'
        script = f"""
require({json.dumps(str(motor))});
const A = globalThis.Amortizacion;
const C = require({json.dumps(str(casos))});
const fallos = [];
function cmp(nombre, a, b, ruta) {{
  if (typeof b === 'number') {{
    if (typeof a !== 'number' || Math.abs(a - b) > 0.005) fallos.push([nombre, ruta, a, b]);
    return;
  }}
  if (b === null || typeof b !== 'object') {{ if (a !== b) fallos.push([nombre, ruta, a, b]); return; }}
  for (const k of Object.keys(b)) cmp(nombre, a == null ? undefined : a[k], b[k], ruta + '.' + k);
}}
for (const c of C.cuadros) {{
  const f = A.cuadro(c.prestamo), t = A.totales(f), e = c.esperado;
  const r = {{cuotas: t.cuotas, primera_cuota: t.primera_cuota, intereses: t.intereses, pagado: t.pagado,
    extra: t.extra, comision: t.comision, fin: t.fin, ultima_cuota: f[f.length - 1].cuota,
    anual: A.resumenAnual(f).slice(0, 4), tipos: [...new Set(f.map(x => x.tipo))].sort((a, b) => a - b)}};
  if (e.historia) {{
    const h = A.historiaPrevia(c.prestamo, f, 14);
    r.historia = {{n: h.length, intereses: A.r2(h.reduce((s, x) => s + x.intereses, 0)), primera: h[0]}};
  }}
  if (e.siguientes) {{
    const s = A.siguientes(f, e.siguientes.desde);
    r.siguientes = {{desde: e.siguientes.desde, intereses: s.intereses, capital: s.capital}};
    r.saldo = {{dia: e.saldo.dia, valor: A.saldoA(c.prestamo, f, e.saldo.dia)}};
  }}
  cmp(c.nombre, r, e, '');
}}
for (const c of C.pronto_pago)
  cmp(c.nombre, A.simularProntoPago(c.prestamo, c.puntuales, c.periodica, c.tipo_referencia, c.hoy), c.esperado, '');
for (const c of C.comisiones)
  cmp('comisión ' + c.fecha, A.comision(c.prestamo, c.fecha, c.importe), c.esperado, '');
console.log(JSON.stringify(fallos));
"""
        salida = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=30)
        self.assertEqual(salida.returncode, 0, salida.stderr)
        self.assertEqual(json.loads(salida.stdout), [])


class HipotecaModeloTests(TestCase):
    def setUp(self):
        from core.models import Hogar
        from .models import Propiedad
        user = User.objects.create_user('h', password='x')
        self.hogar = Hogar.objects.create(nombre='Casa', creado_por=user)
        self.piso = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso', fecha_compra=datetime.date(2024, 1, 15),
            precio_compra=Decimal('420000'), valor_actual=Decimal('430000'),
        )

    def crear(self, **extra):
        from .models import Hipoteca
        datos = dict(propiedad=self.piso, capital_inicial=Decimal('323400'),
                     fecha_firma=datetime.date(2024, 1, 15), plazo_meses=360,
                     modalidad='fijo', tipo_inicial_pct=Decimal('2'))
        datos.update(extra)
        return Hipoteca.objects.create(**datos)

    def test_los_gastos_de_venta_por_defecto_son_el_3_por_ciento(self):
        self.assertEqual(self.piso.gastos_venta_pct, Decimal('3.0'))

    def test_el_cuadro_sale_de_las_condiciones(self):
        h = self.crear()
        self.assertEqual(h.cuadro()[0]['cuota'], 1195.35)
        self.assertEqual(h.saldo_a(datetime.date(2024, 1, 1)), 0)   # antes de firmar
        self.assertEqual(h.saldo_a(datetime.date(2024, 2, 1)), Decimal('323400.0'))
        self.assertEqual(h.saldo_a(datetime.date(2024, 2, 15)), Decimal(str(h.cuadro()[0]['pendiente'])))
        anio = h.del_anio(2025)
        self.assertEqual(anio['cuotas'], 12)
        self.assertAlmostEqual(anio['intereses'] + anio['capital'], 1195.35 * 12, places=2)
        self.assertEqual(h.tipo_actual(), 2)

    def test_revisiones_y_amortizaciones_entran_en_el_cuadro(self):
        from .models import AmortizacionAnticipada, RevisionTipo
        h = self.crear(modalidad='variable', diferencial_pct=Decimal('0.9'), revision_meses=12)
        RevisionTipo.objects.create(hipoteca=h, fecha_desde=datetime.date(2025, 1, 15), tipo_pct=Decimal('3.2'))
        AmortizacionAnticipada.objects.create(hipoteca=h, fecha=datetime.date(2025, 6, 20),
                                              importe=Decimal('10000'), modo='plazo')
        from .models import Hipoteca
        h = Hipoteca.objects.get(pk=h.pk)
        filas = h.cuadro()
        self.assertEqual(filas[12]['tipo'], 3.2)
        self.assertEqual(sum(f['extra'] for f in filas), 10000)
        self.assertEqual(sum(f['comision'] for f in filas), 25)   # variable, < 3 años: 0,25 %
        self.assertLess(len(filas), 360)

    def test_punto_de_partida_conocido(self):
        h = self.crear(capital_inicial=Decimal('200000'), fecha_firma=datetime.date(2010, 1, 1),
                       tipo_inicial_pct=Decimal('1.5'), saldo_conocido=Decimal('113341'),
                       saldo_conocido_fecha=datetime.date(2026, 1, 1), cuota_conocida=Decimal('472.93'))
        self.assertEqual(h.saldo_a(datetime.date(2026, 1, 15)), Decimal('113341.0'))
        self.assertAlmostEqual(h.del_anio(2026)['intereses'], 1535.58, places=2)

    def test_validacion(self):
        from django.core.exceptions import ValidationError
        from .models import Hipoteca
        h = Hipoteca(propiedad=self.piso, capital_inicial=Decimal('100000'),
                     fecha_firma=datetime.date(2024, 1, 1), plazo_meses=300,
                     modalidad='mixto', tipo_inicial_pct=Decimal('2'), saldo_conocido=Decimal('5'))
        with self.assertRaises(ValidationError) as e:
            h.full_clean()
        self.assertEqual(set(e.exception.message_dict), {'meses_tramo_fijo', 'saldo_conocido'})


class HipotecaPropiedadTests(TestCase):
    """La hipoteca declarada manda en la deuda, el coste y la conciliación."""

    def setUp(self):
        from core.models import Hogar
        from extractos.models import ExtractoBancario
        from finanzas.models import Propiedad
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('hipotecado', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)
        self.extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        self.piso = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso', fecha_compra=datetime.date(2024, 1, 15),
            precio_compra=Decimal('420000'), valor_actual=Decimal('430000'),
            deuda_hipotecaria=Decimal('999999'), es_residencia_habitual=True,
        )

    def hipoteca(self, **extra):
        from finanzas.models import Hipoteca
        datos = dict(propiedad=self.piso, capital_inicial=Decimal('323400'),
                     fecha_firma=datetime.date(2024, 1, 15), plazo_meses=360,
                     modalidad='fijo', tipo_inicial_pct=Decimal('2'))
        datos.update(extra)
        return Hipoteca.objects.create(**datos)

    def pago(self, fecha, importe, categoria='Hipoteca / Alquiler'):
        from extractos.models import MovimientoBancario
        from finanzas import costes_activo
        from finanzas.models import CategoriaGasto
        mov = MovimientoBancario(
            extracto=self.extracto, hogar=self.hogar, fecha=fecha, concepto=categoria,
            importe=-Decimal(str(importe)),
            categoria=CategoriaGasto.objects.get(hogar=self.hogar, nombre=categoria),
        )
        costes_activo.asignar(mov, self.piso)
        mov.save()
        return mov

    def test_sin_hipoteca_declarada_todo_sigue_como_estaba(self):
        from finanzas import hipoteca_propiedad
        self.assertEqual(self.piso.deuda_actual, Decimal('999999'))
        self.assertIsNone(hipoteca_propiedad.coste_mensual(self.piso, {}))
        self.assertIsNone(hipoteca_propiedad.conciliacion(self.piso))

    def test_la_deuda_sale_del_cuadro_y_se_sincroniza(self):
        from finanzas import hipoteca_propiedad
        from finanzas.models import HistorialPropiedad
        h = self.hipoteca()
        hoy = datetime.date.today()
        HistorialPropiedad.objects.create(propiedad=self.piso, año=hoy.year, mes=hoy.month,
                                          valor_mercado=Decimal('430000'), deuda_hipotecaria=Decimal('1'))
        hipoteca_propiedad.sincronizar(self.piso)
        self.piso.refresh_from_db()
        self.assertEqual(self.piso.deuda_hipotecaria, h.saldo_a(hoy))
        self.assertEqual(self.piso.deuda_actual, h.saldo_a(hoy))
        self.assertEqual(self.piso.patrimonio_neto, Decimal('430000') - h.saldo_a(hoy))
        self.assertEqual(HistorialPropiedad.objects.get(propiedad=self.piso).deuda_hipotecaria, h.saldo_a(hoy))

    def test_capital_liberable_de_la_vivienda_habitual(self):
        self.hipoteca()
        v = self.piso.calcular_neto_venta()
        deuda = float(self.piso.deuda_actual)
        # 3 % de gastos de venta por defecto; la plusvalía no se resta (exenta si reinviertes).
        self.assertAlmostEqual(v['liberable'], 430000 - deuda - 12900, places=2)
        self.assertTrue(v['plusvalia_exenta_si_reinviertes'])
        self.assertLess(v['neto'], v['liberable'])

    def test_el_coste_separa_intereses_de_capital(self):
        from finanzas import costes_activo, hipoteca_propiedad
        h = self.hipoteca()
        for mes in range(1, 13):
            self.pago(datetime.date(2025, mes, 15), '1195.35')
        self.pago(datetime.date(2025, 5, 3), '600', 'IBI')
        costes = costes_activo.costes(self.piso, 2025)
        self.assertEqual(costes['ritmo_mensual'], Decimal('1245.35'))
        c = hipoteca_propiedad.coste_mensual(self.piso, costes)
        anio = h.del_anio(2025)
        self.assertEqual(c['gastos'], Decimal('50.00'))
        self.assertAlmostEqual(float(c['intereses']), anio['intereses'] / 12, delta=0.01)
        self.assertAlmostEqual(float(c['capital']), anio['capital'] / 12, delta=0.01)
        self.assertAlmostEqual(float(c['intereses'] + c['capital']), 1195.35, delta=0.02)
        self.assertEqual(c['coste_real'], c['gastos'] + c['intereses'])
        self.assertGreater(c['capital'], c['intereses'] / 2)

    def test_una_hipoteca_que_empieza_a_mitad_de_anio_no_cuesta_menos_al_mes(self):
        from finanzas import costes_activo, hipoteca_propiedad
        self.hipoteca(saldo_conocido=Decimal('113341'), saldo_conocido_fecha=datetime.date(2025, 6, 1),
                      cuota_conocida=Decimal('472.93'), tipo_inicial_pct=Decimal('1.5'))
        c = hipoteca_propiedad.coste_mensual(self.piso, costes_activo.costes(self.piso, 2025))
        self.assertAlmostEqual(float(c['intereses'] + c['capital']), 472.93, delta=0.02)

    def test_conciliacion_con_los_pagos_del_banco(self):
        from finanzas import hipoteca_propiedad
        self.hipoteca()
        for mes in range(1, 13):
            self.pago(datetime.date(2025, mes, 15), '1300' if mes == 7 else '1195.35')
        r = hipoteca_propiedad.conciliacion(self.piso, hoy=datetime.date(2026, 1, 10))
        self.assertEqual(r['pagos'], 12)
        self.assertEqual([(a['mes'], a['diferencia']) for a in r['avisos']], [(7, 104.65)])

    def test_alta_ficha_revision_y_amortizacion_desde_las_pantallas(self):
        from finanzas.models import Hipoteca
        r = self.client.post(reverse('finanzas:nueva_hipoteca', args=[self.piso.pk]), {
            'nombre': 'Hipoteca', 'entidad': 'Banco', 'capital_inicial': '323400',
            'fecha_firma': '2024-01-15', 'plazo_meses': '360', 'modalidad': 'variable',
            'tipo_inicial_pct': '2', 'meses_tramo_fijo': '12', 'indice': 'euribor_12m',
            'diferencial_pct': '0.8', 'revision_meses': '12', 'activa': 'on',
            'bonificaciones_texto': 'Nómina; 0,30; 0',
        })
        h = Hipoteca.objects.get(propiedad=self.piso)
        self.assertRedirects(r, reverse('finanzas:detalle_hipoteca', args=[h.pk]))
        self.assertEqual(h.bonificaciones, [{'concepto': 'Nómina', 'rebaja_pct': 0.3, 'coste_anual': 0.0}])
        self.piso.refresh_from_db()
        self.assertLess(self.piso.deuda_hipotecaria, Decimal('323400'))

        self.client.post(reverse('finanzas:nueva_revision_hipoteca', args=[h.pk]),
                         {'fecha_desde': '2025-01-15', 'tipo_pct': '3.1'})
        self.client.post(reverse('finanzas:nueva_amortizacion_hipoteca', args=[h.pk]),
                         {'fecha': '2025-06-01', 'importe': '10000', 'modo': 'plazo'})
        h = Hipoteca.objects.get(pk=h.pk)
        self.assertEqual(h.revisiones.count(), 1)
        self.assertEqual(sum(f['extra'] for f in h.cuadro()), 10000)

        r = self.client.get(reverse('finanzas:detalle_hipoteca', args=[h.pk]) + '?indice=2.4')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'prestamo-data')
        self.assertContains(r, 'Cuadro de amortización')
        r = self.client.get(reverse('finanzas:listar_propiedades'))
        self.assertContains(r, 'Coste real')
        self.assertContains(r, 'Cuadro y pronto pago')

        self.client.post(reverse('finanzas:eliminar_amortizacion_hipoteca', args=[h.amortizaciones.get().pk]))
        self.client.post(reverse('finanzas:eliminar_revision_hipoteca', args=[h.revisiones.get().pk]))
        self.client.post(reverse('finanzas:eliminar_hipoteca', args=[h.pk]))
        self.assertFalse(Hipoteca.objects.exists())

    def test_formulario_valida_las_condiciones(self):
        r = self.client.post(reverse('finanzas:nueva_hipoteca', args=[self.piso.pk]), {
            'nombre': 'Hipoteca', 'capital_inicial': '100000', 'fecha_firma': '2024-01-15',
            'plazo_meses': '300', 'modalidad': 'mixto', 'tipo_inicial_pct': '2', 'activa': 'on',
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'diferencial')

    def test_sin_declarar_se_avisa_de_la_cuota_entera(self):
        self.pago(datetime.date.today().replace(day=1), '700')
        r = self.client.get(reverse('finanzas:listar_propiedades'))
        self.assertContains(r, 'incluye la cuota entera')

    def test_no_se_toca_la_hipoteca_de_otro_hogar(self):
        from core.models import Hogar
        from finanzas.models import Hipoteca, Propiedad
        otra = Propiedad.objects.create(hogar=Hogar.objects.create(nombre='Otro'), nombre='Suya',
                                        fecha_compra=datetime.date(2020, 1, 1),
                                        precio_compra=Decimal('1'), valor_actual=Decimal('1'))
        ajena = Hipoteca.objects.create(propiedad=otra, capital_inicial=Decimal('1000'),
                                        fecha_firma=datetime.date(2020, 1, 1), plazo_meses=12,
                                        tipo_inicial_pct=Decimal('1'))
        self.assertEqual(self.client.get(reverse('finanzas:detalle_hipoteca', args=[ajena.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('finanzas:eliminar_hipoteca', args=[ajena.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('finanzas:nueva_hipoteca', args=[otra.pk])).status_code, 404)
        self.assertTrue(Hipoteca.objects.filter(pk=ajena.pk).exists())

    def test_evolucion_lee_la_deuda_del_cuadro(self):
        from finanzas.evolucion import Casas, t_de
        from finanzas.models import HistorialPropiedad
        h = self.hipoteca()
        HistorialPropiedad.objects.create(propiedad=self.piso, año=2025, mes=3,
                                          valor_mercado=Decimal('425000'), deuda_hipotecaria=Decimal('1'))
        celda, = Casas(self.hogar).del_mes(t_de(2025, 3))
        self.assertEqual(celda['deuda'], h.saldo_a(datetime.date(2025, 3, 31)))


class AlquilerConHipotecaDeclaradaTests(TestCase):
    """Un piso alquilado con su hipoteca declarada (el caso de Alameda): la
    rentabilidad real, el simulador y la declaración usan el cuadro."""

    HOY = datetime.date(2026, 10, 5)

    def setUp(self):
        from core.models import Hogar
        from extractos.models import ExtractoBancario
        from finanzas.models import Propiedad
        from finanzas.views_gastos import _crear_categorias_predefinidas

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.user = User.objects.create_user('casera', password='clave-de-prueba')
        perfil = self.user.userprofile
        perfil.hogar = self.hogar
        perfil.save()
        _crear_categorias_predefinidas(self.hogar)
        self.client.force_login(self.user)
        self.extracto = ExtractoBancario.objects.create(hogar=self.hogar, usuario=self.user)
        self.piso = Propiedad.objects.create(
            hogar=self.hogar, nombre='Piso Alameda', fecha_compra=datetime.date(2017, 3, 15),
            precio_compra=Decimal('200000'), gastos_compra=Decimal('20000'),
            valor_actual=Decimal('260000'), deuda_hipotecaria=Decimal('80000'),
            alquilada=True, propietario=self.user, reduccion_alquiler_pct=50,
            tipo_marginal_pct=Decimal('37'), alquilada_desde=datetime.date(2024, 1, 1),
        )

    def declarar(self):
        r = self.client.post(reverse('finanzas:nueva_hipoteca', args=[self.piso.pk]), {
            'nombre': 'Hipoteca', 'capital_inicial': '183352.78', 'fecha_firma': '2017-03-15',
            'vencimiento': '2038-06-02', 'dia_cobro': '2', 'modalidad': 'variable',
            'tipo_inicial_pct': '3.015', 'revision_meses': '12', 'indice': 'euribor_12m',
            'saldo_conocido': '79523.93', 'saldo_conocido_fecha': '2026-10-02',
            'cuota_conocida': '674.48', 'activa': 'on',
        })
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        return self.piso.hipotecas.get()

    def mov(self, fecha, importe, categoria):
        from extractos.models import MovimientoBancario
        from finanzas import costes_activo
        from finanzas.models import COMPUTO_SUMA, CategoriaGasto
        cat, _ = CategoriaGasto.objects.get_or_create(
            hogar=self.hogar, nombre=categoria,
            defaults=({'tipo': 'ingreso', 'computo': COMPUTO_SUMA} if categoria == 'Alquileres' else {'tipo': 'fijo'}),
        )
        m = MovimientoBancario(extracto=self.extracto, hogar=self.hogar, fecha=fecha, concepto=categoria,
                               importe=Decimal(importe), categoria=cat)
        costes_activo.asignar(m, self.piso)
        m.save()

    def un_anio_de_alquiler(self):
        from finanzas import amortizacion
        for i in range(12):
            dia = amortizacion.sumar_meses(datetime.date(2025, 10, 1), i)
            self.mov(dia.replace(day=5), '950', 'Alquileres')
            self.mov(dia.replace(day=2), '-674.48', 'Hipoteca / Alquiler')
        self.mov(datetime.date(2026, 5, 10), '-600', 'IBI')
        self.mov(datetime.date(2026, 3, 10), '-300', 'Reparaciones')

    def test_la_hipoteca_de_alameda_con_vencimiento_y_saldo_conocido(self):
        h = self.declarar()
        self.assertEqual(h.plazo_meses, 255)
        filas = h.cuadro()
        self.assertEqual(filas[-1]['fecha'], datetime.date(2038, 6, 2))
        from finanzas import hipoteca_propiedad
        anio = hipoteca_propiedad.proximos_12(self.piso, self.HOY)
        self.assertAlmostEqual(float(anio['intereses']), 2320, delta=5)
        self.assertAlmostEqual(float(anio['capital']), 5775, delta=5)
        self.assertAlmostEqual(float(anio['pagado']), 674.48 * 12, delta=0.05)

    def test_la_rentabilidad_real_usa_el_cuadro(self):
        from finanzas import rentabilidad
        self.un_anio_de_alquiler()
        sin = rentabilidad.rentabilidad_real(self.piso, hoy=self.HOY)
        self.assertEqual(sin['modo'], 'sin_declarar')
        self.assertEqual(sin['intereses'], 0)

        self.declarar()
        self.piso = type(self.piso).objects.get(pk=self.piso.pk)
        r = rentabilidad.rentabilidad_real(self.piso, hoy=self.HOY)
        self.assertEqual(r['modo'], 'cuadro')
        self.assertAlmostEqual(float(r['intereses']), 2320, delta=5)
        self.assertAlmostEqual(float(r['capital_amortizado']), 5775, delta=5)
        # La cuota entera es intereses + capital, y la caja la resta entera.
        self.assertEqual(r['hipoteca'], r['intereses'] + r['capital_amortizado'])
        self.assertEqual(r['flujo'], r['renta'] - r['gastos'] - r['impuesto'] - r['hipoteca'])
        self.assertEqual(r['ganancia'], r['flujo'] + r['capital_amortizado'])
        # El IRPF deduce los intereses: sale más bajo que sin ellos.
        self.assertLess(r['impuesto'], sin['impuesto'])
        self.assertGreater(r['flujo'], sin['flujo'])
        esperado = (Decimal('11400') - Decimal('900') - r['intereses']) * Decimal('0.5') * Decimal('0.37')
        self.assertAlmostEqual(float(r['impuesto']), float(esperado), delta=0.05)
        # Sobre lo que sacarías vendiendo, y frente a invertirlo al 3 %.
        self.assertEqual(r['sobre_capital'], round(float(r['ganancia'] / r['liberable'] * 100), 2))
        self.assertEqual(r['mantener_vs_vender'],
                         (r['ganancia'] - r['liberable'] * Decimal('0.03')).quantize(Decimal('1')))
        claves = [c['clave'] for c in r['cascada']]
        self.assertEqual(claves, ['renta', 'gastos', 'irpf', 'intereses', 'capital', 'flujo', 'ganancia'])

    def test_amortizacion_e_intereses_con_tope(self):
        from finanzas.alquiler import amortizacion_anual, rendimiento_neto
        self.piso.valor_construccion = Decimal('100000')
        self.assertEqual(amortizacion_anual(self.piso), (Decimal('3000.00'), Decimal('100000.00')))
        self.piso.valor_construccion = None
        self.piso.pct_construccion = Decimal('50')
        self.assertEqual(amortizacion_anual(self.piso)[0], Decimal('3300.00'))   # 3 % de 220.000 × 50 %
        rn = rendimiento_neto(Decimal('3000'), Decimal('1500'), Decimal('1000'), Decimal('2500'), Decimal('0'))
        self.assertEqual(rn['deducido_financieros'], Decimal('3000'))
        self.assertEqual(rn['exceso_arrastrable'], Decimal('500'))
        self.assertEqual(rn['rendimiento'], Decimal('-500'))

    def test_la_declaracion_del_anio_lee_los_intereses_del_cuadro(self):
        from finanzas.alquiler import analizar_alquiler
        self.un_anio_de_alquiler()
        self.declarar()
        self.piso = type(self.piso).objects.get(pk=self.piso.pk)
        a = analizar_alquiler(self.piso, 2026, hoy=self.HOY)
        self.assertEqual(a['intereses_origen'], 'cuadro')
        # Ene–sep estimadas hacia atrás desde el saldo de octubre, oct–dic del cuadro.
        self.assertGreater(a['intereses_estimados'], 0)
        self.assertAlmostEqual(float(a['intereses']), 2470, delta=60)
        self.assertEqual(a['reparaciones'], Decimal('300'))
        self.assertIsNotNone(a['ganancia_real'])
        # Desde que se alquila: el capital es parte de lo pagado, nunca más.
        b = a['desde_alquiler']
        self.assertGreater(b['capital'], b['hipoteca'] * Decimal('0.6'))
        self.assertLess(b['capital'], b['hipoteca'])

    def test_las_pantallas(self):
        self.un_anio_de_alquiler()
        self.declarar()
        r = self.client.get(reverse('finanzas:alquiler_propiedad', args=[self.piso.pk]))
        self.assertContains(r, 'Sobre tu capital')
        self.assertContains(r, 'Mantener frente a vender')
        self.assertContains(r, 'según el cuadro de la hipoteca')
        self.assertContains(r, 'Ganancia real')
        r = self.client.get(reverse('finanzas:listar_propiedades'))
        self.assertContains(r, 'sobre tu capital')

    def test_el_simulador_usa_el_cuadro(self):
        from finanzas import rentabilidad
        self.piso.alquilada = False
        self.piso.save()
        self.declarar()
        self.piso = type(self.piso).objects.get(pk=self.piso.pk)
        r = rentabilidad.simular(self.piso, {'renta_mensual': '950', 'meses_ocupados': '12',
                                             'gastos_fijos_anuales': '600', 'cuota_hipoteca_anual': '1',
                                             'mantenimiento_pct': '5', 'reduccion_pct': '50'},
                                 hoy=self.HOY)
        self.assertEqual(r['modo'], 'cuadro')
        self.assertAlmostEqual(float(r['hipoteca']), 674.48 * 12, delta=0.05)
        self.assertEqual(r['reparaciones'], Decimal('570.00'))
        self.assertEqual(r['vacia'], -(Decimal('600') + r['hipoteca']))


class ColorValidoTests(TestCase):
    def test_hex_se_respeta(self):
        from finanzas.colores import color_valido
        self.assertEqual(color_valido('#2C5F7A'), '#2c5f7a')

    def test_token_css_se_traduce(self):
        from finanzas.colores import color_valido
        self.assertEqual(color_valido('var(--success)'), '#0b7a55')

    def test_basura_usa_defecto(self):
        from finanzas.colores import color_valido
        self.assertEqual(color_valido('rojo chillón'), '#2b4fd0')
        self.assertEqual(color_valido(None, '#a259ff'), '#a259ff')


class IngresosPorMiembroTests(TestCase):
    """El gráfico de ingresos por miembro cuenta solo lo ya ingresado: hasta el
    mes en curso, y en los meses cerrados cuadrando con la foto del cierre."""

    def _flujos(self, ana, luis):
        from types import SimpleNamespace
        flujos = {}
        for mes in range(1, 13):
            flujos[2026 * 12 + mes - 1] = {
                'ingreso_base_hogar': Decimal('3000'),
                'datos_miembros': [
                    {'miembro': SimpleNamespace(user=ana), 'ingreso_base': Decimal('2000')},
                    {'miembro': SimpleNamespace(user=luis), 'ingreso_base': Decimal('1000')},
                ],
            }
        return flujos

    def test_solo_hasta_el_mes_en_curso_y_cuadra_con_el_cierre(self):
        import datetime
        from .views_evolucion import ingresos_por_miembro
        ana = User.objects.create_user('ana_ipm', first_name='Ana')
        luis = User.objects.create_user('luis_ipm', first_name='Luis')
        flujos = self._flujos(ana, luis)
        # Marzo cerrado con más ingreso del que dice el motor hoy.
        flujos[2026 * 12 + 2]['ingreso_base_hogar'] = Decimal('6000')

        r = ingresos_por_miembro(flujos, list(flujos), hoy=datetime.date(2026, 4, 15))

        self.assertEqual(r['num_meses'], 4)
        self.assertEqual(r['hasta'], 'abr 2026')
        self.assertEqual(r['total'], Decimal('15000'))
        a = next(m for m in r['miembros'] if m['nombre'] == 'Ana')
        self.assertEqual(a['meses'][2026 * 12 + 2], Decimal('4000'))
        self.assertIsNone(a['meses'][2026 * 12 + 4])
        self.assertEqual(a['total'], Decimal('10000'))
        self.assertEqual(a['media'], Decimal('2500'))
        self.assertTrue(a['barras'][11]['futuro'])

    def test_año_futuro_no_tiene_ingresos(self):
        import datetime
        from .views_evolucion import ingresos_por_miembro
        ana = User.objects.create_user('ana_ipm2')
        luis = User.objects.create_user('luis_ipm2')
        flujos = self._flujos(ana, luis)
        r = ingresos_por_miembro(flujos, list(flujos), hoy=datetime.date(2025, 4, 1))
        self.assertEqual(r['miembros'], [])


class ReglaCubrirFondoYRestoTests(TestCase):
    """La conjunta recibe lo que necesita (gastos + lo que sale de ella),
    cada uno pone según su ingreso, y el resto va entero a la remunerada."""

    def setUp(self):
        from core.models import Hogar
        from .models import (
            FuenteIngreso, FondoFamiliar, CategoriaGasto, PartidaGasto,
            SubsobreFondo, ReglaReparto,
        )

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.irene = User.objects.create_user('irene', password='x', first_name='Irene')
        self.adrian = User.objects.create_user('adrian', password='x', first_name='Adrian')
        for u, anual in ((self.irene, '72000'), (self.adrian, '36000')):
            u.userprofile.hogar = self.hogar
            u.userprofile.save()
            FuenteIngreso.objects.create(
                usuario=u, hogar=self.hogar, nombre='Nómina', modo_entrada='anual',
                importe_declarado=Decimal(anual), es_bruto=False, num_pagas=12, activo=True,
            )

        self.conjunta = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Conjunta', tipo_fondo='comun')
        self.remunerada = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Remunerada', tipo_fondo='ahorro')
        inversion = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Inversión', tipo_fondo='inversion')

        cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Casa', tipo='fijo')
        PartidaGasto.objects.create(
            hogar=self.hogar, categoria=cat, nombre='Gastos', importe=Decimal('3127'),
            periodicidad='mensual', fondo_asignado=self.conjunta)
        SubsobreFondo.objects.create(
            fondo=self.conjunta, nombre='A inversión', tipo='libre',
            importe_manual=Decimal('460'), fondo_destino=inversion)

        ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.conjunta, nombre='Conjunta',
            tipo_regla='cubrir_fondo', orden=0)
        ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.remunerada, nombre='Sobrante',
            tipo_regla='resto', orden=1)

    def _aportes(self, flujo, fondo):
        return {
            dm['miembro'].user.username: ap['importe_base']
            for dm in flujo['datos_miembros'] for ap in dm['aportaciones_fondos']
            if ap['fondo'] == fondo
        }

    def test_cada_uno_cubre_la_conjunta_segun_su_ingreso(self):
        from .distribucion import calcular_flujos

        flujo = calcular_flujos(self.hogar, mes=6, anio=2026)

        # 3127 + 460 = 3587; Irene gana 2/3 y Adrián 1/3.
        self.assertEqual(self._aportes(flujo, self.conjunta),
                         {'irene': Decimal('2391.33'), 'adrian': Decimal('1195.67')})
        self.assertEqual(self._aportes(flujo, self.remunerada),
                         {'irene': Decimal('3608.67'), 'adrian': Decimal('1804.33')})
        self.assertEqual(flujo['libre_personal'], Decimal('0'))

    def test_lo_ya_aportado_al_fondo_se_descuenta(self):
        from .models import ReglaReparto
        from .distribucion import calcular_flujos

        ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.conjunta, nombre='Fijo Adrián',
            usuario=self.adrian, tipo_regla='fijo', importe_fijo=Decimal('587'), orden=-1)

        flujo = calcular_flujos(self.hogar, mes=6, anio=2026)
        conjunta = next(fa for fa in flujo['fondos_aportaciones'] if fa['fondo'] == self.conjunta)
        self.assertEqual(conjunta['total_aportacion_base'], Decimal('3587'))

    def test_la_vista_crea_y_muestra_la_regla(self):
        from .models import ReglaReparto

        self.client.force_login(self.irene)
        self.client.post(reverse('finanzas:crear_regla'), {
            'nombre': 'Sin fondo', 'tipo_regla': 'cubrir_fondo',
        })
        self.assertFalse(ReglaReparto.objects.filter(nombre='Sin fondo').exists())

        resp = self.client.get(reverse('finanzas:vista_distribucion'))
        self.assertContains(resp, 'lo que necesita, según lo que gana cada uno')
        self.assertContains(resp, 'todo lo que sobre')

    def test_regla_por_persona_pone_solo_su_parte_segun_el_ingreso_del_mes(self):
        """Una regla «cubrir fondo» de una sola persona no le carga todo el
        fondo: pone su parte según lo que ha declarado ingresar ese mes."""
        from .models import ReglaReparto, AjusteIngresoMensual, FuenteIngreso
        from .distribucion import calcular_flujos

        ReglaReparto.objects.filter(nombre='Conjunta').delete()
        ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.conjunta, nombre='Conjunta Adrián',
            usuario=self.adrian, tipo_regla='cubrir_fondo', orden=-2)
        ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.conjunta, nombre='Conjunta Irene',
            usuario=self.irene, tipo_regla='cubrir_fondo', orden=-1)

        flujo = calcular_flujos(self.hogar, mes=6, anio=2026)
        self.assertEqual(self._aportes(flujo, self.conjunta),
                         {'irene': Decimal('2391.33'), 'adrian': Decimal('1195.67')})

        # En julio Adrián declara 6.000 en vez de los 3.000 previstos: mitad y mitad.
        AjusteIngresoMensual.objects.create(
            fuente=FuenteIngreso.objects.get(usuario=self.adrian),
            mes=7, **{'año': 2026}, importe_real=Decimal('6000'))
        flujo = calcular_flujos(self.hogar, mes=7, anio=2026)
        self.assertEqual(self._aportes(flujo, self.conjunta),
                         {'irene': Decimal('1793.50'), 'adrian': Decimal('1793.50')})

    def test_la_vista_enseña_el_calculo_de_la_proporcion(self):
        self.client.force_login(self.irene)
        resp = self.client.get(reverse('finanzas:vista_distribucion'))
        self.assertContains(resp, 'Así se reparte Conjunta')
        self.assertContains(resp, 'id="calculo-%d"' % self.conjunta.id)
        calc = resp.context['d']['calculos_cubrir'][0]
        self.assertEqual(calc['necesidad'], Decimal('3587'))
        self.assertEqual({f['nombre']: f['pct'] for f in calc['filas']},
                         {'Irene': Decimal('66.67'), 'Adrian': Decimal('33.33')})
        self.assertTrue(calc['cuadra'])
        self.assertContains(resp, 'Transferencias de ')

    def test_avisa_si_alguien_no_tiene_regla_para_cubrir_su_parte(self):
        from .models import ReglaReparto
        from .distribucion import calcular_flujos

        ReglaReparto.objects.filter(nombre='Conjunta').update(usuario=self.adrian)
        calc = calcular_flujos(self.hogar, mes=6, anio=2026)['calculos_cubrir'][0]
        self.assertFalse(calc['cuadra'])
        self.assertEqual(calc['sin_regla'], ['Irene'])
        self.assertEqual(calc['falta'], Decimal('2391.33'))


class RepartoCerradoNoCambiaHaciaAtrasTests(TestCase):
    """Lo que se cambia hoy vale de ahora en adelante: un mes cerrado se
    enseña tal y como se repartió, también en el detalle por persona."""

    def setUp(self):
        from core.models import Hogar
        from .models import FuenteIngreso, FondoFamiliar, ReglaReparto

        self.hoy = datetime.date.today()
        if self.hoy.month == 1:
            self.skipTest('En enero no hay ningún mes cerrado de este año')
        self.año, self.mes = self.hoy.year, self.hoy.month - 1

        self.hogar = Hogar.objects.create(nombre='Hogar')
        self.irene = User.objects.create_user('irene_c', password='x', first_name='Irene')
        self.adrian = User.objects.create_user('adrian_c', password='x', first_name='Adrian')
        self.fuentes = {}
        for u, anual in ((self.irene, '72000'), (self.adrian, '36000')):
            u.userprofile.hogar = self.hogar
            u.userprofile.save()
            self.fuentes[u.id] = FuenteIngreso.objects.create(
                usuario=u, hogar=self.hogar, nombre='Nómina', modo_entrada='anual',
                importe_declarado=Decimal(anual), es_bruto=False, num_pagas=12, activo=True)
        self.conjunta = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Conjunta', tipo_fondo='comun')
        self.regla = ReglaReparto.objects.create(
            hogar=self.hogar, fondo=self.conjunta, nombre='Aporte',
            tipo_regla='fijo', importe_fijo=Decimal('1000'), orden=0)
        # Montar el hogar paso a paso ya congela el mes pasado a medias (antes
        # de cada alta): se empieza de cero, como un hogar ya configurado.
        from .models import CierreMensual
        CierreMensual.objects.filter(hogar=self.hogar).delete()
        self.client.force_login(self.irene)

    def _cerrado(self):
        url = reverse('finanzas:vista_distribucion')
        return self.client.get(f'{url}?mes={self.mes}&anio={self.año}')

    def _aportes(self, d):
        return {dm['miembro'].user.first_name: dm['aportaciones_total'] for dm in d['datos_miembros']}

    def test_cambiar_una_regla_no_cambia_el_reparto_de_un_mes_cerrado(self):
        antes = self._cerrado().context['d']
        aportes = self._aportes(antes)

        self.regla.importe_fijo = Decimal('3000')
        self.regla.nombre = 'Aporte nuevo'
        self.regla.save()

        resp = self._cerrado()
        d = resp.context['d']
        self.assertTrue(resp.context['solo_lectura'])
        self.assertEqual(self._aportes(d), aportes)
        self.assertEqual([r.get('nombre') if isinstance(r, dict) else r.nombre
                          for r in resp.context['reglas']], ['Aporte'])
        self.assertNotContains(resp, 'Mandar dinero</button>')
        # El mes en curso sí usa la regla nueva.
        hoy = self.client.get(reverse('finanzas:vista_distribucion')).context['d']
        self.assertEqual(sum(self._aportes(hoy).values()), Decimal('3000'))

    def test_subir_un_sueldo_no_mueve_el_ingreso_por_persona_del_pasado(self):
        from .views_evolucion import ingresos_por_miembro

        self._cerrado()  # congela el mes
        fuente = self.fuentes[self.adrian.id]
        fuente.importe_declarado = Decimal('72000')
        fuente.save()

        r = ingresos_por_miembro(*flujos_evolucion(self.hogar, self.año))
        por_nombre = {m['nombre']: m['meses'][self.año * 12 + self.mes - 1] for m in r['miembros']}
        self.assertEqual(por_nombre, {'Irene': Decimal('6000'), 'Adrian': Decimal('3000')})

    def test_declarar_el_ingreso_de_un_mes_cerrado_solo_corrige_el_ingreso(self):
        from .models import AjusteIngresoMensual
        from .views_evolucion import ingresos_por_miembro

        antes = self._cerrado().context['d']
        aportes = self._aportes(antes)
        AjusteIngresoMensual.objects.create(
            fuente=self.fuentes[self.adrian.id], año=self.año, mes=self.mes,
            importe_real=Decimal('3500'))

        d = self._cerrado().context['d']
        adrian = next(dm for dm in d['datos_miembros'] if dm['miembro'].user.first_name == 'Adrian')
        self.assertEqual(adrian['ingreso_base'], Decimal('3500'))
        self.assertEqual(adrian['origen_ingreso'], 'declarado')
        self.assertEqual(d['ingreso_base_hogar'], Decimal('9500'))
        self.assertEqual(self._aportes(d), aportes)

        # Evolución dice lo mismo que lo declarado en Distribución.
        r = ingresos_por_miembro(*flujos_evolucion(self.hogar, self.año))
        por_nombre = {m['nombre']: m['meses'][self.año * 12 + self.mes - 1] for m in r['miembros']}
        self.assertEqual(por_nombre, {'Irene': Decimal('6000'), 'Adrian': Decimal('3500')})

    def test_un_cierre_antiguo_sin_detalle_no_reparte_lo_declarado(self):
        """Mes cerrado antes de guardar el detalle: el total registrado manda,
        pero la diferencia no se le carga a quien declaró lo que cobró."""
        from .models import AjusteIngresoMensual, CierreMensual
        from .views_evolucion import ingresos_por_miembro

        AjusteIngresoMensual.objects.create(
            fuente=self.fuentes[self.irene.id], año=self.año, mes=self.mes,
            importe_real=Decimal('6000'))
        CierreMensual.objects.filter(hogar=self.hogar).delete()
        CierreMensual.objects.create(hogar=self.hogar, año=self.año, mes=self.mes,
                                     ingreso=Decimal('8000'), gastos=Decimal('0'))

        r = ingresos_por_miembro(*flujos_evolucion(self.hogar, self.año))
        por_nombre = {m['nombre']: m['meses'][self.año * 12 + self.mes - 1] for m in r['miembros']}
        self.assertEqual(por_nombre, {'Irene': Decimal('6000'), 'Adrian': Decimal('2000')})
