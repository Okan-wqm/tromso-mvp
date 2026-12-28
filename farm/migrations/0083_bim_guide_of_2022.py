"""The BIM guide the starting handling rules cite, "Fish Welfare During Handling", is of December 2022 (FAC-C1): 2024 is the
year in its file's address. Only the note changes, and only where it is word for word as farm 0017 wrote it (as 0064 kept
it): a note the farm wrote or changed is the farm's. The hours are right and stay. Back, the starting notes are as before."""
from importlib import import_module

from django.db import migrations

STARTING = {kind: note for kind, (_hours, note) in
            import_module('farm.migrations.0064_plan_time_fast_maximum').STARTING.items()}


def of_2022(note):
    return note.replace('BIM (2024', 'BIM (2022')


def rewrite(apps, words):
    HandlingRule = apps.get_model('farm', 'HandlingRule')
    for kind, note in STARTING.items():
        before, after = words(note)
        HandlingRule.objects.filter(kind=kind, note=before).update(note=after)


def forwards(apps, schema_editor):
    rewrite(apps, lambda note: (note, of_2022(note)))


def backwards(apps, schema_editor):
    rewrite(apps, lambda note: (of_2022(note), note))


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0082_names_whatever_their_case'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
