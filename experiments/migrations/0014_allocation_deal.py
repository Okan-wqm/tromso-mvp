"""What a seeded deal gave, kept with its seed (EXP-16): the method sorts the pool by the codes, so a tank renamed after the
deal gave another deal for the same seed, and nothing stored said what had been dealt. Additive: a deal made before this has
none (its codes are in the activity log), and the Places tab says so."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0013_share_of_two_whole_years'),
    ]

    operations = [
        migrations.AddField(
            model_name='experiment',
            name='allocation_deal',
            field=models.JSONField(blank=True, null=True, verbose_name='What the deal gave'),
        ),
        migrations.AddConstraint(
            model_name='experiment',
            constraint=models.CheckConstraint(
                condition=models.Q(('allocation_deal__isnull', True), ('allocation_method', 'sha256_v1'), _connector='OR'),
                name='chk_experiments_allocation_deal',
                violation_error_message='Only a randomised allocation has the list of its deal.'),
        ),
    ]
