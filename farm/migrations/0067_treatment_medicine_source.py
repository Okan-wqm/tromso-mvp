"""Where a treatment's medicine came from (medicine stock, slice 2; plan/medicine-stock/SPEC.md v2, 2.5, 2.7, 9.2).

- Treatment.medicine_source: from the farm's store, brought for this treatment, in medicated feed; blank: not recorded
  (a warning gone past and completed later, never refused: H1).
- Treatment.outside_supplier, outside_lots, outside_reference: who supplied a medicine brought for the treatment
  (Art. 108(2)(d)), its lots when known, the document of its acquisition (Art. 108(2)(e)).
- Four checks of consistency, never of presence: a source only with a medicine; medicated feed only for an in-feed
  treatment; the outside details only for a brought medicine; no typed amount for a medicine from the store (its amount
  is what is taken from the store).

Schema only, with no data step (the 2026-12-13 migration rule): every existing treatment reads "not recorded" and meets
the checks (farm/tests/test_migration_treatment_source.py). Back, the columns and checks go."""
import django.db.models.deletion
from django.db import migrations, models

MEDICINAL = ('bath', 'in_feed', 'injection', 'dip')


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0066_withdrawal_words_sealed'),
    ]

    operations = [
        migrations.AddField(
            model_name='treatment',
            name='medicine_source',
            field=models.CharField(blank=True, choices=[('store', 'From the farm’s store'),
                                                        ('outside', 'Brought for this treatment'),
                                                        ('medicated_feed', 'In medicated feed')],
                                   max_length=20, verbose_name='Where the medicine came from'),
        ),
        migrations.AddField(
            model_name='treatment',
            name='outside_supplier',
            field=models.ForeignKey(blank=True,
                                    error_messages={'invalid': 'Choose a supplier of medicines and vaccines.'},
                                    limit_choices_to={'is_deleted': False, 'supplies__contains': ['medicines']},
                                    null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='supplied_treatments', to='farm.supplier', verbose_name='Supplied by'),
        ),
        migrations.AddField(
            model_name='treatment',
            name='outside_lots',
            field=models.CharField(blank=True, max_length=200, verbose_name='Lot numbers'),
        ),
        migrations.AddField(
            model_name='treatment',
            name='outside_reference',
            field=models.CharField(blank=True, max_length=100, verbose_name='Document number'),
        ),
        migrations.AddConstraint(
            model_name='treatment',
            constraint=models.CheckConstraint(
                condition=models.Q(method__in=MEDICINAL,
                                   medicine_source__in=['', 'store', 'outside', 'medicated_feed'])
                | (~models.Q(method__in=MEDICINAL) & models.Q(medicine_source='')),
                name='chk_treatments_source',
                violation_error_message='A treatment without a medicine has no medicine to come from anywhere.'),
        ),
        migrations.AddConstraint(
            model_name='treatment',
            constraint=models.CheckConstraint(
                condition=~models.Q(medicine_source='medicated_feed') | models.Q(method='in_feed'),
                name='chk_treatments_medicated_feed_source',
                violation_error_message='Only an in-feed treatment is given in medicated feed.'),
        ),
        migrations.AddConstraint(
            model_name='treatment',
            constraint=models.CheckConstraint(
                condition=models.Q(medicine_source='outside')
                | models.Q(outside_supplier__isnull=True, outside_lots='', outside_reference=''),
                name='chk_treatments_outside_fields',
                violation_error_message='The supplier, the lots and the document are of a medicine brought for this '
                                        'treatment.'),
        ),
        migrations.AddConstraint(
            model_name='treatment',
            constraint=models.CheckConstraint(
                condition=~models.Q(medicine_source='store') | models.Q(amount_value__isnull=True, amount_unit=''),
                name='chk_treatments_store_amount',
                violation_error_message='The amount of a medicine from the store is what is taken from the store: '
                                        'leave it empty.'),
        ),
    ]
