"""The HR tabs, each declared once on top of core.crud; importing this package declares them all."""
from .attendance import AttendanceRecordResource
from .department import OfficeDepartmentResource
from .employee import EmployeeResource
from .leave import LeaveAllowanceResource, LeaveRequestResource, LeaveTypeResource
from .roster import ShiftAssignmentResource
from .scheduling import HolidayResource, SchedulingSettingsResource, ShiftResource, WorkingTimeGroupResource

__all__ = ['AttendanceRecordResource', 'EmployeeResource', 'HolidayResource', 'LeaveAllowanceResource', 'LeaveRequestResource', 'LeaveTypeResource', 'OfficeDepartmentResource', 'SchedulingSettingsResource',
           'ShiftAssignmentResource', 'ShiftResource', 'WorkingTimeGroupResource']
