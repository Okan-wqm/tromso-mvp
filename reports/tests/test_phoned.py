"""A notice given by telephone is recorded from its page while something is missing (HRP-2): the button of a notice that is
not ready can be pressed and the page says which filing it takes; a report of a period that is not ready keeps it disabled.
The refusal of every other channel is the service's (test_notices.py)."""
import re

from django.urls import reverse

from farm.models import Site

from ..models import Report
from .test_notices import NoticeTestCase

ONLY_BY_TELEPHONE = ('It is not ready: only a notice given by telephone can be recorded now. What is missing is kept with the '
                     'filing.')


def button(page):
    """The tag of Record as filed on a report's page."""
    return re.search(r'<button type="submit"[^>]*>Record as filed</button>', page.content.decode()).group(0)


class PhonedFromThePageTests(NoticeTestCase):
    def page(self, report, look):
        return self.client.get(reverse('reports:report_detail', args=[report.pk]), {'ui': look})

    def test_a_notice_that_is_not_ready_can_be_recorded_as_phoned_from_its_page(self):
        _response, report = self.notice(found_at='', what_happened='')
        for look in ('classic', 'next'):
            with self.subTest(look):
                page = self.page(report, look)
                self.assertContains(page, 'Say when it was found.')                 # what is missing stays said
                self.assertContains(page, ONLY_BY_TELEPHONE)
                self.assertNotIn('disabled', button(page))
        self.assertContains(self.file(report, channel='altinn', reference='AR-1'), 'It is not ready:')
        self.assertContains(self.file(report, channel='telephone', reference=''), 'Recorded as filed.')
        self.assertEqual(Report.objects.get(pk=report.pk).channel, 'telephone')

    def test_a_notice_that_is_ready_says_nothing_of_it(self):
        _response, report = self.notice()
        for look in ('classic', 'next'):
            page = self.page(report, look)
            self.assertNotContains(page, ONLY_BY_TELEPHONE)
            self.assertNotIn('disabled', button(page))

    def test_a_report_of_a_period_that_is_not_ready_keeps_the_button_disabled(self):
        Site.objects.filter(pk=self.hatchery.pk).update(organisation_number='')
        self.october()
        _response, report = self.start()
        for look in ('classic', 'next'):
            page = self.page(report, look)
            self.assertNotContains(page, ONLY_BY_TELEPHONE)
            self.assertIn('disabled', button(page))
