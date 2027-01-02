"""Operations › Harvest: the harvests recorded (Harvested), with the book against the scale and totals per
batch and site; the strip that joins it to the plans (Harvest plan, Production plans: farm/resources/
harvest_plan.py); and what Production units shows of harvest and handling (the drawer's part, the row badge).

A read page, as Feeding records is: filters in the address, 50 rows a page, voided harvests on request. It opens on the
last twelve months, said beside the total; dates or "All years" ask for more.
Recording a harvest stays the stock's dialog (a unit's drawer, or a plan's "Record harvest"); voiding one, and
entering a voided one again in its place, are the stock's. Who may do what: reading needs view on the harvest records
(config/access.py, area Harvested); the links need the stock's permissions."""
from urllib.parse import urlencode

from django.contrib.auth.decorators import permission_required
from django.db.models import F, prefetch_related_objects
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from core import navigation, query
from core.crud import render_page
from core.dates import read_day
from core.ui import is_next

from .. import words
from ..handling import check, fasting
from ..health import cases
from ..models import (
    Batch, HandlingPlanItem, ProductionDepartment, SlaughterFacility, Site, Species, StockMovement,
    Tank,
)
from ..models.handling import HandlingKind
from ..models.harvest import NOT_FOR_FOOD
from ..models.species import in_reading_order
from ..models.stock import MovementKind
from ..stock import read as stock_read, records
from ..stock.at_sea import months_after
from ..stock.dates import earliest, local_today, shown_date
from . import forecast, read

VIEW = 'farm.view_harvestrecord'
PLAN, TARGETS = 'farm.view_handlingplanitem', 'farm.view_productionplan'
FILTERS = ('site', 'department', 'unit', 'batch', 'species', 'facility', 'food', 'from', 'to', 'all', 'voided')
PAGE_SIZE = 50


def tabs(request, current):
    """The strip of the Harvest group's pages the person may read: Harvested, Harvest plan, Production plans."""
    pages = [('harvested', VIEW, 'farm:harvests'), ('plan', PLAN, 'farm:handlingplanitem_list'),
             ('targets', TARGETS, 'farm:productionplan_list')]
    return [{'label': navigation.place(perm).entry.label, 'url': reverse(url_name), 'current': key == current}
            for key, perm, url_name in pages if request.user.has_perm(perm)]


def _context(**extra):
    place = navigation.place(VIEW)
    return {'title': place.entry.label, 'eyebrow': f'{place.section.label} · {place.group.label}', **extra}


SORTS = {'date': 'operation__date', 'unit': 'unit__code', 'batch': 'batch__code', 'fish': -F('count_delta')}     # taken out of the book


def _filtered(params, request):
    """The harvest lines the filters choose, newest first, voided ones only when asked for; the filters'
    choices; and the lines before the filters. A value that names nothing is dropped (core.query.named)."""
    every = StockMovement.objects.filter(kind=MovementKind.HARVEST)
    lines = every.order_by('-operation__date', '-operation__created_at')
    if params['voided'] != '1':
        params['voided'] = ''
        lines = lines.filter(operation__is_deleted=False)
    everything = lines
    lookups = {'site': 'unit__production_department__site', 'department': 'unit__production_department',
               'unit': 'unit', 'batch': 'batch', 'species': 'batch__species',
               'facility': 'operation__harvest_record__facility'}
    # what was ever harvested, and where: one statement for the six lists
    harvested = list(every.order_by().values_list(*lookups.values()).distinct())
    ids = {key: {row[at] for row in harvested} - {None} for at, key in enumerate(lookups)}
    offered = {'site': Site.all_objects.order_by('name'), 'department': ProductionDepartment.all_objects.order_by('name'),
               'unit': Tank.all_objects.order_by('code'), 'batch': Batch.all_objects.order_by('-input_date', '-code'),
               'species': in_reading_order(Species.all_objects),
               'facility': SlaughterFacility.all_objects.order_by('name')}
    choices = {key: rows.filter(pk__in=ids[key]) for key, rows in offered.items()}
    chosen = query.chosen(params, choices, offered)             # each list read once: offered and checked
    for key, lookup in lookups.items():
        if chosen[key] is not None:
            lines = lines.filter(**{lookup: chosen[key]})
    choices['food'] = [('yes', _('For food')), ('no', str(words.NOT_FOR_FOOD))]
    if params['food'] not in dict(choices['food']):
        params['food'] = ''
    elif params['food'] == 'no':
        lines = lines.filter(operation__harvest_record__purpose__in=NOT_FOR_FOOD)
    else:                                            # as read.not_for_food: a harvest without a record is for food
        lines = lines.exclude(operation__harvest_record__purpose__in=NOT_FOR_FOOD)
    for key, lookup in (('from', 'operation__date__gte'), ('to', 'operation__date__lte')):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
        if day:
            lines = lines.filter(**{lookup: day})
    return lines, choices, everything


def _period(params):
    """(the first day the page shows, or None, and the period in words, said beside the total). Without a date and without
    "All years" the page is of the last twelve months: the book's kilos are worked out for every harvest it adds up, and a
    farm keeps its harvests for many years (decided 2026-12-29)."""
    first, last = (shown_date(params[key]) if params[key] else '' for key in ('from', 'to'))
    params['all'] = '1' if params['all'] == '1' else ''
    if first and last:
        return None, _('from %(first)s to %(last)s') % {'first': first, 'last': last}
    if first or last:
        return None, (_('from %(date)s on') if first else _('until %(date)s')) % {'date': first or last}
    if params['all']:
        return None, _('all years')
    since = months_after(local_today(), -12)
    return since, _('the last twelve months, from %(date)s') % {'date': shown_date(since)}


def _links(request, rows):
    """{operation id: (its void's address, the address that enters a voided one again)}, as the stock's records offer them
    (farm.stock.records.links): none of a unit whose fish are not the person's to read."""
    units = {row.operation.pk: row.unit for row in rows}
    withheld = stock_read.withheld(units.values())
    prefetch_related_objects([row.operation for row in rows if row.operation.is_deleted], 'movements')
    return records.links(request.user, [row.operation for row in rows if row.unit.pk not in withheld],
                         {'next': request.get_full_path()}, first=lambda operation: earliest(units[operation.pk]))


@permission_required(VIEW, raise_exception=True)
def harvests(request):
    """Operations › Harvest › Harvests: one row per harvest, the book against the scale, totals per batch
    and per site of the rows the filters choose, in the last twelve months unless asked otherwise (`_period`)."""
    params = {key: request.GET.get(key, '').strip() for key in FILTERS}
    every, choices, everything = _filtered(params, request)
    since, period = _period(params)
    lines = every if since is None else every.filter(operation__date__gte=since)
    # The totals count every live harvest chosen (one fold); the page is cut in the database and only its rows are built.
    live, moved = read.summary(lines)
    sorting = query.Sorting(request, SORTS)
    page = query.paged(sorting.applied(read.with_related(lines)), PAGE_SIZE, request.GET.get('page'))
    page.object_list = read.harvests(page.object_list, moved)
    grand = {total.for_food: total for total in read.totals(live, key=lambda row: 'all', label=lambda row: '')}
    links = _links(request, page.object_list)
    kept = {key: value for key, value in params.items() if value}
    # nothing in the last twelve months, but before them: said so, never "no harvest recorded yet"
    before = since is not None and not page.object_list and every.exists()
    context = _context(
        rows=[{'harvest': row, **dict(zip(('void_url', 'again_url'), links.get(row.operation.pk, ('', '')))),
               'case_url': cases.url(request.user, row.case, request.get_full_path())}
              for row in page.object_list],
        page=page, pager_query=urlencode(kept | sorting.kept), sorting=sorting, params=params, choices=choices,
        there_are=everything.count(), count_line=ngettext('%(count)d harvest', '%(count)d harvests', len(live)) % {'count': len(live)},
        grand=grand.get(True), grand_not_food=grand.get(False),       # food and not for food, never added up together
        by_batch=read.totals(live, key=lambda row: row.batch.pk, label=lambda row: row.batch.code),
        by_site=read.totals(live, key=lambda row: row.site.pk if row.site else None,
                            label=lambda row: row.site.name if row.site else _('No site')),
        period=period, all_years_url=f'?{urlencode({**kept, "all": "1"})}' if before else '',
        filtered=bool(kept.keys() - {'voided', 'all'}),
        clear_url=reverse('farm:harvests'), tabs=tabs(request, 'harvested'),
    )
    if is_next(request):
        # the new look: the shared list page (farm/harvest/pages.py) under the strip of the Harvest group's pages
        from .pages import harvests_props
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': harvests_props(request, context),
                                                            'list_above': 'farm/_harvest_tabs.html'})
    return render_page(request, 'farm/harvests.html', context)


# ---- what Production units shows ---------------------------------------------------------------------
def drawer(request, unit, stock):
    """The Harvest part of a stocked unit's drawer: the handling check of a harvest today (last fed, the rule,
    a medicine withdrawal) and the unit's open plans with the fast each asks for."""
    if stock is None:
        return {}
    today = local_today(unit)
    context = {'handling': check.assess(HandlingKind.HARVEST, unit, today)}
    if request.user.has_perm(PLAN):
        items = (HandlingPlanItem.objects.filter(unit=unit).select_related('batch__species', 'facility',
                                                                            'destination_unit', 'operation')
                 .order_by('date'))
        context['unit_plans'] = [{'item': item, 'status': item.status_on(today), 'fast': fasting.fast_of(item)}
                                 for item in items if item.is_open]
        context['plan_list_url'] = f'{reverse("farm:handlingplanitem_list")}?{urlencode({"unit": unit.pk})}'
    return context



# ---- a batch's growth plan ------------------------------------------------------------------------------
@permission_required(TARGETS, raise_exception=True)
def production_plan(request, unit_pk, batch_pk):
    """Operations › Harvest › Production plans › Growth plan: a batch in a unit, its plan ahead from today's estimate or
    (`?from=` a day) from a measured point, the measured weights beside it, the plan drawn (with the plan re-anchored at
    each measured point: the segments), and every day as a file (`?format=csv`, `excel`). Read with the production plans' right.
    The page's words and the file are farm/harvest/plan_page.py's, its charts farm/harvest/plan_charts.py's."""
    from . import plan_page
    unit = get_object_or_404(Tank.objects.select_related('production_department__site'), pk=unit_pk)
    as_file = request.GET.get('format') in ('csv', 'excel')
    found = forecast.plan_of(unit, batch_pk, read_day(request.GET.get('from', '')), segments=not as_file)
    if found is None:
        raise Http404
    batch = found.batch
    target_g = found.forecast.curve.target_g
    if as_file:
        return plan_page.file_response(unit, batch, found, excel=request.GET['format'] == 'excel')
    place = navigation.place(TARGETS)
    url = reverse('farm:production_plan', args=[unit.pk, batch.pk])
    kept = {'from': found.chosen.day.isoformat()} if found.chosen is not None else {}
    context = {
        'title': _('Growth plan · %(unit)s · %(batch)s') % {'unit': unit.code, 'batch': batch.code},
        'eyebrow': f'{place.section.label} · {place.group.label} · {place.entry.label}',
        'unit': unit, 'batch': batch, 'target_g': target_g, 'plan': found, 'url': url,
        'csv_url': f"{url}?{urlencode({**kept, 'format': 'csv'})}",
        'excel_url': f"{url}?{urlencode({**kept, 'format': 'excel'})}", 'back_url': reverse('farm:productionplan_list'),
        'tabs': tabs(request, 'targets'),
    }
    context['props'] = plan_page.props(request, context)
    if is_next(request):
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'list_above': 'farm/_harvest_tabs.html'})
    return render_page(request, 'farm/production_plan.html', context)


# ---- a batch's plan over the units it is in -------------------------------------------------------------------------
@permission_required(TARGETS, raise_exception=True)
def batch_plan(request):
    """Operations › Harvest › Production plans › Batch plan: a batch chosen (`?batch=`, one in stock; another value
    chooses none), every unit it is in with its plan ahead and the feed it will consume (farm/harvest/batch_plan.py).
    Read with the production plans' right."""
    from . import batch_plan as page
    choices = page.batches()
    batch = next((each for each in choices if str(each.pk) == request.GET.get('batch', '')), None)
    made, plan = page.parts(request, batch) if batch is not None else ([], None)
    place = navigation.place(TARGETS)
    title = (_('Batch plan · %(batch)s') % {'batch': batch.code}) if batch is not None else str(words.BATCH_PLAN)
    context = {'title': title, 'eyebrow': f'{place.section.label} · {place.group.label} · {place.entry.label}',
               'batch': batch, 'parts': made, 'plan': plan, 'batches': choices, 'tabs': tabs(request, 'targets')}
    context['props'] = page.props(request, context)
    if is_next(request):
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'list_above': 'farm/_harvest_tabs.html'})
    return render_page(request, 'farm/batch_plan.html', context)
