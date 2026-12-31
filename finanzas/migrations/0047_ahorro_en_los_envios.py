"""El ahorro pasa del fondo al envío.

El fondo dice qué producto es, y cada envío si es para ahorrar o para usar. Lo
que ya había se traduce para que las cifras no cambien: era ahorro lo que iba a
un fondo de ahorro o de inversión, o a una cuenta que no paga nada.
"""
import unicodedata

from django.db import migrations, models

INVERSION = {'cartera_gestionada', 'gestion_activa', 'indexado', 'etf', 'acciones',
             'cuenta_activos', 'otra_inversion'}
PRODUCTOS = [
    ('Cuentas', [
        ('cuenta', 'Cuenta corriente'), ('remunerada', 'Cuenta remunerada'),
        ('deposito', 'Depósito a plazo'), ('efectivo', 'Efectivo')]),
    ('Inversión', [
        ('cartera_gestionada', 'Cartera gestionada'), ('gestion_activa', 'Fondo de gestión activa'),
        ('indexado', 'Fondo indexado'), ('etf', 'ETF'), ('acciones', 'Acciones'),
        ('cuenta_activos', 'Cuenta de activos'), ('otra_inversion', 'Otra inversión')]),
]


def _llano(texto):
    return ''.join(c for c in unicodedata.normalize('NFD', texto.lower()) if not unicodedata.combining(c))


def producto_de(fondo, inversiones, en_uso):
    """El producto más probable. `en_uso` es que paga gastos, que alguien cobra
    ahí o que manda dinero a otra cuenta: eso nunca se vuelve una inversión."""
    nombre = _llano(f'{fondo.nombre} {fondo.cuenta_asociada}')
    tipos = {i.tipo for i in inversiones}
    if fondo.tipo_fondo == 'inversion':
        if tipos == {'ETF'}:
            return 'etf'
        if tipos == {'ACCION'} or 'accion' in nombre:
            return 'acciones'
        if 'etf' in nombre:
            return 'etf'
        return 'indexado' if 'index' in nombre else 'otra_inversion'
    depositos = [i for i in inversiones if i.tipo == 'DEPOSITO']
    if depositos:
        return 'remunerada' if any(i.deposito_retencion_origen for i in depositos) else 'deposito'
    if not en_uso:
        if 'delegada' in nombre or 'gestionada' in nombre:
            return 'cartera_gestionada'
        if 'gestion activa' in nombre:
            return 'gestion_activa'
        if 'deposito' in nombre:
            return 'deposito'
    if 'remunerada' in nombre:
        return 'remunerada'
    if 'efectivo' in nombre or 'cash' in nombre:
        return 'efectivo'
    return 'cuenta'


def traducir(apps, schema_editor):
    Fondo = apps.get_model('finanzas', 'FondoFamiliar')
    Gasto = apps.get_model('finanzas', 'PartidaGasto')
    Regla = apps.get_model('finanzas', 'ReglaReparto')
    Envio = apps.get_model('finanzas', 'SubsobreFondo')
    Inversion = apps.get_model('finanzas', 'Inversion')

    pagan = set(Gasto.objects.filter(activo=True, fondo_asignado__isnull=False)
                .exclude(periodicidad='puntual').values_list('fondo_asignado_id', flat=True))
    cobran = set(Fondo.objects.filter(models.Q(recibe_nomina=True) | models.Q(cobran__isnull=False))
                 .values_list('id', flat=True))
    mandan = set(Envio.objects.filter(activo=True).values_list('fondo_id', flat=True))

    fondos = list(Fondo.objects.all())
    # Antes de tocar los tipos: qué destinos contaban como ahorro.
    ahorran = {f.id for f in fondos
               if f.tipo_fondo in ('ahorro', 'inversion') or f.id not in pagan | cobran}
    Regla.objects.filter(fondo_id__in=ahorran).exclude(tipo_regla='cubrir_fondo').update(para_ahorro=True)
    # Mandar un bloque de gastos, o lo que otra cuenta necesita, es para usarlo.
    (Envio.objects.filter(fondo_destino_id__in=ahorran, bloque='', partidas_vinculadas__isnull=True)
     .exclude(calculo='cubrir').update(para_ahorro=True))

    for f in fondos:
        f.producto = producto_de(f, list(Inversion.objects.filter(fondo_id=f.id)),
                                 f.id in pagan | cobran | mandan)
        f.tipo_fondo = 'inversion' if f.producto in INVERSION else 'comun'
        f.save(update_fields=['producto', 'tipo_fondo'])


class Migration(migrations.Migration):

    dependencies = [('finanzas', '0046_situaciones_especiales')]

    # `db_default`: con el código anterior se pueden seguir creando filas.
    operations = [
        migrations.AddField('fondofamiliar', 'producto', models.CharField(
            blank=True, choices=PRODUCTOS, db_default='', default='', max_length=20,
            help_text='Qué es: cuenta corriente, remunerada, cartera gestionada, ETF...')),
        migrations.AddField('fondofamiliar', 'interes', models.DecimalField(
            blank=True, null=True, max_digits=6, decimal_places=3,
            help_text='Interés anual (%), en cuentas remuneradas y depósitos.')),
        migrations.AddField('fondofamiliar', 'comision', models.DecimalField(
            blank=True, null=True, max_digits=6, decimal_places=3,
            help_text='Comisión anual (%), en carteras y fondos.')),
        migrations.AddField('fondofamiliar', 'vencimiento', models.DateField(blank=True, null=True)),
        migrations.AddField('fondofamiliar', 'isin', models.CharField(
            blank=True, db_default='', default='', max_length=20, help_text='ISIN o ticker.')),
        migrations.AddField('fondofamiliar', 'riesgo', models.PositiveSmallIntegerField(
            blank=True, null=True, help_text='Nivel de riesgo del folleto, de 1 a 7.')),
        migrations.AddField('fondofamiliar', 'notas', models.CharField(
            blank=True, db_default='', default='', max_length=300)),
        migrations.AddField('reglareparto', 'para_ahorro', models.BooleanField(
            db_default=False, default=False,
            help_text='Este dinero se manda para ahorrarlo; si no, para usarlo.')),
        migrations.AddField('subsobrefondo', 'para_ahorro', models.BooleanField(
            db_default=False, default=False,
            help_text='Este dinero se manda para ahorrarlo; si no, para usarlo.')),
        migrations.RunPython(traducir, migrations.RunPython.noop),
        migrations.AlterField('fondofamiliar', 'tipo_fondo', models.CharField(
            choices=[('comun', 'Cuenta'), ('inversion', 'Inversión')], default='comun', max_length=20,
            help_text='Se deduce del producto: cuenta (dinero disponible) o inversión.')),
        migrations.AlterField('cierremensual', 'ahorro', models.DecimalField(
            blank=True, null=True, max_digits=12, decimal_places=2,
            help_text='Importe que ese mes se mandó a ahorrar.')),
    ]
