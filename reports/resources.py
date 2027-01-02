import uuid
from urllib.parse import urlencode

from django.db.models import Exists, OuterRef, Prefetch, Q
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext_lazy as _, ngettext_lazy

from core import audit, formpanels, listprops as L
from core.crud import Resource, RowList, filter_by
from core.dates import company_zone, read_day
from farm.health.read import with_deaths
from farm.models import EscapeRecord, HealthEvent, SlaughterFacility, Site
from farm.models.site import zone_of

from . import changed, compute, due, exports, labels, periods, services
from .compute.common import OutsideWarning
from .forms import (
    LossCategoryForm, LossPlacementForm, OpenQuestionForm, ReportForm, ResistanceSuspicionFormSet, SensitivityTestFormSet, SubmitForm, TreatmentAnswerFormSet,
    UnitAnswerFormSet,
)
from .kinds import EVENTS, SCHEDULED, URGENT, ReportKind
from .models import (
    ASKED_AT_FILING, DueClosure, LossCategory, LossPlacement, OpenQuestion, QuestionStatus, Report,
)

STATUSES = [('draft', _('Draft')), ('filed', _('Filed'))]


class ReportRows(RowList):
    """A list of answers of a report, edited while it is a draft (a database trigger refuses it once filed)."""
    kinds = ()
    saved = ngettext_lazy('%(count)d row saved.', '%(count)d rows saved.', 'count')

    @classmethod
    def applies_to(cls, report):
        return report.kind in cls.kinds and report.submitted_at is None


class TreatmentAnswers(ReportRows):
    key, tab, label = 'treatments', 'treatments', _('Treatments')
    # Its panel's words (reports/report_form.html), as each list's below; a filed report has none.
    title = _('Treatments')
    help_text = _("What the records of the week's lice treatments do not say: whether each was given before the count, "
                  'and which were given together (the same combination number). Saved separately from the report.')
    empty_text = _('No treatment of the week is answered. Use “Add treatment” to add a row.')
    add_label, save_label = _('Add treatment'), _('Save treatments')
    formset = TreatmentAnswerFormSet
    kinds = (ReportKind.SEA_LICE,)

    @classmethod
    def describe(cls, row):
        """e.g. "Bath, 12 Nov · before the count · combination 1"."""
        parts = [str(row.treatment), audit.english(_('before the count')) if row.done_before_count
                 else audit.english(_('after the count'))]
        if row.combination:
            parts.append(f'{audit.english(_("combination"))} {row.combination}')
        return ' · '.join(parts)


class ResistanceSuspicions(ReportRows):
    key, tab, label = 'resistance', 'resistance', _('Resistance suspicions')
    title = _('Resistance suspicions')
    help_text = _('A suspicion of resistance to a treatment against lice in the week (lakselusforskriften § 10 e): the '
                  'substance and why it is suspected. Saved separately from the report.')
    empty_text = _('No suspicion. Use “Add suspicion” to add a row.')
    add_label, save_label = _('Add suspicion'), _('Save suspicions')
    formset = ResistanceSuspicionFormSet
    kinds = (ReportKind.SEA_LICE,)

    @classmethod
    def describe(cls, row):
        """e.g. "Azamethiphos · A bioassay", the other substance or reason in brackets."""
        substance = row.get_substance_display() + (f' ({row.other_substance})' if row.other_substance else '')
        cause = row.get_cause_display() + (f' ({row.other_cause})' if row.other_cause else '')
        return f'{substance} · {cause}'


class SensitivityTests(ReportRows):
    key, tab, label = 'sensitivity', 'sensitivity', _('Sensitivity tests')
    title = _('Sensitivity tests')
    help_text = _('The result of a sensitivity test in the week (lakselusforskriften § 10 d): when, the laboratory, the '
                  'substance and the result. Saved separately from the report.')
    empty_text = _('No test. Use “Add test” to add a row.')
    add_label, save_label = _('Add test'), _('Save tests')
    formset = SensitivityTestFormSet
    kinds = (ReportKind.SEA_LICE,)

    @classmethod
    def describe(cls, row):
        """e.g. "2026-11-10 · Lab · Other (deltamethrin) · Reduced sensitivity": the other substance named, as a
        resistance suspicion's is (the logged-fields guard, review 1 of core-fixes-1: it was never logged)."""
        substance = row.get_substance_display() + (f' ({row.other_substance})' if row.other_substance else '')
        return f'{row.tested_on.isoformat()} · {row.laboratory} · {substance} · {row.get_result_display()}'


class UnitAnswers(ReportRows):
    key, tab, label = 'units', 'units', _('Units of reduced capacity')
    title = _('Units of reduced capacity')
    help_text = _('The units used for production of reduced capacity this month (akvakulturdriftsforskriften § 44 first '
                  'paragraph j): tick each that was. Saved separately from the report.')
    empty_text = _('No unit. Use “Add unit” to add a row.')
    add_label, save_label = _('Add unit'), _('Save units')
    formset = UnitAnswerFormSet
    kinds = (ReportKind.BIOMASS,)

    @classmethod
    def describe(cls, row):
        return row.unit.code if row.reduced_capacity else f'{row.unit.code} ({audit.english(_("No"))})'


class OpenQuestionResource(Resource):
    """Production › Reports › Questions for the authority: what only Mattilsynet, Fiskeridirektoratet or the county can
    answer, with who asked, when, and the answer; the report rules that rest on an open one are shown as unverified."""

    model = OpenQuestion
    form_class = OpenQuestionForm
    name, plural = _('open question'), _('open questions')
    url_prefix = 'authority-questions'
    search_fields = ['code', 'question', 'authority', 'affects', 'answer']
    list_template = 'reports/open_question_list.html'
    icon = 'file-text'

    @classmethod
    def filter_list(cls, request, objects):
        chosen = request.GET.get('status', '')
        if chosen in QuestionStatus.values:
            objects = objects.filter(status=chosen)
        else:
            chosen = ''
        return objects, {'statuses': QuestionStatus.choices, 'chosen_status': chosen}

    # The new look (core/listprops.py): the classic list's words (reports/open_question_list.html), its rows as the island's.
    search_placeholder = _('Search by number, question or answer')
    empty_text = _('No question for the authority is recorded.')
    STATUS_CHIPS = {QuestionStatus.OPEN: 'accent', QuestionStatus.ANSWERED: 'ok', QuestionStatus.DIFFERS: 'warning'}

    @classmethod
    def list_filters(cls, view, context):
        return [L.choice('status', _('Status'), context['chosen_status'], [('', _('All statuses')), *context['statuses']])]

    list_sorts = {'authority': 'authority', 'status': 'status'}

    @classmethod
    def list_rows(cls, view, objects, context):
        day = lambda value: formats.date_format(value, 'DATE_FORMAT')     # noqa: E731
        return {
            'how': [L.how(_('What only the authority can answer, and a rule of a report rests on. Until it is answered the rule is unverified, '
                            'and the report says so when it is filed.'), _('Why these questions'), figures=False),
                    L.how(_('Send the question, write down who asked and when, and record the answer here.'), _('What to do'),
                          figures=False)],
            'columns': [L.column('number', _('Number')), L.column('question', _('Question')),
                        L.column('authority', _('Asked of'), phone=False), L.column('affects', _('The report rule it affects'), folded=True),
                        L.column('status', _('Status')), L.column('answer', _('Answer'))],
            'rows': [L.row(question.pk, {
                'number': L.title(view, context, question, question.code),
                'question': L.cell(question.shown_question, cut=True),
                'authority': L.cell(question.authority, sub=[
                    L.named(_('Asked'), day(question.asked_on) if question.asked_on else '–', question.asked_by)]),
                'affects': L.cell(question.shown_affects, cut=True),
                'status': L.cell(chip=L.chip(cls.STATUS_CHIPS.get(question.status, 'neutral'),
                                             question.get_status_display())),
                'answer': L.cell(question.answer or '–', cut=True,
                                 sub=[day(question.answered_on)] if question.answered_on else []),
            }, L.edit_delete(view, context, question, question.code)) for question in objects]}


LOSS_HOW = _('From January 2027 every loss is reported to Fiskeridirektoratet per day, under one of its categories '
             '(Mattilsynet, “Nye krav til rapportering av tap i oppdrett fra januar 2027”).')


class LossCategoryResource(Resource):
    """Production › Reports › Loss categories: the authority's categories a loss is reported under, with its codes."""

    model = LossCategory
    form_class = LossCategoryForm
    name, plural = _('loss category'), _('loss categories')
    url_prefix = 'loss-categories'
    search_fields = ['name', 'words', 'official_code']
    list_template = 'reports/loss_category_list.html'
    icon = 'list-checks'
    search_placeholder = _('Search by name, words or code')
    empty_text = _('The categories the authority takes a loss under.')

    @classmethod
    def filter_list(cls, request, objects):
        return objects.prefetch_related(Prefetch('causes', LossPlacement.objects.all())), {'how': LOSS_HOW}

    @classmethod
    def list_rows(cls, view, objects, context):
        return {
            'how': [L.how(LOSS_HOW, figures=False)],
            'columns': [L.column('name', _('Category')), L.column('kind', _('Kind of loss')),
                        L.column('words', _('What belongs to it')), L.column('causes', _('Causes reported under it'), folded=True),
                        L.column('code', _('The authority’s code'))],
            'rows': [L.row(category.pk, {
                'name': L.title(view, context, category, str(category)),
                'kind': L.cell(category.get_kind_display()),
                'words': L.cell(category.words or '–', cut=True),
                'causes': L.cell(', '.join(str(cause) for cause in category.causes.all()) or '–', cut=True),
                'code': L.cell(category.official_code) if category.official_code
                else L.cell(chip=L.chip('warning', _('No code yet'))),
            }, L.edit_delete(view, context, category, str(category))) for category in objects]}


class LossPlacementResource(Resource):
    """Production › Reports › Causes of loss: per cause recorded here, the authority's category it is reported under; one
    row per cause, seeded, changed only."""

    model = LossPlacement
    form_class = LossPlacementForm
    name, plural = _('cause of loss'), _('causes of loss')
    url_prefix = 'loss-causes'
    actions = ('change',)
    search_fields = ['cause', 'category__name', 'basis']
    list_template = 'reports/loss_placement_list.html'
    icon = 'list-checks'
    page_size = 100
    search_placeholder = _('Search by category or reason')
    empty_text = _('One row per cause is made by the platform; it is changed, never added or deleted.')
    PLACED = [('no', _('Not placed')), ('yes', _('Placed'))]

    @classmethod
    def filter_list(cls, request, objects):
        chosen = request.GET.get('placed', '')
        if chosen in dict(cls.PLACED):
            objects = objects.filter(category__isnull=chosen == 'no')
        else:
            chosen = ''
        return objects.select_related('category'), {'how': LOSS_HOW, 'placed': cls.PLACED, 'chosen_placed': chosen}

    @classmethod
    def list_filters(cls, view, context):
        return [L.choice('placed', _('Placed'), context['chosen_placed'], [('', _('All causes')), *context['placed']])]

    @classmethod
    def list_rows(cls, view, objects, context):
        return {
            'how': [L.how(LOSS_HOW, figures=False)],
            'columns': [L.column('cause', _('Cause')), L.column('kind', _('Recorded as')),
                        L.column('category', _('The authority’s category')), L.column('basis', _('Why this category'))],
            'rows': [L.row(row.pk, {
                'cause': L.title(view, context, row, str(row.cause_label)),
                'kind': L.cell(row.get_kind_display()),
                'category': L.cell(str(row.category)) if row.category_id else L.cell(chip=L.chip('warning', _('Not placed'))),
                'basis': L.cell(row.basis or '–', cut=True),
            }, L.edit_delete(view, context, row, str(row))) for row in objects]}


def _over_the_list(user, changed, outside, not_set_up):
    """What the list of reports says above its rows, in the new look: the filed reports their records no longer give, the annual
    duties `outside` this system that are overdue (they stand under the reports), and the sites that hold fish and are not set up, each
    with what it lacks and, for who may edit the site, the way to it."""
    found = []
    if changed:
        found.append(L.notice('changed', 'critical', ngettext_lazy(
            'The records no longer give what was filed in %(count)s report.',
            'The records no longer give what was filed in %(count)s reports.', len(changed)) % {'count': len(changed)},
            items=[(report, reverse('reports:report_detail', args=[report.pk])) for report in changed]))
    late = [line for line in outside if line.status == 'overdue']
    if late:
        found.append(L.notice('duties', 'warning', ngettext_lazy(
            '%(count)s duty outside this system is overdue.', '%(count)s duties outside this system are overdue.', len(late)) % {'count': len(late)},
            link=(reverse('reports:outside_duties'), _('Duties outside this system')),
            items=[f'{line.duty.title} · {line.site.name} · {line.year} · {formats.date_format(line.deadline, "DATE_FORMAT")}' for line in late]))
    if not_set_up:
        edit = user.has_perm('farm.change_site')
        found.append(L.notice('not-set-up', 'warning', ngettext_lazy(
            '%(count)s site with fish is not set up for reports: what it owes is not known.',
            '%(count)s sites with fish are not set up for reports: what they owe is not known.', len(not_set_up)) % {'count': len(not_set_up)},
            items=[(f'{item.site} · {", ".join(_lacks(item))}', reverse('farm:site_edit', args=[item.site.pk]) if edit else None)
                   for item in not_set_up]))
    return found


def _lacks(item):
    """What a site's reports cannot be worked out without (due.SetUp), in words."""
    return [*([str(_('no production form'))] if item.production_form else []), *([str(_('no reports-from date'))] if item.reports_from else []),
            *(str(_('no official code for %(species)s')) % {'species': species} for species in item.species)]


class ReportResource(Resource):
    """Production › Reports › Regulatory reports: the reports and notices the farm files with the authorities. A
    report is computed from the records whenever it is shown; a person fills in what no record holds, files it
    themselves and records that they did, which freezes what was filed (reports/services.py)."""

    model = Report
    form_class = ReportForm
    name, plural = _('regulatory report'), _('regulatory reports')
    url_prefix = 'reports'
    list_template = 'reports/report_list.html'
    detail_template = 'reports/report_detail.html'
    # The new look: the same context drawn by the server (every kind, its notices, its due list and its reports)
    list_template_next = 'reports/report_list_next.html'
    list_sorts = {'report': 'kind', 'for': ('period_start', 'occurred_on'), 'status': 'submitted_at'}
    list_heads = (('report', _('Report')), ('for', _('For')), ('status', _('Status')))
    form_template = 'reports/report_form.html'
    icon = 'file-text'
    page_size = 50
    row_lists = (TreatmentAnswers, ResistanceSuspicions, SensitivityTests, UnitAnswers)
    # The contact person's address and number: private in the activity log (F-059); the filed report keeps them.
    private_fields = ('contact_email', 'contact_phone')

    @classmethod
    def next_panels(cls, view, form, obj, extra):
        """reports/report_form.html in the new look: the answer lists of a draft of their kind, each on a tab of its own."""
        return formpanels.row_list_panels(cls, view, obj, extra)

    @classmethod
    def queryset(cls):
        return Report.objects.select_related('site', 'facility', 'submitted_by', 'corrects').annotate(
            has_filed_correction=Exists(Report.objects.filter(corrects=OuterRef('pk'), submitted_at__isnull=False)),
            has_closure=Exists(DueClosure.objects.filter(
                Q(site=OuterRef('site')) | Q(facility=OuterRef('facility')), kind=OuterRef('kind'), period_start=OuterRef('period_start'))))

    @classmethod
    def form(cls, request, *args, **kwargs):
        """A new report starts with the person as its contact, and with what a due row gives it (?kind=&site= or
        &facility=, &period=2026-11)."""
        if not args and 'instance' not in kwargs and 'draft' not in kwargs:
            user = request.user
            initial = {'contact_name': user.get_full_name() or user.get_username(), 'contact_email': user.email}
            kind = request.GET.get('kind', '')
            if kind in compute.COMPUTE:
                initial['kind'] = kind
                for name, model in (('site', Site), ('facility', SlaughterFacility)):
                    chosen = request.GET.get(name, '')
                    if _is_uuid(chosen) and model.objects.filter(pk=chosen).exists():
                        initial[name] = chosen
                try:
                    initial['period_start'] = periods.Period.from_key(request.GET.get('period', '')).start
                except ValueError:
                    pass
                day = read_day(request.GET.get('occurred_on', ''), request)
                if day:
                    initial['occurred_on'] = day
            event = HealthEvent.objects.select_related('site').prefetch_related('units').filter(
                pk=request.GET.get('health_event', '')).first() if _is_uuid(request.GET.get('health_event', '')) \
                else None
            if event is not None:
                initial.update(_from_event(event, kind))
            escape = EscapeRecord.objects.select_related('operation').filter(
                pk=request.GET.get('escape', '')).first() if _is_uuid(request.GET.get('escape', '')) else None
            if escape is not None:
                initial.update(_from_escape(escape))
            kwargs['initial'] = initial
        return cls.form_class(*args, **kwargs)

    @classmethod
    def filter_list(cls, request, objects):
        objects, chosen_kind = filter_by(request, objects, 'kind', Report.Kind.choices, 'kind')
        sites = Site.objects.order_by('name')
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'site')
        chosen_status = request.GET.get('status', '')
        if chosen_status == 'draft':
            objects = objects.filter(submitted_at__isnull=True)
        elif chosen_status == 'filed':
            objects = objects.filter(submitted_at__isnull=False)
        else:
            chosen_status = ''
        owed = due.due()
        rows, changed, lines = owed.rows, due.no_longer_match(), []
        if chosen_kind:
            rows = [row for row in rows if row.kind == chosen_kind]
            changed = [report for report in changed if report.kind == chosen_kind]
            lines = [line for line in owed.lines_of(chosen_kind)
                     if not chosen_site or line.place.pk == _uuid_or_none(chosen_site)
                     or not isinstance(line.place, Site)]
        start_url = reverse('reports:report_create') if request.user.has_perm(cls.perm('add')) else ''
        closed = [closure for closure in owed.closed if not chosen_kind or closure.kind == chosen_kind]
        return objects, {'sites': sites, 'chosen_kind': chosen_kind, 'closed': closed,
                         'chosen_site': chosen_site, 'statuses': STATUSES, 'chosen_status': chosen_status,
                         'today': periods.oslo_today(), 'due': rows, 'changed': changed, 'lines': lines,
                         'notices_over': _over_the_list(request.user, changed, *(([], []) if chosen_kind else (owed.duties, owed.not_set_up))),
                         'not_set_up': [] if chosen_kind else owed.not_set_up,
                         'duty_lines': [] if chosen_kind else [line for line in owed.duties
                                                               if line.status in ('overdue', 'due_soon')],
                         'tabs': _tabs(request, owed.rows, chosen_kind),
                         'kind_start_url': f'{start_url}?kind={chosen_kind}' if start_url and chosen_kind else '',
                         'start_url': start_url, 'head_others': [
                             {'href': reverse('reports:year') + (f'?site={chosen_site}' if chosen_site else ''),
                              'label': _('A site’s reports of a year')}]}

    @classmethod
    def counted(cls, everything, context):
        return (everything.filter(kind=context['chosen_kind']) if context['chosen_kind'] else everything).count()

    @staticmethod
    def standing(report, user):
        """What the report says (as filed, once it is; else as the records give it now), what keeps it from being ready,
        how it differs from the records now and its deadline: the same on its page and on paper (views.print_page)."""
        filed = getattr(report, 'snapshot', None) if report.submitted_at else None
        result = None if filed else compute.compute(report)
        # a draft as the person may read it (compute.said_to, B7); what is filed is the system's (preview_hash)
        content = filed.content if filed else compute.said_to(result, user)
        zone = zone_of(report.site) if report.site_id else company_zone()       # the site's clock
        return result, {
            'content': content,
            'problems': [] if filed else result.problems,
            'warnings': [] if filed else [warning.said_to(user) if isinstance(warning, OutsideWarning)
                                          else warning for warning in result.warnings],
            'filed': filed,
            'deadline': report.deadline,
            'overdue': report.overdue,
            'filed_early': bool(filed) and compute.before_its_end(report.kind, report.period, report.submitted_at),
            'differences': services.differences(report) if filed else None,
            'corrections': report.corrections.filter(is_deleted=False).order_by('created_at'),
            'figure_zone': zone,
            'figure_outline': labels.outline(content, zone),                     # the one label registry
        }

    @classmethod
    def detail_extras(cls, request, report):
        """What the report says and how it stands (`standing`), its exports and the filing form."""
        result, extras = cls.standing(report, request.user)
        extras.update({
            'can_submit': report.submitted_at is None and request.user.has_perm(cls.perm('change')),
            'can_correct': report.submitted_at is not None and request.user.has_perm(cls.perm('add')),
            'export_urls': {fmt: reverse('reports:report_export', args=[report.pk, fmt]) for fmt in ('csv', 'excel', 'json')},
            'print_url': reverse('reports:report_print', args=[report.pk]),
            'has_api': report.kind in exports.API_KINDS,
        })
        found = extras['differences']
        # also when the list alone says that its records changed: a change that moved no figure (due.no_longer_match)
        if found and (any(found[part] for part in ('figures', 'identity', 'sources'))
                      or due.no_longer_match(reports=Report.objects.filter(pk=report.pk))):
            extras['changes'] = changed.since_filed(report, request.user)
        extras['event_kinds'] = [str(kind) for kind in EVENTS]
        if extras['can_submit']:
            extras['preview_hash'] = compute.content_hash(result.content)
            extras['open_questions'] = list(OpenQuestion.objects.filter(code__in=result.questions,
                                                                       status__in=ASKED_AT_FILING))
            extras['submit_form'] = SubmitForm(initial={
                'submitted_at': timezone.localtime(timezone.now(), periods.OSLO).replace(
                    tzinfo=None, second=0, microsecond=0), 'version': report.version, 'channel': report.info.way or None,
                'content_sha256': extras['preview_hash']})
            extras['submit_url'] = reverse('reports:report_submit', args=[report.pk])
        if extras['can_correct']:
            extras['correct_url'] = reverse('reports:report_correct', args=[report.pk])
        return extras


def _tabs(request, rows, chosen_kind):
    """The tabs of the page: all the reports, then a tab for each kind, the urgent notices before the scheduled reports,
    each with the number of its reports due; a tab keeps the site and status filters."""
    kept = {name: request.GET[name] for name in ('site', 'status') if request.GET.get(name)}
    owed = {}
    for row in rows:
        owed[row.kind] = owed.get(row.kind, 0) + 1
    url = reverse('reports:report_list')

    def tab(label, kind, count=0):
        query = urlencode({**kept, **({'kind': kind} if kind else {})})
        return {'label': label, 'url': f'{url}?{query}' if query else url, 'current': chosen_kind == kind,
                'count': count}
    return [{'label': '', 'tabs': [tab(_('All reports'), '', len(rows))]},
            {'label': _('Urgent'), 'tabs': [tab(ReportKind(kind).label, kind, owed.get(kind, 0)) for kind in URGENT]},
            {'label': _('Scheduled'),
             'tabs': [tab(ReportKind(kind).label, kind, owed.get(kind, 0)) for kind in SCHEDULED]}]


def _uuid_or_none(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _from_event(event, kind):
    """What a notice started from a health event begins with: its site and day, the kind it calls for (a listed disease
    is notified as a disease), and what the event says of what happened, the cause and the dead (the person's text
    from there on)."""
    units = ', '.join(unit.code for unit in event.units.all()) or _('the whole site')
    what = ' · '.join(str(part) for part in (event, event.get_confirmation_display() if event.confirmation else '',
                                              units) if part)
    deaths = with_deaths(HealthEvent.objects.filter(pk=event.pk)).get().deaths
    return {'kind': kind if kind in compute.COMPUTE else (
        ReportKind.DISEASE if event.notifiable else ReportKind.WELFARE),
        'site': event.site_id, 'health_event': event.pk, 'occurred_on': event.date, 'what_happened': what,
        'cause': event.get_diagnosis_display() if event.diagnosis else '', 'fish_dead': deaths or None}


def _from_escape(escape):
    """What an escape notice started from an escape begins with: its site and day, what it says of the fish, the cause
    and the number (the person's text from there on)."""
    line = escape.operation.movements.select_related('unit__production_department', 'batch__species').first()
    fish = -line.count_delta or None
    what = (_('%(fish)d fish of %(species)s escaped from %(unit)s.') if fish else
            _('Escape of %(species)s from %(unit)s is suspected. The number of fish is not known yet; they are being counted.')) % {
        'fish': fish, 'species': line.batch.species, 'unit': line.unit.code}
    if escape.suspected and fish:
        what = _('Suspected: %(what)s') % {'what': what}
    return {'kind': ReportKind.ESCAPE, 'site': line.unit.production_department.site_id, 'escape': escape.pk,
            'occurred_on': escape.operation.date, 'what_happened': what, 'cause': escape.cause,
            'fish_involved': fish, 'situation': escape.health_status}


def _is_uuid(value):
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True
