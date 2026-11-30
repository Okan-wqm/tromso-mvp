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

from core import chartprops as C, listprops as L

from .. import words
from ..models import Batch, ProductionPlan, Tank
from ..models.site import zone_of
from ..stock import read as stock_read
from ..templatetags.feeding import feed_kg
from ..templatetags.stock import fish, grams, weight_decimals
from . import forecast as forecasts, plan_charts

DASH = '—'


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT') if day else DASH


@dataclass(frozen=True)
class FeedUse:
    """A feed product over the days planned: the kilos given, the first and the last day it is given."""
    feed: object
    kg: object
    first: object
    last: object


def feed_uses(points):
    """[FeedUse] of a plan's days (growth.Point), in the order the feeds are first given; a fasting day gives none."""
    found = {}
    for point in points:
        if point.feed is None:
            continue
        was = found.get(point.feed.pk)
        found[point.feed.pk] = FeedUse(point.feed, point.feed_kg, point.day, point.day) if was is None else \
            FeedUse(was.feed, was.kg + point.feed_kg, was.first, point.day)
    return list(found.values())


@dataclass(frozen=True)
class Part:
    """The batch in one unit: the unit, its stock.read BatchShare, its Forecast, and its row of Production plans (the
    links to its growth plan and to Plan harvest)."""
    unit: object
    share: object
    forecast: object
    row: dict

    @property
    def points(self):
        return self.forecast.curve.points if self.forecast.curve is not None else ()


def batches():
    """The batches in stock (the page's choice), by code."""
    return list(Batch.objects.filter(pk__in=stock_read.present('batch_id').values('batch_id'))
                .select_related('species').order_by('code'))


def parts(request, batch):
    """(Part of each unit the batch is in now, by unit code; its production plan or None)."""
    from ..resources.harvest_plan import _plan_date, share_row
    unit_ids = stock_read.present('unit_id', batch_id=batch.pk).values('unit_id')
    units = list(Tank.objects.filter(pk__in=unit_ids).select_related('production_department__site').order_by('code'))
    stock = stock_read.stock_of(units)
    shares = [(unit, share) for unit in units for share in (stock[unit.pk].counted if unit.pk in stock else ())
              if share.batch.pk == batch.pk]
    plan = ProductionPlan.objects.filter(batch=batch).first()
    found = forecasts.forecasts(shares, {batch.pk: plan.target_weight_g} if plan is not None else {}, every=True)
    made = []
    for unit, share in shares:
        planned = found.get((unit.pk, batch.pk))
        if planned is None:
            continue
        row = share_row(request, unit, share, plan, None, None, None)
        row['forecast'] = planned
        made.append(Part(unit, share, planned, _plan_date(row)))
    return made, plan


def _colour(index):
    """A unit's or a feed's colour (1–5 in order) and its style: from the sixth on the colours come again, dashed."""
    return index % 5 + 1, 'line' if index < 5 else 'dashed'


def _reached(part):
    planned = part.forecast
    if planned.reached:
        return _day(planned.day)
    return str(planned.why) or DASH


def charts(batch, made, plan):
    """The page's charts: the units' growth on one chart, the batch's feed a day by feed and to date, a growth chart per
    unit (plan_charts)."""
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
        units.append(C.series(f'unit-{part.unit.pk}', part.unit.code, colour, style,
                              [(at(row.day), row.values['average_weight_g']) for row in rows]))
        weights += [float(row.values['average_weight_g']) for row in rows]
        keys.append(C.key(part.unit.code, colour, style))
        if part.forecast.reached and rows:
            markers.append((at(part.forecast.day), _('%(unit)s reaches the target on %(date)s') % {
                'unit': part.unit.code, 'date': _day(part.forecast.day)}, False))
    guides = [(target, _('Target %(target)s') % {'target': grams(target)})] if target is not None else []
    place = f'{batch.code}'
    empty = str(words.NO_DAY_IS_PLANNED)
    growth = C.chart('units', _('Average weight by unit'), f"{_('Average weight by unit')} · {place}",
                     axis=C.time_axis(zone, daily=True), unit='g', value_pattern=C.pattern(_('%(value)s g')),
                     decimals=weight_decimals(min(weights)) if weights else 1, series=units, keys=keys, guides=guides,
                     markers=markers, empty=empty,
                     said=[(part.unit.code, f'{grams(part.forecast.now_g)} → {_reached(part)}') for part in made],
                     caption=_('Every line is the plan ahead from today’s estimate, by the protocol and the temperature '
                               'profile in force for the batch in that unit.'))
    # the batch's feed a day by feed product, and to date: the sums of the units' own days
    by_feed, feeds, total = defaultdict(lambda: defaultdict(int)), {}, defaultdict(int)
    for part in made:
        for point in part.points:
            total[point.day] += point.feed_kg
            if point.feed is not None:
                feeds.setdefault(point.feed.pk, point.feed)
                by_feed[point.feed.pk][point.day] += point.feed_kg
    feed_series, feed_keys = [], []
    for index, (pk, feed) in enumerate(feeds.items()):
        colour, style = _colour(index)
        feed_series.append(C.series(f'feed-{pk}', feed.name, colour, style,
                                    [(at(day), plan_charts.rounded(kg, 3)) for day, kg in sorted(by_feed[pk].items())]))
        feed_keys.append(C.key(feed.name, colour, style))
    to_date, running = [], 0
    for day in sorted(total):
        running += total[day]
        to_date.append((at(day), plan_charts.rounded(running, 3)))
    uses = feed_uses(point for part in made for point in part.points)
    feed_said = '; '.join(f'{use.feed.name}: {feed_kg(use.kg)}' for use in uses)
    feed = C.chart('batch-feed', _('Feed a day by feed, the batch'), f"{_('Feed a day by feed, the batch')} · {place}",
                   axis=C.time_axis(zone, daily=True), unit='kg', value_pattern=C.pattern(_('%(value)s kg')), decimals=2,
                   series=feed_series, keys=feed_keys, span=6, empty=empty, said=[(_('Feed by feed'), feed_said)],
                   caption=_('Each day ahead, the feed of the protocol’s band at the fish’s weight in every unit, '
                             'added up per feed product; a fasting day gives none.'))
    to_date_chart = C.chart('batch-feed-to-date', _('Feed to date, the batch'), f"{_('Feed to date, the batch')} · {place}",
                            axis=C.time_axis(zone, daily=True), unit='kg', value_pattern=C.pattern(_('%(value)s kg')), decimals=0,
                            series=[C.series('to-date', words.FEED_GIVEN, 1, 'line', to_date)] if to_date else [],
                            keys=[C.key(words.FEED_GIVEN, 1)] if to_date else [], span=6, empty=empty,
                            said=[(words.FEED_TO_DATE, feed_kg(running) if to_date else '')],
                            caption=_('Up to the day each unit reaches the target (without a target, the whole '
                                      'horizon).'))
    small = []
    for part in made:
        drawn = plan_charts.growth_chart(forecasts.Plan(part.forecast, (), None, part.forecast.start, batch), part.unit,
                                         batch, target)
        small.append({**drawn, 'key': f'growth-{part.unit.pk}', 'span': 6, 'title': part.unit.code})
    items = [growth, feed, to_date_chart, *small]
    times = [x for item in items for x in item['times']]
    for item in items:
        if times:
            item['range'] = [min(times), max(times)]
    return C.charts(_('The batch plan drawn: %(batch)s') % {'batch': batch.code}, items,
                    _('Point at a chart to read a day’s values.'))


def _uses_cell(points):
    uses = feed_uses(points)
    if not uses:
        return L.cell(DASH)
    return L.cell(feed_kg(sum((use.kg for use in uses), 0)), sub=[
        _('%(feed)s: %(kilos)s, %(first)s–%(last)s') % {'feed': use.feed.name, 'kilos': feed_kg(use.kg),
                                                       'first': _day(use.first), 'last': _day(use.last)}
        for use in uses])


def props(request, context):
    """The page's props, once for both looks: the batch chosen (a filter of the toolbar), the lines that say the batch in
    total, a row per unit, the feed by feed product of the batch (a section), and the charts."""
    batch, made, plan = context['batch'], context['parts'], context['plan']
    choices = [('', str(words.CHOOSE_A_BATCH)), *((each.pk, f'{each.code} · {each.species.common_name}')
                                                  for each in context['batches'])]
    filters = [L.choice('batch', str(words.BATCH), batch.pk if batch else '', choices)]
    columns = [L.column('unit', str(words.UNIT)), L.column('fish', str(words.FISH), numeric=True),
               L.column('now', str(words.ESTIMATED_NOW), numeric=True),
               L.column('reached', str(words.TARGET_REACHED_ON)), L.column('expected', str(words.EXPECTED_HARVEST)),
               L.column('feed', str(words.FEED_TO_THE_TARGET), numeric=True)]
    rows, lines, sections = [], [], []
    for part in made:
        actions = [L.link(part.row['growth_url'], str(words.GROWTH_PLAN), 'chart-line', labelled=True)]
        if part.row['plan_harvest_url']:
            actions.append(L.link(part.row['plan_harvest_url'], str(words.PLAN_HARVEST), 'calendar', labelled=True))
        rows.append(L.row(f'unit-{part.unit.pk}', {
            'unit': L.cell(part.unit.code, strong=True, sub=[str(part.unit.production_department)]),
            'fish': L.cell(fish(part.share.count)), 'now': L.cell(grams(part.forecast.now_g)),
            'reached': L.cell(_reached(part)), 'expected': L.cell(_day(part.row['expected'])),
            'feed': _uses_cell(part.points)}, actions))
    if batch is not None and made:
        count = sum(part.share.count for part in made)
        lines.append(ngettext('%(batch)s is in %(units)d unit with %(fish)s fish.',
                              '%(batch)s is in %(units)d units with %(fish)s fish.', len(made)) % {
            'batch': batch.code, 'units': len(made), 'fish': fish(count)})
        if plan is None:
            lines.append(str(words.NO_TARGET_THE_PLANS_RUN_THEIR_HORIZON))
        else:
            reached = [part.forecast.day for part in made if part.forecast.reached]
            lines.append(_('Target %(target)s: reached in %(reached)d of %(units)d units, the first on %(first)s, '
                           'the last on %(last)s.') % {
                'target': grams(plan.target_weight_g), 'reached': len(reached), 'units': len(made),
                'first': _day(min(reached)) if reached else DASH, 'last': _day(max(reached)) if reached else DASH})
        uses = feed_uses(point for part in made for point in part.points)
        lines.append(_('Feed the batch will consume up to the target: %(kilos)s.') % {
            'kilos': feed_kg(sum((use.kg for use in uses), 0))})
        sections.append(L.section('feeds', words.FEED_BY_FEED_THE_BATCH, [
            L.column('feed', str(words.FEED)), L.column('kg', str(words.FEED_TO_THE_TARGET), numeric=True),
            L.column('from', str(words.FROM)), L.column('to', str(words.TO))], [
            L.row(f'feed-{use.feed.pk}', {'feed': L.cell(use.feed.name, strong=True), 'kg': L.cell(feed_kg(use.kg)),
                                          'from': L.cell(_day(use.first)), 'to': L.cell(_day(use.last))})
            for use in uses], lines=[] if uses else [str(words.NO_DAY_IS_PLANNED)]))
    empty = str(words.CHOOSE_A_BATCH) if batch is None else str(words.THE_BATCH_IS_IN_NO_UNIT_NOW)
    notices = [L.notice('back', 'neutral', str(words.THE_BATCH_PLAN_SAYS),
                        link=(reverse('farm:productionplan_list') + (f'?{urlencode({"batch": batch.pk})}' if batch else ''),
                              str(words.BACK_TO_PRODUCTION_PLANS)))]
    return L.page_props(request, label=context['title'], columns=columns, rows=rows, filters=filters, notices=notices,
                        lines=lines, empty=empty, sections=sections,
                        charts=charts(batch, made, plan) if batch is not None else None)
