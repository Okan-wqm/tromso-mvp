"""The sample an oxygen's basis is of (WAT-1): the temperature or the salinity an oxygen was worked out with names its sample,
so voiding that sample ends its part in the oxygen (farm/water/read.py `voided_bases`). Empty in every row there is:
their samples are found by the time and the value stored with the basis; nothing is written into them. An id, not a
foreign key: water_measurements is a hypertable. The two checks take the new columns in: a sample only beside a basis."""

from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0070_batch_number_taken_message'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='watermeasurement',
            name='chk_water_measurements_oxygen_basis_temperature',
        ),
        migrations.RemoveConstraint(
            model_name='watermeasurement',
            name='chk_water_measurements_oxygen_basis_salinity',
        ),
        migrations.AddField(
            model_name='watermeasurement',
            name='oxygen_basis_salinity_sample',
            field=models.UUIDField(blank=True, null=True, verbose_name='Sample of the oxygen’s salinity'),
        ),
        migrations.AddField(
            model_name='watermeasurement',
            name='oxygen_basis_temperature_sample',
            field=models.UUIDField(blank=True, null=True, verbose_name='Sample of the oxygen’s temperature'),
        ),
        migrations.AddConstraint(
            model_name='watermeasurement',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('oxygen_basis_temperature_at__isnull', True), ('oxygen_basis_temperature_c__isnull', True), ('oxygen_basis_temperature_channel__isnull', True), ('oxygen_basis_temperature_sample__isnull', True), ('oxygen_basis_temperature_source', '')), models.Q(models.Q(('oxygen_mg_l__isnull', False), ('oxygen_saturation_pct__isnull', False), _connector='OR'), ('oxygen_basis_temperature_c__gte', Decimal('-3')), ('oxygen_basis_temperature_c__lte', Decimal('40')), ('temperature_c__isnull', True), models.Q(('oxygen_basis_temperature_source', ''), _negated=True)), _connector='OR'), name='chk_water_measurements_oxygen_basis_temperature'),
        ),
        migrations.AddConstraint(
            model_name='watermeasurement',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('oxygen_basis_salinity_at__isnull', True), ('oxygen_basis_salinity_channel__isnull', True), ('oxygen_basis_salinity_ppt__isnull', True), ('oxygen_basis_salinity_sample__isnull', True), ('oxygen_basis_salinity_source', '')), models.Q(models.Q(('oxygen_mg_l__isnull', False), ('oxygen_saturation_pct__isnull', False), _connector='OR'), ('oxygen_basis_salinity_ppt__gte', Decimal('0')), ('oxygen_basis_salinity_ppt__lte', Decimal('50')), ('salinity_ppt__isnull', True), models.Q(('oxygen_basis_salinity_source', ''), _negated=True)), _connector='OR'), name='chk_water_measurements_oxygen_basis_salinity'),
        ),
    ]
