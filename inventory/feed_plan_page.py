"""Operations › Feeding › Feed plan (inventory/feed_plan.py): the page, a feed's page at a site, their file and their
charts, once for both looks. Every figure is the plan's (one read per request); nothing is worked out here but words.

- The page: a row per site and feed (on hand, the need today and to the horizon, the day it runs out with the days left
  under it, with and without the lots that expire before they are eaten, the order-by day with the delivery time and where
  it comes from under it, how much to order, never without the day it covers to and that orders under way are not known,
  the status: in sight together on an office screen of 1280 px, frontend/test/prodrest.pages.ts), filtered by site; above it what the plan does not count (orders not delivered yet), the batches counted without a target (with Set
  target) and the batches whose need stops early (with why); below it a chart per row of the projected stock day by day
  against 0 and the reorder level, the order-by day marked.
- A feed at a site (`?site=&feed=` drills down to its own address): the same figures, the batches in units that eat it
  (their growth plans linked), every day's need and projected stock, and its chart.
- The file (`?format=csv`): every day of every row shown (or of the one feed), English column names, a decimal point.

The new look draws the props with the shared list page's island (frontend/islands/list-page.tsx) and the charts with the
shared charts island (core/chartprops.py, frontend/islands/charts.tsx), after the list; the classic look draws the same
props on the server (inventory/feed_plan.html) and mounts the same charts island, so the two looks cannot say different
things. The views (inventory/views.py) read the plan once per request and are read with the Storage page's right."""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import chartprops as C, csvfile, listprops as L, navigation, ui
from farm.models.site import zone_of
from farm import words
from farm.harvest import forecast as forecast_module
from farm.templatetags.feeding import celsius
from farm.templatetags.stock import DASH, fish, grams, number

from . import feed_plan
from .templatetags.inventory import delta, quantity

SET_TARGET = 'farm.add_productionplan'
EDIT_FEED = 'farm.change_feed'
SHORT = 18      # letters of a name or a figure that stay on one line in the table
GROWTH = 'farm.view_productionplan'
CHIP = {feed_plan.CRITICAL: 'critical', feed_plan.WARNING: 'warning', feed_plan.OK: 'ok'}


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT') if day is not None else DASH


def status_label(status):
    return {feed_plan.CRITICAL: _('Critical'), feed_plan.WARNING: _('Warning'), feed_plan.OK: _('OK')}[status]


def days_left_text(line, left):
    """`left` (Line.days_left, or usable_days_left) of a feed that is eaten, in words."""
    if left is not None:
        return ngettext('%(days)d day', '%(days)d days', left) % {'days': left}
    count = (line.horizon - line.today).days
    return ngettext('more than %(days)d day', 'more than %(days)d days', count) % {'days': count}


def drill_url(line):
    return f"{reverse('inventory:feed_plan_line', args=[line.site.pk, line.feed.pk])}"


def nowrap(text):
    """A short name kept on one line in a narrow column ("Grower 4", "30 kg"), in both looks: its spaces unbreaking. A long
    one breaks at its spaces, or it pushes what to order off an office screen."""
    return str(text).replace(' ', '\u00a0') if len(str(text)) <= SHORT else str(text)


def target_text(grams_value):
    """A target as it was entered, to its last decimal: 133.1 g, 140 g."""
    exponent = Decimal(grams_value).normalize().as_tuple().exponent
    return _('%(weight)s g') % {'weight': number(grams_value, max(-exponent, 0))}


def temperature_note(stay):
    """The warning of a plan read at a stand-in temperature, or at a measured one held that is not fresh ('' when
    neither): said wherever its feed is planned (the owner's rule, 2026-12-01; main's Forecast.stand_in_note)."""
    planned = stay.planned
    return str(planned.stand_in_note or planned.stale) if planned is not None else ''


def outside_notes(user, stays):
    """[each stay's plan's estimate counted feed given in water outside the feeding table, at the table's nearest column,
    in words] ('' when it did not): said wherever that estimate is read (8-G1; REVIEW-1 of core-fixes-4, L3), as
    Production plans and the batch plan say it, to `user` (farm.harvest.forecast.outside_words: the count of feeding days
    only with the feeding right and none of those feedings hidden from them, one question for the page; REVIEW-2 of
    core-fixes-4+5, pre-landing M1: the page is read with the Storage right)."""
    return forecast_module.outside_words(user, [stay.planned for stay in stays])


def temperature_sources(stay):
    """What the plan's temperatures were read from, as the batch plan says them: its profiles, a measured one held."""
    planned = stay.planned
    if planned is None:
        return []
    said = [_('temperature profile %(profile)s') % {'profile': profile.name} for profile in planned.profiles]
    if planned.held is not None:
        said.append(f'{celsius(planned.temperature_c)}, {words.MEASURED_HELD}')
    if planned.today_at is not None:
        said.append(f"{celsius(planned.today_at.value_c)}, {_('measured')}")
    return said


def growth_url(stay):
    return reverse('farm:production_plan', args=[stay.unit.pk, stay.batch.pk])


# ---- the page's words -------------------------------------------------------------------------------------------
def columns():
    return [L.column('feed', _('Feed')), L.column('on_hand', _('On hand'), numeric=True),
            L.column('today', _('Need today'), numeric=True, phone=False), L.column('need', _('Need to the horizon'), numeric=True, phone=False),
            L.column('runs_out', _('Runs out on')), L.column('order_by', _('Order by')),
            L.column('order', _('To order'), numeric=True), L.column('status', _('Status'))]


def runs_out_cell(line):
    """The day it runs out; under it the days left, and the days left without the lots that expire before they are eaten."""
    said = []
    if line.needed:
        said.append(_('%(days)s left') % {'days': days_left_text(line, line.days_left)})
        if line.expires_uneaten:
            said.append(_('%(days)s without expiring lots') % {'days': days_left_text(line, line.usable_days_left)})
    if line.below_reorder is not None:
        said.append(_('Below the reorder level on %(date)s') % {'date': _day(line.below_reorder)})
    return L.cell(_day(line.runs_out) if line.runs_out else _('Beyond the horizon') if line.needed else _('Not needed'), sub=said)


def order_by_cell(line, user):
    """The day to order by; under it the delivery time it is worked out from. Where a date or an amount is missing for want of
    one, the way to the feed's form, where it is entered, for who may edit it (a deleted feed has no form)."""
    lead = line.lead
    if lead.days is not None:
        days = ngettext('%(days)d day', '%(days)d days', lead.days) % {'days': lead.days}
        return L.cell(_day(line.order_by) if line.order_by else DASH,
                      sub=[_('Delivery time: %(days)s, %(source)s') % {'days': days, 'source': lead.source_label}])
    edit = line.to_order.why == feed_plan.NO_DELIVERY_TIME and user.has_perm(EDIT_FEED) and not line.feed.is_deleted
    return L.cell(_('Set the delivery time') if edit else DASH, sub=[_('Delivery time: not set')], keep=int(not edit),
                  href=reverse('farm:feed_edit', args=[line.feed.pk]) if edit else None)


def order_cell(line):
    """How much of it to order (Line.to_order), never a bare number: the day it covers to, and that an order under way is
    not known here; or a dash and why there is no amount."""
    order = line.to_order
    if order.kg is None:
        why = {feed_plan.NO_DELIVERY_TIME: _('No amount: the feed has no delivery time. It is entered on the feed’s page, '
                                             '%(tab)s › %(field)s.') % {
                   'tab': _('Price and notes'), 'field': line.feed._meta.get_field('lead_time_days').verbose_name},
               feed_plan.NOT_COUNTED: _('No amount: an order is to cover until %(until)s, and a batch here is counted to '
                                        '%(counted)s only.') % {'until': _day(order.until), 'counted': _day(line.counted_to)},
               feed_plan.CONFIDENTIAL: _('No amount: difference from confidential work.')}.get(order.why)
        return L.cell(DASH, sub=[why] if why else [])
    if order.kg:
        said = [_('to cover until %(date)s') % {'date': _day(order.until)}]
        if line.reorder_kg:
            said.append(_('and %(level)s on hand after it') % {'level': nowrap(quantity(line.reorder_kg))})
        said.append(_('Orders under way are not known here.'))
    elif order.missing_kg:             # short before it arrives, and eaten no more from then on
        said = [_('an order would arrive on %(date)s, after it is last eaten here') % {'date': _day(order.arrives)}]
    else:
        said = [_('enough on hand until %(date)s') % {'date': _day(order.until)}]
    if order.missing_kg:
        said.append(_('%(kilos)s too little before an order arrives (%(date)s)') % {
            'kilos': quantity(order.missing_kg), 'date': _day(order.arrives)})
    return L.cell(nowrap(quantity(order.kg)), sub=said)


def row(line, user, href=True):
    """A site and feed as the page's row (also the drill page's one-row summary)."""
    on_hand_sub = [_('Reorder level %(level)s') % {'level': nowrap(quantity(line.reorder_kg))}] if line.reorder_kg else []
    if not line.stocked:
        on_hand_sub.append(_('Never delivered to the store'))
    elif line.on_hand <= 0 and line.needed:
        on_hand_sub.append(_('None on hand here'))
    status_sub = [line.why] if line.why else []
    return L.row(f'{line.site.pk}-{line.feed.pk}', {
        'feed': L.cell(nowrap(line.feed.name), href=drill_url(line) if href else None, strong=True,
                       sub=[line.site.name, line.feed.code]),
        'on_hand': L.cell(quantity(line.on_hand), sub=on_hand_sub),
        'today': L.cell(quantity(line.need_today) if line.need_today else DASH, sub=[_('left of today’s ration')]
                        if line.need_today else []),
        'need': L.cell(quantity(line.need_kg) if line.needed else DASH,
                       sub=[_('to %(date)s, the last day it is eaten') % {'date': _day(line.horizon)}]
                       if line.needed else []),
        'runs_out': runs_out_cell(line),
        'order_by': order_by_cell(line, user),
        'order': order_cell(line),
        'status': L.cell(chip=L.chip(CHIP[line.status], status_label(line.status)), sub=status_sub),
    }, status=line.status if line.status != feed_plan.OK else None)


def days_text(count):
    """1 day, 3 days: a number of days as the language says it."""
    return ngettext('%(days)d day', '%(days)d days', count) % {'days': count}


def rules_line(found):
    return _('A batch in stock is counted until the day its target weight is reached and %(margin)s more; a batch '
             'without a target over %(default)s, today the first. A delivery is to arrive %(order)s before the stock '
             'runs out, and a warning comes %(warning)s before the order-by day. These are set in %(where)s.') % {
        'margin': days_text(found.margin_days), 'default': days_text(found.default_days),
        'order': days_text(found.order_margin_days), 'warning': days_text(found.warning_days), 'where': settings_trail()}


def order_line(found):
    return _('To order = what the fish here are to eat over %(days)s from the day an order placed today would arrive, and '
             'the feed missing to the reorder level after them, less what is on hand; in whole kilos, rounded up. Lots are '
             'eaten first expiring first, and none counts here after its expiry. An order already under way is not known '
             'here: take it off. The number of days is set in %(where)s.') % {
        'days': days_text(found.cover_days), 'where': settings_trail()}


def settings_trail():
    return navigation.trail('core.view_platformsettings', _('Platform settings'))


def how_line():
    return _('Projected stock = on hand at the end of today − the need to that day. The need of a day is every batch’s '
             'ration that day, of the feed its protocol’s band names at the weight the production plan projects for '
             'it (fasting days give none; the expected mortality lowers the fish). Today counts what is left of '
             'today’s ration: the ration less the feed recorded today. Order by = the day it runs out − the feed’s '
             'delivery time − the order margin. Expired lots are counted in the stock, and said.')


def doubts(stays):
    """The batches of a person's own reading of the plan (`plan.seen.stays`, or those of a site) whose need is not counted whole, or
    is counted with a reservation, each under the key of the notice that says it. The page's notices and the Control centre's signs
    (config.control) both read it."""
    return {
        'incomplete': [stay for stay in stays if stay.why],
        'no-target': [stay for stay in stays if stay.target_g is None and stay.site is not None and stay.planned is not None
                      and stay.departure is None],
        'short': [stay for stay in stays if stay.short_of_target],
        'stand-in': [stay for stay in stays if temperature_note(stay)],
        'outside-table': [stay for stay in stays if stay.planned is not None and stay.planned.outside_days],
        'plans-not-counted': [stay for stay in stays if stay.planned is not None and stay.planned.not_counted]}


def notices(request, plan, site_id=None):
    """What the plan does not count, the batches counted without a target and those whose need stops early: of the
    person's own reading (`plan.seen`, through the sealed managers), so a batch, a protocol or a temperature the seal
    hides from them is never named, nor a reason that names it (review REVIEW-5)."""
    stays = [stay for stay in plan.seen.stays
             if site_id is None or (stay.site is not None and stay.site.pk == site_id)]
    said = [L.notice('orders', 'info', _('Orders not delivered yet are not counted: the store has no record of them '
                                         'until they are received.')),
            L.notice('cleaner-fish', 'info', _('The feed of cleaner fish kept beside production fish is not counted '
                                               'yet.'))]
    found = doubts(stays)
    gaps = found['incomplete']
    if gaps:
        said.append(L.notice('incomplete', 'critical', ngettext(
            'The need of %(count)d batch in a unit is not counted to its horizon:',
            'The need of %(count)d batches in units is not counted to their horizon:', len(gaps)) % {'count': len(gaps)},
            items=[f'{stay.label}: {stay.why}' for stay in gaps]))
    untargeted = found['no-target']
    if untargeted:
        link, plans = None, ui.url_open(request.user, 'farm:productionplan_list')
        if plans and request.user.has_perm(SET_TARGET):
            link = (plans, _('Set targets on Production plans'))
        said.append(L.notice('no-target', 'warning', ngettext(
            '%(count)d batch in a unit has no target weight: counted over %(days)s, today the first.',
            '%(count)d batches in units have no target weight: each counted over %(days)s, today the first.',
            len(untargeted))
            % {'count': len(untargeted), 'days': days_text(plan.need.default_days)},
            link=link, items=[stay.label for stay in untargeted]))
    short = found['short']
    if short:
        said.append(L.notice('short', 'warning', ngettext(
            '%(count)d batch in a unit does not reach its target within the production plans’ horizon: counted to '
            'its end.', '%(count)d batches in units do not reach their target within the production plans’ horizon: '
            'counted to its end.', len(short)) % {'count': len(short)},
            items=[stay.label for stay in short]))
    # a plan read at a stand-in temperature, or at a measured one held that is not fresh, is said wherever its feed is
    # planned (the owner's rule, 2026-12-01). Of the person's own reading only, at the temperature they may read: of
    # confidential work they are not in, nothing but its kilos is shown (the owner, 2026-12-03), no count and no notice
    # that only it would make appear (experiments/tests/test_confidential.py NonInterferenceTests)
    standing = found['stand-in']
    if standing:
        said.append(L.notice('stand-in', 'warning', ngettext(
            '%(count)d batch in a unit is planned at a temperature not measured now:',
            '%(count)d batches in units are planned at a temperature not measured now:', len(standing))
            % {'count': len(standing)},
            items=[f'{stay.label}: {temperature_note(stay)}' for stay in standing]))
    # an estimate that counted feed given outside the feeding table at its nearest column is said wherever it is read
    # (8-G1; REVIEW-1 of core-fixes-4, L3), as Production plans say it: of the person's own reading, as above
    outside = found['outside-table']
    if outside:
        said.append(L.notice('outside-table', 'warning', ngettext(
            '%(count)d batch in a unit is planned from an estimate that counted feed given outside the feeding table:',
            '%(count)d batches in units are planned from an estimate that counted feed given outside the feeding '
            'table:', len(outside)) % {'count': len(outside)},
            items=[f'{stay.label}: {note}' for stay, note in zip(outside, outside_notes(request.user, outside))]))
    for key, kind, title, of in (
            ('departures', 'info', _('Fish planned to leave are counted to that day, and a transport’s fish where they go:'),
             lambda planned: [each.said for each in planned.departures]),
            ('plans-not-counted', 'warning', _('Planned harvests and transports this plan cannot count:'),
             lambda planned: planned.not_counted)):
        items = [f'{stay.label}: {text}' for stay in stays if stay.planned is not None for text in of(stay.planned)]
        if items:
            said.append(L.notice(key, kind, title, items=items))
    margin = [stay for stay in stays if stay.margin_why]
    if margin:
        said.append(L.notice('margin', 'info', ngettext(
            'The safety margin of %(count)d batch in a unit is cut short:',
            'The safety margin of %(count)d batches in units is cut short:', len(margin)) % {'count': len(margin)},
            items=[f'{stay.label}: {stay.margin_why}' for stay in margin]))
    return said


def chart(line, span=6):
    """A row's chart (core.chartprops, drawn by the shared charts island): its projected stock at the end of each day, from
    today to the last day it is eaten, against 0 and the reorder level (guides), the order-by day and the day it runs out
    marked, and the chart in words. A one-day row is drawn over two days, so its axis is never a point."""
    zone = zone_of(line.site)
    title = f'{line.feed.name} · {line.site.name}'
    guides = [(0, _('Zero'))] + ([(line.reorder_kg, _('Reorder level'))] if line.reorder_kg else [])
    markers = []
    if line.order_by is not None:      # an order-by day already past is marked on today, the first day drawn
        markers.append((C.moment(max(line.order_by, line.today), zone),
                        _('Order by %(date)s') % {'date': _day(line.order_by)}, False))
    if line.runs_out is not None:
        markers.append((C.moment(line.runs_out, zone), _('Runs out on %(date)s') % {'date': _day(line.runs_out)}, False))
    stock = _('Projected stock')
    last = max(line.horizon, line.today + timedelta(days=1))
    return C.chart(
        f'{line.site.pk}-{line.feed.pk}', title, _('Projected stock of %(feed)s at %(site)s, day by day') % {
            'feed': line.feed.name, 'site': line.site.name},
        axis=C.time_axis(zone, daily=True), unit='kg', value_pattern=C.pattern(_('%(value)s kg')), decimals=1,
        series=[C.series('stock', stock, 1, 'line', [(C.moment(each.day, zone),
                                                       Decimal(each.stock_kg).quantize(Decimal('0.001'),
                                                                                       rounding=ROUND_HALF_UP))
                                                      for each in line.days])],
        keys=[C.key(stock, 1)], guides=guides, markers=markers, span=span,
        x_range=(C.moment(line.today, zone), C.moment(last, zone)),
        said=[(_('On hand'), quantity(line.on_hand)), (_('Need to the horizon'), quantity(line.need_kg)),
              (_('Runs out on'), _day(line.runs_out) if line.runs_out else _('Beyond the horizon')),
              (_('Order by'), _day(line.order_by) if line.order_by else DASH), (_('Status'), status_label(line.status))],
        caption=_('From today to %(date)s; orders not delivered yet are not counted.') % {'date': _day(line.horizon)},
        empty=_('Nothing to draw: no need ahead.'))


def charts_props(lines):
    """The charts of these rows, a row needed, for the shared charts island (core.chartprops.charts): beside each other,
    one across the page when there is only one."""
    needed = [line for line in lines if line.needed]
    return C.charts(_('The feed plan drawn'), [chart(line, 12 if len(needed) == 1 else 6) for line in needed],
                    _('Point at a chart to read a day’s values.'))


# ---- the pages' props (their views read the plan: inventory/views.py `feed_plan`, `feed_plan_line`) -------------
def eyebrow():
    place = navigation.page('inventory:feed_plan')
    return (f'{place.section.label} · {place.group.label}' if place.group.label else str(place.section.label),
            place.heading)


def sites_of(plan):
    return sorted({line.site for line in plan.lines}, key=lambda site: site.name)


def page_props(request, plan, lines, sites, chosen, files):
    """The feed plan's props: the site filter, the notices, the lines, a row per site and feed (`lines`, of `plan`)."""
    filters = [L.choice('site', _('Site'), chosen, [('', _('All sites'))] + [(site.pk, site.name) for site in sites])]
    site_id = next((site.pk for site in sites if str(site.pk) == chosen), None)
    said = notices(request, plan, site_id)
    said.insert(0, L.notice('file', 'neutral', _('Every day of every row is in the file.'),
                            link=(files['csv'], _('Download every day (CSV)')),
                            more=[(files['excel'], str(words.FOR_EXCEL)), *((url, label) for url, label in (
                                (reverse('inventory:storage'), _('Storage')),
                                (ui.url_open(request.user, 'farm:productionplan_list'), _('Production plans'))) if url)]))
    return L.page_props(
        request, label=_('Feed plan'), columns=columns(), rows=[row(line, request.user) for line in lines], filters=filters,
        notices=said, lines=[how_line(), order_line(plan.need), rules_line(plan.need)],
        empty={'title': _('Nothing to plan at this site.'), 'text': None, 'add': None,
               'link': {'href': reverse('inventory:feed_plan'), 'label': _('Clear filters')}} if chosen else {
            'title': _('Nothing to plan yet'), 'text': _('No feed is needed by a batch in stock, and none is on hand '
                                                          'at a site.'), 'link': None, 'add': None})


def eaters_section(request, line):
    """The batches in units that eat the feed here, with their kilos and days; their fish, weight and target only for
    who may read the production plans (FP1-7); then one signed line, the need here less those batches' kilos: the
    difference confidential work the person may not read makes, more or less (review REVIEW-6 F6-2), with no claim of
    what eats it."""
    figures = request.user.has_perm(GROWTH)
    rows = []
    for eater in line.eaters:
        stay = eater.stay
        cells = {
            'unit': L.cell(stay.label, href=growth_url(stay) if figures and stay.departure is None else None,
                           strong=True, sub=[stay.why or stay.margin_why, *temperature_sources(stay)]),
            'until': L.cell(_day(stay.end)), 'eats': L.cell(f'{_day(eater.first)} – {_day(eater.last)}'),
            'kg': L.cell(quantity(eater.kg), strong=True)}
        note = temperature_note(stay)
        if note:                     # a stand-in or a stale temperature: a warning line of its own, as Production plans
            cells['unit']['alert'] = L.chip('warning', note)
        if figures:
            target = (_('%(target)s, reached on %(date)s') % {'target': target_text(stay.target_g),
                                                               'date': _day(stay.reached)}
                      if stay.reached else target_text(stay.target_g) if stay.target_g is not None else _('No target'))
            cells.update({'fish': L.cell(fish(stay.fish)), 'weight': L.cell(grams(stay.weight_g)),
                          'target': L.cell(target)})
        rows.append(L.row('-'.join(map(str, stay.key)), cells))
    if line.hidden_kg:                 # the owner's one line of kilos (2026-12-03), signed: nothing else
        hidden = {'unit': L.cell(_('Difference from confidential work'), strong=True,
                                 sub=[_('The need here less the batches named above: what confidential work you may '
                                        'not read adds or takes away.')]),
                  'until': L.cell(DASH), 'eats': L.cell(DASH), 'kg': L.cell(delta(line.hidden_kg), strong=True)}
        if figures:
            hidden.update({'fish': L.cell(DASH), 'weight': L.cell(DASH), 'target': L.cell(DASH)})
        rows.append(L.row('confidential', hidden))
    columns = [L.column('unit', _('Unit · batch'))]
    if figures:
        columns += [L.column('fish', _('Fish'), numeric=True), L.column('weight', _('Average now'), numeric=True),
                    L.column('target', _('Target'))]
    columns += [L.column('until', _('Counted to')), L.column('eats', _('Eats it')),
                L.column('kg', _('Need of it'), numeric=True, phone=True)]
    return L.section('eaters', _('Batches in units that eat it'), columns, rows,
                     lines=[] if rows else [_('No batch in stock here eats it within the horizon.')])


def days_rows(line):
    return [L.row(each.day.isoformat(), {
        'date': L.cell(_day(each.day)), 'need': L.cell(quantity(each.need_kg) if each.need_kg else DASH),
        'stock': L.cell(quantity(each.stock_kg), strong=each.stock_kg < 0)},
        status='critical' if each.stock_kg < 0 else 'warning' if line.reorder_kg and each.stock_kg < line.reorder_kg
        else None) for each in line.days]


def line_props(request, plan, line, title, files):
    """A feed at a site: its row, the batches in units that eat it, every day's need and projected stock."""
    said = [L.notice('file', 'neutral', _('Every day is in the file.'), link=(files['csv'], _('Download every day (CSV)')),
                     more=[(files['excel'], str(words.FOR_EXCEL)),
                           (f"{reverse('inventory:feed_plan')}?{urlencode({'site': line.site.pk})}",
                            _('Back to the feed plan'))])]
    said += notices(request, plan, line.site.pk)
    summary = L.section('summary', _('Feed plan'), columns(), [row(line, request.user, href=False)])
    return L.page_props(
        request, label=title, columns=[L.column('date', _('Date')), L.column('need', _('Need'), numeric=True),
                                       L.column('stock', _('Projected stock'), numeric=True)],
        rows=days_rows(line), notices=said, lines=[how_line(), order_line(plan.need)], empty=_('No day is planned.'),
        sections=[summary, eaters_section(request, line)], table_label=_('Day by day'))


# ---- the file ---------------------------------------------------------------------------------------------------
COLUMNS = ('site', 'feed_code', 'feed', 'date', 'need_kg', 'projected_stock_kg', 'on_hand_kg', 'reorder_level_kg',
           'lead_time_days', 'lead_time_source', 'runs_out_on', 'order_by', 'status',
           'runs_out_without_expiring_lots_on', 'order_kg', 'order_arrives_on', 'order_covers_to',
           'missing_before_it_arrives_kg', 'order_note')
# What the file says beside an amount to order, as its page does (`order_cell`).
ORDERS_NOT_KNOWN = 'orders_under_way_not_known'


def _plain(value, places=3):
    return '' if value is None else f'{Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):f}'


def file_response(lines, name, excel=False):
    """Every day of these rows as a file: English column names, ISO dates; `excel`, the one a spreadsheet of the reader's
    language opens (core.csvfile.answer)."""
    return csvfile.answer([COLUMNS, *(row for line in lines for row in _file_rows(line))], name, excel)


def _file_rows(line):
    lead, order = line.lead, line.to_order
    said = order.kg is not None
    of_line = ('' if lead.days is None else lead.days, lead.source, _iso(line.runs_out), _iso(line.order_by), line.status,
               _iso(line.usable_runs_out), _plain(order.kg), _iso(order.arrives) if said else '',
               _iso(order.until) if said else '', _plain(order.missing_kg if said else None),
               ORDERS_NOT_KNOWN if said else order.why)
    return [(csvfile.Name(line.site.name), csvfile.Name(line.feed.code), csvfile.Name(line.feed.name), each.day.isoformat(),
             _plain(each.need_kg), _plain(each.stock_kg), _plain(line.on_hand), _plain(line.reorder_kg), *of_line)
            for each in line.days]


def _iso(day):
    return day.isoformat() if day is not None else ''
