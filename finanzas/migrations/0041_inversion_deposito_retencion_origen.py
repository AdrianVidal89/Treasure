from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('finanzas', '0040_cierre_con_detalle'),
    ]

    operations = [
        migrations.AddField(
            model_name='inversion',
            name='deposito_retencion_origen',
            field=models.BooleanField(default=False, help_text='Cuenta remunerada cuyos intereses ya llegan con la retención hecha: el informe de Hacienda la enseña aparte y no la suma al impuesto estimado.'),
        ),
    ]
