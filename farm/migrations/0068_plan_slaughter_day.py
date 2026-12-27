# The day a planned harvest's fish are slaughtered, when they wait after leaving the unit (12a-G1). Every plan stored so far
# keeps none: its notice reports the day the fish leave, as it did. Adding a nullable column rewrites no row.

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0067_treatment_medicine_source'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='handlingplanitem',
            name='slaughter_on',
            field=models.DateField(blank=True, null=True, verbose_name='Slaughter day'),
        ),
        migrations.AddConstraint(
            model_name='handlingplanitem',
            constraint=models.CheckConstraint(condition=models.Q(('slaughter_on__isnull', True), models.Q(('kind', 'harvest'), ('slaughter_on__gte', models.F('date'))), _connector='OR'), name='chk_handling_plan_items_slaughter', violation_error_message='The fish are slaughtered on the day they leave the unit or after it.'),
        ),
    ]
