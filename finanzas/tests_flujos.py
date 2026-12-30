"""El dinero va de cuenta en cuenta: se cobra en una, se quedan sus gastos,
el resto pasa a otra y de esa, si se quiere, a la siguiente."""

import datetime
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .ahorro import desglose_ahorro
from .distribucion import calcular_flujos, orden_de_cuentas


class BaseFlujos(TestCase):
    def setUp(self):
        from core.models import Hogar
        from .models import CategoriaGasto, FondoFamiliar, FuenteIngreso

        self.hogar = Hogar.objects.create(nombre='Casa')
        self.irene = User.objects.create_user('irene', password='x', first_name='Irene')
        self.adrian = User.objects.create_user('adrian', password='x', first_name='Adrian')
        for u, anual in ((self.irene, '48000'), (self.adrian, '36000')):
            u.userprofile.hogar = self.hogar
            u.userprofile.save()
            FuenteIngreso.objects.create(
                usuario=u, hogar=self.hogar, nombre='Nómina', modo_entrada='anual',
                importe_declarado=D(anual), es_bruto=False, num_pagas=12, activo=True)
        self.cat = CategoriaGasto.objects.create(hogar=self.hogar, nombre='Casa', tipo='fijo')

        def fondo(nombre, **kw):
            return FondoFamiliar.objects.create(
                hogar=self.hogar, nombre=nombre, **{'tipo_fondo': 'comun', **kw})
        # Creadas al revés a propósito: el orden lo pone el dinero, no el alta.
        self.ahorro = fondo('Ahorro', tipo_fondo='ahorro')
        self.provision = fondo('Provisión')
        self.conjunta = fondo('Conjunta')
        self.nomina = fondo('Nómina Irene', propietario=self.irene, recibe_nomina=True)
        self.client.force_login(self.adrian)

    def gasto(self, nombre, importe, fondo=None, de=None):
        from .models import PartidaGasto
        return PartidaGasto.objects.create(
            hogar=self.hogar, categoria=self.cat, nombre=nombre, importe=D(importe),
            periodicidad='mensual', fondo_asignado=fondo, responsable=de)

    def regla(self, tipo, fondo, usuario=None, orden=0, **kw):
        from .models import ReglaReparto
        return ReglaReparto.objects.create(
            hogar=self.hogar, nombre=f'{tipo} {fondo.nombre}', tipo_regla=tipo, fondo=fondo,
            usuario=usuario, orden=orden, **kw)

    def mover(self, origen, destino, calculo='', **kw):
        from .models import SubsobreFondo
        return SubsobreFondo.objects.create(
            fondo=origen, fondo_destino=destino, nombre=f'A {destino.nombre}', calculo=calculo, **kw)

    def flujo(self):
        f = calcular_flujos(self.hogar, mes=6, anio=2026)
        self.comprobar_que_no_se_pierde_dinero(f)
        return f

    def comprobar_que_no_se_pierde_dinero(self, f):
        """Entre lo que queda en cada cuenta y lo que nadie ha movido está todo."""
        sin_cuenta = sum((dm['queda_en_cuenta'] for dm in f['datos_miembros'] if not dm['cuenta']), D('0'))
        en_cuentas = sum((fa['queda'] for fa in f['fondos_aportaciones']), D('0'))
        reservado = sum((ss['importe'] for fa in f['fondos_aportaciones'] for ss in fa['subsobres']
                         if not ss['fondo_destino']), D('0'))
        sin_fondo = f['gastos_hogar_total'] - sum(
            (fa['gastos_hogar_cubiertos'] for fa in f['fondos_aportaciones']), D('0'))
        self.assertEqual(sin_cuenta + en_cuentas + reservado - sin_fondo,
                         f['ingreso_entra_hogar'] - f['total_gastos_all'])
        ah = desglose_ahorro(f)
        self.assertEqual(sum((x['importe'] for x in ah['destinos'] + ah['restas']), D('0')), ah['ahorro'])

    def cuenta(self, f, fondo):
        return next(fa for fa in f['fondos_aportaciones'] if fa['fondo'].id == fondo.id)

    def persona(self, f, user):
        return next(dm for dm in f['datos_miembros'] if dm['miembro'].user.id == user.id)

    # ── El caso de casa ─────────────────────────────────────────────────


class FlujosEntreCuentasTests(BaseFlujos):
    def test_irene_deja_lo_de_sus_gastos_y_el_resto_sigue_de_cuenta_en_cuenta(self):
        self.gasto('Gimnasio', '100', de=self.irene)            # personal: va solo a su cuenta
        self.gasto('Luz', '200', fondo=self.nomina)             # de todos, cargado en su cuenta
        self.gasto('Súper', '1000', fondo=self.conjunta)
        self.gasto('IBI', '150', fondo=self.provision)
        self.regla('resto', self.conjunta, self.irene)
        self.mover(self.conjunta, self.ahorro, 'resto')
        self.mover(self.conjunta, self.provision, 'cubrir')

        f = self.flujo()
        irene = self.cuenta(f, self.nomina)
        self.assertEqual(irene['cobra'], 'Irene')
        self.assertEqual(irene['total_aportacion_base'], D('4000'))
        self.assertEqual(irene['gastos_cubiertos'], D('300'))
        self.assertEqual([(x['destino'], x['importe']) for x in irene['salidas']], [('Conjunta', D('3700'))])
        self.assertEqual(irene['queda'], D('0'))

        conjunta = self.cuenta(f, self.conjunta)
        self.assertEqual([(x['origen'], x['importe']) for x in conjunta['entradas']],
                         [('Nómina Irene', D('3700'))])
        self.assertEqual({x['destino']: x['importe'] for x in conjunta['salidas']},
                         {'Provisión': D('150'), 'Ahorro': D('2550')})
        self.assertEqual(conjunta['queda'], D('0'))
        self.assertEqual(self.cuenta(f, self.provision)['queda'], D('0'))
        self.assertEqual(self.cuenta(f, self.ahorro)['queda'], D('2550'))

        orden = f['orden_cuentas']
        self.assertLess(orden.index(self.nomina.id), orden.index(self.conjunta.id))
        self.assertLess(orden.index(self.conjunta.id), orden.index(self.ahorro.id))

    def test_tres_cuentas_seguidas_aunque_se_creen_al_reves(self):
        self.mover(self.provision, self.ahorro, 'resto')
        self.mover(self.conjunta, self.provision, 'resto')
        self.regla('resto', self.conjunta, self.irene)
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.ahorro)['queda'], D('4000'))
        self.assertEqual(self.cuenta(f, self.provision)['queda'], D('0'))

    def test_porcentajes_sobre_lo_mismo_y_el_resto_al_final(self):
        otra = self.ahorro.__class__.objects.create(hogar=self.hogar, nombre='Otra', tipo_fondo='comun')
        self.gasto('Súper', '1000', fondo=self.conjunta)
        self.regla('resto', self.conjunta, self.irene)
        self.mover(self.conjunta, otra, 'resto')
        self.mover(self.conjunta, self.ahorro, 'porcentaje', porcentaje=D('30'))
        self.mover(self.conjunta, self.provision, 'porcentaje', porcentaje=D('30'))
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.ahorro)['queda'], D('900'))
        self.assertEqual(self.cuenta(f, self.provision)['queda'], D('900'))
        self.assertEqual(self.cuenta(f, otra)['queda'], D('1200'))

    def test_si_no_sobra_nada_no_se_mueve_nada(self):
        self.gasto('Súper', '5000', fondo=self.conjunta)
        self.regla('resto', self.conjunta, self.irene)
        self.mover(self.conjunta, self.ahorro, 'resto')
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('-1000'))
        self.assertEqual(self.cuenta(f, self.ahorro)['queda'], D('0'))

    def test_cubrir_fondo_cuenta_lo_que_necesita_la_cuenta_siguiente(self):
        """La regla del hogar cubre la conjunta Y lo que la conjunta manda."""
        self.gasto('Súper', '1000', fondo=self.conjunta)
        self.gasto('IBI', '400', fondo=self.provision)
        self.regla('cubrir_fondo', self.conjunta)
        self.mover(self.conjunta, self.provision, 'cubrir')
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.conjunta)['total_aportacion_base'], D('1400'))
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('0'))
        self.assertEqual(self.cuenta(f, self.provision)['queda'], D('0'))

    # ── La cuenta donde se cobra ────────────────────────────────────────

    def test_un_gasto_personal_asignado_a_otra_cuenta_lo_paga_esa(self):
        self.gasto('Gimnasio', '100', fondo=self.conjunta, de=self.irene)
        f = self.flujo()
        self.assertEqual(self.persona(f, self.irene)['libre_base'], D('4000'))
        self.assertEqual(self.cuenta(f, self.conjunta)['gastos_cubiertos'], D('100'))
        self.assertEqual(f['total_gastos_individuales'], D('100'))

    def test_adrian_cubre_su_parte_de_la_cuenta_de_irene(self):
        self.gasto('Luz', '700', fondo=self.nomina)
        self.gasto('Gimnasio', '100', de=self.irene)
        self.regla('cubrir_fondo', self.nomina)
        f = self.flujo()
        # Irene gana 4 de cada 7: Adrián pone 300 de los 700 comunes, y nada del gimnasio.
        self.assertEqual(self.persona(f, self.adrian)['aportaciones_total'], D('300'))
        self.assertEqual(self.persona(f, self.irene)['aportaciones_total'], D('0'))
        self.assertEqual(self.cuenta(f, self.nomina)['queda'], D('3500'))
        self.assertTrue(f['calculos_cubrir'][0]['cuadra'])

    def test_apartar_en_la_propia_cuenta_no_es_una_transferencia(self):
        self.regla('fijo', self.nomina, self.irene, orden=0, importe_fijo=D('500'))
        self.regla('resto', self.conjunta, self.irene, orden=1)
        f = self.flujo()
        irene = self.persona(f, self.irene)
        self.assertEqual([t['destino'] for t in irene['transferencias']], ['Conjunta'])
        self.assertEqual(irene['aportaciones_total'], D('3500'))
        self.assertEqual(irene['queda_en_cuenta'], D('500'))
        self.assertEqual(self.cuenta(f, self.nomina)['queda'], D('500'))

    def test_lo_que_no_se_reparte_se_queda_en_la_cuenta(self):
        from .models import FuenteIngreso
        FuenteIngreso.objects.create(
            usuario=self.irene, hogar=self.hogar, nombre='Alquiler', modo_entrada='anual',
            importe_declarado=D('12000'), es_bruto=False, num_pagas=12, activo=True,
            incluir_en_distribucion=False)
        self.regla('resto', self.conjunta, self.irene)
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.nomina)['queda'], D('1000'))
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('4000'))

    def test_sin_marcar_cuenta_todo_sigue_como_antes(self):
        self.nomina.recibe_nomina = False
        self.nomina.save()
        self.gasto('Gimnasio', '100', de=self.irene)
        self.regla('resto', self.conjunta, self.irene)
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.conjunta)['total_aportacion_base'], D('3900'))
        self.assertEqual(self.cuenta(f, self.nomina)['total_aportacion_base'], D('0'))

    def test_dos_cuentas_que_se_mandan_dinero_no_cuelgan_el_calculo(self):
        self.mover(self.conjunta, self.provision, importe_manual=D('50'))
        self.mover(self.provision, self.conjunta, importe_manual=D('20'))
        self.flujo()
        self.assertEqual(sorted(orden_de_cuentas([1, 2, 3], [(1, 2), (2, 1), (3, 1)])), [1, 2, 3])

    # ── Cada ingreso, en su cuenta ──────────────────────────────────────

    def ingreso(self, nombre, anual, cuenta, de=None, **kw):
        from .models import FuenteIngreso
        return FuenteIngreso.objects.create(
            usuario=de or self.irene, hogar=self.hogar, nombre=nombre, modo_entrada='anual',
            importe_declarado=D(anual), es_bruto=False, num_pagas=12, activo=True, cuenta=cuenta, **kw)

    def test_un_ingreso_que_llega_a_otra_cuenta_no_pasa_por_las_reglas(self):
        self.ingreso('Guardias', '6000', self.provision)
        self.regla('resto', self.conjunta, self.irene)
        self.mover(self.provision, self.ahorro, 'resto')
        f = self.flujo()
        irene = self.persona(f, self.irene)
        self.assertEqual((irene['ingreso_base'], irene['ingreso_otras']), (D('4500'), D('500')))
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('4000'))
        self.assertEqual(self.cuenta(f, self.nomina)['total_aportacion_base'], D('4000'))
        self.assertEqual(self.cuenta(f, self.ahorro)['queda'], D('500'))

    def test_lo_que_ya_entra_en_la_cuenta_no_lo_pone_nadie(self):
        self.gasto('Súper', '1100', fondo=self.conjunta)
        self.ingreso('Guardias', '4800', self.conjunta)
        self.regla('cubrir_fondo', self.conjunta)
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.conjunta)['total_aportacion_base'], D('1100'))
        self.assertEqual(f['calculos_cubrir'][0]['necesidad'], D('700'))

    def test_lo_que_no_se_reparte_no_lo_mueve_nadie_en_la_otra_cuenta(self):
        self.ingreso('Alquiler', '12000', self.conjunta, incluir_en_distribucion=False)
        self.ingreso('Beca', '1200', self.nomina, de=self.adrian)
        self.mover(self.conjunta, self.ahorro, 'resto')
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('1000'))
        self.assertEqual(self.cuenta(f, self.ahorro)['queda'], D('0'))
        self.assertEqual(self.persona(f, self.irene)['queda_en_cuenta'], D('4100'))
        self.assertEqual(f['total_ahorro'], D('0'))

    def test_elegir_la_cuenta_de_un_ingreso(self):
        from core.models import Hogar
        from .models import FondoFamiliar
        g = self.ingreso('Guardias', '6000', None)
        url = reverse('finanzas:elegir_cuenta_ingreso', args=[g.id])
        ajeno = FondoFamiliar.objects.create(hogar=Hogar.objects.create(nombre='Otro'), nombre='X')
        self.assertEqual(self.client.post(url, {'fondo_id': ajeno.id}).status_code, 404)
        self.client.post(url, {'fondo_id': self.conjunta.id})
        g.refresh_from_db()
        self.assertEqual(g.cuenta, self.conjunta)
        r = self.client.get(reverse('finanzas:vista_distribucion'))
        self.assertContains(r, 'Guardias de Irene')
        self.client.post(url, {'fondo_id': ''})
        g.refresh_from_db()
        self.assertIsNone(g.cuenta)

    def test_corregir_en_un_mes_cerrado_un_ingreso_de_otra_cuenta(self):
        from .cierres import congelar_mes, flujo_del_mes
        from .models import AjusteIngresoMensual, CierreMensual
        g = self.ingreso('Guardias', '6000', self.conjunta)
        CierreMensual.objects.all().delete()
        anio = datetime.date.today().year - 1
        congelar_mes(self.hogar, anio, 5)
        AjusteIngresoMensual.objects.create(fuente=g, mes=5, importe_real=D('800'), **{'año': anio})
        f = flujo_del_mes(self.hogar, 5, anio)
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('800'))
        self.assertEqual(self.cuenta(f, self.nomina)['queda'], D('4000'))
        self.assertEqual(self.persona(f, self.irene)['libre_base'], D('4000'))
        r = self.client.get(reverse('finanzas:vista_distribucion'), {'mes': 5, 'anio': anio})
        self.assertContains(r, 'Guardias: 800,00 € en Conjunta')

    # ── Cobrar en una cuenta compartida ────────────────────────────────

    def test_la_nomina_entra_en_la_conjunta_y_los_demas_cubren_lo_que_falta(self):
        self.conjunta.cobran.add(self.adrian)
        nomina = self.persona(self.flujo(), self.adrian)['ingreso_base']
        self.gasto('Casa', nomina + 500, fondo=self.conjunta)
        self.regla('cubrir_fondo', self.conjunta)
        f = self.flujo()
        adrian = self.persona(f, self.adrian)
        self.assertEqual((adrian['libre_base'], adrian['queda_en_cuenta']), (D('0'), D('0')))
        # Los 500 que faltan los pone Irene entera; Adrian ya lo ha puesto todo.
        self.assertEqual(self.persona(f, self.irene)['aportaciones_total'], D('500'))
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('0'))
        self.assertTrue(f['calculos_cubrir'][0]['cuadra'])

    def test_lo_que_pone_quien_cobra_en_la_conjunta_sale_de_la_conjunta(self):
        self.conjunta.cobran.add(self.adrian)
        self.gasto('Gimnasio', '50', de=self.adrian)         # personal: lo paga la conjunta
        self.gasto('Luz', '600', fondo=self.provision)
        self.regla('cubrir_fondo', self.provision)
        self.regla('fijo', self.ahorro, self.adrian, orden=1, importe_fijo=D('100'))
        self.regla('porcentaje', self.ahorro, None, orden=2, porcentaje=D('10'))
        self.regla('resto', self.conjunta, None, orden=3)
        f = self.flujo()
        adrian = self.persona(f, self.adrian)
        parte = adrian['aportaciones_total'] - 100
        self.assertGreater(parte, 0)
        self.assertEqual(adrian['libre_base'], D('0'))
        conjunta = self.cuenta(f, self.conjunta)
        self.assertEqual(conjunta['total_cascada_saliente'], parte + 100)
        self.assertEqual(self.cuenta(f, self.provision)['queda'], D('0'))
        self.assertEqual(conjunta['gastos_cubiertos'], D('50'))

    def test_cobrar_en_la_cuenta_del_otro(self):
        self.nomina.cobran.add(self.adrian)
        self.gasto('Gimnasio', '50', de=self.adrian)
        self.regla('fijo', self.ahorro, self.adrian, importe_fijo=D('100'))
        self.regla('resto', self.conjunta, self.irene, orden=1)
        self.mover(self.conjunta, self.provision, 'resto')
        f = self.flujo()
        self.assertEqual(self.cuenta(f, self.nomina)['queda'], D('0'))
        self.assertEqual(self.cuenta(f, self.provision)['queda'], f['ingreso_base_hogar'] - 150)

    def test_corregir_un_mes_cerrado_de_quien_cobra_en_la_conjunta(self):
        from .cierres import congelar_mes, flujo_del_mes
        from .models import AjusteIngresoMensual, CierreMensual, FuenteIngreso
        self.conjunta.cobran.add(self.adrian)
        CierreMensual.objects.all().delete()
        anio = datetime.date.today().year - 1
        congelar_mes(self.hogar, anio, 5)
        self.conjunta.cobran.clear()
        AjusteIngresoMensual.objects.create(
            fuente=FuenteIngreso.objects.get(usuario=self.adrian), mes=5, importe_real=D('1234'),
            **{'año': anio})
        f = flujo_del_mes(self.hogar, 5, anio)
        self.assertEqual(self.cuenta(f, self.conjunta)['queda'], D('1234'))
        self.assertEqual(self.persona(f, self.adrian)['libre_base'], D('0'))
        r = self.client.get(reverse('finanzas:vista_distribucion'), {'mes': 5, 'anio': anio})
        self.assertContains(r, '1.234,00 € en Conjunta')

    # ── El mapa ────────────────────────────────────────────────────────

    def test_el_mapa_cuadra_con_las_cuentas_y_dice_lo_que_falta(self):
        from .mapa import mapa_del_dinero
        self.nomina.cobran.add(self.adrian)
        self.gasto('Casa', '900', fondo=self.provision)
        self.gasto('Garaje', '80')
        self.regla('resto', self.conjunta, self.irene)
        f = self.flujo()
        m = mapa_del_dinero(f)
        entra = {}
        for e in m['dibujo']['enlaces']:
            entra[e['a']] = entra.get(e['a'], 0) + e['importe']
        for n in m['dibujo']['nodos']:
            if n['tipo'] == 'cuenta':
                self.assertAlmostEqual(entra.get(n['id'], 0), n['entra'], 2)
        falta, sin_cuenta = m['avisos']
        self.assertEqual((falta['cuenta'], falta['importe'], falta['desde']),
                         (self.provision, D('900'), self.conjunta))
        self.assertEqual((sin_cuenta['tipo'], sin_cuenta['importe']), ('sin_cuenta', D('80')))
        self.assertEqual([(t['origen'], t['destino']) for t in m['transferencias']],
                         [('Nómina Irene', 'Conjunta')])
        self.mover(self.conjunta, self.provision, 'cubrir')
        self.assertEqual([a['tipo'] for a in mapa_del_dinero(self.flujo())['avisos']], ['sin_cuenta'])

    def test_quien_reparte_su_sueldo_a_mano_puede_elegir_cuenta_de_un_toque(self):
        from .mapa import mapa_del_dinero
        from .models import FuenteIngreso
        FuenteIngreso.objects.filter(usuario=self.adrian).update(cuenta=self.conjunta)
        self.gasto('Gimnasio', '50', de=self.adrian)
        aviso = mapa_del_dinero(self.flujo())['avisos'][0]
        self.assertEqual((aviso['tipo'], aviso['cuenta']), ('sin_cobro', self.conjunta))

    # ── Pantallas ───────────────────────────────────────────────────────

    def test_elegir_donde_cobra_es_una_por_persona(self):
        from .models import FondoFamiliar
        otra = FondoFamiliar.objects.create(
            hogar=self.hogar, nombre='Caixa', tipo_fondo='comun', propietario=self.irene)
        url = reverse('finanzas:elegir_cuenta_nomina')
        self.client.post(url, {'usuario_id': self.irene.id, 'fondo_id': otra.id})
        self.assertEqual(list(FondoFamiliar.objects.filter(recibe_nomina=True)), [otra])
        # También en la conjunta, y los dos a la vez.
        for u in (self.irene, self.adrian):
            self.client.post(url, {'usuario_id': u.id, 'fondo_id': self.conjunta.id})
        self.assertFalse(FondoFamiliar.objects.filter(recibe_nomina=True).exists())
        self.assertEqual(self.conjunta.cobran.count(), 2)
        r = self.client.get(reverse('finanzas:listar_fondos'))
        self.assertContains(r, 'Aquí cobran')
        self.assertEqual(self.client.get(reverse('finanzas:vista_distribucion')).status_code, 200)
        self.client.post(url, {'usuario_id': self.irene.id, 'fondo_id': otra.id})
        self.assertEqual(list(self.conjunta.cobran.all()), [self.adrian])
        self.client.post(url, {'usuario_id': self.adrian.id, 'fondo_id': ''})
        self.assertFalse(self.conjunta.cobran.exists())

    def test_crear_y_editar_un_movimiento(self):
        from .models import SubsobreFondo
        self.client.post(reverse('finanzas:crear_subsobres', args=[self.conjunta.id]), {
            'modo_importe': 'resto', 'fondo_destino_id': self.ahorro.id})
        ss = SubsobreFondo.objects.get()
        self.assertEqual((ss.calculo, ss.nombre), ('resto', 'A Ahorro'))
        self.client.post(reverse('finanzas:editar_subsobres', args=[ss.id]), {
            'nombre': 'Hucha', 'modo_importe': 'fijo', 'importe_manual': '75',
            'fondo_origen_id': self.conjunta.id, 'fondo_destino_id': self.provision.id})
        ss.refresh_from_db()
        self.assertEqual((ss.nombre, ss.calculo, ss.importe_manual, ss.fondo_destino),
                         ('Hucha', '', D('75'), self.provision))
        # De vuelta sería dar vueltas al mismo dinero.
        self.client.post(reverse('finanzas:crear_subsobres', args=[self.provision.id]), {
            'modo_importe': 'resto', 'fondo_destino_id': self.conjunta.id})
        self.assertEqual(SubsobreFondo.objects.count(), 1)

    def test_las_pantallas_ensenan_el_recorrido(self):
        self.gasto('Gimnasio', '100', de=self.irene)
        suelto = self.gasto('Garaje', '80')
        self.regla('resto', self.conjunta, self.irene)
        self.mover(self.conjunta, self.ahorro, 'resto')
        self.mover(self.provision, self.ahorro, 'resto')     # este mes no mueve nada
        r = self.client.get(reverse('finanzas:vista_distribucion'))
        self.assertContains(r, 'Aquí cobra Irene')
        self.assertContains(r, 'todo lo que sobra')
        self.assertContains(r, 'este mes no mueve nada')
        r = self.client.get(reverse('finanzas:listar_fondos'))
        self.assertEqual([g.nombre for g in r.context['gastos_sin_asignar']], ['Garaje'])
        self.client.post(reverse('finanzas:asignar_gasto_a_fondo', args=[suelto.id]),
                         {'fondo_id': self.conjunta.id})
        suelto.refresh_from_db()
        self.assertEqual(suelto.fondo_asignado, self.conjunta)

    def test_no_se_toca_el_hogar_de_otros(self):
        from core.models import Hogar
        from .models import FondoFamiliar
        ajeno = FondoFamiliar.objects.create(hogar=Hogar.objects.create(nombre='Otro'), nombre='X')
        g = self.gasto('Garaje', '80')
        r = self.client.post(reverse('finanzas:asignar_gasto_a_fondo', args=[g.id]), {'fondo_id': ajeno.id})
        self.assertEqual(r.status_code, 404)

    def test_mes_cerrado_se_ve_igual_y_se_puede_corregir_el_ingreso(self):
        from .cierres import congelar_mes, flujo_del_mes
        from .models import AjusteIngresoMensual, CierreMensual, FuenteIngreso
        self.gasto('Gimnasio', '100', de=self.irene)
        self.regla('fijo', self.conjunta, self.irene, importe_fijo=D('1000'))
        CierreMensual.objects.all().delete()
        anio = datetime.date.today().year - 1
        congelar_mes(self.hogar, anio, 5)
        antes = self.cuenta(flujo_del_mes(self.hogar, 5, anio), self.nomina)
        self.assertEqual((antes['queda'], antes['cobra']), (D('2900'), 'Irene'))
        AjusteIngresoMensual.objects.create(
            fuente=FuenteIngreso.objects.get(usuario=self.irene), mes=5, importe_real=D('4200'),
            **{'año': anio})
        despues = self.cuenta(flujo_del_mes(self.hogar, 5, anio), self.nomina)
        self.assertEqual(despues['queda'], D('3100'))
        self.assertEqual(despues['entradas'][0]['importe'], D('4200'))
        r = self.client.get(reverse('finanzas:vista_distribucion'), {'mes': 5, 'anio': anio})
        self.assertContains(r, 'Aquí cobra Irene')


class ElegirGastosTests(BaseFlujos):
    """Mandar unos gastos concretos, o un bloque entero menos alguno."""

    def setUp(self):
        super().setUp()
        self.conjunta.cobran.add(self.adrian, self.irene)
        self.hipoteca = self.gasto('Hipoteca', '900', self.conjunta)
        self.luz = self.gasto('Luz', '100', self.conjunta)
        self.agua = self.gasto('Agua', '40', self.provision)

    def crear(self, **datos):
        from .models import SubsobreFondo
        self.client.post(reverse('finanzas:crear_subsobres', args=[self.conjunta.id]),
                         {'fondo_destino_id': self.provision.id, **datos})
        return SubsobreFondo.objects.first()

    def movido(self):
        return [ss['importe'] for fa in self.flujo()['fondos_aportaciones'] for ss in fa['subsobres']]

    def quedan(self, fondo):
        return next(fa['queda'] for fa in self.flujo()['fondos_aportaciones'] if fa['fondo'] == fondo)

    def test_unos_gastos_concretos_y_que_los_pague_la_otra_cuenta(self):
        ss = self.crear(modo_importe='gastos', partida_ids=f'{self.luz.id},{self.agua.id}', que_los_pague='1')
        self.assertEqual(self.movido(), [D('140')])
        self.luz.refresh_from_db()
        self.assertEqual(self.luz.fondo_asignado, self.provision)
        self.hipoteca.refresh_from_db()
        self.assertEqual(self.hipoteca.fondo_asignado, self.conjunta)
        self.assertEqual(self.quedan(self.provision), 0)
        # Si el gasto cambia, el envío también.
        self.luz.importe = D('110')
        self.luz.save()
        self.assertEqual(self.movido(), [D('150')])
        # Pasarlo a un importe fijo se olvida de los gastos.
        self.client.post(reverse('finanzas:editar_subsobres', args=[ss.id]), {
            'modo_importe': 'fijo', 'importe_manual': '75', 'fondo_destino_id': self.provision.id})
        self.assertEqual(self.movido(), [D('75')])

    def test_sin_pedirlo_no_cambia_quien_paga(self):
        self.crear(modo_importe='gastos', partida_ids=str(self.luz.id))
        self.luz.refresh_from_db()
        self.assertEqual(self.luz.fondo_asignado, self.conjunta)

    def test_un_gasto_personal_tambien_pasa_a_la_otra_cuenta(self):
        gimnasio = self.gasto('Gimnasio', '30', de=self.adrian)   # lo paga sola donde cobra
        self.crear(modo_importe='gastos', partida_ids=str(gimnasio.id), que_los_pague='1')
        gimnasio.refresh_from_db()
        self.assertEqual(gimnasio.fondo_asignado, self.provision)
        self.assertEqual(self.quedan(self.provision), D('-40'))   # el agua no se la manda nadie

    def test_un_bloque_menos_un_gasto_recoge_los_nuevos(self):
        ss = self.crear(modo_importe='bloque', bloque='fijo', menos_ids=str(self.hipoteca.id))
        self.assertEqual(self.movido(), [D('140')])
        self.assertEqual(ss.que_gastos, f'{ss.get_bloque_display()}, menos Hipoteca')
        self.gasto('Internet', '50', self.provision)
        self.assertEqual(self.movido(), [D('190')])
        r = self.client.get(reverse('finanzas:vista_distribucion'))
        self.assertContains(r, 'menos Hipoteca')
        self.assertContains(r, f'data-menos="{self.hipoteca.id}"')
        # Borrar o apagar el gasto quitado no resta de donde ya no está.
        self.hipoteca.activo = False
        self.hipoteca.save()
        self.assertEqual(self.movido(), [D('190')])

    def test_no_se_guarda_sin_gastos_ni_con_los_de_otra_casa(self):
        from core.models import Hogar
        from .models import PartidaGasto
        ajeno = PartidaGasto.objects.create(
            hogar=Hogar.objects.create(nombre='Otra'), nombre='Ajeno', importe=D('10'), periodicidad='mensual')
        todos = ','.join(str(g.id) for g in (self.hipoteca, self.luz, self.agua))
        for datos in ({'modo_importe': 'gastos', 'partida_ids': ''},
                      {'modo_importe': 'gastos', 'partida_ids': f'{ajeno.id},x'},
                      {'modo_importe': 'bloque', 'bloque': 'fijo', 'menos_ids': todos}):
            self.assertIsNone(self.crear(**datos))

    def test_los_meses_cerrados_no_cambian(self):
        from .cierres import congelar_meses_cerrados, flujo_del_mes
        from .models import CierreMensual
        hoy = datetime.date.today()
        abierto = (hoy.month, hoy.year)
        cerrado = (hoy.month - 1, hoy.year) if hoy.month > 1 else (12, hoy.year - 1)
        ss = self.crear(modo_importe='bloque', bloque='fijo')
        CierreMensual.objects.all().delete()   # la foto, con el envío ya creado
        congelar_meses_cerrados(self.hogar, cerrado[1])
        self.client.post(reverse('finanzas:editar_subsobres', args=[ss.id]), {
            'modo_importe': 'bloque', 'bloque': 'fijo', 'menos_ids': str(self.hipoteca.id),
            'fondo_destino_id': self.provision.id, 'que_los_pague': '1'})
        importe = lambda cual: [x['importe'] for fa in flujo_del_mes(self.hogar, *cual)['fondos_aportaciones']
                               for x in fa['subsobres']]
        self.assertEqual(importe(cerrado), [D('1040')])
        self.assertEqual(importe(abierto), [D('140')])
