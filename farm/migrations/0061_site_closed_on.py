"""The day a site's status was set to Closed, on its clock (review 1 of core-fixes-1, L5): an arrival is judged on the
site's status on its own day, not now. A site Closed already is left without a day, which reads as closed on every day
(nothing that was refused is taken now). Back, the column goes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0060_species_optimum_temperature'),
    ]

    operations = [
        migrations.AddField(
            model_name='site',
            name='closed_on',
            field=models.DateField(blank=True, editable=False, null=True, verbose_name='Closed on'),
        ),
    ]
