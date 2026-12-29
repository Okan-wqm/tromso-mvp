"""Migrations hr/0015 to 0017 (the limits of a working day, the working time groups, extra leave) through the migration
executor on a database that already holds rows: a farm's own scheduling settings, people, a leave request and an attendance.
Every row stays as it was, the settings get the starting values beside the farm's own, nobody is put in a group, and going
back and forward again leaves the same."""
from datetime import date, datetime, time, timezone

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.testing import MigrationTestCase

BEFORE = [('hr', '0014_scheduling_settings_kept')]
AFTER = [('hr', '0017_leave_allowances')]
STARTING = {'max_day_minutes': 540, 'min_weekly_rest_minutes': 2100, 'break_after_minutes': 330, 'long_day_minutes': 480,
            'long_break_minutes': 30, 'holiday_eve_from': time(18)}


class WorkingTimeMigrationTests(MigrationTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        # every app back to its leaf, registered before the first step (farm/tests/test_migration_fast_maximum.py)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        self.old = self.migrate(BEFORE)

    def rows(self, apps, *names):
        """{model: {id: every column}} of the models' rows."""
        return {name: {row['id']: row for row in apps.get_model('hr', name).objects.values()} for name in names}

    def test_a_farms_rows_stay_as_they_are_and_nobody_is_put_in_a_group(self):
        get = lambda name: self.old.get_model('hr', name)
        # what a farm has set itself, at the edges its old limits allowed
        self.assertEqual(get('SchedulingSettings').objects.update(
            standard_week_minutes=10080, min_rest_minutes=1440, max_consecutive_days=14, rest_rule='block', version=7), 1)
        people = [get('Employee').objects.create(employee_number=f'E-{n}', first_name='Test', last_name=f'Person {n}',
                                                 joined_on=date(2026, 1, 1), left_on=left)
                  for n, left in ((1, None), (2, date(2026, 6, 30)))]
        kind = get('LeaveType').objects.create(name='Annual', code='AN', annual_days=25)
        get('LeaveRequest').objects.create(employee=people[0], leave_type=kind, first_day=date(2026, 3, 2), last_day=date(2026, 3, 6))
        get('AttendanceRecord').objects.create(employee=people[0], clock_in=datetime(2026, 3, 9, 5, tzinfo=timezone.utc),
                                               clock_out=datetime(2026, 3, 9, 19, tzinfo=timezone.utc), via='self')
        names = ('SchedulingSettings', 'Employee', 'LeaveType', 'LeaveRequest', 'AttendanceRecord')
        before = self.rows(self.old, *names)

        new = self.migrate(AFTER)
        after = self.rows(new, *names)
        [settings] = after['SchedulingSettings'].values()
        self.assertEqual({name: settings.pop(name) for name in STARTING}, STARTING)
        self.assertEqual({person.pop('working_time_group_id') for person in after['Employee'].values()}, {None})
        self.assertEqual(after, before)                                   # the version of each row too
        self.assertEqual(sorted(new.get_model('hr', 'WorkingTimeGroup').objects.values_list('code', 'week_minutes', 'status')),
                         [('AVERAGED', 2400, 'inactive'), ('SHIFT36', 2160, 'active'), ('SHIFT38', 2280, 'active')])
        self.assertFalse(new.get_model('hr', 'LeaveAllowance').objects.exists())

        self.assertEqual(self.rows(self.migrate(BEFORE), *names), before)
        again = self.migrate(AFTER)
        self.assertEqual(again.get_model('hr', 'WorkingTimeGroup').objects.count(), 3)
        self.assertEqual(self.rows(again, 'LeaveRequest', 'AttendanceRecord'),
                         {name: before[name] for name in ('LeaveRequest', 'AttendanceRecord')})
