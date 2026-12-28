"""The health controls of a site count every visit (LAW-16; akvakulturdriftsforskriften § 50): one of a confidential cell left out
would call the site behind when it is not. The count said the day of the last one to everyone, a visit inside the cell among
them, whose event is on no list of a person outside it. The number is said to everyone; the day of a visit they may not read is
not, and that some are there is."""
from datetime import timedelta
from unittest import mock

from django.test import TestCase

from core import sealing
from farm.health import controls
from farm.models import HealthEvent, Site
from farm.stock.dates import shown_date

from ..models import Member
from . import world
from .test_batch_survival_sealed import page

SOME = 'some of them in confidential work that is not shared with you'


class SealedVisitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        Site.objects.filter(pk=cls.site.pk).update(production_form='stamfisk')      # 12 a year from 50 fish on
        cls.site.refresh_from_db()
        cls.last = cls.today                                            # a visit of this year on every day of the year
        cls.visit(cls.last, cls.sealed_tanks[0])

    @classmethod
    def visit(cls, day, unit):
        event = HealthEvent.objects.create(site=cls.site, date=day, kind='vet_visit', created_by=cls.boss)
        event.units.set([unit])
        return event

    def of_site(self, user):
        """The site's controls as `user` reads them, its fish there the whole year."""
        since = [(self.today - timedelta(days=400), 0, None, 1000)]
        with mock.patch.object(controls.stock_read, 'production_changes', return_value={self.site.pk: since}), \
                sealing.as_viewer(user):
            return controls.of_sites([self.site])[self.site.pk]

    def test_the_number_is_the_same_for_everyone_and_the_hidden_day_is_not_said(self):
        outside, member = self.of_site(self.outsider), self.of_site(self.member)
        self.assertEqual((outside.held, outside.asked, outside.by_now, outside.behind),
                         (member.held, member.asked, member.by_now, member.behind))
        self.assertIn(SOME, outside.said())
        self.assertNotIn(shown_date(self.last), outside.said())
        self.assertNotIn(SOME, member.said())
        if member.behind:                                               # from February on: the site has made one of twelve
            self.assertIn(f'the last one was on {shown_date(self.last)}', member.said())
        with sealing.system('a test: what the system reads'):
            self.assertEqual(controls.of_sites([self.site])[self.site.pk].unread, False)

    def test_a_visit_everyone_may_read_the_same_day_says_the_day(self):
        self.visit(self.last, self.open_tank)
        outside = self.of_site(self.outsider)
        self.assertEqual((outside.unread, outside.last_unread), (False, False))
        self.assertEqual(outside.said(), self.of_site(self.member).said())

    def test_neither_the_sites_nor_the_health_events_say_it_in_either_look(self):
        for name in ('farm:site_list', 'farm:healthevent_list'):
            for look in ('classic', 'next'):
                with self.subTest(name=name, look=look):
                    self.assertIn(SOME, page(self, self.outsider, name, look))
                    self.assertNotIn(SOME, page(self, self.member, name, look))

    def test_a_live_delivery_is_told_its_age_against_the_rule_and_not_its_day(self):
        def notes(user, day):
            with sealing.as_viewer(user):
                return ' '.join(controls.before_delivery(self.open_tank, day))
        Site.objects.filter(pk=self.site.pk).update(production_form='settefisk')    # at most 21 days before a delivery
        self.open_tank.refresh_from_db()
        late = self.last + timedelta(days=22)
        self.assertEqual(notes(self.outsider, self.today), 'The last health control at Bergen is in confidential work that is not '
                                                           'shared with you.')
        self.assertEqual(notes(self.outsider, late),
                         'The last health control at Bergen is more than 21 days old, and in confidential work that is not shared '
                         'with you. Before fish leave alive the last one is at most 21 days old (Akvakulturdriftsforskriften § 62).')
        for day in (self.today, late):
            self.assertIn(f'was on {shown_date(self.last)}', notes(self.member, day))
