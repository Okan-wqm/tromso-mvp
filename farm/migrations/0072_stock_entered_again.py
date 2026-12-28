"""A stock operation entered again in place of a voided one (STK-3): StockOperation.replaces (once: one to one) and the
order of entry it keeps on its day, `place`. Schema only: two empty columns and a check every row meets, so no operation
stored before it changes its place. Back, the columns go."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0071_harvest_emptied'),
    ]

    operations = [
        migrations.AddField(
            model_name='stockoperation',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT,
                                       related_name='entered_again_as', to='farm.stockoperation',
                                       verbose_name='Entered again in place of'),
        ),
        migrations.AddField(
            model_name='stockoperation',
            name='place',
            field=models.BigIntegerField(blank=True, editable=False, null=True, verbose_name='Order of entry kept'),
        ),
        migrations.AddConstraint(
            model_name='stockoperation',
            constraint=models.CheckConstraint(
                condition=models.Q(('place__isnull', True), ('replaces__isnull', False), _connector='OR'),
                name='chk_stock_operations_place'),
        ),
    ]
