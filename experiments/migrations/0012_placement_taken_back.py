"""A placement of a running experiment may be taken back before its first day (EXP-V3): an experiment started ahead of its day 0
could not let another tank take a tank's place, for a placement could only be shortened and never to nothing. The row is
kept, marked as deleted with its reason (it is out of the seal's cells and of the exclusion constraints from then on: both
read the live rows); only while its first day is ahead on the site's clock, so nothing can have happened in it. The same for
the whole-system booking such tanks held (services._end_bookings). Every other rule of 0002 is unchanged, and so is every
row."""
from django.db import migrations

USER_COLUMNS = "'created_by_id' - 'updated_by_id' - 'deleted_by_id'"

BEFORE = f"""
CREATE OR REPLACE FUNCTION experiment_placement_frozen() RETURNS trigger AS $$
DECLARE
    owner experiments;
    was experiments;
BEGIN
    IF TG_OP = 'UPDATE'
       AND (to_jsonb(NEW) - {USER_COLUMNS}) IS NOT DISTINCT FROM (to_jsonb(OLD) - {USER_COLUMNS}) THEN
        RETURN NEW;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        SELECT * INTO owner FROM owning_experiment('replicate', NEW.replicate_id);
        IF owner.is_template THEN
            RAISE EXCEPTION 'experiment % is a template: it has no tanks', owner.code
                USING ERRCODE = 'check_violation';
        END IF;
        IF owner.status = 'closed' THEN
            RAISE EXCEPTION 'experiment % is closed: its placements cannot change', owner.code
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF TG_OP = 'INSERT' THEN
        RETURN NEW;                                   -- a draft's, or a running experiment's replacement
    END IF;
    SELECT * INTO was FROM owning_experiment('replicate', OLD.replicate_id);
    IF was.status = 'draft' THEN
        IF TG_OP = 'UPDATE' AND owner.status <> 'draft' THEN
            RAISE EXCEPTION 'a placement of a draft cannot be moved into experiment %, which has started', owner.code
                USING ERRCODE = 'check_violation';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a placement of experiment % is never deleted: shorten it', was.code
            USING ERRCODE = 'check_violation';
    END IF;
    IF was.status = 'closed' THEN
        RAISE EXCEPTION 'experiment % is closed: its placements cannot change', was.code
            USING ERRCODE = 'check_violation';
    END IF;
    IF (to_jsonb(NEW) - 'until_on' - 'left_reason' - 'version' - 'updated_at' - {USER_COLUMNS})
       IS DISTINCT FROM (to_jsonb(OLD) - 'until_on' - 'left_reason' - 'version' - 'updated_at' - {USER_COLUMNS})
       OR NEW.until_on > OLD.until_on THEN
        RAISE EXCEPTION 'a placement of experiment % can only be shortened, with its reason', was.code
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

AFTER = f"""
CREATE OR REPLACE FUNCTION experiment_placement_frozen() RETURNS trigger AS $$
DECLARE
    owner experiments;
    was experiments;
BEGIN
    IF TG_OP = 'UPDATE'
       AND (to_jsonb(NEW) - {USER_COLUMNS}) IS NOT DISTINCT FROM (to_jsonb(OLD) - {USER_COLUMNS}) THEN
        RETURN NEW;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        SELECT * INTO owner FROM owning_experiment('replicate', NEW.replicate_id);
        IF owner.is_template THEN
            RAISE EXCEPTION 'experiment % is a template: it has no tanks', owner.code
                USING ERRCODE = 'check_violation';
        END IF;
        IF owner.status = 'closed' THEN
            RAISE EXCEPTION 'experiment % is closed: its placements cannot change', owner.code
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF TG_OP = 'INSERT' THEN
        RETURN NEW;                                   -- a draft's, or a running experiment's replacement
    END IF;
    SELECT * INTO was FROM owning_experiment('replicate', OLD.replicate_id);
    IF was.status = 'draft' THEN
        IF TG_OP = 'UPDATE' AND owner.status <> 'draft' THEN
            RAISE EXCEPTION 'a placement of a draft cannot be moved into experiment %, which has started', owner.code
                USING ERRCODE = 'check_violation';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a placement of experiment % is never deleted: shorten it', was.code
            USING ERRCODE = 'check_violation';
    END IF;
    IF was.status = 'closed' THEN
        RAISE EXCEPTION 'experiment % is closed: its placements cannot change', was.code
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.is_deleted AND NOT OLD.is_deleted AND OLD.from_on > (
            SELECT (statement_timestamp() AT TIME ZONE st.timezone)::date FROM sites st WHERE st.id = was.site_id)
       AND (to_jsonb(NEW) - 'is_deleted' - 'deleted_at' - 'left_reason' - 'version' - 'updated_at' - {USER_COLUMNS})
       IS NOT DISTINCT FROM
       (to_jsonb(OLD) - 'is_deleted' - 'deleted_at' - 'left_reason' - 'version' - 'updated_at' - {USER_COLUMNS}) THEN
        RETURN NEW;                                   -- taken back before its first day: nothing happened in it
    END IF;
    IF (to_jsonb(NEW) - 'until_on' - 'left_reason' - 'version' - 'updated_at' - {USER_COLUMNS})
       IS DISTINCT FROM (to_jsonb(OLD) - 'until_on' - 'left_reason' - 'version' - 'updated_at' - {USER_COLUMNS})
       OR NEW.until_on > OLD.until_on THEN
        RAISE EXCEPTION 'a placement of experiment % can only be shortened, with its reason', was.code
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0011_booking_refusals_named'),
    ]

    operations = [
        migrations.RunSQL(AFTER, reverse_sql=BEFORE),
    ]
