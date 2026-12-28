"""Operations › Harvest › Production plans › Growth plan, drawn (farm.harvest.views.production_plan; the owner's question of
2026-11-30, "why are the growth, the mortality and the feed not drawn?"; F:/dev/balik-notes/plan/production-plan/SPEC.md
decisions 5, 10, 12, 17 and 18): the plan a day at a time, and its charts.

`days` is the one reader of the plan a day at a time: the start, then a row per day ahead, every figure rounded as the file
gives it. The file (plan_page.csv_response) writes its rows and the charts draw them, so a chart can never show another
number than the file (a test holds every series against the file's columns).

The charts (core/chartprops.py, drawn by frontend/islands/ui/Charts.tsx), on one time axis on the site's clock:
  - Average weight: the plan (dashed ahead of today), the measured weights as points (how each was measured, and the
    sample, on the pointer), the plan re-anchored at each measured point (forecast.Segment: thin, dashed, from each point
    to the next), the target as a labelled line and the day it is reached marked;
  - Fish (the expected mortality) and Biomass, planned beside the measured counts and the biomass they give;
  - Feed a day (given and eaten, the uneaten feed tinted between them) and Feed to date;
  - FCR (in force, and on the feed given) and Temperature (a line per source: each temperature profile, the measured
    temperature held; a change of source marked).
The fasting days ahead are tinted on the charts of the days. A chart with nothing to draw says why in words."""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.utils import formats
from django.utils.translation import gettext as _

from core import chartprops as C

from .. import words
from ..feeding.fold import PointKind
from ..feeding.growth import fcr_on_feed_given
from ..feeding.ration import SPECIES_OPTIMUM, SeaTemperature, StandIn
from ..models.site import zone_of
from ..templatetags.feeding import celsius, fcr, feed_kg
from ..templatetags.stock import fish, grams, kilos, weight_decimals

START_WORDS = {PointKind.START: words.STOCKED, PointKind.WEIGHING: words.WEIGHED, PointKind.CLOSE: words.HARVESTED_OUT}
COLUMNS = ('date', 'average_weight_g', 'fish', 'biomass_kg', 'feed_kg', 'feed_to_date_kg', 'eaten_kg', 'uneaten_kg',
           'fcr', 'fcr_on_feed_given', 'uneaten_pct', 'temperature_c', 'temperature_source', 'fasting', 'row')
HALF_DAY = 12 * 3600


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT')


def point_label(point):
    """Stocked 06.11.2026, Weighed 16.11.2026."""
    return f'{START_WORDS[point.kind]} {_day(point.day)}'


def how_measured(point):
    """How a measured weight was measured, in words: its source (a stocking has none) and its sample where it has one."""
    how = [point.source.name] if point.source is not None else []
    if point.sample_count:
        how.append(_('%(fish)s fish weighed, %(kilos)s') % {'fish': fish(point.sample_count),
                                                           'kilos': kilos(point.sample_weight_kg)})
    return how


def temperature_source(point):
    """What a planned day's temperature was read from (growth.Point.temperature_from), once for the file, the table and
    the chart: (a key, the chart's words, the table's words, the file's plain words). A temperature profile; a stand-in
    (ration.StandIn: the species' optimum, the default setting; the owner, 2026-12-01); the open sea's, a day's own or the
    last held (ration.SeaTemperature); or measured, held."""
    found = point.temperature_from
    if isinstance(found, SeaTemperature):
        chart = _('Copernicus Marine, held') if found.held else _('Copernicus Marine')
        return 'sea-held' if found.held else 'sea', chart, found.label, found.name
    if isinstance(found, StandIn):
        chart = _('Species optimum') if found.kind == SPECIES_OPTIMUM else _('Default temperature for rations')
        return found.kind, chart, str(found.label), found.name
    if found is not None:
        return f'profile-{found.pk}', _('Temperature profile %(name)s') % {'name': found.name}, found.name, found.name
    return 'held', _('Measured temperature, held'), str(words.MEASURED_HELD), 'measured, held'


# ---- the plan a day at a time -------------------------------------------------------------------------------------
def rounded(value, places):
    """A figure as the file gives it: rounded half up to `places`; None when there is none."""
    return None if value is None else Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Day:
    """A row of the plan: its day, its figures by the file's COLUMNS (a Decimal rounded as the file gives it, a word, or
    None), and the plan's day it is (growth.Point; None for the start)."""
    day: date
    values: dict
    point: object = None

    @property
    def fasting(self):
        return self.values['fasting'] == 'yes'


def days(forecast):
    """The plan of `forecast` (harvest.forecast.Forecast) a day at a time: its start (the weight and the fish then), then
    every day planned. The figures are the file's, rounded as it rounds them; `row` tells the start ('start') from a
    day planned ('planned'): a plan from today has both on today's date."""
    rows = [Day(forecast.start, {
        'date': forecast.start, 'average_weight_g': rounded(forecast.now_g, 4), 'fish': rounded(forecast.fish, 0),
        'biomass_kg': rounded(forecast.now_g * forecast.fish / 1000, 3), 'feed_kg': None, 'feed_to_date_kg': rounded(0, 3),
        'eaten_kg': None, 'uneaten_kg': None, 'fcr': None, 'fcr_on_feed_given': None, 'uneaten_pct': None,
        'temperature_c': None, 'temperature_source': '', 'fasting': '', 'row': 'start'})]
    for point in (forecast.curve.points if forecast.curve is not None else ()):
        fed = not point.fasting
        rows.append(Day(point.day, {
            'date': point.day, 'average_weight_g': rounded(point.weight_g, 4), 'fish': rounded(point.fish, 0),
            'biomass_kg': rounded(point.biomass_kg, 3), 'feed_kg': rounded(point.feed_kg, 3),
            'feed_to_date_kg': rounded(point.feed_to_date_kg, 3), 'eaten_kg': rounded(point.eaten_kg, 3),
            'uneaten_kg': rounded(point.uneaten_kg, 3), 'fcr': rounded(point.fcr, 3),
            'fcr_on_feed_given': rounded(fcr_on_feed_given(point.fcr, point.uneaten_pct) if fed else None, 3),
            'uneaten_pct': rounded(point.uneaten_pct if fed else None, 2), 'temperature_c': rounded(point.temperature_c, 1),
            'temperature_source': temperature_source(point)[3] if fed else '',
            'fasting': '' if fed else 'yes', 'row': 'planned'}, point))
    return rows


# ---- the charts ---------------------------------------------------------------------------------------------------
def x_of(row, zone):
    """Where a row of the plan stands on a time axis: its start at the start of its day (the estimate then, the
    measured weight), a planned day in the middle of its day (its feed is the day's; a plan from today has its start and
    its first planned day on one date)."""
    at = C.moment(row.day, zone)
    return at if row.point is None else at + HALF_DAY


def fasting_spans(days, zone):
    """The tinted stretches of the fasting days: `days` the planned days in order, (day, fasting); each run of fasting
    days one stretch, its whole days."""
    runs, run = [], []
    for day, fasting in days:
        if fasting:
            run.append(day)
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    return [(C.moment(run[0], zone), C.moment(run[-1], zone) + 2 * HALF_DAY, _('Fasting')) for run in runs]


def feed_decimals(values):
    """A feed chart's decimals, as a feed is written (feeding.templatetags.amount): to the gram under a kilogram, two
    decimals from a kilogram up."""
    values = [float(value) for value in values if value is not None]
    return 3 if values and max(values) < 1 else 2


class _Drawing:
    """What every chart of one plan shares: the site's clock, the plan's rows, today, and the words."""

    def __init__(self, found, unit, batch, target_g):
        self.found, self.forecast, self.target_g = found, found.forecast, target_g
        self.zone = zone_of(unit.production_department.site)
        self.rows = days(self.forecast) if self.forecast.planned else []
        self.today = found.today
        self.place = f'{unit.code} · {batch.code}'

    def at(self, day):
        return C.moment(day, self.zone)

    def x(self, row):
        return x_of(row, self.zone)

    def plan(self, column):
        """(moment, figure) of the plan's rows for a column of the file."""
        return [(self.x(row), row.values[column]) for row in self.rows]

    @property
    def ahead(self):
        return self.at(self.today) if self.rows else None

    def spans(self):
        """The fasting days ahead, each run of them one stretch of whole days."""
        return fasting_spans([(row.day, row.fasting) for row in self.rows if row.point is not None], self.zone)

    def today_marker(self):
        return (self.at(self.today), _('Today, %(date)s') % {'date': _day(self.today)}, True)

    def empty(self):
        """What a chart of the days ahead says when no day is planned: that, and why."""
        why = self.forecast.why or (self.forecast.curve.why if self.forecast.curve is not None else '')
        return ' '.join(str(each) for each in (words.NO_DAY_IS_PLANNED, why) if each)

    def caption(self, *more):
        said = [_('Dashed: the plan ahead of today (%(date)s).') % {'date': _day(self.today)}] if self.rows else []
        return ' '.join(str(each) for each in (*said, *more) if each)

    def span_words(self):
        """The fasting days in words, for the chart in words."""
        return ', '.join(f'{_day(row.day)}' for row in self.rows if row.fasting)

    def chart(self, key, title, **parts):
        spans = self.spans() if parts.pop('fasting', False) else ()
        markers = [self.today_marker(), *parts.pop('markers', ())]
        said = list(parts.pop('said', ()))
        if spans:
            said.append((_('Fasting'), self.span_words()))
        return C.chart(key, title, f'{title} · {self.place}', axis=C.time_axis(self.zone, daily=True), spans=spans, markers=markers,
                       ahead=self.ahead, said=said, **parts)


def _first_last(rows, column, write):
    """'60.8 g on 30.11.2026 to 62.3 g on 03.12.2026': a column's figure on the plan's first and last day."""
    if not rows:
        return ''
    return _('%(first)s on %(start)s to %(last)s on %(end)s') % {
        'first': write(rows[0].values[column]), 'start': _day(rows[0].day), 'last': write(rows[-1].values[column]),
        'end': _day(rows[-1].day)}


def _growth(drawing):
    forecast, found, at = drawing.forecast, drawing.found, drawing.at
    measured = [item.point for item in found.measured]
    series = []
    if drawing.rows:
        series.append(C.series('plan', words.PLANNED, 1, 'line', drawing.plan('average_weight_g')))
    if measured:
        series.append(C.series('measured', words.MEASURED, 2, 'points',
                               [(at(point.day), rounded(point.avg_weight_g, 4)) for point in measured],
                               notes=[', '.join([point_label(point), *how_measured(point)]) for point in measured]))
    anchored = [segment for segment in found.segments if segment.forecast.planned]
    dropped = [segment for segment in found.segments if not segment.forecast.planned]
    for segment in anchored:
        series.append(C.series(f'from-{segment.point.day.isoformat()}', words.PLAN_FROM_EACH_MEASURED_POINT, 3, 'thin',
                               [(drawing.x(row), row.values['average_weight_g']) for row in days(segment.forecast)]))
    weights = [float(value) for each in series for _x, value in each['points'] if value is not None]
    target = drawing.target_g
    guides = [(target, _('Target %(target)s') % {'target': grams(target)})] if target is not None else []
    markers = ([(at(forecast.day) + HALF_DAY, _('Target reached on %(date)s') % {'date': _day(forecast.day)}, False)]
               if forecast.reached and drawing.rows else [])
    keys = [C.key(words.PLANNED, 1)] if drawing.rows else []
    keys += [C.key(words.MEASURED, 2, 'points')] if measured else []
    keys += [C.key(words.PLAN_FROM_EACH_MEASURED_POINT, 3, 'thin')] if anchored else []
    said = [(words.PLANNED, _first_last(drawing.rows, 'average_weight_g', grams)),
            (_('Target'), guides[0][1] + (f' · {markers[0][1]}' if markers else f' · {forecast.why}' if forecast.why
                                          else '') if guides else ''),
            (words.MEASURED, '; '.join(f'{point_label(point)}: {grams(point.avg_weight_g)}' for point in measured)),
            (words.PLAN_FROM_EACH_MEASURED_POINT, '; '.join([
                *(_('from %(start)s, %(weight)s on %(date)s') % {
                    'start': point_label(segment.point), 'weight': grams(segment.forecast.curve.end_g),
                    'date': _day(segment.forecast.curve.points[-1].day)} for segment in anchored)]))]
    reads = [_('Thin dashed: the plan made again from each measured weight up to the next one, each day by the protocol '
               'and the temperature profile recorded for it, as the records stand now.')] if anchored else []
    if anchored and found.chosen is not None:
        reads.append(_('The plan from a past start reads the records as they stood that day.'))
    # a segment that cannot run is said on screen, in the caption every reader sees (not only in the chart's words)
    reads += [_('The plan from %(start)s is not drawn: %(why)s') % {
        'start': point_label(segment.point), 'why': segment.forecast.why or segment.forecast.curve.why}
        for segment in dropped]
    return drawing.chart(
        'growth', _('Average weight'), unit='g', value_pattern=C.pattern(_('%(value)s g')),
        decimals=weight_decimals(min(weights)) if weights else 1, series=series, keys=keys, guides=guides,
        markers=markers, said=said, fasting=True, empty=drawing.empty(),
        caption=drawing.caption(*reads))


def _stock(drawing):
    at = drawing.at
    measured = [item.point for item in drawing.found.measured]
    fish_series = [C.series('plan', words.PLANNED, 1, 'line', drawing.plan('fish'))] if drawing.rows else []
    biomass_series = [C.series('plan', words.PLANNED, 1, 'line', drawing.plan('biomass_kg'))] if drawing.rows else []
    if measured:
        fish_series.append(C.series('measured', words.MEASURED, 2, 'points', [(at(p.day), p.fish) for p in measured],
                                    notes=[f'{point_label(p)}: {fish(p.fish)}' for p in measured]))
        biomass_series.append(C.series(
            'measured', words.WORKED_OUT_FROM_THE_MEASURED_WEIGHT, 2, 'hollow',
            [(at(p.day), rounded(p.avg_weight_g * p.fish / 1000, 3)) for p in measured],
            notes=[f'{point_label(p)}: {fish(p.fish)} × {grams(p.avg_weight_g)}' for p in measured]))
    planned = [C.key(words.PLANNED, 1)] if drawing.rows else []
    biomasses = [float(value) for each in biomass_series for _x, value in each['points'] if value is not None]
    return [
        drawing.chart('fish', words.FISH, unit=words.FISH, value_pattern='{}', decimals=0, series=fish_series, span=6,
                      keys=planned + ([C.key(words.MEASURED, 2, 'points')] if measured else []),
                      said=[(words.PLANNED, _first_last(drawing.rows, 'fish', fish))], empty=drawing.empty(),
                      caption=drawing.caption(_('The expected mortality of the protocol lowers the fish, never the '
                                                'average weight.'))),
        drawing.chart('biomass', words.BIOMASS, unit='kg', value_pattern=C.pattern(_('%(value)s kg')),
                      decimals=2 if biomasses and min(biomasses) < 10 else 0, series=biomass_series, span=6,
                      keys=planned + ([C.key(words.WORKED_OUT_FROM_THE_MEASURED_WEIGHT, 2, 'hollow')] if measured else []),
                      said=[(words.PLANNED, _first_last(drawing.rows, 'biomass_kg', kilos))], empty=drawing.empty(),
                      caption=drawing.caption()),
    ]


def _feed(drawing):
    days_ahead = drawing.rows[1:]
    given = [(drawing.x(row), row.values['feed_kg']) for row in days_ahead]
    eaten = [(drawing.x(row), row.values['eaten_kg']) for row in days_ahead]
    decimals = feed_decimals(value for _x, value in given)
    curve = drawing.forecast.curve
    totals = (_('%(given)s given, %(eaten)s eaten, %(uneaten)s uneaten') % {
        'given': feed_kg(curve.feed_kg), 'eaten': feed_kg(curve.eaten_kg), 'uneaten': feed_kg(curve.uneaten_kg)}
        if days_ahead else '')
    return [
        drawing.chart('feed', _('Feed a day'), unit='kg', floor=0, value_pattern=C.pattern(_('%(value)s kg')), decimals=decimals,
                      series=[C.series('given', words.FEED_GIVEN, 1, 'line', given),
                              C.series('eaten', words.EATEN, 2, 'line', eaten)] if days_ahead else [],
                      band=('eaten', 'given', 3, words.UNEATEN) if days_ahead else None, span=6, fasting=True,
                      keys=[C.key(words.FEED_GIVEN, 1), C.key(words.EATEN, 2), C.key(words.UNEATEN, 3, 'band')]
                      if days_ahead else [],
                      said=[(_('Feed over these days'), totals)], empty=drawing.empty(),
                      caption=drawing.caption(_('Tinted between the lines: the feed given and not eaten.'))),
        drawing.chart('feed-to-date', words.FEED_TO_DATE, unit='kg', value_pattern=C.pattern(_('%(value)s kg')),
                      decimals=decimals, series=[C.series('to-date', words.FEED_GIVEN, 1, 'line',
                                                          drawing.plan('feed_to_date_kg'))] if days_ahead else [],
                      span=6, keys=[C.key(words.FEED_GIVEN, 1)] if days_ahead else [],
                      said=[(words.FEED_TO_DATE, _first_last(drawing.rows, 'feed_to_date_kg', feed_kg))],
                      empty=drawing.empty(), caption=drawing.caption()),
    ]


def _source(row):
    """What a day's temperature was read from: (a key, its words); None on the start and on a fasting day (no reading)."""
    if row.point is None or row.fasting:
        return None
    return temperature_source(row.point)[:2]


def _conditions(drawing):
    days_ahead = drawing.rows[1:]
    fcr_series = [C.series('fcr', words.FCR_IN_FORCE, 1, 'line', drawing.plan('fcr')),
                  C.series('fcr-given', words.FCR_ON_FEED_GIVEN, 2, 'line', drawing.plan('fcr_on_feed_given'))] \
        if days_ahead else []
    sources = []                                                # (key, words), in the order first read
    for row in days_ahead:
        source = _source(row)
        if source is not None and source not in sources:
            sources.append(source)
    temperature = [C.series(key, said, min(index + 1, 5), 'line',
                            [(drawing.x(row), row.values['temperature_c'] if _source(row) == (key, said) else None)
                             for row in drawing.rows])
                   for index, (key, said) in enumerate(sources)]
    changes, was = [], None
    for row in days_ahead:
        source = _source(row)
        if source is not None and was is not None and source != was:
            changes.append((drawing.x(row), _('From %(date)s: %(source)s') % {'date': _day(row.day), 'source': source[1]},
                            False))
        if source is not None:
            was = source
    held = drawing.forecast.stale
    return [
        drawing.chart('fcr', _('FCR'), unit='FCR', value_pattern='{}', decimals=2, series=fcr_series, span=6, fasting=True,
                      keys=[C.key(words.FCR_IN_FORCE, 1), C.key(words.FCR_ON_FEED_GIVEN, 2)] if days_ahead else [],
                      said=[(words.FCR_IN_FORCE, _first_last(days_ahead, 'fcr', fcr) if days_ahead and
                             days_ahead[0].values['fcr'] is not None and days_ahead[-1].values['fcr'] is not None
                             else '')],
                      empty=drawing.empty(), caption=drawing.caption(str(words.THE_FCRS))),
        drawing.chart('temperature', words.TEMPERATURE, unit='°C', value_pattern=C.pattern(_('%(value)s °C')), decimals=1,
                      series=temperature, span=6, fasting=True, markers=changes,
                      keys=[C.key(said, min(index + 1, 5)) for index, (_key, said) in enumerate(sources)],
                      said=[(words.TEMPERATURE, '; '.join(
                          f'{said}: {celsius(min(values))}–{celsius(max(values))}' for (key, said) in sources
                          for values in [[row.values['temperature_c'] for row in days_ahead if _source(row) == (key, said)]]
                          if values)), (_('Changes'), '; '.join(label for _x, label, _listed in changes))],
                      empty=drawing.empty(),
                      caption=drawing.caption(_('Each day ahead reads the temperature profile in force at the fish’s '
                                                'weight that day; without one, the unit’s latest measured temperature, '
                                                'held; without either, the species’ optimum temperature, else the '
                                                'default temperature for rations. Where the site reads Copernicus '
                                                'Marine, the days it has come first.'), held)),
    ]


def growth_chart(found, unit, batch, target_g):
    """The average weight's chart of a plan alone (the batch plan's chart of each unit, farm/harvest/batch_plan.py)."""
    return _growth(_Drawing(found, unit, batch, target_g))


def charts(found, unit, batch, target_g):
    """The props of the growth plan's charts (core.chartprops.charts): from the plan `found` (harvest.forecast.Plan, with
    its segments), every series from `days`. Charts of the days line up: they share their time axis's ends."""
    drawing = _Drawing(found, unit, batch, target_g)
    items = [_growth(drawing), *_stock(drawing), *_feed(drawing), *_conditions(drawing)]
    times = [x for item in items for x in item['times']] + [drawing.at(drawing.today)]
    for item in items:
        item['range'] = [min(times), max(times)]
    return C.charts(_('The growth plan drawn: %(place)s') % {'place': drawing.place}, items,
                    _('Point at a chart to read a day’s values.'))
