# Written by hand: triggers on tables that are there; no column changes and no row is written.
"""A share of an experiment is never edited or deleted: it is revoked once, by whom and when. The database holds it (SEC-6,
core.operations.WrittenOnce)."""
from django.db import migrations

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0016_copied_words_sealed'),
    ]

    operations = [
        WrittenOnce('experiment_shares', once=('revoked_at', 'revoked_by_id'), people=('created_by_id',)),
    ]
