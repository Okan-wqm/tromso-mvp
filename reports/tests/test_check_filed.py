"""`manage.py check_reports` on what was filed and is no longer as it was filed (FBK-10): a row put on another kind, period, day or
site, a content rewritten together with its hash, a filed report gone. The database refuses each of them (chk_regulatory_reports_kept,
reports/0002), so they are made here past it, as a hand edit with the triggers off makes them. The product itself leaves nothing to
find: a filing, a correction and a site renamed since."""
from datetime import date

from django.db import DatabaseError, connection, transaction

from farm.models import Site

from .. import compute, integrity, services
from ..models import Report, ReportSnapshot
from ..periods import WEEK, Period
from .test_notices import NoticeTestCase


class FiledAsItWasTests(NoticeTestCase):
    def setUp(self):
        super().setUp()
        self.october()
        _response, self.smolt = self.start()
        self.assertContains(self.file(self.smolt, submitted_at='2026-11-02T09:30'), 'Recorded as filed.')
        _response, self.told = self.notice()
        self.assertContains(self.file(self.told, submitted_at='2026-11-02T09:40'), 'Recorded as filed.')

    def past_the_database(self, work):
        """What `work` leaves for the check to find; undone after it."""
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute('SET LOCAL session_replication_role = replica')
            work()
            found = integrity.problems()
            transaction.set_rollback(True)
        self.assertEqual(integrity.problems(), [])
        return found

    def changed(self, report, **fields):
        return self.past_the_database(lambda: Report.all_objects.filter(pk=report.pk).update(**fields))

    def test_what_the_product_leaves_has_nothing_to_find(self):
        services.start_correction(self.user, self.smolt)
        self.assertEqual(integrity.problems(), [])
        Site.objects.filter(pk=self.hatchery.pk).update(name='Renamed since')              # its number and code are the site's still
        self.assertEqual(integrity.problems(), [])

    def test_a_row_that_is_not_what_was_filed(self):
        name = f'Smolt {self.smolt.pk}'
        self.assertEqual(self.changed(self.smolt, period_start=date(2026, 9, 1)),
                         [f'{name}: its period is 2026-09, the content it was filed with says 2026-10.'])
        self.assertEqual(self.changed(self.smolt, site=self.sea),
                         [f'{name}: it is of Fjord (FJ), the content it was filed with names Hatchery, HA, 12345.'])
        self.assertEqual(self.changed(self.smolt, kind='cleaner_fish'),
                         [f'{Report(kind="cleaner_fish").get_kind_display()} {self.smolt.pk}: its kind is cleaner_fish, the '
                          f'content it was filed with says smolt.'])
        self.assertEqual(self.changed(self.told, occurred_on=date(2026, 10, 1)),
                         [f'{self.told.get_kind_display()} {self.told.pk}: its day is 2026-10-01, the content it was filed with '
                          f'says 2026-10-20.'])

    def test_a_content_rewritten_with_its_hash(self):
        """A content and its hash changed together agree with each other, and not with the log, which cannot change."""
        content = ReportSnapshot.objects.get(report=self.smolt).content | {'units': []}
        found = self.past_the_database(lambda: ReportSnapshot.objects.filter(report=self.smolt).update(
            content=content, content_sha256=compute.content_hash(content)))
        self.assertEqual(found, [f'Smolt {self.smolt.pk}: the hash of the frozen content is not the one the activity log has of '
                                 f'its filing.'])

    def test_a_filing_of_the_log_whose_report_is_gone_or_a_draft_again(self):
        def erase():
            ReportSnapshot.objects.filter(report=self.smolt).delete()
            Report.all_objects.filter(pk=self.smolt.pk)._raw_delete('default')
        found = self.past_the_database(erase)
        self.assertEqual(len(found), 1, found)
        self.assertIn(f'({self.smolt.pk}) was filed, as the activity log says, and the report is gone', found[0])
        found = self.changed(self.smolt, submitted_at=None, submitted_by=None, channel='', reference='', deadline_on=None,
                             filed_late=None)
        self.assertEqual(found, [f'Smolt {self.smolt.pk} is a draft, and the activity log has its filing.',
                                 f'Smolt {self.smolt.pk} is a draft and has a frozen content.'])

    def test_the_database_lets_none_of_it_happen(self):
        """What the check says is forbidden is: a filed report is deleted neither for good nor softly."""
        for forbidden in (lambda: Report.all_objects.filter(pk=self.smolt.pk)._raw_delete('default'),
                          lambda: Report.all_objects.filter(pk=self.smolt.pk).update(is_deleted=True),
                          lambda: Report.all_objects.filter(pk=self.smolt.pk).update(period_start=date(2026, 9, 1))):
            with self.assertRaises(DatabaseError), transaction.atomic():
                forbidden()

    def test_a_planned_slaughter_is_of_its_facility(self):
        report = self.report(Report.Kind.SLAUGHTER_PLANNED, Period.of(WEEK, date(2026, 11, 16)))
        content = {'kind': 'slaughter_planned', 'period': '2026-W47',
                   'facility': {'name': self.facility.name, 'approval_number': self.facility.approval_number}}
        self.assertEqual(integrity._not_its_own(report, content), [])
        content['facility'] = {'name': 'Another', 'approval_number': 'X-1'}
        self.assertEqual(integrity._not_its_own(report, content),
                         [f'it is of {self.facility}, the content it was filed with names Another, X-1'])
