"""The right to every name on the list of people on site (suggestion D11): a row of the permission table, made after the migration
as every model's are. No role is given it and none is changed; going back leaves the row, as Django does."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('hr', '0017_leave_allowances'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='attendancerecord',
            options={'ordering': ['-clock_in'],
                     'permissions': [('on_site_attendancerecord', 'Can read the name of everyone on site')],
                     'verbose_name': 'attendance record', 'verbose_name_plural': 'attendance records'},
        ),
    ]
