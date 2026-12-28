"""What the lists offer and say: the marks of the schedule in words (HR-C9), one's own row without buttons that lead to a
refusal (HR-C8, HR-C11), a record named by the clock its page shows (HR-C10), and the attendance page's reads (HR-C4)."""
from datetime import datetime, timezone as utc

from django.urls import reverse

from core.models import AuditLog
from farm.models import ProductionDepartment, Site
from farm.tests.helpers import role

from .. import read, scope, services
from ..models import AttendanceRecord, LeaveRequest
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, d


class AttendanceReadsTests(PlanCase):
    def test_the_stretches_are_read_once(self):
        """Every condition stands on the row; the list of every stretch ever reached is not made first."""
        self.ola.groups.add(role('Office all', 'view_attendancerecord'))
        ProductionDepartment.objects.filter(pk=self.dept_b.pk).update(manager=self.lead)
        for who in (self.lead, self.ola, self.boss):
            for realm in (None, scope.PRODUCTION, scope.OFFICE):
                sql = str(scope.stretches(who, read.governed(AttendanceRecord.objects.all()), realm).query)
                self.assertEqual(sql.count('FROM "attendance_records"'), 1, (who.username, realm))
