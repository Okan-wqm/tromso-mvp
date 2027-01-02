"""Fish moved in the middle of a course of medicine (the vet's finding 11 of 02.01.2027: fish on florfenicol until 06.01. were moved on
02.01.; nobody asked who goes on feeding them, and the new unit's health part said "No treatment in this unit"): the move asks whether
the course goes on where they come to and who goes on with it, the answer is kept, the new unit says the course and its end, and the
withdrawal and the medicated feed it covers read it there (farm/health/courses.py)."""
import uuid
from decimal import Decimal
from unittest import mock

from django.db import DatabaseError, transaction
from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog

from ..feeding import services as feeding_services
from ..health import courses, read, services, withdrawal
from ..health.courses import Answer
from ..models import Feed, TreatmentMove
from ..models.health import DoseUnit
from ..resources import medicine as medicine_resource
from ..stock import services as stock_services
from .. import withdrawal_gate as gate
from .helpers import may_record
from .test_harvest_inside_withdrawal import HarvestInsideTestCase
from .test_stock import make_unit

GOES_ON = {'course_goes_on': 'goes_on', 'course_by': 'The night shift'}
ENDS = {'course_goes_on': 'ends'}


class CourseMoveTestCase(HarvestInsideTestCase):
    """The fish of T-01 are on a medicated feed from three days ago until three days ahead."""

    def setUp(self):
        super().setUp()
        self.t3 = make_unit('T-03', self.hall)
        self.feed = self.medicine('Aquaflor vet.', days=10, administration='in_feed', kind='antibacterial', active_substance='florfenicol')
        self.course = self.treat(self.feed, 3, -3, reason='bacterial')
        self.client.force_login(self.user)

    def move(self, answer=None, days_ago=1, unit=None, count=500, source=None, **more):
        return stock_services.record_transfer(self.user, source=source or self.t1, batch=self.batch, day=self.day(days_ago),
                                              legs=[(unit or self.t2, count)], reason='density', course=answer, **more)

    def post(self, kind='transfer', days_ago=1, **more):
        data = {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(days_ago).isoformat(), 'notes': '',
                'rows-TOTAL_FORMS': '1', 'rows-INITIAL_FORMS': '0', 'rows-MIN_NUM_FORMS': '1', 'rows-MAX_NUM_FORMS': '12',
                'rows-0-unit': str(self.t2.pk), 'rows-0-count': '500'}
        data.update({'reason': 'density'} if kind == 'transfer' else {'remainder_avg_weight_g': '125', 'rows-0-avg_weight_g': '125',
                                                                      'rows-0-size_class': 'Large'})
        return self.client.post(reverse(f'farm:stock_{kind}', args=[self.t1.pk]), {**data, **more})

    def lines(self, unit):
        """What the unit's health part says of the courses brought into it."""
        return [treatment.brought.said() for treatment in read.recent_treatments([unit])[unit.pk] if hasattr(treatment, 'brought')]


class AskedTests(CourseMoveTestCase):
    def test_the_move_asks_and_keeps_the_answer(self):
        for kind in ('transfer', 'grading'):
            with self.subTest(kind=kind):
                asked = self.post(kind)
                self.assertEqual(asked.status_code, 422)
                self.assertContains(asked, 'Does it go on in T-02, and who goes on with it?', status_code=422)
                self.assertEqual([bound.name for bound in asked.context['form'].shown_acks], ['course_goes_on', 'course_by'])
                self.assertContains(self.post(kind, course_goes_on='goes_on'), 'Say who goes on with the course.', status_code=422)
                sent = self.post(kind, **GOES_ON)
                self.assertEqual(sent.status_code, 302, sent.context and sent.context['form'].errors)
                move = TreatmentMove.objects.latest('id')
                self.assertEqual((move.treatment, move.unit, move.goes_on, move.carried_on_by, move.operation.kind, move.created_by),
                                 (self.course, self.t2, True, 'The night shift', kind, self.user))
                log = AuditLog.objects.get(entity_type='stock operation', entity_id=str(move.operation_id))
                self.assertIn('goes on in T-02', str(log.changes))
                self.assertEqual(log.severity, AuditLog.Severity.NORMAL)
                stock_services.void(self.user, move.operation, 'The next kind')

    def test_a_course_that_stops_for_them_is_critical(self):
        self.assertEqual(self.post(**ENDS).status_code, 302)
        move = TreatmentMove.objects.get()
        self.assertEqual((move.goes_on, move.carried_on_by), (False, ''))
        log = AuditLog.objects.get(entity_type='stock operation', entity_id=str(move.operation_id))
        self.assertEqual(log.severity, AuditLog.Severity.CRITICAL)
        self.assertIn('does not go on in T-02', str(log.changes))

    def test_what_has_no_days_to_come_or_is_there_already_asks_nothing(self):
        bath = self.medicine(days=2)
        self.treat(bath, 1, 1, units=[self.t1])                                                # over on the day of the move
        self.assertEqual([each.treatment for each in courses.asked(*self.entries(self.t2))], [self.course])
        self.going_on(services.change_last_day, self.user, self.course, self.day(1))
        self.assertEqual(courses.asked(*self.entries(self.t2)), [])
        self.assertEqual(self.post().status_code, 302)
        self.assertFalse(TreatmentMove.objects.exists())

    def test_it_is_asked_again_when_they_are_moved_on_from_there(self):
        self.move(Answer(True, 'The night shift'), days_ago=2)
        self.assertEqual([(each.treatment, each.unit) for each in courses.asked(*self.entries(self.t3, source=self.t2))],
                         [(self.course, self.t3)])
        self.assertEqual(courses.asked(*self.entries(self.t1, source=self.t2)), [])            # back to where it is given

    def test_one_that_stopped_there_is_not_asked_again(self):
        self.move(Answer(False), days_ago=2)
        self.assertEqual(courses.asked(*self.entries(self.t3, source=self.t2)), [])

    def entries(self, target, source=None, days_ago=1):
        entry = stock_services.Entry
        fields = {'unit': source or self.t1, 'batch': self.batch}
        found = [entry(kind='transfer_out', count_delta=-5, **fields), entry(kind='transfer_in', count_delta=5, **{**fields, 'unit': target})]
        return 'transfer', self.day(days_ago), found, {each.pk: each for each in (self.t1, self.t2, self.t3)}

    def test_entered_again_it_offers_what_was_said(self):
        operation = self.move(Answer(True, 'The night shift'))
        stock_services.void(self.user, operation, 'Wrong count')
        url = f'{reverse("farm:stock_transfer", args=[self.t1.pk])}?replaces={operation.pk}'
        form = self.client.get(url).context['form']
        self.assertEqual([(bound.name, bound.value()) for bound in form.shown_acks if bound.name.startswith('course')],
                         [('course_goes_on', 'goes_on'), ('course_by', 'The night shift')])


class NewUnitTests(CourseMoveTestCase):
    def test_the_new_units_health_part_says_the_course_and_its_end(self):
        end = stock_services.shown_date(self.course.end_date)
        self.move()                                                     # by a way with no person at it: nobody was asked
        self.assertEqual(len(self.lines(self.t2)), 1)
        self.assertIn(f'It runs to {end}: nobody has said whether it goes on here.', self.lines(self.t2)[0])
        self.move(Answer(True, 'The night shift'), unit=self.t3)
        self.assertIn(f'It goes on here until {end}, by The night shift.', self.lines(self.t3)[0])
        self.assertEqual(self.lines(self.t1), [])
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t3.pk})
        self.assertContains(drawer, 'by The night shift')
        self.assertContains(drawer, 'Aquaflor vet.')

    def test_a_course_that_stopped_says_until_when_it_was_planned(self):
        self.move(Answer(False))
        self.assertIn('It does not go on here: it was planned until', self.lines(self.t2)[0])

    def test_a_voided_move_is_no_course_there(self):
        operation = self.move(Answer(True, 'The night shift'))
        stock_services.void(self.user, operation, 'Another unit')
        self.assertEqual(self.lines(self.t2), [])
        self.assertEqual(courses.places(self.course), {self.t1.pk: self.course.start_date})

    def test_the_lists_say_it(self):
        operation = self.move(Answer(True, 'The night shift'))
        for unit in (self.t1, self.t2):                                 # the new unit's "All treatments of" finds it too
            page = self.client.get(reverse('farm:treatments'), {'ui': 'next', 'unit': unit.pk}).content.decode()
            [row] = props_of(page, 'list-page')['table']['rows']
            self.assertTrue(any('goes on in T-02' in line for line in row['cells']['units']['sub']), row['cells']['units'])
        self.assertContains(self.client.get(reverse('farm:treatments'), {'ui': 'classic'}), 'goes on in T-02')
        self.assertContains(self.client.get(reverse('farm:stock_records'), {'ui': 'classic'}), 'goes on in T-02')
        self.assertEqual(courses.told(operation)[0][:13], 'Aquaflor vet.')

    def test_a_course_entered_in_its_place_keeps_the_answer(self):
        self.move(Answer(True, 'The night shift'))
        corrected = self.going_on(services.record_treatment, self.user, **{
            **{name: getattr(self.course, name) for name in ('method', 'medicine', 'reason', 'medicine_source', 'outside_supplier',
                                                             'prescribed_by', 'prescription_ref', 'start_date', 'withdrawal_degree_days')},
            'units': [self.t1], 'end_date': self.day(-5), 'replaces': self.course, 'void_reason': 'Two days longer'})
        self.assertEqual(courses.places(corrected), {self.t1.pk: self.day(3), self.t2.pk: self.day(1)})


class WithdrawalTests(CourseMoveTestCase):
    def test_the_fish_of_the_new_unit_are_on_the_course_from_the_day_of_the_move(self):
        other = self.stock(unit=self.t3, count=1000, weight='100', days_ago=9)
        operation = self.going_on(self.move, unit=self.t3)
        [course] = withdrawal.of_treatments([self.course]).values()
        self.assertEqual([(part.batch, part.shared) for part in course if part.batch == other], [(other, True)])
        self.going_on(stock_services.void, self.user, operation, 'Said now')
        self.going_on(self.move, Answer(True, 'The night shift'), unit=self.t3)
        [course] = withdrawal.of_treatments([self.fresh()]).values()
        self.assertEqual([(part.batch, part.shared) for part in course if part.batch == other], [(other, False)])

    def fresh(self):
        return type(self.course).objects.get(pk=self.course.pk)

    def test_a_write_about_the_course_locks_and_weighs_the_fish_where_it_went_on_too(self):
        """The fish already in the new unit are on the course from the day of the move: voiding it, its last day and its medicine's
        own withdrawal free or hold them as well, so they are locked and asked about like the ones it began with."""
        other = self.stock(unit=self.t2, count=300, days_ago=20)
        self.going_on(self.move, Answer(True, 'The night shift'), days_ago=2)
        self.going_on(services.change_last_day, self.user, self.course, self.day(1))
        self.assertIn(other.pk, {each.batch.pk for each in self.held(self.t2)})
        rows = [{'species': None, 'degree_days': None, 'days': 2, 'safety_margin_pct': Decimal(0), 'basis': 'vet', 'note': '',
                 'dose_value': None, 'dose_unit': '', 'length_min': None, 'length_max': None}]
        for name, module, write in (
                ('its last day', services, lambda: services.change_last_day(self.user, self.course, self.day(2))),
                ('its void', services, lambda: services.void_treatment(self.user, self.course, 'Not given')),
                ('its medicine', medicine_resource, lambda: medicine_resource.MedicineWithdrawalList.save(self.user, self.feed, rows, 'Medicine'))):
            with self.subTest(name), mock.patch.object(module, 'lock_fish', wraps=stock_services.lock_fish) as locks:
                with self.assertRaises(withdrawal.WithdrawalChanged) as asked:
                    write()
                self.assertLessEqual({self.t1.pk, self.t2.pk}, {pk for call in locks.call_args_list for pk in call.args[0]})
                self.assertIn(other.pk, {warning.batch.pk for warning in asked.exception.change.released})

    def test_medicated_feed_given_there_is_the_courses_own(self):
        """Without the answer the same feeding had no course, and its withdrawal no known end."""
        self.move(Answer(True, 'The night shift'))
        fed = self.medicated_feeding(self.t2)
        self.assertEqual(withdrawal.covered(fed), True)
        self.assertEqual([each.until for each in self.held(self.t2)], [self.day(-14)])
        early = self.medicated_feeding(self.t2)
        early.date = self.day(2)                                        # before the fish came there
        self.assertFalse(withdrawal.covers(self.fresh(), early))

    def medicated_feeding(self, unit, days_ago=0):
        feed, _new = Feed.objects.get_or_create(code='MED-1', defaults={'name': 'Medisinfôr', 'feed_type': 'medicated'})
        may_record(self.user, 'add_feedingrecord')
        return feeding_services.record_feeding(self.user, unit=unit, feed=feed, day=self.day(days_ago), amount_kg=Decimal('0.5'))

    def test_a_course_cut_short_by_the_move_is_another_length_than_the_text(self):
        """Seven days are the product text's; the moved fish had three: the withdrawal is half as long again, and says why."""
        with gate.opened('test fixture: the product text'):
            self.feed.withdrawals.update(dose_value=Decimal('10'), dose_unit=DoseUnit.MG_PER_KG_DAY, length_min=7, length_max=7)
        [before] = self.held()
        self.assertEqual(before.until, self.day(-14))
        self.going_on(self.move, Answer(False), days_ago=1)
        [after] = self.held(self.t2)
        self.assertEqual(after.until, self.day(-19))                    # 15 days for 10
        self.assertIn('It stopped after 3 days for the fish moved on', withdrawal.describe(after))

    def test_the_row_is_written_once(self):
        self.move(Answer(True, 'The night shift'))
        with gate.opened('test fixture: the database itself refuses it'), self.assertRaises(DatabaseError), transaction.atomic():
            TreatmentMove.objects.update(goes_on=False, carried_on_by='')
