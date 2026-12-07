"""The first day a site is closed, on its clock ("Closed from"; review 1 of core-fixes-1, L5, and L7 of REVIEW-1 of
core-fixes-3): an arrival is judged on the site's status on its own day, not now, and a site closed on the afternoon of
a day fish came in is closed from the next day. A site Closed already is left without a day, which reads as closed on
every day (nothing that was refused is taken now). Back, the column goes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0060_species_optimum_temperature'),
    ]

    operations = [
        migrations.AddField(
            model_name='site',
            name='closed_on',
            field=models.DateField(
                blank=True, null=True, verbose_name='Closed from',
                help_text='The first day the site takes no fish; it is open on the days before. If fish came in on the '
                          'day it closes, close it from the next day. Left empty, it is closed from today.'),
        ),
    ]
