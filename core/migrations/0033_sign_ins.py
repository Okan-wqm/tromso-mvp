"""The record of sign-ins and its figures (0-G2, 0-G4; core/signin.py): who signed in, was refused, held or signed out, a
table of its own because it ends some day, which the activity log never does; and on the platform settings' one row how
many wrong passwords start a wait, the first and the longest wait, and for how many days the record is kept. Schema only:
the columns' defaults fill the row. Reversed, the table and the columns go."""
import core.models
import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0032_one_name_one_account'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='SignIn',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('at', models.DateTimeField(default=core.models.now, verbose_name='When')),
                ('kind', models.CharField(choices=[('in', 'Signed in'), ('refused', 'Wrong password'), ('held', 'Held back after wrong passwords'), ('out', 'Signed out'), ('ended', 'Signed out: the session’s time was up')], max_length=8, verbose_name='Kind')),
                ('name_key', models.CharField(blank=True, max_length=8)),
                ('browser', models.CharField(blank=True, max_length=16)),
            ],
            options={
                'verbose_name': 'sign-in',
                'verbose_name_plural': 'sign-ins',
                'db_table': 'core_sign_ins',
                'ordering': ['-at', '-id'],
            },
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='signin_log_days',
            field=models.PositiveSmallIntegerField(default=365, validators=[django.core.validators.MinValueValidator(30), django.core.validators.MaxValueValidator(1095)], verbose_name='Sign-ins are kept for (days)'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='signin_tries',
            field=models.PositiveSmallIntegerField(default=5, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(20)], verbose_name='Wrong passwords before a wait'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='signin_wait_max_minutes',
            field=models.PositiveSmallIntegerField(default=15, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(60)], verbose_name='The longest wait (minutes)'),
        ),
        migrations.AddField(
            model_name='platformsettings',
            name='signin_wait_seconds',
            field=models.PositiveSmallIntegerField(default=30, validators=[django.core.validators.MinValueValidator(5), django.core.validators.MaxValueValidator(900)], verbose_name='The first wait (seconds)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('signin_tries__gte', 1), ('signin_tries__lte', 20)), name='chk_platform_settings_signin_tries'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('signin_wait_seconds__gte', 5), ('signin_wait_seconds__lte', 900)), name='chk_platform_settings_signin_wait_seconds'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('signin_wait_max_minutes__gte', 1), ('signin_wait_max_minutes__lte', 60)), name='chk_platform_settings_signin_wait_max_minutes'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('signin_log_days__gte', 30), ('signin_log_days__lte', 1095)), name='chk_platform_settings_signin_log_days'),
        ),
        migrations.AddField(
            model_name='signin',
            name='user',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='sign_ins', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddIndex(
            model_name='signin',
            index=models.Index(fields=['name_key', 'browser', 'at'], name='idx_sign_ins_count'),
        ),
        migrations.AddIndex(
            model_name='signin',
            index=models.Index(fields=['user', '-at'], name='idx_sign_ins_user'),
        ),
        migrations.AddConstraint(
            model_name='signin',
            constraint=models.CheckConstraint(condition=models.Q(('kind__in', ['in', 'refused', 'held', 'out', 'ended'])), name='chk_sign_ins_kind'),
        ),
    ]
