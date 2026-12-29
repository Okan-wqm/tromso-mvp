"""Operations › Sea chemistry map: Copernicus Marine's water chemistry at the farm's sites (README, Sea chemistry map). The
place asked about is always a site's own, the coordinates given on its page. The page's island asks this server for
everything it draws (the tiles, a site's water, its days, the kept history of its temperature and oxygen); this server asks
Copernicus (seamap/client.py). So the browser talks to no other address, and a person without the right to read the water
gets nothing."""
import csv
import math
from datetime import timedelta
from uuid import UUID

from django.contrib.auth.decorators import permission_required
from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, gettext_lazy, pgettext
from django.views.decorators.http import require_GET, require_POST

from core import navigation
from core.crud import render_page
from core.dates import company_today, read_day, show_day
from farm.models import Site
from farm.templatetags.stock import number

from . import client, history as sea_history, read, wmts
from .catalogue import BY_KEY, DEPTHS, QUANTITIES, SATELLITE, region

READ = 'farm.view_watermeasurement'
BACK = (30, 90)                     # the days behind today a chart can show
HISTORY_BACK = (90, 365, 730)       # the same of the kept history
WEEK = timedelta(days=7)
YEAR = timedelta(days=365)
MOST_AHEAD = 30                     # no product forecasts further
SETTLED, FRESH = 86400, 1800        # seconds a browser keeps a tile: a day long past, a day still worked on
KINDS = {SATELLITE: gettext_lazy('Satellite'), 'model': gettext_lazy('Model')}


class Refused(Exception):
    """The address asks for something the map does not have: a 400 with why."""


def _number(request, name, low, high):
    try:
        found = float(request.GET.get(name, ''))
    except ValueError:
        found = math.nan
    if not low <= found <= high:                    # a NaN is in no range
        raise Refused(_('“%(name)s” must be a number from %(low)s to %(high)s.') % {'name': name, 'low': low, 'high': high})
    return found


def _quantity(request):
    found = BY_KEY.get(request.GET.get('quantity', ''))
    if found is None:
        raise Refused(_('The map has no such quantity.'))
    return found


def _day(request, today):
    found = read_day(request.GET.get('day', ''))
    if found is None or found > today + timedelta(days=MOST_AHEAD):
        raise Refused(_('Give a day as dd.mm.yyyy, at most %(days)s days ahead.') % {'days': MOST_AHEAD})
    return found


def _site(values):
    """The site asked for, which has coordinates."""
    try:
        site = Site.objects.filter(pk=UUID(values.get('site', ''))).first()
    except ValueError:
        site = None
    if site is None:
        raise Refused(_('There is no such site.'))
    if site.latitude is None or site.longitude is None:
        raise Refused(_('This site has no coordinates yet.'))
    return site


def _place(request):
    """The coordinates of the site asked for, and how far from it its sea may be read."""
    site = _site(request.GET)
    return float(site.latitude), float(site.longitude), site.sea_reach_km


def _kept_site(values):
    """The site asked for, whose history is kept."""
    site = _site(values)
    if not sea_history.keeps(site):
        raise Refused(_('A history is kept for sea cage sites that are not closed.'))
    return site


def _depth(request):
    return _number(request, 'depth', 0, 6000) if 'depth' in request.GET else 0.0


def answers(view):
    """What a data view may raise, as JSON the page reads: 400 for a question it cannot ask, 503 when no slot is free or
    Copernicus does not answer (the page asks again)."""
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except Refused as error:
            return JsonResponse({'error': str(error)}, status=400)
        except client.Unavailable as error:
            busy = error.reason == 'busy'               # with it the page asks for longer: its turn comes
            return JsonResponse({'error': str(DOWN_WORDS[error.reason])}, status=503, headers={'Retry-After': '1'} if busy else {})
    wrapped.__name__, wrapped.__doc__ = view.__name__, view.__doc__
    return wrapped


DOWN_WORDS = {
    'busy': gettext_lazy('The map is busy with other questions.'),
    'timeout': gettext_lazy('Copernicus Marine did not answer in time.'),
    'down': gettext_lazy('Copernicus Marine does not answer at the moment.'),
    'changed': gettext_lazy('Copernicus Marine changed this product’s unit. Its values are not shown until it is checked.'),
}


# ---- what the page says ------------------------------------------------------------------------------------------------
def _directions():
    return [pgettext('direction', 'north'), pgettext('direction', 'north-east'), pgettext('direction', 'east'),
            pgettext('direction', 'south-east'), pgettext('direction', 'south'), pgettext('direction', 'south-west'),
            pgettext('direction', 'west'), pgettext('direction', 'north-west')]


def grid_text(layer):
    return (_('%(metres)s m cells') % {'metres': round(layer.grid_km * 1000)} if layer.grid_km < 1 else
            _('%(km)s km cells') % {'km': formats.number_format(layer.grid_km)})


def _figure(value, quantity):
    if value is None:
        return ''
    if round(value, quantity.decimals) == 0 and value > 0:
        return '<' + formats.number_format(10 ** -quantity.decimals, quantity.decimals)
    return formats.number_format(round(value, quantity.decimals), quantity.decimals)


def said(quantity, found, asked, today, reach):
    """One quantity of a place as the page shows it: the value and what it is, or why there is none."""
    row = {'key': quantity.key, 'name': str(quantity.name), 'unit': quantity.unit, 'kind': quantity.kind,
           'kindText': str(KINDS[quantity.kind])}
    if isinstance(found, read.Missing):
        return {**row, 'value': None, 'text': '', 'reason': _reason(found, reach), 'failed': found.reason == read.DOWN}
    layer = found.layer
    if found.beside:
        where = _('%(km)s km to the %(direction)s') % {
            'km': number(found.km, 0 if found.km >= 10 else 1),
            'direction': _directions()[round(found.bearing / 45) % 8]}
    else:
        where = ''
    return {
        **row, 'value': found.value, 'text': _figure(found.value, quantity), 'day': found.day.isoformat(),
        'dayText': show_day(found.day), 'older': found.day != asked, 'forecast': quantity.kind == 'model' and found.day > today,
        'depth': _('surface') if found.depth is None or found.depth < 2 else
                 _('%(depth)s m deep') % {'depth': number(found.depth)},
        'instead': _('Nothing from the %(source)s for this day') % {
            'source': ', '.join(str(each.name) for each in found.passed)} if found.passed else '',
        'source': str(layer.name), 'grid': grid_text(layer), 'where': where, 'km': round(found.km, 1),
        'latitude': found.latitude, 'longitude': found.longitude, 'link': layer.link,
    }


def _reason(missing, reach):
    if missing.reason in (read.DOWN, read.CHANGED):
        return str(DOWN_WORDS[missing.reason])
    if missing.reason == read.NO_DAY and missing.first is not None:
        return _('Nothing for this day: the product begins on %(day)s.') % {'day': show_day(missing.first)}
    if missing.reason == read.NO_DAY and missing.last is not None:
        return _('Nothing for this day; the newest is of %(day)s.') % {'day': show_day(missing.last)}
    if missing.reason == read.NO_VIEW:
        return _('No satellite view in the last %(days)s days: cloud, or too little light.') % {'days': read.LOOK_BACK}
    if missing.reason == read.NO_SEA:
        return _('No sea at this depth within %(km)s km in the model.') % {'km': reach}
    if missing.reason == read.NO_DAY:
        return _('Nothing for this day.')
    return _('No product covers this place.')


# ---- the page ----------------------------------------------------------------------------------------------------------
@require_GET
@permission_required(READ, raise_exception=True)
def page(request):
    """The water of the farm's sites: the map round the chosen one, its values and its days. The choice (site, quantity, day, depth) is
    the address, so a view can be linked to."""
    today = company_today()
    everyone = list(Site.objects.order_by('name'))
    placed = [site for site in everyone if site.latitude is not None and site.longitude is not None]
    # a sea site first: this is the open water's chemistry, not a tank's
    placed.sort(key=lambda site: site.type != Site.Type.SEA_CAGE)
    props = {
        'sites': [{'id': str(site.pk), 'code': site.code, 'name': site.name, 'latitude': float(site.latitude),
                   'longitude': float(site.longitude), 'region': region(float(site.latitude), float(site.longitude)),
                   'depth': site.sea_depth_m, 'keeps': sea_history.keeps(site), 'temperatureSource': site.get_temperature_source_display(),
                   'editUrl': reverse('farm:site_edit', args=[site.pk]) if request.user.has_perm('farm.change_site') else ''}
                  for site in placed],
        'unplaced': len(everyone) - len(placed),
        'sitesUrl': reverse('farm:site_list') if request.user.has_perm('farm.view_site') else '',
        'quantities': [{
            'key': quantity.key, 'name': str(quantity.name), 'unit': quantity.unit, 'decimals': quantity.decimals,
            'kind': quantity.kind, 'kindText': str(KINDS[quantity.kind]), 'help': str(quantity.help), 'log': quantity.log,
            'ranges': {key: list(ends) for key, ends in quantity.ranges.items()},
        } for quantity in QUANTITIES],
        'depths': [{'value': depth, 'label': _('Surface') if depth == 0 else f'{depth} m'} for depth in DEPTHS],
        'back': list(BACK), 'csrfToken': get_token(request),
        'today': today.isoformat(), 'locale': request.LANGUAGE_CODE,
        'chosen': {name: request.GET.get(name, '') for name in ('site', 'quantity', 'day', 'depth')},
        # what the page asks lies under its own address (seamap/urls.py); an address without its question answers a 400, so
        # none is given as one
        'home': reverse('seamap:map'),
        'words': words(), 'history': history_words(),
    }
    place = navigation.place(READ)
    return render_page(request, 'seamap/map.html', {
        'title': _('Sea chemistry map'), 'eyebrow': place.section.label, 'props': props})


def words():
    return {
        'site': _('Site'), 'quantity': pgettext('what is measured', 'Quantity'), 'day': _('Day'), 'depth': _('Depth'), 'today': _('Today'),
        'earlier': _('One day earlier'), 'later': _('One day later'),
        'waterAt': _('Water at %(site)s'),
        'reading': _('Reading Copernicus Marine…'), 'readingMap': _('Drawing the map…'),
        'mapIncomplete': _('The map is incomplete: some parts did not arrive.'), 'again': _('Try again'),
        'failed': _('The values could not be read'), 'noLayer': _('Nothing to draw for this day.'), 'noValue': _('No value'),
        'forecast': _('Forecast'), 'colours': _('Colours from'), 'to': _('to'), 'reset': _('Standard colours'),
        'drawn': _('How the sea is drawn'), 'smooth': _('Smooth'), 'cells': _('In cells'),
        'smoothNote': _('The colours run smoothly from cell to cell; each figure is its own cell’s.'),
        'badColours': _('Give two numbers, the lower one first.'),
        'badColoursLog': _('Give two numbers above zero, the lower one first.'),
        'badDay': _('Give the date as dd.mm.yyyy, e.g. 06.11.2026.'),
        'days': _('%(quantity)s day by day'), 'back': _('%(days)s days back'), 'csv': _('Download CSV'),
        'noDays': _('No day has a value here.'), 'point': _('Point at a chart to read a day’s values.'),
        'unknownSite': _('The address names a site that is not here, or has no coordinates: this is %(site)s.'),
        'ahead': _('Dashed: forecast.'),
        'lowest': _('Lowest'), 'highest': _('Highest'),
        'daysEmpty': _('%(days)s days have no value at Copernicus; they are left blank.'),
        'daysFailed': _('%(days)s days did not arrive; they are left out, not zero.'),
        'map': _('Map of the sea round the site'), 'zoomIn': _('Zoom in'), 'zoomOut': _('Zoom out'),
        'unplaced': _('Sites without coordinates, not shown here: %(count)s.'),
        'noSites': _('No site has coordinates yet. Give a site its coordinates and its water is shown here.'), 'sites': _('Sites'),
        'credit': _('Generated using E.U. Copernicus Marine Service Information'), 'baseCredit': _('Base map: EMODnet Bathymetry'),
        'about': _('These are Copernicus’ figures for the open sea round the place, not measurements at the cages. Nothing '
                   'here raises an alarm. A model can be wrong: hold an unlikely figure against your own measurement.'),
    }


def history_words():
    """The words of the kept history's plate, with the stretches it can show and the rows of its table (`_spans`)."""
    return {
        'title': _('Temperature and oxygen for the feeding plan'),
        'back': [{'days': days, 'label': label} for days, label in zip(HISTORY_BACK, (_('3 months'), _('1 year'), _('2 years')))],
        'spans': [_('The last 7 days'), _('Today'), _('Tomorrow'), _('The next 7 days'), _('The same 7 days a year ago')],
        'left': _('Reading the history from Copernicus Marine: %(days)s days left.'),
        'stopped': _('The rest of the history could not be read now'), 'period': _('Period'),
        'reads': _('The feeding of this site reads its temperature from: %(source)s.'), 'change': _('Change'),
        'about': _('Figures of Copernicus’ models for the open sea at the site’s own depth, kept day by day; not measured in '
                   'the pens. The table gives the mean of the days that have a figure.'),
    }


# ---- what the page asks ------------------------------------------------------------------------------------------------
@require_GET
@permission_required(READ, raise_exception=True)
@answers
def layers(request):
    """The map's layers of a quantity for a day: each with the day its picture is of (a satellite's newest when the day has
    none yet, said), and the colours."""
    today, quantity = company_today(), _quantity(request)
    day, depth = _day(request, today), _depth(request)
    low, high = _ends(request, quantity)
    rows, ramp, down = [], None, 0
    with client.slot('data'):
        for number, layer in enumerate(quantity.layers):
            try:
                held = wmts.versions(layer)
                drawn = wmts.for_day(layer, day)
                shown = day if drawn else None
                if drawn is None and layer.kind == SATELLITE and held:
                    newest = max(last for each in held for _first, last in each.spans)
                    if timedelta(0) <= day - newest <= timedelta(days=read.LOOK_BACK):
                        shown, drawn = newest, wmts.for_day(layer, newest)
                if drawn is not None and ramp is None:
                    ramp = wmts.colours(quantity, layer, drawn, low, high)
            except client.Unavailable:
                down += 1
                continue
            if drawn is None:
                continue
            level = drawn.level(depth)
            rows.append({'number': number, 'name': str(layer.name), 'area': list(layer.area), 'day': shown.isoformat(),
                         'dayText': show_day(shown), 'older': shown != day, 'grid': grid_text(layer),
                         'forecast': layer.kind != SATELLITE and shown > today, 'link': layer.link, 'doi': layer.doi,
                         'cellZoom': wmts.cell_zoom(layer), 'depth': None if level is None else round(max(0.0, -float(level)), 1)})
    if down and not rows:
        raise client.Unavailable('down')
    # an older picture is not drawn where a newer one reaches: beside it, it would pass for the same day
    rows = [row for row in rows if not any(other['day'] > row['day'] and _within(row['area'], other['area']) for other in rows)]
    return JsonResponse({'layers': rows, 'colours': ramp or [], 'down': down})


def _within(inner, outer):
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def _ends(request, quantity):
    low, high = _number(request, 'low', -1e6, 1e6), _number(request, 'high', -1e6, 1e6)
    if low >= high or (quantity.log and low <= 0):
        raise Refused(_('Give two numbers above zero, the lower one first.') if quantity.log else
                      _('Give two numbers, the lower one first.'))
    return low, high


@require_GET
@permission_required(READ, raise_exception=True)
@answers
def water(request):
    """Every quantity at a site on a day and at a depth."""
    today = company_today()
    latitude, longitude, reach = _place(request)
    day = _day(request, today)
    found = read.everything_at(QUANTITIES, latitude, longitude, day, _depth(request), today, reach)
    return JsonResponse({'rows': [said(quantity, found[quantity.key], day, today, reach) for quantity in QUANTITIES]})


def _days_of(request):
    today, quantity = company_today(), _quantity(request)
    latitude, longitude, reach = _place(request)
    back = int(_number(request, 'back', 1, max(BACK)))
    day = _day(request, today)
    return today, quantity, day, reach, read.day_by_day(quantity, latitude, longitude, day, _depth(request), today, back, reach)


@require_GET
@permission_required(READ, raise_exception=True)
@answers
def days(request):
    """One quantity at a site day by day, the forecast after today."""
    today, quantity, day, reach, found = _days_of(request)
    if isinstance(found, read.Missing):
        return JsonResponse({'reason': _reason(found, reach), 'days': [], 'values': [], 'failed': 0, 'empty': 0, 'of': None})
    return JsonResponse({
        'days': [each.isoformat() for each in found.days], 'values': found.values, 'failed': found.failed, 'reason': '',
        'empty': sum(value is None for value in found.values) - found.failed,
        'of': said(quantity, found.found, day, today, reach)})


@require_GET
@permission_required(READ, raise_exception=True)
@answers
def days_csv(request):
    """The days of the chart as CSV, each with the product it is from."""
    today, quantity, _asked, reach, found = _days_of(request)
    if isinstance(found, read.Missing):
        raise Refused(_reason(found, reach))
    response = HttpResponse(content_type='text/csv; charset=utf-8',
                            headers={'Content-Disposition': f'attachment; filename="sea-{quantity.key}.csv"'})
    writer = csv.writer(response)
    writer.writerow(['day', 'quantity', 'value', 'unit', 'kind', 'forecast', 'depth_m', 'cell_latitude', 'cell_longitude',
                     'product', 'doi'])
    place = found.found
    for each, value in zip(found.days, found.values):
        writer.writerow([each.isoformat(), quantity.key, '' if value is None else repr(round(value, 5)), quantity.unit,
                         quantity.kind, int(quantity.kind != SATELLITE and each > today),
                         '' if place.depth is None else round(place.depth, 2), round(place.latitude, 4),
                         round(place.longitude, 4), place.layer.product, place.layer.doi])
    return response


def _spans(kept, quantity, today):
    """The figures the feeding of the days ahead is planned by, as the page's table shows them."""
    day = timedelta(days=1)
    found = []
    for first, last in ((today - WEEK, today - day), (today, today), (today + day, today + day), (today + day, today + WEEK),
                        (today + day - YEAR, today + WEEK - YEAR)):
        span = sea_history.span(kept.days, first, last)
        sub = []
        if span.known and span.asked > 1:
            sub.append(_('%(lowest)s to %(highest)s') % {'lowest': _figure(span.lowest, quantity),
                                                         'highest': _figure(span.highest, quantity)})
        if span.known < span.asked and span.asked > 1:
            sub.append(_('%(known)s of %(asked)s days') % {'known': span.known, 'asked': span.asked})
        found.append({'text': _figure(span.mean, quantity), 'sub': ' · '.join(sub)})
    return found


def _history_said(site, today):
    """The kept history of a site as the page draws it: no question abroad."""
    kept = {key: sea_history.kept(site, key, today) for key in sea_history.KEYS}
    last = max([today] + [each.place.ends for each in kept.values() if each.layer is not None])
    days = [today - timedelta(days=sea_history.DAYS_BACK - step)
            for step in range(sea_history.DAYS_BACK + (last - today).days + 1)]
    series = []
    for key, each in kept.items():
        quantity, place = BY_KEY[key], each.place
        row = {'key': key, 'name': str(quantity.name), 'unit': quantity.unit, 'decimals': quantity.decimals,
               'values': [each.days[day].value if day in each.days else None for day in days],
               'spans': _spans(each, quantity, today), 'reason': '', 'source': '', 'notes': []}
        if place is not None and place.reason:
            row['reason'] = _reason(read.Missing(place.reason), site.sea_reach_km)
        elif each.layer is not None:
            km = sea_history.km_away(site, place)
            row['source'] = ' · '.join([
                str(each.layer.name), grid_text(each.layer),
                _('%(depth)s m deep') % {'depth': number(abs(float(place.level or 0)))},
                _('cell %(km)s km from the site') % {'km': number(km, 1)}])
            if place.begins > days[0]:
                row['notes'].append(_('Copernicus’ dataset begins on %(day)s.') % {'day': show_day(place.begins)})
            empty = sum(item.value is None for item in each.days.values())
            if empty:
                row['notes'].append(words()['daysEmpty'] % {'days': empty})
            newest = max((item.read_on for item in each.days.values()), default=None)
            if newest is not None and today - newest > timedelta(days=1):
                row['notes'].append(_('Last read on %(day)s: Copernicus Marine has not answered since.') % {
                    'day': show_day(newest)})
        series.append(row)
    return {'days': [day.isoformat() for day in days], 'series': series,
            'left': sum(sea_history.left(site, key, today) for key in sea_history.KEYS)}


@require_GET
@permission_required(READ, raise_exception=True)
@answers
def history(request):
    """The temperature and the oxygen kept of a site's sea, two years back and the days ahead, and how many days are still
    to be read."""
    return JsonResponse(_history_said(_kept_site(request.GET), company_today()))


@require_POST
@permission_required(READ, raise_exception=True)
@answers
def history_fill(request):
    """Reads the next part of a site's history from Copernicus and answers with what is kept then: of the first quantity that
    has days left and gets an answer, so one that keeps failing does not hold up the other."""
    site, today = _kept_site(request.POST), company_today()
    failed = None
    for key in sea_history.KEYS:
        if sea_history.left(site, key, today):
            try:
                sea_history.fill(site, key, today)
                break
            except client.Unavailable as error:
                failed = failed or error
    else:
        if failed is not None:
            raise failed
    return JsonResponse(_history_said(site, today))


@require_GET
@permission_required(READ, raise_exception=True)
@answers
def history_csv(request):
    """The kept history as CSV: a row per day and quantity, each with its source and the day it was read."""
    site, today = _kept_site(request.GET), company_today()
    response = HttpResponse(content_type='text/csv; charset=utf-8',
                            headers={'Content-Disposition': 'attachment; filename="sea-history.csv"'})
    writer = csv.writer(response)
    writer.writerow(['day', 'quantity', 'value', 'unit', 'forecast', 'depth_m', 'cell_latitude', 'cell_longitude', 'product',
                     'doi', 'read_on'])
    for key in sea_history.KEYS:
        kept, quantity = sea_history.kept(site, key, today), BY_KEY[key]
        for day, row in sorted(kept.days.items()):
            writer.writerow([day.isoformat(), key, '' if row.value is None else repr(round(row.value, 5)), quantity.unit,
                             int(day > today), abs(float(row.level or 0)), row.latitude, row.longitude, kept.layer.product,
                             kept.layer.doi, row.read_on.isoformat()])
    return response


def _picture(body, seconds):
    if body is None:
        raise Http404
    return HttpResponse(body, content_type='image/png', headers={'Cache-Control': f'private, max-age={seconds}'})


def _on_map(zoom, x, y):
    if not (0 <= zoom <= 14 and x < 2 ** zoom and y < 2 ** zoom):
        raise Http404


@require_GET
@permission_required(READ, raise_exception=True)
@answers
def tile(request, key, number, zoom, x, y):
    """One tile of a layer, coloured from `low` to `high` in the unit the page shows."""
    quantity = BY_KEY.get(key)
    if quantity is None or number >= len(quantity.layers):
        raise Http404
    _on_map(zoom, x, y)
    today = company_today()
    day, layer = _day(request, today), quantity.layers[number]
    low, high = _ends(request, quantity)
    drawn = wmts.for_day(layer, day, wait=0, lane='tile')
    if drawn is None:
        raise Http404
    return _picture(wmts.tile(quantity, layer, drawn, zoom, x, y, day, _depth(request), low, high, today),
                    SETTLED if day < today - wmts.SETTLED else FRESH)


@require_GET
@permission_required(READ, raise_exception=True)
@answers
def base(request, zoom, x, y):
    """One tile of the base map."""
    _on_map(zoom, x, y)
    return _picture(wmts.base_tile(zoom, x, y), 30 * SETTLED)
