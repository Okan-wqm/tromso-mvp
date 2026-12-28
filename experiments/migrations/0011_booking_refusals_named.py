"""The refusals of the booking guard name their trigger (EXP-6): a tank moved into or out of a system booked whole, and a
system put under another while it, one above it or one below it is booked (0004). The two forms say it first, on the field,
with the day the booking ends (Tank.clean, System.clean); a booking made between that check and the save reaches the form
too, as the constraint trigger's refusal core.crud.trigger_refusal puts there (it was a server error). The rule itself is
unchanged, and so is every row."""
from django.db import migrations

BEFORE = """
CREATE OR REPLACE FUNCTION tank_system_booked() RETURNS trigger AS $$
BEGIN
    IF (TG_OP = 'INSERT' AND NEW.system_id IS NOT NULL AND system_booked_from_today(NEW.system_id))
       OR (TG_OP = 'UPDATE' AND NEW.system_id IS DISTINCT FROM OLD.system_id
           AND ((OLD.system_id IS NOT NULL AND system_booked_from_today(OLD.system_id))
                OR (NEW.system_id IS NOT NULL AND system_booked_from_today(NEW.system_id)))) THEN
        RAISE EXCEPTION 'unit %: its system is booked to an experiment; a unit joins or leaves it after the booking',
            NEW.code USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION system_parent_booked() RETURNS trigger AS $$
BEGIN
    IF NEW.parent_id IS DISTINCT FROM OLD.parent_id AND (
        system_booked_from_today(NEW.id)
        OR (OLD.parent_id IS NOT NULL AND system_booked_from_today(OLD.parent_id))
        OR (NEW.parent_id IS NOT NULL AND system_booked_from_today(NEW.parent_id))
        OR EXISTS (WITH RECURSIVE down(id) AS (
                       SELECT NEW.id UNION SELECT s.id FROM systems s JOIN down ON s.parent_id = down.id)
                   SELECT 1 FROM down WHERE system_booked_from_today(down.id))) THEN
        RAISE EXCEPTION 'system %: it, a system above it or one below it is booked to an experiment', NEW.code
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

AFTER = """
CREATE OR REPLACE FUNCTION tank_system_booked() RETURNS trigger AS $$
BEGIN
    IF (TG_OP = 'INSERT' AND NEW.system_id IS NOT NULL AND system_booked_from_today(NEW.system_id))
       OR (TG_OP = 'UPDATE' AND NEW.system_id IS DISTINCT FROM OLD.system_id
           AND ((OLD.system_id IS NOT NULL AND system_booked_from_today(OLD.system_id))
                OR (NEW.system_id IS NOT NULL AND system_booked_from_today(NEW.system_id)))) THEN
        RAISE EXCEPTION 'unit %: its system is booked to an experiment; a unit joins or leaves it after the booking',
            NEW.code USING ERRCODE = 'check_violation', CONSTRAINT = 'trg_tanks_system_booked';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION system_parent_booked() RETURNS trigger AS $$
BEGIN
    IF NEW.parent_id IS DISTINCT FROM OLD.parent_id AND (
        system_booked_from_today(NEW.id)
        OR (OLD.parent_id IS NOT NULL AND system_booked_from_today(OLD.parent_id))
        OR (NEW.parent_id IS NOT NULL AND system_booked_from_today(NEW.parent_id))
        OR EXISTS (WITH RECURSIVE down(id) AS (
                       SELECT NEW.id UNION SELECT s.id FROM systems s JOIN down ON s.parent_id = down.id)
                   SELECT 1 FROM down WHERE system_booked_from_today(down.id))) THEN
        RAISE EXCEPTION 'system %: it, a system above it or one below it is booked to an experiment', NEW.code
            USING ERRCODE = 'check_violation', CONSTRAINT = 'trg_systems_parent_booked';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0010_booking_guard_on_the_sites_day'),
    ]

    operations = [
        migrations.RunSQL(AFTER, reverse_sql=BEFORE),
    ]
