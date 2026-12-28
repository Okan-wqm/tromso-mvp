"""Norway's public holidays of a year added in one go (hr.norway, hr.resources.scheduling.NorwayHolidaysView): worked out
from the calendar, shown with a tick each before anything is saved, what is in the list already left as it is."""
from datetime import date, datetime, timezone as utc
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import AuditLog
from core.testing import DialogPages, FrozenClock

from .. import norway
from ..models import Holiday
from .helpers import HrTestCase, user

URL = 'hr:holiday_norway'


class TheCalendarTests(TestCase):
    def test_easter_sunday_by_the_printed_tables(self):
        for day in ((1961, 4, 2), (2000, 4, 23), (2008, 3, 23), (2024, 3, 31), (2025, 4, 20), (2026, 4, 5), (2027, 3, 28),
                    (2028, 4, 16), (2029, 4, 1), (2030, 4, 21), (2038, 4, 25), (2049, 4, 18), (2076, 4, 19)):
            with self.subTest(year=day[0]):
                self.assertEqual(norway.easter(day[0]), date(*day))

    def test_the_twelve_days_of_2026(self):
        self.assertEqual([(f'{day:%d.%m}', name) for day, name in norway.public_holidays(2026)], [
            ('01.01', 'New Year’s Day'), ('02.04', 'Maundy Thursday'), ('03.04', 'Good Friday'), ('05.04', 'Easter Sunday'),
            ('06.04', 'Easter Monday'), ('01.05', 'Labour Day'), ('14.05', 'Ascension Day'), ('17.05', 'Constitution Day'),
            ('24.05', 'Whit Sunday'), ('25.05', 'Whit Monday'), ('25.12', 'Christmas Day'),
            ('26.12', 'Second Day of Christmas')])

    def test_two_on_one_day_are_one_holiday_with_both_names(self):
        self.assertEqual(dict(norway.public_holidays(2027))[date(2027, 5, 17)], 'Constitution Day, Whit Monday')
        self.assertEqual(len(norway.public_holidays(2027)), 11)


class NorwayCase(FrozenClock, HrTestCase):
    NOW = datetime(2026, 4, 20, 12, tzinfo=utc.utc)               # Easter is over, 1 May is to come

    def setUp(self):
        super().setUp()
        self.user = user('boss', 'view_holiday', 'add_holiday', 'change_holiday', 'delete_holiday')
        self.client.force_login(self.user)

    def form(self, year=None):
        if year is None:
            return self.client.get(reverse(URL)).context['form']
        return self.client.post(reverse(URL), {'year': year, '_draft': 'year'}).context['form']

    def add(self, year, *days):
        return self.client.post(reverse(URL), {'year': year, 'days': [f'{year}-{day}' for day in days]}, follow=True)


class ShownFirstTests(NorwayCase):
    def test_the_days_to_come_are_ticked_and_nothing_is_saved_by_looking(self):
        form = self.form()
        self.assertEqual(form.shown_year, 2026)
        self.assertEqual(form.initial['days'], ['2026-05-01', '2026-05-14', '2026-05-17', '2026-05-24', '2026-05-25',
                                                '2026-12-25', '2026-12-26'])
        labels = dict(form.fields['days'].widget.choices)
        self.assertEqual(labels['2026-04-03'], '03.04.2026 Friday: Good Friday (already gone)')
        self.assertEqual(labels['2026-05-17'], '17.05.2026 Sunday: Constitution Day')
        self.assertFalse(Holiday.all_objects.exists())

    def test_another_year_draws_its_own_days_and_saves_nothing(self):
        form = self.form(2027)
        self.assertEqual((form.shown_year, len(form.initial['days'])), (2027, 11))
        self.assertIn('2027-03-28', form.initial['days'])
        self.assertFalse(Holiday.all_objects.exists())

    def test_what_is_in_the_list_is_named_and_not_offered_and_a_day_taken_away_is_not_ticked(self):
        Holiday.objects.create(day=date(2026, 12, 25), name='Our Christmas')
        Holiday.objects.create(day=date(2026, 5, 1), name='First of May').soft_delete(self.user)
        page = self.client.get(reverse(URL))
        form = page.context['form']
        self.assertContains(page, '25.12.2026 Our Christmas')
        self.assertNotIn('2026-12-25', dict(form.fields['days'].widget.choices))
        self.assertEqual(dict(form.fields['days'].widget.choices)['2026-05-01'], '01.05.2026 Friday: Labour Day (taken away before)')
        self.assertNotIn('2026-05-01', form.initial['days'])

    def test_a_holiday_of_one_site_leaves_the_day_open_for_every_site(self):
        from farm.models import Site
        Holiday.objects.create(day=date(2026, 5, 1), name='Local', site=Site.objects.create(name='Bergen', code='BG'))
        self.assertIn('2026-05-01', self.form().initial['days'])

    def test_a_year_that_is_whole_says_so_and_the_next_one_is_shown_first(self):
        for day, name in norway.public_holidays(2026):
            Holiday.objects.create(day=day, name=name)
        self.assertEqual(self.form().shown_year, 2027)
        page = self.client.post(reverse(URL), {'year': 2026, '_draft': 'year'})
        self.assertContains(page, 'Every public holiday of 2026 is in the list.')
        self.assertContains(page, 'data-variant="primary" disabled')


class SavedTests(NorwayCase):
    def test_the_ticked_days_are_holidays_of_every_site_and_each_is_in_the_log(self):
        page = self.add(2027, '05-17', '12-25')
        self.assertContains(page, '2 holidays added.')
        self.assertEqual(list(Holiday.objects.values_list('day', 'name', 'site', 'created_by', 'updated_by')), [
            (date(2027, 5, 17), 'Constitution Day, Whit Monday', None, self.user.pk, self.user.pk),
            (date(2027, 12, 25), 'Christmas Day', None, self.user.pk, self.user.pk)])
        self.client.post(reverse('hr:holiday_create'), {'day': '2027-12-24', 'name': 'Christmas Eve', 'site': ''})
        typed, *added = AuditLog.objects.filter(entity_type=AuditLog.objects.first().entity_type).order_by('-created_at')
        self.assertEqual(len(added), 2)
        for entry in added:
            self.assertEqual((entry.action, entry.user_name, sorted(entry.changes)),
                             (typed.action, typed.user_name, sorted(typed.changes)))

    def test_the_same_form_sent_twice_adds_nothing_and_leaves_the_first_as_it_is(self):
        self.add(2027, '12-25')
        Holiday.objects.update(name='Our Christmas')
        page = self.add(2027, '12-25')
        self.assertContains(page, 'These days are holidays already: nothing was added.')
        self.assertEqual([holiday.name for holiday in Holiday.objects.all()], ['Our Christmas'])
        self.assertContains(self.add(2027, '12-25', '12-26'), '1 holiday added.')

    def test_none_ticked_another_years_day_and_no_public_holiday_are_refused(self):
        for days, words in (([], 'Tick at least one day.'), (['2026-12-25'], 'The list was drawn for another year.'),
                            (['2027-12-24'], 'The list was drawn for another year.')):
            with self.subTest(days=days):
                answer = self.client.post(reverse(URL), {'year': 2027, 'days': days})
                self.assertEqual(answer.status_code, 422)
                self.assertContains(answer, words, status_code=422)
        self.assertFalse(Holiday.objects.exists())

    def test_all_or_none(self):
        made = Holiday.objects.create

        def second_fails(**values):
            if values['day'].month == 12:
                raise IntegrityError
            return made(**values)
        with mock.patch.object(type(Holiday.objects), 'create', side_effect=second_fails):
            answer = self.client.post(reverse(URL), {'year': 2027, 'days': ['2027-05-17', '2027-12-25']})
        self.assertContains(answer, 'at the same time', status_code=422)
        self.assertFalse(Holiday.objects.exists())

    def test_only_who_may_add_a_holiday(self):
        self.assertContains(self.client.get(reverse('hr:holiday_list')), reverse(URL))
        self.client.force_login(user('reader', 'view_holiday'))
        self.assertNotContains(self.client.get(reverse('hr:holiday_list')), reverse(URL))
        self.assertEqual(self.client.get(reverse(URL)).status_code, 403)
        self.assertEqual(self.client.post(reverse(URL), {'year': 2027, 'days': ['2027-05-17']}).status_code, 403)
        self.assertFalse(Holiday.objects.exists())


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class BothLooksTests(DialogPages, FrozenClock, TestCase):
    NOW = NorwayCase.NOW

    def setUp(self):
        self.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.client.force_login(self.signed_in)

    def test_the_new_page_says_everything_the_classic_dialog_says(self):
        Holiday.objects.create(day=date(2026, 12, 25), name='Our Christmas')
        props = self.assert_dialog_says_all('holiday-norway', reverse(URL), keep=())
        fields = {field['name']: field for tab in props['form']['tabs'] for part in tab['fieldsets'] for field in part['fields']}
        self.assertEqual([name for name in fields if name in ('year', 'days')], ['year', 'days'])
        self.assertEqual(fields['days']['widget']['kind'], 'checks')

    def test_the_link_is_on_the_list_in_both_looks(self):
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('hr:holiday_list'), {'ui': look}), f'href="{reverse(URL)}"')
