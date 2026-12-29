"""When a person says they left, for their own forgotten clock-out, and the lead who closes the stretch with it (suggestion C13;
hr.services.propose_clock_out, confirm_clock_out). A proposal is never a clock-out: the stretch, the emergency count and the
buttons stay as they are until whoever may correct it closes it, through the one correction there is."""
import re

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import audit
from core.models import AuditLog
from farm.models import ProductionDepartment

from .. import read, services
from ..models import AttendanceRecord, ClockOutProposal, Employee, SchedulingSettings
from .helpers import user
from .helpers_people import employee, place
from .test_forgotten import ENTER_PERMS, PUNCH_PERMS, TOLD, ForgottenTestCase, ago, at, now, punch

LEFT = at(15, 10, day=ago(3))
SAID = 'Time given by the person: 27.02.2026 15:10'
GIVE, CONFIRM = 'hr:production_clock_out_give', 'hr:production_clock_out_confirm'


class GivenCase(ForgottenTestCase):
    """Ann's clock-in of 27 February 07:00 is still open on 2 March at 10:00."""

    def ask(self, actor, name, *args, data=None, look='classic', query=''):
        self.client.force_login(actor)
        self.client.cookies['ui'] = look
        url = reverse(name, args=args) + query
        with now(at(10)):
            return self.client.get(url) if data is None else self.client.post(url, data)

    def words(self, response):
        page = response.content.decode()
        return ' '.join(re.sub(r'<[^>]+>', ' ', page[page.index('<main'):page.index('</main>')]).split())

    def give(self, typed='2026-02-27T15:10', actor=None):
        return self.ask(actor or self.ann, GIVE, data={'clock_out': typed})

    def given(self, left=LEFT):
        with now(at(9)):
            return services.propose_clock_out(self.ann, left)

    def stretch(self):
        self.open.refresh_from_db()
        return self.open.clock_out, self.open.via, self.open.version


class ThePersonTests(GivenCase):
    def test_they_give_the_time_and_nothing_but_the_proposal_is_written(self):
        for look in ('classic', 'next'):
            page = self.ask(self.ann, 'hr:production_today', look=look)
            self.assertContains(page, f'href="{reverse(GIVE)}"')
            self.assertContains(page, 'Give the time you left')
        self.assertContains(self.ask(self.ann, GIVE), 'You clocked in 27.02.2026 07:00 and did not clock out.')
        self.assertIsNone(self.ask(self.ann, GIVE).context['form']['clock_out'].value())        # no time is guessed for them
        self.assertRedirects(self.give(), reverse('hr:production_today'), fetch_redirect_response=False)
        proposal = ClockOutProposal.objects.get()
        self.assertEqual((proposal.record, proposal.left_at, proposal.created_by, proposal.version), (self.open, LEFT, self.ann, 1))
        self.assertEqual(self.stretch(), (None, 'self', 1))
        board = read.board(self.lead, at(10))
        self.assertEqual((board.on_site, board.forgotten_open, board.rows[0].state), (1, 1, 'forgotten'))
        with now(at(10)), self.assertRaisesMessage(ValidationError, TOLD):
            services.clock_in(self.ann)
        entry = AuditLog.objects.get(entity_id=str(proposal.pk))
        self.assertEqual((entry.action, entry.user, entry.changes['Left at']), ('create', self.ann, [None, '2026-02-27 15:10:00+00:00']))
        self.assertFalse(audit.readable(self.lead).filter(pk=entry.pk).exists())        # as every entry about a person
        for look in ('classic', 'next'):
            said = self.words(self.ask(self.ann, 'hr:production_today', look=look))
            self.assertIn('You gave 27.02.2026 15:10 as the time you left. Your lead, or whoever keeps attendance for you, has it '
                          'to confirm.', said)
            self.assertIn('Change the time you gave', said)

    def test_they_change_it_in_place_and_the_same_time_again_writes_nothing(self):
        self.give()
        self.assertEqual(self.ask(self.ann, GIVE).context['form']['clock_out'].value().isoformat(), '2026-02-27T15:10:00')
        self.give('2026-02-27T16:00')
        proposal = ClockOutProposal.objects.get()
        self.assertEqual((proposal.left_at, proposal.version), (at(16, day=ago(3)), 2))
        entry = AuditLog.objects.get(entity_id=str(proposal.pk), action='update')
        self.assertEqual(entry.changes, {'Left at': ['2026-02-27 15:10:00+00:00', '2026-02-27 16:00:00+00:00']})
        before = AuditLog.objects.count()
        self.give('2026-02-27T16:00')
        self.assertEqual((AuditLog.objects.count(), ClockOutProposal.objects.get().version), (before, 2))

    def test_a_time_that_cannot_be_is_refused_on_its_field(self):
        for typed, reason in (('2026-02-27T07:00', 'The person cannot clock out before they clocked in.'),
                              ('2026-03-02T10:01', 'The clock-out cannot be later than now: give the time the person really left.'),
                              ('', 'This field is required.')):
            with self.subTest(typed=typed):
                response = self.give(typed)
                self.assertEqual((response.status_code, response.context['form'].errors), (422, {'clock_out': [reason]}))
        self.assertFalse(ClockOutProposal.objects.exists())

    def test_the_time_is_read_on_the_sites_clock(self):
        type(self.site).objects.filter(pk=self.site.pk).update(timezone='Europe/Oslo')
        self.give()
        self.assertEqual(ClockOutProposal.objects.get().left_at, at(14, 10, day=ago(3)))
        self.assertIn('You gave 27.02.2026 15:10', self.words(self.ask(self.ann, 'hr:production_today')))

    def test_with_nothing_forgotten_there_is_nothing_to_give(self):
        nothing = 'You have no forgotten clock-out to give a time for. It may have been closed meanwhile.'
        SchedulingSettings.objects.update(forgotten_after_hours=100)                             # open, and not forgotten
        for data in (None, {'clock_out': '2026-02-27T15:10'}):
            response = self.ask(self.ann, GIVE, data=data)
            self.assertRedirects(response, reverse('hr:production_today'), fetch_redirect_response=False)
        with now(at(10)), self.assertRaisesMessage(ValidationError, nothing):
            services.propose_clock_out(self.ann, LEFT)
        SchedulingSettings.objects.update(forgotten_after_hours=16)
        AttendanceRecord.objects.update(clock_out=LEFT)
        with now(at(10)), self.assertRaisesMessage(ValidationError, nothing):
            services.propose_clock_out(self.ann, LEFT)
        self.assertFalse(ClockOutProposal.objects.exists())

    def test_only_who_clocks_in_and_only_for_themselves(self):
        nobody, reader = user('nobody'), user('reader', *PUNCH_PERMS)                            # the reader has no person
        for actor in (nobody, reader):
            self.assertEqual(self.ask(actor, GIVE).status_code, 403)
            with self.assertRaises(PermissionDenied):
                services.propose_clock_out(actor, LEFT)
        Employee.objects.filter(pk=self.in_b.pk).update(user=reader, first_name='', last_name='')
        self.assertRedirects(self.give(actor=reader), reverse('hr:production_today'), fetch_redirect_response=False)
        self.assertFalse(ClockOutProposal.objects.exists())                                      # Ann's stretch is not theirs

    def test_one_proposal_a_stretch(self):
        self.given()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ClockOutProposal.objects.create(record=self.open, left_at=LEFT)


class TheLeadTests(GivenCase):
    def setUp(self):
        super().setUp()
        self.proposal = self.given()
        self.url = reverse(CONFIRM, args=[self.open.pk])

    def confirm(self, actor=None, query='', **values):
        data = {'version': services.shown_proposal(self.proposal), 'note': 'Clock-out forgotten', **values}
        return self.ask(actor or self.lead, CONFIRM, self.open.pk, data=data, query=query)

    def said(self, response):
        with now(at(10)):
            return [str(message) for message in self.client.get(response.url).context['messages']]

    def test_the_time_stands_beside_the_forgotten_clock_out_and_who_may_close_it_is_led_there(self):
        reader = user('reader', *PUNCH_PERMS, 'all_production_employee', group='Reader role')
        for name in ('hr:production_today', 'hr:production_attendancerecord_list', 'hr:production_on_site'):
            for look in ('classic', 'next'):
                with self.subTest(name=name, look=look):
                    self.assertContains(self.ask(self.lead, name, look=look), SAID)
                    page = self.ask(reader, name, look=look)
                    self.assertContains(page, SAID)
                    self.assertNotContains(page, self.url)
                    if name != 'hr:production_on_site':
                        self.assertContains(self.ask(self.lead, name, look=look), self.url)

    def test_both_dialogs_open_and_save_in_the_new_look(self):
        for actor, name, args, label in ((self.ann, GIVE, (), 'When did you leave?'), (self.lead, CONFIRM, (self.open.pk,), 'Note')):
            with self.subTest(name=name):
                page = self.ask(actor, name, *args, look='next')
                self.assertContains(page, 'data-ui="next"')
                self.assertContains(page, 'data-island="record-form"')
                self.assertContains(page, label)
        data = {'version': services.shown_proposal(self.proposal), 'note': 'Clock-out forgotten'}
        self.ask(self.lead, CONFIRM, self.open.pk, data=data, look='next')
        self.assertEqual(self.stretch(), (LEFT, 'entered', 2))

    def test_the_lead_closes_the_stretch_with_it_as_a_correction(self):
        page = self.ask(self.lead, CONFIRM, self.open.pk)
        self.assertIn(f'{self.in_a.full_name} clocked in 27.02.2026 07:00 and says they left 27.02.2026 15:10.', self.words(page))
        self.assertEqual(page.context['form']['note'].value(), 'Clock-out forgotten')
        response = self.confirm()
        self.assertRedirects(response, reverse('hr:production_today'), fetch_redirect_response=False)
        self.assertEqual(self.said(response), ['The stretch was closed with the time the person gave.'])
        self.assertEqual(self.stretch(), (LEFT, 'entered', 2))
        self.assertEqual((self.open.note, self.open.updated_by), ('Clock-out forgotten', self.lead))
        entry = AuditLog.objects.get(entity_id=str(self.open.pk), action='update')
        self.assertEqual((entry.user, entry.changes['Clock out']), (self.lead, [None, '2026-02-27 15:10:00+00:00']))
        self.assertEqual(ClockOutProposal.objects.get().left_at, LEFT)                           # who gave which time stays known
        self.assertNotContains(self.ask(self.lead, 'hr:production_attendancerecord_list'), 'Time given by the person')
        with now(at(10)):
            self.assertEqual(services.clock_in(self.ann).clock_in, at(10))
        self.assertEqual(read.said_left([self.in_a.pk]), {})
        self.assertEqual(self.said(self.confirm()), ['There is no time to confirm: the stretch was closed meanwhile.'])

    def test_closed_with_another_time_the_persons_stays_beside_it(self):
        with now(at(10)):
            services.correct_presence(self.lead, self.open, self.open.clock_in, at(14, day=ago(3)), 'Seen leaving at two')
        for look in ('classic', 'next'):
            page = self.ask(self.ann, 'hr:production_attendancerecord_list', look=look)
            self.assertContains(page, '27.02.2026 14:00')
            self.assertContains(page, SAID)
        self.assertNotContains(self.ask(self.lead, 'hr:production_attendancerecord_list'), self.url)

    def test_a_time_or_a_stretch_changed_since_the_lead_looked_is_said_and_nothing_is_written(self):
        changed = 'The time or the stretch was changed while you were looking at it. Nothing was saved: look at it again.'
        self.given(at(16, day=ago(3)))
        self.assertEqual(self.said(self.confirm()), [changed])
        self.assertEqual(self.said(self.confirm(version='')), [changed])
        self.proposal.refresh_from_db()
        seen = services.shown_proposal(self.proposal)
        with now(at(10)):
            services.correct_presence(self.lead, self.open, at(8, day=ago(3)), None, 'Came at eight')
        self.assertEqual(self.said(self.confirm(version=seen)), [changed])
        self.assertIsNone(self.stretch()[0])

    def test_the_reason_is_asked_and_the_way_back_is_where_it_was_asked(self):
        response = self.confirm(note=' ')
        self.assertEqual((response.status_code, response.context['form'].errors),
                         (422, {'note': ['Say why the time was entered by hand.']}))
        self.assertIsNone(self.stretch()[0])
        self.assertRedirects(self.confirm(query='?list'), reverse('hr:production_attendancerecord_list'),
                             fetch_redirect_response=False)

    def test_a_note_the_stretch_has_is_kept_before_the_reason(self):
        for noted, offered in (('The clock was down.', 'The clock was down. Clock-out forgotten'), ('x' * 200, 'x' * 200)):
            AttendanceRecord.objects.filter(pk=self.open.pk).update(note=noted, via='entered')
            page = self.ask(self.lead, CONFIRM, self.open.pk)
            self.assertEqual(page.context['form']['note'].value(), offered)

    def test_only_who_may_correct_the_stretch_never_ones_own(self):
        reader = user('reader', *PUNCH_PERMS, 'all_production_employee', group='Reader role')
        other = user('otherlead', *ENTER_PERMS, group='Other lead role')
        ProductionDepartment.objects.filter(pk=self.dept_b.pk).update(manager=other)
        self.ann.groups.add(self.lead.groups.get())                          # Edit on Attendance, on her own stretch
        self.ann = type(self.ann).objects.get(pk=self.ann.pk)
        seen = services.shown_proposal(self.proposal)
        for actor, status in ((reader, 403), (other, 404), (self.ann, 403)):
            with self.subTest(actor=actor.username):
                self.assertEqual(self.ask(actor, CONFIRM, self.open.pk).status_code, status)
                self.assertEqual(self.confirm(actor).status_code, status)
                with now(at(10)), self.assertRaises((PermissionDenied, ValidationError)):
                    services.confirm_clock_out(actor, self.open, seen, 'x')
        self.assertIsNone(self.stretch()[0])

    def test_a_correction_still_opens_with_the_stretch_as_it_is(self):
        """The time given is said beside the stretch, never put in its boxes: the read page and an edit of the clock-in alone
        would show and store it as if it were the clock-out."""
        page = self.ask(self.lead, 'hr:production_attendancerecord_edit', self.open.pk)
        self.assertIsNone(page.context['form']['clock_out'].value())

    def test_a_voided_stretch_takes_the_proposal_along(self):
        with now(at(10)):
            services.void_presence(self.lead, self.open, str(self.open.version))
        self.assertFalse(ClockOutProposal.objects.exists())
        self.assertTrue(ClockOutProposal.all_objects.get().is_deleted)

    def test_the_queries_do_not_grow_with_the_people(self):
        def cost(number):
            for n in range(number):
                person = employee(f'E-{7000 + 100 * number + n}', f'Many{n}')
                place(person, self.dept_a)
                ClockOutProposal.objects.create(record=punch(person, at(7, day=ago(2))), left_at=at(15, day=ago(2)))
            found = []
            for name in ('hr:production_today', 'hr:production_attendancerecord_list', 'hr:production_on_site'):
                with CaptureQueriesContext(connection) as queries:
                    self.ask(self.lead, name)
                found.append(len(queries))
            return found
        cost(1)
        self.assertEqual(cost(2), cost(20))
