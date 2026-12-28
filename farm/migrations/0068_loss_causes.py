"""The causes of a loss that the authority asks for from 1 January 2027 (LAW-1): new values in the lists of a mortality's
and a cull's reason, and why the fish of a harvest not for food did not go to food (HarvestRecord.loss_reason, HRP-3).
Schema only. The lists only grow, so every recorded row meets the new check and keeps its value; a harvest recorded
before reads '' (not asked for), which the monthly report says and nobody guesses. Back, the column goes and the old
lists hold: refused by the database while a row has one of the new causes."""
from django.db import migrations, models
from django.db.models import Q

MORTALITY = ['disease', 'water_quality', 'oxygen', 'temperature', 'ammonia', 'stress', 'handling', 'predation',
             'cannibalism', 'starvation', 'genetic', 'treatment', 'infection', 'injury', 'poisoning', 'egg_fry',
             'smoltification', 'failed_adaptation', 'deficiency', 'tumour', 'unknown', 'other']
CULL = ['small_size', 'deformed', 'sick', 'poor_growth', 'grading', 'quality', 'other', 'injured', 'emaciated',
        'salmon_handling', 'poor_environment', 'not_used', 'infection', 'infection_control', 'treatment_harm',
        'environment', 'smoltification', 'failed_adaptation', 'deficiency', 'tumour', 'sampling']
TRANSFER = ['density', 'split', 'grading', 'growth_stage', 'water_quality', 'health', 'maintenance', 'harvest_prep',
            'other']
ADJUSTMENT = ['count_correction', 'unaccounted_loss', 'escape', 'other']
HARVEST_LOSS = [
    ('slaughter_reject', 'Sorted out at the slaughterhouse'), ('small_size', 'Small size'), ('deformed', 'Deformed'),
    ('sick', 'Sick'), ('infection', 'Infectious disease'), ('injured', 'Injured'),
    ('treatment_harm', 'Harmed by handling or a treatment'),
    ('environment', 'Harmed by the environment'), ('infection_control', 'Healthy, to stop an infection spreading'),
    ('smoltification', 'Smoltification'), ('failed_adaptation', 'Failed adaptation'),
    ('deficiency', 'Deficiency disease'), ('tumour', 'Tumour'), ('sampling', 'Taken as samples'),
    ('poor_growth', 'Poor growth'), ('grading', 'Grading'), ('quality', 'Quality'), ('other', 'Other')]


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0067_treatment_medicine_source'),
    ]

    operations = [
        migrations.RemoveConstraint(model_name='stockmovement', name='chk_stock_movements_reason'),
        migrations.AddConstraint(
            model_name='stockmovement',
            constraint=models.CheckConstraint(
                condition=(~Q(kind__in=['mortality', 'cull', 'transfer_out', 'adjustment']) & Q(reason='')
                           | Q(kind='mortality', reason__in=MORTALITY) | Q(kind='cull', reason__in=CULL)
                           | Q(kind='transfer_out', reason__in=TRANSFER)
                           | Q(kind='adjustment', reason__in=ADJUSTMENT)),
                name='chk_stock_movements_reason')),
        migrations.AddField(
            model_name='harvestrecord',
            name='loss_reason',
            field=models.CharField(blank=True, choices=HARVEST_LOSS, max_length=20,
                                   verbose_name='Why they do not go to food')),
        migrations.AddConstraint(
            model_name='harvestrecord',
            constraint=models.CheckConstraint(
                condition=(Q(loss_reason='') | Q(loss_reason__in=[value for value, _label in HARVEST_LOSS],
                                                 purpose__in=('destruction', 'ensilage'))),
                name='chk_harvest_records_loss_reason',
                violation_error_message='Only fish that do not go to food have a reason why.')),
    ]
