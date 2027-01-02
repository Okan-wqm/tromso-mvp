"""Reading the harvests, computed on read from the stock ledger: nothing about a harvest is stored twice.

- the fish and the round kilos weighed are the harvest line's (`count_delta`, `measured_weight_kg`);
- the book kilos are what the fold took out for that line (farm.stock.read.moved_grams): the fish leave at
  their batch's average in the unit, the last fish take whatever the book holds;
- the difference is weighed − book, in kg and in % of the book: how far the book was from the scale;
- the average weight at harvest is weighed kilos × 1000 ÷ fish;
- the unaccounted loss is the count adjustment a harvest that empties the unit writes, with its book kilos;
- where the fish went is the operation's HarvestRecord; the plan it fulfilled, the plan item that links it.

- fish destroyed or sent to ensilage are no harvest for food (`not_for_food`, THE place it is asked): the list adds
  them up apart, and the reports to the authorities give them as a loss (reports/compute, HRP-3).
- the day and the facility a harvest plan counts at (`placed`, THE place it is asked: the planned-slaughter report and its due
  list, and the tonnes a day of the facility, `day_loads`).

A voided harvest stays in the history (shown when asked for) and counts in no total; its book kilos are
not worked out, since the fold leaves it out."""
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from django.db.models import OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from farm.models import HandlingAcknowledgement, HandlingPlanItem, HarvestRecord, Site, SlaughterFacility, StockMovement
from farm.models.harvest import NOT_FOR_FOOD, OPEN_PLANS, PlanKind, PlanStatus
from farm.models.stock import MovementKind
from farm.stock.dates import shown_date, site_today
from farm.stock.read import lines_of_operation, moved_grams

HUNDRED = Decimal(100)
ZERO = Decimal(0)


def not_for_food(operation_ids):
    """{harvest operation id: its HarvestRecord} of those of `operation_ids` whose fish were destroyed or sent to ensilage.
    A harvest without a record or recorded before it was asked (farm 0065) is for food."""
    return HarvestRecord.all_objects.filter(purpose__in=NOT_FOR_FOOD).in_bulk([pk for pk in operation_ids if pk])


def went_for_food(besides=()):
    """{(facility id, day, site id)}: the days fish were harvested for food at a site and where they went, without the
    harvests `besides` (operation ids). A farm of ten years has thousands of harvests; what is owed for them is a question
    of the day (the due list's notices of slaughter)."""
    site = lines_of_operation(OuterRef('operation')).values('unit__production_department__site')[:1]
    return set(HarvestRecord.objects.exclude(purpose__in=NOT_FOR_FOOD).exclude(operation__in=list(besides))
               .annotate(from_site=Subquery(site)).order_by()
               .values_list('facility', 'operation__date', 'from_site').distinct())


def placed(item):
    """THE facility and day a harvest plan counts at (the due list, the report and `day_loads`): the plan's, on the slaughter day it
    gives or the day the fish are to leave; once its harvest is recorded, where and on the day it was, or the slaughter day
    given when that is later (the fish waited). No facility (None) for fish destroyed or sent to ensilage that went to none:
    such a plan counts at no facility."""
    if not item.done:
        return item.facility, item.slaughter_on or item.date
    record = getattr(item.operation, 'harvest_record', None)
    return (record.facility if record is not None else item.facility,
            max(item.operation.date, item.slaughter_on or item.operation.date))


@dataclass(frozen=True)
class DayLoad:
    """The harvests planned to be slaughtered at one facility on one day, against the tonnes a day it takes (XCK-12)."""
    facility: SlaughterFacility
    day: date
    kg: Decimal = ZERO
    without_kilos: int = 0

    @property
    def over(self):
        return self.kg > self.facility.capacity_tonnes_per_day * 1000

    def text(self):
        """What a plan of the day is told: more is planned than the facility takes, or, below it, that plans without kilos
        keep it from being known; '' when it takes them all."""
        params = {'facility': self.facility.name, 'date': shown_date(self.day), 'count': self.without_kilos,
                  'planned': tonnes_figure(self.kg / 1000), 'most': tonnes_figure(self.facility.capacity_tonnes_per_day)}
        if not self.over:
            return '' if not self.without_kilos else ngettext(
                '%(count)d harvest planned at %(facility)s on %(date)s has no kilos: whether the day is within its %(most)s t is '
                'not known.', '%(count)d harvests planned at %(facility)s on %(date)s have no kilos: whether the day is within '
                'its %(most)s t is not known.', self.without_kilos) % params
        said = [_('%(date)s: %(planned)s t planned at %(facility)s, which takes %(most)s t a day: move a harvest to another '
                  'day, or agree it with the slaughterhouse.') % params]
        if self.without_kilos:
            said.append(ngettext('%(count)d harvest without kilos is not counted.',
                                 '%(count)d harvests without kilos are not counted.', self.without_kilos) % params)
        return ' '.join(said)


def tonnes_figure(value):
    """A figure in tonnes with the decimals it has: 40, 12.5."""
    return formats.number_format(format(value.normalize(), 'f'))


def day_loads(items):
    """{plan item id: the DayLoad of the day and the facility it counts at} of those of `items` that are open harvest plans to a
    facility with a tonnes a day. The other plans of the day are the ones the reader may see (core.sealing): a sealed trial's
    harvest is not told by its kilos. A plan is warned of it, never refused: the facility decides what it takes."""
    asked = {item.pk: placed(item) for item in items if item.kind == PlanKind.HARVEST and item.is_open
             and item.facility.capacity_tonnes_per_day is not None}
    if not asked:
        return {}
    facilities, days = {facility.pk for facility, _day in asked.values()}, {day for _facility, day in asked.values()}
    loads = {(facility.pk, day): DayLoad(facility, day) for facility, day in asked.values()}
    for item in HandlingPlanItem.objects.filter(
            Q(date__in=days) | Q(slaughter_on__in=days) | Q(operation__date__in=days),
            Q(facility__in=facilities) | Q(operation__harvest_record__facility__in=facilities),
            kind=PlanKind.HARVEST, cancelled_reason='').select_related('facility', 'operation__harvest_record__facility'):
        facility, day = placed(item)
        load = loads.get((facility.pk, day)) if facility is not None else None
        if load is not None:
            loads[facility.pk, day] = replace(load, kg=load.kg + (item.planned_kg or 0),
                                              without_kilos=load.without_kilos + (item.planned_kg is None))
    return {pk: loads[facility.pk, day] for pk, (facility, day) in asked.items()}


@dataclass(frozen=True)
class OverduePlans:
    """The plans whose day passed with neither a harvest or transport recorded nor the plan cancelled: the first of them,
    how many there are, and where they all are."""
    first: tuple                   # HandlingPlanItem with its unit and batch, oldest first
    count: int

    @property
    def url(self):
        return f"{reverse('farm:handlingplanitem_list')}?status={PlanStatus.OVERDUE}"


def overdue_plans(most=5):
    """The OverduePlans the person looking may see, at most `most` of them read: a day has passed on the clock of the unit's
    own site (HandlingPlanItem.status_on). Three statements whatever the farm's age; two while no more than `most` wait."""
    here, passed = 'unit__production_department__site', {}
    for site in Site.all_objects.all():
        passed.setdefault(site_today(site), []).append(site.pk)
    over = Q(**{f'{here}__isnull': True, 'date__lt': site_today(None)})
    for today, sites in passed.items():
        over |= Q(**{f'{here}__in': sites, 'date__lt': today})
    plans = HandlingPlanItem.objects.filter(OPEN_PLANS, over)
    first = tuple(plans.select_related('unit', 'batch').order_by('date', 'created_at')[:most])
    return OverduePlans(first, len(first) if len(first) < most else plans.count())


@dataclass(frozen=True)
class Book:
    """The kilos the book took out for a line, and, for a harvest, the kilos weighed beside them."""
    kg: Decimal
    weighed_kg: Decimal = None

    @property
    def difference_kg(self):
        return None if self.weighed_kg is None else self.weighed_kg - self.kg

    @property
    def difference_pct(self):
        return HUNDRED * self.difference_kg / self.kg if self.weighed_kg is not None and self.kg else None


def add_book(lines, moved=None):
    """Sets `book` (Book) on the harvest and count-adjustment lines of live operations among `lines`
    (StockMovement, with their operation): one fold for their batches, or `moved` ({line id: grams}) when the caller
    folded them already."""
    lines = [line for line in lines if line.kind in (MovementKind.HARVEST, MovementKind.ADJUSTMENT)
             and not line.operation.is_deleted]
    if not lines:
        return
    if moved is None:
        moved = moved_grams({line.batch_id for line in lines})
    for line in lines:
        grams = moved.get(line.id)
        line.book = None if grams is None else Book(grams / 1000, line.measured_weight_kg)


@dataclass
class Harvest:
    """One harvest operation as the list shows it."""
    line: StockMovement                  # the harvest line, with its operation, unit and batch
    record: HarvestRecord = None         # where the fish went (missing on harvests recorded before it existed)
    loss: StockMovement = None           # the unaccounted loss of a harvest that emptied the unit
    plan: HandlingPlanItem = None
    acknowledged: list = field(default_factory=list)
    past: list = field(default_factory=list)      # what they were, each a sentence with the values shown then (XCK-7)
    case: object = None                  # its withdrawal case, when it turned out to be inside one (farm.health.cases)

    @property
    def operation(self):
        return self.line.operation

    @property
    def unit(self):
        return self.line.unit

    @property
    def site(self):
        return self.line.unit.production_department.site

    @property
    def batch(self):
        return self.line.batch

    @property
    def for_food(self):
        return self.record is None or self.record.purpose not in NOT_FOR_FOOD

    @property
    def fish(self):
        return -self.line.count_delta

    @property
    def weighed_kg(self):
        return self.line.measured_weight_kg

    @property
    def avg_weight_g(self):
        return self.weighed_kg * 1000 / self.fish

    @property
    def book(self):
        return getattr(self.line, 'book', None)

    @property
    def loss_book(self):
        return getattr(self.loss, 'book', None) if self.loss is not None else None


def with_related(lines):
    """The harvest lines (a StockMovement queryset) with what a row shows of each, joined."""
    return lines.select_related('operation__created_by', 'operation__deleted_by', 'unit__production_department__site',
                                'batch__species')


def harvests(lines, moved=None):
    """The Harvest of every harvest line in `lines` (`with_related` lines: a page of them), with its record, unaccounted
    loss, plan and acknowledgements, and the book kilos of the live ones (`moved`: the fold's grams when the caller has
    them, see `summary`)."""
    lines = list(lines)
    operations = [line.operation_id for line in lines]
    records = HarvestRecord.all_objects.select_related('facility', 'transport').in_bulk(operations)
    losses = {line.operation_id: line for line in StockMovement.objects.filter(
        operation_id__in=operations, kind=MovementKind.ADJUSTMENT).select_related('operation')}
    plans = {item.operation_id: item for item in HandlingPlanItem.all_objects.filter(
        operation_id__in=operations, is_deleted=False)}
    acknowledged = {}
    of_line = {line.operation_id: line for line in lines}
    for row in HandlingAcknowledgement.objects.filter(operation_id__in=operations):
        row.operation = of_line[row.operation_id].operation
        acknowledged.setdefault(row.operation_id, []).append(row)
    from farm.handling import passed        # its words name feedings, and the feeding's reader imports this module
    from farm.health import cases
    inside = cases.of(operations)
    past = passed.facts_by([row for rows in acknowledged.values() for row in rows], 'operation_id',
                           {pk: line.unit for pk, line in of_line.items()})
    add_book([*lines, *losses.values()], moved)
    return [Harvest(line, records.get(line.operation_id), losses.get(line.operation_id),
                    plans.get(line.operation_id), acknowledged.get(line.operation_id, []),
                    past.get(line.operation_id, []), inside.get(line.operation_id)) for line in lines]


@dataclass
class Total:
    """The live harvests of one batch or one site added up: those for food, or (`for_food` False) those whose fish were
    destroyed or sent to ensilage, never the two together."""
    label: str
    for_food: bool = True
    fish: int = 0
    weighed_kg: Decimal = ZERO
    book_kg: Decimal = ZERO
    harvests: int = 0

    @property
    def difference_kg(self):
        return self.weighed_kg - self.book_kg

    @property
    def difference_pct(self):
        return HUNDRED * self.difference_kg / self.book_kg if self.book_kg else None

    @property
    def avg_weight_g(self):
        return self.weighed_kg * 1000 / self.fish if self.fish else None

    def add(self, harvest):
        self.fish += harvest.fish
        self.weighed_kg += harvest.weighed_kg
        self.book_kg += harvest.book.kg
        self.harvests += 1


def summary(lines):
    """(the live harvests the filters choose, each a Harvest with its book kilos only, for the counts and the totals;
    the fold's grams, {line id: grams}, to give the page's rows too) in one fold of their batches: what the totals need
    of every harvest, never their plans and acknowledgements, which only the page's rows read (the data-layering audit,
    L-12), and of their records only those that say the fish were not for food."""
    live = list(lines.filter(operation__is_deleted=False).select_related(
        'operation', 'unit__production_department__site', 'batch'))
    moved = moved_grams({line.batch_id for line in live}) if live else {}
    add_book(live, moved)
    records = not_for_food(line.operation_id for line in live)
    return [Harvest(line, records.get(line.operation_id)) for line in live], moved


def totals(rows, key, label):
    """[Total] of the live rows grouped by `key(row)`, each named `label(row)`, in the order first met; of one key the
    fish for food and the fish that were not are two totals."""
    found = {}
    for row in rows:
        if row.operation.is_deleted or row.book is None:
            continue
        found.setdefault((key(row), row.for_food), Total(label(row), row.for_food)).add(row)
    return list(found.values())
