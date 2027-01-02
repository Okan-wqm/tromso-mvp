"""From which share of a unit's fish their deaths are raised and critical (the vet review's finding 5): the table, and the starting
limits. Mattilsynet counts mortality as raised above 0.5 ‰ a day in a cage or a tank of fish under 0.5 kg and above 0.25 ‰ over it,
for other species too once first feeding is over ("Helsebesøk ved mistanke om sykdom", published 24.05.2023, read on mattilsynet.no
on 2027-01-02). Seven such days are the week's. A week over 1 % is where the culling of a whole cage is considered (Mattilsynet's
appeal 2025/119130 of 12.06.2025: suited to single cases). Critical on a day is the program's own, ten times raised: under the
0.8 % in 24 hours at which Mattilsynet has a delousing stopped. For fry the authority gives no number: those are the program's own
and say so. From here on they are rows a person may edit (Setup › Reference data › Mortality limits), every change logged there."""
import uuid
from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

OWN = ('The program’s own number: Mattilsynet gives none for fry before first feeding is over. Change it to what the farm finds '
       'right.')
SMALL = ('Raised on a day: Mattilsynet, “Helsebesøk ved mistanke om sykdom” (24.05.2023): more than 0.5 ‰ in a cage or a tank of '
         'fish under 0.5 kg. In 7 days: seven such days. Critical on a day: ten times raised, the program’s own. Critical in 7 days: '
         'the 1 % at which culling the whole cage is considered (Mattilsynet, appeal 2025/119130).')
LARGE = ('Raised on a day: Mattilsynet, “Helsebesøk ved mistanke om sykdom” (24.05.2023): more than 0.25 ‰ in a cage or a tank of '
         'fish over 0.5 kg. In 7 days: seven such days. Critical on a day: ten times raised, the program’s own. Critical in 7 days: '
         'the 1 % at which culling the whole cage is considered (Mattilsynet, appeal 2025/119130).')
OTHER = ('Mattilsynet, “Helsebesøk ved mistanke om sykdom” (24.05.2023): the same level as for salmon under 0.5 kg is reasonable for '
         'other species once first feeding is over. The rest as for production fish.')
# (fish, from this weight in g, raised and critical % on a day, raised and critical % in 7 days, source)
LIMITS = [('production', '0', '0.2', '1', '1', '3', OWN), ('production', '1', '0.05', '0.5', '0.35', '1', SMALL),
          ('production', '500', '0.025', '0.25', '0.175', '1', LARGE), ('cleaner_fish', '0', '0.05', '0.5', '0.35', '1', OTHER)]


def write(apps, schema_editor):
    MortalityLimit = apps.get_model('farm', 'MortalityLimit')
    for target, weight, *shares, reference in LIMITS:
        day_warning, day_critical, week_warning, week_critical = map(Decimal, shares)
        MortalityLimit.objects.create(id=uuid.uuid4(), target=target, from_weight_g=Decimal(weight), day_warning=day_warning,
                                      day_critical=day_critical, week_warning=week_warning, week_critical=week_critical,
                                      reference=reference)


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0106_withdrawal_shorter_said'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='MortalityLimit',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Updated at')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='Version')),
                ('is_deleted', models.BooleanField(db_index=True, default=False, verbose_name='Deleted')),
                ('deleted_at', models.DateTimeField(blank=True, null=True, verbose_name='Deleted at')),
                ('target', models.CharField(choices=[('production', 'Production fish'), ('cleaner_fish', 'Cleaner fish')], default='production', max_length=12, verbose_name='Fish')),
                ('from_weight_g', models.DecimalField(decimal_places=2, default=0, max_digits=9, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(1000000)], verbose_name='From (g)')),
                ('day_warning', models.DecimalField(decimal_places=3, max_digits=6, validators=[django.core.validators.MinValueValidator(Decimal('0.001')), django.core.validators.MaxValueValidator(Decimal('100'))], verbose_name='Raised on a day (%)')),
                ('day_critical', models.DecimalField(decimal_places=3, max_digits=6, validators=[django.core.validators.MinValueValidator(Decimal('0.001')), django.core.validators.MaxValueValidator(Decimal('100'))], verbose_name='Critical on a day (%)')),
                ('week_warning', models.DecimalField(decimal_places=3, max_digits=6, validators=[django.core.validators.MinValueValidator(Decimal('0.001')), django.core.validators.MaxValueValidator(Decimal('100'))], verbose_name='Raised in 7 days (%)')),
                ('week_critical', models.DecimalField(decimal_places=3, max_digits=6, validators=[django.core.validators.MinValueValidator(Decimal('0.001')), django.core.validators.MaxValueValidator(Decimal('100'))], verbose_name='Critical in 7 days (%)')),
                ('least_dead', models.PositiveIntegerField(default=3, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(1000000)], verbose_name='From (dead fish)')),
                ('reference', models.CharField(blank=True, max_length=500, verbose_name='Source')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Created by')),
                ('deleted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Deleted by')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Updated by')),
            ],
            options={
                'verbose_name': 'mortality limit',
                'verbose_name_plural': 'mortality limits',
                'db_table': 'mortality_limits',
                'ordering': ['-target', 'from_weight_g'],
                'constraints': [models.UniqueConstraint(condition=models.Q(('is_deleted', False)), fields=('target', 'from_weight_g'), name='uq_mortality_limits_live', violation_error_message='These fish already have a limit from this weight.'), models.CheckConstraint(condition=models.Q(('target__in', ['production', 'cleaner_fish'])), name='chk_mortality_limits_target'), models.CheckConstraint(condition=models.Q(('from_weight_g__gte', 0)), name='chk_mortality_limits_weight'), models.CheckConstraint(condition=models.Q(('day_critical__gte', models.F('day_warning')), ('day_critical__lte', Decimal('100')), ('day_warning__gte', Decimal('0.001'))), name='chk_mortality_limits_day', violation_error_message='Critical is at or above raised, and at most 100.'), models.CheckConstraint(condition=models.Q(('week_critical__gte', models.F('week_warning')), ('week_critical__lte', Decimal('100')), ('week_warning__gte', Decimal('0.001'))), name='chk_mortality_limits_week', violation_error_message='Critical is at or above raised, and at most 100.'), models.CheckConstraint(condition=models.Q(('least_dead__gte', 1)), name='chk_mortality_limits_least')],
            },
        ),
        migrations.RunPython(write, migrations.RunPython.noop),
    ]
