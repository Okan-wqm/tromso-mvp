"""Who said that a course planned ahead was given until its last day, and when (the suggestions, A8). Schema only: nobody was asked
about the treatments recorded before, so none of them says it; one planned ahead then is asked about as any other. Reversed, the
answers go and every last day stays."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('farm', '0089_health_control_rules'),
    ]

    operations = [
        migrations.AddField(
            model_name='treatment',
            name='end_confirmed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='Last day confirmed'),
        ),
        migrations.AddField(
            model_name='treatment',
            name='end_confirmed_by',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Last day confirmed by'),
        ),
        migrations.AddConstraint(
            model_name='treatment',
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(('end_confirmed_at__isnull', True), ('end_confirmed_by__isnull', True)),
                                   models.Q(('end_confirmed_at__isnull', False), ('end_confirmed_by__isnull', False)), _connector='OR'),
                name='chk_treatments_end_confirmed'),
        ),
    ]
