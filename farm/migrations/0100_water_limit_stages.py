from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models
from django.db.models import F, Q

WEIGHED = ['fry', 'parr', 'smolt', 'ongrowing']


class Migration(migrations.Migration):
    """A water limit can be for one life stage of its species: eggs and alevins by what the batch was stocked as, fry and older by the
    weights of the row (farm/water/stages.py). Every row there is stays the species' own (stage ''), which judges every fish that has
    no row for its stage, so no value is judged otherwise than before.

    Going back fails once a species has a row for a stage beside its own for the same parameter and water type: the constraint it puts
    back allows one of them, and which one should judge every fish is not the migration's to say. Nothing is changed or lost by it;
    remove the rows for stages first."""

    dependencies = [
        ('farm', '0099_feedingrecord_water_ack'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='waterlimit',
            options={'ordering': ['species__common_name', 'parameter', 'water_type',
                                  models.OrderBy(F('min_weight_g'), nulls_first=True), 'stage'],
                     'verbose_name': 'water limit', 'verbose_name_plural': 'water limits'},
        ),
        migrations.RemoveConstraint(model_name='waterlimit', name='uq_water_limits_live'),
        migrations.AddField(
            model_name='waterlimit',
            name='stage',
            field=models.CharField(blank=True, choices=[
                ('eggs', 'Eggs'), ('alevins', 'Alevins (yolk sac)'), ('fry', 'Fry'), ('parr', 'Parr'), ('smolt', 'Smolt and post-smolt'),
                ('ongrowing', 'On-growing')], default='', max_length=20, verbose_name='Life stage'),
        ),
        migrations.AddField(
            model_name='waterlimit',
            name='min_weight_g',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True, verbose_name='From weight (g)',
                                      validators=[MinValueValidator(0), MaxValueValidator(1000000)]),
        ),
        migrations.AddField(
            model_name='waterlimit',
            name='max_weight_g',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True, verbose_name='Up to weight (g)',
                                      validators=[MinValueValidator(Decimal('0.01')), MaxValueValidator(1000000)]),
        ),
        migrations.AddConstraint(
            model_name='waterlimit',
            constraint=models.UniqueConstraint(
                condition=Q(is_deleted=False), fields=('species', 'parameter', 'water_type', 'stage'), name='uq_water_limits_live',
                violation_error_message='This species already has limits for this parameter, water type and life stage.'),
        ),
        migrations.AddConstraint(
            model_name='waterlimit',
            constraint=models.CheckConstraint(condition=Q(stage__in=['', 'eggs', 'alevins', *WEIGHED]), name='chk_water_limits_stage'),
        ),
        migrations.AddConstraint(
            model_name='waterlimit',
            constraint=models.CheckConstraint(
                condition=(Q(stage__in=WEIGHED) & (Q(min_weight_g__isnull=False) | Q(max_weight_g__isnull=False)))
                | (~Q(stage__in=WEIGHED) & Q(min_weight_g__isnull=True, max_weight_g__isnull=True)),
                name='chk_water_limits_stage_weights',
                violation_error_message='Give the weight from, the weight to, or both: the fish of this stage are known by their weight.'),
        ),
        migrations.AddConstraint(
            model_name='waterlimit',
            constraint=models.CheckConstraint(
                condition=(Q(min_weight_g__isnull=True) | Q(min_weight_g__gte=0, min_weight_g__lte=1000000))
                & (Q(max_weight_g__isnull=True) | Q(max_weight_g__gte=Decimal('0.01'), max_weight_g__lte=1000000))
                & (Q(min_weight_g__isnull=True) | Q(max_weight_g__isnull=True) | Q(min_weight_g__lt=F('max_weight_g'))),
                name='chk_water_limits_weights', violation_error_message='The lower weight must be below the upper weight.'),
        ),
    ]
