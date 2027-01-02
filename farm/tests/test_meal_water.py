"""The unit's water where a meal is recorded (farm/feeding/meal_water.py; the science audit of 2027-01-01, finding 4: the meal board gave
the next meal of a tank whose oxygen stood at 4.0 mg/L, and said nothing of it): the status stands beside the amount on the meal
board, in the feeding dialog, in the feeding round and where the unit is chosen; a critical value says "Do not feed" first. It
warns and never refuses: a tick goes on past it, kept with the record and logged as critical. Posted through the pages."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.island_props import props_of
from core.models import AuditLog
from core.pagesays import unsaid
from core.testing import LookPages, one_moment
from monitoring.tests.test_silent_oxygen import SilentOxygenCase

from ..feeding import export, meal_water, services
from ..models import Feed, FeedingRecord, WaterLimit
from ..water import services as water_services
from .helpers import point_of, role
from .test_feeding import FEEDING_KEEPER
from .test_feeding_meanwhile import DialogCase

D = Decimal
LOW = 'Do not feed: O₂ (mg/L) 4.00, critical below 6.00'
ACK = 'water_ack'


class MealWaterCase(DialogCase):
    """RoundCase's units: T-01 and T-02 with salmon, whose oxygen is critical below 6 and a warning below 7 mg/L."""

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Water reader', 'view_watermeasurement', 'add_watermeasurement'))
        WaterLimit.objects.create(species=self.batch.species, parameter='oxygen_mg_l', critical_low=6, warning_low=7)
        WaterLimit.objects.create(species=self.batch.species, parameter='temperature_c', critical_high=18)

    def oxygen(self, value, unit=None, hours=0, **values):
        return water_services.record(
            self.user, point=point_of(unit or self.t1), measured_at=timezone.now() - timedelta(hours=hours), source='manual',
            values={'oxygen_mg_l': D(value), **{name: D(each) for name, each in values.items()}})

    def words(self, page):
        """The text of a page's answer, its tags and its white space taken out."""
        from django.utils.html import strip_tags
        return ' '.join(strip_tags(page.content.decode()).split())


class DialogTests(MealWaterCase):
    def test_critical_oxygen_says_do_not_feed_first_and_is_gone_past_with_a_tick(self):
        self.oxygen('4.0')
        page = self.opened()
        self.assertIn(LOW, self.words(page))
        self.assertLess(self.words(page).index(LOW), self.words(page).index('Feed given (kg)'))
        self.assertIn('Record the feeding anyway', self.words(page))               # the box stands there at once
        answer = self.post(self.sent(page, feed=self.feed, amount_kg='5'))
        self.assertEqual((answer.status_code, FeedingRecord.objects.count()), (422, 0))
        self.assertEqual(list(answer.context['form'].errors), [ACK])
        self.assertTrue(answer.context['form'].errors[ACK][0].startswith(LOW))
        ticked = {ACK: answer.context['form'].fields[ACK].widget.fingerprint}
        self.assertEqual(self.post({**self.sent(answer), **ticked}).status_code, 302)
        record = FeedingRecord.objects.get()
        self.assertTrue(record.water_ack)
        entry = AuditLog.objects.get(entity_type='feeding record')
        self.assertEqual(entry.severity, 'critical')
        self.assertTrue(entry.changes['Fed although the water said do not feed'][1].startswith(LOW))
        self.assertIn('Fed although the water said do not feed', self.words(self.client.get(reverse('farm:feeding_records'))))

    def test_a_tick_answers_what_was_critical_and_not_the_figure(self):
        """A probe's figure moves with every second: the tick is of the oxygen below its critical limit. Another value that became
        critical meanwhile is asked about."""
        self.oxygen('4.0', hours=1)
        page = self.opened()
        ticked = {ACK: page.context['form'].fields[ACK].widget.fingerprint}
        data = {**self.sent(page, feed=self.feed, amount_kg='5'), **ticked}
        self.oxygen('3.9')
        self.taken(data)
        self.oxygen('3.9', temperature_c='19')
        answer = self.post(data)
        self.assertEqual(answer.status_code, 422)
        self.assertIn('Temp. (°C) 19.0, critical above 18.0', ' '.join(answer.context['form'].errors[ACK]))

    def test_good_water_is_said_and_asks_nothing(self):
        self.oxygen('8.9', temperature_c='12')
        page = self.opened()
        self.assertIn('Water: OK · O₂ (mg/L) 8.90', self.words(page))
        self.assertNotIn('Do not feed', self.words(page))
        self.assertNotIn('Record the feeding anyway', self.words(page))
        self.taken(self.sent(page, feed=self.feed, amount_kg='5'))

    def test_a_warning_is_said_and_asks_nothing(self):
        self.oxygen('6.5')
        page = self.opened()
        self.assertIn('O₂ (mg/L) 6.50, warning below 7.00', self.words(page))
        self.taken(self.sent(page, feed=self.feed, amount_kg='5'))

    def test_oxygen_measured_by_hand_and_old_is_said_as_not_known(self):
        """No probe watches it: what is measured twice a day is not known most of the day, so it is said and not asked about."""
        self.oxygen('8.9', hours=40)
        page = self.opened()
        self.assertIn('The oxygen is not known', self.words(page))
        self.assertIn('Measure it before feeding', self.words(page))
        self.assertNotIn('Record the feeding anyway', self.words(page))
        self.taken(self.sent(page, feed=self.feed, amount_kg='5'))

    def test_a_feeding_of_yesterday_is_not_asked_about_the_water_of_now(self):
        self.oxygen('4.0')
        self.taken(self.sent(self.opened(), date=self.day(1), feed=self.feed, amount_kg='5'))

    def test_who_may_not_read_the_water_is_told_not_to_feed_without_its_values(self):
        self.oxygen('4.0')
        self.client.force_login(self.other)
        page = self.opened()
        self.assertIn('Do not feed: the water of this unit is critical or its oxygen is not known', self.words(page))
        self.assertNotIn('4.00', self.words(page))
        self.assertNotIn('oxygen_mg_l', page.content.decode())
        answer = self.post(self.sent(page, feed=self.feed, amount_kg='5'))
        self.assertEqual(list(answer.context['form'].errors), [ACK])

    def test_a_service_called_with_no_person_at_a_page_is_asked_nothing(self):
        self.oxygen('4.0')
        self.assertFalse(self.record(days_ago=0).water_ack)

    def test_the_file_of_the_feedings_says_it_was_accepted(self):
        self.oxygen('4.0')
        services.record_feeding(self.user, unit=self.t1, day=self.today, feed=self.feed, amount_kg=D(5),
                                water_ack=meal_water.of([self.t1], self.user)[self.t1.pk].key)
        self.assertIn('water_ack', b''.join(export.answer(FeedingRecord.objects.all())).decode())


class BoardTests(LookPages, MealWaterCase):
    def board(self):
        props = props_of(self.client.get(reverse('farm:meal_board'), {'ui': 'next'}).content.decode(), 'list-page')
        return {row['cells']['unit']['text']: row for row in props['table']['rows'] if row['cells']['unit']['text']}

    @one_moment()
    def test_the_board_says_do_not_feed_beside_the_next_meal(self):
        self.ration()
        self.oxygen('4.0')
        self.oxygen('8.9', unit=self.t2, temperature_c='12')
        board = self.board()
        self.assertTrue(board['T-01']['cells']['unit']['alert']['text'].startswith(LOW), board['T-01']['cells']['unit'])
        self.assertEqual((board['T-01']['cells']['next']['alert']['text'], board['T-01']['status']), ('Do not feed', 'critical'))
        self.assertEqual([chip['text'] for chip in board['T-01']['cells']['water']['chips']], ['Critical'])
        self.assertEqual([chip['text'] for chip in board['T-02']['cells']['water']['chips']], ['OK'])
        old, new = self.look_pages(reverse('farm:meal_board'))
        old = old.replace('ui%3Dclassic', 'ui%3Dnext')                  # the way back of a dialog is the page that was asked for
        self.assertEqual(unsaid(old, props_of(new, 'list-page'), new_html=new, ignore={'SFR'}), [])

    @one_moment()
    def test_the_page_that_chooses_the_unit_says_it(self):
        self.oxygen('4.0')
        self.assertIn(LOW, self.words(self.client.get(reverse('farm:feeding_new'))))
        self.assert_page_says_all(reverse('farm:feeding_new'), island='list-page')


class SilentProbeTests(SilentOxygenCase):
    def test_a_silent_oxygen_probe_is_asked_about_as_not_known(self):
        """T-02's probe stopped an hour ago at 8.x mg/L: its oxygen now is not known, and the last value says nothing of it."""
        self.sensors(self.t2, 'PROBE-T')
        self.user.groups.add(role('Feeder of T-02', *FEEDING_KEEPER))
        self.client.force_login(self.user)                              # who feeds (the case signs its reader in)
        feed = Feed.objects.create(name='Grower of T-02', code='GR-T2', feed_type='grower')
        water = meal_water.of([self.t2], self.user)[self.t2.pk]
        self.assertEqual(len(water.stops), 1)
        self.assertTrue(water.stops[0].startswith('Do not feed: the oxygen is not known. Dissolved oxygen (mg/L O₂): no recent data'),
                        water.stops)
        url = reverse('farm:feeding_record', args=[self.t2.pk])
        form = self.client.get(url).context['form']
        data = {'token': form['token'].value(), 'date': form['date'].value().isoformat(), 'feed': str(feed.pk), 'amount_kg': '0.5'}
        self.assertEqual(self.client.post(url, data).status_code, 422)
        self.assertEqual(self.client.post(url, {**data, ACK: water.key}).status_code, 302)
        self.assertTrue(FeedingRecord.objects.get(unit=self.t2, feed=feed).water_ack)
