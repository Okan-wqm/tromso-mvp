"""The change token of a person from whom confidential work is hidden (core.audit.revision, monitoring's change_token):
it costs what it cost before confidentiality, whatever the number of experiments or of people, and it never reads the
seal (the works each activity-log entry was stamped with when it was written stand in for it); a change to a record of
work hidden from the person never moves it, and a grant, a share's end or an audience change that opens or closes
work to them does, even with no entry written."""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import audit, sealing
from core.codes import next_code
from core.models import AuditLog
from core.testing import database_now, rewriting
from farm.feeding import read as feeding_read
from farm.models import Batch, StockMovement, Tank
from farm.tests.helpers import point_of, stock_fish
from farm.tests.test_stock import make_unit
from farm.water import services as water_services
from monitoring import read
from tasks.models import Task, TaskNote

from ..models import Experiment, ExperimentGroup, ExperimentShare, Member, Replicate, ReplicateUnit
from . import world

CARDS = 'monitoring:cards'


def add_sealed(cls, number, tank=None):
    """One more sealed experiment, led by the lead, on a tank of its own (`tank`, or a new one) with fish in it."""
    tank = tank or make_unit(f'EXTRA-{number}', cls.hall)
    began = cls.today - timedelta(days=world.BEGAN)
    experiment = Experiment.objects.create(code=next_code(Experiment, f'E-{cls.today.year}-'), name=f'Extra {number}',
                                           site=cls.site, species=cls.salmon, duration_days=world.DURATION,
                                           starts_on=began, hypothesis='h', primary_endpoint='bfcr', notes='n')
    group = ExperimentGroup.objects.create(experiment=experiment, name=f'G{number}')
    replicate = Replicate.objects.create(group=group, number=1)
    ReplicateUnit.objects.create(replicate=replicate, unit=tank, from_on=began,
                                 until_on=began + timedelta(days=world.DURATION))
    Experiment.objects.filter(pk=experiment.pk).update(status='running', allocation_method='manual', allocation_note='by hand')
    Member.objects.create(experiment=experiment, user=cls.lead, role='lead')
    stock_fish(cls.boss, tank, 300, '40', days_ago=world.BEGAN - 1, species=cls.salmon)
    return experiment


class TokenCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        cls.keeper = world.person('keeper', *world.area_perms(exclude_apps=('reports',)),
                                  'experiments.oversee_experiment')

    def token(self, user):
        """The token a person's screen would poll with (the grid of every unit), read as them."""
        with sealing.as_viewer(user), mock.patch.object(read, 'TOKEN_BUCKET', 10 ** 9):
            return read.change_token(user, '')

    def hidden_write(self):
        """A water sample on X's tank, written through the service as anyone writes one (logged; by the platform admin,
        who holds the right to record water)."""
        water_services.record(self.boss, point=self.sealed_point, measured_at=timezone.now() - timedelta(minutes=5),
                              source='manual', values={'ph': Decimal('7.0')})

    def poll(self, user, *more):
        """The queries of the grid's first fill and of its unchanged poll for `user`."""
        self.client.force_login(user)
        with mock.patch.object(read, 'TOKEN_BUCKET', 10 ** 9):
            self.client.get(reverse(CARDS))                                             # warm what loads once
            with CaptureQueriesContext(connection) as fill:
                first = self.client.get(reverse(CARDS))
            with CaptureQueriesContext(connection) as unchanged:
                second = self.client.get(first['X-Poll-Next'])
        self.assertEqual((first.status_code, second.status_code), (200, 204))
        return list(fill), list(unchanged)


class CostTests(TokenCase):
    def test_the_poll_costs_the_same_whatever_the_experiments_and_the_people(self):
        people = {'outsider': self.researcher, 'lead': self.lead, 'overseer': self.keeper, 'admin': self.boss}
        before = {name: [len(each) for each in self.poll(user)] for name, user in people.items()}
        for number in range(3):
            add_sealed(type(self), number)
        after = {name: [len(each) for each in self.poll(user)] for name, user in people.items()}
        self.assertEqual(after, before)
        # Against the token as it was before confidentiality (it reads nothing of the person): at most one query more,
        # what the person reads (one statement). The fill's seal reads the same statement (core.sealing._reach), so
        # there the token costs nothing of its own when the page reads a sealed record; the unchanged poll reads it
        # for the token alone. The stock's estimate is set aside here: for a person from whom work is hidden it is a
        # walk of its own, computed as the system (H1 of REVIEW-1 of core-fixes-5), the same whatever the experiments
        # (above), the stock's figure and not the token's.
        own_walk = mock.patch.object(feeding_read, 'with_estimates', side_effect=lambda stock, *args, **kwargs: stock)
        with own_walk:
            after = {name: [len(each) for each in self.poll(user)] for name, user in people.items()}
        with own_walk, mock.patch.object(sealing, 'reach', return_value=sealing.SEES_ALL):
            plain = {name: [len(each) for each in self.poll(user)] for name, user in people.items()}
        # The fill also asks, for a person from whom work is hidden, which batches are in the units now and which of them are
        # hidden (farm.stock.read.withheld, EXP-17: a tank a trial left with its fish in it read as empty): one statement,
        # however many experiments and tanks (above), and none on the unchanged poll; the batches there now the page has
        # read already, once for all who ask (farm.stock.read.read_once).
        # And the weight of the fish is the stock's, the same whoever looks, while the ration said at it is the person's
        # (farm.feeding.read.project, FED-LATE-1): for a person from whom work is hidden the walk reads two policies, every
        # row and those they may read. The assignments, the species of the batches, the fasts and where the water is read and
        # what was measured there (nine statements) are each a question of the seal: a place, a sample and a sensor's channel
        # are hidden each by a rule of its own, so they are asked for both. Then which days and which batches of the walk are
        # hidden; and the walk itself, read as stored, asks that of no batch (two statements fewer). What is hidden from
        # nobody is not read twice (the protocols' tables), nor are the feedings.
        walk = 3 + 9 + 2 - 2
        asks = {}
        for name, user in people.items():
            with sealing.as_viewer(user):
                reach = sealing.reach()
                asks[name] = (1 + (0 if reach.oversee else walk)) if any(reach.hidden.values()) else 0
        self.assertEqual((asks['outsider'], asks['lead']), (1 + walk, 0))
        for name, (fill, unchanged) in plain.items():
            with self.subTest(person=name):
                self.assertIn(after[name][0] - asks[name], (fill, fill + 1))
                self.assertEqual(after[name][1], unchanged + 1)

    def test_the_token_never_reads_the_seal(self):
        for user in (self.researcher, self.lead, self.keeper, self.boss):
            with self.subTest(user=user.username):
                _fill, unchanged = self.poll(user)
                for query in unchanged:
                    self.assertNotIn('experiment_cells', query['sql'])
                    if '"audit_log"' in query['sql']:
                        # the log is read plainly: no subquery of any seal, as before confidentiality
                        self.assertEqual(query['sql'].count('SELECT'), 1, query['sql'][:300])

    def test_a_system_read_compiles_to_plain_sql(self):
        with sealing.system('test: the plain statement'):
            for model in (Tank, StockMovement, Batch, Task, TaskNote, Experiment):
                with self.subTest(model=model.__name__):
                    text = str(model.objects.all().query)
                    self.assertNotIn('experiment_cells', text)
                    self.assertNotIn('EXISTS', text)
                    self.assertNotIn('experiment_members', text)


class MovesTests(TokenCase):
    def test_a_hidden_write_does_not_move_the_token_of_who_may_not_see_it(self):
        before = {user.username: self.token(user) for user in (self.researcher, self.staff, self.lead, self.keeper,
                                                                self.boss)}
        self.hidden_write()
        after = {user.username: self.token(user) for user in (self.researcher, self.staff, self.lead, self.keeper,
                                                               self.boss)}
        self.assertEqual(after['researcher'], before['researcher'])
        self.assertEqual(after['staff'], before['staff'])
        for name in ('lead', 'keeper', 'root'):                     # the team, Oversee (a farm fact), the admin (sealed)
            self.assertNotEqual(after[name], before[name], name)

    def test_the_poll_of_who_may_not_see_it_stays_204(self):
        self.client.force_login(self.researcher)
        with mock.patch.object(read, 'TOKEN_BUCKET', 10 ** 9):
            following = self.client.get(reverse(CARDS))['X-Poll-Next']
            self.hidden_write()
            self.assertEqual(self.client.get(following).status_code, 204)
            self.client.force_login(self.lead)
            following = self.client.get(reverse(CARDS))['X-Poll-Next']
            water_services.record(self.boss, point=self.sealed_point, measured_at=timezone.now() - timedelta(minutes=4),
                                  source='manual', values={'ph': Decimal('7.1')})
            self.assertEqual(self.client.get(following).status_code, 200)

    def test_a_grant_moves_the_grantees_token_and_no_one_elses(self):
        before = (self.token(self.researcher), self.token(self.staff))
        ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='water',
                                       valid_until=timezone.now() + timedelta(days=30), reason='test')
        self.assertNotEqual(self.token(self.researcher), before[0])
        self.assertEqual(self.token(self.staff), before[1])

    def test_a_shares_end_moves_the_token_with_no_entry_written(self):
        share = ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='water',
                                               valid_until=timezone.now() + timedelta(days=30), reason='test')
        granted = self.token(self.researcher)
        rows = AuditLog.objects.count()
        ended = database_now()                   # the window is judged on the database's clock (sealing.live)
        with rewriting(ExperimentShare):
            ExperimentShare.objects.filter(pk=share.pk).update(valid_from=ended - timedelta(days=2),
                                                                valid_until=ended - timedelta(seconds=1))
        self.assertEqual(AuditLog.objects.count(), rows)
        self.assertNotEqual(self.token(self.researcher), granted)

    def test_an_audience_change_moves_the_token_of_whom_it_opens_or_closes_to(self):
        before = {user.username: self.token(user) for user in (self.researcher, self.lead, self.boss)}
        Experiment._base_manager.filter(pk=self.experiment.pk).update(audience=Experiment.Audience.PRIVATE)
        private = {user.username: self.token(user) for user in (self.researcher, self.lead, self.boss)}
        self.assertNotEqual(private['root'], before['root'])            # closed to the platform admin
        self.assertEqual(private['researcher'], before['researcher'])   # hidden from them before and after
        self.assertEqual(private['lead'], before['lead'])               # theirs before and after
        Experiment._base_manager.filter(pk=self.experiment.pk).update(audience=Experiment.Audience.OPEN)
        self.assertNotEqual(self.token(self.researcher), private['researcher'])   # opened to everyone

    def test_a_new_sealed_experiment_elsewhere_moves_no_outsiders_token(self):
        tank = make_unit('EXTRA-7', self.hall)       # a new tank is everyone's news; its trial is not
        before = self.token(self.staff)
        add_sealed(type(self), 7, tank)
        self.assertEqual(self.token(self.staff), before)


class StampTests(TokenCase):
    def test_an_entry_is_stamped_with_every_work_whose_seal_hides_its_record(self):
        """works_of read the other way round is never less than the seal: every record of X and on its cells that the
        outsider may not see is stamped with X (a TaskNote through its task, a batch through its movements)."""
        experiment = str(self.experiment.pk)
        for label, pks in world.sealed_ids(type(self)).items():
            from django.apps import apps
            model = apps.get_model(label)
            seal = sealing.seal_of(model)
            if seal is None or not seal.filters:
                continue
            with sealing.as_viewer(self.researcher):
                shown = {str(pk) for pk in model.objects.filter(pk__in=pks).values_list('pk', flat=True)}
            works = sealing.works_of(model, pks)
            for pk in pks:
                with self.subTest(model=label, pk=pk):
                    if str(pk) not in shown:
                        self.assertIn(experiment, works[str(pk)])

    def test_the_log_stamps_what_it_writes_and_nothing_else(self):
        entry = audit.record(self.lead, AuditLog.Action.UPDATE, self.task_note)
        self.assertEqual(entry.works, [str(self.experiment.pk)])
        entry.refresh_from_db()
        self.assertEqual(entry.works, [str(self.experiment.pk)])
        self.assertEqual(audit.record(self.lead, AuditLog.Action.UPDATE, self.open_tank).works, [])
        self.assertEqual(audit.record(self.lead, AuditLog.Action.UPDATE, self.site).works, [])
        many = [audit.entry(None, AuditLog.Action.CREATE, self.alarm), audit.entry(None, AuditLog.Action.CREATE,
                                                                                 self.open_tank)]
        AuditLog.objects.bulk_create(many)
        self.assertEqual([row.works for row in many], [[str(self.experiment.pk)], []])

    def test_a_record_that_is_gone_is_stamped_unknown_and_an_open_one_with_nothing(self):
        gone = str(uuid.uuid4())
        self.assertEqual(sealing.works_of(Tank, [str(self.open_tank.pk), gone]),
                         {str(self.open_tank.pk): set(), gone: {sealing.UNKNOWN}})
        open_point = point_of(self.open_tank)
        self.assertEqual(sealing.works_of(type(open_point), [self.sealed_point.pk, open_point.pk]),
                         {str(self.sealed_point.pk): {str(self.experiment.pk)}, str(open_point.pk): set()})


class ReadTimeRuleTests(TokenCase):
    """The activity log's read-time rule (core.audit.sealed_out) on its own, without the stamp: an entry written before
    entries were stamped (core/0017) has none, and the rule alone must hide it."""

    def unstamped(self, record):
        with mock.patch.object(audit, 'stamp'):
            return audit.record(self.boss, AuditLog.Action.UPDATE, record, {'Note': [None, 'x']})

    def test_an_unstamped_entry_about_a_record_hidden_with_its_operation_is_left_out(self):
        """The escape and the harvest records' base manager is the sealed one (base_manager_name = 'all_objects'): the
        rule reads the hidden rows past it, or it would find none of them and hide nothing."""
        from farm.models import EscapeRecord, HarvestRecord
        records = [EscapeRecord.objects.get(operation=self.escape), HarvestRecord.objects.get(operation=self.harvest)]
        entries = [self.unstamped(record) for record in records]
        self.assertEqual([entry.works for entry in entries], [[], []])
        with sealing.as_viewer(self.researcher):
            shown = set(audit.sealed_out(AuditLog.objects.filter(pk__in=[entry.pk for entry in entries])))
        with sealing.as_viewer(self.lead):
            team = set(audit.sealed_out(AuditLog.objects.filter(pk__in=[entry.pk for entry in entries])))
        self.assertEqual((shown, team), (set(), set(entries)))


class LogOrderTests(TokenCase):
    def test_entries_of_one_moment_come_in_one_order_whatever_the_reading(self):
        """The log is read newest first and, for entries of the same moment (one transaction, a frozen clock), by id:
        one order however the statement is planned, the plain log's and a narrowed one's (sealed_out) alike, so a
        list never tells by its order that something else was read beside it (run 45672059505)."""
        self.assertEqual(AuditLog._meta.ordering, ['-created_at', '-id'])
        moment = timezone.now()
        with mock.patch('django.utils.timezone.now', return_value=moment):
            made = {audit.record(self.boss, AuditLog.Action.UPDATE, self.open_tank, {'Note': [None, str(number)]}).pk
                    for number in range(6)}
        plain = [entry.pk for entry in AuditLog.objects.all() if entry.pk in made]
        with sealing.as_viewer(self.researcher):
            narrowed = [entry.pk for entry in audit.sealed_out(AuditLog.objects.all()) if entry.pk in made]
        self.assertEqual(plain, sorted(made, reverse=True))
        self.assertEqual(narrowed, plain)


class SealDepthTests(TokenCase):
    """The stamp and the log's read-time rule follow every seal to its end (core.sealing.seal_depth), read from the
    seals, never a fixed number of levels (landing review L4, W2): a sensor alarm's records hang on its event, the
    event's rule, the rule's channel and the channel's bindings."""

    def sensor_records(self, channel, point):
        """A sensor rule's event and alarm on `channel` bound to `point`, and an acknowledgement of the alarm."""
        from alarms import sources
        from alarms.models import Acknowledgement
        from sensors.models import AlarmEvent, AlarmRule, Binding
        binding = Binding.objects.filter(channel=channel).first() or Binding.objects.create(
            channel=channel, point=point, valid_from=timezone.now() - timedelta(days=3))
        rule = AlarmRule.objects.create(channel=channel, kind='no_data', severity='warning')
        event = AlarmEvent.objects.create(rule=rule, channel_no=channel.channel_no, binding=binding,
                                          opened_at=timezone.now())
        alarm = sources.mirror(event)
        ack = Acknowledgement.objects.create(alarm=alarm, user=self.boss, acknowledged_at=timezone.now(), app='web')
        return event, alarm, ack

    def test_the_depth_is_read_from_the_seals(self):
        from alarms.models import Acknowledgement, Alarm
        from sensors.models import AlarmEvent, Binding
        # The alarm and the sensor event are sealed by their own place (review 2, N1, N3); a rule by its channel, the
        # channel by its bindings.
        from sensors.models import AlarmRule
        self.assertEqual([sealing.seal_depth(model) for model in (Binding, AlarmEvent, Alarm, Acknowledgement, AlarmRule)],
                         [0, 0, 0, 1, 2])

    def test_an_open_sensor_alarms_acknowledgement_is_stamped_with_no_work(self):
        """W2: at a fixed depth the chain ran out before the binding and gave UNKNOWN, hiding an open tank's
        acknowledgements from everyone with some work hidden."""
        from alarms.models import Acknowledgement
        _event, _alarm, ack = self.sensor_records(self.open_channel, point_of(self.open_tank))
        self.assertEqual(sealing.works_of(Acknowledgement, [ack.pk]), {str(ack.pk): set()})

    def test_an_unstamped_entry_about_a_sealed_sensor_event_is_left_out(self):
        """L4: an entry with no stamp (before core/0017, or raw SQL) about a sensor event on X's channel is hidden by
        the read-time rule alone, which reaches the channel's binding."""
        event, _alarm, _ack = self.sensor_records(self.sealed_channel, self.sealed_point)
        with mock.patch.object(audit, 'stamp'):
            entry = audit.record(self.boss, AuditLog.Action.UPDATE, event, {'Note': [None, 'x']})
        with sealing.as_viewer(self.researcher):
            self.assertFalse(audit.sealed_out(AuditLog.objects.filter(pk=entry.pk)).exists())
        with sealing.as_viewer(self.lead):
            self.assertTrue(audit.sealed_out(AuditLog.objects.filter(pk=entry.pk)).exists())


class HistoryTabTests(TokenCase):
    def test_a_records_history_tab_leaves_out_an_entry_stamped_with_hidden_work(self):
        """L5: the record form's History tab reads the log through its sealed manager, as the activity log does: an
        entry about a unit written while it lay in X's cell (stamped with X) is not shown to whoever may not read X,
        though the unit is theirs to edit now."""
        from farm.resources.tank import TankResource
        editor = world.person('editor', *world.area_perms(actions=('view', 'change'), exclude_apps=('reports',)))

        def stamped_with_x(entries):
            for entry in entries:
                entry.works = [str(self.experiment.pk)]
        with mock.patch.object(audit, 'stamp', side_effect=stamped_with_x):
            entry = audit.record(self.boss, AuditLog.Action.UPDATE, self.open_tank, {'Note': [None, 'QQV in the trial']},
                                 entity_type=TankResource.entity_type())
        self.client.force_login(editor)
        page = self.client.get(reverse(TankResource.url_name('edit'), args=[self.open_tank.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'QQV in the trial')
        with sealing.as_viewer(self.lead):
            self.assertTrue(AuditLog.objects.filter(pk=entry.pk).exists())
        with sealing.as_viewer(editor):
            self.assertFalse(AuditLog.objects.filter(pk=entry.pk).exists())


class ExperimentLogTests(TokenCase):
    """L6: an experiment's own log entries hold its design and its places: a grantee of its water (who may open the
    experiment's shell) reads none of them; whoever reads its data (design and systems with it) does."""

    def give(self, part):
        ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part=part, reason='Audit',
                                       valid_until=timezone.now() + timedelta(days=5))

    def entries(self, stamped):
        changes = {'Design': [None, 'XQZ factor: temperature'], 'Places': [None, 'XQZ-1']}
        if stamped:
            return [audit.record(self.boss, AuditLog.Action.UPDATE, self.experiment, changes).pk]
        with mock.patch.object(audit, 'stamp'):
            return [audit.record(self.boss, AuditLog.Action.UPDATE, self.experiment, changes).pk]

    def seen(self, ids):
        with sealing.as_viewer(self.researcher):
            return set(audit.readable(self.researcher, AuditLog.objects.filter(pk__in=ids)).values_list('pk', flat=True))

    def test_a_water_grantee_reads_no_entry_of_the_experiment_a_data_grantee_does(self):
        ids = self.entries(stamped=True) + self.entries(stamped=False)
        self.give('water')
        self.assertEqual(self.seen(ids), set())
        self.give('data')
        self.assertEqual(self.seen(ids), set(ids))

    def test_the_history_tab_costs_the_same_however_many_hidden_entries(self):
        """Review 2, N6: with work hidden from the reader the log's exclusion is one condition compiled into the one
        statement (core.audit.HiddenEntries), never a query per entry."""
        from farm.resources.tank import TankResource
        editor = world.person('editor', *world.area_perms(actions=('view', 'change'), exclude_apps=('reports',)))
        url = reverse(TankResource.url_name('edit'), args=[self.open_tank.pk])
        self.client.force_login(editor)
        self.client.get(url)

        def stamped_with_x(entries):
            for entry in entries:
                entry.works = [str(self.experiment.pk)]

        def cost():
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.client.get(url).status_code, 200)
            return len(captured)
        before = cost()
        with mock.patch.object(audit, 'stamp', side_effect=stamped_with_x):
            for number in range(20):
                audit.record(self.boss, AuditLog.Action.UPDATE, self.open_tank, {'Note': [None, f'QQV {number}']},
                             entity_type=TankResource.entity_type())
        self.assertEqual(cost(), before)
