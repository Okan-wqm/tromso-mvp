# Written by hand: triggers on tables that are there; no column changes and no row is written.
"""The pages read from a document's PDF are written with its file and go with it, never edited; the database holds it (SEC-6,
core.operations.WrittenOnce)."""
from django.db import migrations

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('knowledge', '0002_search_letters'),
    ]

    operations = [
        WrittenOnce('document_pages', removable=True),
    ]
