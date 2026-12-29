"""What a feeding table gives a batch in a unit on a day (feeding-protocols §6.4, §6.7). Pure: the read layer
(farm/feeding/read.py) loads the assignments, the tables and the temperatures once into a Policy, and the feeding
walk (farm/feeding/fold.py) asks it at every feeding, so the projected growth and the rations come from one place.

- The protocol: the row in force that day for the batch in this unit, else the unit's row, else the whole batch's
  row (owner decision Q8). A unit's row for another species is skipped, with the reason kept: a unit's row
  outlives the fish in it. None: no ration, "no protocol". Cleaner fish (D-1) have no feeding table of their own as
  a rule: when no row applies to them (a unit's row of the production species is read past as for any batch) and
  they share the unit with production fish, they have no ration and no warning, "cleaner fish"; a row for their
  species, of their batch or of their unit, is read as any batch's. Cleaner fish alone in a unit (a hatchery's tank of
  lumpfish) are its production fish: no protocol is a gap, said as for any fish.
- The band: the one with lower weight ≤ W < upper weight, W the fish's estimated average (owner decision Q7).
  None: the fish are outside the protocol, no ration (the source fed the first or last band, FP-03).
- The temperature (the owner, 2026-12-01): the unit's measured one (farm/feeding/temperature.py); without one, the
  temperature profile in force at the fish's weight; without either, a stand-in (`StandIn`): the species' optimum
  temperature, else the platform's default temperature for rations. A ration read at a measured temperature or a
  profile's caps growth (feed above it is never growth, Q4); one read at a stand-in does not (`Basis.caps_growth`).
  A sea cage site may be fed by the open sea's temperature instead (Site.temperature_source, farm/feeding/sea.py): the
  day's own figure of Copernicus Marine's model then comes first, and is said with its source.
- The SFR at a temperature: the band's cell there; between two columns c1 < T < c2 it is interpolated,
  SFR(c1) + (SFR(c2) − SFR(c1)) × (T − c1) / (c2 − c1); outside the first and last column there is none (no
  extrapolation, owner decision Q1): a cold or a hot unit is not fed at the edge's rate. Feed given there anyway, at a
  measured or a profile's temperature, is credited as growth up to the ration of the table's nearest column, and no
  more (the owner's 8-G1, 2026-12-06: `Basis.nearest`, `credit_sfr_pct`); it is never a ration.
- The day's ration R = projected biomass × SFR / 100 (kg a day), a meal R / meals a day, at full precision. On the
  first day of a fast that starts inside it (the owner, 2026-12-06), R × the share of the day before the start, in real
  hours (`Basis.day_sfr_pct`, farm.handling.fasting.Fast.fed_share): no meal times are kept, so the meals stay the band's
  and each is the shorter day's R / meals a day.
- The expected FCR, the uneaten share of the feed and the SFR over the fish's weight follow the protocol's
  between-band rule for each (owner decisions 13 and 14 of 2026-11-26). `smooth` (a new protocol's): each band's
  value (its own, else the protocol's: owner decision a) sits at the band's anchor weight and is read between two
  anchors without a jump, constant before the first and after the last (farm/feeding/growth.py, `interpolate`: the
  one place). `step`: the fish's own band's value, with a step at the band's edge (what every protocol did before,
  and what the protocols that existed then keep: migration farm 0054).
- The expected mortality (% a month, for the plan ahead only): the band's, else the protocol's, else none.
The feed (its pellet) and the meals a day are the band's own: they change in steps. The SFR is read between two
temperature columns because a step makes the ration jump by 15–20 % when a reading crosses a column by 0.1 °C, and
between two bands (when the rule is smooth) for the same reason at a band's edge."""
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property

from django.utils.translation import gettext as _


from farm.templatetags.stock import grams, number

from . import growth
from .resolve import Resolver

HUNDRED = Decimal(100)
# A protocol's between-band rules (FeedingProtocol.fcr_between, uneaten_between, sfr_between; BetweenBands' values).
SMOOTH, STEP = 'smooth', 'step'
ZERO = Decimal(0)


@dataclass(frozen=True)
class Cell:
    temperature_c: Decimal
    sfr_pct: Decimal


@dataclass(frozen=True)
class Band:
    """A band of a table as the ration reads it; `cells` in temperature order."""
    id: int
    min_weight_g: Decimal
    max_weight_g: Decimal
    feed: object
    meals: int
    fcr: Decimal
    cells: tuple
    uneaten_pct: Decimal = None          # the band's own; None: the protocol's
    mortality_pct_month: Decimal = None  # the band's own; None: the protocol's

    def contains(self, weight_g):
        return weight_g >= self.min_weight_g and (self.max_weight_g is None or weight_g < self.max_weight_g)


@dataclass(frozen=True)
class Table:
    """A protocol and its bands in weight order."""
    protocol: object
    bands: tuple

    def band_for(self, weight_g):
        return next((band for band in self.bands if band.contains(weight_g)), None)

    def fcr_of(self, band):
        """A band's expected FCR: its own, else the protocol's."""
        return band.fcr if band.fcr is not None else self.protocol.expected_fcr

    def uneaten_of(self, band):
        """A band's uneaten share in %: its own, else the protocol's, else none of the feed."""
        if band.uneaten_pct is not None:
            return band.uneaten_pct
        return self.protocol.uneaten_pct if self.protocol.uneaten_pct is not None else ZERO

    def mortality_of(self, band):
        """A band's expected mortality in % a month: its own, else the protocol's; None: none expected."""
        return band.mortality_pct_month if band.mortality_pct_month is not None else self.protocol.mortality_pct_month

    def _between(self, weight_g, value_of, rule):
        """A value at `weight_g` by the protocol's between-band rule for it: the fish's own band's value (`step`), or
        the bands' values at their anchor weights read in between (`smooth`, growth.interpolate: the one place).
        None outside the bands."""
        band = self.band_for(weight_g)
        if band is None:
            return None
        if rule == STEP:
            return value_of(band)
        return growth.interpolate_at(self.anchor_weights, weight_g, lambda index: value_of(self.bands[index]))

    @cached_property
    def anchor_weights(self):
        """The weight each band's values sit at, in band order (growth.anchor)."""
        return tuple(growth.anchor(band.min_weight_g, band.max_weight_g) for band in self.bands)

    def fcr_at(self, weight_g):
        """The expected FCR of fish of `weight_g`; None outside the bands."""
        return self._between(weight_g, self.fcr_of, self.protocol.fcr_between)

    def uneaten_at(self, weight_g):
        """The uneaten share (%) of the feed given to fish of `weight_g`; None outside the bands."""
        return self._between(weight_g, self.uneaten_of, self.protocol.uneaten_between)

    def sfr_at(self, weight_g, temperature_c):
        """The Sfr of fish of `weight_g` at a temperature: each band's SFR there (read between its two columns, never
        outside the first and last: `sfr_at`) and, over the weight, the between-band rule of the SFR. `low` and `high`
        are the cells of the fish's own band; `banded` its own band's SFR there. None outside the bands or the columns, and
        when a neighbouring band read has no cell at that temperature (a table stored with columns that differ between
        its bands: refused when it is saved, never a crash when it is read)."""
        band = self.band_for(weight_g)
        own = sfr_at(band.cells, temperature_c) if band is not None else None
        if own is None:
            return None
        def value_of(each):
            found = sfr_at(each.cells, temperature_c)
            return found.value if found is not None else None
        value = self._between(weight_g, value_of, self.protocol.sfr_between)
        if value is None:
            return None
        return Sfr(value, temperature_c, own.low, own.high, own.value)

    def columns(self):
        """The temperature columns of the table (every band has them all)."""
        return tuple(cell.temperature_c for cell in self.bands[0].cells) if self.bands else ()

    def nearest_sfr(self, weight_g, temperature_c):
        """The Sfr of fish of `weight_g` at the table's column nearest to a temperature outside it: its first column
        below the table, its last above it (the owner's 8-G1, 2026-12-06: "6 °C water → the 8 °C row"). None inside the
        table, outside the bands, or for a table without columns. What feed given outside the table is credited up to,
        never a ration (Q1)."""
        columns = self.columns()
        if not columns or columns[0] <= temperature_c <= columns[-1]:
            return None
        return self.sfr_at(weight_g, columns[0] if temperature_c < columns[0] else columns[-1])

    def used(self):
        """The values the table actually gives over the fish's weight, for a person to see (the protocol's page) and a
        test to hold against the plan: a Used at every band's lower weight and at every band's anchor weight (where
        the value entered for the band sits), in weight order. Read by the very functions the ration and the growth
        read (`fcr_at`, `uneaten_at`, `sfr_at`), so the page cannot show another rule."""
        anchors = {growth.anchor(band.min_weight_g, band.max_weight_g): band for band in self.bands}
        weights = sorted({band.min_weight_g for band in self.bands} | set(anchors))
        return [Used(weight, self.band_for(weight), anchors.get(weight) is self.band_for(weight), self.fcr_at(weight),
                     self.uneaten_at(weight),
                     tuple(self.sfr_at(weight, temperature_c).value for temperature_c in self.columns()))
                for weight in weights]


@dataclass(frozen=True)
class Used:
    """What a table gives fish of `weight_g`: the FCR, the uneaten share (%) and the SFR at each temperature column.
    `anchor`: the weight is where its band's entered values sit, so these are the values entered."""
    weight_g: Decimal
    band: Band
    anchor: bool
    fcr: Decimal
    uneaten_pct: Decimal
    sfr: tuple


@dataclass(frozen=True)
class Sfr:
    """An SFR read off a band at a temperature: the cell itself (`low` is `high`), or between two cells."""
    value: Decimal
    temperature_c: Decimal
    low: Cell
    high: Cell
    banded: Decimal = None        # the fish's own band's SFR there, when the value was read between the bands

    @property
    def interpolated(self):
        return self.low != self.high


def sfr_at(cells, temperature_c):
    """The SFR of a band's cells (in temperature order) at a temperature, or None outside the first and last."""
    if not cells or temperature_c < cells[0].temperature_c or temperature_c > cells[-1].temperature_c:
        return None
    for low, high in zip(cells, cells[1:]):
        if low.temperature_c <= temperature_c <= high.temperature_c:
            if temperature_c == low.temperature_c:
                return Sfr(low.sfr_pct, temperature_c, low, low)
            if temperature_c == high.temperature_c:
                return Sfr(high.sfr_pct, temperature_c, high, high)
            share = (temperature_c - low.temperature_c) / (high.temperature_c - low.temperature_c)
            return Sfr(low.sfr_pct + (high.sfr_pct - low.sfr_pct) * share, temperature_c, low, high)
    # Only a table of one column (stored before a table needed two, F-080) gets here: its temperature exactly.
    return Sfr(cells[0].sfr_pct, temperature_c, cells[0], cells[0])


# Why a share has no ration (Basis.missing); Basis.why() says it in the person's language. CLEANER_FISH is no fault:
# cleaner fish without a feeding table of their own, which the pages mark as cleaner fish and never warn about.
NO_PROTOCOL, SPECIES, OUTSIDE_BANDS, NO_TEMPERATURE, OUTSIDE_TABLE, FASTING, CLEANER_FISH = (
    'no_protocol', 'species', 'outside_bands', 'no_temperature', 'outside_table', 'fasting', 'cleaner_fish')


SPECIES_OPTIMUM, DEFAULT_SETTING = 'species', 'default'


@dataclass(frozen=True)
class StandIn:
    """The temperature a ration is read at where none is measured and no temperature profile is in force (the owner,
    2026-12-01): the species' optimum (`SPECIES_OPTIMUM`, farm.Species.optimum_temperature_c), else the platform's
    default temperature for rations (`DEFAULT_SETTING`, core PlatformSettings). Feed above a ration read at it still
    counts as growth (`Basis.caps_growth`). `gap`: a temperature profile in force without points, read past as no
    profile (REVIEW-4 P4-6) and named wherever the stand-in is said."""
    value_c: Decimal
    kind: str
    gap: object = None
    warning = ''                  # never stale: nothing was measured

    @property
    def name(self):
        """Its source in a file's plain English (the growth plan's CSV, the projection service)."""
        return 'species optimum' if self.kind == SPECIES_OPTIMUM else 'default setting'

    @property
    def label(self):
        """Its source in the page's words."""
        return _('species optimum') if self.kind == SPECIES_OPTIMUM else _('default setting')


@dataclass(frozen=True)
class SeaTemperature:
    """The open sea's temperature a ration reads where its site is fed by it (sea.py): the figure of `day` of the model's
    cell `km` from the site, held over the days after it when `held`. `measured`: the unit's own Temperature that day,
    still the Water column's."""
    value_c: Decimal
    day: date
    depth_m: Decimal
    km: Decimal
    read_on: date = None            # given when it is not a late reading of the day (sea.SeaBook.at)
    unread: bool = False            # days before it are still to be read: the estimate read something else for them
    held: bool = False
    measured: object = None
    warning = ''

    @property
    def name(self):
        """Its source in a file's plain English."""
        return 'Copernicus Marine, last day held' if self.held else 'Copernicus Marine'

    @property
    def label(self):
        """Its source in the page's words."""
        said = [_('Copernicus Marine’s model at %(depth)s m, %(km)s km from the site') % {
            'depth': number(self.depth_m, 0), 'km': number(self.km, 0 if self.km >= 10 else 1)}]
        if self.held:
            said.append(_('the figure of %(day)s, held') % {'day': f'{self.day:%d.%m.%Y}'})
        if self.read_on is not None:
            said.append(_('read on %(day)s') % {'day': f'{self.read_on:%d.%m.%Y}'})
        if self.unread:
            said.append(_('the days before are still being read'))
        return ', '.join(said)


@dataclass(frozen=True)
class NoSeaDay:
    """A site fed by the sea has no figure for the day: Copernicus has none, or (`unread`) it is still to be read."""
    unread: bool = False

    @property
    def said(self):
        return (_('Copernicus Marine’s days are still being read') if self.unread else
                _('Copernicus Marine has no temperature for this day'))


NO_SEA_DAY, SEA_UNREAD = NoSeaDay(), NoSeaDay(unread=True)


@dataclass(frozen=True)
class Basis:
    """What a batch's ration in a unit on a day rests on: the protocol and the assignment row (its scope), the band
    at the fish's weight, the temperature and the SFR there. `missing` says what stops the ration; the expected
    FCR needs the band only, so the projection still credits growth on a day without a ration."""
    weight_g: Decimal
    table: Table = None
    assignment: object = None
    band: Band = None
    temperature: object = None
    sfr: Sfr = None
    missing: str = ''
    skipped: object = None        # a unit's row for another species, read past
    fast: object = None           # the fast a planned harvest or transport asks for (farm.handling.fasting.Fast)
    until: object = None          # the moment feeding stops on the day, when that fast starts inside it
    share: Decimal = None         # ... and the share of the day before it (Fast.fed_share); None: the whole day
    nearest: Sfr = None           # a temperature outside the table (OUTSIDE_TABLE): the SFR at its nearest column (8-G1)
    sea_gap: object = None        # NoSeaDay: the site is fed by the sea's temperature, which has no figure for the day (sea.py)

    @property
    def protocol(self):
        return self.table.protocol if self.table else None

    @property
    def scope(self):
        return self.assignment.scope if self.assignment else ''

    @property
    def fcr(self):
        """The expected (biological) FCR at the fish's weight (Table.fcr_at); None without a band."""
        return self.table.fcr_at(self.weight_g) if self.band is not None else None

    @property
    def uneaten_pct(self):
        """The share (%) of the feed given that is not eaten, at the fish's weight; None without a band."""
        return self.table.uneaten_at(self.weight_g) if self.band is not None else None

    @property
    def fcr_on_feed_given(self):
        """Feed given per growth: the expected FCR ÷ the share eaten; None without a band."""
        return growth.fcr_on_feed_given(self.fcr, self.uneaten_pct) if self.band is not None else None

    @property
    def mortality_pct_month(self):
        """The expected mortality (% a month) of the fish's band; None: none expected, or no band."""
        return self.table.mortality_of(self.band) if self.band is not None else None

    @property
    def meals(self):
        return self.band.meals if self.band else None

    @property
    def has_ration(self):
        return self.sfr is not None

    @property
    def at_stand_in(self):
        """Whether the ration is read at a stand-in temperature (the species' optimum, the default setting): the pages'
        estimate then credits every kilo, the capped one no more than the ration (`threshold_sfr_pct`)."""
        return isinstance(self.temperature, StandIn)

    @property
    def caps_growth(self):
        """Whether feed above this ration is never growth (Q4): a ration read at a measured temperature or a temperature
        profile's; one read at a stand-in (the species' optimum, the default setting) caps nothing (the owner,
        2026-12-01)."""
        return self.has_ration and not isinstance(self.temperature, StandIn)

    @property
    def credit_sfr_pct(self):
        """The % of the body weight a day the feed of the day is credited as growth up to, in the estimate the pages show;
        None: all of it. THE rule of the estimate's cap (projection.feed): where the ration caps growth (Q4: a measured or
        a profile's temperature) the day's ration; where such a temperature is outside the table, the ration of the
        table's nearest column (the owner's 8-G1, 2026-12-06: 6 °C water against columns from 8 °C counts at the 8 °C
        column, and no more, as a cell of 0 % caps it at 0); at a stand-in, or with no temperature, nothing caps it (the
        owner, 2026-12-01)."""
        if isinstance(self.temperature, StandIn) or not (self.has_ration or self.nearest is not None):
            return None
        return self.threshold_sfr_pct

    @property
    def threshold_sfr_pct(self):
        """The % a day the estimate a threshold reads is credited up to (REVIEW-06-08 M5): the day's ration, or the nearest
        column's outside the table, at ANY temperature, a stand-in's included; 0 with neither (no temperature at all). A
        threshold read against feed credited above the ration would rise with the feed it is meant to question (FP-01):
        the 10 % acknowledgement, the size check, and the stock's density, capacity and capacity question (M2) read that
        estimate (projection.ShareDay.capped_factor)."""
        if self.has_ration:
            return self.day_sfr_pct
        return self.nearest.value if self.nearest is not None else ZERO

    @property
    def fed_outside_table(self):
        """Whether feed given on this basis is credited up to the table's nearest column (8-G1): a measured or a
        profile's temperature outside the table. A stand-in outside it caps nothing, and its `why` says so."""
        return self.missing == OUTSIDE_TABLE and self.nearest is not None and not isinstance(self.temperature, StandIn)

    @property
    def measured_temperature(self):
        """The temperature when it was measured (the Water column's); None for a stand-in, and for a profile's unless
        the profile gives the ration because the measured one is too old (that one, stale: REVIEW-06-08 L8)."""
        if isinstance(self.temperature, (PlannedTemperature, SeaTemperature)):
            return self.temperature.measured
        return None if isinstance(self.temperature, StandIn) else self.temperature

    @property
    def temperature_said(self):
        """The temperature the ration is read at and its source, in words ('' without one): at 12.0 °C, measured; …,
        temperature profile Hall A; …, species optimum; …, default setting (and a profile in force without points,
        named). Every page that shows a ration says it (farm/tests/test_ration_source_said.py)."""
        found = self.temperature
        if found is None:
            return ''
        if isinstance(found, (StandIn, SeaTemperature)):
            source = found.label
        elif isinstance(found, PlannedTemperature):
            source = _('temperature profile %(profile)s') % {'profile': found.profile.name}
        else:
            source = _('measured')
        said = _('at %(temperature)s °C, %(source)s') % {'temperature': number(found.value_c, 1), 'source': source}
        measured = getattr(found, 'measured', None)
        if measured is not None and isinstance(found, PlannedTemperature):
            # the profile gives the ration because the measured temperature is too old (REVIEW-06-08 L8): said with it
            old = _('the measured %(temperature)s °C of %(when)s is older than %(hours)s h') % {
                'temperature': number(measured.value_c, 1), 'when': measured.when, 'hours': found.after_hours}
            said = f'{said}; {old}'
        return f'{said}; {self._gap_said()}' if self._gap_said() else said

    def _gap_said(self):
        gap = getattr(self.temperature, 'gap', None)
        said = [self.sea_gap.said] if self.sea_gap is not None else []
        if gap is not None:
            said.append(_('the temperature profile %(profile)s has no points') % {'profile': gap.name})
        return '; '.join(said)

    @property
    def stand_in_note(self):
        """A ration read at a stand-in, as the warning every page that shows a ration prints beside it ('' otherwise): no
        temperature measured: ration at 10.0 °C, the default setting — record a temperature (REVIEW-4 P4-1: FP-02, a
        silent default, never comes back)."""
        found = self.temperature
        if not self.has_ration or not isinstance(found, StandIn):
            return ''
        note = _('no temperature measured: ration at %(temperature)s °C, the %(source)s — record a temperature') % {
            'temperature': number(found.value_c, 1), 'source': found.label}
        return f'{note}; {self._gap_said()}' if self._gap_said() else note

    @property
    def source_note(self):
        """What a card says under a ration whose temperature is not simply the unit's measured one, which stands beside it
        there ('' otherwise): a temperature profile's, the open sea's, or the measured one where the site is fed by the sea
        and the sea has no figure (a stand-in has its own warning, `stand_in_note`)."""
        found = self.temperature
        if found is None or isinstance(found, StandIn):
            return ''
        return self.temperature_said if isinstance(found, (PlannedTemperature, SeaTemperature)) or self.sea_gap is not None else ''

    @property
    def sea_is_old(self):
        """Whether the ration reads a figure of the sea that Copernicus was asked for some days ago: shown, and marked."""
        return isinstance(self.temperature, SeaTemperature) and self.temperature.read_on is not None

    @property
    def cleaner_fish(self):
        """Cleaner fish without a feeding table of their own: no ration, and nothing wrong (D-1)."""
        return self.missing == CLEANER_FISH

    @property
    def day_sfr_pct(self):
        """The % of the body weight the fish are given on the day: the SFR, of the share of the day before a fast that
        starts inside it (the owner's decision of 2026-12-06: fed until the fast's start, pro rata by real hours, as no
        meal times are kept). THE one reading of the day's feed: the meal board, the walk and the plan ahead ask it."""
        if self.sfr is None:
            return None
        return self.sfr.value * self.share if self.share is not None else self.sfr.value

    def ration_kg(self, biomass_kg):
        """The day's ration of fish weighing `biomass_kg` together (`day_sfr_pct`)."""
        return biomass_kg * self.day_sfr_pct / HUNDRED

    def why(self, batch=None):
        """Why there is no ration, as the page says it; '' when there is one, and for cleaner fish without a table of
        their own (`cleaner_fish`), which is no fault: a page tells those apart by `cleaner_fish`, never by an empty
        why alone."""
        if self.missing == NO_PROTOCOL:
            if self.skipped is not None:
                protocol = self.skipped.protocol
                return _('%(protocol)s, assigned to %(unit)s, is for %(protocol_species)s; these fish are '
                         '%(species)s.') % {'protocol': protocol, 'unit': self.skipped.unit.code,
                                            'protocol_species': protocol.species,
                                            'species': batch.species if batch is not None else '—'}
            return _('No protocol is assigned to these fish.')
        if self.missing == FASTING:
            return self.fast.why()
        if self.missing == OUTSIDE_BANDS:
            bands = self.table.bands
            upper = bands[-1].max_weight_g
            return _('%(weight)s is outside %(protocol)s (%(range)s).') % {
                'weight': grams(self.weight_g), 'protocol': self.table.protocol,
                'range': band_range(bands[0].min_weight_g, upper)}
        if self.missing == NO_TEMPERATURE:
            return _('No temperature recorded here yet: record one.')
        if self.missing == OUTSIDE_TABLE:
            cells = self.band.cells
            profile = getattr(self.temperature, 'profile', None)
            if isinstance(self.temperature, SeaTemperature):
                return _('%(temperature)s °C, %(source)s, is outside this table (%(low)s–%(high)s °C).') % {
                    'temperature': number(self.temperature.value_c, 1), 'source': self.temperature.label,
                    'low': number(cells[0].temperature_c, 1), 'high': number(cells[-1].temperature_c, 1)}
            if isinstance(self.temperature, StandIn):
                return _('%(temperature)s °C, the %(source)s, is outside this table (%(low)s–%(high)s °C): record a '
                         'temperature, or set the species’ optimum temperature (Setup › Reference data › Species).') % {
                    'temperature': number(self.temperature.value_c, 1), 'source': self.temperature.label,
                    'low': number(cells[0].temperature_c, 1), 'high': number(cells[-1].temperature_c, 1)}
            if profile is not None:
                return _('%(temperature)s °C, the temperature profile %(profile)s’s at this weight, is outside this table '
                         '(%(low)s–%(high)s °C).') % {
                    'temperature': number(self.temperature.value_c, 1), 'profile': profile.name,
                    'low': number(cells[0].temperature_c, 1), 'high': number(cells[-1].temperature_c, 1)}
            return _('%(temperature)s °C is outside this table (%(low)s–%(high)s °C).') % {
                'temperature': number(self.temperature.value_c, 1), 'low': number(cells[0].temperature_c, 1),
                'high': number(cells[-1].temperature_c, 1)}
        return ''


def band_range(lower, upper):
    """50–100 g, or from 500 g for a band without an upper end."""
    if upper is None:
        return _('from %(weight)s g') % {'weight': number(lower, 2 if lower % 1 else 0)}
    return _('%(low)s–%(high)s g') % {'low': number(lower, 2 if lower % 1 else 0),
                                     'high': number(upper, 2 if upper % 1 else 0)}


READ = object()     # Policy.basis: the day's temperature by the one rule (measured, a profile's, a stand-in)
# The least the platform owner's limit on a measured temperature's age may be (core.models.RATION_TEMPERATURE_AGE): a
# value younger is never asked about, so a fresh sensor reading costs no read of the setting.
YOUNGEST_TOO_OLD = timedelta(hours=1)


@dataclass(frozen=True)
class Profile:
    """A temperature profile as the plan ahead reads it: its points ((weight g, temperature °C), in weight order) and
    its rule between two of them (SMOOTH or STEP; farm/models/temperature_profile.py)."""
    profile: object
    points: tuple
    between: str = SMOOTH

    def at(self, weight_g):
        """The temperature (°C) the profile gives fish of `weight_g`: `growth.between`, the protocols' own rule; None
        for a profile without points (stored by some other path than its form, which refuses it: never a crash)."""
        return growth.between(self.points, weight_g, self.between == STEP) if self.points else None


@dataclass(frozen=True)
class PlannedTemperature:
    """A temperature a day ahead is planned at, not measured: a temperature profile's at the fish's weight that day. On
    a day of the past or today, a profile's that gives the ration because the measured temperature is too old
    (`measured`: that Temperature, still the Water column's; `after_hours`: the limit it is past, the platform owner's;
    REVIEW-06-08 L8)."""
    value_c: Decimal
    profile: object = None
    measured: object = None
    after_hours: int = None


@dataclass(frozen=True)
class ProfileGap:
    """A temperature profile in force that gives no temperature (it has no points): the plan stops and says so."""
    profile: object

    def why(self):
        return _('The temperature profile %(profile)s has no points: give its points (Operations › Feeding › '
                 'Temperature profiles).') % {'profile': self.profile.name}


@dataclass
class Policy:
    """The assignments, tables and temperatures a walk reads, loaded once (read.policy). `temperature(unit id,
    day)` gives the Temperature of a unit for the ration of that day. `profile_rows` and `profiles` (profile id ->
    Profile): the temperature profiles' rows and points, which the plan ahead reads (`planned_temperature`). Both kinds
    of rows are resolved by the one resolver (farm/feeding/resolve.py). `load_profiles`: () -> (profile_rows, profiles),
    read the first time a day asks a profile (a walk of the past asks one only on a day without a measured temperature).
    `stand_in(batch id)`: the StandIn of a batch, the temperature without a measured one or a profile's."""
    assignments: list
    tables: dict                  # protocol id -> Table
    species: dict                 # batch id -> species id
    temperature: object
    fasting: object = None        # (unit id, day) -> the Fast of a planned harvest or transport, or None
    cleaner: frozenset = frozenset()   # the ids of the batches of a cleaner-fish species
    profile_rows: list = field(default_factory=list)
    profiles: dict = field(default_factory=dict)
    load_profiles: object = None
    stand_in: object = None
    # hours, or () -> hours read the first time a measured temperature is old enough to ask (the platform owner's setting,
    # read once and only then): a measured temperature older gives way to a profile in force (L8); None: never
    too_old: object = None
    # sea.SeaBook: the sea's temperature of the units whose site is fed by it; None: no unit is
    sea: object = None

    def __post_init__(self):
        self._protocols = Resolver(self.assignments, 'protocol',
                                   {pk: table.protocol.species_id for pk, table in self.tables.items()}, self.species)
        self._profiles = None

    def _profile_resolver(self):
        if self._profiles is None:
            if self.load_profiles is not None:
                self.profile_rows, self.profiles = self.load_profiles()
                self.load_profiles = None
            self._profiles = Resolver(self.profile_rows, 'profile',
                                      {pk: found.profile.species_id for pk, found in self.profiles.items()}, self.species)
        return self._profiles

    def recorded(self, assignments, tables, profile_rows, profiles, fasting):
        """The same policy over the rows as they were recorded on a past day (read.as_recorded): the assignments with
        their tables and profiles, and the fasts the plans of then asked. The temperatures and the species stay this
        policy's."""
        return replace(self, assignments=assignments, tables=tables, profile_rows=profile_rows, profiles=profiles,
                       fasting=fasting, load_profiles=None)

    def _too_old_hours(self):
        """The hours after which a measured temperature gives way to a profile (`too_old`), read once."""
        if callable(self.too_old):
            self.too_old = self.too_old()
        return self.too_old

    def resolve(self, unit_id, batch_id, day):
        """(the protocol's assignment row in force, a unit's row of another species read past)."""
        return self._protocols.resolve(unit_id, batch_id, day)

    def planned_temperature(self, unit_id, batch_id, day, weight_g):
        """The PlannedTemperature of a day ahead: the temperature profile in force for the batch in the unit that day
        at the fish's weight; None without one (the plan then holds the unit's measured temperature, and says so); a
        ProfileGap when the profile gives none."""
        row, _skipped = self._profile_resolver().resolve(unit_id, batch_id, day)
        if row is None:
            return None
        found = self.profiles.get(row.profile_id)
        value = found.at(weight_g) if found is not None else None
        if value is None:
            return ProfileGap(found.profile if found is not None else row.profile)
        return PlannedTemperature(value, found.profile)

    def sea_temperature(self, unit_id, day):
        """The SeaTemperature a unit's ration of `day` reads, a NoSeaDay where its site is fed by the sea and has no figure
        for the day, None where the site reads its own measurements."""
        return self.sea.at(unit_id, day) if self.sea is not None else None

    def basis(self, unit_id, batch_id, day, weight_g, beside=False, temperature=READ, fasts=True):
        """The Basis of the ration (`_basis`), with the day's gap in the sea's temperature where it was to be read."""
        found = self._basis(unit_id, batch_id, day, weight_g, beside, temperature, fasts)
        if temperature is READ and not isinstance(found.temperature, SeaTemperature):
            sea = self.sea_temperature(unit_id, day)
            return replace(found, sea_gap=sea) if isinstance(sea, NoSeaDay) else found
        return found

    def _basis(self, unit_id, batch_id, day, weight_g, beside, temperature, fasts):
        """The Basis of the batch's ration in the unit on `day`, for fish of `weight_g` on average. `beside`: the unit
        holds production fish that day, so cleaner fish there are cleaning them (D-1); cleaner fish without production
        fish (a hatchery tank of lumpfish) are that unit's production fish, and a missing table is a gap. `temperature`: the
        one to read the SFR at (the plan ahead: a profile's, or a temperature held); READ: the day's by the one rule, the
        sea's where the site is fed by it (sea.py), the unit's measured temperature, else the profile in force at the
        fish's weight; with neither (or None given), the batch's stand-in (the owner, 2026-12-01). The fast of the day, if one reaches it, is on every basis but cleaner
        fish's without a table of their own, whatever stops the ration: the fast is said whatever the ration's state
        (review 3 of core-fixes-2, F2; projection, read.meal_lines). `fasts` False: the day as it is without a fast,
        which is what the walk credits feed by (projection.feed: growth never depends on a plan's state)."""
        # The fast a planned harvest or transport asks of the day: on a day it covers whole, no ration; on its first day,
        # when it starts inside it, the share of the day before its start (the owner, 2026-12-06).
        fast = self.fasting(unit_id, day) if self.fasting is not None and fasts else None
        until = fast.feeds_until(day) if fast is not None else None
        fasted = {'fast': fast} if until is None else {'fast': fast, 'until': until, 'share': fast.fed_share(day)}
        assignment, skipped = self.resolve(unit_id, batch_id, day)
        if assignment is None:
            if batch_id in self.cleaner and beside:
                # No table of their own (the unit's row, if any, is the production fish's): no ration, no warning.
                return Basis(weight_g, missing=CLEANER_FISH)
            return Basis(weight_g, missing=NO_PROTOCOL, skipped=skipped, **fasted)
        table = self.tables[assignment.protocol_id]
        band = table.band_for(weight_g)
        if band is None:
            return Basis(weight_g, table, assignment, missing=OUTSIDE_BANDS, **fasted)
        if temperature is READ:
            temperature, sea = self.temperature(unit_id, day), self.sea_temperature(unit_id, day)
            if isinstance(sea, NoSeaDay):
                sea = self.sea.held(unit_id, day)
            if sea is not None:
                temperature = replace(sea, measured=temperature)
            elif temperature is None:
                planned = self.planned_temperature(unit_id, batch_id, day, weight_g)
                temperature = planned if isinstance(planned, PlannedTemperature) else None
            elif (self.too_old is not None and temperature.age > YOUNGEST_TOO_OLD
                  and temperature.age > timedelta(hours=self._too_old_hours())):
                # A measured temperature older than the platform owner's limit gives way to a profile in force (REVIEW-06-08
                # L8): a probe dead since the summer no longer feeds the winter. Without one it stays, however old (A11:
                # never a stand-in, which would let feed above the ration grow the fish); the pages say which.
                planned = self.planned_temperature(unit_id, batch_id, day, weight_g)
                if isinstance(planned, PlannedTemperature):
                    temperature = replace(planned, measured=temperature, after_hours=self._too_old_hours())
        if temperature is None and self.stand_in is not None:
            # a profile in force without points is no profile (REVIEW-4 P4-6): the stand-in, the profile named
            planned = self.planned_temperature(unit_id, batch_id, day, weight_g)
            temperature = replace(self.stand_in(batch_id), gap=planned.profile if isinstance(planned, ProfileGap) else None)
        # A fasting day before a planned harvest or transport has no ration; a feeding given anyway grows the fish as
        # on that day without the fast (the walk asks `fasts=False`), and the water's temperature stays on the line
        # (the board's Water column reads it from here: a fasting unit still has water to watch). The first day of a
        # fast that starts inside it is fed until then, its ration the share of the day before it (the owner,
        # 2026-12-06); whether that moment has passed is the board's (projection.ShareDay.stopped), never the day's.
        if fast is not None and until is None:
            return Basis(weight_g, table, assignment, band, temperature, missing=FASTING, fast=fast)
        if temperature is None:
            return Basis(weight_g, table, assignment, band, missing=NO_TEMPERATURE, **fasted)
        sfr = table.sfr_at(weight_g, temperature.value_c)
        if sfr is None:
            # no ration outside the table (Q1: never extrapolated); the feed given is credited up to the nearest column's
            # (8-G1: Basis.credit_sfr_pct)
            return Basis(weight_g, table, assignment, band, temperature, missing=OUTSIDE_TABLE,
                         nearest=table.nearest_sfr(weight_g, temperature.value_c), **fasted)
        return Basis(weight_g, table, assignment, band, temperature, sfr, **fasted)
