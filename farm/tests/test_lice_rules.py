"""Setup › Reference data › Sea-lice limits (LAW-14, F8): what a site's counts are judged by is on file, not in the code. The
regulation's rows, a decision in place of an area's, the farm's own stricter value beside it, and no row at all."""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog
from ..health import lice
from ..models import LiceRule, Site
from .helpers import role
from .test_lice_weeks import LiceWeeksTestCase

LIMIT, SAMPLE = LiceRule.Kind.LIMIT, LiceRule.Kind.SAMPLE


def asked(value, own=None, decision=None):
    return lice.Asked(value=Decimal(value) if value is not None else None, decision=decision,
                      own=Decimal(own) if own is not None else None)


class RulesTests(TestCase):
    """What holds in a week. ISO week 18 of 2027 is Monday 3 May to Sunday 9 May; the south's limit is 0.2 there, 0.5 in
    week 30 (26 July to 1 August)."""

    def setUp(self):
        self.site = self.at_sea('Fjord', 'FJ')

    def at_sea(self, name, code):
        return Site.objects.create(name=name, code=code, type=Site.Type.SEA_CAGE, lice_area='south', latitude=61, longitude=5)

    def rule(self, value, kind=LIMIT, **fields):
        made = LiceRule(kind=kind, site=self.site, value=Decimal(value), **fields)
        made.full_clean()
        made.save()
        return made

    def limit(self, week, year=2027, site=None):
        return lice.Rules.load().limit(site or self.site, year, week)

    def test_the_sites_own_limit_is_said_beside_the_regulations_and_never_instead_of_it(self):
        self.rule('0.3')
        self.assertEqual(self.limit(30), asked('0.5', own='0.3'))
        self.assertEqual(self.limit(18), asked('0.2'))                       # the regulation asks for more that week
        self.assertEqual(self.limit(30, site=self.at_sea('Sound', 'SO')), asked('0.5'))

    def test_a_decision_stands_in_place_of_the_areas_only_in_the_weeks_it_covers_whole(self):
        decided = self.rule('1.0', in_place=True, valid_from=date(2027, 5, 5), valid_to=date(2027, 7, 29),
                            reference='Permission 2027/118')
        self.assertEqual(self.limit(19), asked('1.0', decision=decided))
        self.assertEqual(self.limit(18), asked('0.2'))                       # from the Wednesday: both hold, the strictest counts
        self.assertEqual(self.limit(30), asked('0.5'))                       # to the Thursday
        self.assertEqual(self.limit(31), asked('0.5'))                       # ended
        self.assertEqual(self.limit(19, year=2026), asked('0.2'))            # before it

    def test_a_stricter_decision_counts_from_its_first_day(self):
        decided = self.rule('0.1', in_place=True, valid_from=date(2027, 5, 5), reference='Zone 3, 2027')
        self.assertEqual(self.limit(18), asked('0.1', decision=decided))
        self.assertEqual(self.limit(17), asked('0.2'))

    def test_a_larger_sample_of_the_sites_own(self):
        self.rule('15', kind=SAMPLE)
        rules = lice.Rules.load()
        self.assertEqual([(rules.sample(self.site, 2027, week).value, rules.sample(self.site, 2027, week).own)
                          for week in (13, 14)], [(10, 15), (20, None)])

    def test_with_no_row_on_file_nothing_is_judged(self):
        LiceRule.objects.filter(kind=LIMIT).delete()
        self.assertEqual(self.limit(30), asked(None))
        self.assertFalse(lice.over(Decimal(9), self.limit(30).value))

    def refused(self, field, value='0.3', **fields):
        with self.assertRaises(ValidationError) as refused:
            self.rule(value, **fields)
        self.assertEqual(list(refused.exception.message_dict), [field])

    def test_what_a_rule_must_say(self):
        self.refused('value', '0.5')                                                    # never stricter than the area's
        self.refused('in_place', '1.0', in_place=True, reference='Permission')          # from which day?
        self.refused('in_place', '1.0', in_place=True, valid_from=date(2027, 5, 5))     # whose decision?
        self.refused('site', area='south')                                              # of an area or of a site
        self.refused('value', '12.5', kind=SAMPLE)
        self.rule('0.3', first_week=22, last_week=53)
        for wrong in ({'area': 'south'}, {'in_place': True}, {'first_week': 20, 'last_week': 10}, {'value': 0},
                      {'valid_from': date(2027, 5, 5), 'valid_to': date(2027, 5, 1)}, {'kind': SAMPLE, 'value': Decimal('0.5')}):
            with self.subTest(wrong=wrong), self.assertRaises(IntegrityError), transaction.atomic():
                LiceRule.objects.create(**{'kind': LIMIT, 'site': self.site, 'value': Decimal('0.3'), **wrong})


class PageTests(LiceWeeksTestCase):
    """The tab, and what the sea-lice page says of a site with a rule of its own."""

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Lice keeper', 'view_licerule', 'add_licerule', 'change_licerule', 'delete_licerule'))

    def values(self, **changed):
        return {'kind': 'limit', 'area': '', 'site': str(self.bergen.pk), 'first_week': '1', 'last_week': '53', 'value': '0.09',
                'valid_from': '', 'valid_to': '', 'reference': 'Set by the farm', 'version': '1', **changed}

    def cells(self):
        [row] = props_of(self.page(ui='next').content.decode(), 'list-page')['sections'][0]['rows']
        return row

    def test_a_rule_is_added_changed_and_deleted_and_the_sea_lice_page_follows(self):
        self.counted(self.t1, 1)                                             # 2 adult females on 20 fish: 0.10
        self.assertNotIn('own limit', str(self.cells()))
        saved = self.client.post(reverse('farm:licerule_create'), self.values())
        self.assertEqual(saved.status_code, 302, saved.context and saved.context['form'].errors)
        rule = LiceRule.objects.get(site=self.bergen)
        self.assertEqual((rule.kind, rule.value, rule.reference, rule.created_by), ('limit', Decimal('0.09'), 'Set by the farm',
                                                                                    self.user))
        row = self.cells()
        self.assertEqual(row['status'], 'warning')
        self.assertIn('Over the site’s own limit', str(row['cells']['adult']))
        self.assertIn('The site’s own limit: 0.09', str(row['cells']['limit']))
        old = self.page(ui='classic').content.decode()
        self.assertIn('Over the site’s own limit', old)
        self.assertNotIn('Over the limit', old)
        self.assertEqual(self.client.post(reverse('farm:licerule_edit', args=[rule.pk]), self.values(value='0.2')).status_code, 302)
        self.assertNotIn('Over the site’s own limit', str(self.cells()))
        self.assertEqual(self.client.post(reverse('farm:licerule_delete', args=[rule.pk]), {'version': '2'}).status_code, 302)
        self.assertNotIn('own limit', str(self.cells()))
        self.assertEqual(sorted(AuditLog.objects.filter(entity_type='sea-lice limit').values_list('action', flat=True)),
                         ['create', 'delete', 'update'])

    def test_a_week_with_no_limit_on_file_says_so_in_both_looks(self):
        self.counted(self.t1, 1, females=40)
        LiceRule.objects.all().delete()
        said = 'No limit is on file for this week: Setup › Reference data › Sea-lice limits.'
        self.assertIn(said, str(self.cells()['cells']['limit']))
        self.assertContains(self.page(ui='classic'), said)
        self.assertNotContains(self.page(ui='classic'), 'Over the limit')
