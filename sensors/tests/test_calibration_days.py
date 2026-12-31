"""A probe's calibration day (Channel.calibrate_every_days, sensors.read.calibration_days): nothing is said until the farm gives
a channel one; then it is said before it comes, on Channels and on the Sensors overview, to whoever can record a calibration."""
from datetime import UTC, date, datetime, timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog, PlatformSettings
from core.tests_formprops import props_of
from farm.tests.helpers import role
from sensors import read, words
from sensors.models import Calibration, Channel, Connection, Device

from . import make_channel
from .test_pages import PagesCase
from .test_pages_next import MANIFEST

NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)                     # the site's clock is UTC (SensorsCase)
TODAY = NOW.date()


class CalibrationDayTests(PagesCase):
    def every(self, days, last=None, channel=None, **fields):
        """The channel is calibrated every `days`; `last`: how many days before NOW it was."""
        channel = channel or self.channel
        Channel.objects.filter(pk=channel.pk).update(calibrate_every_days=days, **fields)
        Calibration.objects.filter(channel=channel).delete()
        if last is not None:
            Calibration.objects.create(channel=channel, valid_from=NOW - timedelta(days=last))
        return read.calibration_days(now=NOW).get(channel.pk)

    def said(self, *args, **kwargs):
        return words.calibration_said(self.every(*args, **kwargs))

    def test_it_is_said_before_the_day_on_the_day_and_after_it(self):
        for last, state, text in ((10, '', 'Calibrate by 30.03.2027'), (22, '', 'Calibrate by 18.03.2027'),
                                  (23, read.SOON, 'Calibrate by 17.03.2027'), (30, read.SOON, 'Calibrate by 10.03.2027'),
                                  (31, read.LATE, 'Calibration was due 09.03.2027')):
            with self.subTest(last=last):
                self.assertEqual(self.every(30, last).state, state)
                self.assertEqual(self.said(30, last), ('warning' if state else '', text))
        PlatformSettings.objects.update(calibration_soon_days=2)
        self.assertEqual([self.every(30, last).state for last in (27, 28)], ['', read.SOON])
        PlatformSettings.objects.update(calibration_soon_days=0)
        self.assertEqual([self.every(30, last).state for last in (29, 30)], ['', read.SOON])

    def test_a_probe_calibrated_every_week_is_not_near_its_day_all_week(self):
        self.assertEqual([self.every(7, last).state for last in (0, 3, 4, 7, 8)], ['', '', read.SOON, read.SOON, read.LATE])
        self.assertEqual([self.every(1, last).state for last in (0, 1, 2)], ['', read.SOON, read.LATE])

    def test_one_never_calibrated_counts_from_the_day_it_was_made_and_names_no_day(self):
        made = {'created_at': NOW - timedelta(days=5)}
        self.assertEqual((self.every(30, **made).day, self.said(30, **made)), (date(2027, 4, 4), ('', 'Never calibrated')))
        made = {'created_at': NOW - timedelta(days=40)}
        self.assertEqual((self.every(30, **made).state, self.said(30, **made)), (read.LATE, ('warning', 'Never calibrated')))

    def test_a_calibration_entered_ahead_is_not_the_last_one_yet(self):
        self.every(30, 31)
        Calibration.objects.create(channel=self.channel, valid_from=NOW + timedelta(days=1))
        self.assertEqual(read.calibration_days(now=NOW)[self.channel.pk].state, read.LATE)
        self.assertEqual(read.calibration_days(now=NOW + timedelta(days=2))[self.channel.pk].state, '')

    def test_the_day_is_the_sites(self):
        self.every(30, 31)
        type(self.site).objects.filter(pk=self.site.pk).update(timezone='Pacific/Auckland')
        Calibration.objects.update(valid_from=datetime(2027, 2, 7, 12, tzinfo=UTC))         # the 8th there
        self.assertEqual(read.calibration_days(now=NOW)[self.channel.pk].day, date(2027, 3, 10))
        self.assertEqual(read.calibration_days(now=NOW)[self.channel.pk].state, read.LATE)   # the 11th there

    def test_what_is_not_listened_to_says_nothing(self):
        self.assertIsNotNone(self.every(30, 31, state='maintenance'))
        self.assertIsNone(self.every(30, 31, state='retired'))
        self.assertIsNotNone(self.every(30, 31, state='active'))
        Device.objects.filter(pk=self.device.pk).update(is_active=False)
        self.assertEqual(read.calibration_days(now=NOW), {})
        Device.objects.filter(pk=self.device.pk).update(is_active=True)
        Connection.objects.filter(pk=self.connection.pk).update(is_active=False)
        self.assertEqual(read.calibration_days(now=NOW), {})
        Connection.objects.filter(pk=self.connection.pk).update(is_active=True)
        self.assertIsNone(self.every(None, 31))
        self.every(30, 31)
        self.channel.refresh_from_db()
        self.channel.is_deleted = True
        self.channel.save()
        self.assertEqual(read.calibration_days(now=NOW), {})

    def test_the_longest_waiting_come_first(self):
        other, third = make_channel(self.device, 'ph'), make_channel(self.device, 'co2_mg_l')
        self.every(30, 32)
        self.every(30, 60, other)
        self.every(30, 5, third)
        self.assertEqual([found.channel for found in read.calibrations_due(NOW)], [other, self.channel])


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class CalibrationDayPagesTests(PagesCase):
    LIST = 'sensors:channel_list'

    def last(self, days, every=30, channel=None):
        channel = channel or self.channel
        Channel.objects.filter(pk=channel.pk).update(calibrate_every_days=every)
        Calibration.objects.filter(channel=channel).delete()
        Calibration.objects.create(channel=channel, valid_from=timezone.now() - timedelta(days=days))

    def rows(self, look, **query):
        """{code: the State cell's words} of the channels the list shows, and the page."""
        page = self.client.get(reverse(self.LIST), {'ui': look, **query})
        if look == 'classic':
            return {row.code for row in page.context['objects']}, page.content.decode()
        props = props_of(page.content.decode(), 'list-page')
        return {row['cells']['channel']['text'] for row in props['table']['rows']}, str(props)

    def test_nothing_is_said_until_a_channel_has_a_day(self):
        for look in ('classic', 'next'):
            _shown, said = self.rows(look)
            for text in ('alibrate by', 'Never calibrated', 'To calibrate'):
                self.assertNotIn(text, said)
            self.assertNotContains(self.client.get(reverse('sensors:home'), {'ui': look}), 'Probes to calibrate')

    def test_the_list_marks_it_and_shows_the_ones_to_calibrate(self):
        other = make_channel(self.device, 'ph')
        self.last(31)
        self.last(3, channel=other)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                shown, said = self.rows(look)
                self.assertEqual(shown, {self.channel.code, other.code})
                self.assertIn('Calibration was due', said)
                self.assertIn('Calibrate by', said)
                self.assertIn('To calibrate', said)
                self.assertEqual(self.rows(look, calibration='due')[0], {self.channel.code})
                self.assertEqual(self.rows(look, calibration='due', device=str(self.device.pk))[0], {self.channel.code})
        self.last(0)                                                    # calibrated: it is not among them any more
        for look in ('classic', 'next'):
            shown, said = self.rows(look, calibration='due')
            self.assertEqual(shown, set())
            self.assertNotIn('Calibration was due', said)

    def test_the_overview_counts_them_for_who_can_record_a_calibration(self):
        self.last(29)
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.groups.add(role('Sensor reader', 'view_channel'))
        for look in ('classic', 'next'):
            page = self.client.get(reverse('sensors:home'), {'ui': look})
            self.assertContains(page, 'Probes to calibrate')
            self.assertContains(page, f'{reverse(self.LIST)}?calibration=due')
        page = self.client.get(reverse('sensors:home'), {'ui': 'classic'})
        self.assertEqual([tile['count'] for tile in page.context['state_tiles'] if tile['key'] == 'calibration'], [1])
        self.client.force_login(reader)
        self.assertNotContains(self.client.get(reverse('sensors:home')), 'Probes to calibrate')

    def test_the_interval_is_set_on_the_calibration_tab_beside_the_calibrations(self):
        edit = reverse('sensors:channel_edit', args=[self.channel.pk])
        for value, stored in (('30', 30), ('', None)):
            answer = self.client.post(edit, self.posted('channel', self.channel, calibrate_every_days=value))
            self.assertEqual(answer.status_code, 302)
            self.channel.refresh_from_db()
            self.assertEqual(self.channel.calibrate_every_days, stored)
        entry = AuditLog.objects.filter(entity_id=str(self.channel.pk)).order_by('created_at').first()
        self.assertEqual(entry.changes, {'Calibrate every (days)': [None, '30']})
        for value in ('0', '3651'):
            answer = self.client.post(edit, self.posted('channel', self.channel, calibrate_every_days=value))
            self.assertEqual((answer.status_code, set(answer.context['form'].errors)), (200, {'calibrate_every_days'}))
        self.last(31)
        html = self.client.get(edit, {'ui': 'classic'}).content.decode()
        self.assertEqual(html.count('data-tab="calibration"'), 1)
        self.assertEqual(html.count('data-panel="calibration"'), 2)     # how often, and the calibrations under it
        self.assertIn('Calibration was due', html)
        self.assertIn('Calibration was due', self.client.get(edit, {'ui': 'next'}).content.decode())

    def test_the_database_holds_the_bounds(self):
        for days in (0, 3651):
            with self.subTest(days=days), self.assertRaises(IntegrityError), transaction.atomic():
                Channel.objects.filter(pk=self.channel.pk).update(calibrate_every_days=days)
