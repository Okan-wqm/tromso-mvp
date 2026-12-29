# Written by hand: one check of the table made anew, stricter; no row is written.
"""A connection's secret file is a broker's password file, named mqtt_... (sensors/models/connection.py, SECRET_FILE). A row that
names another file from before is kept, and the check then stays unvalidated: the row is refused when it is next saved
(it can be deleted), the ingest does not read its file, and `manage.py check --database default` names it (sensors.W004)."""
import django.core.validators
from django.db import migrations, models

NAME = 'chk_sensors_connection_secret_file'
RULE = "(is_deleted OR secret_file = '' OR secret_file ~ '^mqtt_[A-Za-z0-9_.-]+$')"
SAID = 'A file name that begins with mqtt_, of letters, digits, dot, hyphen and underscore.'


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0028_rows_written_once'),
    ]

    operations = [
        migrations.AlterField(
            model_name='connection', name='secret_file',
            field=models.CharField(blank=True, max_length=100, verbose_name='Secret file', validators=[
                django.core.validators.RegexValidator('^mqtt_[A-Za-z0-9_.-]+$', SAID)])),
        migrations.RemoveConstraint('connection', NAME),
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([
                f"ALTER TABLE sensors_connection ADD CONSTRAINT {NAME} CHECK {RULE} NOT VALID",
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM sensors_connection WHERE NOT {RULE}) THEN "
                f"ALTER TABLE sensors_connection VALIDATE CONSTRAINT {NAME}; END IF; END $$"],
                f"ALTER TABLE sensors_connection DROP CONSTRAINT {NAME}")],
            state_operations=[migrations.AddConstraint('connection', models.CheckConstraint(
                condition=models.Q(('is_deleted', True), ('secret_file', ''), ('secret_file__regex', '^mqtt_[A-Za-z0-9_.-]+$'),
                                   _connector='OR'),
                name=NAME, violation_error_message=SAID))]),
        migrations.RemoveConstraint('connection', 'chk_sensors_connection_secret_dots'),
        migrations.AddConstraint('connection', models.CheckConstraint(
            condition=models.Q(('secret_file__in', ['.', '..']), _negated=True), name='chk_sensors_connection_secret_dots',
            violation_error_message=SAID)),
    ]
