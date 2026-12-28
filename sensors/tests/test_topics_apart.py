"""Each gateway sends its own readings only (SEC-9): two devices of one broker whose topics can name the same message publish
with one credential. Refused by the page, by the database past it and when a deleted device comes back; a pair from
before is kept, named by the migration and by the check sensors.W003."""
from contextlib import redirect_stdout
from io import StringIO

from django.core.checks import run_checks
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase

from core.testing import MigrationTestCase
from farm.models import Site
from sensors.models import Connection, Credential, Device
from sensors.models.device import gateways_that_meet, topics_meet

from . import SensorsCase, make_connection, make_device, make_format, one
from .test_pages import PagesCase, url

RULE = 'trg_sensors_gateways_apart'
# (one topic, another, whether one message's topic can fit both)
TOPICS = [
    ('farm/a/t1', 'farm/a/t1', True), ('farm/a/t1', 'farm/a/t2', False), ('farm/+/t1', 'farm/a/t1', True),
    ('farm/a/t1', 'farm/+/t1', True), ('farm/+/t1', 'farm/a/t2', False), ('farm/+/t1', 'farm/a/+', True),
    ('farm/+/t1', 'farm/a/b/t1', False), ('farm/+', 'farm', False), ('farm/a', 'Farm/a', False), ('+/a', 'b/a', True),
]


class MeetTests(SimpleTestCase):
    def test_which_topics_can_name_one_message(self):
        for first, second, expected in TOPICS:
            with self.subTest(first=first, second=second):
                self.assertIs(topics_meet(first, second), expected)
                self.assertIs(topics_meet(second, first), expected)


class ApartDatabaseTests(SensorsCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.north, cls.south = (Credential.objects.create(username=name) for name in ('north', 'south'))
        cls.held = make_device(cls.connection, cls.format, cls.site, 'HELD', topic='hall/a/oxygen', credential=cls.north)

    def make(self, topic, credential, code='NEW', on=None):
        return make_device(on or self.connection, self.format, self.site, code, topic=topic, credential=credential)

    def test_the_database_and_the_model_say_the_same_of_two_topics(self):
        for first, second, expected in TOPICS:
            with self.subTest(first=first, second=second):
                self.assertIs(one('SELECT sensors_topics_meet(%s, %s)', [first, second]), expected)

    def test_another_gateways_topic_is_refused_and_ones_own_is_not(self):
        self.refused(RULE, lambda: self.make('hall/+/oxygen', self.south))
        self.make('hall/+/oxygen', self.north, 'OWN')                                   # the same gateway
        self.make('hall/+/ph', self.south, 'APART')                                     # no message fits both

    def test_one_broker_has_one_access_list_over_all_of_its_connections(self):
        twin = make_connection('Second listener', host=self.connection.host.upper())
        self.refused(RULE, lambda: self.make('hall/+/oxygen', self.south, on=twin))
        self.refused(RULE, lambda: self.make('hall/a/oxygen', self.south, on=twin))     # the very same topic
        far = make_connection('Another broker', host='far.example')
        self.make('hall/+/oxygen', self.south, 'ELSEWHERE', far)
        self.refused(RULE, lambda: Connection.objects.filter(pk=far.pk).update(host=self.connection.host))
        Connection.objects.filter(pk=far.pk).update(host=self.connection.host, port=self.connection.port + 1)

    def test_a_change_of_topic_or_credential_and_a_device_brought_back_are_refused(self):
        other = self.make('hall/b/oxygen', self.south)
        change = Device.all_objects.filter(pk=other.pk).update
        self.refused(RULE, lambda: change(topic='hall/+/oxygen'))
        change(credential=self.north)
        change(topic='hall/+/oxygen')
        self.refused(RULE, lambda: change(credential=self.south))
        change(is_deleted=True)
        change(credential=self.south)                                                  # deleted: it does not count
        self.refused(RULE, lambda: change(is_deleted=False))

    def test_a_pair_moves_to_another_credential_by_way_of_none(self):
        """A device without a credential has no gateway: it is compared when it is given one."""
        other = self.make('hall/+/oxygen', self.north)
        for device, credential in ((self.held, None), (other, self.south), (self.held, self.south)):
            device.credential = credential
            device.full_clean()
            device.save()
        self.refused(RULE, lambda: Device.objects.filter(pk=other.pk).update(credential=self.north))


class ApartPageTests(PagesCase):
    def test_the_form_refuses_it_on_the_topic_and_names_the_other_device(self):
        north, south = (Credential.objects.create(username=name) for name in ('north', 'south'))
        make_device(self.connection, self.format, self.site, 'HELD', topic='hall/a/oxygen', credential=north)
        mine = make_device(self.connection, self.format, self.site, 'MINE', topic='hall/b/oxygen', credential=south)
        answer = self.client.post(url('device', 'edit', mine.pk), self.posted('device', mine, topic='hall/+/oxygen'))
        self.assertContains(answer, 'This topic and that of HELD (hall/a/oxygen) can name the same message')
        self.assertIn('topic', answer.context['form'].errors)
        mine.refresh_from_db()
        self.assertEqual(mine.topic, 'hall/b/oxygen')
        self.client.post(url('device', 'edit', mine.pk),
                         self.posted('device', mine, topic='hall/+/oxygen', credential=str(north.pk)))
        mine.refresh_from_db()
        self.assertEqual((mine.topic, mine.credential), ('hall/+/oxygen', north))

    def test_the_form_of_a_connection_refuses_an_address_where_its_devices_meet_anothers(self):
        north, south = (Credential.objects.create(username=name) for name in ('north', 'south'))
        make_device(self.connection, self.format, self.site, 'HELD', topic='hall/a/oxygen', credential=north)
        far = make_connection('Another broker', host='far.example')
        make_device(far, self.format, self.site, 'FAR', topic='hall/+/oxygen', credential=south)
        answer = self.client.post(url('connection', 'edit', far.pk), self.posted('connection', far, host=self.connection.host))
        self.assertContains(answer, 'At this broker the topics of FAR (hall/+/oxygen) and HELD (hall/a/oxygen)')
        self.assertIn('host', answer.context['form'].errors)
        far.refresh_from_db()
        self.assertEqual(far.host, 'far.example')


class PairFromBeforeTests(MigrationTestCase):
    """The migration on rows: a pair already there is named and kept as it is, and can be saved for anything else."""

    def test_a_pair_already_there_is_kept_named_and_checked(self):
        executor = MigrationExecutor(connection)
        executor.migrate([('sensors', '0026_alarm_event_clear_since')])
        site = Site.objects.create(name='Bergen', code='BG')
        broker, payload = make_connection(), make_format()
        north, south = (Credential.objects.create(username=name) for name in ('north', 'south'))
        make_device(broker, payload, site, 'A-1', topic='hall/a/oxygen', credential=north)
        make_device(broker, payload, site, 'B-1', topic='hall/+/oxygen', credential=south)
        make_device(broker, payload, site, 'C-1', topic='hall/a/ph', credential=south)
        before = list(Device.objects.order_by('code').values())
        executor = MigrationExecutor(connection)
        said = StringIO()
        with redirect_stdout(said):
            executor.migrate(executor.loader.graph.leaf_nodes())
        pair = r'(A-1 \(hall/a/oxygen\) and B-1 \(hall/\+/oxygen\)|B-1 \(hall/\+/oxygen\) and A-1 \(hall/a/oxygen\))'
        self.assertRegex(' '.join(said.getvalue().split()), f'The devices {pair} publish with different credentials')
        self.assertNotIn('C-1', said.getvalue())
        self.assertEqual(list(Device.objects.order_by('code').values()), before)
        self.assertEqual([set(pair) for pair in gateways_that_meet()], [{'A-1', 'hall/a/oxygen', 'B-1', 'hall/+/oxygen'}])
        [warning] = [found for found in run_checks(databases=['default']) if found.id == 'sensors.W003']
        self.assertRegex(warning.msg, pair)
        held = Device.objects.get(code='B-1')
        held.name = 'Renamed'                                                         # anything but the topic goes on
        held.full_clean()
        held.save()
        Device.objects.filter(code='B-1').update(topic='hall/b/oxygen')
        self.assertEqual([found for found in run_checks(databases=['default']) if found.id == 'sensors.W003'], [])
