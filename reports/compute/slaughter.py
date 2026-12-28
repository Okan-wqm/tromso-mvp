"""The weekly planned-slaughter report (Mattilsynet, restkontrollforskriften § 9a; docs/regulatory-reports.md 1.6, 2.6):
for a slaughter facility and an ISO week, the kilos planned each weekday per locality and species, from the harvest
plan (Operations › Harvest › Harvest plan: planned harvests to the facility in the week, not cancelled).

The planned kilos are the plan's round kilos (whether Mattilsynet's planned kilos are round or gutted is unverified).
A plan counts on one day and at one facility (`placed`): its slaughter day, or the day the fish leave the unit when none
is given, and once its harvest is recorded the day and the facility of the record. The deadline is the earlier of
Thursday 24:00 of the week before and the day the fish start fasting for the first harvest of the week, also for a
slaughter planned after it: the regulation has no exception (law check LAW-5)."""
from collections import defaultdict
from decimal import Decimal
from typing import NamedTuple

from django.db.models import Q
from django.utils.translation import gettext as _

from farm import organisation
from farm.handling.fasting import fast_of
from farm.harvest.read import not_for_food
from farm.models import HandlingPlanItem, Site, SlaughterFacility, StockOperation, Tank
from farm.models.stock import OperationKind
from farm.stock import read as stock_read
from farm.stock.dates import shown_date

from .. import periods
from ..kinds import KINDS, ReportKind
from .common import Result, identity, note, number_fits, species_code, whole

WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
ZERO = Decimal(0)


class Entry(NamedTuple):
    """A harvest of the week as the report reads it: planned (a plan item, with its planned kilos) or never planned (a
    harvest recorded with no plan item: its weighed kilos)."""
    id: str
    unit: object
    batch: object
    date: object
    planned_kg: object
    planned: bool


def plans():
    """The harvest plans the report reads, whoever has deleted what since: live and not cancelled, of a batch that exists. A
    plan of a deleted unit counts once its harvest is recorded (the fish went), and is out of sight while it is open."""
    return (HandlingPlanItem.all_objects.filter(
        Q(unit__is_deleted=False) | Q(operation__is_deleted=False), kind=HandlingPlanItem.Kind.HARVEST, is_deleted=False,
        cancelled_reason='', batch__is_deleted=False)
        .select_related('unit__production_department__site', 'batch__species', 'facility',
                        'operation__harvest_record__facility'))


def placed(item):
    """THE facility and day a harvest plan counts at (the due list and the report): the plan's, on the slaughter day it
    gives or the day the fish are to leave; once its harvest is recorded, where and on the day it was, or the slaughter day
    given when that is later (the fish waited)."""
    if not item.done:
        return item.facility, item.slaughter_on or item.date
    record = getattr(item.operation, 'harvest_record', None)
    return (record.facility if record is not None else item.facility,
            max(item.operation.date, item.slaughter_on or item.operation.date))


def items_of(facility, period):
    """The harvest plans that count at the facility in the week (placed), but for those whose fish were destroyed or sent to
    ensilage when it came to it (`wasted_of`)."""
    return _planned(facility, period)[0]


def _planned(facility, period):
    """(the harvest plans that count at the facility in the week (`placed`); those planned for it that were done on another day
    or at another facility, and count there; those of both whose fish did not go to food, left out of the first two)."""
    week = (period.start, period.end)
    found = list(plans().filter(Q(date__range=week) | Q(slaughter_on__range=week) | Q(operation__date__range=week),
                                Q(facility=facility) | Q(operation__harvest_record__facility=facility)))
    here = sorted((item for item in found if _is_in(placed(item), facility, period)),
                  key=lambda item: (placed(item)[1], item.created_at))
    gone = [item for item in found if item.done and item not in here
            and _is_in((item.facility, item.slaughter_on or item.date), facility, period)]
    wasted = wasted_of(here + gone)
    return [item for item in here if item not in wasted], [item for item in gone if item not in wasted], wasted


def _is_in(place, facility, period):
    return place[0].pk == facility.pk and period.start <= place[1] <= period.end


def wasted_of(items):
    """Those of `items` (plan items) recorded as a harvest whose fish were destroyed or sent to ensilage: the report is
    about fish slaughtered to be eaten, so nothing of them is in it, nor owed for them (reports/due.py; HRP-3)."""
    found = not_for_food(item.operation_id for item in items if item.done)
    return [item for item in items if item.operation_id in found]


def plans_of(operation_ids):
    """THE planned-vs-done rule (audit F-085, F-227, F-238): {harvest operation id: the plan item it fulfils} of those of
    `operation_ids` recorded from a plan (`plans`). Such a harvest is read with its plan, on its own day and at its own
    facility (placed), as planned; it is never counted again as not planned. A harvest without a plan is unplanned."""
    return {item.operation_id: item for item in plans().filter(operation_id__in=list(operation_ids))}


def _harvests_of(facility, period):
    """The harvests for food to the facility in the week: the rule is about fish slaughtered to be eaten, so one whose fish
    were destroyed or sent to ensilage is not in it (HRP-3)."""
    found = list(StockOperation.objects.filter(kind=OperationKind.HARVEST, harvest_record__facility=facility,
                                               date__gte=period.start, date__lte=period.end).order_by('date', 'created_at'))
    wasted = not_for_food(operation.pk for operation in found)
    return [operation for operation in found if operation.pk not in wasted]


def _wasted_warnings(wasted, warnings):
    """The plans of the week whose fish were destroyed or sent to ensilage: said, since a notice that was filed holds them."""
    for item in wasted:
        warnings.append(_('The fish of the planned harvest of %(unit)s on %(date)s did not go to food (destroyed or '
                          'ensilage): it is not in this report; correct the notice if it was filed.') % {
            'unit': item.unit.code, 'date': shown_date(item.date)})


def unplanned_of(facility, period):
    """The harvests to the facility in the week that fulfil no plan (plans_of): the fish went and nobody planned them
    (the duty arises from the harvest, § 9a), read from the harvest's own weighed kilos."""
    operations = _harvests_of(facility, period)
    planned = plans_of(operation.pk for operation in operations)
    found = []
    for operation in (each for each in operations if each.pk not in planned):
        for line in (stock_read.live_lines().filter(operation=operation, kind='harvest')
                     .select_related('unit__production_department__site', 'batch__species').order_by('id')):
            found.append(Entry(str(operation.pk), line.unit, line.batch, operation.date, line.measured_weight_kg, False))
    return found


def entries_of(facility, period, items=None):
    """Every harvest of the week the report is about: the planned ones (`items`: items_of, when read), then the unplanned."""
    return [Entry(str(item.pk), item.unit, item.batch, placed(item)[1], item.planned_kg, True)
            for item in (items if items is not None else items_of(facility, period))] + unplanned_of(facility, period)


def _moved_warnings(items, gone, warnings):
    """Where the harvests recorded on another day or at another facility than planned count (placed): said in the report that
    has them, and in that of the plan's own week and facility, which no longer does."""
    for item in items:
        if item.done and (item.operation.date != item.date or placed(item)[0].pk != item.facility_id):
            warnings.append(_('The harvest of %(unit)s on %(date)s was planned for %(planned)s to %(facility)s: it is reported '
                              'as it was recorded; correct a notice filed before with the planned day.') % {
                'unit': item.unit.code, 'date': shown_date(item.operation.date), 'planned': shown_date(item.date),
                'facility': item.facility.name})
    for item in gone:
        warnings.append(_('The harvest of %(unit)s planned for %(planned)s was recorded on %(date)s to %(facility)s: it is '
                          'reported there, not here.') % {
            'unit': item.unit.code, 'planned': shown_date(item.date), 'date': shown_date(item.operation.date),
            'facility': placed(item)[0].name})


def planned_late(items, deadline):
    """What the due list, the page and the filing say of the slaughters planned after the report's deadline: '' when none.
    The deadline stands (§ 9a makes no exception): the notice is late from the start, and is filed as late (LAW-5)."""
    late = [item for item in items if periods.oslo_today(item.created_at) > deadline]
    if not late:
        return ''
    return _('%(units)s planned after the deadline of %(deadline)s: notify now, and expect Mattilsynet to ask why') % {
        'units': ', '.join(dict.fromkeys(item.unit.code for item in late)), 'deadline': shown_date(deadline)}


def compute(facility, period, correction=False):
    """The week's Result; a `correction` of a filed notice may say that nothing was slaughtered after all."""
    problems, warnings = [], []
    planned_items, gone, wasted = _planned(facility, period)
    items = entries_of(facility, period, planned_items)
    _moved_warnings(planned_items, gone, warnings)
    _wasted_warnings(wasted, warnings)
    late = planned_late(planned_items, deadline(facility, period, planned_items))
    if late:
        warnings.append(f'{late}.')
    sites = {}
    planned = defaultdict(lambda: ZERO)
    for item in items:
        site = item.unit.production_department.site
        if site is None:
            problems.append(_('%(unit)s is on no site.') % {'unit': item.unit.code})
            continue
        sites[site.pk] = site
        code = species_code(item.batch.species, problems)
        if not item.planned:
            warnings.append(_('The harvest of %(unit)s on %(date)s was not planned: its weighed kilos are reported, '
                              'late.') % {'unit': item.unit.code, 'date': shown_date(item.date)})
        if item.planned_kg is None:
            problems.append(_('The planned harvest of %(unit)s on %(date)s has no planned kilos (Operations › Harvest '
                              '› Harvest plan).') % {'unit': item.unit.code, 'date': shown_date(item.date)})
            continue
        planned[(site.pk, code, WEEKDAYS[item.date.isoweekday() - 1])] += item.planned_kg
    localities = {}
    for site in sorted(sites.values(), key=lambda site: site.name):
        species = {}
        for (site_id, code, weekday), kilos in planned.items():
            if site_id == site.pk:
                species.setdefault(code or '', {day: None for day in WEEKDAYS})[weekday] = whole(kilos)
        localities[str(site.pk)] = {**identity(site, problems), 'species': species}
    if not items:
        note(warnings if correction else problems, _('No harvest to this facility is planned in the week.'))
    warnings.append(_('The days are the days the fish leave their units, or the slaughter day a plan gives: check they are '
                      'the slaughter days.'))
    filer = _filer(facility)
    if filer is None:
        note(problems, _('%(facility)s has no company that files for it with a 9-digit organisation number (Purchasing › '
                         'Suppliers, the operator of Slaughter facilities).') % {'facility': facility})
    else:
        number_fits(filer, _('Correct it on %(company)s, which files for %(facility)s (Purchasing › Suppliers).') % {
            'company': facility.operator, 'facility': facility}, problems)
    content = {
        'kind': 'slaughter_planned', 'period': period.key,
        'facility': {'name': facility.name, 'approval_number': facility.approval_number, 'organisation_number': filer},
        'localities': localities, 'items': [item.id for item in items],
    }
    return Result(content, problems, warnings, scope(facility, period))


# The version of the rows scope() reads (reports.compute.SCOPE_VERSIONS): 2 adds the harvests the plans were recorded as
# (F-085); 3 reads the plans where they count (`placed`: the slaughter day, the harvest's own day and facility).
SCOPE_VERSION = 3


def scope(facility, period, version=SCOPE_VERSION):
    """The rows the week's figures are read from (for the fingerprint), without computing them; `version` 1 or 2 (a report
    filed before version 3, reports.compute.SCOPE_VERSIONS): as they were read then."""
    week = (period.start, period.end)
    of_the_plan = Q(facility=facility, date__range=week)
    if version >= 3:
        units = {item.unit.pk: item.unit.production_department.site_id for item in entries_of(facility, period)}
        of_the_plan |= Q(facility=facility, slaughter_on__range=week) | Q(
            operation__harvest_record__facility=facility, operation__date__range=week)
    else:
        units = _units_before_version_3(facility, week)
    return [
        ('plan_items', HandlingPlanItem.all_objects.filter(of_the_plan, kind=HandlingPlanItem.Kind.HARVEST)),
        ('harvests', StockOperation.all_objects.filter(kind=OperationKind.HARVEST, harvest_record__facility=facility,
                                                       date__range=week)),
        # The harvests the week's plans were recorded as, wherever and whenever they were done (plans_of).
        *([] if version == 1 else [('planned_harvests', StockOperation.all_objects.filter(
            plan_items__kind=HandlingPlanItem.Kind.HARVEST, plan_items__facility=facility,
            plan_items__date__range=week).distinct())]),
        ('facility', SlaughterFacility.all_objects.filter(pk=facility.pk)),
        ('sites', Site.all_objects.filter(pk__in={site for site in units.values() if site})),
        ('units', Tank.all_objects.filter(pk__in=set(units))),
    ]


def _units_before_version_3(facility, week):
    """{unit id: site id} of the week's plans by the plan's own day and of its unplanned harvests, as versions 1 and 2 of
    the scope read them (a deleted unit's plans left out), but for fish that did not go to food (`wasted_of`): a notice
    filed with them is to be corrected."""
    live = HandlingPlanItem.objects.filter(kind=HandlingPlanItem.Kind.HARVEST, cancelled_reason='')
    of_week = list(live.filter(facility=facility, date__range=week).select_related('operation', 'unit__production_department'))
    wasted = wasted_of(of_week)
    harvests = list(stock_read.live_lines().filter(
        kind='harvest', operation__kind=OperationKind.HARVEST,
        operation__harvest_record__facility=facility, operation__date__range=week).exclude(
        operation__in=live.filter(operation__isnull=False).values('operation')).values_list(
        'operation', 'unit', 'unit__production_department__site'))
    ensiled = not_for_food(operation for operation, _unit, _site in harvests)
    return {**{item.unit_id: item.unit.production_department.site_id for item in of_week if item not in wasted},
            **{unit: site for operation, unit, site in harvests if operation not in ensiled}}


def _filer(facility):
    """The organisation number of the company that files for the slaughterhouse (the report's own
    `organisasjonsnummer`: "selskapet som rapporterer planlagt slakt"): its operator's, nine digits; never taken from the
    farms whose fish it slaughters. None when the facility has no operator or its number is not nine digits."""
    operator = facility.operator
    return organisation.nine_digits(operator.organisation_number) if operator else None


def deadline(facility, period, items=None):
    """THE deadline of the facility's planned-slaughter report for the week (audit F-101: the due list, the report list,
    the report's page and the filing all read it, reports/compute `deadline_of`): the earlier of the rule's deadline
    (Thursday of the week before) and the first day the fish fast for a harvest of the week (restkontrollforskriften § 9a:
    "senest når fisken er satt til sulting"), the fast each plan asked for whether its harvest is done yet or not. It does
    not move for a slaughter planned after it (LAW-5; `planned_late` says so). An unplanned harvest has no fast to read: it
    is late from the rule's deadline."""
    fasts = [fast_of(item, done_too=True) for item in (items if items is not None else items_of(facility, period))]
    return min([KINDS[ReportKind.SLAUGHTER_PLANNED].deadline(period),
                *(fast.first_day for fast in fasts if fast is not None)])
