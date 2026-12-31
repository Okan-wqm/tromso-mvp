"""What the farm server's heartbeat found last, for the Server page (core.models.ServerLine; the heartbeat writes it as the
database's backup role: deploy/db/sql/grants.sql), and after how many silent minutes the page says that the server is silent (20:
four of its five-minute runs missed). Schema only: the table starts empty, the setting's default fills the one row. Reversed,
both go."""
import django.core.validators
import django.db.models.functions.datetime
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0042_unusual_dose'),
    ]

    operations = [
        migrations.CreateModel(
            name='ServerLine',
            fields=[
                ('name', models.CharField(max_length=80, primary_key=True, serialize=False, verbose_name='Name')),
                ('state', models.CharField(blank=True, choices=[('ok', 'In order'), ('none', 'Not yet'), ('warning', 'Warning'), ('failing', 'Not in order')], max_length=8, verbose_name='State')),
                ('moment', models.DateTimeField(blank=True, null=True, verbose_name='Moment')),
                ('amount', models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='Amount')),
                ('said_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), editable=False, verbose_name='Said')),
            ],
            options={
                'verbose_name': 'line of the server',
                'verbose_name_plural': 'lines of the server',
                'db_table': 'core_server_lines',
                'default_permissions': ('view',),
            },
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='server_silent_minutes',
            field=models.PositiveSmallIntegerField(default=20, validators=[django.core.validators.MinValueValidator(10), django.core.validators.MaxValueValidator(1440)], verbose_name='The server is silent after (minutes)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('server_silent_minutes__gte', 10), ('server_silent_minutes__lte', 1440)), name='chk_platform_settings_server_silent_minutes'),
        ),
        migrations.AddConstraint(
            model_name='serverline',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('amount', None), ('moment', None), ('state__in', ['ok', 'none', 'warning', 'failing'])), models.Q(('amount', None), ('moment__isnull', False), ('state', '')), models.Q(('amount__isnull', False), ('moment', None), ('state', '')), _connector='OR'), name='chk_core_server_lines_one_thing'),
        ),
        migrations.AddConstraint(
            model_name='serverline',
            constraint=models.CheckConstraint(condition=models.Q(('name__regex', '^[A-Za-z0-9 ._?/-]+$')), name='chk_core_server_lines_name'),
        ),
    ]
