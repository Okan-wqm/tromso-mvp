"""People on site, the list for an evacuation (suggestion D11; hr.read.on_site, hr.views.on_site): the names are the people the count
of On site now counts (hr.read.muster), at the same site; whoever may not read a name is told a number; the page says its moment
and what it cannot know, and every opening is in the read log."""
import re
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import roles as core_roles
from core import access
from core.models import AccessEvent
from farm.models import ProductionDepartment, Site

from .. import read, roles, services
from ..models import AttendanceRecord, Employee
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, d

THU = d(5)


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


    def words(self, response):
        page = response.content.decode()
        page = page[page.index('<main'):page.index('</main>')]
        return ' '.join(re.sub(r'<[^>]+>', ' ', page).split())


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

    def test_every_name_is_a_right_of_its_own_in_the_production_manager_role_made_from_now_on(self):
        name = 'on_site_attendancerecord'
        self.assertFalse(Group.objects.filter(permissions__codename=name).exists())             # no role a farm has got it
        core_roles.create(roles.PRESETS)
        self.assertEqual([group.name for group in Group.objects.filter(permissions__codename=name)], ['Production manager'])
        group = Group.objects.get(name='Production manager')
        group.permissions.remove(Permission.objects.get(codename=name))
        core_roles.create(roles.PRESETS)
        self.assertFalse(group.permissions.filter(codename=name).exists())                      # one there is kept as it is
        self.assertIn(read.EVERY_NAME, {access.perm_name(permission) for permission in access.permissions()})
        self.assertEqual(access.implied({read.EVERY_NAME}), {read.EVERY_NAME, 'hr.view_attendancerecord'})

    def test_both_panels_show_the_whole_farm(self):
        self.clocked(at(WED, 8), self.in_fin)                            # the office's
        for name in ('hr:on_site', 'hr:production_on_site'):
            with self.subTest(name=name):
                self.assertContains(self.get(self.boss, name), '4 people clocked in')


class WhoReadsEveryNameTests(OnSiteCase):
    """An evacuation needs somebody who can read out the whole list: who can is worked out on read, said to who reads a part, and
    when there is nobody the page and the Roles page say so. The fixture has one: Boss, by Everyone and Read on Attendance."""
    NOBODY = 'Nobody but the platform admins can read out the whole list of people on site in an evacuation.'

    def setUp(self):
        super().setUp()
        self.root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')

    def guard(self, name='guard', first='Gro', last='Vakt'):
        person = user(name, 'view_attendancerecord', 'on_site_attendancerecord', group=f'Leads an evacuation, {name}')
        get_user_model().objects.filter(pk=person.pk).update(first_name=first, last_name=last)
        return get_user_model().objects.get(pk=person.pk)

    def nobody(self):
        """Whether each page that says it does, asked by the platform admin and by a lead."""
        said = [self.NOBODY in self.words(self.get(viewer, name, ui=look))
                for viewer, name in ((self.lead, 'hr:production_on_site'), (self.root, 'hr:on_site'), (self.root, 'core:group_list'))
                for look in ('classic', 'next')]
        self.assertEqual(len(set(said)), 1, said)
        return said[0]

    def without_boss(self):
        get_user_model().objects.filter(pk=self.boss.pk).update(is_active=False)

    def test_everyone_reads_every_name_whoever_the_person_is(self):
        services.leave_company(self.hr, self.in_b, TUE)                                         # clocked in since Monday
        Employee.objects.filter(pk=self.in_a.pk).update(is_deleted=True)
        self.assertEqual(self.seen(self.boss), {'Bergen': (['Alfa', 'Haugland', 'Bravo'], 0, ['Lie'], 0)})
        self.assertTrue(read.on_site(self.boss, self.NOON).every_name)

    def test_who_can_is_the_rule_of_the_list_itself(self):
        self.guard()
        user('planner', 'view_shiftassignment', 'all_employee')
        user('half', 'on_site_attendancerecord')                                                # the page is closed to them
        for account in get_user_model().objects.filter(is_superuser=False):
            with self.subTest(account=account.username):
                self.assertEqual(read.reads_every_name(account), account in read.every_name_readers())
        self.assertEqual({account.username for account in read.every_name_readers()}, {'boss', 'guard', 'planner'})
        self.assertFalse(read.reads_every_name(self.hr))                 # Everyone, and no right that opens the list

    def test_the_sentence_comes_and_goes_with_the_person(self):
        self.assertFalse(self.nobody())
        self.without_boss()
        self.assertTrue(self.nobody())
        guard = self.guard()
        self.assertFalse(self.nobody())
        accounts, person = get_user_model().objects.filter(pk=guard.pk), employee('E-70', '', '', user=guard)
        password, group = guard.password, guard.groups.get()
        for gone, back in (
                (lambda: accounts.update(is_active=False), lambda: accounts.update(is_active=True)),
                (lambda: accounts.update(password='!never'), lambda: accounts.update(password=password)),
                (lambda: guard.groups.clear(), lambda: guard.groups.add(group)),
                (lambda: services.leave_company(self.hr, person, TUE), lambda: services.leave_company(self.hr, person, WED)),
                (lambda: Employee.objects.filter(pk=person.pk).update(left_on=None, joined_on=THU),
                 lambda: Employee.objects.filter(pk=person.pk).update(joined_on=MON))):
            gone()
            self.assertTrue(self.nobody())
            back()
            self.assertFalse(self.nobody())

    def test_who_reads_a_part_is_told_whom_to_ask(self):
        self.without_boss()
        for number, (name, first, last) in enumerate((('g1', 'Gro', 'Vakt'), ('g2', 'Abel', 'Brann'), ('g3', '', '')), 1):
            self.guard(name, first, last)
            said = self.words(self.get(self.lead))
        self.assertIn('counted, without a name. Who can read every name: g3, Abel Brann, Gro Vakt', said)
        self.guard('g4', 'Per', 'Fjerde')
        said = self.words(self.get(self.lead))
        self.assertIn('4 people can read every name.', said)
        self.assertNotIn('Vakt', said)
        self.assertNotIn('can read every name', self.words(self.get(self.guard('g5', 'Eva', 'Femte'))))      # they read it

    def test_nobody_is_named_to_who_reads_no_colleagues_name(self):
        self.without_boss()
        self.guard()
        guest = user('guest', 'view_attendancerecord', 'view_shiftassignment', 'view_experiment')
        alone = employee('E-71', '', '', user=user('alone', 'view_attendancerecord', 'view_shiftassignment'))
        place(alone, self.dept_b)
        for viewer in (guest, alone.user):
            with self.subTest(viewer=viewer.username):
                said = self.words(self.get(viewer))
                self.assertIn('1 person can read every name.', said)
                self.assertNotIn('Vakt', said)
        alone.user.groups.get().permissions.add(Permission.objects.get(codename='crew_shiftassignment'))
        self.assertIn('Who can read every name: Gro Vakt', self.words(self.get(alone.user)))    # they read their crew's names
        self.without_boss()
        get_user_model().objects.filter(username='guard').update(is_active=False)
        self.assertIn(self.NOBODY, self.words(self.get(guest)))


class ThePageTests(OnSiteCase):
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

    def test_who_clocked_out_of_the_running_shift_says_when(self):
        """Kari came at six and left at nine: still on the list, and not as one who was never seen. What ended before the shift
        began says nothing of it."""
        self.clocked(at(WED, 2), self.kari, at(WED, 4))
        self.assertNotIn('Clocked out', self.words(self.get(self.lead)))
        self.clocked(at(WED, 6), self.kari, at(WED, 9))
        for look in ('classic', 'next'):
            said = self.words(self.get(self.lead, ui=look))
            self.assertIn('Kari Lie Hatchery A Early 06:00–14:00 Clocked out 04.03.2026 09:00', said)
            self.assertIn('1 person: not known whether they are here', said)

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
