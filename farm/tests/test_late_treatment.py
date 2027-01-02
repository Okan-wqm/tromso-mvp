"""A treatment that began longer ago than other records may be dated is always recorded (the vet's finding 4 of 02.01.2027: a course of
43 days ago was refused with "Operations can be dated at most 31 days back", and the fish, which in cold water it still held, were
free for harvest): asked about, marked as recorded late, critical in the log. What corrects it counts from the day it was recorded.
Figures keep the window (test_window_refusals.py)."""
from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog

from ..health import late, services, views
from ..models import HealthEvent, Treatment
from ..templatetags.health import unit_voidable
from .helpers import WINDOW_WAY_OUT, brought_data, correction_window, may_record
from .test_harvest_inside_withdrawal import HarvestInsideTestCase
from .test_health import treatment_data

ASKED = 'longer than other records may be dated back (5)'


class LateTreatmentTests(HarvestInsideTestCase):
    """The fish of T-01 came ten days ago, and the farm's window is five days."""

    def setUp(self):
        super().setUp()
        self.enterContext(correction_window(5))
        self.client.force_login(self.user)
        self.bath = self.medicine(days=14)

    def data(self, first=8, last=8, **more):
        return {**treatment_data([self.t1], method='bath', medicine=str(self.bath.pk), start_date=self.day(first).isoformat(),
                                 end_date=self.day(last).isoformat(), **brought_data()), **more}

    def late(self, first=8, last=8):
        """The late course through its dialog: refused with the question, then sent again with the box ticked."""
        url = reverse('farm:treatment_record')
        asked = self.client.post(url, self.data(first, last))
        self.assertEqual(asked.status_code, 422)
        self.assertContains(asked, ASKED, status_code=422)
        self.assertFalse(Treatment.objects.exists())
        sent = self.client.post(url, self.data(first, last, handling_ack=asked.context['form'].handling.fingerprint))
        self.assertEqual(sent.status_code, 302, sent.context and sent.context['form'].errors)
        return Treatment.objects.get()

    def test_it_is_asked_recorded_and_holds_the_fish(self):
        self.assertEqual(self.held(), [])
        treatment = self.late()
        [held] = self.held()
        self.assertEqual((treatment.start_date, held.until), (self.day(8), self.day(-7)))
        log = AuditLog.objects.get(entity_type='treatment', entity_id=str(treatment.pk))
        self.assertEqual(log.severity, AuditLog.Severity.CRITICAL)
        self.assertIn('8 days back', str(log.changes))

    def test_the_list_says_it_was_recorded_late_in_both_looks(self):
        treatment = self.late()
        row = props_of(self.client.get(reverse('farm:treatments'), {'ui': 'next'}).content.decode(), 'list-page')['table']['rows'][0]
        self.assertEqual(row['key'], str(treatment.pk))
        self.assertIn('Recorded late', [chip['text'] for chip in row['cells']['days']['chips']])
        self.assertIn('recorded 8 days after its first day', row['cells']['days']['sub'])
        self.assertContains(self.client.get(reverse('farm:treatments'), {'ui': 'classic'}), 'recorded 8 days after its first day')

    def test_one_inside_the_window_asks_nothing_and_is_not_marked(self):
        self.assertEqual(late.asked([self.t1], self.day(5)), [])
        self.assertEqual(late.days_late(self.treat(self.bath, 5, 5)), 0)
        self.assertEqual([asked.days for asked in late.asked([self.t1], self.day(6))], [6])

    def test_it_is_refused_in_the_future_all_the_same(self):
        with self.assertRaises(Exception) as caught:
            self.treat(self.bath, -40, -40)
        self.assertIn('date', str(caught.exception))

    def test_a_slip_in_it_is_put_right_for_as_long_as_in_any_other(self):
        treatment = self.late()
        self.assertTrue(unit_voidable(treatment))
        self.going_on(services.change_last_day, self.user, treatment, self.day(7))
        treatment.refresh_from_db()
        self.assertEqual(treatment.end_date, self.day(7))
        self.assertIn('replaces=', self.client.get(reverse('farm:treatment_void', args=[treatment.pk])).context['again_url'])
        self.going_on(services.void_treatment, self.user, treatment, 'Another unit')
        self.assertEqual(self.held(), [])

    def test_one_recorded_before_the_window_is_kept(self):
        """Recorded in time and found wrong after the window: as every record."""
        with correction_window(31):
            treatment = self.treat(self.bath, 8, 8)
        Treatment.objects.filter(pk=treatment.pk).update(created_at=treatment.created_at - (self.today - self.day(8)))
        treatment.refresh_from_db()
        self.assertFalse(unit_voidable(treatment))
        self.assertIn('__all__', self.refused(services.void_treatment, self.user, treatment, 'Wrong'))
        self.assertIn('end_date', self.refused(services.change_last_day, self.user, treatment, self.day(7)))

    def test_a_harvest_since_then_is_named(self):
        """The fish went to food after the course nobody had written: the guard says so, as for any course."""
        self.harvest(3)
        url = reverse('farm:treatment_record')
        asked = self.client.post(url, self.data())
        asked = self.client.post(url, self.data(handling_ack=asked.context['form'].handling.fingerprint))
        self.assertContains(asked, 'lies inside this withdrawal', status_code=422)

    def test_the_unit_its_fish_left_since_is_offered_last_and_says_so(self):
        with correction_window(31):
            self.harvest(7, count=2000, kilos='2400', everything=True)       # T-01 is empty since before the window
        self.bath = self.medicine('Uten tilbakeholdelse', days=0)           # the harvest since is no question of this test
        self.stock(unit=self.t2, days_ago=4)
        units = self.client.get(reverse('farm:treatment_record')).context['form'].fields['units']
        labels = [units.label_from_instance(unit) for unit in units.queryset]
        self.assertIn('no fish there now', labels[-1])
        self.assertTrue(labels[-1].startswith('T-01'), labels)
        self.assertNotIn(self.t1, views._units_with_fish())                 # a lice count is of a day inside the window
        self.assertEqual(self.late(9, 8).start_date, self.day(9))

    def test_the_event_it_answered_is_offered_from_its_own_days(self):
        closed = HealthEvent.objects.create(site=self.bergen, date=self.day(9), kind='observation', closed_on=self.day(7))
        form = self.client.get(reverse('farm:treatment_record')).context['form']
        self.assertNotIn(closed, form.fields['health_event'].queryset)
        asked = self.client.post(reverse('farm:treatment_record'), self.data(health_event=str(closed.pk)))
        self.assertNotIn('health_event', asked.context['form'].errors)

    def test_medicated_feed_refused_by_the_window_names_the_treatment(self):
        from ..feeding import services as feeding
        from ..models import Feed
        medicated = Feed.objects.create(name='Medisinfor', code='MED-1', feed_type='medicated')
        may_record(self.user, 'add_feedingrecord')
        plain = Feed.objects.create(name='Plain', code='PL-1', feed_type='grower')
        for feed, named in ((medicated, True), (plain, False)):
            with self.subTest(feed=feed):
                [said] = self.refused(feeding.record_feeding, self.user, unit=self.t1, day=self.day(8), feed=feed, amount_kg=2)['date']
                self.assertEqual('recorded as the treatment it was' in said, named)
                self.assertTrue(said.startswith('Operations can be dated at most 5 days back.') and said.endswith(WINDOW_WAY_OUT), said)
