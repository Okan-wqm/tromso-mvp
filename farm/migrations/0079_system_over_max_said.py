"""The tick "Above the max density, accepted" answers for the system's max biomass too (XCK-2): its words only, no column."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0078_supplier_number_example'),
    ]

    operations = [
        migrations.AlterField(
            model_name='stockoperation',
            name='over_capacity_ack',
            field=models.BooleanField(default=False,
                                      verbose_name='Above the max density or the system’s max biomass, accepted'),
        ),
    ]
