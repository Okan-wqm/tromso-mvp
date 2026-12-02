"""The booking guard judges a booking's last day on its experiment's site's clock (REVIEW-1 T1-1): a booking's days are
the site's (the sealed cells read them so, 0008), but `system_booked_from_today` compared them with `current_date`, the
database session's day, which is UTC's. After an Oslo site's midnight it held a system whose booking had ended (closed,
wrongly, for an hour or two), and on a site west of UTC it let a tank join or leave the system on the booking's own
last day, from UTC's midnight to the site's (open: the cells then no longer match the tanks). Today is now the site's,
at the statement's moment, as Django's Now() reads the clock: `(statement_timestamp() AT TIME ZONE st.timezone)::date`.
The function's signature and its callers (tank_system_booked, system_parent_booked) are unchanged."""
from django.db import migrations

BEFORE = """
CREATE OR REPLACE FUNCTION system_booked_from_today(uuid) RETURNS boolean AS $$
    WITH RECURSIVE up(id) AS (
        SELECT $1
        UNION
        SELECT s.parent_id FROM systems s JOIN up ON s.id = up.id WHERE s.parent_id IS NOT NULL)
    SELECT EXISTS (
        SELECT 1 FROM experiment_replicate_systems b
            JOIN experiment_replicates r ON r.id = b.replicate_id AND NOT r.is_deleted
            JOIN experiment_groups g ON g.id = r.group_id AND NOT g.is_deleted
            JOIN experiments e ON e.id = g.experiment_id AND NOT e.is_deleted
        WHERE b.system_id IN (SELECT id FROM up) AND NOT b.is_deleted AND b.until_on >= current_date)
$$ LANGUAGE sql STABLE;
"""

AFTER = """
CREATE OR REPLACE FUNCTION system_booked_from_today(uuid) RETURNS boolean AS $$
    WITH RECURSIVE up(id) AS (
        SELECT $1
        UNION
        SELECT s.parent_id FROM systems s JOIN up ON s.id = up.id WHERE s.parent_id IS NOT NULL)
    SELECT EXISTS (
        SELECT 1 FROM experiment_replicate_systems b
            JOIN experiment_replicates r ON r.id = b.replicate_id AND NOT r.is_deleted
            JOIN experiment_groups g ON g.id = r.group_id AND NOT g.is_deleted
            JOIN experiments e ON e.id = g.experiment_id AND NOT e.is_deleted
            JOIN sites st ON st.id = e.site_id
        WHERE b.system_id IN (SELECT id FROM up) AND NOT b.is_deleted
          AND b.until_on >= (statement_timestamp() AT TIME ZONE st.timezone)::date)
$$ LANGUAGE sql STABLE;
"""
assert BEFORE.replace('current_date', '') != BEFORE and 'current_date' not in AFTER


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0009_share_starts_on_the_databases_clock'),
    ]

    operations = [
        migrations.RunSQL(AFTER, reverse_sql=BEFORE),
    ]
