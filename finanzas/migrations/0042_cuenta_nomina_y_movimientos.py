from decimal import Decimal

from django.db import migrations, models


def soltar_personales(apps, schema_editor):
    """Hasta ahora un gasto personal salía del dinero de su dueño aunque tuviera
    un fondo apuntado (de cuando era de todos). Desde aquí ese fondo SÍ manda,
    así que se quita el que quedara olvidado para que ningún reparto cambie."""
    PartidaGasto = apps.get_model('finanzas', 'PartidaGasto')
    PartidaGasto.objects.filter(
        responsable__isnull=False, fondo_asignado__isnull=False,
    ).update(fondo_asignado=None)


class Migration(migrations.Migration):

    dependencies = [
        ('finanzas', '0041_inversion_deposito_retencion_origen'),
    ]

    operations = [
        migrations.AddField(
            model_name='fondofamiliar',
            name='recibe_nomina',
            field=models.BooleanField(default=False, help_text='El titular cobra en esta cuenta: sus reglas de reparto salen de aquí.'),
        ),
        migrations.AddField(
            model_name='subsobrefondo',
            name='calculo',
            field=models.CharField(blank=True, choices=[('resto', 'Todo lo que sobre en la cuenta'), ('porcentaje', 'Un porcentaje de lo que sobre'), ('cubrir', 'Lo que necesita la cuenta de destino')], default='', help_text='Si se indica, el importe lo calcula el reparto de cada mes.', max_length=12),
        ),
        migrations.AddField(
            model_name='subsobrefondo',
            name='porcentaje',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), help_text='Solo con «Un porcentaje de lo que sobre».', max_digits=5),
        ),
        migrations.RunPython(soltar_personales, migrations.RunPython.noop, elidable=True),
    ]
