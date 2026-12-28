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


class NamedByItsClockTests(PlanCase):
    def test_a_stretch_and_its_log_say_the_time_of_the_page(self):
        Site.objects.filter(pk=self.dept_a.site_id).update(timezone='Europe/Oslo')
        record = services.enter_presence(self.lead, self.person, datetime(2026, 3, 2, 23, 30, tzinfo=utc.utc),
                                         datetime(2026, 3, 3, 7, 0, tzinfo=utc.utc), 'Forgot')
        self.assertEqual(str(record), 'Ola Haugland: 03.03.2026 00:30')
        self.assertEqual(AuditLog.objects.filter(entity_id=str(record.pk)).latest('pk').entity_label, str(record))

    def test_days_are_written_as_everywhere_else(self):
        self.leave(d(9), d(10))
        self.assertEqual(str(LeaveRequest.objects.get()), 'Ola Haugland: 09.03.2026 – 10.03.2026')
        self.assertEqual(str(self.plan(WED, self.early)[0]).split(':')[0], 'Ola Haugland, 04.03.2026')


class AttendanceReadsTests(PlanCase):
    def test_the_stretches_are_read_once(self):
        """Every condition stands on the row; the list of every stretch ever reached is not made first."""
        self.ola.groups.add(role('Office all', 'view_attendancerecord'))
        ProductionDepartment.objects.filter(pk=self.dept_b.pk).update(manager=self.lead)
        for who in (self.lead, self.ola, self.boss):
            for realm in (None, scope.PRODUCTION, scope.OFFICE):
                sql = str(scope.stretches(who, read.governed(AttendanceRecord.objects.all()), realm).query)
                self.assertEqual(sql.count('FROM "attendance_records"'), 1, (who.username, realm))
