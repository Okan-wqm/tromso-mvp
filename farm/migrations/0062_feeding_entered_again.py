"""A feeding record entered again in place of a voided one (`replaces`) keeps that one's place in the store's book on its
day in its unit (`placed_by`): the coordinator's call after REVIEW-3 of core-fixes-3. Back, the columns go."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0061_site_closed_on'),
    ]

    operations = [
        migrations.AddField(
            model_name='feedingrecord',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True,
                                       on_delete=django.db.models.deletion.PROTECT, related_name='replaced_by',
                                       to='farm.feedingrecord', verbose_name='Entered again in place of'),
        ),
        migrations.AddField(
            model_name='feedingrecord',
            name='placed_by',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='Placed as recorded at'),
        ),
    ]
