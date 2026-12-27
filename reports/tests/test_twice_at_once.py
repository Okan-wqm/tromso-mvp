"""Two people who close the same due report, or record the same yearly duty as done, at the same moment (HRP-C1): the second is
told so on the dialog, never shown a server error, and nothing is logged as made by that person. The other's row is written between
the check and the insert, as a second transaction's commit would be."""
from datetime import date
from unittest import mock
from urllib.parse import urlencode

from django.urls import reverse

from core.models import AuditLog

from .. import due
from ..kinds import ReportKind
from ..models import DueClosure, OutsideDutyDone
from .test_due import DueTestCase


class TwiceAtOnceTests(DueTestCase):
    def while_the_other_commits(self, model):
        """`model`'s check passes, then the other person's row of the same key is there."""
        real = model.full_clean

        def check(row, *args, **kwargs):
            real(row, *args, **kwargs)
            model.objects.bulk_create([model(**{field.attname: getattr(row, field.attname)
                                                for field in model._meta.concrete_fields if field.name != 'id'})])
        return mock.patch.object(model, 'full_clean', check)

    def logged(self, model):
        """Whether the second person's row is in the log as made. (Here the first's goes back with it: one transaction.)"""
        return AuditLog.objects.filter(entity_type=model._meta.verbose_name, action='create').exists()

    def test_a_report_closed_by_two_people_at_once(self):
        self.october()
        row = next(row for row in due.due().rows if row.kind == ReportKind.SMOLT)
        address = f"{reverse('reports:due_close')}?{urlencode(row.start_query)}"
        with self.while_the_other_commits(DueClosure):
            response = self.client.post(address, {'reason': 'Filed elsewhere'})
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, 'This report is closed already.', status_code=422)
        self.assertFalse(self.logged(DueClosure))

    def test_a_duty_recorded_by_two_people_at_once(self):
        address = f"{reverse('reports:duty_done')}?{urlencode({'duty': 'driftsplan', 'site': self.sea.pk, 'year': 2026})}"
        with self.while_the_other_commits(OutsideDutyDone):
            response = self.client.post(address, {'done_on': date(2026, 9, 28).isoformat(), 'reference': ''})
        self.assertContains(response, 'This duty is recorded as done for this site and year.', status_code=422)
        self.assertFalse(self.logged(OutsideDutyDone))
