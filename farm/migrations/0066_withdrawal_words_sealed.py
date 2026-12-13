"""RED PROOF STUB (ci/core-fixes-6a2-red1 only): the migration's data step does nothing, so the executor test shows its
assertions fail without it."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [('farm', '0065_harvest_purpose')]

    operations = [migrations.RunPython(migrations.RunPython.noop, migrations.RunPython.noop)]
