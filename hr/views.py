"""The HR pages that are not a tab: the roster's batch plan (several cells at once), the decisions on a leave request, Today, the
team overview and the organisation chart. Each is served in Company › HR and again under Production › Team (core.crud.Mount):
the request carries the mount, the reads take its realm, and every link and return stays in it."""
import uuid
from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.utils.translation import gettext as _, ngettext, pgettext
from django.views.decorators.http import require_POST

from core import audit, csvfile, dialogs, listprops as L, navigation, query, sealing, stack
from core.crud import DRAFT, done, mount_of, mounted_name
from core.dates import read_day
from core.models import AccessEvent
from core.ui import is_next
from core.widgets import NONE
from farm.stock.dates import site_today

from . import leave, read, rules, scope, services, units
from .forms.attendance import ClockOutConfirmForm, ClockOutGivenForm
from .forms.roster import CopyWeekForm, week_said
from .models import AttendanceRecord, ClockOutProposal, Employee, Shift

OFF, CLEAR = 'off', 'clear'


def _here(request, url_name, *args):
    """The address of an HR route under the mount the request came by."""
    return reverse(mounted_name(url_name, mount_of(request)), args=args)


def _return(request, default):
    """Where a post goes back to: the page that sent it (`next`, an address of this site), else `default`. A foreign or
    malformed `next` is ignored."""
    back = request.POST.get('next', '')
    if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure()):
        return back
    return default


def parse_cells(values):
    """[(employee id, day)] from 'employee id:YYYY-MM-DD' strings; None when one is malformed."""
    cells = []
    for value in values:
        employee, _separator, text = value.partition(':')
        day = read_day(text)                         # the one day parser: ISO, inside the window of dates
        try:
            cells.append((uuid.UUID(employee), day))
        except ValueError:
            return None
        if day is None:
            return None
    return cells


@require_POST
def plan(request):
    """Sets one shift, planned off or nothing on every cell sent (`cells`, repeated; `shift`: a shift's id, `off` or
    `clear`), all or none. The service asks the reach of the cells (once, for all of them: hr.scope.cells_reached); a
    cell of a person the user does not reach at all (a forged id, a day before a newcomer is theirs) is a 404 and
    writes nothing. A blocking finding, one's own cell or more cells than the platform allows in one go refuses the
    batch with the reason; warnings are told after the save. Someone with no right to plan is refused before the
    request is read."""
    if not services.can_plan(request.user):
        raise PermissionDenied
    cells = parse_cells(request.POST.getlist('cells'))
    if not cells:
        return HttpResponseBadRequest()
    choice = request.POST.get('shift', '')
    if choice == OFF:
        shift = None
    elif choice == CLEAR:
        shift = services.CLEAR
    else:
        try:
            shift = Shift.objects.get(pk=choice, status=Shift.Status.ACTIVE)
        except (Shift.DoesNotExist, ValueError, ValidationError):
            return HttpResponseBadRequest()
    reachable = {employee.pk: employee for employee in Employee.objects.filter(pk__in=[pk for pk, _day in cells])}
    if any(pk not in reachable for pk, _day in cells):
        raise Http404
    target = _return(request, _here(request, 'hr:shiftassignment_list'))
    chosen, warnings, cleared = [(reachable[pk], day) for pk, day in cells], [], 0
    try:
        if shift is services.CLEAR:
            cleared = services.clear_shifts(request.user, chosen)
        else:
            warnings = services.plan_shifts(request.user, chosen, shift)
    except services.NotReached:
        raise Http404 from None
    except PermissionDenied:
        raise
    except ValidationError as error:
        for message in error.messages:
            messages.error(request, message)
        return redirect(target)
    except IntegrityError:
        messages.error(request, _('Someone planned one of these days at the same time. Look at the week again.'))
        return redirect(target)
    if shift is not services.CLEAR:
        messages.success(request, ngettext('%(count)d day planned.', '%(count)d days planned.', len(cells))
                         % {'count': len(cells)})
    elif cleared:
        messages.success(request, ngettext('The plan of %(count)d day was cleared.', 'The plans of %(count)d days were '
                                           'cleared.', cleared) % {'count': cleared})
    else:
        messages.info(request, _('The days you selected had no plan: nothing was cleared.'))
    for employee, finding in warnings:
        messages.warning(request, f'{employee}: {rules.text(finding)}')
    return redirect(target)


def copy_week(request):
    """Copy the plan of a week (`?week=`, any day of it; `?department=`, as the schedule's own address) to another: what would
    be copied, for whom, what is left out and what the rules say, shown first; then all of it for the people ticked, or
    nothing (hr.services.copy_week)."""
    if not all(request.user.has_perm(permission) for permission in services.COPY_PERMISSIONS):
        raise PermissionDenied
    from .resources import ShiftAssignmentResource
    start = rules.monday(read_day(request.GET.get('week')) or site_today(None))
    department, realm = units.find(request.GET.get('department', '')), scope.realm_for(request)
    schedule = _here(request, 'hr:shiftassignment_list')

    def of(monday):
        """The schedule's address on a week, of the same department."""
        kept = {'week': monday.isoformat(), **({'department': request.GET['department']} if department is not None else {})}
        return f'{schedule}?{urlencode(kept)}'

    form = CopyWeekForm(request.POST if request.method == 'POST' else None, start=start,
                        read=lambda to: services.week_copy(request.user, start, to, department, realm))
    sent = request.method == 'POST' and DRAFT not in request.POST
    if sent and form.is_valid():
        people = {uuid.UUID(value) for value in form.cleaned_data['people']}
        try:
            count, warnings = services.copy_week(request.user, start, form.cleaned_data['to'], people, department, realm)
        except ValidationError as error:
            form.add_error(None, error.messages)
        except IntegrityError:
            form.add_error(None, _('Someone planned one of these days at the same time. Look at the week again.'))
        else:
            messages.success(request, ngettext('%(count)d day planned.', '%(count)d days planned.', count) % {'count': count})
            if warnings:
                messages.warning(request, ngettext(
                    'The rules mark %(count)d thing in what was copied: read it under the schedule.',
                    'The rules mark %(count)d things in what was copied: read them under the schedule.',
                    len(warnings)) % {'count': len(warnings)})
            return done(request, of(form.cleaned_data['to']))
    mount = mount_of(request)
    return dialogs.page(request, 'hr/roster_copy.html', {
        'form': form, 'heading': _('Copy the plan of a week'), 'group': ShiftAssignmentResource.group(mount),
        'title': ShiftAssignmentResource.title(mount), 'copied': week_said(start),
        'department': department, 'back_url': of(start)}, refused=sent)


# ---- leave: decide and cancel -------------------------------------------------------------------------------------
def leave_request(request, pk):
    """The request, if it is in the viewer's team: any other is a 404 (the same scope as every page of the tab)."""
    from .resources.leave import LeaveRequestResource
    if not request.user.has_perm('hr.view_leaverequest'):
        raise PermissionDenied
    return get_object_or_404(LeaveRequestResource.visible(request), pk=pk)


def _back(request):
    return done(request, _return(request, _here(request, 'hr:leaverequest_list')))


def _said(request, already):
    """A request decided already: a notice when it holds the decision asked, else an error (services.AlreadyDecided)."""
    (messages.info if already.same else messages.error)(request, ' '.join(already.messages))


def _run(request, call, done_message):
    try:
        call()
    except services.AlreadyDecided as already:
        _said(request, already)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    except PermissionDenied:
        raise
    else:
        messages.success(request, done_message)
    return _back(request)


def _decision(request, template, item, decision, title, **extra):
    """The dialog of an approval, a rejection or a cancellation: classic, or drawn by the record-form island in the new look (hr/dialogs.py)."""
    from .forms.leave import LeaveCancelForm, LeaveDecisionForm
    form = (LeaveCancelForm if decision == 'cancel' else LeaveDecisionForm)(initial={'version': item.version})
    return dialogs.page(request, template, {
        'object': item, 'title': title, 'group': _('Leave requests'), 'heading': title, 'eyebrow': _('Leave requests'),
        'decision': decision, 'form': form, 'back_url': _here(request, 'hr:leaverequest_list'), **extra})


def _decided(request):
    """What the dialog posted: the note, and the version of the request it showed (None when none was sent)."""
    return request.POST.get('note', ''), request.POST.get('version') or None


def _undecidable(request, item, approve):
    """The answer to opening the decision of a request that cannot be decided now: one decided already is said, on the
    list (review D5-1); anyone who may not decide it is refused. None: it can be decided."""
    try:
        services.check_decidable(request.user, item, approve)
    except services.AlreadyDecided as already:
        _said(request, already)
        return _back(request)
    return None


def approve(request, pk):
    """GET: the dialog that lists the person's planned shifts inside the request (hr.read.leave_impact), to replace them;
    POST: approves the request. The shifts never block the approval."""
    item = leave_request(request, pk)
    if request.method == 'POST':
        return _run(request, lambda: services.decide_leave(request.user, item, True, *_decided(request)),
                    _('The request was approved.'))
    refused = _undecidable(request, item, True)
    if refused is not None:
        return refused
    return _decision(request, 'hr/leave_approve.html', item, 'approve', _('Approve the request'),
                     impact=read.leave_impact(request.user, item), left=leave.left_of(item))


def reject(request, pk):
    """GET: the dialog asking for a note; POST: rejects the request with it."""
    item = leave_request(request, pk)
    if request.method == 'POST':
        return _run(request, lambda: services.decide_leave(request.user, item, False, *_decided(request)),
                    _('The request was rejected.'))
    refused = _undecidable(request, item, False)
    if refused is not None:
        return refused
    return _decision(request, 'hr/leave_reject.html', item, 'reject', _('Reject the request'))


@require_POST
def shorten(request, pk):
    """A decider ends an approved leave earlier (hr.services.shorten_leave): `last_day`, the new last day, typed in the
    shared day box (core.dates.read_day says a text that is no day back to the person; nothing changes)."""
    item = leave_request(request, pk)
    last_day = read_day(request.POST.get('last_day', ''), request)
    if last_day is None:
        return _back(request)
    return _run(request, lambda: services.shorten_leave(request.user, item, last_day), _('The leave was shortened.'))


def cancel(request, pk):
    """GET: the dialog that asks, with what it does (there is no way back: the person files again); POST: cancels."""
    item = leave_request(request, pk)
    if request.method == 'POST':
        return _run(request, lambda: services.cancel_leave(request.user, item, seen=_decided(request)[1]),
                    _('The request was cancelled.'))
    if not services.can_cancel(request.user, item):
        raise PermissionDenied
    return _decision(request, 'hr/leave_cancel.html', item, 'cancel', _('Cancel the request'))


# ---- today & attendance -------------------------------------------------------------------------------------------
def _today_context(request):
    """The board, the person's own open stretch and, when it is a forgotten clock-out, what they are told instead of the
    buttons (services.forgotten_refusal) and the time they gave, if they did; a forgotten row carries the address of its
    stretch for who may correct it, and where it is closed with the time its person gave."""
    own = services.own_employee(request.user)
    open_punch = services.open_stretch(own) if own else None
    open_zone = read.governing(own, open_punch.clock_in).zone if open_punch else None
    refusal = services.forgotten_refusal(open_punch)
    board = read.board(request.user, realm=scope.realm_for(request))
    if request.user.has_perm('hr.change_attendancerecord'):
        for row in board.rows:
            if row.open_record is not None and not services.own_record(request.user, row.employee):
                row.close_url = _here(request, 'hr:attendancerecord_edit', row.open_record)
                if row.said_left is not None:
                    row.confirm_url = _here(request, 'hr:clock_out_confirm', row.open_record)
    return {'board': board, 'own': own, 'open_punch': open_punch, 'open_zone': open_zone,
            'forgotten': ' '.join(refusal.messages) if refusal is not None else '',
            'said_left': read.said_left([own.pk]).get(own.pk) if refusal is not None else None,
            'can_enter': request.user.has_perm('hr.add_attendancerecord'), 'states': rules.STATES}


# The board's tiles as the parts of the people planned today (each such person in exactly one: read.TILES), in the new
# look's stacked bar: their words (the tiles' msgids) and tones.
# The design's (Company Panel v2, People today): here now in ink, not in yet as a dashed outline, absent in the warning
# colour, on leave on the sunken ground; the four always in the legend, the others when someone is in them.
PLANNED_PARTS = (('here', 'ink'), ('not_in', 'hold'), ('absent', 'warning'), ('on_leave', 'light'),
                 ('upcoming', 'neutral'), ('done', 'note'), ('forgotten', 'critical'))
ALWAYS_SAID = {'here', 'not_in', 'absent', 'on_leave'}
# The tiles in the design's order (on site now and planned today come first)
TILE_ORDER = ('done', 'here', 'upcoming', 'not_in', 'absent', 'on_leave', 'forgotten')


def _tile_words():
    return {'upcoming': _('Upcoming'), 'here': _('Here now'), 'not_in': _('Not in yet'), 'absent': _('Absent'),
            'on_leave': _('On leave'), 'done': pgettext('attendance', 'Done'), 'forgotten': _('Clock-out forgotten')}


def _today_next(request, context):
    """The new look's board (hr/_board_next.html): the classic board's context and the people planned today as a stacked
    bar of the board's own tiles, which add up to Planned today."""
    board = context['board']
    counts, words = {tile.key: tile.count for tile in board.tiles}, _tile_words()
    tiles = sorted(board.tiles, key=lambda tile: TILE_ORDER.index(tile.key))
    # one line under On site now: the clock-outs forgotten among them, which make the figure doubtful, else the sites
    sites = ' · '.join(f'{name} {count}' for name, count in board.split_sites)
    forgotten = ngettext('%(open)s of them open more than %(hours)s hours: clock-out forgotten',
                         '%(open)s of them open more than %(hours)s hours: clock-out forgotten', board.forgotten_open) % {
                             'open': board.forgotten_open, 'hours': board.forgotten_after_hours} if board.forgotten_open else ''
    return {**context, 'tiles_next': tiles, 'poll_seconds': 30, 'on_site_said': forgotten or sites or _('all teams'),
            'board_how': [L.how(_('Everyone clocked in, all teams'), _('On site now'), items=[sites])],
            'planned_people': ngettext('%(total)s person', '%(total)s people', board.planned) % {'total': board.planned},
            'planned_stack': stack.stack(_('Planned today'), [
                stack.part(key, words[key], counts.get(key, 0), tone) for key, tone in PLANNED_PARTS
                if key in ALWAYS_SAID or counts.get(key, 0)], titled=False)}     # the plate's heading says it


def today(request):
    """People today: who is where now, worked out on each site's clock, with the person's own clock in and out. The
    new look (core.ui.is_next) is drawn by the server too (hr/today_next.html), so the one poll draws its board again."""
    if not request.user.has_perm('hr.view_attendancerecord'):
        raise PermissionDenied
    place = navigation.page(mounted_name('hr:today', mount_of(request)))
    context = {'title': place.entry.label, 'eyebrow': place.heading, 'base_template': 'app_base.html',
               **_today_context(request)}
    if is_next(request):
        return render(request, 'hr/today_next.html', _today_next(request, context))
    return render(request, 'hr/today.html', context)


def today_board(request):
    """The board alone, as the page polls it (frontend/poll.ts): the server draws every figure again, in the look the page
    is in (the cookie the poll sends)."""
    if not request.user.has_perm('hr.view_attendancerecord'):
        raise PermissionDenied
    if is_next(request):
        return render(request, 'hr/_board_next.html', _today_next(request, _today_context(request)))
    return render(request, 'hr/_board.html', _today_context(request))


def on_site(request):
    """People on site: who is clocked in, site by site, to be read out or printed for an evacuation (hr.read.on_site). It is
    the state of the moment it was asked for, and says so: it is not polled, so no name changes under a finger and every
    opening is one row of the read log."""
    if not any(request.user.has_perm(permission) for permission in read.READS_PEOPLE):
        raise PermissionDenied
    found = read.on_site(request.user)
    sealing.log_access(AccessEvent.Kind.VIEW, audit.entity_type_of(AttendanceRecord),
                       'people on site, every name' if found.every_name else 'people on site, own people',
                       route=request.resolver_match.view_name)
    place = navigation.page(mounted_name('hr:today', mount_of(request)))
    response = render(request, 'hr/on_site.html', {
        'title': _('People on site'), 'eyebrow': f'{place.heading} · {place.entry.label}', 'base_template': 'app_base.html',
        'found': found, 'today_url': _here(request, 'hr:today') if request.user.has_perm(place.entry.perm) else ''})
    response['Cache-Control'] = 'no-store'          # the browser's Back must not bring an old list as if it were read now
    return response


@require_POST
def punch(request, direction):
    """The person's own clock in or clock out, at the server's time."""
    if direction not in ('in', 'out'):
        raise Http404
    call = services.clock_in if direction == 'in' else services.clock_out
    try:
        call(request.user)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('You are clocked in.') if direction == 'in' else _('You are clocked out.'))
    return redirect(_return(request, _here(request, 'hr:today')))


def _clock_out_dialog(request, form, heading, back, refused=False, **said):
    """The dialog of a forgotten clock-out's time, the person's and the lead's (hr/clock_out_given.html, hr/dialogs.py)."""
    place = navigation.page(mounted_name('hr:today', mount_of(request)))
    return dialogs.page(request, 'hr/clock_out_given.html', {
        'form': form, 'heading': heading, 'eyebrow': f'{place.heading} · {place.entry.label}', 'back_url': back, **said},
        refused=refused)


def give_clock_out(request):
    """The person says when they left, for their own forgotten clock-out (hr.services.propose_clock_out). The stretch stays open
    until a lead closes it; asked for with nothing forgotten, it says so on Today."""
    own = services.own_employee(request.user)
    if own is None or not request.user.has_perm('hr.view_attendancerecord'):
        raise PermissionDenied
    back, record = _here(request, 'hr:today'), services.open_stretch(own)
    if services.forgotten_refusal(record) is None:
        messages.error(request, services.nothing_forgotten())
        return done(request, back)
    sent = request.method == 'POST'
    form = ClockOutGivenForm(request.POST if sent else None, employee=own, given=read.said_left([own.pk]).get(own.pk))
    if sent and form.is_valid():
        try:
            services.propose_clock_out(request.user, form.cleaned_data['clock_out'])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            if form.told:
                messages.info(request, form.told)
            messages.success(request, _('The time you left was sent to your lead, or whoever keeps attendance for you.'))
            return done(request, back)
    return _clock_out_dialog(request, form, _('Give the time you left'), back, refused=sent, since=record.clock_in,
                             zone=read.governing(own, record.clock_in).zone)


def confirm_clock_out(request, pk):
    """A lead closes a forgotten stretch with the time its person gave (hr.services.confirm_clock_out): the person, both times
    and the reason; another time is given in the stretch's own correction. `?list`: asked from the Attendance page."""
    from .resources import AttendanceRecordResource
    if not request.user.has_perm('hr.change_attendancerecord'):
        raise PermissionDenied
    record = get_object_or_404(AttendanceRecordResource.visible(request), pk=pk)
    if services.own_record(request.user, record.employee):
        raise PermissionDenied
    back = _here(request, 'hr:attendancerecord_list' if 'list' in request.GET else 'hr:today')
    proposal = ClockOutProposal.objects.filter(record=record, record__clock_out__isnull=True).select_related('record').first()
    if proposal is None:
        messages.error(request, _('There is no time to confirm: the stretch was closed meanwhile.'))
        return done(request, back)
    sent = request.method == 'POST'
    form = ClockOutConfirmForm(request.POST if sent else None, noted=record.note,
                               initial={'version': services.shown_proposal(proposal)})
    if sent and form.is_valid():
        try:
            services.confirm_clock_out(request.user, record, form.cleaned_data['version'], form.cleaned_data['note'])
        except ValidationError as error:
            messages.error(request, ' '.join(error.messages))
        else:
            messages.success(request, _('The stretch was closed with the time the person gave.'))
        return done(request, back)
    zone = read.governing(record.employee, record.clock_in).zone
    return _clock_out_dialog(request, form, _('Close with this time'), back, refused=sent, person=record.employee,
                             since=record.clock_in, zone=zone, left=proposal.left_at, given_at=proposal.updated_at)


# ---- the team overview and the organisation chart ---------------------------------------------------------------
def team_overview(request):
    """Planned hours: the viewer's people and their week in numbers (`?week=`, `?department=`, `?q=`, `?page=`)."""
    if not request.user.has_perm('hr.view_shiftassignment'):
        raise PermissionDenied
    start = read_day(request.GET.get('week'), request) or site_today(None)
    department = units.find(request.GET.get('department', ''))
    page = query.number(request.GET.get('page', ''), least=1) or 1
    searched = request.GET.get('q', '').strip()
    place = navigation.page(mounted_name('hr:overview', mount_of(request)))
    found = read.overview(request.user, start, department, page, query=searched, realm=scope.realm_for(request))
    context = {'title': place.entry.label, 'eyebrow': place.heading, 'base_template': 'app_base.html', 'query': searched,
               'overview': found, 'departments': units.choices(kinds=[scope.realm_for(request)], every=True),
               'chosen_department': units.token(department)}
    if is_next(request):
        return render(request, 'hr/overview_next.html', {**context, 'rows_next': [(row, _meter(row, row.standard_minutes))
                                                                                  for row in found.rows]})
    return render(request, 'hr/overview.html', context)


HOURS_WEEKS = 4            # the weeks the page opens with, the running one the last
HOURS_MOST = 53            # the most weeks one page or file holds (a year), so a mistyped year reads no more


def hours_worked(request):
    """Hours worked: the presence of the viewer's people, week by week (`?from=`, `?to=`, `?q=`, `?page=`), and the same
    as a file (`?format=csv` for a program, `?format=excel` for a spreadsheet), of every person the search finds."""
    if not request.user.has_perm('hr.view_attendancerecord'):
        raise PermissionDenied
    today = site_today(None)
    last = read_day(request.GET.get('to', ''), request) or today
    first = read_day(request.GET.get('from', ''), request) or last - timedelta(weeks=HOURS_WEEKS - 1)
    first = min(first, last)
    cut = rules.monday(last) - timedelta(weeks=HOURS_MOST - 1)
    shortened, first = first < cut, max(first, cut)
    searched, realm = request.GET.get('q', '').strip(), scope.realm_for(request)
    wanted = request.GET.get('format', '')
    if wanted in ('csv', 'excel'):
        found = read.hours_worked(request.user, first, last, searched, per_page=None, realm=realm)
        return csvfile.answer(_hours_rows(found), f'hours-{found.weeks[0].isoformat()}-{found.last.isoformat()}', wanted == 'excel')
    found = read.hours_worked(request.user, first, last, searched, query.number(request.GET.get('page', ''), least=1) or 1,
                              realm=realm)
    place = navigation.page(mounted_name('hr:attendancerecord_list', mount_of(request)))
    asked = {key: value for key, value in request.GET.items() if key in ('q', 'from', 'to')}
    return render(request, 'hr/hours_next.html' if is_next(request) else 'hr/hours.html', {
        'title': _('Hours worked'), 'eyebrow': f'{place.heading} · {place.entry.label}', 'base_template': 'app_base.html',
        'hours': found, 'first': found.weeks[0], 'last': found.last, 'query': searched, 'shortened': shortened,
        'notices_over': [L.notice('shortened', 'warning', _('Only the last %(most)s weeks of these days are shown.') % {'most': HOURS_MOST})] if shortened else [],
        'most': HOURS_MOST, 'head': L.head(None, [
            {'href': f'?{urlencode({**asked, "format": kind})}', 'label': label, 'icon': 'download'}
            for kind, label in (('csv', _('Export CSV')), ('excel', _('For Excel')))]), 'attendance_url': reverse(mounted_name('hr:attendancerecord_list', mount_of(request)))})


def _hours_rows(found):
    """The file: one line per person and week, a person's empty weeks too. The hours are the closed stretches'; the open
    and the forgotten ones stand in columns of their own, so a sum over the file is never taken for a complete one."""
    yield ('employee_number', 'employee', 'week', 'week_start', 'hours', 'stretches', 'still_open', 'forgotten_clock_out')
    for row in found.rows:
        for week in row.weeks:
            year, number, _day = week.start.isocalendar()
            yield (csvfile.Name(row.employee.employee_number), csvfile.Name(row.employee.full_name), f'{year}-W{number:02}',
                   week.start.isoformat(), round(week.hours, 2), week.stretches, week.open, week.forgotten)


def _meter(row, standard):
    """A row's planned hours as the design's small bar (Planned hours): the planned minutes on a scale a quarter longer
    than the larger of them and the standard week, with a tick at the standard week; numbers only (an SVG's viewBox and
    attributes, no style)."""
    scale = max(row.planned_minutes, standard, 1) * 5 // 4
    return {'scale': scale, 'planned': max(row.planned_minutes, 0), 'standard': standard}


def organisation_chart(request):
    """Organisation chart of the panel: Production's sites with their production departments, or Company's office departments
    with one Production box (hr.read.org_tree), nested, with managers and head counts the viewer may see. It is read with the
    permission of its menu entry: the office departments' in Company, the people's (hr.view_employee) in Production; the
    Production box links to Production's chart only for who may open it."""
    place = navigation.page(mounted_name('hr:orgchart', mount_of(request)))
    if not request.user.has_perm(place.entry.perm):
        raise PermissionDenied
    root = read.org_tree(request.user, scope.realm_for(request))
    production_chart = request.user.has_perm(navigation.page('hr:production_orgchart').entry.perm)
    context = {'title': place.entry.label, 'eyebrow': place.heading, 'base_template': 'app_base.html', 'root': root,
               'production_chart': production_chart,
               'unplaced_url': f"{_here(request, 'hr:employee_list')}?{urlencode({'department': NONE, 'status': 'current'})}"}
    if is_next(request):
        return render(request, 'hr/orgchart_next.html', {
            **context, 'props': _org_props(root, production_chart, context['unplaced_url'])})
    return render(request, 'hr/orgchart.html', context)


def _org_node(node, production_chart, path):
    """One box of the organisation chart in words (hr/_org_node.html's), for the island's OrgTree."""
    kinds = {'site': _('Site'), 'production': _('Production'), 'production_root': _('Production'), 'office': _('Office')}
    if node.kind in ('site', 'production_root'):
        count = ngettext('%(total)s person', '%(total)s people', node.total) % {'total': node.total}
    else:
        count = ngettext('%(direct)s person', '%(direct)s people', node.direct) % {'direct': node.direct}
        if node.children:
            count = f"{count} · {_('%(total)s in all') % {'total': node.total}}"
    manager = None
    if node.manager is not None:
        manager = {'label': f"{_('Manager')}:", 'name': node.manager.get_full_name() or node.manager.get_username(),
                   'title': node.manager_title or None}
    key = f'{path}.{node.kind}:{getattr(node.obj, "pk", "") or node.label}'
    return {
        'key': key, 'kind': node.kind, 'kindLabel': str(kinds.get(node.kind, _('Office'))),
        'name': _('No site') if node.kind == 'site' and not node.label else str(node.label),
        'href': reverse('hr:production_orgchart') if node.kind == 'production_root' and production_chart else None,
        'manager': manager, 'count': count,
        'people': {'summary': ngettext('Show %(people)s person', 'Show %(people)s people', len(node.people))
                   % {'people': len(node.people)},
                   'list': [{'key': f'{key}.{index}', 'name': person.name, 'title': person.title or None}
                            for index, person in enumerate(node.people)]} if node.people else None,
        'children': [_org_node(child, production_chart, key) for child in node.children],
    }


def _org_props(root, production_chart, unplaced_url):
    """The organisation chart's island props (frontend/islands/pages/OrgChart.tsx): the classic page's words."""
    return {
        'summary': _('%(total)s people you may see in the company.') % {'total': root.total},
        'unplaced': {'text': ngettext('%(people)s person is placed in no department, so is not on the chart.',
                                      '%(people)s people are placed in no department, so are not on the chart.', root.unplaced)
                     % {'people': root.unplaced}, 'link': {'href': unplaced_url, 'label': _('Show them')}}
        if root.unplaced else None,
        'print': _('Print'), 'cue': _('A wide chart scrolls sideways inside its frame.'), 'label': _('Organization chart'),
        'nodes': [_org_node(node, production_chart, '') for node in root.children],
        'empty': None if root.children else {'title': _('Nothing to show yet'),
                                             'text': _('Sites, production departments and office departments appear here.')},
    }
