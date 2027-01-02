"""What a treatment did (farm/health/effect.py): a table of its own, written once. Every treatment recorded from now on is asked about; those
that are there already are not, since nobody was told to look (their effect can be said all the same)."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0100_treatment_moves'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='treatment',
            name='effect_asked',
            field=models.BooleanField(default=False, editable=False, verbose_name='Its effect is asked for'),
        ),
        migrations.AlterField(
            model_name='treatment',
            name='effect_asked',
            field=models.BooleanField(default=True, editable=False, verbose_name='Its effect is asked for'),
        ),
        migrations.CreateModel(
            name='TreatmentEffect',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Recorded at')),
                ('evaluated_on', models.DateField(verbose_name='Evaluated on')),
                ('evaluated_by', models.CharField(max_length=200, verbose_name='Evaluated by')),
                ('result', models.CharField(choices=[('good', 'As expected'), ('poor', 'Poorer than expected'), ('none', 'No effect'), ('unknown', 'Cannot be said')], max_length=10, verbose_name='Effect')),
                ('injuries', models.CharField(blank=True, max_length=500, verbose_name='Injuries and deaths after it')),
                ('conclusion', models.TextField(blank=True, max_length=2000, verbose_name='Conclusion')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Recorded by')),
                ('treatment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='effects', to='farm.treatment', verbose_name='Treatment')),
            ],
            options={
                'verbose_name': 'effect of a treatment',
                'verbose_name_plural': 'effects of treatments',
                'db_table': 'treatment_effects',
                'ordering': ['id'],
                'constraints': [models.CheckConstraint(condition=models.Q(('result__in', ['good', 'poor', 'none', 'unknown'])), name='chk_treatment_effects_result'), models.CheckConstraint(condition=models.Q(('evaluated_by', ''), _negated=True), name='chk_treatment_effects_by'), models.CheckConstraint(condition=models.Q(('result', 'good'), models.Q(('conclusion', ''), _negated=True), _connector='OR'), name='chk_treatment_effects_conclusion', violation_error_message='Say what was found: the likely cause, whether the sensitivity is examined, and what is done now; or why the effect cannot be said.')],
            },
        ),
        WrittenOnce('treatment_effects'),
    ]
