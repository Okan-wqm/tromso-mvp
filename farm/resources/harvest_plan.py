"""Operations › Harvest › Harvest plan and Production plans: the plans as tabs (core.crud), each with its
page of computed rows.

- Harvest plan: the planned harvests and transports, each with its derived status, planned against actual
  (the linked operation's lines), the fast it asks of its unit, a medicine withdrawal on its day, and
  "Record harvest" / "Record transfer", which opens the stock's dialog started from it.
- Production plans: every batch in stock in each unit it is in, with its target weight, its estimated weight
  now, the day it reaches the target, the feed to get there and its economic FCR (farm/harvest/forecast.py, from the
  feeding protocols' projection), and "Growth plan": the batch's curve and its measured weights (harvest.views).
  "Plan harvest" starts a planned harvest of the share at the target weight, on that day."""
from urllib.parse import urlencode

from django.contrib import messages
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from core import audit
from core.crud import Resource, matching
from core.models import AuditLog
from core.dates import read_day
from core.find import matches
from core.query import chosen as chosen_records, starting
from core.sealing import made_unseen

from ..feeding import read as feeding_read
from ..forms.harvest import FROM_ADDRESS, HandlingPlanItemForm, ProductionPlanForm, planned_kg
from ..handling import check, fasting
from ..harvest import enough, forecast, lists, read as harvest_read, views as harvest_views
from ..models import Batch, HandlingPlanItem, ProductionPlan, Site, StockMovement, Tank
from ..models.harvest import PlanKind, PlanStatus
from ..models.stock import MovementKind
from ..stock import read as stock_read
from ..stock.dates import local_today

RECORD = 'farm.add_stockoperation'
GONE_PAST = _('Planned for more than expected in the unit')


class FromAddress:
    """A new plan starts from the values the link that opened it carries (?kind=harvest&unit=…&batch=…)."""

    @classmethod
    def form(cls, request, *args, **kwargs):
        if not args and 'instance' not in kwargs and 'draft' not in kwargs:
            kwargs['initial'] = starting(cls.form_class, request.GET, cls.from_address)
        return cls.form_class(*args, **kwargs)


class HandlingPlanItemResource(FromAddress, Resource):
    model = HandlingPlanItem
    form_class = HandlingPlanItemForm
    name, plural = _('planned harvest or transport'), _('planned harvests and transports')
    url_prefix = 'operations/harvest-plan'
    search_fields = ['unit__code', 'unit__name', 'batch__code', 'batch__name', 'facility__name', 'vessel', 'notes']
    list_template = 'farm/plan_item_list.html'
    icon = 'calendar'
    page_size = 50
    from_address = FROM_ADDRESS
    # the new look's list (farm/harvest/lists.py) in the classic list's words (farm/plan_item_list.html), under the strip
    # of the Harvest group's pages
    search_placeholder = _('Search by unit, batch, facility or vessel')
    empty_text = _('Harvests and transports planned per unit and batch: the fish and kilos meant, where they go, and the '
                   'fast before them.')
    list_sorts = {'date': ('date', 'time'), 'plan': 'kind', 'unit': 'unit__code',
                  'planned': 'planned_count'}
    list_rows = staticmethod(lists.plan_items)
    list_filters = staticmethod(lists.plan_filters)
    list_above_next = 'farm/_harvest_tabs.html'

    @classmethod
    def search(cls, objects, query):
        """By a batch's name only where the name is for whoever searches: one not shown to them (Batch.called) finds nothing."""
        found, unseen = super().search(objects, query), made_unseen(Batch)
        if not unseen:
            return found
        return found.filter(~Q(batch__in=unseen) | matching(query, *(name for name in cls.search_fields if name != 'batch__name')))

    @classmethod
    def form(cls, request, *args, **kwargs):
        """The form handed who writes it: its day is asked of the seal as them (core-fixes-6a-2 B3)."""
        return super().form(request, *args, editor=request.user, **kwargs)

    @classmethod
    def after_commit(cls, request, item, created):
        """A harvest planned inside a medicine withdrawal, or where none is checked, is saved and said (11-G5), and
        so is a day with more planned than the slaughter facility takes (XCK-12), and kilos that could not be checked against
        what the unit is expected to hold (farm/harvest/enough.py)."""
        if item.unchecked:
            messages.warning(request, item.unchecked)
        if item.kind != PlanKind.HARVEST or not item.is_open:
            return
        load = harvest_read.day_loads([item]).get(item.pk)
        for said in (check.plan_text(item.unit, item.date), load.text() if load is not None else ''):
            if said:
                messages.warning(request, said)

    @classmethod
    def queryset(cls):
        return super().queryset().select_related(
            'unit__production_department__site', 'batch__species', 'facility', 'destination_unit', 'transport',
            'operation')

    @classmethod
    def after_save(cls, request, item, created):
        """A new plan saved although it was asked about has its own critical entry beside the plan's, with the words
        (an edit's are in the edit's own entry, `snapshot`)."""
        if created and item.gone_past:
            with audit.source_language():
                audit.record(request.user, AuditLog.Action.UPDATE, item, {str(GONE_PAST): [None, enough.acknowledged(item)]},
                             severity=AuditLog.Severity.CRITICAL)

    @classmethod
    def snapshot(cls, item):
        """With the words an edit was saved in spite of (HandlingPlanItemForm.expected_ack)."""
        values = super().snapshot(item)
        if item.gone_past and item.version > 1:
            values[str(GONE_PAST)] = enough.acknowledged(item)
        return values

    @classmethod
    def change_severity(cls, before, obj):
        """Critical when the day or the time of a plan of today moves (a NIT of REVIEW-1 of core-fixes-5): the fast the
        handling check of today's harvest or transport counts moves with it; and when it was saved for more than its unit is
        expected to hold."""
        today = local_today(obj.unit)
        if obj.gone_past or (before.date, before.time) != (obj.date, obj.time) and today in (before.date, obj.date):
            return AuditLog.Severity.CRITICAL
        return super().change_severity(before, obj)

    @classmethod
    def filter_list(cls, request, objects):
        """The items the filters choose, each with what the list shows of it (computed, nothing stored)."""
        items = HandlingPlanItem.objects.all()                            # those the person may see (core.sealing)
        choices = {'site': Site.objects.filter(pk__in=items.values('unit__production_department__site')).order_by('name'),
                   'unit': Tank.objects.filter(pk__in=items.values('unit')).order_by('code')}
        chosen = {key: request.GET.get(key, '') for key in ('kind', 'status', 'site', 'unit', 'from', 'to')}
        if chosen['kind'] in PlanKind.values:
            objects = objects.filter(kind=chosen['kind'])
        else:
            chosen['kind'] = ''
        named = chosen_records(chosen, choices, {'site': Site.objects, 'unit': Tank.objects})
        for key, lookup in (('site', 'unit__production_department__site'), ('unit', 'unit')):
            if named[key] is not None:
                objects = objects.filter(**{lookup: named[key]})
        for key, lookup in (('from', 'date__gte'), ('to', 'date__lte')):
            day = read_day(chosen[key], request)
            chosen[key] = day or ''          # a date: the input shows it as the language writes it
            if day:
                objects = objects.filter(**{lookup: day})
        if chosen['status'] in PlanStatus.values:
            objects = [item for item in objects if item.status_on(local_today(item.unit)) == chosen['status']]
        else:
            chosen['status'] = ''
        return PlanRows(request, objects), {
            'kinds': PlanKind.choices, 'statuses': PlanStatus.choices, 'sites': choices['site'],
            'units': choices['unit'], 'chosen': chosen, 'tabs': harvest_views.tabs(request, 'plan'),
            'plan_harvest_url': f'{reverse(cls.url_name("create"))}?kind={PlanKind.HARVEST}',
            'plan_transport_url': f'{reverse(cls.url_name("create"))}?kind={PlanKind.TRANSPORT}',
        }


class PlanRows:
    """The plans of the list as its rows, worked out for the rows asked for only: a page of 50 costs the same whatever the
    list's length (HRP-7; it was some 36 queries for every open plan of the whole list)."""

    def __init__(self, request, items):
        self.request, self.items = request, list(items)

    def __len__(self):
        return len(self.items)

    def sorted_by(self, sorting):
        return PlanRows(self.request, sorting.applied(self.items))

    def __iter__(self):
        return iter(plan_rows(self.request, self.items))

    def __getitem__(self, at):
        return plan_rows(self.request, self.items[at] if isinstance(at, slice) else [self.items[at]])[
            slice(None) if isinstance(at, slice) else 0]


def plan_rows(request, items):
    """The plan items as the list shows them: each one's status, the fast it asks for, the withdrawal on its day (open
    items only), the earliest suitable day of a harvest, whether its facility takes what is planned that
    day, planned against actual, and the link that records it. What they
    read is read once for all of them (the withdrawals once per planned day), each by its own reader."""
    rows = [{'item': item, 'status': item.status_on(local_today(item.unit)), 'fast': None, 'withdrawal': None,
             'earliest': None, 'load': None, 'record_url': ''} for item in items]
    still_open = [row for row in rows if row['item'].is_open]
    fasts = fasting.fasts_of([row['item'] for row in still_open])
    fasting.read_untimed([fast for fast in fasts.values() if fast is not None])
    holding = {}
    for day in {row['item'].date for row in still_open}:
        units = {row['item'].unit_id: row['item'].unit for row in still_open if row['item'].date == day}
        holding[day] = check.holding_of(list(units.values()), day)         # the unit's: of every batch in it (S-02)
    # a transport moves live fish: no suitable date to a slaughter facility
    earliest = check.earliest_of([(row['item'].unit, row['item'].batch) for row in still_open
                                  if row['item'].kind == PlanKind.HARVEST])
    loads = harvest_read.day_loads([row['item'] for row in still_open])
    records = request.user.has_perm(RECORD) and bool(still_open)
    here = {(found['unit_id'], found['batch_id']) for found in stock_read.present(
        'unit_id', 'batch_id', batch_id__in={row['item'].batch_id for row in still_open})} if records else set()
    for row in still_open:
        item = row['item']
        row['fast'] = fasts[item.pk]
        row['withdrawal'] = None if holding[item.date] is None else holding[item.date][item.unit_id]
        row['earliest'] = earliest.get((item.unit_id, item.batch_id)) if item.kind == PlanKind.HARVEST else None
        row['load'] = loads.get(item.pk)
        if (item.unit_id, item.batch_id) in here:
            operation = 'harvest' if item.kind == PlanKind.HARVEST else 'transfer'
            row['record_url'] = (reverse(f'farm:stock_{operation}', args=[item.unit_id]) + '?'
                                 + urlencode({'plan': item.pk, 'next': request.get_full_path()}))
    _add_actuals(rows)
    return rows


def _add_actuals(rows):
    """Planned against actual: the fish and kilos of the operation that fulfils each done item (a harvest's
    weighed round kilos; a transfer's fish and the book kilos that moved)."""
    done = [row for row in rows if row['status'] == PlanStatus.DONE]
    if not done:
        return
    lines = list(StockMovement.objects.filter(
        operation__in=[row['item'].operation_id for row in done],
        kind__in=[MovementKind.HARVEST, MovementKind.TRANSFER_OUT]))
    moved = stock_read.moved_grams({line.batch_id for line in lines})
    for row in done:
        mine = [line for line in lines if line.operation_id == row['item'].operation_id]
        row['actual_count'] = -sum(line.count_delta for line in mine)
        if row['item'].kind == PlanKind.HARVEST:
            row['actual_kg'] = sum(line.measured_weight_kg for line in mine)
        else:
            row['actual_kg'] = sum(moved.get(line.id) or 0 for line in mine) / 1000


class ProductionPlanResource(FromAddress, Resource):
    model = ProductionPlan
    form_class = ProductionPlanForm
    name, plural = _('production plan'), _('production plans')
    url_prefix = 'operations/production-plans'
    list_template = 'farm/production_plan_list.html'
    icon = 'target'
    from_address = ('batch',)
    # the new look's list (farm/harvest/lists.py) in the classic list's words (farm/production_plan_list.html), under the
    # strip of the Harvest group's pages
    search_placeholder = _('Search unit, batch or species')
    empty_text = _('The batches in stock with their target weight for harvest.')
    list_sorts = {'unit': lambda row: row['unit'].code.casefold() if row['share'] is not None else None,
                  'batch': lambda row: (row['share'].batch if row['share'] is not None else row['plan'].batch).code.casefold(),
                  'target': lambda row: row['plan'].target_weight_g if row['plan'] is not None else None,
                  'fed': lambda row: row.get('last_fed')}
    list_rows = staticmethod(lists.production_plans)
    list_filters = staticmethod(lists.production_filters)
    list_above_next = 'farm/_harvest_tabs.html'

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('batch__species')

    @classmethod
    def filtered_out(cls, request, everything):
        """A row is a batch in stock, with a plan or without: a list a filter leaves empty is the filter's, whether a plan is set or not."""
        return any(request.GET.get(key) for key in ('site', 'unit', 'batch'))

    @classmethod
    def filter_list(cls, request, objects):
        """One row per batch in stock in each unit it is in, with its plan (or "Set target"), and the plans of
        batches no longer in stock. Searched by unit, batch or species; filtered by site, unit and batch (each in the
        address, so a filtered view is a link; a value that names nothing is dropped: core.query.named)."""
        plans = {plan.batch_id: plan for plan in objects}
        units = list(Tank.objects.select_related('production_department__site').order_by('code'))
        stock = stock_read.stock_of(units)
        last_fed = feeding_read.last_fed_in(stock)      # all the page shows of the feeding figures: no feeding walk
        sites = sorted({unit.production_department.site for unit in units if unit.pk in stock
                        and unit.production_department.site}, key=lambda site: site.name)
        in_units = [unit for unit in units if unit.pk in stock and stock[unit.pk].counted]
        batches = sorted({share.batch.pk: share.batch for item in stock.values() for share in item.counted}.values(),
                         key=lambda batch: batch.code)
        params = {key: request.GET.get(key, '') for key in ('site', 'unit', 'batch')}
        choices = {'site': sites, 'unit': in_units, 'batch': batches}
        chosen_records(params, choices, {'site': Site.objects, 'unit': Tank.objects, 'batch': Batch.objects})
        chosen_site, chosen_unit, chosen_batch = params.values()
        query = request.GET.get('q', '').strip()
        estimates = forecast.forecasts([(item.unit, share) for item in stock.values() for share in item.counted],
                                       {batch_id: plan.target_weight_g for batch_id, plan in plans.items()})
        shown = []
        for unit_id, unit_stock in stock.items():
            unit = unit_stock.unit
            if chosen_site and str(unit.production_department.site_id) != chosen_site:
                continue
            if chosen_unit and str(unit.pk) != chosen_unit:
                continue
            for share in unit_stock.counted:          # the harvest targets are the production fish's
                batch = share.batch
                if chosen_batch and str(batch.pk) != chosen_batch:
                    continue
                if query and not matches(query, unit.code, unit.name, batch.code, batch.called, batch.species.common_name,
                                          batch.species.local_name):
                    continue
                shown.append((unit, share))
        # The withdrawals in force and the earliest dates of every row in one read each, not one per row.
        withdrawals = check.holding_of(list({unit.pk: unit for unit, _share in shown}.values()))
        earliest = check.earliest_of([(unit, share.batch) for unit, share in shown], holding=withdrawals)
        rows = []
        # the days fed outside the table as said to the reader (REVIEW-2 of core-fixes-4+5, pre-landing M1): one
        # question for the page
        said = forecast.outside_words(request.user, [estimates.get((unit.pk, share.batch.pk)) for unit, share in shown])
        for (unit, share), outside in zip(shown, said):
            row = share_row(request, unit, share, plans.get(share.batch.pk), last_fed.get(unit.pk),
                            None if withdrawals is None else withdrawals[unit.pk], earliest[(unit.pk, share.batch.pk)])
            row['forecast'] = estimates.get((unit.pk, share.batch.pk))
            row['forecast_said'] = lists.forecast_said(row['forecast'], outside) if row['forecast'] is not None else None
            rows.append(_plan_date(row))
        if not chosen_site and not query and not chosen_unit and not chosen_batch:
            in_stock = stock_read.batches_in_stock()
            rows += [{'plan': plan, 'share': None} for batch_id, plan in plans.items() if batch_id not in in_stock]
        return rows, {'sites': choices['site'], 'chosen_site': chosen_site, 'units': choices['unit'], 'chosen_unit': chosen_unit,
                      'batches': choices['batch'], 'chosen_batch': chosen_batch, 'tabs': harvest_views.tabs(request, 'targets')}


def share_row(request, unit, share, plan, fed, withdrawal, earliest):
    """A batch in a unit: its fish and book average, its target, and the links to set it and plan a harvest.
    `fed`: the unit's last feeding (feeding.read.last_fed_in, a LastFed or None); `withdrawal`: the blocks in force
    that hold the unit's fish today (check.in_force: the unit's, of every batch in it, S-02; None: not checked);
    `earliest`: the batch's check.Earliest there (all three read for the page at once)."""
    today = local_today(unit)
    hidden = bool(fed and fed.hidden)               # in a cell the person may not read: said so, without its day
    row = {'unit': unit, 'share': share, 'plan': plan, 'last_fed': fed.record.date if fed and not hidden else None,
           'last_fed_hidden': hidden, 'today': today, 'withdrawal': withdrawal, 'earliest': earliest,
           'expected': share.batch.expected_harvest_date, 'plan_harvest_url': '',
           'growth_url': reverse('farm:production_plan', args=[unit.pk, share.batch.pk]),
           'batch_plan_url': f'{reverse("farm:batch_plan")}?{urlencode({"batch": share.batch.pk})}'}
    if request.user.has_perm('farm.add_handlingplanitem'):
        prefill = {'kind': PlanKind.HARVEST, 'unit': unit.pk, 'batch': share.batch.pk,
                   'planned_count': share.count}
        if plan is not None:
            prefill['planned_kg'] = planned_kg(share.count, plan.target_weight_g)
        if share.batch.expected_harvest_date and share.batch.expected_harvest_date >= today:
            prefill['date'] = share.batch.expected_harvest_date.isoformat()
        row['prefill'] = prefill
        row['plan_harvest_url'] = f'{reverse("farm:handlingplanitem_create")}?{urlencode(prefill)}'
    return row


def _plan_date(row):
    """A planned harvest starts on the day the target is reached, else on the batch's expected harvest, and never before the
    fish may be harvested (`earliest`: their medicine withdrawal, their purge; 11-G5). With an end that is not known no day
    is offered: the plan's form says why (HandlingPlanItemForm)."""
    if not row.get('plan_harvest_url'):
        return row
    prefill, earliest = dict(row['prefill']), row['earliest']
    if row.get('forecast') is not None and row['forecast'].reached:
        prefill['date'] = row['forecast'].day.isoformat()
    if earliest is not None and earliest.decides:
        if earliest.day is None:
            prefill.pop('date', None)
        else:
            prefill['date'] = max(prefill.get('date', ''), earliest.day.isoformat())
    row['prefill'] = prefill
    row['plan_harvest_url'] = f'{reverse("farm:handlingplanitem_create")}?{urlencode(prefill)}'
    return row
