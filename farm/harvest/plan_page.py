"""Operations › Harvest › Production plans › Growth plan (farm.harvest.views.production_plan): what the page of a
batch's plan says, once for both looks, and the plan as a file.

The page is the shared list page's props (core/listprops.py): the classic template (farm/production_plan.html) draws
the same props the new look's island draws, so the two looks cannot say different things. Its parts: where the plan
starts (today's estimate, or a measured point: link tabs), the lines above (the target and its day, the feed, the
economic FCR, the temperature read, the rules), the measured points beside the plan (a section), and the plan a week at
a time (the table), and the plan drawn (`charts`, farm/harvest/plan_charts.py). Every figure is farm/harvest/forecast.py's:
nothing is worked out here but the economic FCR of a day, by the growth rule's own function. The file writes the rows of
plan_charts.days, the one reader the charts draw too."""
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from django.utils import formats
from django.utils.translation import gettext as _

from core import csvfile, listprops as L

from .. import recording, words
from ..feeding.fold import PointKind
from ..feeding.growth import fcr_on_feed_given
from ..templatetags.feeding import celsius, difference, fcr, feed_kg
from ..templatetags.stock import fish, grams, kilos
from ..feeding.ration import SPECIES_OPTIMUM, ProfileGap, StandIn
from . import forecast as forecast_module
from .plan_charts import COLUMNS, charts, days, how_measured, point_label, temperature_source

DASH = '–'


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT')


def _differences(grams_off, percent_off):
    return f'{difference(grams_off, 1)} g · {difference(percent_off, 1)} %'


def _measured_row(item):
    """A measured point beside the estimate it replaced (a weighing's correction) and beside the plan from the chosen
    start: the differences in g and %, the realised bFCR since the previous point against the expected FCR."""
    point, correction = item.point, item.point.correction
    how = how_measured(point)
    estimated = planned = rates = L.cell(DASH)
    if correction is not None:
        estimated = L.cell(grams(correction.estimated_g),
                           sub=[_differences(correction.difference_g, correction.difference_pct)])
        if correction.realised_fcr or correction.expected_fcr:
            rates = L.cell(f'{fcr(correction.realised_fcr)} · {fcr(correction.expected_fcr)}')
    if item.planned_g is not None:
        planned = L.cell(grams(item.planned_g), sub=[_differences(item.difference_g, item.difference_pct)])
    return L.row(f'measured-{point.day.isoformat()}-{point.kind}', {
        'date': L.cell(point_label(point)), 'measured': L.cell(grams(point.avg_weight_g), strong=True, sub=how),
        'fish': L.cell(fish(point.fish)), 'estimated': estimated, 'planned': planned, 'fcr': rates})


def temperature_from(point):
    """What a day's temperature was read from: the temperature profile's name, or measured and held ('' on a fasting
    day, which reads none)."""
    if point.fasting:
        return ''
    return temperature_source(point)[2]


def _plan_row(point):
    if point.fasting:
        rate = L.cell(DASH, sub=[str(words.FASTING_DAY)])
    else:
        rate = L.cell(fcr(point.fcr),
                      sub=[f'{words.FCR_ON_FEED_GIVEN} {fcr(fcr_on_feed_given(point.fcr, point.uneaten_pct))}'])
    return L.row(f'day-{point.day.isoformat()}', {
        'date': L.cell(_day(point.day)), 'weight': L.cell(grams(point.weight_g), strong=True),
        'fish': L.cell(fish(point.fish)), 'biomass': L.cell(kilos(point.biomass_kg)),
        'feed': L.cell(feed_kg(point.feed_kg)), 'to_date': L.cell(feed_kg(point.feed_to_date_kg)),
        'eaten': L.cell(feed_kg(point.eaten_kg)), 'uneaten': L.cell(feed_kg(point.uneaten_kg)), 'fcr': rate,
        'temperature': L.cell(celsius(point.temperature_c), sub=[temperature_from(point)])})


def lines(unit, batch, target_g, found):
    """What a growth plan says over its tables, in figures: where it starts and the day the target is reached (or why not), then the
    feed and the FCRs of the days planned."""
    forecast, curve = found.forecast, found.forecast.curve
    start = point_label(found.chosen) if found.chosen is not None else str(words.TODAYS_ESTIMATE)
    said = [_('%(unit)s · %(batch)s: %(fish)s fish at %(weight)s on %(date)s (%(start)s).') % {
        'unit': unit.code, 'batch': batch.code, 'fish': fish(forecast.fish), 'weight': grams(forecast.now_g),
        'date': _day(forecast.start), 'start': start}]
    if target_g is None:
        said.append(_('No target weight is set: the plan runs %(days)d days from today, today the first.') % {
            'days': forecast.horizon_days} if found.chosen is None else
            _('No target weight is set: the plan runs %(days)d days after %(date)s.') % {
                'days': forecast.horizon_days, 'date': _day(forecast.start)})
    elif forecast.reached:
        said.append(_('Target %(target)s: reached on %(date)s.') % {'target': grams(target_g),
                                                                   'date': _day(forecast.day)})
    else:
        said.append(_('Target %(target)s: %(why)s') % {'target': grams(target_g), 'why': forecast.why})
    if target_g is None and curve.why:
        said.append(curve.why)
    feed = _('Feed over these days: %(feed)s given, %(eaten)s eaten, %(uneaten)s uneaten; FCR on feed given of '
             'the period %(fcr)s, economic FCR %(efcr)s; %(fish)s fish and %(biomass)s at the end.') % {
        'feed': feed_kg(curve.feed_kg), 'eaten': feed_kg(curve.eaten_kg), 'uneaten': feed_kg(curve.uneaten_kg),
        'fcr': fcr(curve.fcr_on_feed_given), 'efcr': fcr(curve.economic_fcr), 'fish': fish(curve.end_fish),
        'biomass': kilos(curve.end_g * curve.end_fish / 1000)} if forecast.planned else ''
    return [' '.join(map(str, said)), feed]


def how(found):
    """What explains a growth plan (core.listprops.how): what its temperature was read from, what it knew on its first day, the fish
    that leave by then, and the rules it follows."""
    forecast, curve = found.forecast, found.forecast.curve
    read = []
    points = curve.points if curve is not None else ()
    tomorrow = points[1].temperature_from if len(points) > 1 else None
    if (found.chosen is None and points and points[0].temperature_from is None and not points[0].fasting
            and tomorrow is not None and not isinstance(tomorrow, StandIn)):
        read.append(_('Today at the unit’s measured temperature, as the meal board feeds it; from tomorrow, the '
                      'temperature profile’s.'))
    stand_in = forecast.stand_in
    if forecast.planned:
        for profile in forecast.profiles:  # each read on some day ahead
            read.append(_('The temperature of a day is the temperature profile %(profile)s at the fish’s weight that '
                          'day.') % {'profile': profile.name})
        if forecast.held is not None:
            read.append(_('Every day without a temperature profile at %(temperature)s, the unit’s latest measured '
                          'temperature at the start, held.') % {'temperature': celsius(forecast.temperature_c)})
        if forecast.today_at is not None:
            read.append(_('Today at the unit’s measured %(temperature)s, as the meal board feeds it.') % {
                'temperature': celsius(forecast.today_at.value_c)})
        if stand_in is not None and stand_in.kind == SPECIES_OPTIMUM:
            read.append(_('Every day without a temperature profile or a measured temperature at %(temperature)s, the '
                          'species’ optimum temperature.') % {'temperature': celsius(stand_in.value_c)})
        elif stand_in is not None:
            read.append(_('Every day without a temperature profile or a measured temperature at %(temperature)s, the '
                          'default temperature for rations (Platform settings).') % {
                'temperature': celsius(stand_in.value_c)})
    read += [ProfileGap(profile).why() for profile in forecast.gaps]     # a profile in force without points, read past
    then = []
    if forecast.as_recorded:
        then.append(_('The plan as it stood on %(date)s: the assignments recorded by then (%(tables)s) and the '
                      'temperature measured by then; nothing assigned or measured since counts in it.') % {
            'date': _day(forecast.start),
            'tables': ', '.join(each.name for each in (*forecast.protocols, *forecast.profiles)) or '–'})
        if stand_in is not None:                        # REVIEW-4 P4-3: the stand-in is today's, not as it stood
            then.append((_('Its days without a temperature measured by then or a temperature profile read the species’ '
                           'optimum temperature as it is today, %(temperature)s.') if stand_in.kind == SPECIES_OPTIMUM else
                         _('Its days without a temperature measured by then or a temperature profile read the default '
                           'temperature for rations as it is today, %(temperature)s.')) % {
                'temperature': celsius(stand_in.value_c)})
    if forecast.history_from is not None:
        then.append(_('The rows are kept as they were since %(date)s: for a start before it, a row reads as it was '
                      'on %(date)s, with the first and last days the activity log gave it.') % {
            'date': _day(forecast.history_from)})
    return [L.how('', title, items=items) for title, items in (
        (_('The temperature of the plan'), read), (_('What the plan knew'), then),
        (_('Fish planned to leave'), forecast.departures_said)) if items] + L.hows(     # the fish open plans take away (11-G6)
            words.GROWTH_PLAN_FROM_A_PAST_DAY_HOW if forecast.as_recorded else words.GROWTH_PLAN_HOW)


def props(request, context):
    """The page's props from the view's context: the starts as link tabs, the lines, the measured points beside the plan
    as a section, the plan a week at a time, and the links to the file and back to the list."""
    found, forecast = context['plan'], context['plan'].forecast
    starts = [(context['url'], str(words.TODAYS_ESTIMATE), None, found.chosen is None)] + [
        (f"{context['url']}?{urlencode({'from': item.point.day.isoformat()})}", point_label(item.point), None,
         found.chosen is not None and found.chosen.day == item.point.day)
        for item in found.measured if item.point.day < found.today and item.point.kind != PointKind.CLOSE]
    measured = L.section('measured', words.MEASURED_AGAINST_THE_PLAN, [
        L.column('date', str(words.DATE)), L.column('measured', str(words.MEASURED), numeric=True),
        L.column('fish', str(words.FISH), numeric=True),
        L.column('estimated', str(words.ESTIMATED_BEFORE_IT), numeric=True),
        L.column('planned', str(words.PLANNED_THAT_DAY), numeric=True),
        L.column('fcr', str(words.FCR_REALISED_EXPECTED), numeric=True)],
        [_measured_row(item) for item in found.measured],
        lines=[] if found.measured else [str(words.NO_MEASURED_POINT_YET)])
    columns = [L.column('date', str(words.DATE)), L.column('weight', str(words.AVG_WEIGHT), numeric=True),
               L.column('fish', str(words.FISH), numeric=True), L.column('biomass', str(words.BIOMASS), numeric=True),
               L.column('feed', str(words.FEED_THAT_DAY), numeric=True),
               L.column('to_date', str(words.FEED_TO_DATE), numeric=True),
               L.column('eaten', str(words.EATEN), numeric=True), L.column('uneaten', str(words.UNEATEN), numeric=True),
               L.column('fcr', str(words.FCR_IN_FORCE), numeric=True, help=words.FCR_IN_FORCE_HELP),
               L.column('temperature', str(words.TEMPERATURE), numeric=True)]
    notices = []
    # a plan read at a stand-in temperature (REVIEW-5), or at a measured one that is no longer fresh, is a warning
    if doubt := forecast.stand_in_note or forecast.stale:
        notices.append(L.notice('stand-in', 'warning', doubt, link=recording.KINDS['water'].offered(request.user, context['unit'])))
    # the estimate it starts from counted feed outside the table (8-G1), said to the reader (pre-landing M1)
    [outside] = forecast_module.outside_words(request.user, [forecast])
    if outside:
        notices.append(L.notice('outside-table', 'warning', outside))
    return L.page_props(request, label=context['title'], tabs=L.tabs(str(words.PLAN_FROM), starts), columns=columns,
                        rows=[_plan_row(point) for point in forecast.weekly()], notices=notices,
                        lines=lines(context['unit'], context['batch'], context['target_g'], found), how=how(found),
                        foot=[L.foot(words.THE_TABLE_SHOWS_ONE_DAY_A_WEEK, (context['csv_url'], words.DOWNLOAD_EVERY_DAY_CSV),
                                     (context['excel_url'], words.FOR_EXCEL), (context['back_url'], _('Production plans')))],
                        empty=str(words.NO_DAY_IS_PLANNED), sections=[measured],
                        across=True, charts=charts(found, context['unit'], context['batch'], context['target_g']))


# ---- the file -------------------------------------------------------------------------------------------
def _plain(value):
    """A cell of the file: a figure with a decimal point and no grouping (rounded by plan_charts.days), an ISO date, a
    word; empty when there is none."""
    if value is None:
        return ''
    if isinstance(value, Decimal):
        return f'{value:f}'
    return value.isoformat() if isinstance(value, date) else str(value)


def file_response(unit, batch, found, excel=False):
    """Every day of a growth plan as a file: the start, then a row per day ahead. Its column names are English, for a program
    and for a person; `excel`, the one a spreadsheet of the reader's language opens (core.csvfile.answer)."""
    rows = [[_plain(row.values[column]) for column in COLUMNS] for row in days(found.forecast)]
    return csvfile.answer([COLUMNS, *rows], f'growth-plan-{unit.code}-{batch.code}', excel)
