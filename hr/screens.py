"""What the data map (core.datamap) cannot read from the code, for the HR tables: the placements a person's form writes through
a service, the decisions on a leave request, a person's own clock-in, the roster's batch plan, and the rows nobody deletes.
The tabs of people, attendance, leave requests and plans hand every save to hr.services, their one writer."""
from core.datamap import Screen, machine, no, system

from . import views

RESTORE = no('not brought back on Deleted records: hr.services is its one writer, so a voided or removed one is entered again on its page, '
             'where the rules run')

SCREENS = {
    'Employee': Screen(
        restore=RESTORE,
        delete=no('a person leaves with a last day (left_on); the record and its history stay readable'),
        extra_fields={
            'department': 'chooses the department of the dated placement the Placement tab writes (hr.services.move)',
            'title': 'the title of that placement',
            'from_day': 'the day that placement starts',
        },
        note='Where a person works is a dated placement, not a column: the Placement tab saves it through hr.services.move. '
             'The form saves through hr.services.add_employee and change_employee; a last day is hr.services.leave_company.',
    ),
    'Posting': Screen(
        restore=RESTORE,
        part_of='hr.Employee',
        columns={'*': system('written by hr.services.move from the Placement tab of the employee form, and closed by a last day')},
        read=(views.organisation_chart,),
        note='One placement covers any day (exclusion constraint); a move closes the open one the day before.',
    ),
    'ShiftAssignment': Screen(
        restore=RESTORE,
        create=(views.plan, views.copy_week), edit=(views.plan,), delete=(views.plan,),
        note='A cell is planned on its own dialog (hr.services.plan_day), in a batch (hr.services.plan_shifts) or by copying a '
             'week to empty days (hr.services.copy_week): all cells or none, by the same rules.',
    ),
    'AttendanceRecord': Screen(
        restore=RESTORE,
        create=(views.punch,), edit=(views.punch,), read=(views.today, views.on_site),
        columns={'via': system('self for a person\'s own clock-in and out, entered for a lead\'s form and for a stretch '
                               'whose time a lead\'s correction changed (a forgotten clock-out closed by hand)')},
        note="A person's own clock-in and clock-out are written by hr.services at the server's time; a clock-in left open "
             "longer than Shift planning settings' limit is a forgotten clock-out, closed on the Attendance page. The "
             "Attendance page's entries, corrections and voids are hr.services.enter_presence, correct_presence and "
             "void_presence.",
    ),
    'ClockOutProposal': Screen(
        restore=RESTORE,
        part_of='hr.AttendanceRecord',
        create=(views.give_clock_out,), edit=(views.give_clock_out,), read=(views.today, views.on_site, views.confirm_clock_out),
        delete=no('the person changes it while the stretch is open; it goes with a voided stretch'),
        columns={'record': system('the open stretch of the person who gives the time'),
                 'left_at': system('typed by the person in the dialog "Give the time you left"')},
        note='A proposal, never a clock-out: the stretch is closed by hr.services.correct_presence alone, with this time '
             '(hr.services.confirm_clock_out) or another.',
    ),
    'LeaveRequest': Screen(
        restore=RESTORE,
        edit=(views.approve, views.reject, views.cancel),
        delete=no('a wrong request is cancelled, not deleted'),
        columns={'status': system('moved by approve, reject and cancel (hr.services.decide_leave, cancel_leave)'),
                 'decision_note': system('typed in the reject dialog'),
                 'decided_by': system('the person who approved or rejected it'),
                 'decided_at': system('when it was decided, or when a type that needs no approval was filed')},
        note='One approval step: Edit also approves, rejects and cancels; nobody decides their own request. Filed and '
             'changed through hr.services.file_leave and change_leave.',
    ),
    'SchedulingSettings': Screen(
        unread={'singleton': machine('keeps the table to one row')},
        create=no('the migration makes the one row'),
        delete=no('there is always exactly one row (the database refuses a delete)'),
    ),
}
