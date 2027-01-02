"""Operations › Feeding: the Meal board (today's ration and meals per unit with fish), Records (every feeding
with its filters, and by unit and day the calculated ration against the feed given), and the dialogs to record
a feeding (from a unit's drawer on Production units, from Records, or a meal from the board) and to void one. The
dialogs are the stock's (farm/stock/views.py): the shared dialog or a page, the form posted to itself, the
server's reasons on their fields (422), and back to the page they were opened from. The rations are computed on
read (farm/feeding/ration.py, projection.py), nothing about them is stored.

Who may do what: reading the board and Records needs view on the feeding records, recording one add, voiding one
delete (config/access.py); the buttons a person cannot use are not shown, and the views refuse them too."""
from datetime import time, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

from core import already, dialogs, elapsed, navigation, query
from core.crud import DRAFT, done, render_page
from core.dates import read_day
from core.ui import is_next

from .. import onward, placements
from ..clocks import clocks, own_days
from ..forms.feeding import FeedingForm, feed_label
from ..forms.stock import VoidForm
from ..handling import check
from ..handling.fasting import fast_broken, fasting_on, feeding_stops
from ..health import withdrawal as health_withdrawal
from ..models import Batch, Feed, FeedingRecord, ProductionDepartment, Site, System, Tank
from ..models.feeding import FeedTarget
from ..models.site import zone_of
from ..stock import read as stock_read, views as stock_views
from ..stock.dates import earliest, local_today, shown_date
from ..stock.services import AlreadyRecorded
from ..templatetags.feeding import amount
from ..templatetags.stock import measured_unread, tonnes
from . import export, meal_water, pages, read, services
from .temperature import temperature_for

VIEW, RECORD, VOID = services.VIEW, services.RECORD, services.VOID
RECORDS, BOARD = 'farm:feeding_records', 'farm:meal_board'
FILTERS = ('site', 'unit', 'batch', 'feed', 'from', 'to', 'voided')
DAY_FILTERS = ('site', 'unit', 'batch', 'from', 'to')
DAYS, LIST = 'days', ''
PAGE_SIZE = 50
HISTORY = 10    # feedings listed in a unit's drawer
SPAN = 31       # the days one page of Records by unit and day covers at most


def _context(url_name=RECORDS, **extra):
    """The page's title, the menu entry's label, and above it where the entry sits (Operations · Feeding)."""
    place = navigation.page(url_name)
    eyebrow = ' · '.join(str(label) for label in (place.section.label, place.group.label) if label)
    return {'title': place.entry.label, 'eyebrow': eyebrow, **extra}


def _page(request, template, context, props):
    """The classic page, or in the new look (core.ui.is_next) the shared list page with the props of farm/feeding/pages.py
    (`props`: their builder, given the request and the classic page's context)."""
    if is_next(request):
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': props(request, context)})
    return render_page(request, template, context)


def _back(request, unit=None):
    """Where a dialog goes back to: the page it was opened from (`next`, the list with its filters), else
    Production units with the unit's drawer open (the stock dialogs' rule)."""
    return stock_views._back(request, unit)


def _with_next(url, request):
    return f'{url}?{urlencode({"next": request.get_full_path()})}'


# ---- the list ------------------------------------------------------------------------------------
# what a person may sort the records by (core.query.Sorting), by the columns of farm/feeding/pages.py
SORTS = {'date': ('date', 'time'), 'unit': 'unit__code', 'feed': 'feed__name', 'given': 'amount_kg'}


def _filtered(params, request):
    """The records the filters choose, voided ones only when asked for, newest first; and the filters'
    choices. A value that names nothing is dropped (core.query.named)."""
    records = FeedingRecord.all_objects.select_related(
        'unit__production_department__site', 'feed', 'feeder', 'created_by', 'deleted_by')
    if params['voided'] != '1':
        params['voided'] = ''
        records = records.filter(is_deleted=False)
    everything = records
    choices = {
        # Through the feedings the person may see (core.sealing), never a join that reaches a sealed one.
        'site': Site.objects.filter(pk__in=FeedingRecord.objects.values('unit__production_department__site'))
        .order_by('name'),
        'unit': Tank.all_objects.filter(pk__in=FeedingRecord.objects.values('unit')).order_by('code'),
        'feed': Feed.all_objects.filter(pk__in=FeedingRecord.objects.values('feed')).order_by('name'),
        'batch': Batch.objects.order_by('-input_date', '-code'),
    }
    chosen = query.chosen(params, choices, {'site': Site.all_objects, 'unit': Tank.all_objects, 'feed': Feed.all_objects,
                                            'batch': Batch.all_objects})
    for key, lookup in (('site', 'unit__production_department__site'), ('unit', 'unit'), ('feed', 'feed')):
        if chosen[key] is not None:
            records = records.filter(**{lookup: chosen[key]})
    for key, lookup in (('from', 'date__gte'), ('to', 'date__lte')):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
        if day:
            records = records.filter(**{lookup: day})
    if chosen['batch'] is not None:
        records = records.filter(pk__in=read.records_of_batch(chosen['batch'], records))
    return records, choices, everything


@permission_required(VIEW, raise_exception=True)
def feeding_records(request):
    """Records: the feeding records (the list), or by unit and day the calculated ration and the feed given."""
    if request.GET.get('view') == DAYS:
        return _by_day(request)
    params = {key: request.GET.get(key, '').strip() for key in FILTERS}
    records, choices, everything = _filtered(params, request)
    if request.GET.get('format') in export.FILES:
        return export.answer(records, request.GET['format'] == 'excel')
    totals = records.aggregate(count=Count('pk'), kilos=read.given(), **export.FIRST_AND_LAST)
    sorting = query.Sorting(request, SORTS)
    page = query.paged(sorting.applied(records), PAGE_SIZE, request.GET.get('page'))
    rows = list(page.object_list)
    fed = read.batches_fed(rows)
    outside = read.fed_outside(rows)                     # counted at the table's nearest column (8-G1)
    # the voided ones entered again, through the live records the person sees (a column, no join into them)
    replaced = set(FeedingRecord.objects.filter(replaces__in=[row.pk for row in rows if row.is_deleted])
                   .values_list('replaces', flat=True))
    can_void, can_record = request.user.has_perm(VOID), request.user.has_perm(RECORD)
    here = request.get_full_path()
    kept = {key: value for key, value in params.items() if value}
    return _page(request, 'farm/feeding_list.html', _context(
        rows=[{
            'record': record,
            'batches': fed.get(record.pk, []),
            'outside': record.pk in outside,
            'void_url': f'{reverse("farm:feeding_void", args=[record.pk])}?{urlencode({"next": here})}'
            if can_void and not record.is_deleted and record.date >= earliest(record.unit) else '',
            'again_url': _again_url(record, here, replaced) if can_record else '',
        } for record in rows],
        page=page, pager_query=urlencode(kept | sorting.kept), params=params, choices=choices, sorting=sorting,
        there_are=everything.count(), count_line=ngettext('%(count)d record', '%(count)d records', totals['count']) % {'count': totals['count']},
        kilos=totals['kilos'] or 0,
        filtered=bool({key for key in kept if key != 'voided'}),
        clear_url=reverse('farm:feeding_records'), views=_views(request, LIST),
        record_url=_with_next(reverse('farm:feeding_new'), request) if request.user.has_perm(RECORD) else '',
        files={form: f'{reverse(RECORDS)}?{urlencode({**kept, "format": form})}' for form in export.FILES},
        file_holds=_file_holds(export.days(totals['first'], totals['last'])),
    ), pages.records_props)


def _file_holds(span):
    """What the list's file holds (`export.days`), in words; '' of no feedings."""
    if span is None:
        return ''
    first, last, cut = span
    said = _('The feedings chosen from %(start)s to %(end)s are in the file.') % {'start': shown_date(first), 'end': shown_date(last)}
    return said if not cut else said + ' ' + ngettext(
        'A file holds at most %(days)d day: choose the days of earlier feedings for a file of theirs.',
        'A file holds at most %(days)d days: choose the days of earlier feedings for a file of theirs.',
        export.FILE_DAYS) % {'days': export.FILE_DAYS}


def _views(request, current):
    """The two views of Records, each keeping the filters they share."""
    shared = {key: request.GET.get(key, '') for key in DAY_FILTERS if request.GET.get(key)}
    url = reverse(RECORDS)
    return [{'label': _('Feeding records'), 'url': f'{url}?{urlencode(shared)}' if shared else url,
             'current': current == LIST},
            {'label': _('By unit and day'), 'url': f'{url}?{urlencode({"view": DAYS, **shared})}',
             'current': current == DAYS}]


def _deleted_since(first):
    """The deleted units that held fish on `first` or later (FED-11: a tank emptied and deleted this week had been fed, and
    the days said 0 kg where the list said 10): their days are the farm's as before, marked as deleted. Through the sealed
    manager, as every unit of the page."""
    gone = list(Tank.all_objects.filter(is_deleted=True).select_related('production_department__site'))
    held = stock_read.left_within(gone, lambda _unit: first) if gone else {}
    return [unit for unit in gone if unit.pk in held]


def _by_day(request):
    """By unit and day: the calculated ration (farm/feeding/projection.py: the meals recorded at the estimate before
    each, the meals to come at the estimate now) against the feed given, the deviation, and the weighings'
    corrections. At most SPAN days a page, the last 7 by default; computed on read in one walk."""
    params = {key: request.GET.get(key, '').strip() for key in DAY_FILTERS}
    units = list(Tank.objects.select_related('production_department__site').order_by('code'))
    # Each unit's days end with its own site's today: a site ahead of the company has fed on a day the company has not
    # begun, and one behind it has no such day yet (section C of the audit).
    today = max((local_today(unit) for unit in units), default=local_today())
    last = min(read_day(params['to'], request) or today, today)
    first = min(read_day(params['from'], request) or last - timedelta(days=read.WEEK - 1), last)
    clipped = (last - first).days >= SPAN
    if clipped:
        first = last - timedelta(days=SPAN - 1)
    params['from'], params['to'] = first, last              # dates: an input shows them as the language writes them
    units = sorted([*units, *_deleted_since(first)], key=lambda unit: unit.code)
    choices = {'site': sorted({unit.production_department.site for unit in units if unit.production_department.site},
                              key=lambda site: site.name),
               'unit': [unit for unit in units if not unit.is_deleted or str(unit.pk) == params['unit']],
               'batch': Batch.objects.order_by('-input_date', '-code')}
    chosen = query.chosen(params, choices, {'site': Site.all_objects, 'unit': Tank.all_objects, 'batch': Batch.all_objects})
    site, batch = chosen['site'], chosen['batch']
    if site is not None:
        units = [unit for unit in units if unit.production_department.site_id == site.pk]
    if chosen['unit'] is not None:
        units = [unit for unit in units if unit.pk == chosen['unit'].pk]
    if batch is not None:
        visited = set(batch.movements.filter(operation__is_deleted=False).values_list('unit_id', flat=True))
        units = [unit for unit in units if unit.pk in visited]
    span = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    projection = None
    if units:
        projection = read.project([unit.pk for unit in units], [(unit.pk, day) for unit in units for day in span
                                                                if day <= local_today(unit)])
    # What the production fish were given is what the calculated ration and the deviation are about; the cleaner fish's
    # feed has a line of its own beside it, never in the sum.
    given, cleaner = {}, {}
    for row in (FeedingRecord.objects.filter(unit__in=units, date__range=(first, last))
                .values('unit_id', 'date', 'target').annotate(kilos=read.given())):
        (cleaner if row['target'] == FeedTarget.CLEANER_FISH else given)[(row['unit_id'], row['date'])] = row['kilos']
    by_id = {unit.pk: unit for unit in units}
    unit_days = projection.days if projection else {}
    corrections = {}
    for unit in units:
        for correction in projection.corrections(unit.pk) if projection else []:
            corrections.setdefault((unit.pk, correction.day), []).append(correction)
    batches = Batch.all_objects.select_related('species').in_bulk(
        {share.batch_id for unit_day in unit_days.values() for share in unit_day.shares}
        | {correction.batch_id for found in corrections.values() for correction in found})
    rows = []
    for unit_id, day in sorted(set(given) | set(cleaner) | set(unit_days),
                               key=lambda key: (-key[1].toordinal(), by_id[key[0]].code)):
        unit_day = unit_days.get((unit_id, day))
        shares = unit_day.shares if unit_day else []
        if batch is not None and batch.pk not in {share.batch_id for share in shares} | set(unit_day.gone if unit_day else ()):
            continue
        fed_kg, beside_kg = given.get((unit_id, day), 0), cleaner.get((unit_id, day), 0)
        if unit_day is not None and unit_day.cleaner_alone:            # the unit's own fish: its given and its deviation
            fed_kg, beside_kg = beside_kg, fed_kg
        rows.append({
            'unit': by_id[unit_id], 'day': day, 'unit_day': unit_day, 'given_kg': fed_kg, 'cleaner_kg': beside_kg,
            # the first day of a fast that starts inside it: the fast and until when (review 3 of core-fixes-2, L2)
            'shares': [{'share': share, 'batch': batches[share.batch_id],
                        'why': share.end.why(batches[share.batch_id]),
                        'fast': share.end.fast.why(day) if share.end.until is not None else ''} for share in shares],
            'corrections': [{'correction': correction, 'batch': batches[correction.batch_id]}
                            for correction in corrections.get((unit_id, day), [])]})
    page = query.paged(rows, PAGE_SIZE, request.GET.get('page'))
    kept = {key: value for key, value in params.items() if value}
    calculated = [row['unit_day'].calculated_kg for row in rows if row['unit_day'] is not None]
    return _page(request, 'farm/feeding_list.html', _context(
        view=DAYS, views=_views(request, DAYS), day_rows=page.object_list, page=page,
        pager_query=urlencode({'view': DAYS, **kept}), params=params, choices=choices, clipped=clipped, span=SPAN,
        given_kg=sum((row['given_kg'] for row in rows), 0), cleaner_kg=sum((row['cleaner_kg'] for row in rows), 0),
        calculated_kg=sum(calculated) if calculated and None not in calculated else None,
        filtered=bool(set(kept) - {'from', 'to'}), clear_url=f'{reverse(RECORDS)}?view={DAYS}',
        record_url=_with_next(reverse('farm:feeding_new'), request) if request.user.has_perm(RECORD) else ''),
        pages.days_props)


# ---- the meal board --------------------------------------------------------------------------------
BOARD_FILTERS = ('site', 'department', 'system')


def _attribute(item, dotted):
    for name in dotted.split('.'):
        item = getattr(item, name)
    return item


@permission_required(VIEW, raise_exception=True)
def meal_board(request):
    """Today on the farm's clock, per unit with fish: the fish, their measured and estimated weight, the temperature,
    the protocol that applies and why, the band, SFR, ration and meals, the feed and pellet, what was fed today, what
    remains and the next meal, with Record meal. A unit whose ration cannot be computed says why."""
    params = {key: request.GET.get(key, '').strip() for key in BOARD_FILTERS}
    units = list(Tank.objects.select_related('production_department__site', 'system').order_by('code'))
    stock = stock_read.stock_of(units)
    stocked = [unit for unit in units if unit.pk in stock]
    choices = {
        'site': sorted({unit.production_department.site for unit in stocked if unit.production_department.site},
                       key=lambda site: site.name),
        'department': sorted({unit.production_department for unit in stocked}, key=lambda item: item.name),
        'system': sorted({unit.system for unit in stocked if unit.system}, key=lambda system: system.name),
    }
    chosen = query.chosen(params, choices, {'site': Site.objects, 'department': ProductionDepartment.objects,
                                            'system': System.objects})
    for key, attribute in (('site', 'production_department.site_id'), ('department', 'production_department_id'),
                           ('system', 'system_id')):
        if chosen[key] is not None:
            stocked = [unit for unit in stocked if _attribute(unit, attribute) == chosen[key].pk]
    today = {unit.pk: local_today(unit) for unit in stocked}
    chips = placements.of(stocked, request.user)
    projection = None
    if stocked:
        # from the oldest measured point their fish run from: the very figures of every feeding since they came (FED-C2)
        projection = read.project([unit.pk for unit in stocked], [(unit.pk, today[unit.pk]) for unit in stocked],
                                  measured_from=True)
        # the size chip at the one estimate every threshold reads, computed as the system (REVIEW-1 of core-fixes-4, M4
        # and L11): the board's own walk when the person reads every row the system does (no part of the board prints
        # the estimate's sentence, so no person is named for its counts)
        read.with_estimates({unit.pk: stock[unit.pk] for unit in stocked},
                            {unit.pk: projection.days.get((unit.pk, today[unit.pk])) for unit in stocked})
    waters = meal_water.of(stocked, request.user)
    # when the fish of each unit were last fed, by the one reader, from the ledger lines the walk holds (the suggestions, A4)
    fed = read.last_fed_in({unit.pk: stock[unit.pk] for unit in stocked}, lines=projection.lines) if stocked else {}
    can_record, can_sample, here = (request.user.has_perm(RECORD), request.user.has_perm('farm.add_watermeasurement'),
                                    request.get_full_path())
    rows = []
    for unit in stocked:
        unit_day = projection.days.get((unit.pk, today[unit.pk]))
        batches = {share.batch.pk: share.batch for share in stock[unit.pk].shares}
        lines = read.meal_lines(unit_day, batches, today[unit.pk])
        # the Water column: a temperature measured (a profile's or a stand-in is said beside the ration, not as water)
        temperature = next((line['share'].end.measured_temperature for line in lines
                            if line['share'].end.measured_temperature), None)
        rows.append({
            'unit': unit, 'stock': stock[unit.pk], 'day': unit_day, 'lines': lines, 'temperature': temperature,
            # a ration read at a stand-in temperature: said under the unit's name, seen on a phone too (REVIEW-5 P5-4)
            'stand_in': any(line['share'].end.stand_in_note and not line['why'] for line in lines),
            # the estimate where feed was credited since the measured point, the threshold's (REVIEW-06-08 M5)
            'mixes': stock[unit.pk].size_mixes,
            'last_fed': check.last_fed_said(fed.get(unit.pk), unit, today[unit.pk]),
            'placements': chips.get(unit.pk, ()), 'meal_water': waters[unit.pk],
            'record_url': f'{reverse("farm:feeding_record", args=[unit.pk])}?'
                          f'{urlencode({"meal": "next", "next": here})}' if can_record else '',
            'water_url': f'{reverse("farm:water_record")}?{urlencode({"unit": unit.pk})}' if can_sample else ''})
    # a unit without a ration (no protocol, fish of unknown weight) has water all the same: what it measures, never "no data"
    unread = [row['unit'] for row in rows if row['temperature'] is None]
    if unread:
        measured = temperature_for(unread, timezone.now())
        for row in rows:
            row['temperature'] = row['temperature'] or measured.get(row['unit'].pk)
    return _page(request, 'farm/meal_board.html', _context(
        BOARD, rows=rows, params=params, choices=choices, filtered=any(params.values()), clear_url=reverse(BOARD),
        round_url=_round_url(chosen, choices['site']) if can_record else ''), pages.meal_board_props)


def _round_url(chosen, sites):
    """The feeding round (farm/feeding/feeding_round.py) of the places the board is filtered by, its site that of the department
    or the system chosen, or the only one with fish: what was fed in the units the board lists, on one page."""
    department, system = chosen['department'], chosen['system']
    site = chosen['site'] or (department and department.site) or (system and system.site) or (sites[0] if len(sites) == 1 else None)
    places = {'site': site, 'production_department': department, 'system': system} if site else {}
    query = urlencode({name: str(place.pk) for name, place in places.items() if place})
    return reverse('farm:feeding_round') + (f'?{query}' if query else '')


def next_meal(unit):
    """What Record meal fills in: the next meal's kilos and feed (`read.meal_of`) of the unit's own fish today, as one meal, now
    on the clock of the unit's site; None when there is no next meal. With it, what the dialog says of the meal's temperature
    (`read.meal_notes`)."""
    today = local_today(unit)
    unit_day = read.project([unit.pk], [(unit.pk, today)], measured_from=True).days.get((unit.pk, today))
    lines = read.meal_lines(unit_day, {}, today)
    own = {share.batch_id for share in unit_day.production} if unit_day is not None else ()
    meal = read.meal_of([line for line in lines if line['share'].batch_id in own])
    if meal is None:
        return None
    now = timezone.localtime(timezone.now(), zone_of(unit.production_department.site))
    return {**meal, 'meals': 1, 'time': time(now.hour, now.minute), **read.meal_notes(lines)}


# ---- the dialogs ---------------------------------------------------------------------------------
@permission_required(RECORD, raise_exception=True)
def choose_unit(request):
    """Record feeding from the list: the units with fish, and those whose fish left on a day that may still be dated
    (a feeding of such a day can still be entered, flow fault S-04), each opening its feeding dialog."""
    units = list(Tank.objects.select_related('production_department__site').order_by('code'))
    stock = stock_read.stock_of(units)
    left = stock_read.left_within([unit for unit in units if unit.pk not in stock], earliest)
    waters = meal_water.of([unit for unit in units if unit.pk in stock], request.user)
    target = request.GET.get('next', '')
    query = f'?{urlencode({"next": target})}' if target else ''
    return _page(request, 'farm/feeding_choose.html', _context(
        heading=_('Record feeding'), back_url=_back(request),
        units=[{'unit': unit, 'stock': stock.get(unit.pk), 'left': left.get(unit.pk), 'water': waters.get(unit.pk),
                'url': reverse('farm:feeding_record', args=[unit.pk]) + query}
               for unit in units if unit.pk in stock or unit.pk in left]), pages.choose_props)


def _split(fish, target):
    """The batches a feeding of the form's day (forms.feeding.DaysFish; None: no day) for `target` would feed and their
    parts in %, when there are several."""
    if fish is None or len(fish.of.get(target, ())) < 2:
        return None
    book = fish.book.of(target)
    total = sum(book.weights.values())
    return {'at_start': bool(book.start), 'day': fish.day,
            'parts': sorted((batch.code, 100 * book.weights[batch.pk] / total) for batch, _weight in fish.of[target])}


def _fasting(unit, fish):
    """What the feeding dialog says of a fast on `day` (`fasting`), and whether the fish may still be fed then
    (`fasting_feeds`: the first day of a fast that starts inside it, before its start), when "A feeding can still be
    recorded." (a fasting day's) is not said beside "Feed until 12:00" (round 4 of core-fixes-2, N7)."""
    day = fish.day if fish is not None else local_today(unit)
    stops = feeding_stops(unit, day)
    return {'fasting': fasting_on(unit, day),
            'fasting_feeds': stops is not None and elapsed.between(timezone.now(), stops) > timedelta(0)}


def noticed(record, unlisted):
    """What is said after a feeding was recorded, each a notice, not a refusal: that its feed is among "Other active feeds" while
    some suit these fish (`unlisted`: DaysFish.unlisted_said, '' when not), a fast it broke, and medicated feed without its
    treatment."""
    found = [unlisted] if unlisted else []
    # Fed after a planned fast of these fish began: recorded (a late, real entry must be), and how short it now
    # is, from their last feeding; a cleaner fish's feeding is not the salmon's (the handling check's rule, D-1)
    broken = fast_broken(record.unit, record.date, read.fed_moment(record), record.target)
    if broken is not None:
        last = read.last_fed_at(record.unit, broken.on, batch=broken.item.batch)
        found.append(broken.broken_text(None if last.hidden else last.moment))
    if record.feed.feed_type == Feed.Type.MEDICATED and not health_withdrawal.covered(record):
        # Medicated feed holds the fish with an unknown withdrawal until its treatment is recorded.
        found.append(_('No in-feed treatment covers this day: record it under Health › '
                       'Treatments, or the fish’s withdrawal stays unknown.'))
    return found


@permission_required(RECORD, raise_exception=True)
def record_feeding(request, pk):
    """Feed given to one unit: in the dialog of its drawer, or of the list's Record feeding."""
    unit = get_object_or_404(Tank.objects.select_related('production_department__site'), pk=pk)
    stock = stock_read.stock_of([unit]).get(unit.pk)
    back = _back(request, unit)
    withheld = bool(stock_read.withheld([unit]))
    context = _context(unit=unit, stock=stock, heading=_('Record feeding'), back_url=back, withheld=withheld)
    draft = request.method == 'POST' and DRAFT in request.POST
    reads = request.user.has_perm(VIEW)
    if withheld and (request.method == 'GET' or draft):
        return dialogs.page(request, 'farm/stock_operation.html', context)        # says why nothing is recorded here

    def meal_asked():
        return next_meal(unit) if request.GET.get('meal') == 'next' else None

    def shown(form, meal, **kwargs):
        form.say()
        # its water now, beside a feeding of today alone: of a day gone by it says nothing
        form.read_water(meal_water.of([unit], request.user)[unit.pk] if form.fish is not None and form.fish.day == local_today(unit)
                        else None)
        return dialogs.page(request, 'farm/feeding_form.html', {
            **context, 'form': form, 'meal': meal, 'onward': None if form['replaces'].value() else onward.offer(unit), 'split': _split(form.fish, form.fed_to), **_fasting(unit, form.fish)}, **kwargs)
    if draft:
        # The day, the feed or whom it is for changed: the dialog again for them, nothing saved.
        return shown(FeedingForm(unit=unit, reads=reads, stock=stock, draft=request.POST), meal_asked())
    if request.method == 'POST':
        form = FeedingForm(request.POST, unit=unit, reads=reads, stock=stock)
        if form.is_valid():
            try:
                with already.sending(form):
                    record = form.save(request.user)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, back=back, shown_at='farm:feeding_void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, ' '.join(filter(None, [
                    _('Feeding recorded: %(kilos)s kg of %(feed)s in %(unit)s on %(date)s.') % {
                        'kilos': amount(record.amount_kg), 'feed': feed_label(record.feed), 'unit': unit.code,
                        'date': shown_date(record.date)},
                    stock_views.state_now(request.user, unit)])))
                for text in noticed(record, form.unlisted_said(record.feed, record.target)):
                    messages.warning(request, text)
                return onward.answer(request, back, lambda then: reverse('farm:feeding_record', args=[then]))
        # Record meal refused: shown again with what it said of the meal, a stand-in's warning too (REVIEW-6 L-3)
        return shown(form, meal_asked(), refused=True)
    meal = meal_asked()
    replaced = _replaced(request, unit)
    # Enter again (the list's): the voided record's feeding, on its day and of its fish, its place in the store's book kept
    # on its day
    form = FeedingForm(unit=unit, reads=reads, stock=stock, initial={} if replaced is None else {
        'replaces': replaced.pk, 'date': replaced.date, 'feed': replaced.feed_id, 'amount_kg': replaced.amount_kg,
        'meals': replaced.meals, 'time': replaced.time, 'feeder': replaced.feeder_id, 'notes': replaced.notes,
        'target': replaced.target})
    if meal is not None:
        # Record meal on the board: the next meal filled in; the feed only while it is active.
        feed = meal['feed']
        form.initial.update({'amount_kg': meal['amount_kg'], 'meals': meal['meals'], 'time': meal['time'],
                             **({'feed': feed.pk} if feed is not None and feed.status == Feed.Status.ACTIVE else {})})
    return shown(form, meal)


def _replaced(request, unit):
    """The voided feeding of `unit` that `?replaces=` names (the list's Enter again), not entered again yet, or None."""
    value = request.GET.get('replaces', '')
    if not stock_views._is_uuid(value):
        return None
    record = FeedingRecord.all_objects.filter(pk=value, unit=unit, is_deleted=True).first()
    if record is None or FeedingRecord.objects.filter(replaces=record).exists():
        return None
    return record


def _again_url(record, here, replaced):
    """The dialog that enters a voided feeding again in its place, or '' (entered again already: `replaced`, the ids
    of those the person sees entered again; or its day past the correction window). The service judges once more."""
    if not record.is_deleted or record.pk in replaced or record.date < earliest(record.unit):
        return ''
    return f'{reverse("farm:feeding_record", args=[record.unit_id])}?{urlencode({"replaces": str(record.pk), "next": here})}'


@permission_required(VOID, raise_exception=True)
def void_feeding(request, pk):
    """Voids a feeding, with the reason."""
    record = get_object_or_404(FeedingRecord.objects.select_related('unit__production_department__site', 'feed'),
                               pk=pk)
    back = _back(request, record.unit)
    context = _context(record=record, heading=_('Void feeding'), back_url=back)
    if request.method == 'POST':
        form = VoidForm(request.POST)
        if form.is_valid():
            try:
                services.void_feeding(request.user, record, form.cleaned_data['reason'],
                                      withdrawal_ack=form.cleaned_data['withdrawal_ack'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('Feeding of %(date)s in %(unit)s voided.') % {
                    'date': shown_date(record.date), 'unit': record.unit.code})
                return done(request, back)
        return dialogs.page(request, 'farm/feeding_void.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/feeding_void.html', {**context, 'form': VoidForm()})


# ---- what other pages show -----------------------------------------------------------------------
def unit_figures(user, stock, **kwargs):
    """The feeding figures of the units with fish on Production units (FCR, last fed, the drawer's week and
    ration; read.figures, whose keywords it passes on), by unit id; nothing for a person who may not read the
    feeding records. The twin of water.views.unit_water."""
    if not user.has_perm(VIEW):
        return {}
    return read.figures(stock, **kwargs)


def drawer(request, unit, stock, feeding, query):
    """The Feeding part of a unit's drawer on Production units: its figures (`feeding`, read.figures), its
    last feedings, voided ones struck through, each with Void while it may be voided."""
    if not request.user.has_perm(VIEW):
        return {}
    can_void = request.user.has_perm(VOID)
    first = earliest(unit)
    recent = (FeedingRecord.all_objects.filter(unit=unit).select_related('feed', 'feeder', 'created_by', 'deleted_by')
              [:HISTORY])
    return {
        'feedings': [{'record': record,
                      'void_url': reverse('farm:feeding_void', args=[record.pk]) + query
                      if can_void and not record.is_deleted and record.date >= first else ''}
                     for record in recent],
        'feeding_list_url': f'{reverse("farm:feeding_records")}?{urlencode({"unit": unit.pk})}',
        'weighed_days': (feeding.today - stock.last_weighed).days if feeding and stock.last_weighed else None,
        'weighed_unread': bool(stock and stock.last_weighed and measured_unread(stock)),
    }


def overview_tiles(user):
    """The production overview's feed figures: fed today and over the last 7 days on the whole farm, **each site on its
    own day** (the owner's decision of 12.11.2026; farm.clocks.own_days). Feed recorded on a site's today is in "Feed
    today" at once, whatever the company's clock says; the 7 days are each site's own last 7; a figure over sites on
    different clocks is the sum of each site's own day, and the cards of a farm with more than one clock say so
    (`sub`). Each card opens the records of its days, from the earliest to the latest among the sites (on a farm whose
    sites are on different days just then, that list holds a day more of one site than the figure). For people who may
    read the feeding records.

    **A unit whose department has no site** (a row a deleted site left, farm 0029) reads the company's day everywhere
    (`local_today`), and so here: the company's clock is one of the clocks counted. **One query, bounded**: the sums
    have their own days in FILTER clauses, and the query reads only the records of the days some clock counts, from
    the first of the earliest clock's seven days to the latest clock's today, never the whole table."""
    if not user.has_perm(VIEW):
        return []
    now = clocks()                                         # the sites' clocks, and the company's for a unit with no site
    site = 'unit__production_department__site'
    todays = [clock.today for clock in now]
    kilos = FeedingRecord.objects.filter(
        date__range=(min(todays) - timedelta(days=read.WEEK - 1), max(todays)),
    ).aggregate(today=read.given(own_days(now, site)), week=read.given(own_days(now, site, read.WEEK)))
    days = [clock.today for clock in now if clock.sites is not None] or todays       # the cards open the sites' days
    earliest_day, latest_day = min(days), max(days)
    first = earliest_day - timedelta(days=read.WEEK - 1)
    sub = _('Each site on its own day') if len({clock.zone for clock in now if clock.sites is not None}) > 1 else ''
    url = reverse('farm:feeding_records')
    return [
        {'key': 'today', 'label': _('Feed today'), 'count': tonnes(kilos['today'] or 0), 'sub': sub,
         'url': f'{url}?{urlencode({"from": earliest_day.isoformat(), "to": latest_day.isoformat()})}'},
        {'key': 'week', 'label': _('Feed, last 7 days'), 'count': tonnes(kilos['week'] or 0), 'sub': sub,
         'url': f'{url}?{urlencode({"from": first.isoformat(), "to": latest_day.isoformat()})}'},
    ]

