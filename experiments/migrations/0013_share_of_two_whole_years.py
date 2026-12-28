"""A share may last two whole years (EXP-14): its end is the end of its last day, so a share to the same date two years on is
up to a day longer than the days between, and was refused. The day itself is counted on the site's clock
(`services.share`); the constraint holds the length: 731 days (two years, one with a 29 February), the rest of the last day
and the hour a change of the clock adds. Looser than before: every stored share fits it."""
import datetime

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0012_placement_taken_back'),
    ]

    operations = [
        migrations.RemoveConstraint(model_name='experimentshare', name='chk_experiment_shares_length'),
        migrations.AddConstraint(
            model_name='experimentshare',
            constraint=models.CheckConstraint(
                condition=models.Q(valid_until__lte=models.F('valid_from') + datetime.timedelta(days=732, hours=1)),
                name='chk_experiment_shares_length',
                violation_error_message='A share lasts at most two years: renew it when it ends.'),
        ),
    ]
