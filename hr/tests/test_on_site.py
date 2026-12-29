"""People on site, the list for an evacuation (suggestion D11; hr.read.on_site, hr.views.on_site): the names are the people the count
of On site now counts (hr.read.muster), at the same site; whoever may not read a name is told a number; the page says its moment
and what it cannot know, and every opening is in the read log."""
import re
from unittest import mock

from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import access
from core.models import AccessEvent
from farm.models import ProductionDepartment, Site

from .. import read, roles, services
from ..models import AttendanceRecord, Employee
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at


class OnSiteCase(PlanCase):
    """Wednesday 10:00: Ola (the lead's) and Ann are clocked in, Bob of the other lead since Monday, Kari is planned and is not."""
    NOON = at(WED, 10)

    def setUp(self):
        super().setUp()
        self.kari = employee('E-51', 'Lie', 'Kari')
        place(self.kari, self.dept_a)
        self.raw(WED, self.early)
        self.raw(WED, self.early, self.kari)
        for person, start in ((self.person, at(WED, 6)), (self.in_a, at(WED, 7)), (self.in_b, at(MON, 7))):
            self.clocked(start, person)

    def clocked(self, start, person, end=None):
        return AttendanceRecord.objects.create(employee=person, clock_in=start, clock_out=end, via='self')

    def seen(self, viewer, moment=None):
        """{site: (the names in, how many without a name, the names planned and not in, how many without)}."""
        found = read.on_site(viewer, moment or self.NOON)
        last = lambda rows: [row.employee.full_name.split()[-1] for row in rows]     # noqa: E731
        return {site.name: (last(site.here), site.here_unnamed, last(site.not_in), site.not_in_unnamed) for site in found.sites}

    def get(self, viewer, name='hr:production_on_site', **query):
        self.client.force_login(viewer)
        with mock.patch('django.utils.timezone.now', return_value=self.NOON):
            return self.client.get(reverse(name), query)


class TheListTests(OnSiteCase):
    def test_who_is_in_and_who_is_planned_and_not_in_and_the_forgotten_last(self):
        self.raw(WED, self.late, self.in_fin)                            # at other hours: nobody misses them now
        everyone = self.reader_of_all()
        self.assertEqual(self.seen(everyone), {'Bergen': (['Alfa', 'Haugland', 'Bravo'], 0, ['Lie'], 0)})
        bob = read.on_site(everyone, self.NOON).sites[0].here[-1]
        self.assertEqual((bob.presence, bob.since), ('forgotten', at(MON, 7)))

    def reader_of_all(self):
        return user('guard', 'view_attendancerecord', 'on_site_attendancerecord')

    def test_the_count_and_the_names_are_the_same_people_at_the_same_sites(self):
        """A night begun at the site a person moved from at midnight; a person of a department without a site; one whose last day
        is over; one placed nowhere: the count had read the first at the new site and the third at none."""
        annex = Site.objects.create(name='Annex', code='AN', timezone='UTC')
        there = ProductionDepartment.objects.create(site=annex, name='Annex hall', code='AN-H')
        mover, gone, nomad = employee('E-60', 'Mover'), employee('E-61', 'Gone'), employee('E-62', 'Nomad')
        place(mover, self.dept_a, until=TUE)
        place(mover, there, start=WED)
        place(gone, there)
        for person in (mover, gone):
            self.raw(TUE, self.night, person)
        services.leave_company(self.boss, gone, TUE)
        for person in (mover, gone, nomad):
            self.clocked(at(TUE, 22), person)
        moment, everyone = at(WED, 2), self.reader_of_all()
        AttendanceRecord.objects.filter(employee__in=[self.person, self.in_a]).delete()
        self.assertEqual({name: names for name, (names, *_rest) in self.seen(everyone, moment).items()},
                         {'Annex': ['Gone'], 'Bergen': ['Mover', 'Bravo'], 'Not placed': ['Nomad']})
        count, sites, _forgotten = read.muster(moment, 16)
        found = read.on_site(everyone, moment)
        self.assertEqual((count, dict(sites)), (found.count, {site.name: site.count for site in found.sites}))
        self.assertEqual((count, dict(sites)), (4, {'Annex': 1, 'Bergen': 2, 'Not placed': 1}))

    def test_whoever_is_clocked_in_is_counted_though_their_record_is_gone(self):
        Employee.objects.filter(pk=self.in_b.pk).update(is_deleted=True)
        self.assertEqual(read.muster(self.NOON, 16)[0], 3)
        self.assertEqual(read.on_site(self.reader_of_all(), self.NOON).count, 3)

    def test_the_queries_do_not_grow_with_the_people(self):
        viewer = self.reader_of_all()

        def cost(number):
            for n in range(number):
                person = employee(f'E-{7000 + 100 * number + n}', f'Many{n}')
                place(person, self.dept_a)
                self.raw(WED, self.early, person)
                if n % 2:
                    self.clocked(at(WED, 6), person)
            with CaptureQueriesContext(connection) as queries:
                read.on_site(viewer, self.NOON)
            return len(queries)
        cost(1)
        self.assertEqual(cost(3), cost(30))


class WhoseNamesTests(OnSiteCase):
    def test_a_lead_reads_the_names_of_their_people_and_the_others_as_a_number(self):
        self.assertEqual(self.seen(self.lead), {'Bergen': (['Alfa', 'Haugland'], 1, ['Lie'], 0)})
        self.assertEqual(self.seen(self.lead_b), {'Bergen': (['Bravo'], 2, [], 1)})

    def test_a_reader_of_the_schedule_alone_reads_the_same_names_and_a_worker_their_own(self):
        planner = user('planner', 'view_shiftassignment')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=planner)
        self.assertEqual(self.seen(planner), {'Bergen': (['Alfa', 'Haugland'], 1, ['Lie'], 0)})
        worker = user('worker', 'view_attendancerecord', 'view_shiftassignment', 'crew_shiftassignment')
        Employee.objects.filter(pk=self.in_a.pk).update(user=worker, first_name='', last_name='')
        found = read.on_site(worker, self.NOON).sites[0]
        self.assertEqual(([row.employee for row in found.here], found.here_unnamed, found.not_in, found.not_in_unnamed),
                         ([self.in_a], 2, [], 1))

    def test_every_name_is_a_right_of_its_own_that_no_role_holds(self):
        roles.create()
        name = 'on_site_attendancerecord'
        self.assertTrue(Permission.objects.filter(content_type__app_label='hr', codename=name).exists())
        self.assertFalse(Group.objects.filter(permissions__codename=name).exists())
        self.assertFalse(any(name in permission for preset in roles.PRESETS for permission in preset.permissions))
        self.assertIn(read.EVERY_NAME, {access.perm_name(permission) for permission in access.permissions()})
        self.assertEqual(access.implied({read.EVERY_NAME}), {read.EVERY_NAME, 'hr.view_attendancerecord'})

    def test_both_panels_show_the_whole_farm(self):
        self.clocked(at(WED, 8), self.in_fin)                            # the office's
        for name in ('hr:on_site', 'hr:production_on_site'):
            with self.subTest(name=name):
                self.assertContains(self.get(self.boss, name), '4 people clocked in')


class ThePageTests(OnSiteCase):
    def words(self, response):
        page = response.content.decode()
        page = page[page.index('<main'):page.index('</main>')]
        return ' '.join(re.sub(r'<[^>]+>', ' ', page).split())

    def test_it_says_its_moment_what_it_cannot_know_and_the_names_in_both_looks(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                said = self.words(self.get(self.lead, ui=look))
                for words in ('As it was at 04.03.2026 11:00 (Europe/Oslo)', '3 people clocked in', 'What this list cannot know',
                              'Someone who is here and did not clock in is not counted, nor are visitors and drivers.',
                              'Who is at another site today', 'Bergen 3 people clocked in · 04.03.2026 10:00',
                              'Ola Haugland', 'Ann Alfa', '04.03.2026 06:00',
                              '1 person clocked in without a name for you', 'Planned now, not clocked in',
                              '1 person: not known whether they are here', 'Kari Lie', 'Early 06:00–14:00'):
                    self.assertIn(words, said)
                self.assertNotIn('Bravo', said)

    def test_a_forgotten_clock_out_is_said_beside_the_name(self):
        said = self.words(self.get(self.lead_b))
        self.assertIn('Bob Bravo Nursery B 02.03.2026 07:00 Clock-out forgotten', said)
        self.assertIn('2 people clocked in without a name for you', said)

    def test_nobody_clocked_in_is_not_said_as_nobody_here(self):
        AttendanceRecord.objects.all().delete()
        self.assertIn('Nobody is clocked in here.', self.words(self.get(self.lead)))
        self.unplanned()
        self.assertIn('That does not mean that nobody is here.', self.words(self.get(self.lead)))

    def unplanned(self):
        from ..models import ShiftAssignment
        ShiftAssignment.objects.all().delete()

    def test_every_opening_is_in_the_read_log_and_no_copy_is_kept(self):
        self.assertEqual(self.get(self.lead)['Cache-Control'], 'no-store')
        self.get(user('guard', 'view_attendancerecord', 'on_site_attendancerecord'))
        self.assertEqual(list(AccessEvent.objects.order_by('id').values_list('user_name', 'kind', 'entity_type', 'entity_id', 'route')),
                         [(self.lead.username, 'view', 'attendance record', 'people on site, own people', 'hr:production_on_site'),
                          ('guard', 'view', 'attendance record', 'people on site, every name', 'hr:production_on_site')])

    def test_who_may_open_it_and_the_way_to_it(self):
        self.assertEqual(self.get(user('nobody', 'view_employee')).status_code, 403)
        self.assertFalse(AccessEvent.objects.exists())
        planner = user('planner', 'view_shiftassignment')
        ProductionDepartment.objects.filter(pk=self.dept_a.pk).update(manager=planner)
        address = f'href="{reverse("hr:production_on_site")}"'
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.get(planner, 'hr:production_shiftassignment_list', ui=look), address)
                self.assertNotContains(self.get(self.lead_b, 'hr:production_shiftassignment_list', ui=look), address)
                self.assertContains(self.get(self.lead_b, 'hr:production_today', ui=look), address)
        self.assertNotContains(self.get(planner), 'Back to Today')
        self.assertContains(self.get(self.lead_b), 'Back to Today')
