# Written by hand: a function and two triggers; no table or column changes and no row is written.
"""A broker user name belongs to one side only: the ingest service's own (`sensors_connection.username`) or a gateway's
(`sensors_credential.username`), never both. `manage.py sensor_broker_sync` writes both into the broker's files, and
with one name twice Mosquitto takes the later line: the ingest's own password was refused, the gateway's let in with the
right to read every device's topic, and every live value stopped (the audit of 12.2026, MON-4). Two connections may share
a name (the demo's and a farm's own listen with one sign-in).

One rule over two tables, so a trigger on each, one lock for both (two saves at the same moment are checked one after the
other). Names are compared without case, as a credential's own uniqueness is; deleted rows do not count until they come
back. Checked when a name is written, changed or brought back: a clash that is already there is kept as it is, is said
here, stops nothing else, and the command refuses to write the files until one of the two is renamed."""
from django.db import migrations

RULE = """
CREATE FUNCTION sensors_broker_user_once() RETURNS trigger AS $$
DECLARE
    taken boolean;
BEGIN
    IF NEW.is_deleted OR NEW.username = '' OR (
        TG_OP = 'UPDATE' AND lower(OLD.username) = lower(NEW.username) AND NOT OLD.is_deleted) THEN
        RETURN NULL;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('sensors_broker_user_once'));
    IF TG_TABLE_NAME = 'sensors_credential' THEN
        SELECT EXISTS (SELECT 1 FROM sensors_connection WHERE NOT is_deleted AND lower(username) = lower(NEW.username)) INTO taken;
    ELSE
        SELECT EXISTS (SELECT 1 FROM sensors_credential WHERE NOT is_deleted AND lower(username) = lower(NEW.username)) INTO taken;
    END IF;
    IF taken THEN
        RAISE EXCEPTION 'The broker user name % is already in use: the ingest service and a gateway never share one', NEW.username
            USING ERRCODE = 'check_violation', CONSTRAINT = 'trg_sensors_broker_user_once';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER trg_sensors_broker_user_once AFTER INSERT OR UPDATE OF username, is_deleted ON sensors_credential
    FOR EACH ROW EXECUTE FUNCTION sensors_broker_user_once();
CREATE CONSTRAINT TRIGGER trg_sensors_broker_user_once AFTER INSERT OR UPDATE OF username, is_deleted ON sensors_connection
    FOR EACH ROW EXECUTE FUNCTION sensors_broker_user_once();
"""
DROP = """
DROP TRIGGER IF EXISTS trg_sensors_broker_user_once ON sensors_connection;
DROP TRIGGER IF EXISTS trg_sensors_broker_user_once ON sensors_credential;
DROP FUNCTION IF EXISTS sensors_broker_user_once();
"""


def say_clashes(apps, schema_editor):
    """Names each credential that has a connection's user name today; changes nothing and stops nothing."""
    with schema_editor.connection.cursor() as cursor:
        cursor.execute('SELECT DISTINCT c.username, n.name FROM sensors_credential c JOIN sensors_connection n '
                       'ON lower(n.username) = lower(c.username) WHERE NOT c.is_deleted AND NOT n.is_deleted ORDER BY 1, 2')
        for username, name in cursor.fetchall():
            print(f'\n  The sensor credential "{username}" has the user name of the connection "{name}": rename one of the '
                  f'two; until then manage.py sensor_broker_sync does not write the broker\'s files.')


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0023_conversion_sizes'),
    ]

    operations = [
        migrations.RunPython(say_clashes, migrations.RunPython.noop),
        migrations.RunSQL(RULE, reverse_sql=DROP),
    ]
