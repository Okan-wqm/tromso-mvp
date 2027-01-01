"""HLT-LATE-1: what the Treatments list says of a course never depends on the other courses asked with it. For a person outside a
trial a course given in a tank that is the trial's today said which fish it holds only when another course on the same page had the
farm read; alone (a filter, one row) it said no fish were found, while fish of it that had been moved out stood under its
withdrawal in an open tank.

The farm: two tanks with fish of the farm's own, treated before a confidential trial took the tanks, fish of one of them moved out
before; a tank the trial has left with its own fish in it, treated since; an open tank where fish wait for each other; a course
without a medicine, a voided one, one whose medicine has no withdrawal, and the trial's own."""
import random
from datetime import timedelta
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import translation

from core import sealing
from farm import withdrawal_gate
from farm.health import withdrawal
from farm.models import Feed, FeedingRecord, Medicine, MedicineWithdrawal, Treatment
from farm.stock import services as stock_services
from farm.tests.helpers import going_on, stock_fish
from farm.tests.test_stock import make_unit

from .. import services
from ..models import ReplicateUnit
from . import world
from .test_batch_survival_sealed import build_past_cell

PAGES = 40


class CompanyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)                                     # X runs; its third tank, with fish of the open batch, has left it
        every = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *every)
        cls.overseer = world.person('overseer', *every, 'experiments.oversee_experiment')
        cls.left = cls.sealed_tanks[1]                           # left it yesterday, with the fish only X ever held in it
        with world.as_person(cls.lead):
            services.release_unit(cls.lead, cls.placements[1], cls.today - timedelta(days=1), 'Done', cls.experiment.version)
        cls.moved_out, cls.stayed, cls.open = (make_unit(code, cls.hall) for code in ('CX-1', 'CX-2', 'T-30'))
        cls.p, cls.q, cls.r = (stock_fish(cls.boss, unit, 600, '50', days_ago=20, species=cls.salmon)
                               for unit in (cls.moved_out, cls.stayed, cls.open))
        with withdrawal_gate.opened('test fixture: medicines and courses straight in the database'):
            cls.long = Medicine.objects.create(name='Long bath vet.', kind='lice', administration='bath', active_substance='azamethiphos',
                                               lice_report_code='AZAMETHIPHOS')
            MedicineWithdrawal.objects.create(medicine=cls.long, species=None, days=60)
            cls.courses = {name: cls.course(unit, ago, medicine, **fields) for name, unit, ago, medicine, fields in (
                ('moved out', cls.moved_out, 12, cls.long, {}), ('stayed', cls.stayed, 12, cls.long, {}),
                ('open', cls.open, 11, cls.long, {}), ('left', cls.left, 0, cls.long, {}),
                ('no medicine', cls.stayed, 13, None, {}), ('no withdrawal', cls.moved_out, 13, cls.medicine, {}),
                ('left, no withdrawal', cls.left, 0, cls.medicine, {}),
                ('voided', cls.stayed, 14, cls.long, {'is_deleted': True, 'void_reason': 'typed twice'}))}
            cls.in_feed = cls.course(cls.stayed, 15, cls.long, method='in_feed')
            cls.fed = FeedingRecord.objects.create(unit=cls.stayed, date=cls.in_feed.start_date, amount_kg=Decimal('1.5'), feed=(
                Feed.objects.create(name='Medicated 4', code='MD-4', feed_type='medicated', pellet_size_mm=Decimal(4))))
        going_on(stock_services.record_transfer, cls.boss, source=cls.moved_out, batch=cls.p, day=cls.today - timedelta(days=8),
                 legs=[(cls.open, 50)], reason='density')
        for unit in (cls.moved_out, cls.stayed):                 # X takes both tanks on its first day
            ReplicateUnit.objects.create(replicate=cls.replicates[1], unit=unit, from_on=cls.placements[2].from_on,
                                         until_on=cls.placements[0].until_on)

    @classmethod
    def course(cls, unit, ago, medicine, **fields):
        day = cls.today - timedelta(days=ago)
        fields.setdefault('method', 'bath' if medicine else 'thermal')
        course = Treatment.objects.create(medicine=medicine, reason='sea_lice', start_date=day, end_date=day, **fields)
        course.units.set([unit])
        return course

    def asked(self, user, pks):
        """{course id: its parts in words}, the courses read and asked for as a page does, as `user`."""
        with sealing.as_viewer(user), translation.override('en'):
            courses = list(Treatment.all_objects.filter(pk__in=pks).prefetch_related('units'))
            return {pk: [(part.code, part.where, part.units, part.held, part.shared, part.today,
                          part.withdrawal and (part.withdrawal.until, withdrawal.describe(part.withdrawal))) for part in parts]
                    for pk, parts in withdrawal.of_treatments(courses).items()}

    def rows(self, user, name):
        """The course `name` asked alone: [(batch, where, held, shared)]."""
        return [row[:2] + row[3:5] for row in self.asked(user, [self.courses[name].pk])[self.courses[name].pk]]

    def test_a_course_asked_alone_says_what_it_says_in_any_company(self):
        picked = random.Random(20270101)
        with sealing.system('a test: every course there is'):
            every = sorted(Treatment.all_objects.values_list('pk', flat=True), key=str)
        self.assertEqual(len(every), len(self.courses) + 2)                       # and the one in the feed, and X's own
        for user in (self.outsider, self.overseer, self.lead):
            alone = {}
            for pk in every:
                alone.update(self.asked(user, [pk]))
            for _page in range(PAGES):
                page = picked.sample(every, picked.randint(2, len(every)))
                found = self.asked(user, page)
                self.assertEqual(found, {pk: alone[pk] for pk in page if pk in alone}, user.get_username())
            self.assertEqual(len(alone), len(every) - (user == self.outsider))     # X's own is nobody's outside it

    def test_an_outsider_reads_of_their_own_fish_what_holds_them_and_of_the_trial_nothing(self):
        p, q, r = self.p.code, self.q.code, self.r.code
        for name, right in {
            'moved out': [(p, ('T-30',), True, False), (r, ('T-30',), True, True)],     # the fish left in the trial's tank are not there
            'stayed': [(q, (), False, False)],                                          # as fish that are nowhere any more
            'open': [(p, ('T-30',), True, True), (r, ('T-30',), True, False)],
            'left': [(self.second_batch.code, (self.left.code,), True, False)],        # whoever keeps the tank keeps its fish
            'no medicine': [(q, (), False, False)],
            'voided': [(q, (), False, False)],
        }.items():
            with self.subTest(course=name):
                self.assertEqual(sorted(self.rows(self.outsider, name)), sorted(right))

    def test_an_overseer_reads_where_all_of_them_are(self):
        p, q, r = self.p.code, self.q.code, self.r.code
        for name, right in {'moved out': [(p, ('CX-1', 'T-30'), True, False), (r, ('T-30',), True, True)],
                            'stayed': [(q, ('CX-2',), True, False)],
                            'left': [(self.second_batch.code, (self.left.code,), True, False)]}.items():
            with self.subTest(course=name):
                self.assertEqual(sorted(self.rows(self.overseer, name)), sorted(right))

    def test_the_courses_without_a_withdrawal_are_listed_of_the_fish_a_person_may_read(self):
        """What the page lists once their end is given up on (`unresolved`). Fish the trial left in a tank, treated there since, were
        a server error for a person outside it; and feed given under a course in a tank of the trial's today was said to have none."""
        def listed(user):
            with sealing.as_viewer(user):
                return {(batch.code, held.source.pk) for batch, held in withdrawal.without_a_rule(self.today)}
        theirs, left = (self.p.code, self.courses['no withdrawal'].pk), (self.second_batch.code, self.courses['left, no withdrawal'].pk)
        self.assertEqual(listed(self.outsider), {theirs, left})
        self.assertLessEqual({theirs, left}, listed(self.overseer))
        self.assertNotIn((self.q.code, self.fed.pk), listed(self.overseer))

    def test_the_page_says_it_whatever_its_filters_leave(self):
        client = Client()
        client.force_login(self.outsider)
        course = self.courses['moved out']
        for look in ('classic', 'next'):
            for query in ({}, {'from': course.start_date.isoformat(), 'to': course.end_date.isoformat(), 'medicine': self.long.pk},
                          {'batch': self.p.pk}, {'show': 'withdrawal'}):
                with self.subTest(look=look, query=query), translation.override('en'):
                    page = client.get(reverse('farm:treatments'), {**query, 'ui': look})
                    self.assertContains(page, self.p.code)
                    self.assertIn(course.pk, [row['treatment'].pk for row in page.context['rows']])
                    for hidden in ('CX-1', 'CX-2', self.sealed_batch.code):
                        self.assertNotContains(page, hidden)
