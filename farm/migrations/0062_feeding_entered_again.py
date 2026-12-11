"""A feeding record entered again in place of a voided one (`replaces`) keeps that one's place in the store's book on its
day in its unit (`placed_by`); every record written before this migration is marked (`legacy`, set once here), and the
store draws it before its day's counts, as main did: the coordinator's calls after REVIEW-3 of core-fixes-3. Back, the
columns go."""
import django.db.models.deletion
from django.db import migrations, models


def mark_existing(apps, schema_editor):
    apps.get_model('farm', 'FeedingRecord')._base_manager.update(legacy=True)


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0061_site_closed_on'),
    ]

    operations = [
        migrations.AddField(
            model_name='feedingrecord',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True,
                                       on_delete=django.db.models.deletion.PROTECT, related_name='entered_again_as',
                                       to='farm.feedingrecord', verbose_name='Entered again in place of'),
        ),
        migrations.AddField(
            model_name='feedingrecord',
            name='placed_by',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='Placed as recorded at'),
        ),
        migrations.AddField(
            model_name='feedingrecord',
            name='legacy',
            field=models.BooleanField(default=False, editable=False,
                                      verbose_name='Written before feeding was drawn at its time'),
        ),
        migrations.RunPython(mark_existing, migrations.RunPython.noop),
    ]
