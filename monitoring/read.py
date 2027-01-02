"""The monitoring cards: one live card per tank, pond or cage, composed from what the other modules derive. THE read
model of the app; nothing else reads the database for a card, and no figure is worked out here: every number on a card
comes from the read that owns it (README, Monitoring).

    sections_for(user) -> frozenset                  what a person may read (the one place that spells a permission)
    Params.from_query(query)                         the page's address: filters, occupancy, mode, the units chosen
    units_for(params, board=None) -> [Tank]          the cheap filters, one query, the farm's one order
    cards(units, user, choice, ...) -> [Card]        each unit's template (monitoring/cards/resolve.py), then ONE bulk
                                                     call per source some card needs, for all the units
    needs(resolved) -> {source: unit ids}            what the templates' widgets show, and the roll-up's fixed set
    state_of(card) -> State                          the one roll-up of a card, a ladder
    attention(cards) -> [Card]                       the cards that need a look first, worst first
    band(cards) -> Band                              what stands above the cards: the tally per state and a chip per
                                                     thing that needs a look, capped
    change_token(user, query, ...) -> str            what changed since the screen last looked, without reading it

The sources, each read once for every card and only for a person who may read it:
- the fish: `stock_of` (farm/stock/read.py), then the occupancy filter, so the heavy reads cover the kept units;
- the feeding: `feeding.read.figures(details, ration=True)`, one walk of the projected weight for every card (today's
  ration of every unit) and one of the feed of their stays (the week of the cards whose feeding widget shows it), and
  `meal_lines` for why a unit has no ration and its drift;
- the water: `water.read.points_water`, one `latest()` (the middle point, and every active point of a card whose
  widgets show another point);
- the medicine withdrawal: the registry's one bulk answer (`farm.handling.check.in_force_now`), with the stock right, as on
  Production units;
- the health (open events for the state; treatments and the latest sea-lice count of a card with a health widget), the
  tasks (a card with a tasks widget) and the placement chips (a card with an experiments widget);
- the pH window's scale per water type (`ph_scales`: the farm's reference data, one query for a wall whose cards
  draw the window).

SOURCES is the one table of them: each with the right that reads it and whether the card can be drawn without it. The
roll-up's set (the fish, the feeding, the middle point's water, the open events) is read for every card whatever its
template, so the state never depends on the template; a source no widget of any shown card needs runs no query. An
optional source that fails (its own savepoint) leaves the cards, its widgets say "no data" and the frame names it ("Could
not be read: Tasks"); a required one that fails raises Unavailable (the fragment answers 503 and the screen keeps its last
picture, saying it is not updated). Either is logged with its name and its trace, at most once a minute per source.
A section the person may not read is not read at all (no query), and the card says so; the state then says what it
is from. Nothing here writes, and a poll writes nothing."""
import hashlib
import logging
from dataclasses import dataclass
from functools import cached_property
from urllib.parse import urlencode
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone, translation
from django.utils.timesince import timesince
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import audit, sealing
from core.find import matches
from core.text import lower as text_lower
from farm.feeding import read as feeding_read, services as feeding_services
from farm.handling.withdrawal import harvest_from
from farm.handling import check
from farm.health import read as health_read, services as health_services
from farm.models import Tank
from farm.stock import read as stock_read, services as stock_services
from farm.stock.dates import local_today
from farm.templatetags.water import value_past, water_value
from farm.water import (
    calculation as water_calculation, chemistry, deffeyes, messages as water_messages, parameters, read as water_read,
    services as water_services,
)
from farm.water.evaluate import RANK as WATER_RANK, Status
from tasks import read as tasks_read, services as tasks_services

from .cards import catalogue, render, resolve

logger = logging.getLogger(__name__)

STOCK, FEEDING, WATER, TREATMENTS, EVENTS, LICE, TASKS, CHIPS, CHART = (
    'stock', 'feeding', 'water', 'treatments', 'events', 'lice', 'tasks', 'chips', 'chart')


@dataclass(frozen=True)
class Source:
    name: str
    permission: str        # the right that reads it, from the module that owns the records ('' : the provider decides)
    required: bool         # the roll-up needs it: a card is not drawn without it
    label: str = ''        # how a card's frame names it when it could not be read
    of: str = ''           # worked out from another source's answer: read only for a person who may read that one


SOURCES = (
    Source(STOCK, stock_services.VIEW, True, gettext_lazy('Fish')),
    Source(FEEDING, feeding_services.VIEW, True, gettext_lazy('Feeding')),
    Source(WATER, water_services.VIEW, True, gettext_lazy('Water')),
    Source(TREATMENTS, health_services.TREATMENTS['view'], False, gettext_lazy('Treatments')),
    Source(EVENTS, health_services.EVENTS['view'], True, gettext_lazy('Health events')),
    Source(LICE, health_services.COUNTS['view'], False, gettext_lazy('Sea-lice counts')),
    Source(TASKS, tasks_services.VIEW, False, gettext_lazy('Tasks')),
    Source(CHIPS, '', False, gettext_lazy('Experiments')),
    Source(CHART, '', False, gettext_lazy('Deffeyes chart'), of=WATER),
)
BY_NAME = {source.name: source for source in SOURCES}
LABELS = {source.name: source.label for source in SOURCES}
# The sections of a card a right reads.
SECTIONS = tuple(source.name for source in SOURCES if source.permission)
# Read for every card whatever its template: what the state is worked out from.
ROLL_UP = (STOCK, FEEDING, WATER, EVENTS)
# Beyond the sources: the cards that need every active point's water, and the feeding week.
POINTS, WEEK = 'points', 'week'
# When each source last failed and was logged ({name: time}): at most once a minute each, so a wall that asks every
# 15 seconds does not fill the log.
FAILED_AT = {}
FAIL_LOG_SECONDS = 60


class Unavailable(Exception):
    """A source the roll-up needs could not be read: no card can be drawn honestly."""
# What a card names as hidden: the health records are one block of the card.
HEALTH = 'health'
SMALL, BIG, SIMPLE, DETAILED = 'small', 'big', 'simple', 'detailed'
MODES = (SMALL, BIG, SIMPLE, DETAILED)
# The view a screen's charts are drawn in when the address says so: full scale (the default is the close view).
CHART_FULL = 'full'
STOCKED, EMPTY, ALL = 'stocked', 'empty', 'all'
OCCUPANCIES = (STOCKED, EMPTY, ALL)
KINDS = tuple(Tank.Kind.values)
CRITICAL, WARNING, BLIND, UNJUDGED, NOTE, OK, EMPTY_STATE = (
    'critical', 'warning', 'blind', 'unjudged', 'note', 'ok', 'empty')
# The roll-up in the order a wall reads it, worst first, with the one word each state is said with (the card, the
# strip, the announcer's words and the designer's "show as" all read it here).
STATES = ((CRITICAL, gettext_lazy('Critical')), (WARNING, gettext_lazy('Warning')),
          (BLIND, gettext_lazy('No recent data')), (UNJUDGED, gettext_lazy('Not all judged')), (NOTE, gettext_lazy('Note')),
          (OK, gettext_lazy('OK')), (EMPTY_STATE, gettext_lazy('Empty')))
RANK = {key: rank for rank, (key, _word) in enumerate(STATES)}
WORDS = dict(STATES)
# A change token is for this long the same whatever happens to the clock-driven figures.
TOKEN_BUCKET = 60


# ---- what a person may read ---------------------------------------------------------------------------------
def sections_for(user):
    """The sections of the card the person may read (STOCK ... TASKS): the one definition. The page, the fragment, the
    token and the tests call it; nothing else spells a permission."""
    return frozenset(source.name for source in SOURCES if source.permission and user.has_perm(source.permission))


# ---- the address -----------------------------------------------------------------------------------------------
def _uuid(value):
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        return ''


@dataclass(frozen=True)
class Params:
    """What a page's address chooses: filters, occupancy (stocked by default), the all-cards mode, the cards that
    differ from it (`flip`), the units picked by hand, the board, the charts' view and the unit gone into (`focus`: its
    Big card in the pane beside the cards). A value that names nothing is dropped, so a stale link shows what it can."""
    site: str = ''
    department: str = ''
    system: str = ''
    kind: str = ''
    occupancy: str = STOCKED
    q: str = ''
    units: tuple = ()
    mode: str = ''
    flip: frozenset = frozenset()
    board: str = ''
    wall: bool = False
    chart: str = ''                     # '' (the close view) or 'full': the view of every chart of the screen
    zoom: frozenset = frozenset()       # the units whose chart is drawn in the OTHER view
    focus: str = ''                     # the unit whose Big card stands in the pane beside the cards ("" : none)

    @classmethod
    def from_query(cls, query):
        """From a QueryDict (or any mapping with `get` and `getlist`)."""
        return cls(
            site=_uuid(query.get('site', '')), department=_uuid(query.get('department', '')),
            system=_uuid(query.get('system', '')), kind=query.get('kind', '') if query.get('kind', '') in KINDS else '',
            occupancy=query.get('occupancy', '') if query.get('occupancy', '') in OCCUPANCIES else STOCKED,
            q=query.get('q', '').strip()[:100],
            units=tuple(sorted({_uuid(item) for value in query.getlist('units') for item in value.split(',')} - {''})),
            mode=query.get('mode', '') if query.get('mode', '') in MODES else '',
            flip=frozenset(_uuid(item) for item in query.get('flip', '').split(',') if _uuid(item)),
            board=_uuid(query.get('board', '')), wall=query.get('wall', '') == '1',
            chart=CHART_FULL if query.get('chart', '') == CHART_FULL else '',
            zoom=frozenset(_uuid(item) for item in query.get('zoom', '').split(',') if _uuid(item)),
            focus=_uuid(query.get('focus', '')))

    def canonical(self, **changes):
        """The address's query, one spelling for one state (sorted, defaults left out): what the change token and the
        fragment's address are built on. `changes` replace fields first."""
        merged = {**self.__dict__, **changes}
        pairs = []
        for name in ('board', 'chart', 'department', 'focus', 'kind', 'mode', 'q', 'site', 'system'):
            if merged[name]:
                pairs.append((name, merged[name]))
        if merged['wall']:
            pairs.append(('wall', '1'))
        if merged['occupancy'] != STOCKED:
            pairs.append(('occupancy', merged['occupancy']))
        if merged['units']:
            pairs.append(('units', ','.join(sorted(merged['units']))))
        if merged['flip']:
            pairs.append(('flip', ','.join(sorted(merged['flip']))))
        if merged['zoom']:
            pairs.append(('zoom', ','.join(sorted(merged['zoom']))))
        return urlencode(sorted(pairs))


def units_for(params, board=None):
    """The units a page shows before occupancy: the cheap filters (site, department, system, kind, the units picked
    by hand or the board's, a text in the code or name), in the farm's one order (site, department, code). One query.
    A board named in the address that has no cards, or no longer exists (deleted while a wall shows it), shows no unit.
    Occupancy needs the stock, which `cards` reads."""
    if params.board and (board is None or not board.rows.all()):
        return []                                               # a board with no cards, or one that is gone, shows none
    found = Tank.objects.select_related('production_department__site', 'system')
    if params.site:
        found = found.filter(production_department__site_id=params.site)
    if params.department:
        found = found.filter(production_department_id=params.department)
    if params.system:
        found = found.filter(system_id=params.system)
    if params.kind:
        found = found.filter(kind=params.kind)
    chosen = set(params.units)
    if board is not None:
        chosen |= {str(row.unit_id) for row in board.rows.all()}
    if chosen:
        found = found.filter(pk__in=chosen)
    units = [unit for unit in found
             if not params.q or matches(params.q, unit.code, unit.name)]
    units.sort(key=lambda unit: (unit.production_department.site.name if unit.production_department.site else '',
                                 unit.production_department.name, unit.code))
    return units


# ---- a card ---------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class State:
    """A card's roll-up: its rung of the ladder, why (each reason the owning read's own words), and which sections it
    was worked out from (a person who may not read the water sees a state from the stock and the feeding alone)."""
    key: str
    reasons: tuple = ()
    basis: tuple = ()
    stale: tuple = ()      # the reasons that are missing or old data: a blind card's, an old critical or warning value
    notes: int = 0         # how many of `reasons`, at their end, are data-quality notes, never alerts (REVIEW-FINAL F7)

    @property
    def word(self):
        return WORDS[self.key]


@dataclass(frozen=True)
class Card:
    unit: object
    template: object                    # resolve.Resolved: the template it is drawn with, and why
    today: object                       # the unit's own farm-local day
    stock: object = None                # farm.stock.read.UnitStock, None when the unit holds no fish
    day: object = None                  # feeding.projection.UnitDay of today
    feeding: object = None              # feeding.read.UnitFeeding
    lines: tuple = ()                   # feeding.read.meal_lines of the day: why no ration, the drift
    drift: str = ''                     # '', 'soon' or 'now': the worst of its batches' estimates
    water: tuple = ()                   # water.read.PointWater of its points, the middle one first
    withdrawal: tuple = ()              # the medicine withdrawal blocks in force
    treatments: tuple = ()
    events: tuple = ()
    lice: object = None
    chips: tuple = ()                   # where the unit stands in work the farm does not own (farm.placements)
    tasks: object = None                # tasks.read.UnitTasks
    tasks_unplanned: int = 0            # recurring tasks the task job has not planned up to today (tasks.read.unplanned)
    hidden: tuple = ()                  # what the person may not read: FEEDING, WATER, HEALTH, TASKS
    sections: frozenset = frozenset()
    failed: frozenset = frozenset()     # the optional sources that failed: their widgets say "no data"
    chart: object = None                # water.calculation.UnitChart or Refusal of its middle point (a card that shows it)
    chart_view: str = deffeyes.CLOSE    # the view its chart's picture is drawn in (deffeyes.CLOSE, deffeyes.FULL)
    chart_extent: tuple = ()            # what the FULL view's box must hold: one box per screen and water type
    ph_scale: tuple = ()                # (low, high): the pH window's scale for its water type, () when none is set
    now: object = None
    clock: tuple = ()                   # data-quality notes: a device of its water whose clock is off (clock_notes)
    # a unit whose fish data the person may not read today (farm.stock.read.withheld): on the wall with its water, never
    # "empty", without fish figures (sealing-hotfix REVIEW-1 M-2)
    sealed: bool = False

    @cached_property
    def widgets(self):
        """The widgets its template draws, in reading order (monitoring/cards/render.py)."""
        return render.build(self)

    @property
    def middle_water(self):
        """The PointWater of its middle point, or None."""
        return _middle(self)

    @cached_property
    def state(self):
        return state_of(self)

    @cached_property
    def can(self):
        """{section: whether the person may read it}, for a template."""
        return {section: section in self.sections for section in SECTIONS}

    @property
    def failed_text(self):
        """The sources that could not be read, as the frame names them, in the order of SOURCES."""
        return ', '.join(str(source.label) for source in SOURCES if source.name in self.failed)

    @property
    def days_stocked(self):
        return self.stock.days(self.today) if self.stock else None

    @property
    def losses(self):
        return self.stock.losses


def weigh(lines):
    """The worst drift of a unit's batches ('now' over 'soon'), from its meal lines (`lines_of`)."""
    found = {line['drift'] for line in lines}
    return 'now' if 'now' in found else 'soon' if 'soon' in found else ''


def lines_of(own, figures, today):
    """The meal lines of a stocked unit's day (feeding.read.meal_lines: why it has no ration, each batch's drift) from its
    stock (stock_of) and its feeding figures (feeding.read.figures with `ration`); () with no fish or no day. What a
    card shows and the strip's weigh-now (alarms.read) are read from."""
    day = figures.ration if figures else None
    return tuple(feeding_read.meal_lines(day, {share.batch.pk: share.batch for share in own.shares}, today)
                 if own and day else ())


def _log_failure(name, message):
    """Logs the error being handled, with its trace, naming the source: at most once a minute per source."""
    now = timezone.now()
    last = FAILED_AT.get(name)
    if last is None or (now - last).total_seconds() >= FAIL_LOG_SECONDS:
        FAILED_AT[name] = now
        logger.exception(message, name)


def _required(name, loader, *args):
    """A source the roll-up needs: its answer, or Unavailable when it raises, logged with its name and cause (the screens
    keep their last picture and say they are not updated; the log says why). No savepoint: a screen reads nothing after
    it; the unit drawer's alerts (card_reasons) answer None and the drawer reads its other sections, which the project
    allows as it runs without ATOMIC_REQUESTS (core/atomic.py)."""
    try:
        return loader(*args)
    except Exception as error:
        _log_failure(name, 'The %s source the monitoring cards\' state needs failed; the screens keep their last '
                           'picture (503).')
        raise Unavailable(name) from error


def _optional(name, loader, *args):
    """An optional source read in its own savepoint: its answer, or {} and the name among the failed when it raises
    (logged, and said on the card's frame). A chip, a task count or a treatment list is never a reason a card cannot be
    shown."""
    try:
        with transaction.atomic():
            return loader(*args), False
    except Exception:                                           # fail open, and say so
        _log_failure(name, 'The %s source of the monitoring cards failed; its widgets say "no data" and the frame '
                           'names it.')
        return {}, True


def _placements(units, user):
    """{unit id: [Placement]} from the farm's placement registry (a trial's replicate), one call for all the units; none
    when the registry is not there."""
    try:
        from farm import placements
    except ImportError:
        return {}
    return placements.of(units, user)


def needs(resolved):
    """{source: unit ids} for {unit id: Resolved}: the sources of every widget of each unit's layout (the unit's chart
    too for a value widget bound to a value the chart works out), the roll-up's set for every unit, and POINTS (every
    active point's water) and WEEK (the feeding week) for the cards that show them."""
    found = {source.name: set() for source in SOURCES}
    found[POINTS], found[WEEK] = set(), set()
    for unit_id, chosen in resolved.items():
        for name in ROLL_UP:
            found[name].add(unit_id)
        for widget in chosen.layout['widgets']:
            for name in catalogue.WIDGETS[widget['type']].sources:
                found[name].add(unit_id)
            if widget.get('bind', {}).get('parameter') in catalogue.CALCULATED:
                found[CHART].add(unit_id)               # a value the unit's chart works out
            opts = widget.get('opts', {})
            if (widget['type'] == 'water_table' and opts.get('points') == 'all') or widget['type'] == 'points' or \
                    widget.get('bind', {}).get('point', water_read.MIDDLE) != water_read.MIDDLE:
                found[POINTS].add(unit_id)
            if widget['type'] == 'feeding' and opts.get('week'):
                found[WEEK].add(unit_id)
    return found


def _species(own):
    return own.shares[0].batch.species_id if own is not None and own.shares else None


def cards(units, user, choice, occupancy=STOCKED, now=None):
    """[Card] of the units after the occupancy filter, each with its template (resolve.templates_for, two queries). ONE
    bulk call per source some card needs, for all the units; none for a source the person may not read. Raises
    Unavailable when a source of the roll-up fails."""
    now = now or timezone.now()
    sections = sections_for(user)
    units = list(units)
    stock = _required(STOCK, stock_read.stock_of, units) if STOCK in sections else {}
    # A unit whose fish data the person may not read is kept with the stocked ones, without its fish (REVIEW-1 M-2).
    sealed = stock_read.withheld(units) if STOCK in sections else frozenset()
    kept = [unit for unit in units
            if occupancy == ALL or (unit.pk in stock or unit.pk in sealed) == (occupancy == STOCKED)]
    stocked = [unit for unit in kept if unit.pk in stock]
    resolved = _required('templates', resolve.templates_for, kept,
                         {unit.pk: _species(stock[unit.pk]) for unit in stocked}, choice)
    need = needs(resolved)
    feeding = (_required(FEEDING, lambda: feeding_read.figures(
        {unit.pk: stock[unit.pk] for unit in stocked}, details=[unit for unit in stocked if unit.pk in need[WEEK]],
        ration=True)) if FEEDING in sections and stocked else {})
    if stocked:
        # density and capacity, and the Over state, at the estimate now (REVIEW-06-08 M2), for everyone who may see the
        # stock (H1 of REVIEW-1 of core-fixes-5): the one reader, computed as the system, from the feeding's own walk
        # when the person reads every row the system does; nothing of the feed behind it is shown without its right
        _required(STOCK, feeding_read.with_estimates, {unit.pk: stock[unit.pk] for unit in stocked},
                  {pk: found.ration for pk, found in feeding.items()} if feeding else None, None, user)
    water = (_required(WATER, lambda: water_read.points_water(
        kept, now, middle_only=[unit.pk for unit in kept if unit.pk not in need[POINTS]]))
        if WATER in sections and kept else {})
    withdrawals = _required('withdrawal', check.in_force_now, stocked) if STOCK in sections and stocked else {}
    watched = [unit for unit in kept if unit.pk in stock or unit.pk in sealed]
    clocks = _clocks({unit.pk: water.get(unit.pk, ()) for unit in watched}, now) if water and watched else {}
    events = _required(EVENTS, health_read.open_events, kept) if EVENTS in sections and kept else {}
    failed = set()

    def optional(name, loader, *args):
        wanted = [unit for unit in kept if unit.pk in need[name]]
        if not wanted or (name in SECTIONS and name not in sections) or (
                BY_NAME[name].of and BY_NAME[name].of not in sections):
            return {}
        found, broke = _optional(name, loader, *args, wanted)
        if broke:
            failed.add(name)
        return found

    treatments = optional(TREATMENTS, health_read.recent_treatments)
    counts = optional(LICE, lambda wanted: health_read.latest_counts([unit.pk for unit in wanted]))
    tasks = optional(TASKS, lambda wanted: tasks_read.per_unit([unit.pk for unit in wanted], now))
    # The task job behind: the task counts miss today's tasks of these recurring tasks, said beside them as the pages say
    # it (the landing review, m-3). Read once for the wall, only when a card shows tasks.
    behind = optional(TASKS, lambda wanted: {'count': len(tasks_read.unplanned())}).get('count', 0)
    chips = optional(CHIPS, lambda wanted: _placements(wanted, user))
    # From the water just read: no value is read again, and the fish's limits once for all the cards that show it.
    charts = optional(CHART, lambda wanted: water_calculation.charts_of(wanted, water, now))
    extents = chart_extents(kept, charts)
    scales = ph_scales(resolved, choice.scales) if WATER in sections else {}
    hidden = tuple(key for key, shown in ((FEEDING, FEEDING in sections), (WATER, WATER in sections),
                                          (HEALTH, bool(sections & {TREATMENTS, EVENTS, LICE})),
                                          (TASKS, TASKS in sections)) if not shown)
    found = []
    for unit in kept:
        today = local_today(unit)
        own = stock.get(unit.pk)
        figures = feeding.get(unit.pk)
        day = figures.ration if figures else None
        lines = lines_of(own, figures, today)
        found.append(Card(
            unit=unit, template=resolved[unit.pk], today=today, stock=own, day=day, feeding=figures,
            lines=lines, drift=weigh(lines), water=tuple(water.get(unit.pk, ())),
            withdrawal=tuple(withdrawals.get(unit.pk, ())), treatments=tuple(treatments.get(unit.pk, ())),
            events=tuple(events.get(unit.pk, ())), lice=counts.get(unit.pk), tasks=tasks.get(unit.pk),
            tasks_unplanned=behind,
            chips=tuple(chips.get(unit.pk, ())), failed=frozenset(failed), chart=charts.get(unit.pk),
            chart_view=(deffeyes.FULL if (choice.chart == CHART_FULL) != (str(unit.pk) in choice.zoom)
                        else deffeyes.CLOSE),
            chart_extent=extents.get(unit.water_type, ()), ph_scale=scales.get(unit.water_type, ()),
            hidden=hidden, sections=sections, now=now, clock=tuple(clocks.get(unit.pk, ())), sealed=unit.pk in sealed))
    return found


def ph_scales(resolved, fill=False):
    """{water type: (low, high)}: the scale of the pH window for each water type, the farm's reference data
    (monitoring.PhWindowScale, owner decision 15), in ONE query for the whole wall and none when no card of it draws
    the window: a template with the window, or with `fill` (resolve.Choice.scales) a full-height card, which the new
    look's desk draws with the window under its chart (monitoring/_card_big.html). In a savepoint, as an optional
    source: rows that cannot be read leave the cards, and each window says it has no scale rather than draw on a number
    of the code's."""
    if not any(widget['type'] == 'ph_window' or (fill and chosen.fill)
               for chosen in resolved.values() for widget in chosen.layout['widgets']):
        return {}
    from .models import PhWindowScale
    found, _broke = _optional('ph_scale', lambda: {
        water: (float(low), float(high))
        for water, low, high in PhWindowScale.objects.values_list('water_type', 'ph_low', 'ph_high')})
    return found


def chart_extents(units, charts):
    """{water type: ((DIC, alkalinity),)}: for each water type of the screen's units, the one point every chart's box
    must hold so that the charts of that water share ONE box at full scale (deffeyes.card_figure `extent`): the
    largest DIC and the largest alkalinity (a water's own or its band's upper end) among the charts that could be
    worked out. Fresh and sea water keep a box each: their waters are far apart, and a shared box would shrink both."""
    found = {}
    for unit in units:
        chart = charts.get(unit.pk)
        if not isinstance(chart, water_calculation.UnitChart):
            continue
        analysis = chart.calculation.analysis
        top = analysis.limits.alkalinity_high_mg_l
        alkalinity = max(analysis.alkalinity_meq, top / chemistry.MG_CACO3_PER_MEQ if top is not None else 0.0)
        dic, high = found.get(unit.water_type, (0.0, 0.0))
        found[unit.water_type] = (max(dic, analysis.dic), max(high, alkalinity))
    return {water_type: (point,) for water_type, point in found.items()}


def _live_channels(water):
    """{channel number: {unit id}} of the live values on the units' cards (`water`: {unit id: [PointWater]})."""
    channels = {}
    for unit_id, points in water.items():
        for point_water in points:
            for reading in point_water.readings.values():
                for each in (reading, *reading.deciding):
                    if each.sample.live and each.sample.channel_no is not None:
                        channels.setdefault(each.sample.channel_no, set()).add(unit_id)
    return channels


def _clocks(water, now):
    """`clock_notes`, in a savepoint (only when a card shows a live value): a data-quality note that cannot be read is
    left out and logged, never a reason to keep the wall's last picture."""
    if not _live_channels(water):
        return {}
    try:
        with transaction.atomic():
            return clock_notes(water, now)
    except Exception:
        _log_failure('clock', 'The %s notes of the monitoring cards could not be read; the cards go on without them.')
        return {}


def clock_notes(water, now):
    """{unit id: ['Device clock is 4 min ahead (PROBE-1)']} of the devices whose live values are on the units' cards
    (`water`: {unit id: [PointWater]}, the card's own read) and whose clock is past the alarm rules' warning limit
    (alarms/clock.py: the alarm's own judgement, never a second one). No query when no card shows a live value."""
    from alarms import clock
    from sensors.models import Channel
    channels = _live_channels(water)
    if not channels:
        return {}
    devices = {}
    for channel_no, device_id, code in Channel.all_objects.filter(channel_no__in=list(channels)).values_list(
            'channel_no', 'device_id', 'device__code'):
        devices.setdefault(device_id, (code, set()))[1].update(channels[channel_no])
    by_unit = {}
    for device_id, note in clock.notes(list(devices), now).items():
        code, units = devices[device_id]
        for unit_id in units:
            by_unit.setdefault(unit_id, []).append(f'{note} ({code})')
    return {unit_id: sorted(notes) for unit_id, notes in by_unit.items()}


# ---- the state ---------------------------------------------------------------------------------------------------------
def middle_of(water):
    """The PointWater of a unit's middle point out of its points' water (water_read.points_water: the middle one first,
    when there is one), or, for a unit with no point of its own, its water read at its system (farm.water.read.latest
    `units`: for_unit, no point), else None."""
    first = water[0] if water else None
    return first if first is not None and (first.for_unit or (
        first.point is not None and first.point.kind == water_read.MIDDLE)) else None


def _middle(card):
    """The PointWater of the card's middle point (always the first, when there is one), or its water read at its system
    (`middle_of`), else None."""
    return middle_of(card.water)


def key_readings(middle):
    """[(label, reading or None)] of the temperature and the oxygen at a unit's middle point (oxygen: the mg/L or the
    saturation, whichever is there): None when the point has none, or there is no middle point."""
    found = []
    for code, label in ((parameters.TEMPERATURE, parameters.get(parameters.TEMPERATURE).label),
                        ('oxygen', parameters.get(parameters.OXYGEN_MG_L).label)):
        reading = None
        if middle is not None:
            codes = (parameters.OXYGEN_MG_L, parameters.OXYGEN_PCT) if code == 'oxygen' else (code,)
            reading = next((middle.get(each) for each in codes if middle.get(each) is not None
                            and middle.get(each).value is not None), None)
        found.append((label, reading))
    return found


def _age(reading, now):
    return timesince(reading.at, now, depth=1)


def _alerts(middle, now):
    """([critical reasons], [warning reasons], [the reasons that are old values]) of the middle point's values the limits
    judge critical or a warning, fresh or old: an old one keeps its judgement and says "no recent data" (the value is the
    last word there is about the water; it is never dropped for being old). The values and the words are the water
    page's one rule, farm.water.read.PointWater.alerts."""
    critical, warning, old = [], [], []
    # (worst first, then newest: a fresh alert before an old one, the newest value first, so a card's first reason, the
    # Small card's one line and the band's chip, is never an old one while a fresh one is folded: REVIEW-FINAL F8)
    alerts = sorted(middle.alerts if middle is not None else (),
                    key=lambda found: (bool(found[2]), -(found[0].worse or found[0]).at.timestamp()))
    # (a worked-out value is the same QUANTITY as a measured one of its sample only where parameters.SAME_QUANTITY says
    # so: the % of saturation and the mg/L; the NH₃ worked out of a sample whose temperature is critical is a reason of
    # its own, never left out for sharing a sample with another alert. And it is left out only where the measured one
    # is listed AT LEAST AS SEVERE: each unit is judged by its own unit's rows, so a measured mg/L at a warning never
    # hides a worked-out % at critical (REVIEW-FINAL F1): `listed` holds the worst judgement of each measured value)
    listed = {}
    for reading, judged, _stale in alerts:
        if not reading.derived:
            key = (id(reading.sample), reading.code)
            listed[key] = min(listed.get(key, WATER_RANK[Status(judged)]), WATER_RANK[Status(judged)])
    for reading, judged, stale in alerts:
        own = (id(reading.sample), parameters.SAME_QUANTITY.get(reading.code))
        said = reading.derived and own in listed and listed[own] <= WATER_RANK[Status(judged)]
        if (reading.value is None and reading.worse is None) or said:
            continue                                # a derived value is no second reason beside its own measurement; a
            # value-less one counts where another fresh value judged it (read.worst_fresh), as the page and the alarm
            # count it (the re-check of 2026-11-18, RC-2: a refused NH₃ judged critical by its loop's sample)
        status = Status(judged).label
        label = reading.parameter.label
        where = reading.decided_at
        if where is not None and middle.point is not None and where != middle.point:
            label = f'{label} ({where})'            # another point of the unit's water decided it (A9.1, P2): say which
        if not stale:
            text = '{}: {}'.format(label, status)
        else:
            text = '{}: {}'.format(label, _('%(status)s, no recent data') % {'status': status})
        brief = _brief(reading, middle, stale)
        if brief is not None and any(said.brief == brief for said in (*critical, *warning)):
            # the same crossing said again (a % of saturation judged through the mg/L row says the mg/L's figure and
            # bound: one quantity, owner 2026-11-07): its short form would repeat the other's word for word, so this
            # one is said whole (review 2, N10: "O2 (mg/L) 5.00 · critical limit 6.00" twice on TT-01)
            brief = None
        text = Reason(text, brief)
        if stale:
            old.append(text)
        (critical if judged == Status.CRITICAL else warning).append(text)
    return critical, warning, old


@dataclass(frozen=True)
class Brief:
    """A reason in short, for a small card's one line and the band's chip: a value against the bound it is past
    (`figure` 'O₂ (mg/L) 5.00', `sign` '<', `bound` 'critical limit 6.00' with ", no recent data" when the value is
    old, `limit` '6.00'), or, with no sign and no bound, the reason's own words."""
    figure: str
    sign: str = ''
    bound: str = ''
    limit: str = ''
    critical: bool = False
    old: bool = False
    label: str = ''          # what the figure is of ('O₂ (mg/L)'): units past the same bound of it share a chip
    amount: object = None    # the figure as a number, unrounded where it was worked out: the worst of a chip's units is the one it says
    # The figure in its parts ('Temp. (°C)', '20.0', and the point where another point of the unit's water decided it):
    # a Small card's line says the point's name LAST, and the parameter's name and the point are what give way (whole in
    # the reason's title), never the value or the bound (REVIEW-FINAL F6; a farm's point may have a long name: TW-16's)
    name: str = ''
    place: str = ''
    said: str = ''

    @property
    def sentence(self):
        """One line for the band's chip, whose shape (and word, for a screen reader) says the rung: a critical value
        against its bound in words ('CO₂ (mg/L) 28.9 > critical limit 20.0'), a warning against the number alone
        ('CO₂ (mg/L) 18.8 > 15.0'); an old value says so."""
        if not self.sign:
            return self.figure
        said = f'{self.figure} {self.sign} {self.bound if self.critical else self.limit}'
        return _('%(value)s, no recent data') % {'value': said} if self.old and not self.critical else said


class Reason(str):
    """A reason of a card's state: the sentence itself (the owning read's own words, as every card, the announcer and
    the tests read it), carrying its `brief`. Anything that loses the brief (a copy, a format) falls back to the whole
    sentence (`brief_of`): more words, never fewer."""

    def __new__(cls, text, brief=None):
        made = super().__new__(cls, text)
        made.brief = brief
        return made


def brief_of(reason):
    """The Brief of a reason: its own, else its whole sentence."""
    return getattr(reason, 'brief', None) or Brief(str(reason))


BOUND_WORDS = {Status.CRITICAL: gettext_lazy('critical limit %(bound)s'),
               Status.WARNING: gettext_lazy('warning limit %(bound)s')}


def _brief(reading, middle, stale):
    """The Brief of a value the limits judge critical or a warning: the value that is past a bound (the water's own
    answer, farm.water.read.crossed: the worse fresh value when that decided it), named by its parameter's short label
    and its point when not the card's middle, and the bound with its kind; "no recent data" when the value is old. None
    when no one bound says it (the card then says the whole reason). A worked-out value is said with the decimals that
    show the side of the bound it is on ("59.99 < critical limit 60.0", never "60.0 < critical limit 60.0": it is judged
    unrounded; `value_past`), and the chip's worst of its units is the lowest or highest of those unrounded values."""
    found = water_read.crossed(reading)
    if found is None:
        return None
    source, name, bound = found
    label = short = str(catalogue.REASON_LABELS.get(source.code, source.parameter.short))
    place = ''
    if source.point is not None and middle.point is not None and source.point != middle.point:
        place = str(source.point)
        label = f'{label} ({place})'
    limit = water_value(bound, source.code)
    words = BOUND_WORDS[Status(name.partition('_')[0])] % {'bound': limit}     # (a calculated CO₂ past the critical one is a warning)
    if stale:
        words = _('%(bound)s, no recent data') % {'bound': words}
    below = name.endswith('low')
    said = value_past(source, bound, below)
    return Brief(f'{label} {said}', '<' if below else '>', str(words), limit, reading.judged == Status.CRITICAL, stale,
                 label, source.judged_value, short, place, str(said))


# A card drawn with no widget: `cards` then reads only the roll-up's sources (needs: STOCK, FEEDING, WATER, EVENTS), and no
# template, chart, task or placement, for a page that wants the card's state alone (REVIEW-FINAL-4 F4-3).
STATE_ONLY = resolve.Resolved(None, {'widgets': []}, resolve.PREVIEW)


def card_reasons(unit, user, now=None):
    """[(state key, reason)] of every alert the unit's monitoring card says to `user` (its sections: a person who may
    not read the water gets the alerts their own card counts), by the card's own rule (`cards`: its state, its rungs,
    its silent oxygen, what cannot be evaluated, no recent data, Over capacity, Weigh now; never a data-quality note),
    read with no widget (`STATE_ONLY`: the state does not depend on the template). What the unit's drawer heads with,
    so the count on the card is the alerts the drawer names (REVIEW-FINAL-3 F3-2, REVIEW-FINAL-4 F4-3, F4-4; a Reason
    keeps its Brief: its parameter, the value past the bound, its point, the bound). [] when the card says no alert;
    None when the read fails (the drawer says the alerts could not be read, never nothing; logged)."""
    try:
        found = cards([unit], user, resolve.Choice(preview=STATE_ONLY), ALL, now)
    except Unavailable:
        return None
    except Exception:                                                       # noqa: BLE001 (a drawer, not a 500)
        logger.exception('the alerts of unit %s could not be read', unit.pk)
        return None
    if not found or found[0].state.key not in (CRITICAL, WARNING, BLIND):
        return []
    state = found[0].state
    said = state.reasons[:len(state.reasons) - state.notes] if state.notes else state.reasons
    return [(state.key, reason) for reason in said]


@dataclass(frozen=True)
class WaterRungs:
    """The water's part of the ladder for one stocked unit (`water_rungs`): each rung's reasons, the owning read's words."""
    critical: tuple = ()
    warning: tuple = ()
    old: tuple = ()          # the critical or warning reasons that are old values
    blind: tuple = ()
    unjudged: tuple = ()

    @property
    def key(self):
        """The rung the water alone puts a stocked unit on: CRITICAL, WARNING, BLIND, UNJUDGED or OK (`upper_state` adds
        the stock's and the feeding's warnings, _ladder the notes)."""
        return (CRITICAL if self.critical else WARNING if self.warning else BLIND if self.blind
                else UNJUDGED if self.unjudged else OK)


def water_rungs(middle, now):
    """The water's part of rungs 1 to 4 of the ladder (_ladder) from a stocked unit's middle point's water; `upper_state`
    adds the stock's and the feeding's warnings, and is the ONE rule the cards and the new look's status strip
    (alarms.read.attention) both apply. Critical and warning values (fresh or old, the old ones
    marked), and the oxygen of a unit with fish that has no fresh value (`_silent`); a value the chemistry core refuses
    to work out (beside a critical, else a warning); the unit's own stale value its system stands in for. Blind: the
    temperature missing or older than its freshness, the oxygen where its water finds no fish that day, no middle point
    at all (`middle` None), a timestamp in the future, the live sensors not read. Unjudged: a value no limit row judges
    for these fish, an old one, one that could not be worked out (farm.water.read.PointWater.not_judged)."""
    critical, warning, old = _alerts(middle, now)
    unevaluated = [str(text) for text in (middle.why_unevaluated if middle is not None else ())]
    unevaluated += [str(text) for text in (middle.why_last_own if middle is not None else ())]
    # The oxygen of a unit with fish that has no fresh value (owner decision of 2026-11-23): critical, said as missing or
    # old data, from the water's one judgement (farm.water.read.PointWater.silent_oxygen).
    silent = _silent(middle)
    unshown = middle.why_unshown if middle is not None else []      # beside a missing or old value, never alone
    if critical or silent:
        return WaterRungs(critical=(*critical, *silent, *unevaluated, *(unshown if old or silent else ())),
                          old=(*(text for text in old if text in critical), *silent))
    warning += unevaluated
    stale = []
    for label, reading in key_readings(middle):
        if reading is None:
            stale.append(_('%(label)s: no recent data') % {'label': label})
        elif not reading.fresh(now):
            stale.append(_('%(label)s: no recent data, %(age)s old') % {'label': label, 'age': _age(reading, now)})
    if middle is not None:
        stale += [_('%(label)s: timestamp in the future') % {'label': reading.parameter.label}
                  for reading in middle.future]       # a data error, never silently OK
    if middle is not None and middle.sensors_failed:
        stale.append(_('Live sensor values could not be read: samples only.'))
    unjudged = list(middle.why_not_judged) if middle is not None else []
    stale += unshown if stale else []
    return WaterRungs(warning=tuple(warning), old=tuple(text for text in old if text in warning), blind=tuple(stale),
                      unjudged=tuple(unjudged))


def state_of(card):
    """The card's roll-up (`_ladder`), with its data-quality notes (a device of its water whose clock is off, owner
    2026-11-09) said whatever its rung: beside a critical, a warning or a blind card's reasons, and as a note where it
    would be OK. An empty unit's card has none."""
    state = _ladder(card)
    if not card.clock or state.key == EMPTY_STATE:
        return state
    return State(NOTE if state.key == OK else state.key, state.reasons + card.clock, state.basis, state.stale,
                 len(card.clock))


def upper_state(rungs, over_capacity, drift, water=True, basis=()):
    """Rungs 1 to 4 of the ladder (_ladder) for a stocked unit, or None below them: critical from its water (`rungs`,
    water_rungs); warning from its water, its stock over capacity, or an estimate that says weigh now (`drift` 'now');
    then, when the water is shown (`water`), blind and unjudged. The ONE rule the cards and the new look's status strip
    (alarms.read.attention, which shows every section) both apply, so the strip never says "No open alarms" beside a
    card that says Over capacity or Weigh now."""
    if rungs.critical:
        return State(CRITICAL, rungs.critical, basis, rungs.old)
    warning = list(rungs.warning)
    if over_capacity:
        warning.append(_('Over capacity'))
    if drift == 'now':
        warning.append(_('Weigh now: the estimate is not reliable'))
    if warning:
        return State(WARNING, tuple(warning), basis, rungs.old)
    if water:
        if rungs.blind:
            return State(BLIND, rungs.blind, basis, rungs.blind)
        if rungs.unjudged:
            return State(UNJUDGED, rungs.unjudged, basis)
    return None


def _ladder(card):
    """The one roll-up of a card, a ladder whose thresholds are the owners' and none invented here:
    1. critical: a water value judged critical, fresh or old (an old one says its age, and the card is marked old),
       or the oxygen of a unit that holds fish with no fresh value (owner decision of 2026-11-23, `_silent`), with a
       judged value the chemistry core refuses to work out said beside it;
    2. warning: a value judged a warning (fresh or old, the same), a judged value the chemistry core refuses to work
       out ("cannot be evaluated", with its reason), the unit over its capacity, an estimate that says weigh now;
    3. blind: a stocked unit whose temperature is missing or older than its freshness (a fresh pH hides a three-day-old
       temperature in the water's own status: that status ranks OK above stale), or whose oxygen is where its water
       finds no fish that day, with no middle point, or whose live sensors could not be read; never OK, never red (but
       an oxygen with fish: rung 1); not worked out when the water is hidden (the card says so);
    4. unjudged ("Not all judged"): a value of the stocked unit that no limit row judges for its fish (the owner has set
       none), that is old, or that could not be worked out: what it means for the fish is not known, so it is never OK;
    5. note: a withdrawal in force (a chip, not an alarm: it lasts weeks), weigh soon, eggs or alevins judged by the
       limits of grown fish, a ration that cannot be worked out (with its reason), an open health event;
    6. ok, or empty when there are no fish.
    Word, shape and reasons, never colour alone: each reason is the owning read's text."""
    basis = tuple(name for name, shown in (
        (STOCK, STOCK in card.sections), (FEEDING, FEEDING in card.sections), (WATER, WATER in card.sections),
        (HEALTH, EVENTS in card.sections)) if shown)
    if card.stock is None and card.sealed:
        # Its fish data is not shared with the person: its water's rungs, as a stocked unit's, without the fish's
        # (capacity, weigh now); never "empty" (sealing-hotfix REVIEW-1 M-2).
        upper = upper_state(water_rungs(_middle(card), card.now), False, '', water=WATER in card.sections, basis=basis)
        return upper if upper is not None else State(OK, (), basis)
    if card.stock is None:
        return State(EMPTY_STATE, (), basis)
    note = []
    # The unit's own water (a detailed card's other points do not change its state), rungs 1 to 4 by the one rule the
    # strip shares (upper_state over water_rungs): a value the chemistry core refuses to work out is said with the core's
    # reason, as its alarm is (alarms/sources.py; V-A), beside a critical (RC-3), else a warning; a status the unit's own
    # stale value keeps while its system's value stands in (read.last_own, F3-9) is said beside it.
    upper = upper_state(water_rungs(_middle(card), card.now), card.stock.over_capacity, card.drift,
                        water=WATER in card.sections, basis=basis)
    if upper is not None:
        return upper
    if card.withdrawal:
        text, first = _('Medicine withdrawal in force'), card.withdrawal[0]
        # (in short, with its end in the product's one wording, farm.handling.withdrawal.harvest_from: the first day
        # the fish may be harvested, never "until")
        note.append(Reason(text, Brief(text, bound=str(harvest_from(
            getattr(first, 'until', None), getattr(first, 'approximate', False))))))
    if card.drift == 'soon':
        note.append(_('Weigh soon'))
    if WATER in card.sections and (middle := _middle(card)) is not None:
        note += [str(why) for why in middle.why_borrowed]           # eggs or alevins judged by the limits of grown fish: OK, and said
    note += [line['why'] for line in card.lines if line['why']]
    if card.events:
        note.append(ngettext('%(count)d open health event', '%(count)d open health events', len(card.events))
                    % {'count': len(card.events)})
    if note:
        return State(NOTE, tuple(note), basis)
    return State(OK, (), basis)


def _silent(middle):
    """[Reason] of the middle point's oxygen that has no fresh value where the unit holds fish (PointWater.why_silent:
    critical, owner decision of 2026-11-23), in short "O₂ (mg/L): no recent data" for the band's chip, so the units
    it holds share one; none when an old critical oxygen value says it already (`_alerts`)."""
    if middle is None or middle.silent_oxygen is None or any(
            reading.code in OXYGEN_CODES and judged == Status.CRITICAL for reading, judged, _old in middle.alerts):
        return []
    short = str(water_messages.no_fresh_oxygen_short())
    return [Reason(str(text), Brief(short, critical=True, old=True)) for text in middle.why_silent]


OXYGEN_CODES = (parameters.OXYGEN_MG_L, parameters.OXYGEN_PCT)


def attention(cards_):
    """The cards a wall's strip names, worst first: critical, warning, blind and no-limit ones, each in the farm's
    order."""
    worse = [card for card in cards_ if RANK[card.state.key] <= RANK[UNJUDGED]]
    return sorted(worse, key=lambda card: RANK[card.state.key])


# ---- the band ---------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Chip:
    """One entry of the band: the units it names (the first `shown` by their code, `more` of them only counted), the
    rung they are on and what is wrong, in short."""
    state: str
    cards: tuple
    text: str
    shown: tuple
    more: int

    @property
    def word(self):
        return WORDS[self.state]

    @property
    def rest(self):
        """The codes of the units it only counts, for its title."""
        return ', '.join(card.unit.code for card in self.cards[len(self.shown):])


@dataclass(frozen=True)
class Band:
    """What stands above the cards on every screen and page of them: how many units are on each rung (`tally`:
    (key, word, count), worst first, the rungs that have a unit), a chip per thing that needs a look (`chips`), and how
    many abnormal units no chip names because there were more chips than fit (`more`), said by state, worst first
    (`rest`: (key, word, count)); `hidden` are the CRITICAL cards among them: the page links to a wall of exactly
    those, so no critical unit is ever only a number (review R2)."""
    tally: tuple
    chips: tuple
    more: int
    rest: tuple = ()
    hidden: tuple = ()


def band(cards_, chips=None, codes=None):
    """The Band of the cards shown. The tally counts EVERY card, so nothing is left out of the count whatever the cap.
    The chips, worst first (`attention`: every critical chip before any warning one): a critical or warning unit with
    the first reason of its state in short (`Brief`: the value against the bound it is past); units past the SAME
    BOUND of the same value share one chip, which says the worst of their figures (5.00 and 5.01 mg/L under one limit
    are one cause, review R2), as do units whose reason is the same words; the
    units with no recent data share one, and those with a value no limit judges another (their words are the state's:
    the card says which value). At most `chips` chips (settings.MONITOR_BAND_CHIPS), each naming at most `codes` units
    (settings.MONITOR_BAND_CODES); the rest are counted, never dropped silently."""
    chips = settings.MONITOR_BAND_CHIPS if chips is None else chips
    codes = settings.MONITOR_BAND_CODES if codes is None else codes
    counts = {}
    for card in cards_:
        counts[card.state.key] = counts.get(card.state.key, 0) + 1
    tally = tuple((key, word, counts[key]) for key, word in STATES if key in counts)
    groups = {}
    for card in attention(cards_):
        state = card.state
        brief = brief_of(state.reasons[0]) if state.key in (CRITICAL, WARNING) and state.reasons else None
        if brief is None:
            cause = text_lower(str(state.word))
        elif brief.sign and brief.amount is not None:
            cause = (brief.label, brief.sign, brief.limit, brief.old)
        else:
            cause = brief.sentence
        groups.setdefault((state.key, cause), []).append((card, brief))
    found = []
    for (key, cause), members in groups.items():
        if isinstance(cause, tuple):
            worst = (min if cause[1] == '<' else max)((brief for _card, brief in members), key=lambda brief: brief.amount)
            cause = worst.sentence
        cards = tuple(card for card, _brief in members)
        found.append(Chip(key, cards, cause, cards[:codes], max(len(cards) - codes, 0)))
    dropped = [card for chip in found[chips:] for card in chip.cards]
    counts = {}
    for card in dropped:
        counts[card.state.key] = counts.get(card.state.key, 0) + 1
    return Band(tally, tuple(found[:chips]), len(dropped),
                tuple((key, word, counts[key]) for key, word in STATES if key in counts),
                tuple(card for card in dropped if card.state.key == CRITICAL))


# ---- the change token -------------------------------------------------------------------------------------------------
def change_token(user, canonical_query, board='', now=None, revision=None, look=''):
    """What the screen asks "has anything changed?" with: a hash of the activity log's revision, the minute, the language,
    what the person may read, the board and the canonical address. No user id and no unit id: a unit made, edited or
    deleted writes a log entry, so the revision moves. The revision is read FIRST, before any data: a change between
    the two reads then makes the next token differ, never the other way round. The minute re-draws the figures that run
    on the clock (age, next meal) at most once a minute per screen. `revision`: audit.revision() as the caller has just
    read it (the page's two tokens, the grid's and the pane's, read it once). `look`: the new look's name when the
    screen is drawn in it (core.ui.NEXT: its cards are other markup, monitoring/_card_next.html), '' in the classic one.

    For a person who reads confidential work the digest of what they read is added (core.sealing.reach, read once a
    request): a grant, a share's end or an audience change that opens or closes some to them moves their token, and
    nothing they may not read does. A person who reads none gets the token as it was before confidentiality."""
    revision = audit.revision() if revision is None else revision
    now = now or timezone.now()
    parts = (revision, str(int(now.timestamp() // TOKEN_BUCKET)), translation.get_language() or '',
             ','.join(sorted(sections_for(user))), board, canonical_query) + ((look,) if look else ())
    digest = sealing.reach().digest
    if digest:
        parts += (digest,)
    return hashlib.sha256('\x1f'.join(parts).encode()).hexdigest()[:32]
