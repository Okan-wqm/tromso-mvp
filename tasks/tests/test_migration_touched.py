"""tasks 0004 runs on rows (audit of 26.12.2026, COM-1): which tasks a person touched is read from their version and their
entries in the activity log, a delete and a restore being no touch. No task goes, moves or changes its version."""
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core import softdelete
from core.models import AuditLog
from core.testing import MigrationTestCase, NoMidnightInside, restore_schema
from farm.models import ProductionDepartment, Site
from farm.stock.dates import site_today
from farm.tests.test_stock import make_unit

from .. import services
from ..models import Task, TaskSeries
from . import SUPERVISOR, person


def migrate(name):
    MigrationExecutor(connection).migrate([('tasks', name)])


class TouchedMigrationTests(NoMidnightInside, MigrationTestCase):
    def away_and_back(self, record, user):
        with transaction.atomic():
            softdelete.execute(softdelete.plan_delete(type(record).objects.get(pk=record.pk)), user)
        with transaction.atomic():
            softdelete.restore(type(record).all_objects.get(pk=record.pk), user)

    def test_each_task_gets_what_its_version_and_its_log_say(self):
        boss = person('boss', *SUPERVISOR)
        site = Site.objects.create(name='Bergen', code='BG', timezone='Europe/Oslo')
        unit = make_unit('T-01', ProductionDepartment.objects.create(site=site, name='Hall A', code='HA'))
        series = TaskSeries(title='Oxygen round', frequency='daily', starts_on=site_today(site))
        series.set_place(unit)
        series.save()
        services.materialise(series)
        planned, reopened, noted, deleted, unlogged = Task.objects.filter(series=series).order_by('occurrence_date')[:5]
        services.cancel(boss, reopened, 'the pump was off')
        services.reopen(boss, reopened)
        services.add_note(boss, noted, 'Two dead fish')                        # asked on its own, no touch
        self.away_and_back(deleted, boss)                                      # by hand
        for record in (series, unit):                                          # every open one untouched goes along, twice
            self.away_and_back(record, boss)
        Task.objects.filter(pk=unlogged.pk).update(version=9)                  # a change the log says nothing of
        before = list(Task.all_objects.order_by('pk').values_list('pk', 'version', 'updated_at', 'due_date', 'is_deleted'))
        self.assertEqual({version for _pk, version, *_rest in before}, {1, 3, 5, 7, 9})
        first = AuditLog.objects.filter(entity_id=str(reopened.pk), action='update').order_by('created_at').first()

        migrate('0003_note_kind')
        migrate('0004_touched_at')

        self.assertEqual(list(Task.all_objects.order_by('pk').values_list('pk', 'version', 'updated_at', 'due_date',
                                                                          'is_deleted')), before)
        restore_schema()                                                       # today's models read the rest: every column there
        unlogged.refresh_from_db()
        self.assertEqual(dict(Task.all_objects.filter(touched_at__isnull=False).values_list('pk', 'touched_at')),
                         {reopened.pk: first.created_at, unlogged.pk: unlogged.updated_at})
        self.assertEqual({task.pk for task in Task.planned(Task.objects.filter(series=series))},
                         set(Task.objects.filter(series=series).values_list('pk', flat=True))
                         - {reopened.pk, noted.pk, unlogged.pk})
