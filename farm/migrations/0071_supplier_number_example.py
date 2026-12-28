"""The examples in the refusal of a supplier's organisation number are numbers its check digit accepts (LAW-24). The state
alone: no SQL, no row."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0070_batch_number_taken_message'),
    ]

    operations = [
        migrations.AlterField(
            model_name='supplier',
            name='organisation_number',
            field=models.CharField(blank=True, max_length=50, verbose_name='Organisation number', validators=[
                django.core.validators.RegexValidator(
                    '^[A-Z0-9-]+$', 'Use letters, digits and hyphens only, e.g. 987654325 or NO987654325MVA.')]),
        ),
        migrations.AlterConstraint(
            model_name='supplier',
            name='chk_suppliers_organisation_number',
            constraint=models.CheckConstraint(
                condition=models.Q(('organisation_number', ''), ('organisation_number__regex', '^[A-Z0-9-]+$'), _connector='OR'),
                name='chk_suppliers_organisation_number',
                violation_error_message='Use letters, digits and hyphens only, e.g. 987654325 or NO987654325MVA.'),
        ),
    ]
