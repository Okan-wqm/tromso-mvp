"""EXP-LATE-1: a feeding table or a temperature profile assigned to a tank is a standing fact of it, and a confidential trial
takes it from nobody on the days the tank is open (core.sealing.Seal.standing). The trials here have no diet of their own, so
the farm's own row stands over them: a row that meets a cell is hidden while today is inside it, as the tank is, and when
all its days are inside cells; a day of it that has come inside a cell is withheld, in words; a day ahead is said and taken
as without the trial, for a refusal or a word there would tell the booking. That an outsider's pages are the same with and
without the trial is test_confidential's (NonInterferenceTests); here is what differs on purpose, the rule against its
plain statement, and the writes."""
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import formats, timezone

from core import audit, database, sealing
from core.dates import day_name
from core.dbgrid import Grid
from core.island_props import props_of
from core.models import KeptTable, RowVersion
from core.testing import CLOCK, NoMidnightInside
from farm import withdrawal_gate
from farm.feeding import assignments
from farm.models import FeedingRecord, ProtocolAssignment, TemperatureProfileAssignment
from farm.tests.helpers import may_record, recorded_at

from .. import design
from ..models import Experiment, ReplicateUnit
from . import world
from .test_deviations import DeviationCase

RIGHTS = tuple(f'{action}_{model}' for model in ('protocolassignment', 'temperatureprofileassignment')
               for action in ('view', 'add', 'change', 'delete'))
NO_PROTOCOL = 'No protocol is assigned'
TAKEN = 'Another protocol is assigned to this unit on some of these days.'


def day_format(day):
    return formats.date_format(day, 'DATE_FORMAT')


class StandingCase(NoMidnightInside, TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_feed(cls)
        world.build_standing(cls)
        may_record(cls.researcher, *RIGHTS)
        may_record(cls.lead, *RIGHTS)

    def day(self, ahead):
        return self.today + timedelta(days=ahead)

    @contextmanager
    def taken_back(self, **said):
        """A subtest whose rows are taken back after it: a placement is never deleted, and one trial would stand in the next."""
        with self.subTest(**said), transaction.atomic():
            yield
            transaction.set_rollback(True)

    def trial(self, first, last, **kwargs):
        return world.build_standing_trial(self, self.day(first), self.day(last), **kwargs)

    def page(self, name, *args, look='', user=None):
        self.client.force_login(user or self.researcher)
        return self.client.get(reverse(f'farm:{name}', args=args) + ('?ui=next' if look else ''))

    def read(self, name, *args, look='', user=None):
        response = self.page(name, *args, look=look, user=user)
        self.assertEqual(response.status_code, 200)
        return world.page_text(response)

    def rows(self, user=None, model=ProtocolAssignment):
        with sealing.as_viewer(user or self.researcher):
            return set(model.objects.filter(unit=self.standing_tank).values_list('pk', flat=True))

    def edit(self, row, user=None, **changes):
        """The edit dialog as it was shown to the person, sent with `changes`."""
        self.client.force_login(user or self.researcher)
        url = reverse('farm:protocolassignment_edit', args=[row.pk])
        form = self.client.get(url, headers={'X-Modal': '1'}).context['form']
        sent = {name: value.isoformat() if hasattr(value, 'isoformat') else value for name, value in
                world.sent(form, **changes).items()}
        response = self.client.post(url, sent, headers={'X-Modal': '1'})
        errors = response.context['form'].errors if response.context and 'form' in response.context else {}
        row.refresh_from_db()
        return [words for found in errors.values() for words in found]

    def assign(self, first, last=None, user=None):
        """The errors the dialog answers a new row of the tank with."""
        self.client.force_login(user or self.researcher)
        response = self.client.post(reverse('farm:protocolassignment_create'), {
            'protocol': str(self.protocol.pk), 'units': [str(self.standing_tank.pk)], 'batch': '',
            'valid_from': first.isoformat(), 'valid_until': last.isoformat() if last else '', 'notes': ''},
            headers={'X-Modal': '1'})
        errors = response.context['form'].errors if response.context and 'form' in response.context else {}
        return [words for found in errors.values() for words in found]


class HiddenDaysTests(StandingCase):
    """Which rows are read, against the rule said plainly."""

    def test_the_rule_in_the_database_is_the_rule_said_plainly(self):
        cells = [(-20, -10), (-9, -5), (-2, 2), (6, 9)]
        for first, last in cells:
            self.trial(first, last)
        overseer = world.person('overseer', 'experiments.oversee_experiment')
        edges = (-25, -20, -15, -10, -9, -7, -5, -4, -3, -2, 0, 2, 3, 5, 6, 8, 9, 10, 12)
        # (deleted rows: the database keeps one live row a day, and the seal is the same for both)
        for model, subject in ((ProtocolAssignment, {'protocol': self.protocol}),
                               (TemperatureProfileAssignment, {'profile': self.profile})):
            made = {model.all_objects.create(unit=self.standing_tank, is_deleted=True, valid_from=self.day(first),
                                             valid_until=None if last is None else self.day(last), **subject).pk: (first, last)
                    for first in edges for last in (*edges, None) if last is None or last >= first}
            with sealing.as_viewer(self.researcher):
                rows = {row.pk: row for row in model.all_objects.filter(pk__in=made)}
                raw = set(sealing.narrow(model._base_manager.filter(pk__in=made), said=True).values_list('pk', flat=True))
                withheld = {pk: row.withheld for pk, row in rows.items()}
            inside = {day for first, last in cells for day in range(first, last + 1)}
            for pk, (first, last) in made.items():
                days = set(range(first, 40 if last is None else last + 1))
                hidden = days <= inside or any(begins <= 0 <= ends and days & set(range(begins, ends + 1))
                                               for begins, ends in cells)
                gone = {name for name, day in (('valid_from', first), ('valid_until', last))
                        if day is not None and day <= 0 and day in inside}
                with self.subTest(model=model.__name__, first=first, last=last):
                    self.assertEqual(pk in rows, not hidden)
                    self.assertEqual(pk in raw, not hidden and not gone)
                    if pk in rows:
                        self.assertEqual(withheld[pk], gone)
            # the stamp of the log is never less than what hides a row, or a day of it, from someone
            works = sealing.works_of(model, list(made))
            self.assertFalse([made[pk] for pk in made if pk not in raw and not works[str(pk)]])
            self.assertFalse([made[pk] for pk in made if made[pk] == (-25, None) and pk in raw])
            open_row = next(pk for pk, days in made.items() if days == (3, 5))
            self.assertEqual(works[str(open_row)], set())
            for user in (self.lead, self.boss, overseer):
                with sealing.as_viewer(user):
                    self.assertEqual(model.all_objects.filter(pk__in=made).count(), len(made))
                    self.assertFalse(any(row.withheld for row in model.all_objects.filter(pk__in=made)))

    def test_while_the_trial_runs_the_tank_and_every_row_that_meets_its_cell_are_hidden(self):
        """Not only the row in force: one that ended on the trial's third day would come back on the fourth and tell it."""
        ProtocolAssignment.objects.filter(pk=self.standing_row.pk).update(valid_until=self.day(-3))
        since = ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.standing_tank, valid_from=self.day(-2))
        earlier = ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.standing_tank,
                                                    valid_from=self.day(-60), valid_until=self.day(-50))
        self.trial(-5, 20)
        self.assertEqual(self.rows(), {earlier.pk})
        self.assertEqual(self.rows(self.lead), {self.standing_row.pk, since.pk, earlier.pk})
        self.assertEqual(self.page('protocolassignment_detail', since.pk).status_code, 404)
        self.assertNotIn('T-07', self.read('meal_board'))
        self.assertIn('T-07', self.read('meal_board', user=self.lead))

    def test_the_morning_after_its_last_day_the_rows_are_back_and_the_board_has_its_ration(self):
        """In one step, at midnight on the site's clock: the company's and the server's day may be another."""
        for zone in ('Europe/Oslo', 'Pacific/Auckland'):
            with self.subTest(zone), transaction.atomic():
                type(self.site).objects.filter(pk=self.site.pk).update(timezone=zone)
                night = datetime.combine(self.day(3), time(), tzinfo=ZoneInfo(zone))       # the first moment of the day after
                self.trial(-5, 2)
                for moment, back in ((night - timedelta(minutes=5), False), (night + timedelta(minutes=5), True)):
                    with mock.patch(CLOCK, return_value=moment):
                        self.assertEqual(self.rows(), {self.standing_row.pk} if back else set())
                        self.assertEqual(self.rows(model=TemperatureProfileAssignment),
                                         {self.standing_profile_row.pk} if back else set())
                        board = self.read('meal_board')
                        self.assertEqual('T-07' in board, back)
                        if back:
                            self.assertNotIn(NO_PROTOCOL, board)
                            self.assertEqual(board.count('T-07'), self.read('meal_board', user=self.lead).count('T-07'))
                transaction.set_rollback(True)


class WithheldDayTests(StandingCase):
    """A row that began, or ended, on a day of a trial that is over: read, its day withheld."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.began, cls.ended = cls.today - timedelta(days=12), cls.today - timedelta(days=13)
        ProtocolAssignment.objects.filter(pk=cls.standing_row.pk).update(valid_until=cls.ended)
        cls.since = ProtocolAssignment.objects.create(protocol=cls.protocol, unit=cls.standing_tank, valid_from=cls.began)
        # what a plan from a past day reads (world.build_standing), and since when the page says it is kept
        recorded_at(timezone.now() - timedelta(days=45))
        KeptTable.objects.update(kept_since=timezone.now() - timedelta(days=60))
        world.build_standing_trial(cls, cls.today - timedelta(days=20), cls.today - timedelta(days=5))

    def assertNoDayOfTheTrial(self, text):
        for ago in range(4, 22):
            day = self.day(-ago)
            for said in {formats.date_format(day, 'DATE_FORMAT'), day.isoformat(), day_name(day)}:
                self.assertNotIn(said, text)

    def test_every_page_that_says_a_row_says_so_in_words(self):
        pages = [('protocolassignment_list', (), ('first day not shown', 'last day not shown'))]
        for row, words in ((self.since, 'first day not shown'), (self.standing_row, 'last day not shown')):
            pages += [(f'protocolassignment_{page}', (row.pk,), (words,)) for page in ('detail', 'edit')]
        pages.append(('protocolassignment_delete', (self.since.pk,), ('first day not shown',)))
        for look in ('', 'next'):
            for name, args, words in pages:
                with self.subTest(name, look=look):
                    text = self.read(name, *args, look=look)
                    self.assertNoDayOfTheTrial(text)
                    self.assertNotIn(world.CANARY, text)
                    for said in words:
                        self.assertIn(said, text)
                    self.assertNotIn('not shown', self.read(name, *args, look=look, user=self.lead))

    def test_a_list_sorted_by_a_day_does_not_place_the_row_whose_day_is_not_shown(self):
        """Sorted by its first day, a row stood between two others that say theirs: its place told the day within a week."""
        for ago in (16, 8):         # on either side of the hidden day (`began`, 12 days ago)
            ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.open_tank, batch=self.open_batch,
                                              valid_from=self.day(-ago), valid_until=self.day(-ago))

        def first_days(user, way):
            self.client.force_login(user)
            page = self.client.get(reverse('farm:protocolassignment_list'), {'ui': 'next', 'sort': f'{way}from'})
            return [row['cells']['from']['text'] for row in props_of(page.content.decode(), 'list-page')['table']['rows']]
        for way in ('', '-'):
            with self.subTest(way=way):
                told = first_days(self.researcher, way)
                self.assertEqual(told.index('first day not shown'), len(told) - told.count('first day not shown'), told)
                self.assertEqual(len(told), len(first_days(self.lead, way)))
        seen = first_days(self.lead, '')
        days = [seen.index(day_format(self.day(-ago))) for ago in (16, 12, 8)]
        self.assertEqual(days, sorted(days), 'whom nothing is hidden from has it in its place')

    def test_the_fish_are_fed_by_it_and_the_list_does_not_place_it_by_its_day(self):
        self.assertNotIn(NO_PROTOCOL, self.read('meal_board'))
        later = ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.open_tank, batch=self.open_batch,
                                                  valid_from=self.day(-11), valid_until=self.day(-11))
        earlier = ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.open_tank, batch=self.open_batch,
                                                    valid_from=self.day(-13), valid_until=self.day(-13))
        listed = [row.pk for row in self.page('protocolassignment_list').context['objects']]
        self.assertEqual([pk for pk in listed if pk in (self.since.pk, later.pk, earlier.pk)],
                         [self.since.pk, later.pk, earlier.pk])

    def test_its_last_day_is_set_by_whoever_feeds_the_tank_and_its_first_day_stays(self):
        self.assertEqual(self.edit(self.since, valid_until=self.day(2).isoformat(), notes='fed by hand'), [])
        self.assertEqual((self.since.valid_from, self.since.valid_until, self.since.notes),
                         (self.began, self.day(2), 'fed by hand'))

    def test_a_row_that_ended_inside_is_not_opened_again(self):
        self.assertEqual(self.edit(self.standing_row, valid_until='', notes='over'), [])
        self.assertEqual((self.standing_row.valid_until, self.standing_row.notes), (self.ended, 'over'))

    def test_a_draft_that_finds_it_in_the_way_of_its_diet_says_it_without_the_day(self):
        """Another trial's team starts on the tank after: what stands in the way of its diet is named with its days."""
        entries = [('Group 1', self.standing_tank, self.today, self.day(10))]
        ahead = day_format(self.day(2))
        began = day_format(self.began)
        for until, outside, inside in (
                (None, 'first day not shown, with no last day', f'from {began}, with no last day'),
                (self.day(2), f'first day not shown, until {ahead}', f'{began} to {ahead}')):
            ProtocolAssignment.objects.filter(pk=self.since.pk).update(valid_until=until)
            for user, period in ((self.researcher, outside), (self.lead, inside)):
                with self.subTest(until=until, user=user.username), sealing.as_viewer(user):
                    [finding] = design.feeding_conflicts(entries)
                    self.assertIn(f'assigned ({period}): end it first', finding.text)

    def test_a_day_of_the_trial_is_neither_given_a_table_nor_taken_one(self):
        """A trial that ended yesterday: its last day is as near as a row may end, or start."""
        world.build_standing_trial(self, self.day(-4), self.day(-1))
        self.assertEqual(self.edit(self.since, valid_until=self.day(-1).isoformat()), [str(assignments.WITHHELD)])
        self.assertIsNone(self.since.valid_until)
        self.assertEqual(self.edit(self.since, valid_until=self.today.isoformat()), [])
        with sealing.as_viewer(self.researcher), self.assertRaises(ValidationError) as refused:
            assignments.end(self.researcher, self.since, self.day(-1))
        self.assertEqual(refused.exception.messages, [str(assignments.WITHHELD)])
        ProtocolAssignment.objects.filter(pk=self.since.pk).update(valid_until=self.day(-3))
        self.assertEqual(self.assign(self.day(-2)), [str(assignments.WITHHELD)])
        self.assertEqual(self.assign(self.today), [])

    def test_what_is_stored_raw_is_left_out_where_it_would_say_the_day(self):
        whole = ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.open_tank, batch=self.open_batch,
                                                  valid_from=self.day(-11))
        ids = {str(row.pk) for row in (self.since, self.standing_row, whole)}
        for row in (self.since, self.standing_row, whole):
            audit.record_create(self.boss, row, assignments.recorded(row))
        table = database.find('protocol_assignments')
        for user, expected in ((self.researcher, {str(whole.pk)}), (self.lead, ids)):
            with self.subTest(user=user.username), sealing.as_viewer(user):
                shown = {cell.full for each in Grid(table, table.structure(), {}).rows for cell in each.cells}
                self.assertEqual(shown & ids, expected)
                self.assertEqual(set(RowVersion.objects.filter(table_name='protocol_assignments', row_id__in=ids)
                                     .values_list('row_id', flat=True)), expected)
                self.assertEqual({entry.entity_id for entry in audit.about(audit.entity_types(ProtocolAssignment))
                                  if entry.entity_id in ids}, expected)

    def test_a_growth_plan_over_the_trials_days_is_not_shown_where_its_table_changed_on_them(self):
        with withdrawal_gate.opened('test fixture: a feeding written straight in the database'):
            FeedingRecord.objects.create(unit=self.standing_tank, date=self.day(-29), feed=self.plan_feed, amount_kg='0.2')
        url = reverse('farm:production_plan', args=[self.standing_tank.pk, self.standing_batch.pk])
        start = self.day(-30).isoformat()                           # the day they were stocked on
        for user, shown in ((self.researcher, False), (self.lead, True)):
            self.client.force_login(user)
            for query in ({}, {'from': start}):                     # each measured point's own plan beside today's, and alone
                with self.subTest(user=user.username, **query):
                    text = world.page_text(self.client.get(url, query))
                    self.assertEqual('is not shown to you, so the plan over them is not' in text, not shown)
                    if not shown:
                        self.assertNoDayOfTheTrial(text)
            with self.subTest('the file', user=user.username):      # it has no words: the start alone
                file = world.page_text(self.client.get(url, {'from': start, 'format': 'csv'}))
                self.assertEqual(len(file.strip().splitlines()) > 2, shown, file[:400])


class HistoryWordsTests(StandingCase):
    def test_a_row_changed_by_the_trial_is_never_said_to_be_unchanged(self):
        """"No changes recorded yet." was said to whoever may not read the changes there are. What the history says now is true of
        a row nobody changed and of one whose changes are the trial's, and is the same of both."""
        trial = self.trial(-5, 2)
        self.assertEqual(self.edit(self.standing_row, user=self.lead, notes='XQZ seen to'), [])
        ReplicateUnit.objects.filter(replicate__group__experiment=trial).update(until_on=self.day(-1))
        for look in ('', 'next'):
            text = self.read('protocolassignment_detail', self.standing_row.pk, look=look)
            self.assertIn('No changes to show.', text)
            self.assertNotIn('recorded yet', text)
            self.assertNotIn('No changes to show.', self.read('protocolassignment_detail', self.standing_row.pk, look=look, user=self.lead))


class DaysAheadTests(StandingCase):
    """A booking is never told: a day ahead is said and taken as without it."""

    def test_a_last_day_inside_a_booking_is_taken_and_said_as_any_other(self):
        self.trial(5, 30)
        for ahead in (4, 5, 6, 30, 31):
            with self.subTest(ahead):
                day = self.day(ahead)
                self.assertEqual(self.edit(self.standing_row, valid_until=day.isoformat()), [])
                self.assertEqual(self.standing_row.valid_until, day)
                said = formats.date_format(day, 'DATE_FORMAT')
                for name, args in (('protocolassignment_list', ()), ('protocolassignment_detail', (self.standing_row.pk,))):
                    text = self.read(name, *args)
                    self.assertIn(said, text)
                    self.assertNotIn('not shown', text)
        # their own changes are in the history they read, those of the days inside too
        with sealing.as_viewer(self.researcher):
            self.assertEqual(audit.about(audit.entity_types(ProtocolAssignment), self.standing_row.pk).count(), 5)

    def test_a_day_the_trials_own_rows_hold_is_refused_in_the_words_of_any_row_in_the_way(self):
        """The trial's diet, booked ahead and hidden, holds its days: the answer is the one a row they read gives."""
        self.edit(self.standing_row, valid_until=self.day(3).isoformat())
        theirs = ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.standing_tank, valid_from=self.day(40),
                                                   valid_until=self.day(45))
        self.trial(5, 30)
        diet = ProtocolAssignment.objects.create(protocol=self.protocol, unit=self.standing_tank, valid_from=self.day(5),
                                                 valid_until=self.day(30), notes='XQZ diet')
        self.assertEqual(self.rows(), {self.standing_row.pk, theirs.pk})
        seen, hidden = self.assign(self.day(35), self.day(41)), self.assign(self.day(4), self.day(6))
        self.assertEqual((seen, hidden), ([f'T-07: {TAKEN}'],) * 2)
        self.assertEqual(self.edit(self.standing_row, valid_until=self.day(8).isoformat()), [TAKEN])
        self.assertEqual(self.standing_row.valid_until, self.day(3))
        ProtocolAssignment.objects.filter(pk=diet.pk).update(is_deleted=True)
        self.assertEqual(self.edit(self.standing_row, valid_until=self.day(41).isoformat()), [TAKEN])


class AnotherTrialsCellTests(DeviationCase):
    """A trial's ration check reads the row that fed its tanks on its own days, whatever cell lies on them since or next:
    "No feeding protocol reaches …" was said of a tank its diet had fed every day."""

    def test_the_diet_of_a_trial_is_found_past_another_trials_cell(self):
        """T-02 left the trial four days ago; its diet's row ran on (its last day was taken away on the Assignments page)."""
        tank = self.tanks[1]
        row = ProtocolAssignment.objects.get(unit=tank, notes__startswith=self.trial.code)
        ReplicateUnit.objects.filter(unit=tank).update(until_on=self.day(4))
        ProtocolAssignment.objects.filter(pk=row.pk).update(valid_until=None)
        self.site, self.salmon = tank.production_department.site, row.protocol.species
        self.lead = world.person('another-lead')
        for when, first, until in (('running', 2, -10), ('ended', 2, 1), ('booked ahead', -2, -10)):
            with self.subTest(when), transaction.atomic():
                other = world.build_standing_trial(self, self.day(first), self.day(until), tank=tank)
                with sealing.as_viewer(self.user):
                    self.assertFalse(Experiment.objects.filter(pk=other.pk).exists())
                    self.assertEqual([item.text for item in self.found('ration_off_diet')], [])
                transaction.set_rollback(True)
