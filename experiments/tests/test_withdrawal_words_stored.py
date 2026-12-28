"""12c-G2's stored half (core-fixes-6a-2 B1; REVIEW-1 of core-fixes-6a, M2): a withdrawal's words were STORED as their
writer saw them, and read by everyone the record's log entry is shown to. MovedOutOfACellTests' world: X's lead's course
(Salmosan vet., a bath of X's first tank, the day before yesterday and yesterday) holds X's batch; today the platform's
administrator moved 50 of those fish out of the running cell into the open tank T-01, where they hold the open batch too.

X's member, who may read the course, then records a destruction of one held fish in T-01: the handling warnings they go
on past name the course and the cell's tank ("These fish were treated in XQZ-1. Salmosan vet., bath from … to …"), and
were stored in the operation's critical log entry ("Handling warnings acknowledged"), which a person outside X with the
activity log's right read word for word. The same with the withdrawal guard's warnings ("Withdrawal warnings
acknowledged") on the record a guarded write changes: a medicine's withdrawal rows, whose History tab everyone who may
edit medicines reads.

Now the words are stored with the records they name (core.audit.sealed: the sources, the units and the batches the words
name through the seal) and shown at read time: as their writer saw them to a reader who may read every one of those
records, else as they read to nobody (the course withheld, a hidden unit not named). The acknowledgement rows keep the
words nobody may object to. Asked through the pages (the activity log in both looks, the History tab in both looks), as
the person outside X and as X's member."""
import uuid

from django.test import Client, TestCase
from django.urls import reverse

from core import sealing
from farm.handling import check
from farm.models import HandlingAcknowledgement, HarvestRecord, WithdrawalAcknowledgement
from farm.stock import services as stock_services
from farm.stock.dates import local_today
from farm.tests.helpers import going_on, rows_data

from ..models import Member
from . import world
from .test_confidential import in_look

WITHHELD = 'What holds them is in confidential work that is not shared with you.'
COURSE = 'bath from'               # the course's method and days, as `describe` says them


class StoredWordsWorld(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)                 # X's course: cls.treatment, Salmosan vet., in X's first tank
        cls.cell_tank = cls.sealed_tanks[0]
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        day = cls.today
        going_on(stock_services.record_transfer, cls.boss, source=cls.cell_tank, batch=cls.sealed_batch, day=day,
                 legs=[(cls.open_tank, 50)], reason='density',
                 handling_ack=check.assess('transport', cls.cell_tank, day, cls.sealed_batch).fingerprint)

    def client_of(self, user, look=''):
        client = in_look(Client(raise_request_exception=False), look)
        client.force_login(user)
        return client

    def destroyed_by(self, user):
        """`user` destroys one of the held fish in T-01 through the harvest dialog, going on past its warnings."""
        client = self.client_of(user)
        url = reverse('farm:stock_harvest', args=[self.open_tank.pk])
        seen = client.get(url).context['form'].handling.fingerprint
        sent = client.post(url, {'token': str(uuid.uuid4()), 'batch': str(self.sealed_batch.pk),
                                 'date': local_today(self.open_tank).isoformat(), 'count': '1', 'measured_weight_kg': '0.04',
                                 'facility': str(self.facility.pk), 'transport': '', 'vessel': '', 'notes': '',
                                 'handling_ack': seen, 'purpose': 'destruction', 'loss_reason': 'sick'})
        self.assertEqual(sent.status_code, 302, sent.context['form'].errors if sent.context else sent.status_code)

    def activity_log(self, user, look=''):
        response = self.client_of(user, look).get(reverse('core:activity_log'), {'severity': 'critical'})
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


class StockEntryTests(StoredWordsWorld):
    def test_xs_member_destroys_held_fish_and_the_outsider_reads_the_entry_without_the_course(self):
        self.destroyed_by(self.member)
        held = f'medicine withdrawal of {self.sealed_batch.code}'
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                outside = self.activity_log(self.outsider, look)
                self.assertIn(held, outside)                     # the entry and its warning are there for everyone
                self.assertIn(WITHHELD, outside)
                for hidden in (self.medicine.name, COURSE, self.cell_tank.code):
                    self.assertNotIn(hidden, outside)
                inside = self.activity_log(self.member, look)
                self.assertIn(held, inside)
                self.assertIn(self.medicine.name, inside)
                self.assertIn(f'treated in {self.cell_tank.code}', inside)

    def test_the_acknowledgement_keeps_the_words_nobody_may_object_to(self):
        self.destroyed_by(self.member)
        with sealing.system('a test: the acknowledgement as stored'):
            record = HarvestRecord.all_objects.get(purpose='destruction')
            rows = list(HandlingAcknowledgement.objects.filter(operation=record.operation, warning='withdrawal'))
        self.assertTrue(rows)
        for row in rows:
            with self.subTest(batch=row.batch.code):
                self.assertNotIn(self.medicine.name, row.withdrawal_reason)
                self.assertNotIn(self.cell_tank.code, row.withdrawal_reason)
                self.assertIn(WITHHELD, row.withdrawal_reason)
                self.assertEqual(row.withdrawal_source, f'treatment:{self.treatment.pk}')

    def test_the_outsiders_own_entry_says_what_they_were_shown(self):
        """The record of an acknowledgement is what its writer went on past: the outsider was not shown the course, and
        X's member reads their entry as they saw it."""
        self.destroyed_by(self.outsider)
        inside = self.activity_log(self.member)
        self.assertIn(f'medicine withdrawal of {self.sealed_batch.code}', inside)
        self.assertIn(WITHHELD, inside)


class HistoryTabTests(StoredWordsWorld):
    """The withdrawal guard's words on a record of the crud tabs: X's member gives Salmosan vet. a withdrawal of 1 day
    for every species (it had none: an unknown end), which ends the held fish's withdrawal earlier (Released): asked,
    ticked, logged on the medicine as critical, read on its History tab by whoever may edit medicines."""

    def shortened_by(self, user):
        client = self.client_of(user)
        url = reverse('farm:medicine_withdrawals', args=[self.medicine.pk])
        rows = [{'species': '', 'degree_days': '', 'days': '1', 'basis': 'label', 'safety_margin_pct': '', 'note': ''}]
        asked = client.post(url, rows_data('withdrawals', rows, record=self.medicine))
        self.assertEqual(asked.status_code, 422)
        fingerprint = asked.context['withdrawal_change'].fingerprint
        saved = client.post(url, {**rows_data('withdrawals', rows, record=self.medicine), 'withdrawal_ack': fingerprint})
        self.assertEqual(saved.status_code, 302)

    def history(self, user, look=''):
        response = self.client_of(user, look).get(reverse('farm:medicine_edit', args=[self.medicine.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_outsider_reads_the_medicines_history_without_the_course(self):
        self.shortened_by(self.member)
        for look in ('', 'next'):
            with self.subTest(look=look or 'classic'):
                outside = self.history(self.outsider, look)
                self.assertIn('Withdrawal warnings acknowledged', outside)
                self.assertIn(WITHHELD, outside)
                for hidden in (COURSE, self.cell_tank.code):
                    self.assertNotIn(hidden, outside)
                inside = self.history(self.member, look)
                self.assertIn(COURSE, inside)
                self.assertIn(self.cell_tank.code, inside)

    def test_the_activity_log_too(self):
        self.shortened_by(self.member)
        outside = self.activity_log(self.outsider)
        self.assertIn('Withdrawal warnings acknowledged', outside)
        for hidden in (COURSE, self.cell_tank.code):
            self.assertNotIn(hidden, outside)
        self.assertIn(COURSE, self.activity_log(self.member))

    def test_the_acknowledgements_keep_the_words_nobody_may_object_to(self):
        self.shortened_by(self.member)
        with sealing.system('a test: the acknowledgements as stored'):
            rows = list(WithdrawalAcknowledgement.objects.filter(record_type='medicine',
                                                                 record_id=str(self.medicine.pk)))
        self.assertTrue(rows)
        for row in rows:
            with self.subTest(batch=row.batch_id):
                self.assertNotIn(COURSE, row.reason)
                self.assertNotIn(self.cell_tank.code, row.reason)

    def test_the_database_viewer_never_shows_the_words_kept_before(self):
        """Rows kept before this change hold their writer's words: the viewer masks the two columns, as it masks the log's
        own values (config/database.py)."""
        from core.database import viewer
        masked = viewer().masked
        self.assertIn('withdrawal_reason', masked['handling_acknowledgements'])
        self.assertIn('reason', masked['withdrawal_acknowledgements'])
