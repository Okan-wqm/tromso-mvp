"""The health controls of a site (LAW-16; akvakulturdriftsforskriften § 13, § 50, § 50a, § 62): visits were recorded as events and
nothing counted them against what the law asks for."""
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from django.urls import reverse

from core.models import AuditLog

from ..health import controls
from ..models import HealthControlRule, HealthEvent, Site, Tank
from ..stock.dates import shown_date
from .helpers import correction_window, role
from .test_health import HealthTestCase

MODAL = {'X-Modal': '1'}


class HeldFishTests(SimpleTestCase):
    """The most fish of the year, the days with fish until today, and the day they came, from the ledger's changes."""

    def held(self, *events, today=date(2026, 3, 31)):
        return controls._held_fish([(day, order, None, fish) for order, (day, fish) in enumerate(events)], today)

    def test_fish_held_over_the_new_year_count_from_its_first_day(self):
        came = date(2025, 11, 1)
        self.assertEqual(self.held((came, 1000)), (1000, 90, came))
        self.assertEqual(self.held((came, 1000), (date(2026, 2, 1), -400)), (1000, 90, came))

    def test_fish_that_left_count_the_days_they_were_there(self):
        self.assertEqual(self.held((date(2025, 11, 1), 1000), (date(2025, 12, 31), -1000)), (0, 0, None))
        self.assertEqual(self.held((date(2026, 1, 11), 500), (date(2026, 1, 20), -500)), (500, 10, None))
        self.assertEqual(self.held((date(2026, 1, 11), 500), (date(2026, 1, 20), -500), (date(2026, 3, 31), 200)),
                         (500, 11, date(2026, 3, 31)))
        self.assertEqual(self.held(), (0, 0, None))

    def test_a_change_after_the_day_asked_about_does_not_count(self):
        self.assertEqual(self.held((date(2026, 3, 1), 500), (date(2026, 4, 2), -500)), (500, 31, date(2026, 3, 1)))


class ControlsTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.bergen.pk).update(production_form='settefisk')
        self.bergen.refresh_from_db()
        self.user.groups.add(role('Sites and rules', 'view_site', 'view_healthcontrolrule', 'add_healthcontrolrule',
                                  'change_healthcontrolrule', 'delete_healthcontrolrule'))

    def visit(self, day, **fields):
        return HealthEvent.objects.create(site=self.bergen, date=day, kind='vet_visit', created_by=self.user, **fields)

    def year(self, fish, since=date(2025, 11, 1), on=date(2026, 9, 30)):
        with mock.patch.object(controls.stock_read, 'production_changes', return_value={self.bergen.pk: [(since, 0, None, fish)]}):
            return controls.of_sites([self.bergen], on=on)[self.bergen.pk]

    def of_form(self, form):
        self.bergen.production_form = form

    def test_the_sites_behind_are_those_of_a_form_a_rule_is_for(self):
        """What the Control centre counts (config.control), as the site's own line says it."""
        changes = {self.bergen.pk: [(date(2025, 11, 1), 0, None, 100000)]}
        with mock.patch.object(controls.stock_read, 'production_changes', return_value=changes), \
                mock.patch.object(controls, 'site_today', return_value=date(2026, 9, 30)):
            self.assertEqual(controls.behind(), [self.bergen])
            for month in range(1, 9):
                self.visit(date(2026, month, 5))
            self.assertEqual(controls.behind(), [])
            Site.objects.filter(pk=self.bergen.pk).update(production_form='other')
            self.assertEqual(controls.behind(), [])

    def test_the_year_is_counted_against_the_rule_of_the_form_and_the_fish(self):
        for month in range(1, 8):
            self.visit(date(2026, month, 5))
        self.visit(date(2026, 7, 5))                                    # two on one day are one
        self.visit(date(2025, 12, 30))                                  # last year's
        self.visit(date(2026, 8, 5), is_deleted=True, void_reason='typed twice', deleted_by=self.user)
        HealthEvent.objects.create(site=self.bergen, date=date(2026, 8, 6), kind='observation', created_by=self.user)
        found = self.year(100000)
        self.assertEqual((found.held, found.asked, found.by_now, found.behind), (7, 12, 8, True))
        self.assertEqual(found.said(), '7 of 12 this year · 8 should have been made by now; the last one was on 05.07.2026')
        for form, fish, asked in (('matfisk', 3000, None), ('matfisk', 3001, 4), ('matfisk', 49999, 4), ('matfisk', 50000, 6),
                                  ('matfisk', 1000000, 12), ('stamfisk', 49, 6), ('stamfisk', 50, 12), ('other', 100000, None)):
            with self.subTest(form=form, fish=fish):
                self.of_form(form)
                self.assertEqual(self.year(fish).asked, asked)
                self.assertEqual(self.year(fish).said(), f'7 of {asked} this year' + (
                    ' · 8 should have been made by now; the last one was on 05.07.2026' if asked == 12 else '') if asked else '')

    def test_fish_a_part_of_the_year_ask_for_fewer_and_an_unknown_form_says_so(self):
        found = self.year(1000, since=date(2026, 7, 2))                 # 183 of the year's 365 days
        self.assertEqual((found.asked, found.by_now), (6, 2))
        self.assertEqual(found.said(), '0 of 6 this year · 2 should have been made by now; none is recorded')
        self.of_form('')
        self.assertEqual(self.year(1000).said(), '0 this year. How many are asked for is not known: the site’s production form is '
                                                 'not set.')

    def test_the_sites_and_the_health_events_say_it_in_both_looks_to_who_may_read_the_events(self):
        self.stock(count=100000, weight='20', days_ago=5)
        self.visit(self.day(1))
        said = controls.of_sites([self.bergen])[self.bergen.pk].said()
        self.assertIn('this year', said)
        for name in ('farm:site_list', 'farm:healthevent_list'):
            for look in ('classic', 'next'):
                with self.subTest(name=name, look=look):
                    self.assertContains(self.client.get(reverse(name), {'ui': look}), said)
        other = get_user_model().objects.create_user('sites', password='x')
        other.groups.add(role('Sites only', 'view_site'))
        self.client.force_login(other)
        self.assertNotContains(self.client.get(reverse('farm:site_list'), {'ui': 'classic'}), 'this year')

    @correction_window(90)
    def test_a_live_delivery_says_how_old_the_last_one_is(self):
        self.stock(count=5000, weight='20', days_ago=40)
        def notes():
            return controls.before_delivery(Tank.objects.get(pk=self.t1.pk), self.today)      # its site as it is stored
        never = ('No health control at Bergen is recorded since its fish came: at least one is made before fish leave the site '
                 '(akvakulturdriftsforskriften § 13).')
        self.assertEqual(notes(), [never])
        self.visit(self.day(41))
        self.assertEqual(notes(), [never])
        self.visit(self.day(22))
        self.assertEqual(notes(), [f'The last health control at Bergen was on {shown_date(self.day(22))}. Before fish leave alive the '
                                   'last one is at most 21 days old (Akvakulturdriftsforskriften § 62).'])
        self.assertContains(self.client.get(reverse('farm:stock_delivery', args=[self.t1.pk]), headers=MODAL),
                            f'The last health control at Bergen was on {shown_date(self.day(22))}.')
        self.visit(self.day(21))
        self.assertEqual(notes(), [f'The last health control at Bergen was on {shown_date(self.day(21))}.'])
        self.assertNotContains(self.client.get(reverse('farm:stock_harvest', args=[self.t1.pk]), headers=MODAL), 'health control')

    def test_a_rule_is_added_changed_and_deleted_and_the_count_follows(self):
        self.of_form('matfisk')
        data = {'production_form': 'matfisk', 'from_fish': '500', 'per_year': '2', 'before_delivery_days': '30',
                'reference': 'Our own'}
        create = reverse('farm:healthcontrolrule_create')
        twice = self.client.post(create, {**data, 'from_fish': '3001'})
        self.assertContains(twice, 'This production form already has a rule from this number of fish.')
        self.assertEqual(self.year(600).asked, None)
        self.client.post(create, data)
        rule = HealthControlRule.objects.get(reference='Our own')
        self.assertEqual((rule.production_form, rule.from_fish, rule.per_year, rule.before_delivery_days), ('matfisk', 500, 2, 30))
        self.assertEqual(self.year(600).asked, 2)
        self.client.post(reverse('farm:healthcontrolrule_edit', args=[rule.pk]), {**data, 'per_year': '3',
                                                                                  'version': str(rule.version)})
        self.assertEqual(self.year(600).asked, 3)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('farm:healthcontrolrule_list'), {'ui': look}), 'at most 30 days old')
        self.client.post(reverse('farm:healthcontrolrule_delete', args=[rule.pk]), {'version': str(rule.version + 1)})
        self.assertEqual(self.year(600).asked, None)
        self.assertEqual(sorted(AuditLog.objects.filter(entity_type='health control rule').values_list('action', flat=True)),
                         ['create', 'delete', 'update'])
