from django.urls import path
from . import views
from . import views_ingresos
from . import views_gastos
from . import views_distribucion
from . import views_fondos
from .views import nueva_cuenta_bancaria, patrimonio_total_actual
from . import views_evolucion
from . import views_simuladores
from . import views_propiedades
from . import views_hipotecas
from . import views_vehiculos
from . import views_hacienda

app_name = 'finanzas'

urlpatterns = [
    # ── Resumen y cuentas ──────────────────────────────────────────────────
    path('resumen/<int:anio>/<int:mes>/', views.resumen_mensual, name='resumen_mensual'),
    path('gestionar/', views.gestionar_cuentas, name='gestionar_cuentas'),
    path('cuenta/nueva/', nueva_cuenta_bancaria, name='nueva_cuenta'),
    path('cuenta/saldo/', views.nuevo_saldo, name='nuevo_saldo'),
    path('cuenta/<int:cuenta_id>/', views.detalle_cuenta, name='detalle_cuenta'),
    path('cuentas/<int:cuenta_id>/eliminar/', views.eliminar_cuenta, name='eliminar_cuenta'),
    path('ajax/obtener-saldo/', views.obtener_saldo_ajax, name='obtener_saldo_ajax'),

    # ── Tarjetas ───────────────────────────────────────────────────────────
    path('tarjetas/', views.gestionar_tarjetas, name='gestionar_tarjetas'),
    path('tarjeta/nueva/', views.nueva_tarjeta, name='nueva_tarjeta'),
    path('tarjeta/<int:tarjeta_id>/', views.detalle_tarjeta, name='detalle_tarjeta'),
    path('tarjeta/<int:tarjeta_id>/eliminar/', views.eliminar_tarjeta, name='eliminar_tarjeta'),
    path('ajax/obtener-saldo-tarjeta/', views.obtener_saldo_tarjeta_ajax, name='obtener_saldo_tarjeta_ajax'),

    # ── API patrimonio ─────────────────────────────────────────────────────
    path('api/patrimonio-total/', patrimonio_total_actual, name='patrimonio_total_actual'),

    # ── Inversiones ────────────────────────────────────────────────────────
    path('inversiones/', views.InversionListView.as_view(), name='listar'),
    path('inversiones/nueva/', views.InversionCreateView.as_view(), name='crear'),
    path('inversiones/<int:pk>/', views.InversionDetailView.as_view(), name='detalle'),
    path('inversiones/<int:pk>/editar/', views.InversionUpdateView.as_view(), name='editar'),
    path('inversiones/<int:pk>/movimiento/', views.MovimientoCreateView.as_view(), name='nuevo_movimiento'),
    path('inversiones/resumen/<int:pk>/', views.ResumenInversionesMensualView.as_view(), name='resumen'),
    path('inversiones/ajax/buscar-ticker/', views.buscar_ticker, name='buscar_ticker'),
    path('inversiones/actualizar-precios/', views.actualizar_precios_inversiones, name='actualizar_precios'),
    path('inversiones/api/evolucion/', views.api_evolucion_inversiones, name='api_evolucion_inversiones'),
    path('inversiones/importar-csv/', views.importar_movimientos_csv, name='importar_csv'),
    path('inversiones/movimiento/<int:pk>/editar/', views.MovimientoUpdateView.as_view(), name='editar_movimiento'),
    path('inversiones/informe-hacienda/', views_hacienda.informe_hacienda, name='informe_hacienda'),
    path('inversiones/informe-hacienda/pdf/', views_hacienda.informe_hacienda_pdf, name='informe_hacienda_pdf'),
    path('inversiones/informe-hacienda/xlsx/', views_hacienda.informe_hacienda_xlsx, name='informe_hacienda_xlsx'),

    # Carteras (grupos de inversión) y acción masiva
    path('inversiones/carteras/', views.carteras_inversion, name='carteras'),
    path('inversiones/accion-masiva/', views.inversiones_accion_masiva, name='inversiones_accion_masiva'),

    # Depósitos: aportación/retirada simple, saldo real y borrado de movimiento
    path('inversiones/<int:pk>/deposito/aportacion/', views.aportacion_deposito, name='aportacion_deposito'),
    path('inversiones/<int:pk>/deposito/saldo/', views.deposito_saldo_manual, name='deposito_saldo_manual'),
    path('inversiones/movimiento/<int:pk>/eliminar/', views.eliminar_movimiento, name='eliminar_movimiento'),

    # Aportación recurrente (depósitos y activos con aportaciones periódicas)
    path('inversiones/<int:pk>/aportacion-recurrente/crear/', views.aportacion_recurrente_crear, name='aportacion_recurrente_crear'),
    path('inversiones/<int:pk>/aportacion-recurrente/<int:regla_id>/editar/', views.aportacion_recurrente_editar, name='aportacion_recurrente_editar'),
    path('inversiones/<int:pk>/aportacion-recurrente/<int:regla_id>/eliminar/', views.aportacion_recurrente_eliminar, name='aportacion_recurrente_eliminar'),
    path('inversiones/<int:pk>/aportacion-recurrente/<int:regla_id>/generar/', views.aportacion_recurrente_generar, name='aportacion_recurrente_generar'),


    # ── Ingresos ───────────────────────────────────────────────────────────
    path('ingresos/', views_ingresos.listar_ingresos, name='listar_ingresos'),
    path('ingresos/crear/', views_ingresos.crear_ingreso, name='crear_ingreso'),
    path('ingresos/<int:ingreso_id>/editar/', views_ingresos.editar_ingreso, name='editar_ingreso'),
    path('ingresos/<int:ingreso_id>/eliminar/', views_ingresos.eliminar_ingreso, name='eliminar_ingreso'),
    path('ingresos/situacion/', views_ingresos.guardar_situacion, name='guardar_situacion'),
    path('ingresos/situacion/<int:situacion_id>/eliminar/', views_ingresos.eliminar_situacion, name='eliminar_situacion'),
    path('ingresos/destino/crear/', views_ingresos.crear_destino, name='crear_destino'),
    path('ingresos/ajax/simular-neto/', views_ingresos.simular_neto, name='simular_neto'),

    # ── Gastos ─────────────────────────────────────────────────────────────
    path('gastos/', views_gastos.listar_gastos, name='listar_gastos'),
    path('gastos/crear/', views_gastos.crear_partida, name='crear_partida'),
    path('gastos/<int:partida_id>/editar/', views_gastos.editar_partida, name='editar_partida'),
    path('gastos/<int:partida_id>/eliminar/', views_gastos.eliminar_partida, name='eliminar_partida'),
    path('gastos/categoria/crear/', views_gastos.crear_categoria, name='crear_categoria'),

    # ── Categorías (gastos, ingresos y movimientos) ───────────────────────
    path('categorias/', views_gastos.listar_categorias, name='listar_categorias'),
    path('categorias/<int:categoria_id>/editar/', views_gastos.editar_categoria, name='editar_categoria'),
    path('categorias/bloque/', views_gastos.cambiar_bloque_categoria, name='cambiar_bloque_categoria'),
    path('categorias/<int:categoria_id>/archivar/', views_gastos.archivar_categoria, name='archivar_categoria'),
    path('categorias/<int:categoria_id>/eliminar/', views_gastos.eliminar_categoria, name='eliminar_categoria'),

    # ── Vehículos ─────────────────────────────────────────────────────────
    path('vehiculos/', views_vehiculos.listar_vehiculos, name='listar_vehiculos'),
    path('vehiculos/guardar/', views_vehiculos.guardar_vehiculo, name='crear_vehiculo'),
    path('vehiculos/<int:vehiculo_id>/', views_vehiculos.detalle_vehiculo, name='detalle_vehiculo'),
    path('vehiculos/<int:vehiculo_id>/guardar/', views_vehiculos.guardar_vehiculo, name='editar_vehiculo'),
    path('vehiculos/<int:vehiculo_id>/archivar/', views_vehiculos.archivar_vehiculo, name='archivar_vehiculo'),
    path('vehiculos/<int:vehiculo_id>/eliminar/', views_vehiculos.eliminar_vehiculo, name='eliminar_vehiculo'),
    path('activos/imputar-partida/', views_vehiculos.imputar_partida, name='imputar_partida'),

    # ── Distribución ──────────────────────────────────────────────────────
    path('distribucion/', views_distribucion.vista_distribucion, name='vista_distribucion'),
    path('distribucion/resumen-anual/', views_distribucion.vista_resumen_anual, name='resumen_anual'),
    path('distribucion/ajustar-ingreso/', views_distribucion.ajustar_ingreso_mes, name='ajustar_ingreso_mes'),
    path('distribucion/ingreso/<int:ingreso_id>/reparto/', views_distribucion.decidir_reparto_ingreso, name='decidir_reparto_ingreso'),

    # ── Fondos (Gestión): qué fondos hay y qué gastos cubre cada uno ──────
    path('fondos/', views_fondos.listar_fondos, name='listar_fondos'),
    path('fondos/crear/', views_fondos.crear_fondo, name='crear_fondo'),
    path('fondos/<int:fondo_id>/editar/', views_fondos.editar_fondo, name='editar_fondo'),
    path('fondos/<int:fondo_id>/eliminar/', views_fondos.eliminar_fondo, name='eliminar_fondo'),
    path('fondos/<int:fondo_id>/gastos/', views_fondos.asignar_gastos_fondo, name='asignar_gastos_fondo'),
    path('fondos/gasto/<int:partida_id>/asignar/', views_fondos.asignar_gasto_a_fondo, name='asignar_gasto_a_fondo'),
    path('fondos/gasto/<int:partida_id>/desasignar/', views_fondos.desasignar_gasto_fondo, name='desasignar_gasto_fondo'),

    # Subsobres
    path('distribucion/envio/<str:que>/<int:envio_id>/ahorro/', views_distribucion.marcar_ahorro, name='marcar_ahorro'),
    path('distribucion/fondo/<int:fondo_id>/subsobre/crear/', views_distribucion.crear_subsobres, name='crear_subsobres'),
    path('distribucion/ingreso/<int:ingreso_id>/cuenta/', views_distribucion.elegir_cuenta_ingreso, name='elegir_cuenta_ingreso'),
    path('distribucion/cuenta-nomina/', views_distribucion.elegir_cuenta_nomina, name='elegir_cuenta_nomina'),
    path('distribucion/subsobre/<int:subsobres_id>/editar/', views_distribucion.editar_subsobres, name='editar_subsobres'),
    path('distribucion/subsobre/<int:subsobres_id>/eliminar/', views_distribucion.eliminar_subsobres, name='eliminar_subsobres'),

    # Reglas
    path('distribucion/regla/crear/', views_distribucion.crear_regla, name='crear_regla'),
    path('distribucion/regla/<int:regla_id>/editar/', views_distribucion.editar_regla, name='editar_regla'),
    path('distribucion/regla/<int:regla_id>/eliminar/', views_distribucion.eliminar_regla, name='eliminar_regla'),
    path('distribucion/regla/reordenar/', views_distribucion.reordenar_reglas, name='reordenar_reglas'),

    # ── Evolución ──────────────────────────────────────────────────────────
    path('evolucion/', views_evolucion.vista_evolucion, name='vista_evolucion'),
    path('evolucion/saldo/', views_evolucion.registrar_saldo_fondo, name='registrar_saldo_fondo'),
    path('evolucion/ingreso/', views_evolucion.registrar_ingreso_mes, name='registrar_ingreso_mes'),
    path('evolucion/fondo/crear/', views_evolucion.crear_fondo_evolucion, name='crear_fondo_evolucion'),

    # ── Simuladores ────────────────────────────────────────────────────────
    path('simuladores/vivienda/', views_simuladores.simulador_vivienda, name='simulador_vivienda'),
    path('simuladores/vehiculo/', views_simuladores.simulador_vehiculo, name='simulador_vehiculo'),
    path('simuladores/vehiculo/estudios/guardar/', views_simuladores.guardar_estudio_vehiculo,
         name='guardar_estudio_vehiculo'),
    path('simuladores/vehiculo/estudios/<int:pk>/eliminar/', views_simuladores.eliminar_estudio_vehiculo,
         name='eliminar_estudio_vehiculo'),

    # ── Propiedades ───────────────────────────────────────────────────────
    path('propiedades/', views_propiedades.listar_propiedades, name='listar_propiedades'),
    path('propiedades/crear/', views_propiedades.crear_propiedad, name='crear_propiedad'),
    path('propiedades/<int:pk>/editar/', views_propiedades.editar_propiedad, name='editar_propiedad'),
    path('propiedades/<int:pk>/eliminar/', views_propiedades.eliminar_propiedad, name='eliminar_propiedad'),
    path('propiedades/<int:pk>/alquiler/', views_propiedades.alquiler_propiedad, name='alquiler_propiedad'),
    path('propiedades/<int:pk>/alquiler/cobros/', views_propiedades.alquiler_cobros, name='alquiler_cobros'),
    path('propiedades/<int:pk>/alquiler/a-gasto/', views_propiedades.alquiler_a_gasto, name='alquiler_a_gasto'),
    path('propiedades/<int:pk>/simular-alquiler/', views_propiedades.simular_alquiler, name='simular_alquiler'),
    path('propiedades/historial/', views_propiedades.registrar_historial, name='registrar_historial_propiedad'),
    path('propiedades/<int:pk>/hipotecas/nueva/', views_hipotecas.nueva_hipoteca, name='nueva_hipoteca'),
    path('hipotecas/<int:pk>/', views_hipotecas.detalle_hipoteca, name='detalle_hipoteca'),
    path('hipotecas/<int:pk>/editar/', views_hipotecas.editar_hipoteca, name='editar_hipoteca'),
    path('hipotecas/<int:pk>/eliminar/', views_hipotecas.eliminar_hipoteca, name='eliminar_hipoteca'),
    path('hipotecas/<int:pk>/revisiones/nueva/', views_hipotecas.nueva_revision, name='nueva_revision_hipoteca'),
    path('hipotecas/revisiones/<int:pk>/eliminar/', views_hipotecas.eliminar_revision, name='eliminar_revision_hipoteca'),
    path('hipotecas/<int:pk>/amortizaciones/nueva/', views_hipotecas.nueva_amortizacion, name='nueva_amortizacion_hipoteca'),
    path('hipotecas/amortizaciones/<int:pk>/eliminar/', views_hipotecas.eliminar_amortizacion, name='eliminar_amortizacion_hipoteca'),
]
