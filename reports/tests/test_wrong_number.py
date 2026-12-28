"""A site or a slaughterhouse's operator whose organisation number was stored before its check digit was asked (LAW-24): the report
says which number is wrong and where to correct it, and is not ready until then; what was filed stays as it was filed."""
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from farm import organisation
from farm.models import Site, Supplier

from .. import compute, services
from ..models import Report
from .helpers import OCTOBER, WEEK_47, ReportTestCase, previewed

WRONG = '923609017'


class WrongNumberTests(ReportTestCase):
    def test_a_sites_wrong_number_keeps_its_report_from_being_ready(self):
        self.october()
        report = self.report(Report.Kind.SMOLT, OCTOBER)
        self.assertEqual(compute.compute(report).problems, [])
        Site.objects.filter(pk=self.hatchery.pk).update(organisation_number=WRONG)
        report = Report.objects.get(pk=report.pk)
        result = compute.compute(report)
        said, = result.problems
        self.assertIn(f'{WRONG} is not a Norwegian organisation number', said)
        self.assertIn(f'Correct it on {self.hatchery} (Facility › Sites, its Reports tab).', said)
        self.assertEqual(result.content['identity']['organisation_number'], WRONG)      # as it is stored, never another
        self.assertContains(self.client.get(reverse('reports:report_detail', args=[report.pk])), 'look the number up on brreg.no')

    def test_the_operators_wrong_number_is_said_of_the_slaughter_report(self):
        self.facility.operator = Supplier.objects.create(name='Fjord Slakteri AS', code='FSL', supplies=['slaughter'],
                                                         organisation_number=f'NO{WRONG}MVA')
        self.facility.save()
        result = compute.compute(self.report(Report.Kind.SLAUGHTER_PLANNED, WEEK_47))
        self.assertIn(f'{WRONG} is not a Norwegian organisation number', ' '.join(result.problems))
        self.assertIn('Correct it on Fjord Slakteri AS (FSL), which files for Fjord Slakteri (M123) (Purchasing › Suppliers).',
                      ' '.join(result.problems))
        self.assertEqual(result.content['facility']['organisation_number'], WRONG)

    def test_one_filed_before_the_check_was_asked_needs_no_correction(self):
        self.october()
        Site.objects.filter(pk=self.hatchery.pk).update(organisation_number=WRONG)
        report = Report.objects.get(pk=self.report(Report.Kind.SMOLT, OCTOBER).pk)
        with mock.patch.object(organisation, 'fits', return_value=True):
            services.submit(self.user, report, submitted_at=timezone.now(), channel='altinn', reference='AR-1',
                            version=report.version, content_sha256=previewed(report))
        report = Report.objects.get(pk=report.pk)
        self.assertFalse(any(services.differences(report).values()))
        shown = self.client.get(reverse('reports:report_detail', args=[report.pk]))
        self.assertContains(shown, WRONG)
        self.assertNotContains(shown, 'a correction is needed')
