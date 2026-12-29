"""The acts on a report beside its form (core.crud.Resource): recording the filing (Edit), starting a correction
(Create), and the exports and the print page (Read)."""
import json

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core import dialogs, navigation, query
from core.crud import done, render_page
from core.dates import on_clock_or_earlier
from farm.models import Site

from . import compute, due, duties, exports, periods, services, site_year
from .forms import CloseForm, DutyDoneForm, SubmitForm
from .kinds import ReportKind
from .models import DueClosure, OpenQuestion, OutsideDutyDone
from .resources import ReportResource, _is_uuid


def _report(pk):
    return get_object_or_404(ReportResource.queryset(), pk=pk)


def _content(report, user):
    """The content a page or a file shows: the frozen one once the report is filed (the system's, for everyone), else
    the records' now as `user` may read them (compute.said_to: a draft's count of feeding days outside the feeding table
    follows the feeding right, core-fixes-6a-2 B7); its hash is of what it shows."""
    if report.submitted_at is not None:
        return report.snapshot.content, True
    return compute.said_to(compute.compute(report), user), False


UPCOMING = 6


def overview_upcoming(user):
    """The company overview's upcoming reports: the next deadlines of what is due, the overdue first (the due list, read as
    the Reports page reads it), for people who may read the reports; None for the others."""
    if not user.has_perm('reports.view_report'):
        return None
    owed = due.due()
    rows = owed.rows
    reminders = [line for line in owed.duties if line.status in (duties.OVERDUE, duties.DUE_SOON)]
    return {'rows': rows[:UPCOMING], 'more': max(len(rows) - UPCOMING, 0), 'url': reverse('reports:report_list'),
            # What the Reports page says beside its list, said on the overviews too (flow faults M-06, M-20): the sites
            # that hold fish and are not set up for their reports (nothing can be known to be due for them), and the
            # notices to file at once (they have no deadline to name; an overdue one is among the overdue, 12a-G4).
            'not_set_up': owed.not_set_up, 'at_once': [row for row in rows if row.deadline is None and not row.overdue],
            'overdue': sum(1 for row in rows if row.overdue) + sum(1 for line in reminders
                                                                   if line.status == duties.OVERDUE),
            'duties': reminders, 'duties_url': reverse('reports:outside_duties')}


@permission_required('reports.change_report', raise_exception=True)
@require_POST
def submit(request, pk):
    """Records that the report was filed (when, how, the receipt) and freezes its content (reports/services.py)."""
    report = _report(pk)
    form = SubmitForm(request.POST)
    detail = reverse('reports:report_detail', args=[report.pk])
    if form.is_valid():
        try:
            try:
                submitted_at = on_clock_or_earlier(form.cleaned_data['submitted_at'], periods.OSLO)
            except ValidationError as error:                  # an hour the clocks skipped that night
                raise ValidationError({'submitted_at': error}) from None
            filed = {**form.cleaned_data, 'submitted_at': submitted_at}
            services.submit(request.user, report, **filed)
        except ValidationError as error:
            for messages_of_field in error.message_dict.values():
                for text in messages_of_field:
                    messages.error(request, text)
        else:
            messages.success(request, _('Recorded as filed. What was filed is kept as it is.'))
    else:
        for field, errors in form.errors.items():
            for text in errors:
                messages.error(request, f'{form.fields[field].label}: {text}' if field in form.fields else text)
    return done(request, detail)


def _due_row(request):
    """The due row a closing link names (?kind=&site= or &facility=, &period=): None when it is not owed."""
    kind, period = request.GET.get('kind', ''), request.GET.get('period', '')
    try:
        found = periods.Period.from_key(period)
    except ValueError:
        return None
    key = 'facility' if kind == ReportKind.SLAUGHTER_PLANNED else 'site'
    for row in due.due().rows:
        if row.kind == kind and row.period == found and str(row.place.pk) == request.GET.get(key, ''):
            return row
    return None


@permission_required('reports.change_report', raise_exception=True)
def close(request):
    """Closes a report that is owed and will not be filed, with the reason (a dialog)."""
    row = _due_row(request)
    if row is None:
        raise Http404
    place = navigation.place(ReportResource.perm('view'))
    back = reverse('reports:report_list') + f'?kind={row.kind}'
    context = {'row': row, 'heading': _('Close without filing'), 'back_url': back, 'title': _('Close without filing'),
               'eyebrow': f'{place.heading} · {place.entry.label}'}
    if request.method == 'POST':
        form = CloseForm(request.POST)
        if form.is_valid():
            try:
                services.close_due(request.user, kind=row.kind, place=row.place, period=row.period,
                                   reason=form.cleaned_data['reason'])
            except ValidationError as error:
                for field, texts in error.message_dict.items():
                    for text in texts:
                        form.add_error(field if field in form.fields else None, text)
            else:
                messages.success(request, _('Closed: it is not owed any more. It can be reopened from its tab.'))
                return done(request, back)
        return dialogs.page(request, 'reports/close_due.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'reports/close_due.html', {**context, 'form': CloseForm()})


@permission_required('reports.change_report', raise_exception=True)
@require_POST
def reopen(request, pk):
    """Takes a closure away: the report is owed again."""
    closure = get_object_or_404(DueClosure, pk=pk)
    kind = closure.kind
    try:
        services.reopen(request.user, closure)
    except ValidationError as error:            # pressed twice: the first took it away
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('Reopened: it is owed again.'))
    return done(request, reverse('reports:report_list') + f'?kind={kind}')


@permission_required('reports.view_report', raise_exception=True)
def outside_duties(request):
    """The duties outside this system: what is known of each (deadline, channel, whom it binds by production form, the text it is
    written in, what is not verified) and, for each site, where the two annual ones stand."""
    place = navigation.place(ReportResource.perm('view'))
    owed = due.due()
    return render_page(request, 'reports/outside_duties.html', {
        'duties': duties.DUTIES, 'lines': owed.duties, 'title': _('Duties outside this system'),
        'eyebrow': f'{place.heading} · {place.entry.label}',
        'can_change': request.user.has_perm('reports.change_report'),
        'questions': {question.code: question for question in OpenQuestion.objects.all()}})


@permission_required('reports.view_report', raise_exception=True)
def year_page(request):
    """A site's reports of one year (reports/site_year.py): the first site and this year until others are chosen."""
    place, sites = navigation.place(ReportResource.perm('view')), list(Site.objects.order_by('name'))
    site = next((site for site in sites if str(site.pk) == request.GET.get('site', '')), sites[0] if sites else None)
    years = site_year.years_of(site) if site is not None else []
    asked = query.year(request.GET.get('year', ''))
    chosen = asked if asked in years else next(iter(years), None)
    return render_page(request, 'reports/year.html', {
        'sites': sites, 'site': site, 'years': years, 'year': chosen,
        'found': site_year.of(site, chosen, request.user) if site is not None else None, 'list_url': reverse('reports:report_list'),
        'title': _('A site’s reports of a year'), 'eyebrow': f'{place.heading} · {place.entry.label}'})


@permission_required('reports.change_report', raise_exception=True)
def duty_done(request):
    """Records that an annual duty outside this system was done for a site and a year (a dialog)."""
    code, year = request.GET.get('duty', ''), query.year(request.GET.get('year', ''))
    site = Site.objects.filter(pk=request.GET.get('site', '')).first() if _is_uuid(request.GET.get('site', '')) else None
    found = duties.BY_CODE.get(code)
    if found is None or not found.recordable or site is None or year is None:
        raise Http404
    place = navigation.place(ReportResource.perm('view'))
    back = reverse('reports:outside_duties')
    context = {'duty': found, 'site': site, 'year': year, 'heading': _('Record as done'), 'back_url': back,
               'title': _('Record as done'), 'eyebrow': f'{place.heading} · {place.entry.label}'}
    if request.method == 'POST':
        form = DutyDoneForm(request.POST)
        if form.is_valid():
            try:
                services.record_duty_done(request.user, duty=code, site=site, year=year, **form.cleaned_data)
            except ValidationError as error:
                for field, texts in error.message_dict.items():
                    for text in texts:
                        form.add_error(field if field in form.fields else None, text)
            else:
                messages.success(request, _('Recorded as done.'))
                return done(request, back)
        return dialogs.page(request, 'reports/duty_done.html', {**context, 'form': form}, refused=True)
    initial = {'done_on': periods.oslo_today()}
    return dialogs.page(request, 'reports/duty_done.html', {**context, 'form': DutyDoneForm(initial=initial)})


@permission_required('reports.change_report', raise_exception=True)
@require_POST
def duty_undo(request, pk):
    """Takes a record that a duty was done away."""
    try:
        services.undo_duty_done(request.user, get_object_or_404(OutsideDutyDone, pk=pk))
    except ValidationError as error:            # pressed twice: the first took it away
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, _('The record is removed: the duty is owed again.'))
    return done(request, reverse('reports:outside_duties'))


@permission_required('reports.add_report', raise_exception=True)
@require_POST
def correct(request, pk):
    """Starts a correction of a filed report and opens it."""
    report = _report(pk)
    try:
        draft = services.start_correction(request.user, report)
    except ValidationError as error:
        for text in error.messages:
            messages.error(request, text)
        return done(request, reverse('reports:report_detail', args=[report.pk]))
    messages.success(request, _('Correction started: check it against the records and file it again.'))
    return done(request, reverse('reports:report_edit', args=[draft.pk]), stay=True)


@permission_required('reports.view_report', raise_exception=True)
def export(request, pk, fmt):
    """The report as CSV, as the same rows for a spreadsheet of the reader's language (`excel`), or as JSON in the shape of Mattilsynet's reporting API for the kinds it takes."""
    report = _report(pk)
    content, filed = _content(report, request.user)
    name = f'{report.kind}-{report.site.code if report.site else report.facility.approval_number}-' \
           f'{report.period.key if report.period else report.occurred_on}{"" if filed else "-not-filed"}'
    if fmt == 'csv':
        response = HttpResponse(exports.csv_text(report, content), content_type='text/csv; charset=utf-8')
    elif fmt == 'excel':
        response = HttpResponse(exports.excel_text(report, content), content_type='text/csv; charset=utf-8')
    elif fmt == 'json':
        shaped = exports.api_json(report, content)
        if shaped is None:
            raise Http404
        call = exports.api_call(report)
        response = HttpResponse(json.dumps(shaped, ensure_ascii=False, indent=2),
                                content_type='application/json; charset=utf-8')
    else:
        raise Http404
    response['Content-Disposition'] = content_disposition_header(
        True, f'{name}-excel.csv' if fmt == 'excel' else f'{name}.{fmt}')
    response['X-Content-SHA256'] = compute.content_hash(content)       # the content the file was made from
    if fmt == 'json':
        response['X-Api-Method'], response['X-Api-Path'] = call['method'], call['path']
        if call['corrects_client_reference']:
            response['X-Corrects-Client-Reference'] = call['corrects_client_reference']
    return response


@permission_required('reports.view_report', raise_exception=True)
def print_page(request, pk):
    """The report on one page to print or to type from: how it stands (what is missing, when it was filed, how the
    records differ since) and its figures, named and said as the report's page says them."""
    report = _report(pk)
    _result, standing = ReportResource.standing(report, request.user)
    place = navigation.place(ReportResource.perm('view'))
    return render_page(request, 'reports/report_print.html', {
        **standing, 'object': report, 'title': str(report),
        'content_hash': compute.content_hash(standing['content']), 'api_call': exports.api_call(report),
        'eyebrow': f'{place.heading} · {place.entry.label}', 'list_url': reverse('reports:report_list'),
        'detail_url': reverse('reports:report_detail', args=[report.pk]),
    })

