# Written by hand: three functions and two triggers; no table or column changes and no row is written.
"""Two devices of one broker whose topics can name the same message do not publish with different credentials.

A topic may hold one "+", a level the device fills in. `manage.py sensor_broker_sync` gives each gateway the right to write its
devices' topics, "+" included, in the one access list of the broker, whichever connection the devices are of, and the ingest
gives a message to the device whose topic says it most exactly. So a device's "+" could take in another device's topic, and
the gateway of the first could send readings of the second. With one credential for both there is nothing to keep apart: it
is the same gateway. A device without a credential has no gateway, so it is compared once it is given one.

A rule over rows, so a constraint trigger on the devices and one on the connections (whose address says which broker), as
sensors 0024's, under one lock: of two saves at the same moment the second sees the first. Checked when a topic, a
credential, a connection, its address or a deletion is written; a pair already there is kept as it is, is named here and by
the check sensors.W003, and stops nothing else."""
from django.db import migrations

RULE = """
CREATE FUNCTION sensors_topics_meet(one text, other text) RETURNS boolean AS $$
    SELECT cardinality(string_to_array(one, '/')) = cardinality(string_to_array(other, '/'))
           AND NOT EXISTS (SELECT 1 FROM unnest(string_to_array(one, '/'), string_to_array(other, '/')) AS level(a, b)
                           WHERE a <> b AND a <> '+' AND b <> '+')
$$ LANGUAGE sql IMMUTABLE;

-- The devices whose messages another gateway could send, and that gateway's: of one connection's devices, of one device, or
-- of all of them (both NULL).
CREATE FUNCTION sensors_gateways_that_meet(of_device uuid, of_connection uuid)
RETURNS TABLE (code text, topic text, other_code text, other_topic text) AS $$
    SELECT d.code, d.topic, o.code, o.topic
      FROM sensors_device d JOIN sensors_connection dc ON dc.id = d.connection_id
      JOIN sensors_device o ON o.credential_id <> d.credential_id AND NOT o.is_deleted
      JOIN sensors_connection oc ON oc.id = o.connection_id AND lower(oc.host) = lower(dc.host) AND oc.port = dc.port
     WHERE NOT d.is_deleted AND (of_device IS NULL OR d.id = of_device)
       AND (of_connection IS NULL OR d.connection_id = of_connection)
       AND (of_device IS NOT NULL OR of_connection IS NOT NULL OR d.id < o.id)
       AND sensors_topics_meet(d.topic, o.topic)
     ORDER BY d.code, o.code
$$ LANGUAGE sql STABLE;

CREATE FUNCTION sensors_gateways_apart() RETURNS trigger AS $$
DECLARE
    met record;
BEGIN
    IF TG_TABLE_NAME = 'sensors_device' THEN
        IF NEW.is_deleted OR (
            TG_OP = 'UPDATE' AND NOT OLD.is_deleted AND OLD.topic = NEW.topic AND OLD.connection_id = NEW.connection_id
            AND OLD.credential_id IS NOT DISTINCT FROM NEW.credential_id) THEN
            RETURN NULL;
        END IF;
    ELSIF lower(OLD.host) = lower(NEW.host) AND OLD.port = NEW.port THEN
        RETURN NULL;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('sensors_gateways_apart'));
    IF TG_TABLE_NAME = 'sensors_device' THEN
        SELECT * INTO met FROM sensors_gateways_that_meet(NEW.id, NULL) LIMIT 1;
    ELSE
        SELECT * INTO met FROM sensors_gateways_that_meet(NULL, NEW.id) LIMIT 1;
    END IF;
    IF met.code IS NOT NULL THEN
        RAISE EXCEPTION 'The topics of the devices % (%) and % (%) can name the same message, and the two publish with different credentials', met.code, met.topic, met.other_code, met.other_topic
            USING ERRCODE = 'check_violation', CONSTRAINT = 'trg_sensors_gateways_apart';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER trg_sensors_gateways_apart
    AFTER INSERT OR UPDATE OF topic, credential_id, connection_id, is_deleted ON sensors_device
    FOR EACH ROW EXECUTE FUNCTION sensors_gateways_apart();
CREATE CONSTRAINT TRIGGER trg_sensors_gateways_apart AFTER UPDATE OF host, port ON sensors_connection
    FOR EACH ROW EXECUTE FUNCTION sensors_gateways_apart();
"""
DROP = """
DROP TRIGGER IF EXISTS trg_sensors_gateways_apart ON sensors_connection;
DROP TRIGGER IF EXISTS trg_sensors_gateways_apart ON sensors_device;
DROP FUNCTION IF EXISTS sensors_gateways_apart();
DROP FUNCTION IF EXISTS sensors_gateways_that_meet(uuid, uuid);
DROP FUNCTION IF EXISTS sensors_topics_meet(text, text);
"""


def say_pairs(apps, schema_editor):
    """Names each pair of devices that is so today; changes nothing and stops nothing."""
    with schema_editor.connection.cursor() as cursor:
        cursor.execute('SELECT * FROM sensors_gateways_that_meet(NULL, NULL)')
        for one, topic, other, second in cursor.fetchall():
            print(f'\n  The devices {one} ({topic}) and {other} ({second}) publish with different credentials on topics that '
                  f'can name the same message: change one of the topics, or give both the same credential.')


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0026_alarm_event_clear_since'),
    ]

    operations = [
        migrations.RunSQL(RULE, reverse_sql=DROP),
        migrations.RunPython(say_pairs, migrations.RunPython.noop),
    ]
