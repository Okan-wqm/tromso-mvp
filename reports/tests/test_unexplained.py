"""An increased-mortality event still unexplained 14 days on raises a welfare notice (dyrehelseforskriften § 7 second
paragraph; coverage review R27): the trigger, what ends it, what it is not."""
from datetime import date, timedelta

from django.urls import reverse

from farm.models import HealthEvent

from .. import due
from ..kinds import ReportKind
from .helpers import day
from .test_due import TODAY, DueTestCase, filed


class UnexplainedMortalityTests(DueTestCase):
    def event(self, on=date(2026, 10, 15), **fields):
        return HealthEvent.objects.create(site=self.sea, date=on, kind='mortality', **fields)

    def rows(self):
        return [row for row in due.due(TODAY).rows if row.kind == ReportKind.WELFARE]

    def test_it_is_owed_when_the_mortality_has_no_diagnosis_after_14_days(self):
        event = self.event()
        row, = self.rows()
        self.assertEqual((row.place, row.event, row.period, row.deadline), (self.sea, event, None, None))
        self.assertEqual(row.start_query, {'kind': 'welfare', 'health_event': event.pk})
        line, = [line for line in due.due(TODAY).lines_of(ReportKind.WELFARE) if line.place == self.sea]
        self.assertEqual((line.status, line.count), (due.DUE, 1))

    def test_not_before_the_14_days_have_passed(self):
        self.event(date(2026, 10, 21))                       # 13 days before 3 November
        self.assertEqual(self.rows(), [])
        self.event(date(2026, 10, 20))                       # 14 days
        self.assertEqual(len(self.rows()), 1)

    def test_from_its_first_day_the_site_line_says_what_is_asked_of_it(self):
        """LAW-13: the notice is owed once the second assessment leaves the cause unclear, which can be day 3; the page was
        silent until day 14."""
        def line():
            found, = [line for line in due.due(TODAY).lines_of(ReportKind.WELFARE) if line.place == self.sea]
            return found
        quiet = line().reason
        event = self.event(date(2026, 11, 1))
        said = line()
        self.assertEqual((said.status, self.rows()), (due.NOT_DUE, []))
        self.assertIn('The increased mortality of 01.11.2026 has no cause yet', said.reason)
        self.assertIn('is asked for as soon as possible, and a second one by 15.11.2026', said.reason)
        self.assertIn('notify Mattilsynet at once, also before that day', said.reason)
        for look in ('classic', 'next'):
            page = self.client.get(reverse('reports:report_list'), {'kind': 'welfare', 'ui': look})
            self.assertContains(page, 'has no cause yet. No assessment by a vet or fish-health biologist is recorded', count=1, msg_prefix=look)
        second = self.event(date(2026, 11, 2))
        self.assertIn('of 02.11.2026 has no cause yet', line().reason)
        for record, change in ((event, {'diagnosis': 'other', 'confirmation': 'confirmed'}), (second, {'closed_on': day(11, 3)})):
            for name, value in change.items():
                setattr(record, name, value)
            record.save()
        self.assertEqual(line().reason, quiet)
        told = self.event(date(2026, 11, 2))
        filed(ReportKind.WELFARE, self.sea, health_event=told, occurred_on=date(2026, 11, 2), **self.filed_by())
        self.assertEqual(line().reason, quiet)
        self.event(date(2026, 9, 20))                        # before the site's reports-from date
        self.assertEqual(line().reason, quiet)

    def test_a_second_assessment_with_no_cause_owes_the_notice_at_once(self):
        """The law owes it when the second assessment is done and the cause is still unclear, not on day 14 (LAW-13)."""
        event = self.event(date(2026, 10, 31), assessed_on=date(2026, 10, 31))
        self.assertEqual(self.rows(), [])
        line, = [line for line in due.due(TODAY).lines_of(ReportKind.WELFARE) if line.place == self.sea]
        self.assertIn('Assessed on 31.10.2026. Still unclear? A second assessment is due by 14.11.2026.', line.reason)
        event.reassessed_on = TODAY
        event.save()
        row, = self.rows()
        self.assertEqual((row.event, row.overdue), (event, False))
        late = {day: next(row.overdue for row in due.due(day).rows if row.event == event)
                for day in (TODAY + timedelta(days=1), TODAY + timedelta(days=2))}
        self.assertEqual(list(late.values()), [False, True])                    # the end of the next day, as every "at once"
        event.diagnosis, event.confirmation = 'other', 'confirmed'
        event.save()
        self.assertEqual(self.rows(), [])

    def test_other_signs_of_disease_are_owed_from_a_second_assessment_only(self):
        event = HealthEvent.objects.create(site=self.sea, date=date(2026, 10, 15), kind='observation', signs=['wounds'],
                                           assessed_on=date(2026, 10, 16))
        self.assertEqual(self.rows(), [])
        event.reassessed_on = date(2026, 10, 20)
        event.save()
        self.assertEqual([row.event for row in self.rows()], [event])

    def test_a_diagnosis_or_a_closing_says_the_cause_is_clear(self):
        self.event(diagnosis='sea_lice', confirmation='confirmed')
        self.event(closed_on=day(10, 25), outcome='A blower fault; fixed')
        self.assertEqual(self.rows(), [])

    def test_a_listed_disease_is_the_disease_notice_not_this_one(self):
        self.event(diagnosis='isa', confirmation='suspected')
        self.assertEqual(self.rows(), [])
        self.assertEqual(len([row for row in due.due(TODAY).rows if row.kind == ReportKind.DISEASE]), 1)

    def test_another_kind_of_event_or_a_day_before_the_sites_reports_from_date_is_not_it(self):
        HealthEvent.objects.create(site=self.sea, date=date(2026, 10, 15), kind='observation')
        self.event(date(2026, 9, 20))
        self.assertEqual(self.rows(), [])

    def test_a_filed_notice_ends_it_and_a_draft_stays_owed(self):
        event = self.event()
        filed(ReportKind.WELFARE, self.sea, health_event=event, occurred_on=date(2026, 10, 15), **self.filed_by())
        self.assertEqual(self.rows(), [])
        other = self.event(date(2026, 10, 10))
        draft = self.report('welfare', site=self.sea, health_event=other, occurred_on=date(2026, 10, 10))
        self.assertEqual([row.report for row in self.rows()], [draft])
