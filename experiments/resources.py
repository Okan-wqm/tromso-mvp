"""Research › Experiments, one tab of core.crud: the list (experiments, mine, templates), the experiment's form with its
Details, Design, Places and Team tabs (the design is a grid of factors and a grid of groups, the places a grid of
replicates with a seeded deal, each saved as a whole by its own view),
the read page, and delete through the delete plan (a draft only: the model says so). The creator is the lead of a new
experiment."""
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import BooleanField, ExpressionWrapper, OuterRef, Q
from django.db.models.functions import Now
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_lazy as _, ngettext, ngettext_lazy, pgettext_lazy

from core import already, copies, dialogs, formpanels, listprops as L, sealing as core_sealing
from core.crud import DRAFT, Resource, ResourceView, RowList, UpdateView, done, filter_by, offered, is_modal, render_page
from core.find import matching
from core.models import AccessEvent, EntryKey
from core.people import person_name
from core.ui import is_next
from core.widgets import DayInput
from farm.models import Site, Species, System, Tank
from farm.models.site import zone_of
from farm.models.species import in_reading_order
from tasks import read as tasks_read, services as tasks_services
from tasks.models import Task

from . import design as design_module, rawdata, read, sealing, services, words
from .dialogs import findings_blocks
from .forms import (
    CopyForm, EndForm, ExperimentForm, MemberFormSet, ReleaseForm, ReplaceForm, StartForm, design_forms, design_rows,
    place_rows, places_forms,
)
from .models import (AllocationMethod, Experiment, ExperimentGroup, ExperimentShare, Member, Replicate, ReplicateSystem,
                     ReplicateUnit, SharePart, Status)

EXPERIMENTS, MINE, TEMPLATES = '', 'mine', 'templates'
VIEWS = (EXPERIMENTS, MINE, TEMPLATES)
READS_TASKS = ['tasks.view_task', 'tasks.view_taskseries']
MAKES_TASKS = ['tasks.view_task', 'tasks.add_task']
SHOWN_TASKS = 5                    # the tasks named in one notice; the others are counted
ADD_FACTOR = 'add_factor'          # the marker of the button that adds a factor row to the design grid
READ_TABS = {'overview': _('Overview'), 'data': _('Data'), 'team': _('Team'), 'looked': _('Who looked')}
# The part a read tab shows (experiments.sealing): a grantee sees the tabs of the parts they hold; Team is the shell.
TAB_PARTS = {'overview': 'results', 'data': 'data'}


def data_links(user, cell):
    """The farm's own lists with this tank and these days chosen (their `unit`, `from` and `to` filters), those the person
    may read: the feeding records, the treatments, the sea-lice counts, the water, and the unit's drawer."""
    days = {'unit': cell.unit.pk, 'from': cell.first.isoformat(), 'to': cell.last.isoformat()}
    return [(label, f'{reverse(name)}?{urlencode(query)}') for label, name, perm, query in (
        (_('Feeding records'), 'farm:feeding_records', 'farm.view_feedingrecord', days),
        (_('Treatments'), 'farm:treatments', 'farm.view_treatment', days),
        (_('Sea-lice counts'), 'farm:lice_counts', 'farm.view_licecount', days),
        (_('Water chemistry'), 'farm:water', 'farm.view_watermeasurement', {**days, 'view': 'history'}),
        (_('Production units'), 'farm:production_units', 'farm.view_stockoperation', {'unit': cell.unit.pk}))
        if user.has_perm(perm)]


def amend_links(experiment, cell):
    """[(label, address)] of what can be done to a tank of a running experiment: release it, or replace it."""
    return [(_('Release'), reverse('experiments:experiment_release', args=[experiment.pk, cell.id])),
            (_('Replace'), reverse('experiments:experiment_replace', args=[experiment.pk, cell.id]))]


class TeamList(RowList):
    """An experiment's team, saved as a whole list on its Team tab: a person and their part, one lead."""

    key, tab, label = 'team', 'team', _('Team')
    formset = MemberFormSet
    # Its panel's words (experiments/experiment_form.html).
    title = _('Team')
    help_text = _('The people of the experiment and their part; exactly one is the lead. Only people who can read '
                  'Experiments are offered. The team is saved separately from the details.')
    empty_text = _('No one in the team yet. Use “Add person” to add a row.')
    add_label, save_label = _('Add person'), _('Save team')
    pending_text = _('The team can be set once the experiment is created: its creator is the lead.')
    saved = ngettext_lazy('%(count)d person saved.', '%(count)d people saved.', 'count')

    @classmethod
    def rows(cls, experiment):
        return super().rows(experiment).select_related('user')

    @classmethod
    def describe(cls, row):
        """e.g. "Kari Nord (Lead)", in English like every log row, with the moments the person is in the team when they
        are given: they decide who reads a confidential experiment, and until when (review 1 of core-fixes-1, M2: a
        change of them alone wrote no entry). "Ola Berg (Student, 2026-12-01 09:00+00:00 to 2027-03-31 22:00+00:00)"."""
        start, end = (moment.isoformat(sep=' ', timespec='minutes') if moment else None
                      for moment in (row.valid_from, row.valid_until))
        days = (f', {start} to {end}' if start and end else f', from {start}' if start
                else f', until {end}' if end else '')
        return f'{person_name(row.user)} ({row.get_role_display()}{days})'

    @classmethod
    def allowed(cls, request, experiment):
        """Who is in the team, and who leads it, is the lead's to say (review F3): another member, whatever their role
        may edit, never adds, removes or hands the lead to anyone. An experiment with no live lead is taken over by the
        platform admin through `manage.py experiments_take_lead`, logged."""
        return services.is_lead(request.user, experiment)

    @staticmethod
    def lead(user):
        """The row that makes `user` the lead, with no window (from now, until removed)."""
        return {'user': user, 'role': Member.Role.LEAD, 'valid_from': None, 'valid_until': None}


class ExperimentResource(Resource):
    model = Experiment
    form_class = ExperimentForm
    name, plural = _('experiment'), _('experiments')
    url_prefix = 'research/experiments'
    search_fields = ['code', 'name', 'hypothesis']
    list_template = 'experiments/experiment_list.html'
    form_template = 'experiments/experiment_form.html'
    detail_template = 'experiments/experiment_detail.html'
    icon = 'flask'
    row_lists = (TeamList,)
    private_fields = ('on_call_phone',)    # a number someone typed: the log says that it changed, not what to
    page_size = 50

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('site', 'species')

    @classmethod
    def search(cls, objects, query):
        """The number and the name of every experiment listed, and the hypothesis only of those whose design the person
        may read (core.sealing, review F8): a search by a design's words must not find an experiment whose design is not
        theirs to read."""
        design_hidden = core_sealing.provider().hidden_work('design')
        return objects.filter(matching(query, 'code', 'name') | (matching(query, 'hypothesis') & ~Q(pk__in=design_hidden)))

    @classmethod
    def allowed(cls, request, experiment, action):
        """An experiment is changed, designed, placed, started and deleted by its team (and the platform admin): a
        grantee only reads the parts shared with them."""
        return sealing.in_team(experiment)

    @classmethod
    def log_read(cls, request, experiment, part=''):
        """A read of a sealed or private experiment by someone outside its team goes to the read log: the platform
        admin's as support, a grantee's as a view; the lead sees them on Who looked."""
        sealing.note_reads([experiment.pk], getattr(request.resolver_match, 'view_name', ''), part)

    @classmethod
    def after_save(cls, request, experiment, created):
        """The creator leads a new experiment (logged as a change of its team, as any later one)."""
        if created:
            TeamList.save(request.user, experiment, [TeamList.lead(request.user)],
                          cls.entity_type())

    @classmethod
    def filter_list(cls, request, objects):
        view = request.GET.get('view', '')
        view = view if view in VIEWS else EXPERIMENTS
        objects = objects.filter(is_template=view == TEMPLATES)
        if view == MINE:
            objects = objects.filter(members__user=request.user)       # one row a person: no duplicates
        # The choices are read through the experiments the person may see (core.sealing), never through a join.
        sites = offered(request, 'site', Site.objects.filter(pk__in=Experiment.objects.values('site')).order_by('name'))
        species = offered(request, 'species', in_reading_order(Species.objects.filter(pk__in=Experiment.objects.values('species'))))
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'site_id')
        objects, chosen_species = filter_by(request, objects, 'species', species, 'species_id')
        objects, chosen_status = filter_by(request, objects, 'status', Status.choices, 'status')
        # Counted through the design's own sealed managers (a subquery each), never a join, which would count past the
        # design's seal: a grantee of the water reads no count of the groups or replicates (review L7).
        objects = objects.annotate(
            group_count=core_sealing.count_of(ExperimentGroup.objects.filter(experiment=OuterRef('pk')), 'experiment'),
            replicate_count=core_sealing.count_of(Replicate.objects.filter(group__experiment=OuterRef('pk'), group__is_deleted=False),
                                    'group__experiment'))
        ending = [] if view == TEMPLATES else words.shares_ending(read.shares_ending(request.user))
        # The list shows the experiments it finds: a sealed one outside the person's team is a read (review F8).
        sealing.note_reads(list(objects.values_list('pk', flat=True)[:cls.page_size]), 'experiments:experiment_list')
        return objects, {'view': view, 'ending': ending, 'views': [(EXPERIMENTS, _('Experiments')), (MINE, _('Mine')),
                                                  (TEMPLATES, _('Templates'))],
                         'sites': sites, 'chosen_site': chosen_site, 'species_list': species,
                         'chosen_species': chosen_species, 'statuses': Status.choices, 'chosen_status': chosen_status}

    # The new look (core/L.py): the classic list's words (experiments/experiment_list.html), its rows as the
    # island's. The rows are the ones the list view read (its queryset and scope): the page shows nothing the classic one
    # does not, and no field of an experiment the classic list leaves out.
    search_placeholder = _('Search by number, name or hypothesis')
    empty_text = _('Plan a trial: its hypothesis, its groups and the tanks they get.')
    STATUS_CHIPS = {Status.RUNNING: 'ok', Status.CLOSED: 'neutral', Status.DRAFT: 'note'}

    @classmethod
    def list_filters(cls, view, context):
        return [
            L.choice('status', _('Status'), context['chosen_status'], [('', _('All statuses')), *context['statuses']]),
            L.choice('site', _('Site'), context['chosen_site'],
                     [('', _('All sites')), *((site.pk, site.name) for site in context['sites'])]),
            L.choice('species', pgettext_lazy('singular', 'Species'), context['chosen_species'],
                     [('', _('All species')), *((species.pk, species.shown_name) for species in context['species_list'])]),
        ]

    list_sorts = {'experiment': 'name', 'status': 'status', 'site': 'site__name', 'species': 'species__common_name',
                  'day0': 'starts_on', 'days': 'duration_days', 'groups': 'group_count', 'replicates': 'replicate_count'}

    @classmethod
    def list_rows(cls, view, objects, context):
        rows = []
        for experiment in objects:
            actions = []
            if context.get('can_change'):
                actions.append(L.link(view.url('edit', experiment.pk), gettext('Edit %(name)s') % {'name': experiment.name},
                                      'pencil', word=gettext('Edit')))
            if context.get('can_delete') and experiment.status == Status.DRAFT:
                actions.append(L.link(view.url('delete', experiment.pk),
                                      gettext('Delete %(name)s') % {'name': experiment.name}, 'trash', danger=True, word=gettext('Delete')))
            chips = [L.chip('note', gettext('Template'))] if experiment.is_template else []
            rows.append(L.row(experiment.pk, {
                'experiment': L.cell(experiment.name, href=view.url('detail', experiment.pk), strong=True,
                                     sub=[f'{experiment.code} · {experiment.get_primary_endpoint_display()}'
                                          if experiment.primary_endpoint else experiment.code]),
                'status': L.cell(chip=L.chip(cls.STATUS_CHIPS.get(experiment.status, 'neutral'),
                                             experiment.get_status_display()), chips=chips),
                'site': L.cell(experiment.site.name),
                'species': L.cell(experiment.species.shown_name),
                'day0': L.cell(formats.date_format(experiment.starts_on, 'DATE_FORMAT') if experiment.starts_on else '–'),
                'days': L.cell(experiment.duration_days),
                'groups': L.cell(experiment.group_count),
                'replicates': L.cell(experiment.replicate_count),
            }, actions))
        return {
            'tabs': L.tabs(_('Experiments'), [(f'?view={value}' if value else '?', label, None, context['view'] == value)
                                              for value, label in context['views']]),
            'notices': cls.ending_notice(context['ending']),
            'how': [L.how(_('A trial of one species on one site: its groups, their replicates, and the tanks and days each is booked to.'),
                          _('What an experiment is'), figures=False),
                    L.how(_('A draft reserves its tanks. Starting it fixes its design. Its figures are read from the farm’s own records.'),
                          _('From draft to start'), figures=False)],
            'columns': [L.column('experiment', _('Experiment')), L.column('status', _('Status')), L.column('site', _('Site')),
                        L.column('species', pgettext_lazy('singular', 'Species')), L.column('day0', _('Day 0')),
                        L.column('days', _('Days'), numeric=True), L.column('groups', _('Groups'), numeric=True),
                        L.column('replicates', _('Replicates'), numeric=True)],
            'rows': rows}

    @staticmethod
    def ending_notice(ending):
        """[the lead's notice of the shares that end soon], or [] without one (experiments/_shares_ending.html's words)."""
        if not ending:
            return []
        link = (ending[0]['url'], gettext('Sharing of %(code)s') % {'code': ending[0]['experiment'].code}) if len(ending) == 1 else None
        return [L.notice('ending', 'warning', words.SHARES_END_SOON, link,
                         items=[(f"{each['experiment'].code} · {line}", each['url']) for each in ending for line in each['lines']])]

    @classmethod
    def recorded(cls, obj):
        """As every record's, with a copy's words that are still its source's sealed with the source."""
        return services.sealed_with_source(obj, super().recorded(obj))

    @classmethod
    def detail_extras(cls, request, experiment):
        """The read page: the details, and one of its three parts (`?tab=`): the Overview (where the experiment is in its
        days, what is wrong with a draft or what a started one deviated from, and a replicate a row with its figures read from
        the farm's records), the Data
        (per tank its days and links to the farm's own lists with the tank and the days chosen) and the Team."""
        parts = sealing.parts_of(experiment)
        lead = core_sealing.viewer() is None or services.is_lead(request.user, experiment)
        offered = [key for key in READ_TABS
                   if (key != 'looked' or lead) and (key not in TAB_PARTS or TAB_PARTS[key] in parts)]
        tab = request.GET.get('tab', '')
        tab = tab if tab in offered else offered[0]
        cls.log_read(request, experiment, TAB_PARTS.get(tab, ''))
        today = sealing.today(experiment.site)
        # what the team does with a running experiment (its tanks leave, it ends): never offered to a share (EXP-12)
        can_amend = (experiment.status == Status.RUNNING and request.user.has_perm(cls.perm('change'))
                     and sealing.in_team(experiment))
        extras = {
            'tab': tab, 'tabs': [(key, READ_TABS[key], f'?tab={key}') for key in offered],
            'parts': parts, 'is_lead': lead, 'in_team': sealing.in_team(experiment),
            'ending': words.shares_ending(read.shares_ending(request.user, experiment)) if lead else [],
            'sharing_url': reverse('experiments:experiment_sharing', args=[experiment.pk]),
            'team': TeamList.rows(experiment),
            'start_url': reverse('experiments:experiment_start', args=[experiment.pk]),
            'copy_as_url': reverse('experiments:experiment_copy', args=[experiment.pk]),
            'can_start': request.user.has_perm(cls.perm('change')) and experiment.status == Status.DRAFT
            and not experiment.is_template and sealing.in_team(experiment),
            'can_end': can_amend, 'end_url': reverse('experiments:experiment_end', args=[experiment.pk]),
            'phase': read.progress(experiment, today), 'today': today,
            'sign': read.withdrawal_sign(experiment) if experiment.status != Status.DRAFT and sealing.in_team(experiment) else None,
            # through the seal, never `experiment.copied_from`: a copy may be open while its source is not
            'source': Experiment.all_objects.filter(pk=experiment.copied_from_id).first()
            if experiment.copied_from_id else None}
        if tab == 'overview':
            extras['rows'] = read.overview(experiment, today)
            if experiment.status == Status.DRAFT and not experiment.is_template:
                extras['findings'] = design_module.assess(experiment)
            elif experiment.status != Status.DRAFT:
                extras['deviations'] = read.deviations(experiment, today)
            if experiment.status == Status.RUNNING and extras['in_team']:
                # a missing approval was answered at the start; one that ends while the fish are in the experiment is news
                extras['approval'] = [found for found in design_module.approval(experiment)
                                      if found.code != design_module.NO_APPROVAL]
        elif tab == 'looked':
            extras['looked'] = AccessEvent.objects.filter(entity_type=cls.entity_type(),
                                                          entity_id=str(experiment.pk))[:200]
        elif tab == 'data':
            extras['raw_data_url'] = reverse('experiments:experiment_raw_data', args=[experiment.pk])
            extras['tanks'] = [{'data': item, 'links': data_links(request.user, item.cell),
                                'actions': amend_links(experiment, item.cell) if can_amend and item.cell.last >= today
                                else []} for item in read.data(experiment)]
        return extras

    @classmethod
    def form(cls, request, *args, **kwargs):
        """The form knows who is saving: a changed span moves the placements, logged as theirs."""
        return super().form(request, *args, user=request.user, **kwargs)

    @classmethod
    def edit_extras(cls, request, experiment, design=None, places=None):
        """The team's list, the Design tab (the factors' grid and the groups' grid, the stored design or the rows of a
        posted one, and what is wrong with the stored design) and the Places tab (the pool and the seed, a row a
        replicate, and where the tanks stand)."""
        extras = super().edit_extras(request, experiment)
        form, factors, groups = design or design_forms(experiment)
        stored = design_module.load(experiment)
        frozen = experiment.status != Status.DRAFT
        window = services.span(experiment)
        places_form, place_forms = places or places_forms(experiment)
        return {**extras, 'design_form': form, 'factors': factors, 'groups': groups, 'frozen': frozen,
                'findings': None if frozen else design_module.assess(experiment, stored),
                'table': design_module.table(stored), 'add_factor': ADD_FACTOR,
                'design_url': reverse('experiments:experiment_design', args=[experiment.pk]),
                'places_form': places_form, 'places': place_forms, 'span': window,
                'cells': read.cells(experiment) if frozen else [],
                'kept': [] if frozen else [words.kept_place(cell) for cell in services.kept_places(experiment)],
                'allocation': allocation_banner(experiment), 'error_df': read.error_df(experiment),
                'places_url': reverse('experiments:experiment_places', args=[experiment.pk]),
                'start_url': reverse('experiments:experiment_start', args=[experiment.pk]),
                'copy_as_url': reverse('experiments:experiment_copy', args=[experiment.pk])}

    next_extras = frozenset({'design_form', 'factors', 'groups', 'frozen', 'findings', 'table', 'add_factor', 'design_url',
                             'places_form', 'places', 'span', 'cells', 'kept', 'allocation', 'error_df', 'places_url', 'start_url',
                             'copy_as_url'})

    @classmethod
    def next_panels(cls, view, form, experiment, extra):
        """experiments/experiment_form.html in the new look: an existing experiment's Design (the factors' grid and the
        groups' grid saved as a whole; a factor named or of another kind, or Add factor, renders the grid again: a draft)
        and Places (the seeded deal and the rows by hand), each shown as it is once the experiment has started, and its
        Team, a list saved apart."""
        team = formpanels.row_list_panels(cls, view, experiment, extra)
        if experiment is None:
            return team
        can_add = view.request.user.has_perm(cls.perm('add'))
        copies = [formpanels.link(extra['copy_as_url'], words.COPY_AS_A_NEW_EXPERIMENT),
                  formpanels.link(f"{extra['copy_as_url']}?as=template", words.SAVE_AS_A_TEMPLATE)] if can_add else []
        return [design_panel(experiment, extra, copies),
                *([] if experiment.is_template else [places_panel(experiment, extra)]), *team]

    @classmethod
    def urls(cls):
        p = cls.url_prefix
        return [*super().urls(),
                path(f'{p}/<uuid:pk>/design/', ExperimentDesignView.as_view(resource=cls), name='experiment_design'),
                path(f'{p}/<uuid:pk>/places/', ExperimentPlacesView.as_view(resource=cls), name='experiment_places'),
                path(f'{p}/<uuid:pk>/start/', ExperimentStartView.as_view(resource=cls), name='experiment_start'),
                path(f'{p}/<uuid:pk>/end/', ExperimentEndView.as_view(resource=cls), name='experiment_end'),
                path(f'{p}/<uuid:pk>/copy/', ExperimentCopyView.as_view(resource=cls), name='experiment_copy'),
                path(f'{p}/<uuid:pk>/sharing/', ExperimentSharingView.as_view(resource=cls), name='experiment_sharing'),
                path(f'{p}/<uuid:pk>/sharing/<int:share>/revoke/', ExperimentRevokeView.as_view(resource=cls),
                     name='experiment_revoke'),
                path(f'{p}/<uuid:pk>/release/<uuid:placement>/', ExperimentReleaseView.as_view(resource=cls),
                     name='experiment_release'),
                path(f'{p}/<uuid:pk>/replace/<uuid:placement>/', ExperimentReplaceView.as_view(resource=cls),
                     name='experiment_replace'),
                path(f'{p}/<uuid:pk>/raw-data.csv', ExperimentRawDataView.as_view(resource=cls),
                     name='experiment_raw_data')]


def design_panel(experiment, extra, copies):
    """The Design tab of the new look (experiments/_design.html and the partials it includes): a started experiment's
    design as it is; a draft's findings, Start, the copy links, and the factors' and groups' grids as one form."""
    from django.template.defaultfilters import floatformat

    form, factors, groups = extra['design_form'], extra['factors'], extra['groups']
    title = words.DESIGN
    refused = bool(form.errors or factors.non_form_errors() or any(factors.errors)
                   or groups.non_form_errors() or any(groups.errors)) if factors.is_bound or form.is_bound else False
    if extra.get('frozen'):
        table = extra['table']
        return formpanels.panel('design', title, [
            formpanels.notice(words.THE_EXPERIMENT_HAS_STARTED_SO_ITS),
            formpanels.table(title, [
                L.column('group', words.GROUP), L.column('role', words.ROLE),
                *(L.column(f'f{index}', f'{factor.name} ({factor.unit})' if factor.unit else factor.name)
                  for index, factor in enumerate(table['factors'])),
                L.column('replicates', words.REPLICATES, numeric=True)], [
                L.row(row['group'].pk, {
                    'group': L.cell(row['group'].name, chips=[L.chip('note', words.CONTROL)]
                                            if row['group'].is_control else ()),
                    'role': L.cell(row['group'].get_role_display()),
                    **{f'f{index}': L.cell(
                        (f'{level} ({floatformat(level.value, "-4")})' if level.value is not None else str(level))
                        if level else '–') for index, level in enumerate(row['levels'])},
                    'replicates': L.cell(len(row['replicates']))})
                for row in table['rows']]),
            None if table['rows'] else formpanels.help_text(words.NO_GROUP),
            *copies])
    findings = extra.get('findings')
    columns = list(groups.columns)
    return formpanels.panel('design', title, [
        *findings_blocks(findings),
        None if experiment.is_template else formpanels.link(extra['start_url'], words.START_THE_EXPERIMENT),
        *copies,
        formpanels.help_text(words.A_FACTOR_IS_WHAT_THE_GROUPS),
        formpanels.form(extra['design_url'], title, [
            formpanels.heading(words.FACTORS),
            formpanels.grid(factors, [words.FACTOR, words.KIND, words.UNIT_OF_ITS_LEVELS],
                            lambda row: [[row['name']], [row['kind']], [row['unit']], [row['DELETE']]],
                            legend=words.FACTOR, empty_text=''),
            formpanels.button(words.ADD_FACTOR, DRAFT, extra['add_factor']),
            formpanels.heading(words.GROUPS),
            formpanels.grid(groups, [words.GROUP, words.ROLE,
                                     *(f"{column['name']} ({column['unit']})" if column.get('unit') else column['name']
                                       for column in columns), words.REPLICATES],
                            lambda row: [[row['name']], [row['role']], *(cell for _column, cell in row.cells()),
                                         [row['replicates']], [row['DELETE']]],
                            legend=words.GROUP, add=words.ADD_GROUP,
                            empty_text=words.NO_GROUP_YET_USE_ADD_GROUP if columns
                            else words.NAME_A_FACTOR_FIRST_THE_GROUPS)],
            hidden=[form['version']],
            errors=[*form.non_field_errors(), *factors.non_form_errors(), *groups.non_form_errors()],
            actions=[formpanels.button(words.SAVE_DESIGN, primary=True)])], has_errors=refused)


def places_panel(experiment, extra):
    """The Places tab of the new look (experiments/_places.html): how the tanks were given, then a started experiment's
    tanks as they stand, or the seeded deal and the rows by hand as one form (or what must come first)."""
    from django.utils import formats

    form, places, span = extra['places_form'], extra['places'], extra.get('span')
    title = words.PLACES
    refused = bool(form.errors or places.non_form_errors() or any(places.errors)) if form.is_bound else False
    blocks = [formpanels.notice(extra['allocation']) if extra.get('allocation') else None]
    if extra.get('frozen'):
        blocks += [formpanels.help_text(words.THE_EXPERIMENT_HAS_STARTED_ITS_TANKS),
                   formpanels.table(title, [
                       L.column('group', words.GROUP), L.column('replicate', words.REPLICATE),
                       L.column('tank', words.TANK), L.column('from', words.FROM),
                       L.column('until', words.UNTIL)], [
                       L.row(cell.id, {
                           'group': L.cell(cell.group.name), 'replicate': L.cell(f'R{cell.replicate.number}'),
                           'tank': L.cell(f'{cell.unit.code} · {cell.unit.name}'),
                           'from': L.cell(formats.date_format(cell.first, 'DATE_FORMAT')),
                           'until': L.cell(formats.date_format(cell.last, 'DATE_FORMAT'), sub=[words.left(cell)])})
                       for cell in extra.get('cells', ())]),
                   None if extra.get('cells') else formpanels.help_text(words.NO_TANK_IS_PLACED)]
    elif span is None:
        blocks.append(formpanels.notice(words.SET_DAY_0_ON_THE_DETAILS, 'warning'))
    elif not places.forms:
        blocks.append(formpanels.help_text(words.NO_REPLICATE_YET_DESIGN_THE_GROUPS))
    else:
        blocks += [
            formpanels.help_text(words.booked_for(span, extra.get('error_df'))),
            formpanels.form(extra['places_url'], title, [
                formpanels.heading(words.RANDOMISE),
                formpanels.help_text(words.CHOOSE_AS_MANY_TANKS_OR_SYSTEMS),
                formpanels.fields(form['pool'], form['seed']),
                formpanels.button(words.RANDOMISE, 'action', 'randomise'),
                formpanels.heading(words.BY_HAND),
                formpanels.grid(places, [words.REPLICATE, words.TANKS, words.ADD_THE_TANKS_OF_A_SYSTEM, words.FROM, words.UNTIL],
                                lambda row: [[row['tanks']], [row['system']], [row['first']], [row['last']]],
                                legend=words.REPLICATE, empty_text='', head=lambda row: row.label),
                *(formpanels.notice(said) for said in extra.get('kept', ())),
                formpanels.fields(form['note'])],
                hidden=[form['version']], errors=[*form.non_field_errors(), *places.non_form_errors()],
                actions=[formpanels.button(words.SAVE_PLACES, 'action', 'save', primary=True)])]
    return formpanels.panel('places', title, blocks, has_errors=refused)


def allocation_banner(experiment):
    """How the tanks were given to the replicates, as the Places tab says it (nothing, while they have not been)."""
    if experiment.allocation_method == AllocationMethod.RANDOMISED:
        said = gettext('Randomised, seed %(seed)d.') % {'seed': experiment.allocation_seed}
        if experiment.allocation_deal is None:                       # dealt before the list was kept (migration 0014)
            return f"{said} {gettext('The codes the tanks had that day are in the activity log.')}"
        # the group by the name it has now: a copy's groups may have been renamed for their source's names not to be read
        names = {str(pk): f'{group} R{number}' for pk, group, number in Replicate.objects.filter(
            group__experiment=experiment).values_list('pk', 'group__name', 'number')}
        return '%s %s' % (said, gettext('Dealt, with the codes of that day: %(deal)s.') % {'deal': '; '.join(
            f"{names.get(row['replicate'], '–')}: {row['code']}" for row in experiment.allocation_deal)})
    if experiment.allocation_method == AllocationMethod.MANUAL:
        return gettext('Placed by hand: %(reason)s') % {'reason': experiment.allocation_note}
    return ''


class ExperimentDesignView(ResourceView):
    """Saves an experiment's design, a part of editing it (its change permission): the factors and the groups, as a
    whole (experiments.services.save_design). Posted with the draft marker it renders the grid again with the columns
    changed (or a factor added) and what was entered, saving nothing."""

    action = 'change'

    def get(self, request, pk):
        return done(request, reverse(self.resource.url_name('edit'), args=[pk]))

    def post(self, request, pk):
        r = self.resource
        experiment = self.get_object(pk)
        page = UpdateView.as_page(r, request)
        if DRAFT in request.POST:
            design = design_forms(experiment, draft=request.POST, add_factor=request.POST[DRAFT] == ADD_FACTOR)
            return page.page(r.form(request, instance=experiment), experiment, open_tab='design',
                             **r.edit_extras(request, experiment, design))
        form, factors, groups = design = design_forms(experiment, data=request.POST)
        if form.is_valid() & factors.is_valid() & groups.is_valid():
            factor_rows, group_rows = design_rows(factors, groups)
            try:
                services.save_design(request.user, experiment, factor_rows, group_rows, form.cleaned_data['version'])
            except ValidationError as error:
                for message in error.messages:
                    form.add_error(None, message)
            else:
                messages.success(request, gettext('Design of “%(experiment)s” saved.') % {'experiment': experiment})
                return done(request, reverse(r.url_name('edit'), args=[pk]), stay=True)
        response = page.page(r.form(request, instance=experiment), experiment, open_tab='design',
                             **r.edit_extras(request, experiment, design))
        response.status_code = 422
        return response


def say_tasks_out_of_sight(request, experiment):
    """After an experiment starts, a tank of it is replaced or released, or who may read it changes: the tasks at the places
    it seals that are for people who do not see them, today or from a day to come (`kept_from`). Such a routine vanishes from
    their list while it goes on being planned for them, and an oxygen round nobody does is a danger to the fish (12b-G7).
    Said and logged on each task, never blocked. Who may not read tasks is told that there are some, not which. An experiment
    that seals nothing (a draft, or one open to everyone) takes no task out of anybody's sight: it has no cells."""
    found = kept_from(experiment) if sealing.cells().filter(work=experiment.pk).exists() else []
    if not found:
        return
    for record, people in found:
        tasks_services.note_out_of_sight(request.user, record, people)
    if not request.user.has_perms(READS_TASKS):
        messages.warning(request, gettext('There are tasks at the places of this experiment for people who do not see them: '
                                          'ask whoever plans the tasks to give them to someone who does.'))
        return
    messages.warning(request, gettext('These tasks at the places of this experiment are for people who do not see them: '
                                      '%(tasks)s. Give them to someone who does.') % {'tasks': named(found)})


def named(found):
    """'Oxygen round (Kari); Net check (Ola); 2 more': tasks with the people who do not see them, for one notice."""
    shown = '; '.join(f'{record} ({tasks_read.names(people)})' for record, people in found[:SHOWN_TASKS])
    more = len(found) - SHOWN_TASKS
    if more > 0:
        shown += '; ' + ngettext('%(count)d more', '%(count)d more', more) % {'count': more}
    return shown


def kept_from(experiment):
    """[(record, the people it is for who do not see it)]: the tasks on the days an experiment has booked their place, whether
    it has started or not: what the Start dialog says ahead is what is said once it has. It is asked of the days, not of what is
    hidden at this moment: a trial that starts next week takes the oxygen round away then, and nobody would be told."""
    placed = ReplicateUnit.objects.filter(replicate__group__experiment=experiment)
    booked = ReplicateSystem.objects.filter(replicate__group__experiment=experiment)
    records = tasks_read.lying_on(placed, booked, sealing.today(experiment.site))
    given = {person for record in records for person in record.assignees.all()}
    able = set(tasks_read.readers().filter(pk__in=[person.pk for person in given]))
    out = set(sealing.kept_out(experiment, Task, able))
    found = [(record, [person for person in record.assignees.all() if person in out]) for record in records]
    return [(record, people) for record, people in found if people]


def tasks_to_go_out_of_sight(request, experiment):
    """What the Start dialog says ahead of the tasks that `say_tasks_out_of_sight` names once a draft has started, '' when
    there are none: starting cannot be taken back, and the oxygen round can be given to someone else first. Only said; the
    log is written with the start."""
    found = kept_from(experiment)
    if not found:
        return ''
    if not request.user.has_perms(READS_TASKS):
        return gettext('Once it starts, tasks at its places go out of sight of the people they are for. First ask whoever plans '
                       'the tasks to give them to someone who will see them.')
    return gettext('Once it starts, these tasks at its places go out of sight of the people they are for: %(tasks)s. First give '
                   'them to someone who will see them.') % {'tasks': named(found)}


class ExperimentPlacesView(ResourceView):
    """Places an experiment's tanks, a part of editing it (its change permission): either the seeded deal of a pool to
    the replicates (`action=randomise`) or the rows by hand (`action=save`, with the reason), each as a whole
    (experiments.services.randomise, save_places)."""

    action = 'change'
    RANDOMISE = 'randomise'

    def get(self, request, pk):
        return done(request, reverse(self.resource.url_name('edit'), args=[pk]))

    def post(self, request, pk):
        r = self.resource
        experiment = self.get_object(pk)
        page = UpdateView.as_page(r, request)
        form, places = posted = places_forms(experiment, data=request.POST)
        deal = request.POST.get('action') == self.RANDOMISE
        done_ok = False
        if form.is_valid() and (deal or places.is_valid()):
            try:
                if deal:
                    pool = self.pool(experiment, form)
                    seed = form.cleaned_data['seed']
                    if seed is None:
                        raise ValidationError(gettext('Give the seed: a whole number the deal is repeated from.'))
                    services.randomise(request.user, experiment, pool, seed, form.cleaned_data['version'])
                else:
                    services.save_places(request.user, experiment, place_rows(experiment, places),
                                         form.cleaned_data['version'], form.cleaned_data['note'])
            except ValidationError as error:
                for message in error.messages:
                    form.add_error(None, message)
            else:
                done_ok = True
        if done_ok:
            messages.success(request, gettext('Places of “%(experiment)s” saved.') % {'experiment': experiment})
            return done(request, reverse(r.url_name('edit'), args=[pk]), stay=True)
        response = page.page(r.form(request, instance=experiment), experiment, open_tab='places',
                             **r.edit_extras(request, experiment, places=posted))
        response.status_code = 422
        return response

    @staticmethod
    def pool(experiment, form):
        """The tanks and systems of the site the person chose, from the tokens the pool carries."""
        tokens = form.cleaned_data['pool']
        tanks = Tank.objects.filter(pk__in=[token[5:] for token in tokens if token.startswith('tank:')],
                                    production_department__site=experiment.site)
        systems = System.objects.filter(pk__in=[token[7:] for token in tokens if token.startswith('system:')],
                                        site=experiment.site)
        return [*tanks, *systems]


class ExperimentStartView(ResourceView):
    """The Start dialog (the change permission): what is wrong with the design (the errors block, the warnings are
    acknowledged by one box that carries their fingerprint), what starting does, whose tasks go out of sight with it, and
    Start (experiments.services.start)."""

    action = 'change'
    template = 'experiments/experiment_start.html'

    def form(self, experiment, data=None, initial=None):
        """The form as it stands now: what is wrong with the design, and the weighings to come with who may be given them, for
        whoever may create tasks."""
        assessment = design_module.assess(experiment) if experiment.status == Status.DRAFT else None
        starts = assessment is not None and not experiment.is_template and not assessment.errors
        ahead = services.weighings(experiment) if starts and self.request.user.has_perms(MAKES_TASKS) else []
        people = services.weighers(experiment) if ahead else []
        return StartForm(data, assessment=assessment, weighings=ahead, people=people, initial={
            **(initial or {}), 'weighed_by': [user.pk for user in people if user == self.request.user]})

    def page(self, form, experiment, status=200):
        r = self.resource
        starts = experiment.status == Status.DRAFT and not experiment.is_template
        context = self.context(form=form, object=experiment, findings=form.assessment,
                               out_of_sight=tasks_to_go_out_of_sight(self.request, experiment) if starts else '',
                               back_url=reverse(r.url_name('edit'), args=[experiment.pk]))
        response = dialogs.page(self.request, self.template, {
            **context, 'heading': gettext('Start %(experiment)s') % {'experiment': experiment},
            'eyebrow': f'{context["group"]} · {context["title"]}'})
        response.status_code = status
        return response

    def get(self, request, pk):
        experiment = self.get_object(pk)
        return self.page(self.form(experiment, initial={'version': experiment.version}), experiment)

    def post(self, request, pk):
        r = self.resource
        experiment = self.get_object(pk)
        form = self.form(experiment, data=request.POST)
        if form.is_valid():
            try:
                services.start(request.user, experiment, form.cleaned_data['start_ack'], form.cleaned_data['version'],
                               weighed_by=form.weighers)
            except ValidationError as error:
                for field, found in error.message_dict.items():
                    for message in found:
                        form.add_error(None if field == NON_FIELD_ERRORS else field, message)
            else:
                messages.success(request, gettext('“%(experiment)s” started.') % {'experiment': experiment})
                if form.weighers:
                    count = len(form.weighings)
                    messages.success(request, ngettext('%(count)d task made for the weighings: it is on Tasks.',
                                                       '%(count)d tasks made for the weighings: they are on Tasks.', count)
                                     % {'count': count})
                say_tasks_out_of_sight(request, experiment)
                return done(request, reverse(r.url_name('edit'), args=[pk]), stay=True)
        return self.page(form, experiment, status=422)


class ExperimentCopyView(ResourceView):
    """The copy dialog (the add permission: Create creates and copies): a new draft experiment, or a template, with the design
    of this one, never its tanks, allocation or team; the copier leads it (experiments.services.copy)."""

    action = 'add'
    template = 'experiments/experiment_copy.html'

    def page(self, form, source, status=200):
        context = self.context(form=form, object=source, back_url=reverse(self.resource.url_name('list')))
        response = dialogs.page(self.request, self.template, {
            **context, 'heading': gettext('Copy %(experiment)s') % {'experiment': source},
            'eyebrow': f'{context["group"]} · {context["title"]}'})
        response.status_code = status
        return response

    def get_object(self, pk):
        """A copy takes the design: only someone who reads it copies it."""
        source = super().get_object(pk)
        if 'design' not in sealing.parts_of(source):
            raise PermissionDenied
        return source

    def get(self, request, pk):
        source = self.get_object(pk)
        kind = CopyForm.TEMPLATE if request.GET.get('as') == CopyForm.TEMPLATE else CopyForm.EXPERIMENT
        # Of an experiment that is not open to everyone no name is proposed: the log keeps a copy's first name as it was
        # written, and is opened with the copy (EXP-5).
        name = '' if source.audience in sealing.barred_audiences(False) else copies.copy_name(Experiment, source.name)
        return self.page(CopyForm(initial={'name': name, 'kind': kind}), source)

    def post(self, request, pk):
        r = self.resource
        source = self.get_object(pk)
        form = CopyForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            first = EntryKey.record_of(data['token'], Experiment) if data['token'] else None
            if first is not None:
                # the same form sent again: its first sending made the copy, and what this one says is not used: said,
                # with what the first one was sent with (core.already, review D6-6)
                return already.answer(request, already.AlreadyRecorded(first), form,
                                      back=reverse(r.url_name('list')) if first.is_deleted else
                                      reverse(r.url_name('edit'), args=[first.pk]), shown_at=r.url_name('delete'))
            try:
                with transaction.atomic(), already.sending(form):
                    new = services.copy(request.user, source, data['name'], data['starts_on'],
                                        data['kind'] == CopyForm.TEMPLATE, data['token'])
                    if not new.members.exists():            # a form sent twice finds the copy it made, with its lead
                        TeamList.save(request.user, new, [TeamList.lead(request.user)],
                                      r.entity_type())
            except ValidationError as error:
                for message in error.messages:
                    form.add_error(None, message)
            else:
                messages.success(request, gettext('Copied as “%(copy)s”: a draft, to change and start.') % {
                    'copy': new})
                return done(request, reverse(r.url_name('edit'), args=[new.pk]), stay=True)
        return self.page(form, source, status=422)



class ExperimentAmendView(ResourceView):
    """A tank of a running experiment leaves or is replaced (the change permission): a dialog with the tank, its replicate and
    its days, the fields of its form and the reason, which is asked (experiments.services.release_unit, replace_unit). The day
    offered is today, or the tank's first day in the experiment while that is ahead."""

    action = 'change'
    template = 'experiments/experiment_amend.html'
    heading = ''
    done_text = ''
    weigh_at_the_move = False           # whether the dialog says that the fish are to be weighed, and why

    def get_placement(self, experiment, placement):
        return get_object_or_404(ReplicateUnit.objects.select_related('replicate__group', 'unit'), pk=placement,
                                 replicate__group__experiment=experiment)

    def page(self, form, experiment, placement, status=200):
        context = self.context(form=form, object=experiment, placement=placement, heading_text=self.heading,
                               weigh_at_the_move=self.weigh_at_the_move,
                               leaving=read.leaving(experiment, [placement]),
                               back_url=reverse(self.resource.url_name('detail'), args=[experiment.pk]) + '?tab=data')
        response = dialogs.page(self.request, self.template, {
            **context, 'heading': self.heading, 'eyebrow': f'{context["group"]} · {experiment.code}'})
        response.status_code = status
        return response

    def get(self, request, pk, placement):
        experiment = self.get_object(pk)
        row = self.get_placement(experiment, placement)
        today = sealing.today(experiment.site)
        return self.page(self.form(experiment, row, initial={'version': experiment.version, **self.initial(max(today, row.from_on))}),
                         experiment, row)

    def post(self, request, pk, placement):
        r = self.resource
        experiment = self.get_object(pk)
        row = self.get_placement(experiment, placement)
        form = self.form(experiment, row, data=request.POST)
        if form.is_valid():
            try:
                self.apply(request.user, row, form.cleaned_data)
            except ValidationError as error:
                for message in error.messages:
                    form.add_error(None, message)
            else:
                messages.success(request, str(self.done_text) % {'tank': row.unit.code, 'experiment': experiment})
                say_tasks_out_of_sight(request, experiment)
                return done(request, reverse(r.url_name('detail'), args=[pk]) + '?tab=data')
        return self.page(form, experiment, row, status=422)


class ExperimentReleaseView(ExperimentAmendView):
    heading = _('Release a tank')
    done_text = _('%(tank)s left “%(experiment)s”.')

    def initial(self, day):
        return {'last_day': day}

    def form(self, experiment, placement, data=None, initial=None):
        return ReleaseForm(data, initial=initial)

    def apply(self, user, row, data):
        services.release_unit(user, row, data['last_day'], data['reason'], data['version'])


class ExperimentEndView(ResourceView):
    """A running experiment is ended (the change permission; its team, as a release): what ending does, the fish that stay in its
    tanks and what opens, the last day and the reason while tanks are booked after today (experiments.services.end)."""

    action = 'change'
    template = 'experiments/experiment_end.html'

    def page(self, form, experiment, placed, status=200):
        heading = gettext('End the experiment')
        context = self.context(form=form, object=experiment, placed=placed, heading_text=heading,
                               leaving=read.leaving(experiment, placed or services.last_placed(experiment)),
                               back_url=reverse(self.resource.url_name('detail'), args=[experiment.pk]))
        response = dialogs.page(self.request, self.template, {
            **context, 'heading': heading, 'eyebrow': f'{context["group"]} · {experiment.code}'})
        response.status_code = status
        return response

    def get(self, request, pk):
        experiment = self.get_object(pk)
        placed = services.still_placed(experiment)
        return self.page(EndForm(still_placed=bool(placed), initial={
            'version': experiment.version, 'last_day': sealing.today(experiment.site)}), experiment, placed)

    def post(self, request, pk):
        experiment = self.get_object(pk)
        placed = services.still_placed(experiment)
        form = EndForm(request.POST, still_placed=bool(placed))
        if form.is_valid():
            data = form.cleaned_data
            try:
                services.end(request.user, experiment, data.get('last_day'), data['reason'], data['version'])
            except ValidationError as error:
                for message in error.messages:
                    form.add_error(None, message)
            else:
                messages.success(request, gettext('“%(experiment)s” ended.') % {'experiment': experiment})
                return done(request, reverse(self.resource.url_name('detail'), args=[pk]))
        return self.page(form, experiment, placed, status=422)


class ExperimentReplaceView(ExperimentAmendView):
    heading = _('Replace a tank')
    done_text = _('%(tank)s was replaced in “%(experiment)s”.')
    weigh_at_the_move = True

    def initial(self, day):
        return {'from_day': day}

    def form(self, experiment, placement, data=None, initial=None):
        return ReplaceForm(data, initial=initial, experiment=experiment, leaving=placement.unit)

    def apply(self, user, row, data):
        services.replace_unit(user, row, data['new_unit'], data['from_day'], data['reason'], data['version'])


class AudienceForm(forms.Form):
    """Who may read the experiment, set by its lead."""

    audience = forms.ChoiceField(label=_('Who may read it'), choices=Experiment.Audience.choices,
                                 widget=forms.RadioSelect)


class ShareForm(forms.Form):
    """A share the lead gives: a person or a role, the parts, the last day and why."""

    person = forms.ModelChoiceField(
        label=_('Person'), queryset=None, required=False,
        help_text=_('Anyone with an account and a role. Someone whose roles do not include Experiments: read opens it '
                    'once the platform admin gives them such a role (Research collaborator).'))
    role = forms.ModelChoiceField(label=_('Role'), queryset=Group.objects.order_by('name'), required=False)
    parts = forms.MultipleChoiceField(label=_('Parts'), choices=SharePart.choices, widget=forms.CheckboxSelectMultiple,
                                      help_text=_('The results bring the data, the design and the systems with them; '
                                                  'the data the design and the systems; the water the systems.'))
    until = forms.DateField(label=_('Until'), widget=DayInput(),
                            help_text=_('At most two years; renew it when it ends.'))
    reason = forms.CharField(label=_('Reason'), max_length=300)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Any active account with a role: an outside researcher is an ordinary account the platform admin made (no guest
        # accounts, owner decision of 23.11.2026); they open the experiment once their roles include Experiments: read
        # (the Research collaborator role, experiments.roles). An account with no role (the platform admin's own) is
        # not offered (review F9).
        accounts = get_user_model().objects.filter(is_active=True, groups__isnull=False).distinct()
        self.fields['person'].queryset = accounts.order_by('first_name', 'last_name', 'username')
        self.fields['person'].label_from_instance = person_name

    def clean(self):
        cleaned = super().clean()
        if bool(cleaned.get('person')) == bool(cleaned.get('role')):
            raise ValidationError(_('Choose one person or one role.'))
        return cleaned


class ExperimentSharingView(ResourceView):
    """The lead's Sharing page: who may read the experiment (its audience), who outside the team holds which part until
    when and why, a new share and a revoke. Nobody else opens it, not the platform admin either (owner amendment C4:
    the experiment's owner alone decides who sees it)."""

    action = 'view'
    template = 'experiments/experiment_sharing.html'
    template_next = 'experiments/experiment_sharing_next.html'

    def get_object(self, pk):
        experiment = super().get_object(pk)
        if not services.is_lead(self.request.user, experiment):
            raise PermissionDenied
        return experiment

    def page(self, form, experiment, status=200, audience_form=None):
        # Ended or live on the database's clock, the one a share's window is judged on (experiments.sealing.live)
        shares = (ExperimentShare.objects.filter(experiment=experiment).select_related('user', 'group', 'revoked_by')
                  .annotate(ended=ExpressionWrapper(Q(valid_until__lte=Now()), output_field=BooleanField())))
        audience_form = audience_form or AudienceForm(initial={'audience': experiment.audience})
        # the new look draws the classic page's parts as plates (experiments/experiment_sharing_next.html)
        template = self.template_next if is_next(self.request) and not is_modal(self.request) else self.template
        response = render_page(self.request, template, self.context(
            form=form, audience_form=audience_form, object=experiment, shares=shares,
            back_url=reverse(self.resource.url_name('detail'), args=[experiment.pk])))
        response.status_code = status
        return response

    def get(self, request, pk):
        return self.page(ShareForm(), self.get_object(pk))

    def post(self, request, pk):
        experiment = self.get_object(pk)
        if 'audience' in request.POST:
            return self.post_audience(request, experiment)
        form = ShareForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            # The end of the last day on the experiment's site's clock.
            until = timezone.make_aware(timezone.datetime.combine(data['until'], timezone.datetime.max.time()),
                                        timezone=zone_of(experiment.site))
            try:
                services.share(request.user, experiment, data['person'], data['parts'], until, data['reason'],
                               group=data['role'])
            except ValidationError as error:
                for message in error.messages:
                    form.add_error(None, message)
            else:
                messages.success(request, gettext('Shared.'))
                return done(request, reverse('experiments:experiment_sharing', args=[pk]))
        return self.page(form, experiment, status=422)


    def post_audience(self, request, experiment):
        form = AudienceForm(request.POST)
        if form.is_valid():
            try:
                experiment = services.set_audience(request.user, experiment, form.cleaned_data['audience'])
            except ValidationError as error:
                for message in error.messages:
                    form.add_error(None, message)
            else:
                messages.success(request, gettext('Saved.'))
                say_tasks_out_of_sight(request, experiment)
                return done(request, reverse('experiments:experiment_sharing', args=[experiment.pk]))
        return self.page(ShareForm(), experiment, status=422, audience_form=form)


class ExperimentRawDataView(ResourceView):
    """The experiment's raw data as one CSV (experiments/rawdata.py), for whoever reads its data: its team, a grantee of
    the data or the results. Anyone else who may open the experiment is refused, and the refusal is logged; every
    download goes to the read log (EXPORT), the team's too, so the lead sees on Who looked who took the data."""

    action = 'view'

    def get(self, request, pk):
        experiment = self.get_object(pk)
        if experiment.is_template or 'data' not in sealing.parts_of(experiment):
            core_sealing.log_access(AccessEvent.Kind.DENIED, self.resource.entity_type(), experiment.pk, part='data',
                                    route=request.path)
            raise PermissionDenied
        lines = rawdata.lines(experiment)
        core_sealing.log_access(AccessEvent.Kind.EXPORT, self.resource.entity_type(), experiment.pk, part='data',
                                route=request.path)
        response = StreamingHttpResponse(lines, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{rawdata.filename(experiment)}"'
        return response


class ExperimentRevokeView(ExperimentSharingView):
    """A revoke is a POST from the Sharing page; a GET goes back to it (after the same checks: an experiment the person
    may not see answers as an unknown one)."""

    def get(self, request, pk, share):
        self.get_object(pk)
        return done(request, reverse('experiments:experiment_sharing', args=[pk]))

    def post(self, request, pk, share):
        experiment = self.get_object(pk)
        row = get_object_or_404(ExperimentShare.objects.filter(experiment=experiment), pk=share)
        services.revoke(request.user, row)
        messages.success(request, gettext('The share was revoked.'))
        return done(request, reverse('experiments:experiment_sharing', args=[pk]))
