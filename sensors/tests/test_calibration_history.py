"""A channel's calibrations are a history that grows for as long as the probe is used (core.crud.RowHistory): there is no
number of them at which the next cannot be recorded, a save sends and writes the newest few alone, the older ones stay as
they are and are read page by page, and two that begin at the same moment are refused whichever of them is shown."""
import re
from datetime import UTC, datetime, timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse

from core.crud import RowHistory
from core.models import AuditLog
from farm.tests.helpers import rows_data
from sensors.forms import CalibrationFormSet
from sensors.models import Calibration
from sensors.resources import ChannelCalibrations

from .test_pages import PagesCase

FIRST = datetime(2023, 1, 2, 7, tzinfo=UTC)                     # the site's clock is UTC (SensorsCase)


class CalibrationHistoryTests(PagesCase):
    def setUp(self):
        super().setUp()
        self.earlier = get_user_model().objects.create_user('earlier', 'earlier@example.com', 'x')
        self.address = reverse('sensors:channel_calibrations', args=[self.channel.pk])

    def years(self, weeks):
        """A calibration every week, as somebody else recorded them."""
        Calibration.objects.bulk_create([
            Calibration(channel=self.channel, valid_from=FIRST + timedelta(weeks=week), gain=1 + week / 1000, offset=0,
                        performed_by=f'Week {week}', created_by=self.earlier) for week in range(weeks)])
        return list(self.stored())

    def stored(self):
        return Calibration.objects.filter(channel=self.channel).order_by('valid_from')

    def shown(self):
        """The rows of the Calibration tab as a person sends them back."""
        rows = self.client.get(reverse('sensors:channel_edit', args=[self.channel.pk])).context['calibrations']
        return rows, [{**{name: '' if form[name].value() is None else form[name].value()
                          for name in ('valid_from', 'gain', 'offset', 'performed_by', 'note')},
                       'id': str(form.instance.pk), 'channel': str(self.channel.pk)} for form in rows.initial_forms]

    def send(self, rows, initial):
        return self.client.post(self.address, {**rows_data('calibrations', rows, initial=initial, record=self.channel)})

    def new(self, moment, **fields):
        return {'valid_from': f'{moment:%Y-%m-%d %H:%M}', 'gain': '1.5', 'offset': '0', 'performed_by': 'Kari', 'note': '',
                'id': '', 'channel': str(self.channel.pk), **fields}

    def test_the_next_calibration_is_recorded_however_many_there_are(self):
        before = self.years(CalibrationFormSet.max_num + 60)
        rows, sent = self.shown()
        self.assertEqual([form.instance.pk for form in rows.initial_forms], [row.pk for row in before[-RowHistory.recent:]])
        response = self.send([*sent, self.new(datetime(2028, 6, 1, 8))], len(sent))
        self.assertIn(response.status_code, (204, 302), response.context and response.context['calibrations'].errors)
        after = list(self.stored())
        self.assertEqual([(row.pk, row.gain, row.performed_by, row.created_by) for row in after[:-1]],
                         [(row.pk, row.gain, row.performed_by, row.created_by) for row in before])
        self.assertEqual((after[-1].gain, after[-1].performed_by, after[-1].created_by), (1.5, 'Kari', self.keeper))
        entry = AuditLog.objects.filter(entity_id=str(self.channel.pk), action='update').latest('created_at')
        self.assertEqual(entry.changes['Calibrations'], [None, '2028-06-01 08:00 UTC: × 1.5 + 0.0 (Kari)'])

    def test_the_newest_are_corrected_and_removed_and_nothing_else_is_written(self):
        before = self.years(RowHistory.recent + 5)
        _rows, sent = self.shown()
        sent[-1]['gain'], sent[-2]['DELETE'] = '2', True
        self.assertIn(self.send(sent, len(sent)).status_code, (204, 302))
        after = list(self.stored())
        self.assertEqual([row.pk for row in after[:-1]], [row.pk for row in before[:-2]])
        self.assertEqual((after[-1].valid_from, after[-1].gain, after[-1].created_by),
                         (before[-1].valid_from, 2.0, self.keeper))
        [was, now] = AuditLog.objects.filter(entity_id=str(self.channel.pk)).latest('created_at').changes['Calibrations']
        self.assertEqual((was.count('UTC'), now.count('UTC')), (2, 1))

    def test_one_entered_with_a_wrong_old_day_is_there_to_correct(self):
        before = self.years(RowHistory.recent + 5)
        _rows, sent = self.shown()
        self.assertIn(self.send([*sent, self.new(datetime(2022, 6, 1, 8))], len(sent)).status_code, (204, 302))
        rows, sent = self.shown()
        self.assertEqual(sent[0]['performed_by'], 'Kari')                   # the oldest of all, and the last one entered
        self.assertIn(f'The newest {RowHistory.recent + 1} are here', rows.older['text'])
        sent[0]['valid_from'] = '2028-06-01 08:00'
        self.assertIn(self.send(sent, len(sent)).status_code, (204, 302))
        self.assertEqual([row.pk for row in self.stored()][:-1], [row.pk for row in before])
        self.assertEqual(self.stored().last().valid_from, datetime(2028, 6, 1, 8, tzinfo=UTC))

    def test_two_at_the_same_moment_are_refused_whether_the_other_is_shown_or_not(self):
        before = self.years(RowHistory.recent + 5)
        _rows, sent = self.shown()
        for other in (before[0], before[-1]):
            with self.subTest(other=other.performed_by):
                response = self.send([*sent, self.new(other.valid_from)], len(sent))
                self.assertContains(response, 'Two calibrations start at the same moment.')
        self.assertEqual(self.stored().count(), len(before))
        # one marked for removal gives its moment to the row that replaces it
        sent[-1]['DELETE'] = True
        self.assertIn(self.send([*sent, self.new(before[-1].valid_from)], len(sent)).status_code, (204, 302))
        self.assertEqual(self.stored().last().gain, 1.5)

    def test_an_older_row_is_not_changed_by_naming_it(self):
        before = self.years(RowHistory.recent + 5)
        _rows, sent = self.shown()
        sent[0] |= {'id': str(before[0].pk), 'gain': '9'}
        self.assertEqual(self.send(sent, len(sent)).status_code, 200)
        self.assertEqual(list(self.stored().values_list('pk', 'gain')), [(row.pk, row.gain) for row in before])

    def test_a_list_opened_before_somebody_elses_calibration_is_said_to_be_old(self):
        self.years(RowHistory.recent + 5)
        _rows, sent = self.shown()
        mine = rows_data('calibrations', [*sent, self.new(datetime(2028, 6, 2, 8))], initial=len(sent), record=self.channel)
        self.send([*sent, self.new(datetime(2028, 6, 1, 8))], len(sent))
        answer = self.client.post(self.address, mine, follow=True)
        self.assertIn('changed', ' '.join(str(message) for message in answer.context['messages']))
        self.assertEqual(self.stored().count(), RowHistory.recent + 6)

    def test_all_of_them_are_read_page_by_page_and_the_tab_says_where(self):
        before = self.years(ChannelCalibrations.PAGE + 20)
        page, read = (reverse(f'sensors:channel_{name}', args=[self.channel.pk]) for name in ('edit', 'detail'))
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                text = self.client.get(page, {'ui': look}).content.decode()
                self.assertIn(f'Read all {len(before)}', text)
                self.assertIn(read, text)
                seen = []
                for number in (1, 2):
                    text = self.client.get(read, {'page': number, 'ui': look}).content.decode()
                    seen += [int(week) for week in re.findall(r'Week (\d+)\b', text)]
                self.assertEqual(seen, [week for week in reversed(range(len(before)))])
                self.assertIn(f'{read}?page=1', text)

    def test_a_short_history_is_shown_whole(self):
        self.years(3)
        rows, sent = self.shown()
        self.assertEqual((len(sent), rows.older), (3, None))
        self.assertNotContains(self.client.get(reverse('sensors:channel_detail', args=[self.channel.pk])), 'list-pager')
