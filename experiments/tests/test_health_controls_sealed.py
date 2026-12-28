"""The health controls of a site (LAW-16; akvakulturdriftsforskriften § 50) and a confidential trial there: a visit of the vet to the
trial's tank and the trial's fish were counted for everyone, and the day of the last visit said, so a person outside the trial read
that a hidden trial was there. They are told what the visits and the fish they may read come to, as if the trial were not there;
whoever may read all of it (the trial's team, a holder of Oversee) is told the whole."""
from django.test import TestCase

from core import sealing
from farm.health import controls
from farm.models import HealthEvent, Site, Tank
from farm.stock.dates import shown_date

from ..models import Member
from . import world
from .test_batch_survival_sealed import page


class SealedVisitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        Site.objects.filter(pk=cls.site.pk).update(production_form='stamfisk')      # 12 a year from 50 fish on
        cls.site.refresh_from_db()
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        cls.overseer = world.person('overseer', *rights, 'experiments.oversee_experiment')

    def of_site(self, user):
        with sealing.as_viewer(user):
            return controls.of_sites([self.site])[self.site.pk]

    def notes(self, user, day):
        with sealing.as_viewer(user):
            return ' '.join(controls.before_delivery(Tank.objects.get(pk=self.open_tank.pk), day))

    def with_the_trial(self):
        world.build_sealed(self, mixed=False)
        world.build_sealed_visit(self)
        Member.objects.create(experiment=self.experiment, user=self.member)

    def test_the_trial_makes_no_difference_to_an_outsider_and_its_readers_are_told_the_whole(self):
        before, note = self.of_site(self.outsider), self.notes(self.outsider, self.today)
        self.assertEqual(before.held, 0)
        self.with_the_trial()
        self.assertEqual(self.of_site(self.outsider), before)
        self.assertEqual(self.notes(self.outsider, self.today), note)
        for reader in (self.member, self.overseer):
            with self.subTest(reader=reader.get_username()):
                whole = self.of_site(reader)
                self.assertEqual((whole.held, whole.last), (1, self.today))
                self.assertIn(f'was on {shown_date(self.today)}', self.notes(reader, self.today))
        for look in ('classic', 'next'):
            for name in ('farm:site_list', 'farm:healthevent_list'):
                with self.subTest(name=name, look=look):
                    self.assertIn(before.said().split(' · ')[0], page(self, self.outsider, name, look))
                    self.assertIn(self.of_site(self.member).said().split(' · ')[0], page(self, self.member, name, look))

    def test_a_unit_with_a_line_an_outsider_may_not_read_is_left_out_whole(self):
        """A count made from the lines they may read alone would be a wrong one."""
        self.with_the_trial()
        from farm.stock import read as stock_read
        with sealing.as_viewer(self.outsider):
            self.assertEqual(stock_read.partly_hidden([self.site.pk]), {tank.pk for tank in self.sealed_tanks[:2]})
        for reader in (self.member, self.overseer):
            with sealing.as_viewer(reader):
                self.assertEqual(stock_read.partly_hidden([self.site.pk]), set())

    def test_a_visit_everyone_may_read_counts_for_everyone(self):
        self.with_the_trial()
        visit = HealthEvent.objects.create(site=self.site, date=self.today, kind='vet_visit', created_by=self.boss)
        visit.units.set([self.open_tank])
        self.assertEqual(self.of_site(self.outsider).held, 1)
        self.assertEqual(self.of_site(self.member).held, 1)                         # two on one day are one
