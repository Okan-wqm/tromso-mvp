"""What the seal costs (plan step 12): what the person may not read is read once per request (their Reach, one
statement), and written into each sealed read when it is compiled (core.sealing.Sealed): nothing at all for a person
from whom nothing is hidden or, for a farm fact, who holds Oversee. A sealed model's read is one statement, and the
farm's pages never load the viewer (the query that reads a person's teams and shares), which only an experiment's own
pages and the read log ask for. (A figure read as the system, a withdrawal or a stock fold, counts every unit, so its
queries follow the farm's records, sealed or not: they are not the seal's cost.)"""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import audit, sealing
from core.models import AuditLog
from core.testing import reads
from farm import withdrawal_gate
from farm.models import FeedingRecord, StockMovement, Tank, WaterMeasurement

from .. import sealing as provider
from . import world
from .test_confidential import routes

PAGES = ('farm:production_units', 'farm:productionplan_list', 'monitoring:cards', 'monitoring:monitor',
         'sensors:binding_list', 'tasks:task_list')


class SealBudgetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def test_a_sealed_read_costs_no_query_of_its_own(self):
        """What the person may not read is read once (their Reach, one statement); every sealed read after it is one.
        (Their rights, which Oversee is read from, Django loads once a request for any page: loaded first here.)"""
        self.researcher.has_perm('experiments.oversee_experiment')
        with sealing.as_viewer(self.researcher):
            with CaptureQueriesContext(connection) as captured:
                for _read in range(3):
                    list(Tank.objects.values_list('pk', flat=True))
        self.assertEqual(len(captured), 1 + 3)

    def test_the_seal_is_built_only_for_a_read_that_needs_it(self):
        """The seal's condition (its parents' and children's managers, each with theirs) is built when a statement is
        compiled for a person from whom something is hidden, never when a manager is touched (core.sealing.HiddenRows):
        not for the system, not for the lead of the only sealed experiment."""
        with mock.patch.object(sealing, 'hidden', wraps=sealing.hidden) as built:
            list(Tank.objects.values_list('pk', flat=True))
            with sealing.as_viewer(self.lead):
                list(Tank.objects.values_list('pk', flat=True))
            self.assertEqual(built.call_count, 0)
            with sealing.as_viewer(self.researcher):
                list(Tank.objects.values_list('pk', flat=True))
            self.assertGreater(built.call_count, 0)

    def test_a_person_from_whom_nothing_is_hidden_reads_without_the_seal(self):
        """The lead reads X (its team): no work is hidden from them, so the seal adds nothing to their statement; an
        outsider's carries X's id written in, never the grant subqueries."""
        with sealing.as_viewer(self.lead):
            lead = str(Tank.objects.values_list('pk', flat=True).query)
        with sealing.as_viewer(self.researcher):
            outsider = str(Tank.objects.values_list('pk', flat=True).query)
        self.assertNotIn('experiment_cells', lead)
        self.assertNotIn('experiment_members', lead)
        self.assertIn('experiment_cells', outsider)
        self.assertIn(str(self.experiment.pk).replace('-', ''), outsider.replace('-', ''))
        self.assertNotIn('experiment_members', outsider)
        self.assertNotIn('experiment_shares', outsider)

    def test_an_overseer_reads_the_farm_facts_without_the_seal(self):
        keeper = world.person('keeper', 'farm.view_tank', 'experiments.oversee_experiment')
        with sealing.as_viewer(keeper):
            facts = str(Tank.objects.values_list('pk', flat=True).query)
            tanks = set(Tank.objects.values_list('pk', flat=True))
        self.assertNotIn('experiment_cells', facts)
        self.assertTrue({tank.pk for tank in self.sealed_tanks} <= tanks)

    def test_a_grant_made_or_ended_inside_one_request_narrows_the_next_read(self):
        """The Reach is kept for the request, and read again after a write that changes what the person reads: a share
        given (a save), a share ended (a queryset update), a team place (a bulk create, which sends no signal)."""
        from datetime import timedelta
        from django.utils import timezone
        from ..models import ExperimentShare, Member
        tank = self.sealed_tanks[0].pk
        with sealing.as_viewer(self.researcher):
            self.assertFalse(Tank.objects.filter(pk=tank).exists())
            share = ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='systems',
                                                   reason='Audit', valid_until=timezone.now() + timedelta(days=5))
            self.assertTrue(Tank.objects.filter(pk=tank).exists())
            ExperimentShare.objects.filter(pk=share.pk).update(revoked_at=timezone.now(), revoked_by=self.lead)
            self.assertFalse(Tank.objects.filter(pk=tank).exists())
            Member.objects.bulk_create([Member(experiment=self.experiment, user=self.researcher)])
            self.assertTrue(Tank.objects.filter(pk=tank).exists())

    def test_the_farms_pages_never_load_the_viewer(self):
        paths = {route.name: route.path(()) for route in routes() if route.name in PAGES}
        self.assertEqual(set(paths), set(PAGES))
        client = Client()
        client.force_login(self.researcher)
        with mock.patch.object(provider.Provider, 'load', wraps=provider.load) as load:
            for name, path in paths.items():
                with self.subTest(page=name):
                    self.assertEqual(client.get(path).status_code, 200)
        self.assertEqual(load.call_count, 0)


class ForgetTests(TestCase):
    """What a request has read of the person (their Reach) is read again after a grant is written, wherever it was
    written (landing review S1), and is never kept past a rollback of the block it was read in (S2)."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def sees(self):
        return Tank.objects.filter(pk=self.sealed_tanks[0].pk).exists()

    def test_a_grant_written_inside_a_system_read_is_seen_by_the_request_around_it(self):
        from ..models import Member
        with sealing.as_viewer(self.researcher):
            self.assertFalse(self.sees())
            with sealing.system('a test: a grant written while reading as the system'):
                Member.objects.create(experiment=self.experiment, user=self.researcher)
            self.assertTrue(self.sees())

    def test_a_grant_rolled_back_is_not_kept(self):
        from django.db import transaction
        from ..models import Member
        with sealing.as_viewer(self.researcher):
            self.assertFalse(self.sees())
            try:
                with transaction.atomic():
                    Member.objects.create(experiment=self.experiment, user=self.researcher)
                    self.assertTrue(self.sees())
                    raise RuntimeError('the save fails after the grant')
            except RuntimeError:
                pass
            self.assertFalse(self.sees())


class OldRecordsTests(TestCase):
    """The seal asks of the rows a read finds (the ten-year speed work, cause 3): records of years ago, in the sealed trial's
    tank and beside it, add no row to what the database reads for an outsider's look at the newest ones. Rows, never time.
    Before, the hidden rows of the whole table were listed for each read: with ten years of samples and entries, over a
    minute."""
    ADDED = 200

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def add_old_samples(self, days_ago=60):
        """ADDED samples at each of the two tanks, a day apart, from `days_ago` back, and the entries of their making."""
        now = timezone.now()
        for point in (self.sample.point, world.point_of(self.open_tank)):
            with withdrawal_gate.opened('test fixture: samples of years ago written straight in the database'):
                samples = WaterMeasurement.objects.bulk_create(
                    WaterMeasurement(point=point, measured_at=now - timedelta(days=days_ago + n), source='manual',
                                     temperature_c=12)
                    for n in range(self.ADDED))
            with mock.patch('django.utils.timezone.now', return_value=now - timedelta(days=days_ago)):
                AuditLog.objects.bulk_create(
                    AuditLog(user_name='boss', action='create', entity_type=audit.entity_type_of(sample),
                             entity_id=str(sample.pk), entity_label='Old sample') for sample in samples)
        with connection.cursor() as cursor:
            cursor.execute('ANALYZE water_measurements, audit_log')

    def look(self, read):
        """(the keys the outsider reads, the rows the database read of the samples (their chunks) and of the log)."""
        with sealing.as_viewer(self.researcher), reads() as found:
            keys = list(read().values_list('pk', flat=True))
        chunks = sum(count for table, count in found.reads().items() if table.split('.')[-1].startswith('_hyper_'))
        return keys, chunks, found.read('audit_log')

    def assert_no_more_rows(self, read):
        self.add_old_samples()
        self.look(read)                     # the planner's first look at fresh indexes reads rows of its own
        first, samples, entries = self.look(read)
        self.assertTrue(first)
        self.add_old_samples(60 + self.ADDED)
        self.look(read)
        then, more_samples, more_entries = self.look(read)
        self.assertEqual(then, first)
        self.assertLess(more_samples, samples + self.ADDED / 4)
        self.assertLess(more_entries, entries + self.ADDED / 4)

    def test_the_newest_samples(self):
        since = timezone.now() - timedelta(days=30)
        self.assert_no_more_rows(lambda: WaterMeasurement.objects.filter(measured_at__gte=since).order_by('-measured_at'))

    def test_the_newest_entries_of_the_activity_log(self):
        self.assert_no_more_rows(lambda: audit.readable(self.researcher)[:5])

    def test_a_row_is_judged_by_its_own_columns_and_its_table_not_read_again(self):
        """Joined to its table once more, the database chose to judge the whole table again for each batch of a list."""
        for model in (WaterMeasurement, FeedingRecord, StockMovement, Tank):
            with self.subTest(model=model._meta.label), sealing.as_viewer(self.researcher):
                sql = str(sealing.narrow(sealing.unsealed(model)).values('pk').query)
                self.assertIn('experiment_cells', sql)
                self.assertEqual(sql.count(f'FROM "{model._meta.db_table}"'), 1)


class LogPageTests(TestCase):
    """The activity log's page counts the entries its reader may read and names their people and record types: many entries
    about the sealed trial, by a person and of a type no other entry has, change nothing an outsider reads."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        for person in (cls.researcher, cls.lead):
            person.user_permissions.add(Permission.objects.get(codename='view_auditlog'))

    def page(self, person):
        client = Client()
        client.force_login(person)
        return client.get(reverse('core:activity_log')).context

    def test_neither_the_count_nor_the_lists_say_that_entries_are_hidden(self):
        kind = audit.entity_type_of(self.sample)
        with sealing.as_viewer(self.researcher):
            shown = audit.readable(self.researcher).count()
            self.assertFalse(audit.readable(self.researcher).filter(entity_type=kind).exists(), 'no other entry has the type')
        with mock.patch('core.views.CountedPages.MOST', shown):
            before = self.page(self.researcher)
            AuditLog.objects.bulk_create(AuditLog(user_name='only.hidden', action='create', entity_type=kind, entity_label='XQZ',
                                                  entity_id=str(self.sample.pk)) for _ in range(shown + 60))
            after, lead = self.page(self.researcher), self.page(self.lead)
            self.assertEqual((after['page'].paginator.count, after['page'].paginator.more), (shown, False))
            self.assertTrue(lead['page'].paginator.more)
        for name in ('users', 'types'):
            self.assertEqual(list(after[name]), list(before[name]))
        self.assertIn('only.hidden', lead['users'])
        self.assertIn(kind, [name for name, _label in lead['types']])
