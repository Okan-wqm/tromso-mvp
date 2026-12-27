"""A notice tells Mattilsynet of the diagnosis it named (HLT-1): an event whose diagnosis became another listed disease owes
again, everywhere that is read (the health events' banner and row, the unit's drawer, the due list, its line and its tab),
and what is owed is the correction of the notice it has. The way there leads to the notice that exists (HLT-V1). Every
order of events goes through the pages."""
from datetime import date

from django.urls import reverse

from farm.health import notices
from farm.models import HealthEvent, Site
from farm.tests.helpers import role
from farm.tests.test_health import event_data

from .. import compute, due
from ..kinds import ReportKind
from ..models import Report, ReportSnapshot
from .helpers import day
from .test_pages import ReportPagesTestCase, report_data

TODAY = date(2026, 11, 11)
AS_BKD = 'told as Bacterial kidney disease (BKD) on 03.11.2026; now Infectious salmon anaemia (ISA)'


class ToldDiagnosisTestCase(ReportPagesTestCase):
    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.sea.pk).update(production_form='matfisk', reports_from=date(2026, 10, 1))
        self.sea.refresh_from_db()
        self.stock(self.m1, 2000, '125', day(9, 20))
        self.user.groups.add(role('Health', 'view_healthevent', 'add_healthevent', 'change_healthevent',
                                  'delete_healthevent', 'view_tank', 'view_site', 'view_stockoperation'))

    def record(self, **fields):
        before = set(HealthEvent.all_objects.values_list('pk', flat=True))
        response = self.client.post(reverse('farm:healthevent_create'), event_data(
            self.sea, units=[str(self.m1.pk)], date='2026-10-20', **{'kind': 'mortality', **fields}))
        self.assertEqual(response.status_code, 302)
        return HealthEvent.objects.exclude(pk__in=before).get()

    def edit(self, event, **fields):
        event.refresh_from_db()
        response = self.client.post(reverse('farm:healthevent_edit', args=[event.pk]), {**event_data(
            self.sea, units=[str(self.m1.pk)], date=event.date.isoformat(), kind=event.kind, diagnosis=event.diagnosis,
            confirmation=event.confirmation, version=str(event.version)), **fields})
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()

    def draft(self, event, kind='disease'):
        return self.client.post(reverse('reports:report_create'), report_data(
            kind=kind, site=str(self.sea.pk), period_start='', occurred_on='2026-10-20', health_event=str(event.pk),
            what_happened='x', found_at='2026-10-20T08:00'))

    def tell(self, event, kind='disease'):
        self.assertEqual(self.draft(event, kind).status_code, 302)
        report = Report.objects.get(health_event=event, kind=kind)
        self.assertContains(self.file(report), 'Recorded as filed.')
        return report

    def correct(self, report):
        self.client.post(reverse('reports:report_correct', args=[report.pk]))
        return Report.objects.get(corrects=report)

    def rows(self):
        return [row for row in due.due(TODAY).rows if row.kind == ReportKind.DISEASE]

    def assertOwed(self, event, owed):
        """Every reader says the same of the event's duty."""
        event = HealthEvent.objects.get(pk=event.pk)
        self.assertEqual(notices.pending([event]), [event] if owed else [])
        self.assertEqual([row.event for row in self.rows()], [event] if owed else [])
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:healthevent_list'), {'ui': look})
            self.assertEqual([one for one, _url in page.context['to_notify']], [event] if owed else [])
            (self.assertContains if owed else self.assertNotContains)(page, 'Notify at once')
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.m1.pk})
        self.assertEqual(drawer.context['health_notify'], {event.pk} if owed else set())
        line, = [line for line in due.due(TODAY).lines_of(ReportKind.DISEASE) if line.place == self.sea]
        self.assertEqual((line.status, line.count), (due.DUE, 1) if owed else (due.NOT_DUE, 0))


class ChangedDiagnosisTests(ToldDiagnosisTestCase):
    def test_another_listed_disease_is_owed_as_a_correction_of_the_notice_filed(self):
        event = self.record(diagnosis='bkd', confirmation='suspected')
        self.assertOwed(event, True)
        report = self.tell(event)
        self.assertOwed(event, False)
        self.edit(event, diagnosis='isa', confirmation='confirmed')
        self.assertOwed(event, True)
        row, = self.rows()
        self.assertEqual((row.report, row.corrects, row.note), (None, report, AS_BKD))
        self.assertEqual(notices.start_url(event, self.user), reverse('reports:report_detail', args=[report.pk]))
        for look in ('classic', 'next'):
            page = self.client.get(reverse('reports:report_list'), {'ui': look})
            self.assertContains(page, AS_BKD)
            self.assertContains(page, f'action="{reverse("reports:report_correct", args=[report.pk])}"')
        # The correction started: its row leads to the draft; filed, the disease is told.
        correction = self.correct(report)
        row, = self.rows()
        self.assertEqual((row.report, row.corrects), (correction, None))
        self.assertEqual(notices.start_url(event, self.user), reverse('reports:report_detail', args=[correction.pk]))
        self.assertOwed(event, True)
        self.assertContains(self.file(correction, reference='AR-2'), 'Recorded as filed.')
        self.assertOwed(event, False)
        told = notices.told([event])[event.pk]
        self.assertEqual((told.reference, told.diagnoses), ('AR123456', {'isa'}))       # when: the first filing's
        self.assertReportsAddUp()

    def test_back_to_a_disease_a_correction_took_away_is_owed_again(self):
        event = self.record(diagnosis='isa', confirmation='suspected')
        report = self.tell(event)
        self.edit(event, diagnosis='pd')
        correction = self.correct(report)
        self.file(correction, reference='AR-2')
        self.assertOwed(event, False)
        self.edit(event, diagnosis='isa')
        self.assertOwed(event, True)
        self.assertEqual(self.rows()[0].corrects, correction)            # the last filed one is what is corrected

    def test_a_welfare_notice_without_a_diagnosis_tells_of_no_disease(self):
        event = self.record()
        self.tell(event, 'welfare')
        self.edit(event, diagnosis='isa', confirmation='suspected')
        self.assertOwed(event, True)
        row, = self.rows()
        self.assertEqual((row.report, row.corrects, row.note), (
            None, None, 'a notice filed on 03.11.2026 named no diagnosis; now Infectious salmon anaemia (ISA)'))
        self.assertIn('health_event=', notices.start_url(event, self.user))
        self.tell(event)                                                 # a disease notice of its own
        self.assertOwed(event, False)

    def test_an_unlisted_diagnosis_told_is_not_the_listed_one(self):
        event = self.record(diagnosis='hsmi', confirmation='suspected')
        self.tell(event, 'welfare')
        self.assertOwed(event, False)
        self.edit(event, diagnosis='isa')
        self.assertOwed(event, True)

    def test_what_stays_told(self):
        event = self.record(diagnosis='isa', confirmation='suspected')
        self.tell(event, 'welfare')                                      # the disease under the kind Welfare is told too
        self.assertOwed(event, False)
        self.edit(event, confirmation='confirmed')
        self.assertOwed(event, False)
        self.edit(event, diagnosis='hsmi')
        self.assertOwed(event, False)
        self.edit(event, diagnosis='isa')
        self.assertOwed(event, False)

    def test_a_notice_of_format_0_tells_of_the_diagnosis_it_was_recorded_with(self):
        event = self.record(diagnosis='bkd', confirmation='suspected')
        report = Report.objects.create(
            kind='disease', site=self.sea, health_event=event, occurred_on=event.date, submitted_at=event.created_at,
            submitted_by=self.user, channel='other', reference='', created_by=self.user, updated_by=self.user)
        content = {'kind': 'disease', 'health_event': str(event.pk), 'diagnosis': 'bkd', 'confirmation': 'suspected'}
        ReportSnapshot.objects.create(report=report, format_version=0, content=content,
                                      content_sha256=compute.content_hash(content), sources_fingerprint='0' * 64)
        self.assertOwed(event, False)
        self.edit(event, diagnosis='isa')
        self.assertOwed(event, True)
        self.assertEqual(self.rows()[0].corrects, report)

    def test_a_mortality_told_as_a_welfare_event_is_not_asked_for_again_when_its_diagnosis_is_taken_away(self):
        """_unexplained asks whether the event was told at all: any notice of it did."""
        event = self.record(diagnosis='isa', confirmation='suspected')
        self.tell(event)
        self.edit(event, diagnosis='', confirmation='')
        self.assertEqual([row for row in due.due(TODAY).rows if row.kind == ReportKind.WELFARE], [])


class TheWayToTheNoticeTests(ToldDiagnosisTestCase):
    def test_an_event_with_a_draft_leads_to_the_draft_not_to_a_form_that_is_refused(self):
        event = self.record(diagnosis='isa', confirmation='suspected')
        self.assertIn('health_event=', notices.start_url(event, self.user))
        self.draft(event)
        draft = Report.objects.get(health_event=event)
        address = reverse('reports:report_detail', args=[draft.pk])
        self.assertEqual(notices.start_url(event, self.user), address)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('farm:healthevent_list'), {'ui': look}), address)
        draft.soft_delete(self.user)                                      # discarded: a new one can be started
        self.assertIn('health_event=', notices.start_url(event, self.user))

    def test_a_person_who_may_not_start_reports_gets_no_way(self):
        event = self.record(diagnosis='isa', confirmation='suspected')
        self.draft(event)
        self.user.groups.clear()
        self.user.groups.add(role('Health reader', 'view_healthevent', 'view_report'))
        self.assertEqual(notices.start_url(event, type(self.user).objects.get(pk=self.user.pk)), '')
