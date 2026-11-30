"""Operations › Feeding › Feed plan (inventory/feed_plan.py): the page, a feed's page at a site, their file and their
charts, once for both looks. Every figure is the plan's (one read per request); nothing is worked out here but words.

- The page: a row per site and feed (on hand, the need today and to the horizon, the days left, the day it runs out,
  the delivery time and where it comes from, the order-by day, the status), filtered by site; above it what the plan
  does not count (orders not delivered yet), the batches counted without a target (with Set target) and the batches
  whose need stops early (with why); below it a chart per row of the projected stock day by day against 0 and the
  reorder level, the order-by day marked.
- A feed at a site (`?site=&feed=` drills down to its own address): the same figures, the batches in units that eat it
  (their growth plans linked), every day's need and projected stock, and its chart.
- The file (`?format=csv`): every day of every row shown (or of the one feed), English column names, a decimal point.

The new look draws the props with the shared list page's island (frontend/islands/list-page.tsx) and the charts with
its own (frontend/islands/feed-plan.tsx); the classic look draws the same props on the server (inventory/feed_plan.html)
and mounts the same charts island, so the two looks cannot say different things. Read with the Storage page's right."""
import csv
from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlencode

from django.contrib.auth.decorators import permission_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import listprops as L, navigation
from core.crud import render_page
from core.ui import is_next
from farm.models import Feed, Site
from farm.models.site import zone_of
from farm.templatetags.stock import DASH, fish, grams

from . import feed_plan
from .templatetags.inventory import quantity

VIEW = 'inventory.view_inventoryoperation'
SET_TARGET = 'farm.add_productionplan'
GROWTH = 'farm.view_productionplan'
CHIP = {feed_plan.CRITICAL: 'critical', feed_plan.WARNING: 'warning', feed_plan.OK: 'ok'}


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT') if day is not None else DASH


def status_label(status):
    return {feed_plan.CRITICAL: _('Critical'), feed_plan.WARNING: _('Warning'), feed_plan.OK: _('OK')}[status]


def lead_text(lead):
    """3 days · supplier, 5 days · this feed, or none."""
    if lead.days is None:
        return _('None set')
    return ngettext('%(days)d day', '%(days)d days', lead.days) % {'days': lead.days}


def days_left_text(line):
    if line.days_left is not None:
        return ngettext('%(days)d day', '%(days)d days', line.days_left) % {'days': line.days_left}
    if not line.needed:
        return DASH
    count = (line.horizon - line.today).days
    return ngettext('more than %(days)d day', 'more than %(days)d days', count) % {'days': count}


def drill_url(line):
    return f"{reverse('inventory:feed_plan_line', args=[line.site.pk, line.feed.pk])}"


def growth_url(stay):
    return reverse('farm:production_plan', args=[stay.unit.pk, stay.batch.pk])


# ---- the page's words -------------------------------------------------------------------------------------------
def columns():
    return [L.column('site', _('Site')), L.column('feed', _('Feed')), L.column('on_hand', _('On hand'), numeric=True),
            L.column('today', _('Need today'), numeric=True), L.column('need', _('Need to the horizon'), numeric=True),
            L.column('left', _('Days left'), numeric=True), L.column('runs_out', _('Runs out on')),
            L.column('lead', _('Delivery time')), L.column('order_by', _('Order by')),
            L.column('status', _('Status'))]


def row(line, href=True):
    """A site and feed as the page's row (also the drill page's one-row summary)."""
    runs_out_sub = []
    if line.below_reorder is not None:
        runs_out_sub.append(_('Below the reorder level on %(date)s') % {'date': _day(line.below_reorder)})
    on_hand_sub = [_('Reorder level %(level)s') % {'level': quantity(line.reorder_kg)}] if line.reorder_kg else []
    if not line.stocked:
        on_hand_sub.append(_('Never delivered to the store'))
    feed_sub = [line.feed.code]
    if line.incomplete:
        feed_sub.append(_('Incomplete: a batch here is not counted to its horizon'))
    status_sub = [line.why] if line.why else []
    return L.row(f'{line.site.pk}-{line.feed.pk}', {
        'site': L.cell(line.site.name),
        'feed': L.cell(line.feed.name, href=drill_url(line) if href else None, strong=True, sub=feed_sub),
        'on_hand': L.cell(quantity(line.on_hand), sub=on_hand_sub),
        'today': L.cell(quantity(line.need_today) if line.need_today else DASH, sub=[_('meals still to give')]
                        if line.need_today else []),
        'need': L.cell(quantity(line.need_kg) if line.needed else DASH,
                       sub=[_('to %(date)s') % {'date': _day(line.horizon)}] if line.needed else []),
        'left': L.cell(days_left_text(line)),
        'runs_out': L.cell(_day(line.runs_out) if line.runs_out else (_('Beyond the horizon') if line.needed
                                                                       else _('Not needed')),
                           sub=runs_out_sub),
        'lead': L.cell(lead_text(line.lead), sub=[line.lead.source_label] if line.lead.source else []),
        'order_by': L.cell(_day(line.order_by) if line.order_by else DASH),
        'status': L.cell(chip=L.chip(CHIP[line.status], status_label(line.status)), sub=status_sub),
    }, status=line.status if line.status != feed_plan.OK else None)


def rules_line(found):
    trail = navigation.trail('core.view_platformsettings', _('Platform settings'))
    return _('A batch in stock is counted until the day its target weight is reached and %(margin)d days more; a batch '
             'without a target over %(default)d days. A warning comes %(warning)d days before the order-by day. '
             'These are set in %(where)s.') % {'margin': found.margin_days, 'default': found.default_days,
                                               'warning': found.warning_days, 'where': trail}


def how_line():
    return _('Projected stock = on hand at the end of today − the need to that day. The need of a day is every batch’s '
             'ration that day, of the feed its protocol’s band names at the weight the production plan projects for '
             'it (fasting days give none; the expected mortality lowers the fish). Today counts the meals still to '
             'give. Order by = the day it runs out − the feed’s delivery time.')


def notices(request, plan, site_id=None):
    """What the plan does not count, the batches counted without a target and those whose need stops early."""
    stays = [stay for stay in plan.need.stays if site_id is None or (stay.site is not None and stay.site.pk == site_id)]
    said = [L.notice('orders', 'info', _('Orders not delivered yet are not counted: the store has no record of them '
                                         'until they are received.'))]
    gaps = [stay for stay in stays if stay.why]
    if gaps:
        said.append(L.notice('incomplete', 'critical', ngettext(
            'The need of %(count)d batch in a unit is not counted to its horizon:',
            'The need of %(count)d batches in units is not counted to their horizon:', len(gaps)) % {'count': len(gaps)},
            items=[f'{stay.unit.code} · {stay.batch.code}: {stay.why}' for stay in gaps]))
    untargeted = [stay for stay in stays if stay.target_g is None and stay.site is not None and stay.planned is not None]
    if untargeted:
        link = None
        if request.user.has_perm(SET_TARGET):
            link = (reverse('farm:productionplan_list'), _('Set targets on Production plans'))
        said.append(L.notice('no-target', 'warning', ngettext(
            '%(count)d batch in a unit has no target weight: counted over %(days)d days.',
            '%(count)d batches in units have no target weight: each counted over %(days)d days.', len(untargeted))
            % {'count': len(untargeted), 'days': plan.need.default_days},
            link=link, items=[f'{stay.unit.code} · {stay.batch.code}' for stay in untargeted]))
    short = [stay for stay in stays if stay.short_of_target]
    if short:
        said.append(L.notice('short', 'warning', ngettext(
            '%(count)d batch in a unit does not reach its target within the production plans’ horizon: counted to '
            'its end.', '%(count)d batches in units do not reach their target within the production plans’ horizon: '
            'counted to its end.', len(short)) % {'count': len(short)},
            items=[f'{stay.unit.code} · {stay.batch.code}' for stay in short]))
    return said


def _seconds(day, site):
    return int(datetime.combine(day, time.min, tzinfo=zone_of(site)).timestamp())


def _float(value):
    return float(Decimal(value).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP))


def chart(line, height=None):
    """A row's chart: its projected stock a day at a time against 0 and the reorder level, the order-by day and the day
    it runs out marked, and the chart in words."""
    unit = 'kg'
    limits = [{'value': 0, 'status': 'critical', 'label': _('Zero')}]
    if line.reorder_kg:
        limits.append({'value': _float(line.reorder_kg), 'status': 'warning', 'label': _('Reorder level')})
    markers = []
    if line.order_by is not None:
        markers.append({'at': _seconds(max(line.order_by, line.today), line.site),
                        'label': _('Order by %(date)s') % {'date': _day(line.order_by)},
                        'status': 'critical' if line.status == feed_plan.CRITICAL else 'warning'})
    if line.runs_out is not None:
        markers.append({'at': _seconds(line.runs_out, line.site), 'status': 'critical',
                        'label': _('Runs out on %(date)s') % {'date': _day(line.runs_out)}})
    said = [(_('On hand'), quantity(line.on_hand)), (_('Need to the horizon'), quantity(line.need_kg)),
            (_('Runs out on'), _day(line.runs_out) if line.runs_out else _('Beyond the horizon')),
            (_('Order by'), _day(line.order_by) if line.order_by else DASH)]
    return {
        'key': f'{line.site.pk}-{line.feed.pk}', 'title': f'{line.feed.name} · {line.site.name}',
        'href': drill_url(line), 'label': _('Projected stock of %(feed)s at %(site)s, day by day') % {
            'feed': line.feed.name, 'site': line.site.name},
        'now': quantity(line.on_hand), 'status': line.status, 'statusText': status_label(line.status),
        'times': [_seconds(each.day, line.site) for each in line.days],
        'stock': [_float(each.stock_kg) for each in line.days],
        'limits': limits, 'markers': markers, 'said': said, 'unit': unit, 'zone': line.site.timezone,
        'range': [_seconds(line.today, line.site), _seconds(line.horizon, line.site)],
        'caption': _('From today to %(date)s; orders not delivered yet are not counted.') % {'date': _day(line.horizon)},
        **({'height': height} if height else {}),
    }


def charts_props(lines, height=None):
    return {'charts': [chart(line, height) for line in lines if line.needed],
            'words': {'stock': _('Projected stock'), 'empty': _('Nothing to draw: no need ahead.'),
                      'open': _('Open the feed’s plan')}}


# ---- the pages --------------------------------------------------------------------------------------------------
def _context(request, title):
    place = navigation.page('inventory:feed_plan')
    return {'title': title, 'eyebrow': f'{place.section.label} · {place.group.label}' if place.group.label
            else str(place.section.label), 'group': place.heading}


def _sites(plan):
    return sorted({line.site for line in plan.lines}, key=lambda site: site.name)


@permission_required(VIEW, raise_exception=True)
def page(request):
    """The feed plan: a row per site and feed, the notices, a chart per row; `?format=csv` every day as a file."""
    plan = feed_plan.plan()
    sites = _sites(plan)
    chosen = request.GET.get('site', '')
    if chosen not in {str(site.pk) for site in sites}:
        chosen = ''
    lines = [line for line in plan.lines if not chosen or str(line.site.pk) == chosen]
    if request.GET.get('format') == 'csv':
        return csv_response(lines, 'feed-plan.csv')
    context = _context(request, _('Feed plan'))
    csv_url = f"{reverse('inventory:feed_plan')}?{urlencode({**({'site': chosen} if chosen else {}), 'format': 'csv'})}"
    filters = [L.choice('site', _('Site'), chosen, [('', _('All sites'))] + [(site.pk, site.name) for site in sites])]
    site_id = next((site.pk for site in sites if str(site.pk) == chosen), None)
    said = notices(request, plan, site_id)
    said.insert(0, L.notice('file', 'neutral', _('Every day of every row is in the file.'),
                            link=(csv_url, _('Download every day (CSV)')),
                            more=[(reverse('inventory:storage'), _('Storage')),
                                  (reverse('farm:productionplan_list'), _('Production plans'))]))
    context['props'] = L.page_props(
        request, label=_('Feed plan'), columns=columns(), rows=[row(line) for line in lines], filters=filters,
        notices=said, lines=[how_line(), rules_line(plan.need)],
        empty={'title': _('Nothing to plan yet'), 'text': _('No feed is needed by a batch in stock, and none is on hand '
                                                          'at a site.'), 'link': None, 'add': None})
    context.update(charts=charts_props(lines), csv_url=csv_url, lines=lines, sites=sites, chosen=chosen)
    return render_page(request, 'inventory/feed_plan_next.html' if is_next(request) else 'inventory/feed_plan.html',
                       context)


def eaters_section(request, line):
    can_open = request.user.has_perm(GROWTH)
    rows = []
    for eater in line.eaters:
        stay = eater.stay
        target = (_('%(target)s, reached on %(date)s') % {'target': grams(stay.target_g), 'date': _day(stay.reached)}
                  if stay.reached else grams(stay.target_g) if stay.target_g is not None else _('No target'))
        rows.append(L.row(f'{stay.unit.pk}-{stay.batch.pk}', {
            'unit': L.cell(f'{stay.unit.code} · {stay.batch.code}', href=growth_url(stay) if can_open else None,
                           strong=True, sub=[stay.why] if stay.why else []),
            'fish': L.cell(fish(stay.fish)), 'weight': L.cell(grams(stay.weight_g)),
            'target': L.cell(target), 'until': L.cell(_day(stay.end)),
            'eats': L.cell(f'{_day(eater.first)} – {_day(eater.last)}'),
            'kg': L.cell(quantity(eater.kg), strong=True)}))
    return L.section('eaters', _('Batches in units that eat it'), [
        L.column('unit', _('Unit · batch')), L.column('fish', _('Fish'), numeric=True),
        L.column('weight', _('Average now'), numeric=True), L.column('target', _('Target')),
        L.column('until', _('Counted to')), L.column('eats', _('Eats it')),
        L.column('kg', _('Need of it'), numeric=True)], rows,
        lines=[] if rows else [_('No batch in stock here eats it within the horizon.')])


def days_rows(line):
    return [L.row(each.day.isoformat(), {
        'date': L.cell(_day(each.day)), 'need': L.cell(quantity(each.need_kg) if each.need_kg else DASH),
        'stock': L.cell(quantity(each.stock_kg), strong=each.stock_kg < 0)},
        status='critical' if each.stock_kg < 0 else 'warning' if line.reorder_kg and each.stock_kg < line.reorder_kg
        else None) for each in line.days]


@permission_required(VIEW, raise_exception=True)
def line_page(request, site_pk, feed_pk):
    """A feed at a site: its row, the batches in units that eat it, every day's need and projected stock, its chart;
    `?format=csv` its days as a file."""
    site = get_object_or_404(Site.all_objects, pk=site_pk)
    feed = get_object_or_404(Feed.all_objects, pk=feed_pk)
    plan = feed_plan.plan()
    line = next((each for each in plan.lines if each.site.pk == site.pk and each.feed.pk == feed.pk), None)
    if line is None:
        raise Http404
    if request.GET.get('format') == 'csv':
        return csv_response([line], f'feed-plan-{site.code}-{feed.code}.csv')
    context = _context(request, _('Feed plan · %(feed)s · %(site)s') % {'feed': feed.name, 'site': site.name})
    url = reverse('inventory:feed_plan_line', args=[site.pk, feed.pk])
    csv_url = f'{url}?format=csv'
    said = [L.notice('file', 'neutral', _('Every day is in the file.'), link=(csv_url, _('Download every day (CSV)')),
                     more=[(f"{reverse('inventory:feed_plan')}?{urlencode({'site': site.pk})}", _('Back to the feed plan'))])]
    said += notices(request, plan, site.pk)
    summary = L.section('summary', _('Feed plan'), columns(), [row(line, href=False)])
    context['props'] = L.page_props(
        request, label=context['title'], columns=[L.column('date', _('Date')),
                                                  L.column('need', _('Need'), numeric=True),
                                                  L.column('stock', _('Projected stock'), numeric=True)],
        rows=days_rows(line), notices=said, lines=[how_line()], empty=_('No day is planned.'),
        sections=[summary, eaters_section(request, line)], table_label=_('Day by day'))
    context.update(charts=charts_props([line], height=320), csv_url=csv_url, line=line)
    return render_page(request, 'inventory/feed_plan_next.html' if is_next(request) else 'inventory/feed_plan.html',
                       context)


# ---- the file ---------------------------------------------------------------------------------------------------
COLUMNS = ('site', 'feed_code', 'feed', 'date', 'need_kg', 'projected_stock_kg', 'on_hand_kg', 'reorder_level_kg',
           'lead_time_days', 'lead_time_source', 'runs_out_on', 'order_by', 'status')


def _plain(value, places=3):
    return '' if value is None else f'{Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):f}'


def csv_response(lines, name):
    """Every day of these rows as a file: English column names, a decimal point, ISO dates, whatever the reader's
    language, for a spreadsheet or a program."""
    response = HttpResponse(content_type='text/csv; charset=utf-8',
                            headers={'Content-Disposition': f'attachment; filename="{name}"'})
    writer = csv.writer(response)
    writer.writerow(COLUMNS)
    for line in lines:
        lead = line.lead
        for each in line.days:
            writer.writerow([line.site.name, line.feed.code, line.feed.name, each.day.isoformat(), _plain(each.need_kg),
                             _plain(each.stock_kg), _plain(line.on_hand), _plain(line.reorder_kg),
                             '' if lead.days is None else lead.days, lead.source,
                             line.runs_out.isoformat() if line.runs_out else '',
                             line.order_by.isoformat() if line.order_by else '', line.status])
    return response
