"""Every data step of a migration (a RunPython) is run on rows by a test (the class rule of the 2026-12-13 migration
incident: inventory 0003 passed every test database, which starts empty, and stopped on the development database's
rows). Each migration with a RunPython is either named here with the test that runs it through the migration executor on
a database holding rows (EXECUTED), or it is one of those landed before the rule (BEFORE_THE_RULE), with what its data
step does.

Why those need no new test: a farm is installed from an empty database (docs/ops/install.md, the release's migrate), so a
migration landed before go-live never runs on a farm's rows; each was applied on the development database's rows by the
landing's checked migrate, and CI's populated upgrade rehearsal (scripts/upgrade_rehearsal.sh, the `upgrade` job) runs
every migration from now on on the test world's rows. A new migration with a RunPython is refused here until it names
its executor test."""
import importlib
from pathlib import Path

from django.conf import settings
from django.db import migrations
from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase

from core.testing import MigrationTestCase

# (app, migration): the test module that runs it through the migration executor on a database holding rows.
EXECUTED = {
    ('core', '0032_one_name_one_account'): 'core/tests_migration_one_name.py',
    ('farm', '0019_water_points'): 'farm/tests/test_migration_points.py',
    ('farm', '0021_medicine_withdrawals'): 'farm/tests/test_migration_withdrawals.py',
    ('farm', '0022_purging_degree_days'): 'farm/tests/test_migration_purging.py',
    ('farm', '0028_site_timezone_required'): 'farm/tests/test_migration_site_zone.py',
    ('farm', '0032_site_altitude_range'): 'farm/tests/test_migration_altitude.py',
    ('farm', '0034_species_max_weight_ratio'): 'farm/tests/test_species_size_limit.py',
    ('farm', '0039_fasting_acknowledgement_feeding'): 'farm/tests/test_migration_feeding_acknowledgement.py',
    ('farm', '0054_weight_source_and_step_rules'): 'farm/tests/test_migration_production_plan.py',
    ('farm', '0056_row_versions'): 'farm/tests/test_migration_row_versions.py',
    ('farm', '0063_feeding_entered_again'): 'inventory/tests/test_migration_place.py',
    ('farm', '0064_plan_time_fast_maximum'): 'farm/tests/test_migration_fast_maximum.py',
    ('farm', '0084_names_whatever_their_case'): 'farm/tests/test_migration_names.py',
    ('farm', '0085_bim_guide_of_2022'): 'farm/tests/test_migration_bim_year.py',
    ('farm', '0087_lice_rules'): 'farm/tests/test_migration_lice_rules.py',
    ('farm', '0089_health_control_rules'): 'farm/tests/test_migration_health_controls.py',
    ('farm', '0093_water_sample_days'): 'farm/tests/test_migration_sample_days.py',
    ('farm', '0094_water_ask_change'): 'farm/tests/test_migration_ask_change.py',
    ('farm', '0107_mortality_limits'): 'farm/tests/test_migration_mortality_limits.py',
    ('farm', '0115_water_ask_below'): 'farm/tests/test_migration_ask_below.py',
    ('farm', '0066_withdrawal_words_sealed'): 'farm/tests/test_migration_withdrawal_words.py',
    ('experiments', '0016_copied_words_sealed'): 'experiments/tests/test_migration_copied_words.py',
    ('reports', '0015_loss_categories'): 'reports/tests/test_migration_losses.py',
    ('reports', '0017_form_on_the_authoritys_site'): 'reports/tests/test_migration_own_form.py',
    ('hr', '0016_working_time_groups'): 'hr/tests/test_migration_working_time.py',
    ('reports', '0019_category_names_whatever_their_case'): 'reports/tests/test_migration_category_names.py',
    ('hr', '0020_numbers_and_names_whatever_their_case'): 'hr/tests/test_migration_names.py',
    ('inventory', '0004_place_existing'): 'inventory/tests/test_migration_place.py',
    ('alarms', '0007_subjects_by_unit'): 'alarms/tests/test_migration_subjects.py',
    ('alarms', '0023_alarm_place'): 'alarms/tests/test_migration_place.py',
    ('alarms', '0031_tell_again'): 'alarms/tests/test_migration_tell_again.py',
    ('alarms', '0033_empty_shift_ahead'): 'alarms/tests/test_migration_empty_shift.py',
    ('alarms', '0036_one_rule_of_each'): 'alarms/tests/test_migration_one_rule.py',
    ('sensors', '0008_alarm_acknowledgements_moved'): 'alarms/tests/test_migration.py',
    ('sensors', '0024_broker_user_once'): 'sensors/tests/test_broker_user_once.py',
    ('sensors', '0027_one_gateway_one_topic'): 'sensors/tests/test_topics_apart.py',
    ('tasks', '0004_touched_at'): 'tasks/tests/test_migration_touched.py',
}

# Landed before the rule (main 0b4e4811), each with what its data step does; never run on a farm's rows (see above).
BEFORE_THE_RULE = {
    ('alarms', '0002_reference_data'): 'seeds the alarm severity rules (the owner\'s defaults)',
    ('alarms', '0004_system_alarms'): 'refuses going back once a system alarm exists (no write forward)',
    ('alarms', '0008_severity_bounds'): 'brings rule values outside the new bounds to the nearest bound, logged',
    ('alarms', '0009_clearance_causes'): 'sets the clearance cause of events carried in by sensors 0008',
    ('alarms', '0010_device_clock'): 'seeds each severity\'s device clock limit',
    ('alarms', '0016_outbox_retry'): 'seeds the outbox\'s retry intervals per severity',
    ('alarms', '0017_snooze'): 'seeds the longest snooze per severity',
    ('alarms', '0018_floods'): 'seeds the flood thresholds per severity',
    ('alarms', '0019_outbox_queue'): 'fills the outbox queue with the notifications not yet sent',
    ('alarms', '0021_follow_up'): 'seeds the follow-up wait per severity',
    ('alarms', '0022_water_limit_without_point'): 'no forward write (going back refuses an alarm without a point)',
    ('alarms', '0028_oxygen_unevaluated_subjects'): 'merges the oxygen "cannot be evaluated" subjects into one',
    ('core', '0009_platform_settings'): 'makes the one platform settings row',
    ('core', '0011_private_log_values'): 'makes the activity log\'s personal values private',
    ('experiments', '0003_entry_keys'): 'copies the copy forms\' keys into core\'s entry keys',
    ('experiments', '0005_oversee_defaults'): 'gives Oversee to the roles that care for the fish',
    ('farm', '0004_production_departments'): 'turns the department kind "administration" into "other"',
    ('farm', '0007_equipment_types'): 'syncs the equipment type catalogue',
    ('farm', '0017_handling_rules'): 'seeds the starting handling rules',
    ('farm', '0023_reports_fields'): 'moves organisation numbers and provenances into their new columns',
    ('farm', '0031_entry_keys'): 'copies the stock, feeding, health and water forms\' keys into core\'s entry keys',
    ('farm', '0037_water_freshness'): 'seeds the water freshness rows',
    ('farm', '0038_cleaner_fish_no_size_check'): 'empties the size limit of cleaner-fish species still at the default',
    ('farm', '0042_water_freshness_ionic_inputs'): 'seeds two water freshness rows',
    ('farm', '0044_phosphate'): 'seeds the phosphate\'s water freshness row',
    ('hr', '0003_scheduling'): 'makes the scheduling settings row',
    ('hr', '0009_entry_keys'): 'copies attendance and leave forms\' keys into core\'s entry keys',
    ('hr', '0010_restore_preset_rights'): 'sets the two production presets\' rights back to their lists',
    ('hr', '0012_production_manager_rights'): 'adds three rights to the Production manager preset',
    ('inventory', '0002_entry_keys'): 'copies the store forms\' keys into core\'s entry keys',
    ('monitoring', '0002_card_templates'): 'makes the built-in card templates and the global rule',
    ('monitoring', '0004_backfill_modes'): 'maps boards\' and rows\' modes onto the built-in templates',
    ('monitoring', '0005_small_template'): 'makes the built-in template Small',
    ('monitoring', '0006_big_template'): 'makes the built-in template Big',
    ('monitoring', '0007_ph_window_scales'): 'seeds the pH window scale per water type',
    ('reports', '0005_notified_moved_into_notices'): 'turns events\' notified times into filed notices',
    ('reports', '0009_open_questions_listed'): 'lists the open questions',
    ('sensors', '0015_default_no_data_rules'): 'seeds the default no-data rules',
    ('tasks', '0002_entry_keys'): 'copies the task forms\' keys into core\'s entry keys',
}


def data_steps():
    """{(app, migration)} of every migration of the project's apps with a RunPython among its operations."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    root = Path(settings.BASE_DIR).resolve()
    found = set()
    for key, migration in loader.disk_migrations.items():
        module = Path(__import__(migration.__module__, fromlist=['x']).__file__).resolve()
        if root not in module.parents or 'site-packages' in module.parts:
            continue
        if any(isinstance(step, migrations.RunPython) for step in migration.operations):
            found.add(key)
    return found


class MigrationExecutorTests(SimpleTestCase):
    def test_every_data_step_is_run_on_rows_by_a_test_or_landed_before_the_rule(self):
        found = data_steps()
        self.assertGreaterEqual(len(found), 50)
        unnamed = sorted(found - EXECUTED.keys() - BEFORE_THE_RULE.keys())
        self.assertEqual(unnamed, [], 'a migration with a RunPython names its executor test in EXECUTED (a '
                                      'MigrationTestCase that migrates a database holding rows through it)')
        self.assertEqual(sorted((EXECUTED.keys() | BEFORE_THE_RULE.keys()) - found), [], 'a name here is no data step')
        self.assertFalse(EXECUTED.keys() & BEFORE_THE_RULE.keys())

    def test_each_named_test_runs_the_migration_executor_on_that_app(self):
        root = Path(settings.BASE_DIR)
        for (app, name), path in EXECUTED.items():
            with self.subTest(migration=f'{app} {name}'):
                text = (root / path).read_text(encoding='utf-8')
                self.assertIn('MigrationExecutor', text)
                self.assertIn(f"'{app}'", text)
                # a class that migrates a database holding rows, on the base every such test stands on (the class, not a
                # word in the file: main's move onto MigrationTestCase left no 'TransactionTestCase' to find; REVIEW-1
                # of core-fixes-6a, CI M1)
                module = importlib.import_module(path.removesuffix('.py').replace('/', '.'))
                self.assertTrue([member for member in vars(module).values() if isinstance(member, type)
                                 and issubclass(member, MigrationTestCase) and member is not MigrationTestCase], path)
