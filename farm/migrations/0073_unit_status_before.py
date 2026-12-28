"""The status a stock operation moved its unit from, with the reason of that status, on the operation's first line in the
unit (STK-7): what a void puts back. Schema only: two empty columns and a check every row meets; a line written before it
says nothing, and its void does what it did. Back, the columns go."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0072_stock_entered_again'),
    ]

    operations = [
        migrations.AddField(
            model_name='stockmovement',
            name='status_before',
            field=models.CharField(blank=True, choices=[
                ('preparing', 'Preparing'), ('active', 'Active'), ('harvesting', 'Harvesting'), ('cleaning', 'Cleaning'),
                ('maintenance', 'Maintenance'), ('fallow', 'Fallow'), ('quarantine', 'Quarantine'),
                ('inactive', 'Inactive')], default='', max_length=20, verbose_name='Unit status before'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='stockmovement',
            name='status_reason_before',
            field=models.CharField(blank=True, default='', max_length=500, verbose_name='Reason for the status before'),
            preserve_default=False,
        ),
        migrations.AddConstraint(
            model_name='stockmovement',
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(('status_before', ''), ('status_reason_before', '')),
                                   ('status_before__in', ['preparing', 'active', 'harvesting', 'cleaning', 'maintenance',
                                                          'fallow', 'quarantine', 'inactive']), _connector='OR'),
                name='chk_stock_movements_status_before'),
        ),
    ]
