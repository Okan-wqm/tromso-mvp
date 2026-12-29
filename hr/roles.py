"""The production roles as data (core.roles: starting points for Company › Administration › Roles, never made on migrate, a
role that exists kept as it is), made by `manage.py hr_roles` or chosen on the Roles page.

- Production manager: Today & attendance (and the Attendance history: the same right) with entering presence by hand and
  correcting a stretch (closing a forgotten clock-out), the Shift schedule with planning and clearing a day, Leave requests
  with deciding, for every production person (All production: a department without a manager too), and every name on People
  on site (Names on site), the office's people among them: an evacuation needs one person who can read out the whole list.
  No voiding of a stretch, no Team list, no chart, no settings, no office people anywhere else, no leave reason. The owner
  added clearing a day and entering and correcting attendance on 2026-11-10 (F-203); migration hr/0012 gives them to a role
  made before. Names on site is in a role made from now on: a role a farm has already is given it by its administrator, and
  until somebody reads every name the page and the Roles page say so.
- Production worker: their own Today (clock in and out), their own week with the Crew block, their own leave requests."""
from django.utils.translation import gettext_lazy as _, gettext_noop

from core import roles
from core.roles import Preset, permission  # noqa: F401  (the tests take a right off by its name)

PRESETS = (
    Preset(gettext_noop('Production manager'), (
        'hr.view_attendancerecord', 'hr.add_attendancerecord', 'hr.change_attendancerecord',
        'hr.view_shiftassignment', 'hr.add_shiftassignment', 'hr.change_shiftassignment', 'hr.delete_shiftassignment',
        'hr.view_leaverequest', 'hr.add_leaverequest', 'hr.change_leaverequest', 'hr.all_production_employee',
        'hr.on_site_attendancerecord'),
        can=_('Leads the people of production: sees who is at work, enters and corrects attendance, plans and clears shifts '
              'and decides leave requests, for everyone placed in a production department. Reads the name of everyone on '
              'site, the office’s people too, for an evacuation.'),
        cannot=_('Cannot void attendance, open the list of people, read why somebody is on leave or see more of the office’s '
                 'people than who is on site. It opens no page of the fish.')),
    Preset(gettext_noop('Production worker'), (
        'hr.view_attendancerecord', 'hr.view_shiftassignment', 'hr.crew_shiftassignment', 'hr.view_leaverequest',
        'hr.add_leaverequest'),
        can=_('Clocks in and out, reads their own shifts and who is on shift with them, and asks for leave.'),
        cannot=_('Cannot plan a shift, decide leave or see anybody else’s attendance or leave. It opens no page of the '
                 'fish.')),
)


def create():
    """Makes each production role that does not exist yet, by its English name. Returns [(name, created)]."""
    return roles.create(PRESETS)
