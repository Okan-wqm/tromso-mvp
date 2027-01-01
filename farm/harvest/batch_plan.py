"""Operations › Harvest › Production plans › Batch plan (farm.harvest.views.batch_plan; the owner, 2026-11-30: "choose a
batch: every tank it is in and its growth by its protocol, so the harvest can be planned", narrowed the same day to
"growth and the feed it will consume, per batch as the tanks it is in"). A read page, both looks from one set of props.

For the batch chosen (`?batch=`, one of the batches in stock), every unit it is in now (stock.read.present), each with
the plan ahead from today's estimate by its own resolved protocol and temperature profile (harvest.forecast.forecasts:
one projection walk for all, the very plan the unit's growth plan page shows from today), the batch's target, the day
it is reached, the expected harvest; and the feed it will consume: a day, to date, and up to the day the target is
reached (the whole horizon without a target), by feed product as the protocol's bands change feeds, per unit and for
the batch. Each unit links to its growth plan and to Plan harvest (the Production plans row's own link,
resources.harvest_plan.share_row). Nothing is worked out here but sums of the plans' own days; nothing is stored.

The charts (core/chartprops.py): every unit's average weight on one chart with the target; the batch's feed a day by
feed product and its feed to date; and a small growth chart per unit (plan_charts' own, without its measured points:
the unit's growth plan has them). Feed stock, run-out and order dates are another page's (wip/feed-plan)."""
from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import chartprops as C, listprops as L, platform

from .. import recording, words
from ..handling import check
from ..models import ProductionPlan, Tank
from ..models.site import zone_of
from ..stock import read as stock_read
from ..templatetags.feeding import celsius, feed_kg
from ..templatetags.stock import fish, grams, percent, weight_decimals
from . import forecast as forecasts, plan_charts

DASH = '–'


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT') if day else DASH


@dataclass(frozen=True)
class FeedUse:
    """A feed product over the days planned: the kilos given, the first and the last day it is given (by any unit)."""
    feed: object
    kg: object
    first: object
    last: object


def feed_uses(points):
    """[FeedUse] of plans' days (growth.Point, of one unit or of several), by the first day each feed is given: its
    kilos summed, its first day the earliest and its last day the latest any of them gives it; a fasting day gives none."""
    found = {}
    for point in points:
        if point.feed is None:
            continue
        was = found.get(point.feed.pk)
        found[point.feed.pk] = FeedUse(point.feed, point.feed_kg, point.day, point.day) if was is None else \
            FeedUse(was.feed, was.kg + point.feed_kg, min(was.first, point.day), max(was.last, point.day))
    return sorted(found.values(), key=lambda use: (use.first, use.feed.name))


@dataclass(frozen=True)
class Part:
    """The batch in one unit: the unit, its stock.read BatchShare, its Forecast, and its row of Production plans (the
    links to its growth plan and to Plan harvest)."""
    unit: object
    share: object
    forecast: object
    row: dict
    departure: object = None      # the planned transport that brings the fish (forecast.Departure): not in the unit yet

    @property
    def key(self):
        return f'{self.unit.pk}-{self.departure.item.pk}' if self.departure is not None else str(self.unit.pk)

    @property
    def label(self):
        if self.departure is None:
            return self.unit.code
        return _('%(unit)s from %(date)s') % {'unit': self.unit.code, 'date': _day(self.departure.day)}

    @property
    def points(self):
        return self.forecast.curve.points if self.forecast.curve is not None else ()

    @property
    def why(self):
        return self.forecast.why or (self.forecast.curve.why if self.forecast.curve is not None else '')

    def covers(self):
        """What its feed planned covers, in words: to the target on a day, up to the day its plan stops and why, none
        planned and why, or the horizon."""
        points, forecast = self.points, self.forecast
        if forecast.reached and not points:
            return _('at the target already')
        if forecast.at_target_already:
            return _('at the target already: today only')
        if forecast.reached:
            return _('to the target on %(date)s') % {'date': _day(forecast.day)}
        if not points:
            return _('none planned: %(why)s') % {'why': self.why}
        if forecast.curve.emptied is not None:
            return _('up to %(date)s, when the last of its fish are planned to leave') % {'date': _day(points[-1].day)}
        if forecast.curve.why:
            return _('up to %(date)s, where its plan stops: %(why)s') % {'date': _day(points[-1].day), 'why': self.why}
        return _('over all the days planned, to %(date)s') % {'date': _day(points[-1].day)}


def batches():
    """The batches in stock (the page's choice), by code: the stock's own readers (stock.read)."""
    return sorted(stock_read.batches_of(stock_read.batches_in_stock()).values(), key=lambda batch: batch.code)


def parts(request, batch):
    """(Part of each unit the batch is in now, by unit code; its production plan or None)."""
    from ..resources.harvest_plan import _plan_date, share_row
    units = list(Tank.objects.filter(pk__in=stock_read.fish_of_batch(batch.pk))
                 .select_related('production_department__site').order_by('code'))
    stock = stock_read.stock_of(units)
    shares = [(unit, share) for unit in units for share in (stock[unit.pk].counted if unit.pk in stock else ())
              if share.batch.pk == batch.pk]
    plan = ProductionPlan.objects.filter(batch=batch).first()
    found = forecasts.forecasts(shares, {batch.pk: plan.target_weight_g} if plan is not None else {},
                                untargeted_days=platform.plan_horizon_days())
    held = check.holding_of([unit for unit, _share in shares])
    earliest = check.earliest_of([(unit, batch) for unit, _share in shares], holding=held)
    made = []
    for unit, share in shares:
        planned = found.get((unit.pk, batch.pk))
        if planned is None:
            continue
        row = share_row(request, unit, share, plan, None, None if held is None else held[unit.pk],
                        earliest[(unit.pk, batch.pk)])
        row['forecast'] = planned
        made.append(Part(unit, share, planned, _plan_date(row)))
        # the fish of its planned transports, in the units they go to (11-G6)
        made += [Part(arrival.unit, None, arrival.forecast, {}, arrival.departure) for arrival in planned.arrivals]
    return made, plan


LOOKS = ('line', 'dashed', 'dotted')     # a colour's looks: five colours in each, so fifteen lines told apart


def _colour(index, offset=0):
    """A unit's or a feed's colour (1–5 in order, the feeds from another colour than the first unit's) and its style:
    the first five plain, the next five dashed, the next five dotted; from the sixteenth on the looks come again (the
    chart says so: the cards give each unit)."""
    return (index + offset) % 5 + 1, LOOKS[index // 5 % len(LOOKS)]


def _reached(part):
    planned = part.forecast
    if planned.reached:
        return _day(planned.day)
    return str(planned.why) or DASH


def _feed_days(made):
    """{day: {feed id: kg}} of the units' planned days, and {feed id: feed}, and the days every unit planned fasts. A unit
    fasting is given 0 of the feed it was given before, or, fasting before it is given any (its first planned day: a
    harvest or transport tomorrow), of the feed it is given next: its feed of the days around the fast, so a feed's line
    falls to 0 there; a feed no unit is given on a day has no value that day (a break, never a line drawn across)."""
    given, feeds, fasting = defaultdict(dict), {}, defaultdict(list)
    for part in made:
        current = next((point.feed for point in part.points if point.feed is not None), None)
        for point in part.points:
            fasting[point.day].append(point.fasting)
            feed = point.feed or (current if point.fasting else None)
            if feed is None:
                continue
            current = feed
            feeds.setdefault(feed.pk, feed)
            given[point.day][feed.pk] = given[point.day].get(feed.pk, 0) + point.feed_kg
    return given, feeds, sorted((day, all(each)) for day, each in fasting.items())


MAX_SMALL = 12          # the units drawn one by one; every unit is on the units' chart and in the table


def charts(batch, made, plan):
    """The page's charts: the units' growth on one chart, the batch's feed a day by feed and to date, a growth chart per
    unit (plan_charts, the first MAX_SMALL)."""
    if not made:
        return None
    zone = zone_of(made[0].unit.production_department.site)

    def at(day):
        return C.moment(day, zone)

    target = plan.target_weight_g if plan is not None else None
    units, keys, markers, weights = [], [], [], []
    for index, part in enumerate(made):
        colour, style = _colour(index)
        rows = plan_charts.days(part.forecast) if part.forecast.planned else []
        units.append(C.series(f'unit-{part.key}', part.label, colour, style,
                              [(plan_charts.x_of(row, zone), row.values['average_weight_g']) for row in rows]))
        weights += [float(row.values['average_weight_g']) for row in rows]
        keys.append(C.key(part.label, colour, style))
        if part.forecast.reached and rows:
            markers.append((at(part.forecast.day) + plan_charts.HALF_DAY, _('%(unit)s reaches the target on %(date)s') % {
                'unit': part.label, 'date': _day(part.forecast.day)}, False))
    guides = [(target, _('Target %(target)s') % {'target': grams(target)})] if target is not None else []
    place = f'{batch.code}'
    empty = str(words.NO_DAY_IS_PLANNED)
    more = (_('Every unit is on this chart; the first %(count)d are drawn one by one below.') % {'count': MAX_SMALL}
            if len(made) > MAX_SMALL else '')
    repeat = (_('From the 16th unit on, the lines repeat: the cards give each unit.')
              if len(made) > 5 * len(LOOKS) else '')
    growth = C.chart('units', _('Average weight by unit'), f"{_('Average weight by unit')} · {place}",
                     axis=C.time_axis(zone, daily=True), unit='g', value_pattern=C.pattern(_('%(value)s g')),
                     decimals=weight_decimals(min(weights)) if weights else 1, series=units, keys=keys, guides=guides,
                     markers=markers, empty=empty,
                     said=[(part.label, f'{grams(part.forecast.now_g)} → {_reached(part)}') for part in made],
                     caption=' '.join(each for each in (
                         str(_('Every line is the plan ahead from today’s estimate, by the protocol and the temperature '
                               'profile in force for the batch in that unit; without one, the unit’s measured '
                               'temperature, held; without either, the species’ optimum or the default temperature '
                               'for rations (each unit’s card says which).')), str(more), str(repeat)) if each))
    # the batch's feed a day by feed product, and to date: the sums of the units' own days
    given, feeds, fasting = _feed_days(made)
    days = [day for day, _all in fasting]
    feed_series, feed_keys, feed_said = [], [], []
    for index, (pk, feed) in enumerate(feeds.items()):
        colour, style = _colour(index, offset=2)
        values = [(day, given[day].get(pk)) for day in days]
        feed_series.append(C.series(f'feed-{pk}', feed.name, colour, style,
                                    [(at(day) + plan_charts.HALF_DAY, plan_charts.rounded(kg, 3)) for day, kg in values]))
        feed_keys.append(C.key(feed.name, colour, style))
        fed = [(day, kg) for day, kg in values if kg]
        if fed:
            peak = max(fed, key=lambda item: item[1])
            feed_said.append(_('%(feed)s: from %(first)s to %(last)s, most on %(peak)s (%(kilos)s)') % {
                'feed': feed.name, 'first': _day(fed[0][0]), 'last': _day(fed[-1][0]), 'peak': _day(peak[0]),
                'kilos': feed_kg(peak[1])})
    start = min(part.forecast.start for part in made)
    to_date, running = [(at(start), plan_charts.rounded(0, 3))] if days else [], 0
    for day in days:
        running += sum(given[day].values(), 0)
        to_date.append((at(day) + plan_charts.HALF_DAY, plan_charts.rounded(running, 3)))
    spans = plan_charts.fasting_spans(fasting, zone)
    feed = C.chart('batch-feed', _('Feed a day by feed, the batch'), f"{_('Feed a day by feed, the batch')} · {place}",
                   axis=C.time_axis(zone, daily=True), unit='kg', floor=0, value_pattern=C.pattern(_('%(value)s kg')),
                   decimals=plan_charts.feed_decimals(kg for each in given.values() for kg in each.values()),
                   series=feed_series, keys=feed_keys, span=6, empty=empty, spans=spans,
                   said=[(_('Feed by feed'), '; '.join(feed_said)),
                         (_('Fasting'), ', '.join(_day(day) for day, all_fast in fasting if all_fast))],
                   caption=_('Each day ahead, the feed of the protocol’s band at the fish’s weight in every unit, '
                             'added up per feed product; a fasting day gives none, and a feed no unit is given that day '
                             'has no value. Tinted: the days every unit fasts.'))
    to_date_chart = C.chart('batch-feed-to-date', _('Feed to date, the batch'), f"{_('Feed to date, the batch')} · {place}",
                            axis=C.time_axis(zone, daily=True), unit='kg', value_pattern=C.pattern(_('%(value)s kg')),
                            decimals=plan_charts.feed_decimals(value for _x, value in to_date), spans=spans,
                            series=[C.series('to-date', words.FEED_GIVEN, 1, 'line', to_date)] if to_date else [],
                            keys=[C.key(words.FEED_GIVEN, 1)] if to_date else [], span=6, empty=empty,
                            said=[(words.FEED_TO_DATE, feed_kg(running) if to_date else '')],
                            caption=_('From today, up to the day each unit reaches the target, or its plan stops; '
                                      'without a target, all the days planned (the table says each unit’s).'))
    small = []
    for part in made[:MAX_SMALL]:
        drawn = plan_charts.growth_chart(forecasts.Plan(part.forecast, (), None, part.forecast.start, batch), part.unit,
                                         batch, target)
        small.append({**drawn, 'key': f'growth-{part.key}', 'span': 6, 'title': part.label})
    items = [growth, feed, to_date_chart, *small]
    times = [x for item in items for x in item['times']]
    for item in items:
        if times:
            item['range'] = [min(times), max(times)]
    return C.charts(_('The batch plan drawn: %(batch)s') % {'batch': batch.code}, items,
                    _('Point at a chart to read a day’s values.'))


def _days(use):
    """A feed's days, first to last, in one cell (a phone reads it without a sideways scroll: it wraps after the dash)."""
    return _day(use.first) if use.first == use.last else f'{_day(use.first)}–{_day(use.last)}'


def _uses_cell(part, outside=''):
    """A unit's feed planned: what it covers, each feed, the temperature profiles its days read, and a plan read at a
    stand-in temperature as a warning (REVIEW-5 P5-2). `outside`: the days its estimate fed outside the table, as said
    to the reader (forecast.outside_words)."""
    forecast = part.forecast
    uses = feed_uses(part.points)
    # its temperatures' sources (REVIEW-6 L-2): the profiles, a measured temperature held, and a warning for a stand-in or
    # for a held temperature that is not fresh (as the growth plan and the Production plans list say them)
    sources = [_('temperature profile %(profile)s') % {'profile': profile.name} for profile in forecast.profiles]
    if forecast.held is not None:
        sources.append(f'{celsius(forecast.temperature_c)}, {words.MEASURED_HELD}')
    if forecast.today_at is not None:
        sources.append(f"{celsius(forecast.today_at.value_c)}, {_('measured')}")
    note = forecast.stand_in_note or str(forecast.stale)
    # the estimate the unit's plan starts from counted feed given outside the table (8-G1)
    outside = [outside] if outside else []
    return L.cell(feed_kg(sum((use.kg for use in uses), 0)) if uses else DASH, sub=[part.covers(), *(
        _('%(feed)s: %(kilos)s, %(first)s–%(last)s') % {'feed': use.feed.name, 'kilos': feed_kg(use.kg),
                                                       'first': _day(use.first), 'last': _day(use.last)}
        for use in uses), *sources, *forecast.departures_said, *outside], alert=L.chip('warning', note) if note else None)


def _at_stand_in(made):
    """{feed id: kg} of the batch's feed planned on days read at a stand-in temperature (nothing measured, no profile)."""
    from ..feeding.ration import StandIn
    found = defaultdict(lambda: 0)
    for part in made:
        for point in part.points:
            if point.feed is not None and isinstance(point.temperature_from, StandIn):
                found[point.feed.pk] += point.feed_kg
    return found


def _covers(made, plan):
    """What the batch's feed planned covers, in words: to the target in so many of its units, or the horizon, and each
    unit that is not counted to its target, what it is counted to and why."""
    said = (_('to the target in %(reached)d of %(units)d units') % {
        'reached': sum(1 for part in made if part.forecast.reached and part.points), 'units': len(made)}
        if plan is not None else _('over all the days planned'))
    short = [part for part in made if not (part.forecast.reached and part.points)
             and (plan is not None or not part.points or part.forecast.curve.why)]
    return '; '.join([str(said), *(f'{part.label}: {part.covers()}' for part in short)])


def survival_said(life):
    """The batch's survival since it was stocked, in every unit (7-G2: stock.read.BatchLife), in words: since the takeover
    for an opening balance; not shown, with why, when part of the batch is hidden from the person; '' when not read."""
    if life is None:
        return ''
    if not life.seen:
        return _('Batch survival: not shown, part of the batch is in confidential work.')
    said = (_('Batch survival since the takeover on %(date)s: %(percent)s') if life.opening else
            _('Batch survival since its stocking on %(date)s: %(percent)s'))
    return said % {'date': _day(life.since), 'percent': percent(life.survival, 1)}


def props(request, context):
    """The page's props, once for both looks: the batch chosen (a filter of the toolbar), the lines that say the batch in
    total, a card per unit (a phone reads every figure of it), the feed by feed product of the batch (a section), and
    the charts."""
    batch, made, plan = context['batch'], context['parts'], context['plan']
    choices = [('', str(words.CHOOSE_A_BATCH)), *((each.pk, f'{each.code} · {each.species.shown_name}')
                                                  for each in context['batches'])]
    filters = [L.choice('batch', str(words.BATCH), batch.pk if batch else '', choices)]
    columns = [L.column('unit', str(words.UNIT)), L.column('fish', str(words.FISH), numeric=True),
               L.column('now', str(words.ESTIMATED_NOW), numeric=True),
               L.column('reached', str(words.TARGET_REACHED_ON)), L.column('expected', str(words.EXPECTED_HARVEST)),
               L.column('feed', str(words.FEED_PLANNED), numeric=True)]
    rows, lines, sections = [], [], []
    # the days fed outside the table as said to the reader (REVIEW-2 of core-fixes-4+5, pre-landing M1): one question
    said = forecasts.outside_words(request.user, [part.forecast for part in made])
    for part, outside in zip(made, said):
        actions = ([L.link(part.row['growth_url'], str(words.GROWTH_PLAN), 'chart-line', labelled=True)]
                   if part.departure is None else [])
        if part.row.get('plan_harvest_url'):
            actions.append(L.link(part.row['plan_harvest_url'], str(words.PLAN_HARVEST), 'calendar', labelled=True))
        rows.append(L.row(f'unit-{part.key}', {
            'unit': L.cell(part.label, strong=True, sub=[str(part.unit.production_department)]),
            'fish': L.cell(fish(part.share.count if part.share is not None else round(part.forecast.fish))), 'now': L.cell(grams(part.forecast.now_g)),
            'reached': L.cell(_reached(part)), 'expected': L.cell(_day(part.row.get('expected'))),
            'feed': _uses_cell(part, outside)}, actions))
    if batch is not None and made:
        here = [part for part in made if part.departure is None]
        count = sum(part.share.count for part in here)
        lines.append(ngettext('%(batch)s is in %(units)d unit with %(fish)s fish.',
                              '%(batch)s is in %(units)d units with %(fish)s fish.', len(here)) % {
            'batch': batch.code, 'units': len(here), 'fish': fish(count)})
        lines[-1] = ' '.join(filter(None, [lines[-1], survival_said(made[0].share.batch_life)]))
        if plan is None:
            lines.append(str(words.NO_TARGET_ALL_THE_DAYS))
        else:
            reached = [part.forecast.day for part in made if part.forecast.reached]
            lines.append(_('Target %(target)s: reached in %(reached)d of %(units)d units, the first on %(first)s, '
                           'the last on %(last)s.') % {
                'target': grams(plan.target_weight_g), 'reached': len(reached), 'units': len(made),
                'first': _day(min(reached)) if reached else DASH, 'last': _day(max(reached)) if reached else DASH})
        uses = feed_uses(point for part in made for point in part.points)
        lines[-1] += ' ' + _('Feed the batch will consume: %(kilos)s, %(covers)s.') % {
            'kilos': feed_kg(sum((use.kg for use in uses), 0)), 'covers': _covers(made, plan)}
        at_stand_in = _at_stand_in(made)
        sections.append(L.section('feeds', words.FEED_BY_FEED_THE_BATCH, [
            L.column('feed', str(words.FEED)), L.column('kg', str(words.FEED_PLANNED), numeric=True),
            L.column('days', str(words.DAYS))], [
            L.row(f'feed-{use.feed.pk}', {'feed': L.cell(use.feed.name, strong=True), 'kg': L.cell(feed_kg(use.kg), sub=[
                _('%(kilos)s at a stand-in temperature') % {'kilos': feed_kg(at_stand_in[use.feed.pk])}
                if at_stand_in.get(use.feed.pk) else '']), 'days': L.cell(_days(use))})
            for use in uses], lines=[] if uses else [str(words.NO_DAY_IS_PLANNED)]))
    empty = str(words.CHOOSE_A_BATCH) if batch is None else str(words.THE_BATCH_IS_IN_NO_UNIT_NOW)
    # the units planned at a stand-in temperature, as a warning above the page (REVIEW-6 N-2)
    standing_in = [part.label for part in made if part.forecast.stand_in is not None] if batch is not None else []
    warned = [L.notice('stand-in', 'warning', _('No water temperature is measured in %(units)s: the plan uses a stand-in.') % {
        'units': ', '.join(standing_in)}, link=recording.KINDS['water'].offered(request.user))] if standing_in else []
    back = (reverse('farm:productionplan_list') + (f'?{urlencode({"batch": batch.pk})}' if batch else ''), _('Production plans'))
    return L.page_props(request, label=context['title'], columns=columns, rows=rows, filters=filters, notices=warned,
                        how=[*L.hows(words.BATCH_PLAN_HOW), *L.hows(words.PLANS_HOW[:2])],
                        foot=[L.foot(_('The target weight and the plan of every unit:'), back)], lines=lines, empty=empty, sections=sections, cards=L.cards(),
                        charts=charts(batch, made, plan) if batch is not None else None)
