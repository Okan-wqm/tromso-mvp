"""Operations › Storage: the store's page and its dialogs (the platform's /sites/storage). A read page with
four tabs in the address (`?tab=`): Overview (per site and item the stock, its days of cover and the
feeding beyond the book; low stock, over capacity, expiring and expired lots, the value per currency),
Stock (a row per lot in a location, with its actions prefilled), Movements (the operations, and the
feeding read from the records) and Counts (each count with its variance worked out on read). An item's
day-by-day book and a lot's trace have pages of their own.

The dialogs are the stock's (farm/stock/views.py): the shared dialog or a page, the form posted to itself,
the server's reasons on their fields (422), back to the page they came from (`next`). Who may do what: the
area Storage (config/access.py): Read the page, Create records an operation, Delete voids one; the
buttons a person cannot use are not shown, and the views refuse them too."""
from collections import defaultdict
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import already, listprops as L, navigation, query, sealing, ui
from core import dialogs
from core.crud import DRAFT, done, render_page
from core.dates import read_day, read_time
from core.text import lower
from core.ui import is_next
from farm.forms.stock import VoidForm
from farm.models import Feed, Site, Supplier
from farm.models.site import zone_of
from farm.stock.dates import shown_date, site_earliest, site_today
from farm.stock.services import AlreadyRecorded
from farm.stock.views import _is_uuid, _refused
from farm.templatetags.feeding import amount

from . import feed_plan as feed_plan_read, feed_plan_page, read, services
from .storage_page import overview_notices
from .forms import (
    CountForm, CountLineFormSet, FoundLotFormSet, IssueForm, ReceiptForm, ReceiptLineFormSet, ReturnForm, TakeForm,
    TransferForm, WriteOffForm, kept_rows, units_of,
)
from .models import (
    InventoryItem, InventoryLine, InventoryLot, InventoryOperation, OperationKind, StorageLocation,
    TreatmentDraw,
)
from .fold import occurred
from .services import said_time

VIEW, RECORD, VOID = 'inventory.view_inventoryoperation', services.RECORD, services.VOID
FEEDINGS = 'farm:feeding_records'        # the page the feed figures come from; linked for who may open it
TABS = [('overview', gettext_lazy('Overview')), ('stock', gettext_lazy('Stock')),
        ('movements', gettext_lazy('Movements')), ('counts', gettext_lazy('Counts'))]
FEEDING = 'feeding'     # the movements' kind filter for the feeding read from the records
PAGE_SIZE = 50
COUNTS_PAGE = 20


def _context(**extra):
    place = navigation.place(VIEW)
    return {'title': place.entry.label, 'eyebrow': f'{place.section.label} · {place.entry.label}', **extra}


def _back(request):
    """The page a dialog came from (`next`), else the storage page."""
    target = request.GET.get('next', '')
    if target.startswith('/') and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return reverse('inventory:storage')


def _with_next(url, request, **params):
    return f'{url}?{urlencode({**params, "next": request.get_full_path()})}'


# ---- the page ------------------------------------------------------------------------------------
@permission_required(VIEW, raise_exception=True)
def storage(request):
    tab = request.GET.get('tab', '')
    tab = tab if tab in dict(TABS) else 'overview'
    can_record = request.user.has_perm(RECORD)
    actions = []
    if can_record:
        actions = [{'label': label, 'url': _with_next(reverse(f'inventory:{name}'), request), 'primary': index == 0}
                   for index, (name, label) in enumerate([
                       ('receive', _('Receive delivery')), ('transfer', _('Transfer')), ('issue', OperationKind.ISSUE.label),
                       ('write_off', _('Write off')), ('return', _('Return to supplier')),
                       ('count', _('Count a location'))])]
    context = _context(tab=tab, tabs=[{'key': key, 'label': label, 'url': f'{reverse("inventory:storage")}?tab={key}',
                                       'current': key == tab} for key, label in TABS],
                       head=L.head(next((_said(each) for each in actions if each['primary']), None),
                                   [_said(each) for each in actions if not each['primary']]),
                       actions=actions, can_record=can_record, can_void=request.user.has_perm(VOID))
    context.update({'overview': _overview, 'stock': _stock, 'movements': _movements, 'counts': _counts}[tab](
        request, context))
    # the new look (core.ui.is_next) draws the same context with the design system's classes (inventory/storage_next.html)
    return render_page(request, 'inventory/storage_next.html' if is_next(request) else 'inventory/storage.html', context)


def _said(action):
    return {'href': action['url'], 'label': action['label']}


def _overview(request, context):
    found = read.overview()
    here = request.get_full_path()
    left = [{'row': row, 'url': f'{reverse("inventory:write_off")}?' + urlencode(
        {'location': row.location.pk, 'lot': row.lot.pk, 'next': here}) if request.user.has_perm(RECORD) else ''}
        for row in found.leftover]
    emptied = [{'location': location, 'item': item, 'day': day,
                'url': f'{reverse("inventory:count")}?{urlencode({"location": location.pk, "next": here})}'
                if context['can_record'] and not location.is_deleted else ''} for location, item, day in found.emptied]
    return {'summary': found, 'notices_over': overview_notices(found, ui.url_open(request.user, FEEDINGS)), 'waiting': _waiting(request),
            'leftover': left, 'emptied': emptied}


def _waiting(request):
    """The store treatments waiting for their medicine (SPEC 4.3; M7): only for a person with Treatments: Read, only the
    treatments they may see; each with Take from the store for a person who records in the store."""
    from farm.health import read as health_read
    if not request.user.has_perm(services.TREATMENT_READ):
        return []
    here = request.get_full_path()
    can_take = services.may_take(request.user)
    return [{'treatment': treatment, 'units': ', '.join(unit.code for unit in treatment.units.all()),
             'take_url': f'{reverse("inventory:take", args=[treatment.pk])}?{urlencode({"next": here})}'
             if can_take else ''}
            for treatment in health_read.waiting_for_store(site_today(None))]


STOCK_SORTS = {'location': 'location__code', 'item': lambda row: str(row.item).casefold(), 'expiry': 'lot__expiry_date', 'held': 'quantity',
               'moved': 'last_movement'}


def _stock_menu(row, here, can_record):
    """What may be done to one stock row, the page's actions on it (core/listprops.link)."""
    if not can_record or row.quantity <= 0 or row.location.is_deleted:
        return []
    return [L.link(f'{reverse(f"inventory:{name}")}?{urlencode({"location": row.location.pk, "lot": row.lot.pk, "next": here})}', label, icon,
                   danger=name == 'write_off', labelled=name == 'transfer') for name, label, icon in (
        ('transfer', _('Transfer'), 'truck'), ('issue', OperationKind.ISSUE.label, 'package'),
        ('write_off', _('Write off'), 'trash'), ('return', _('Return'), 'history')) if offered(name, row)]


def _stock_said(sorting, shown, rows):
    """What the stock list says of itself: how many of how many, and what a phone may sort it by."""
    return {'sorting': sorting, 'count': L.counted(len(shown), len(rows)),
            'sort_by': sorting.choice([L.column(key, label) for key, label in (
                ('location', _('Location')), ('item', _('Item')), ('expiry', _('Expiry date')), ('held', _('On hand')))])}


def _stock(request, context):
    params = {key: request.GET.get(key, '').strip() for key in ('site', 'location', 'item', 'empty')}
    rows = read.buckets(empty=params['empty'] == '1')
    choices = {'site': sorted({row.site for row in rows}, key=lambda site: site.name),
               'location': sorted({row.location for row in rows}, key=lambda location: location.code),
               'item': sorted({row.item for row in rows}, key=str)}
    query.chosen(params, choices, {'site': Site.all_objects, 'location': StorageLocation.all_objects,
                                   'item': InventoryItem.all_objects.select_related('feed', 'medicine')})
    shown = [row for row in rows if (not params['site'] or str(row.site.pk) == params['site'])
             and (not params['location'] or str(row.location.pk) == params['location'])
             and (not params['item'] or str(row.item.pk) == params['item'])]
    sorting = query.Sorting(request, STOCK_SORTS)
    shown = sorting.applied(shown)
    totals = defaultdict(lambda: 0)
    for row in shown:
        totals[(row.site, row.item)] += row.quantity
    can_record = context['can_record']
    here = request.get_full_path()
    return {
        'params': params, 'sites': choices['site'], 'locations': choices['location'], 'items': choices['item'],
        'rows': [{'bucket': row, 'expired': row.lot.expiry_date is not None and row.lot.expiry_date < site_today(row.site),
                  'actions': [(each['href'], each['label']) for each in menu], 'menu': menu,
                  'item_url': f'{reverse("inventory:item", args=[row.item.pk])}?site={row.site.pk}',
                  'lot_url': reverse('inventory:lot', args=[row.lot.pk])} for row in shown for menu in (_stock_menu(row, here, can_record),)],
        'totals': [{'site': site, 'item': item, 'quantity': quantity}
                   for (site, item), quantity in sorted(totals.items(), key=lambda entry: (entry[0][0].name, str(entry[0][1])))],
        'filtered': any(params.values()), **_stock_said(sorting, shown, rows),
    }


def _movements(request, context):
    params = {key: request.GET.get(key, '').strip()
              for key in ('site', 'location', 'kind', 'item', 'supplier', 'from', 'to', 'voided')}
    choices = {
        'site': Site.objects.filter(storage_locations__isnull=False).distinct().order_by('name'),
        'location': StorageLocation.all_objects.filter(lines__isnull=False).distinct().order_by('code'),
        'item': InventoryItem.all_objects.select_related('feed', 'medicine').order_by('feed__name', 'medicine__name'),
        'supplier': Supplier.all_objects.filter(inventory_operations__isnull=False).distinct().order_by('name'),
    }
    query.chosen(params, choices, {
        'site': Site.all_objects, 'location': StorageLocation.all_objects,
        'item': InventoryItem.all_objects.select_related('feed', 'medicine'), 'supplier': Supplier.all_objects})
    if params['kind'] not in (*OperationKind.values, FEEDING):
        params['kind'] = ''
    for key in ('from', 'to'):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
    if params['voided'] != '1':
        params['voided'] = ''
    kept = {key: value for key, value in params.items() if value}
    pager_query = urlencode({'tab': 'movements', **kept})
    common = {'params': params, 'choices': choices, 'kinds': [*OperationKind.choices, (FEEDING, _('Feeding (from the records)'))],
              'pager_query': pager_query, 'filtered': bool({key for key in kept if key != 'voided'})}
    if params['kind'] == FEEDING:
        return {**common, **_feeding_days(params, ui.url_open(request.user, FEEDINGS))}
    operations = InventoryOperation.all_objects.select_related(
        'supplier', 'location__site', 'created_by', 'deleted_by').prefetch_related(
        'lines__location__site', 'lines__lot__item__feed', 'lines__lot__item__medicine')
    if not params['voided']:
        operations = operations.filter(is_deleted=False)
    # Site, location and item are asked of one line (INV-5: each was found on a line of its own, so a delivery of feed A
    # here and feed B there was listed for "feed A, there"); a count that found nothing has no line and is known by its
    # location, when no item is asked.
    place = {key: params[name] for key, name in (('location__site', 'site'), ('location', 'location')) if params[name]}
    line = {f'lines__{key}': value for key, value in place.items()}
    if params['item']:
        operations = operations.filter(**line, lines__lot__item=params['item'])
    elif place:
        operations = operations.filter(Q(**line) | Q(**place))
    if params['kind']:
        operations = operations.filter(kind=params['kind'])
    if params['supplier']:
        operations = operations.filter(supplier=params['supplier'])
    if params['from']:
        operations = operations.filter(date__gte=params['from'])
    if params['to']:
        operations = operations.filter(date__lte=params['to'])
    # A day in the order its operations happened (the order the book reads them in, REVIEW-2 of core-fixes-3), the
    # newest first.
    operations = operations.distinct().order_by('-date', '-ordered_at', '-entered')
    page = query.paged(operations, PAGE_SIZE, request.GET.get('page'))
    # The page's operations read now, as the person: a queryset's seal is compiled when its statement runs, so the lazy
    # page first read inside the system's block below was the system's, a taking for confidential work among its rows
    # with its time and who recorded it (found by PastCellStayTests, CI run 49160667947).
    page.object_list = list(page.object_list)
    here = request.get_full_path()
    anonymous = _anonymous_of_page(params, page, operations)
    shown = [operation.pk for operation in page.object_list]
    # the page's takings, by their draws (read once, as the person): voided and entered again in Take from the store,
    # voided only by whoever may void a taking (services.may_void)
    takings = {draw.operation_id: draw for draw in TreatmentDraw.objects.filter(operation__in=shown)
               .select_related('treatment')}
    can_void_taking = services.may_void(request.user, taking=True)
    with sealing.system('the store'):      # entered again by anyone, someone the person may not see too (M2)
        replaced = set(InventoryOperation.all_objects.filter(replaces__in=shown).values_list('replaces', flat=True))
    counted = _counted_days(page.object_list)
    can_take = services.may_take(request.user)
    rows = [
        {'operation': operation, 'date': operation.date, 'lines': list(operation.lines.all()),
         'time': _row_time(operation, counted),
         'void_url': f'{reverse("inventory:void", args=[operation.pk])}?{urlencode({"next": here})}'
         if context['can_void'] and _voidable(operation) and (operation.pk not in takings or can_void_taking) else '',
         'again_url': _again_url(operation, here, can_take, takings.get(operation.pk))
         if context['can_record'] and operation.is_deleted and operation.pk not in replaced else ''}
        for operation in page.object_list]
    # each anonymous row after its day's visible rows (L2): a stable sort keeps the visible rows' order
    rows = sorted(rows + anonymous, key=lambda row: (-row['date'].toordinal(), bool(row.get('anonymous'))))
    return {**common, 'page': page, 'operations': rows}


def _anonymous_of_page(params, page, operations):
    """The anonymous rows of the takings for confidential work this page holds (SPEC 7.2; L2): they follow the site,
    location, item and date filters, show under Issue or no kind, never under a supplier, and never voided. Each belongs
    to one page: the days after the next page's first and up to this page's first (the first page: every later day; the
    last page: every earlier day), so a day of hidden takings alone is on a page too."""
    if params['kind'] not in ('', OperationKind.ISSUE) or params['supplier']:
        return []
    where = {}
    for key, lookup in (('site', 'location__site'), ('location', 'location'), ('item', 'lot__item'),
                        ('from', 'operation__date__gte'), ('to', 'operation__date__lte')):
        if params[key]:
            where[lookup] = params[key]
    hidden = read.hidden_takings(**where)
    if not hidden:
        return []
    top = page.object_list[0].date if page.has_previous() and page.object_list else None
    below = operations[page.end_index()].date if page.has_next() else None
    return [row for row in read.anonymous_rows(hidden)
            if (top is None or row['date'] <= top) and (below is None or row['date'] > below)]


def _counted_days(operations):
    """{(day, location id)} of the live counts on the days of `operations`."""
    days = {operation.date for operation in operations}
    return set(InventoryOperation.objects.filter(kind=OperationKind.COUNT, date__in=days)
               .values_list('date', 'location_id'))


def _row_time(operation, counted):
    """The time a ledger row says (REVIEW-2 of core-fixes-3): a count's, and an operation's on a day that has a count
    at one of its locations, where the time decides its side of the count; else ''."""
    places = {line.location_id for line in operation.lines.all()} | {operation.location_id}
    if operation.kind != OperationKind.COUNT and not {(operation.date, place) for place in places} & counted:
        return ''
    return said_time(operation, _zone(operation)) or _('time not given')


# The dialog a voided operation of each kind is entered again with (H1 of REVIEW-1 of core-fixes-3).
AGAIN = {OperationKind.RECEIPT: 'receive', OperationKind.ISSUE: 'issue', OperationKind.WRITE_OFF: 'write_off',
         OperationKind.RETURN: 'return', OperationKind.TRANSFER: 'transfer', OperationKind.COUNT: 'count'}


def _again_url(operation, here, can_take=False, draw=None):
    """The dialog that enters a voided operation again in its place (it keeps its place in its day's order), with what
    picks the same lot in the same location (a departure's source, a count's location), or '' when its day is past the
    correction window. A taking (`draw`: its draw) is entered again in Take from the store (M2; SPEC 3, 4.4): for its
    treatment, or the one recorded in its place (services.again_treatment), by whoever may take (`can_take`); '' while
    there is none. An issue "for a treatment" with no draw (an old feed issue, SPEC 2.4) goes to the Issue dialog."""
    lines = list(operation.lines.all())
    sites = {line.location.site for line in lines} | ({operation.location.site} if operation.location_id else set())
    if not all(operation.date >= site_earliest(site) for site in sites):
        return ''
    query = {'replaces': str(operation.pk), 'next': here}
    source = next((line for line in lines if line.quantity < 0), None)
    if source is not None:
        query.update(location=str(source.location_id), lot=str(source.lot_id))
    elif operation.kind == OperationKind.COUNT:
        query['location'] = str(operation.location_id)
    if draw is not None:
        treatment = services.again_treatment(operation, draw) if can_take else None
        if treatment is None:
            return ''
        return reverse('inventory:take', args=[treatment.pk]) + '?' + urlencode(query)
    return reverse(f"inventory:{AGAIN[operation.kind]}") + "?" + urlencode(query)


def _voidable(operation):
    """Not voided yet, and within the backdating window of every site it touches."""
    if operation.is_deleted:
        return False
    sites = {line.location.site for line in operation.lines.all()}
    if operation.location_id:
        sites.add(operation.location.site)
    return all(operation.date >= site_earliest(site) for site in sites)


@sealing.reads_as_system('the store')    # feed drawn from the store is a stock figure: every feeding counts (review F5)
def _feeding_days(params, url):
    """The feeding of each site, feed and day, read from the records: what the store's book draws. A feeding names a unit
    and a feed, so a filter it cannot answer is said (`feeding_notes`), never passed over (INV-5): of a location its site's
    feeding is listed, of a supplier none, and no voided one."""
    feeds, sites = Feed.all_objects.in_bulk(), Site.all_objects.in_bulk()
    site, none, notes = params['site'], False, []
    if params['location']:
        location = StorageLocation.all_objects.get(pk=params['location'])
        none = site not in ('', str(location.site_id))            # of another site than the one chosen
        site = str(location.site_id)
        if not none:
            notes.append(_('A feeding names no storage location: this is what was fed at %(site)s, the site of '
                           '%(location)s.') % {'site': sites[location.site_id].name, 'location': location.code})
    if params['supplier']:
        none = True
        notes.append(_('A feeding names no supplier, so none is listed.'))
    if params['voided']:
        notes.append(_('Voided feedings are not listed here: see the feeding records.'))
    rows = [] if none else read.feeding_days(site=site, item=params['item'], first=params['from'], last=params['to'])

    def address(row):
        day = row['date'].isoformat()
        return url and f'{url}?{urlencode({"site": row[read.SITE], "feed": row["feed_id"], "from": day, "to": day})}'
    return {'feeding_notes': notes, 'feeding_rows': [
        {'date': row['date'], 'site': sites[row[read.SITE]], 'feed': feeds[row['feed_id']], 'kilos': row['kg'],
         'url': address(row)} for row in rows]}


def _counts(request, context):
    counts = (InventoryOperation.all_objects.filter(kind=OperationKind.COUNT)
              .select_related('location__site', 'created_by', 'deleted_by').order_by('-date', '-created_at'))
    page = query.paged(counts, COUNTS_PAGE, request.GET.get('page'))
    here = request.get_full_path()
    variances = read.variances_of(page.object_list)
    return {'page': page, 'pager_query': urlencode({'tab': 'counts'}), 'counts': [
        {'operation': operation, 'variances': variances[operation.pk],
         'void_url': f'{reverse("inventory:void", args=[operation.pk])}?{urlencode({"next": here})}'
         if context['can_void'] and not operation.is_deleted and operation.date >= site_earliest(operation.location.site)
         else ''}
        for operation in page.object_list],
        'count_url': _with_next(reverse('inventory:count'), request) if context['can_record'] else ''}


@permission_required(VIEW, raise_exception=True)
def item_page(request, pk):
    """An item's day-by-day book at one of its sites: what arrived, left, was fed, beyond the book, counted."""
    item = get_object_or_404(InventoryItem.all_objects.select_related('feed', 'medicine'), pk=pk)
    sites = read.item_sites(item)
    chosen = request.GET.get('site', '')
    site = next((site for site in sites if str(site.pk) == chosen), sites[0] if sites else None)
    return render_page(request, 'inventory/item.html', _context(
        item=item, sites=sites, site=site, days=read.item_days(item, site) if site else [],
        back_url=f'{reverse("inventory:storage")}?tab=stock'))


@permission_required(VIEW, raise_exception=True)
def lot_page(request, pk):
    """A lot's trace: the deliveries that brought it and from whom, where it moved, what left, its counts,
    and the feeding estimated to have drawn it."""
    lot = get_object_or_404(InventoryLot.all_objects.select_related('item__feed', 'item__medicine'), pk=pk)
    lines, fed = read.lot_trace(lot)
    _treatments_of(request, lines)
    return render_page(request, 'inventory/lot.html', _context(
        lot=lot, lines=lines, fed=fed, item_url=reverse('inventory:item', args=[lot.item_id]),
        anonymous=read.anonymous_rows(read.hidden_takings(lot=lot)) if lot.item.medicine_id else [],
        medicine=lot.item.medicine_id is not None,
        back_url=f'{reverse("inventory:storage")}?tab=stock'))


def _treatments_of(request, lines):
    """Each taking's treatment on `line.treatment`, for a person with Treatments: Read; None otherwise, and for every
    other line (SPEC 6.1; M7: without that right a taking is "a treatment" and its quantity)."""
    from farm.health import read as health_read
    allowed = request.user.has_perm(services.TREATMENT_READ)
    draws = ({draw.operation_id: draw.treatment for draw in TreatmentDraw.objects.filter(
        operation__in=[line.operation_id for line in lines]).select_related('treatment__medicine')}
        if allowed else {})
    units = health_read.treatment_units([treatment.pk for treatment in draws.values()]) if draws else {}
    for line in lines:
        line.taking = line.operation.reason == 'treatment' and line.operation.kind == OperationKind.ISSUE
        line.treatment = draws.get(line.operation_id)
        line.treatment_units = ', '.join(units.get(line.treatment.pk, ())) if line.treatment else ''


# ---- the dialogs ---------------------------------------------------------------------------------
def _recorded(operation):
    """What the flash message says after an operation."""
    lines = list(operation.lines.select_related('location', 'lot__item__feed', 'lot__item__medicine'))
    if operation.kind == OperationKind.RECEIPT:
        return ngettext('Delivery from %(supplier)s recorded: %(count)d line.',
                        'Delivery from %(supplier)s recorded: %(count)d lines.', len(lines)) % {
            'supplier': operation.supplier, 'count': len(lines)}
    if operation.kind == OperationKind.COUNT:
        return _('Count of %(location)s on %(date)s recorded.') % {
            'location': operation.location.code, 'date': shown_date(operation.date)}
    line = next(line for line in lines if line.quantity < 0)
    params = {'quantity': amount(-line.quantity), 'unit': line.lot.item.get_unit_display(), 'item': line.lot.item,
              'location': line.location.code, 'operation': operation.get_kind_display()}
    return _('%(operation)s recorded: %(quantity)s %(unit)s of %(item)s from %(location)s.') % params


@permission_required(RECORD, raise_exception=True)
def receive(request):
    """A delivery from a supplier, in one or several lines."""
    back = _back(request)
    context = _context(heading=_('Receive delivery'), back_url=back, rows_label=_('What was delivered'),
                       add_label=_('Add line'))
    if request.method == 'POST':
        form, rows = ReceiptForm(request.POST), ReceiptLineFormSet(request.POST, prefix='lines')
        if form.is_valid() & rows.is_valid():
            lines = kept_rows(rows)
            if not lines:
                form.add_error(None, _('List what was delivered.'))
            else:
                try:
                    with already.sending(form, rows):
                        operation = form.save(request.user, lines)
                except AlreadyRecorded as recorded:
                    return already.answer(request, recorded, form, rows, back=back, shown_at='inventory:void')
                except ValidationError as error:
                    form.add_service_error(error)
                else:
                    messages.success(request, _recorded(operation))
                    return done(request, back)
        return dialogs.page(request, 'inventory/dialog.html', {**context, 'form': form, 'rows': rows,
                                                               'again': _again(form)}, refused=True)
    form = ReceiptForm()
    replaced = _replaced(request, OperationKind.RECEIPT)
    if replaced is not None:
        form.initial.update(replaces=replaced.pk, date=replaced.date, supplier=replaced.supplier_id,
                            reference=replaced.reference)
    return dialogs.page(request, 'inventory/dialog.html', {**context, 'form': form, 'again': _again(form),
                                                           'rows': ReceiptLineFormSet(prefix='lines')})


def _replaced(request, kind):
    """The voided operation of `kind` that `?replaces=` names (the movements' Enter again), or None."""
    value = request.GET.get('replaces', '')
    if not _is_uuid(value):
        return None
    return InventoryOperation.all_objects.filter(pk=value, kind=kind, is_deleted=True).first()


def _again(form):
    """What a dialog that enters a voided operation again says: on its day at its locations it keeps that one's time
    (inventory.services `_placed`)."""
    replaced = form['replaces'].value() if 'replaces' in form.fields else None
    operation = InventoryOperation.all_objects.filter(pk=replaced).first() if replaced and _is_uuid(replaced) else None
    if operation is None:
        return ''
    params = {'operation': lower(operation.get_kind_display()), 'date': shown_date(operation.date)}
    time = said_time(operation, _zone(operation))
    if not time:
        return _('Entered again in place of the voided %(operation)s of %(date)s.') % params
    return _('Entered again in place of the voided %(operation)s of %(date)s, which happened at %(time)s: on that day at '
             'the same locations it keeps that time and its place unless you give another; on another day or at other '
             'locations it is a new entry, whose time is asked when its day has a count.') % {**params, 'time': time}


def _zone(operation):
    """The clock an operation's time is read on: its first location's site (inventory.services `_commit`)."""
    place = operation.location or next((line.location for line in operation.lines.all()), None)
    return zone_of(place.site if place is not None else None)


DEPARTURES = {
    'issue': (IssueForm, OperationKind.ISSUE.label),
    'write_off': (WriteOffForm, gettext_lazy('Write off')),
    'return': (ReturnForm, gettext_lazy('Return to supplier')),
    'transfer': (TransferForm, gettext_lazy('Transfer')),
}
# The departures a medicine lot never leaves by (inventory.services.NOT_FOR_MEDICINES): their dialogs do not offer it.
NO_MEDICINES = ('issue', 'return')


def offered(kind, row):
    """Whether the dialog of `kind` offers the lot of a stock row (Bucket): a medicine's only by a write-off or a
    transfer (and a count)."""
    return kind not in NO_MEDICINES or row.item.medicine_id is None


@permission_required(RECORD, raise_exception=True)
def departure(request, kind):
    """A lot leaving a location: an issue, a write-off, a return to the supplier or a transfer; from a stock
    row the lot and its location are chosen (`?location=&lot=`)."""
    if kind not in DEPARTURES:
        raise Http404
    form_class, heading = DEPARTURES[kind]
    back = _back(request)
    buckets = [row for row in read.buckets() if row.quantity > 0 and offered(kind, row)]
    chosen = f'{request.GET.get("location", "")}:{request.GET.get("lot", "")}'
    preset = next((row for row in buckets if f'{row.location.pk}:{row.lot.pk}' == chosen), None)
    context = _context(heading=heading, back_url=back)
    if request.method == 'POST':
        form = form_class(request.POST, buckets=buckets)
        if form.is_valid():
            try:
                with already.sending(form):
                    operation = form.save(request.user)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, back=back, shown_at='inventory:void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _recorded(operation))
                return done(request, back)
        return dialogs.page(request, 'inventory/dialog.html', {**context, 'form': form, 'again': _again(form)},
                            refused=True)
    form = form_class(buckets=buckets, site=preset.site if preset else None)
    replaced = _replaced(request, kind)
    if replaced is not None:
        line = replaced.lines.filter(quantity__lt=0).first()
        form.initial.update(replaces=replaced.pk, date=replaced.date, reason=replaced.reason,
                            quantity=-line.quantity if line is not None else None)
        if kind == 'return':
            form.initial.update(supplier=replaced.supplier_id, reference=replaced.reference)
        context['again'] = _again(form)
    if preset is not None:
        form.initial['source'] = chosen
        if kind == 'return':
            first = (InventoryLine.objects.filter(lot=preset.lot, kind='in', operation__is_deleted=False)
                     .select_related('operation').order_by('operation__date', 'id').first())
            if first is not None:
                form.initial['supplier'] = first.operation.supplier_id
    if not buckets:
        context['empty'] = _('Nothing is in stock: receive a delivery first.')
    return dialogs.page(request, 'inventory/dialog.html', {**context, 'form': form})


@permission_required(RECORD, raise_exception=True)
def take(request, pk):
    """Take from the store (plan/medicine-stock/SPEC.md v2, 4.2), opened from a treatment whose medicine comes from the
    store: the lots of its medicine with stock (an expired one is listed and refused on the day it is expired), a day
    of its course, the quantity. Needs Treatments: Read too (services.may_take, the one rule); a treatment the person
    may not see is not found. `?replaces=`: Movements' Enter again of a voided taking, its lot in its location
    (`?location=&lot=`), day and quantity filled in."""
    from farm.health import dose, read as health_read, store
    if not services.may_take(request.user):
        raise PermissionDenied
    treatment = health_read.treatment_of(pk)
    if treatment is None:
        raise Http404
    units = list(treatment.units.select_related('production_department__site'))
    back = _back(request)
    buckets = [row for row in read.buckets() if row.quantity > 0 and treatment.medicine_id is not None
               and row.item.medicine_id == treatment.medicine_id]
    today = site_today(units[0].production_department.site) if units else None
    expired = sorted({row.lot for row in buckets if today and row.lot.expiry_date and row.lot.expiry_date < today},
                     key=lambda lot: lot.expiry_date)
    intro = _('%(medicine)s for %(units)s, %(first)s to %(last)s.') % {
        'medicine': treatment.medicine or treatment.get_method_display(),
        'units': ', '.join(unit.code for unit in units), 'first': shown_date(treatment.start_date),
        'last': shown_date(treatment.end_date)}
    if expired:
        intro += ' ' + _('Expired, never given: %(lots)s.') % {'lots': ', '.join(
            f'{services.lot_label(lot)} ({shown_date(lot.expiry_date)})' for lot in expired)}
    if buckets:
        taken = store.provider().taken([treatment.pk]).get(treatment.pk, (0,))[0]
        intro += ' ' + dose.before_taking(treatment, health_read.STORE_UNITS[buckets[0].item.unit], taken)
    context = _context(heading=_('Take from the store'), back_url=back, intro=intro)
    if request.method == 'POST':
        form = TakeForm(request.POST, buckets=buckets, treatment=treatment)
        if form.is_valid():
            try:
                with already.sending(form):
                    operation = form.save(request.user)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, back=back, shown_at='inventory:void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _recorded(operation))
                in_all = store.provider().taken([treatment.pk]).get(treatment.pk, (0,))[0]
                strength = dose.after_taking(treatment, health_read.STORE_UNITS[buckets[0].item.unit], in_all) if in_all else ''
                if strength:
                    messages.info(request, _('Taken in all: %(said)s') % {'said': strength})
                return done(request, back)
        return dialogs.page(request, 'inventory/dialog.html', {**context, 'form': form, 'again': _again(form)},
                            refused=True)
    form = TakeForm(buckets=buckets, treatment=treatment, site=units[0].production_department.site if units else None)
    replaced = _replaced(request, OperationKind.ISSUE)
    if replaced is not None and TreatmentDraw.objects.filter(operation=replaced).exists():
        line = replaced.lines.filter(quantity__lt=0).first()
        form.initial.update(replaces=replaced.pk, date=replaced.date,
                            quantity=-line.quantity if line is not None else None)
        context['again'] = _again(form)
    chosen = f'{request.GET.get("location", "")}:{request.GET.get("lot", "")}'
    if chosen in form.fields['source'].buckets:
        form.initial['source'] = chosen
    if not buckets:
        context['empty'] = _('%(medicine)s is not in stock: receive a delivery first.') % {
            'medicine': treatment.medicine}
    return dialogs.page(request, 'inventory/dialog.html', {**context, 'form': form})


@permission_required(RECORD, raise_exception=True)
def count(request):
    """A count of one location at a time of a day: the lots the book has there then, each to be filled in (0 when none is
    left), and the lots found that the book did not have there. Choosing the location, the day or the time renders the
    form again with what was entered (core.crud's draft); nothing is saved until it is sent, and a refused one is drawn
    with the lots the book has by now (`_listed`)."""
    back = _back(request)
    context = _context(heading=_('Count a location'), back_url=back, rows_label=_('Found, not in the book'),
                       add_label=_('Add a lot'))
    if request.method == 'POST' and DRAFT not in request.POST:
        form = CountForm(request.POST)
        lines = CountLineFormSet(request.POST, prefix='lots')
        rows = FoundLotFormSet(request.POST, prefix='found')
        if form.is_valid() & lines.is_valid() & rows.is_valid():
            try:
                with already.sending(form, lines, rows):
                    operation = services.count(
                        request.user, location=form.cleaned_data['location'], day=form.cleaned_data['date'],
                        lines=[(line.cleaned_data['lot'], line.cleaned_data['quantity']) for line in lines.forms],
                        found=[(row['product'], row['lot_number'], row['expiry_date'], row['quantity'])
                               for row in kept_rows(rows)], units=units_of(kept_rows(rows)),
                        notes=form.cleaned_data['notes'], token=form.cleaned_data['token'],
                        **form.placed())
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, lines, rows, back=back, shown_at='inventory:void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _recorded(operation))
                return done(request, back)
        for said in lines.non_form_errors():                    # more lots than one count takes: no line of its own says it
            form.add_error(None, said)
        for lot in _voided_lots(lines):
            form.add_error(None, _('Lot %(lot)s was voided.') % {'lot': services.lot_label(lot)})
        location, day = _location(request.POST.get('location')), read_day(request.POST.get('date', ''))
        moment = _count_moment(location, day, request.POST.get('at', ''), _voided_count(request.POST.get('replaces')))
        return _refused(request, 'inventory/count.html', {
            **context, 'form': form, 'rows': rows, **_listed(request.POST, location, day, moment, refused=True)})
    data = request.POST if request.method == 'POST' else {}
    location = _location(data.get('location', request.GET.get('location', '')))
    typed = data.get('date', '')
    replaced = _replaced(request, OperationKind.COUNT) if not data else None
    if typed.strip():
        day = read_day(typed, request)                  # a day it cannot read is said back and kept, never today's
    elif replaced is not None:
        day = replaced.date                             # entered again in the voided count's place: its day
    else:
        day = site_today(location.site) if location else None
    # opened without a location it stands on today, as every dialog of the store does (Dialog); what a person cleared stays so
    form = CountForm(initial={'location': location.pk if location else None, **({'date': day or typed} if day or data else {}),
                              'at': data.get('at', ''), 'notes': data.get('notes', ''),
                              'replaces': data.get('replaces') or (replaced.pk if replaced else None)},
                     site=location.site if location else None)
    moment = _count_moment(location, day, data.get('at', ''), replaced or _voided_count(data.get('replaces')))
    rows = FoundLotFormSet(prefix='found', initial=_posted_rows(data, 'found', FoundLotFormSet.form.base_fields))
    return render_page(request, 'inventory/count.html', {**context, 'form': form, 'rows': rows,
                                                         **_listed(data, location, day, moment)})


def _voided_count(value):
    """The voided count a posted `replaces` names, or None."""
    if not _is_uuid(value or ''):
        return None
    return InventoryOperation.all_objects.filter(pk=value, kind=OperationKind.COUNT, is_deleted=True).first()


def _count_moment(location, day, typed, replaced):
    """(moment, order of entry, when recorded, whether old) a count of `location` on `day` takes its place at, as far
    as the dialog knows it (inventory.services `_placed`): the time typed; the voided count's own, its order of entry,
    the moment it was recorded and its mark (written before inventory 0003) too, when it is entered again on its day at
    its location without a time (R3-H1 of REVIEW-3; R4-H1 and R4-M2 of REVIEW-4); now on today; else nothing, until a
    time is given (the book shown is then the end of the day)."""
    nothing = (None, None, None, False)
    if location is None or day is None:
        return nothing
    zone = zone_of(location.site)
    at = read_time(typed or '')
    same = replaced is not None and replaced.date == day and replaced.location_id == location.pk
    if at is not None:
        moment, _said = occurred(day, at, timezone.now(), zone)
        if same and moment == replaced.ordered_at:
            return replaced.ordered_at, replaced.entered, replaced.placed_by or replaced.created_at, False
        return moment, None, None, False
    if same:
        return replaced.ordered_at, replaced.entered, replaced.placed_by or replaced.created_at, replaced.legacy
    if day == site_today(location.site):
        return occurred(day, None, timezone.now(), zone)[0], None, None, False
    return nothing


def _later(location, day, moment):
    """[{'time', 'operation', 'lines'}]: the day's entries at the location after the count, said in the dialog
    so the counter sees what lands after it (the coordinator on REVIEW-2 of core-fixes-3), a time the rule placed said
    as not given (R3-M1)."""
    at, entered, _recorded, _old = moment
    if location is None or day is None or at is None:
        return []
    zone = zone_of(location.site)
    return [{'time': said_time(operation, zone) or _('time not given'),
             'operation': operation, 'lines': [line for line in operation.lines.all() if line.location_id == location.pk]}
            for operation in read.placed_after(location, day, at, entered)]


def _location(value):
    if not _is_uuid(value or ''):
        return None
    return StorageLocation.objects.select_related('site').filter(pk=value).first()


def _posted_rows(data, prefix, names, most=30):
    """The rows of a list as they were posted, `most` at the most, to show again (nothing validated)."""
    try:
        total = int(data.get(f'{prefix}-TOTAL_FORMS', 0))
    except ValueError:
        return []
    rows = [{name: data.get(f'{prefix}-{index}-{name}', '') for name in names} for index in range(min(total, most))]
    return [row for row in rows if any(row.values())]


def _listed(data, location, day, moment, refused=False):
    """What the count dialog draws of the book, one builder for a new dialog, a draft and a refused count: `pairs`, [(line
    form, lot, book quantity)], a line for every lot the book has in `location` at the count's `moment` (a lot delivered
    since the dialog was drawn with them: INV-1), then for every other lot a figure was typed for, at a book of 0 (None
    while the day cannot be read: no book is known), each with the figure typed for it in `data` (INV-V2)
    while the location is the one they were listed for; `lines` their list, bound when `refused` so each says what is
    missing in it (not over the limit of one count, which the dialog says); and `later` (_later)."""
    typed = {row['lot']: row['quantity'] for row in _posted_rows(data, 'lots', ('lot', 'quantity'),
                                                                 settings.DATA_UPLOAD_MAX_NUMBER_FIELDS)   # as many as it has
             if row['quantity'].strip() and _is_uuid(row['lot'])}
    if location is None or data.get('listed', str(location.pk)) != str(location.pk):
        typed = {}                      # typed for the lots of another location (INV-V1)
    book = read.book_at(location, day, *moment) if location and day else []
    held = {str(lot.pk) for lot, _quantity in book}
    rows = book + [(lot, 0 if day else None) for lot in InventoryLot.objects.select_related(
        'item__feed', 'item__medicine').filter(pk__in=typed.keys() - held)]
    initial = [{'lot': lot.pk, 'quantity': typed.get(str(lot.pk), '')} for lot, _quantity in rows]
    sent = {'lots-TOTAL_FORMS': len(rows), 'lots-INITIAL_FORMS': len(rows),
            **{f'lots-{index}-{name}': value for index, row in enumerate(initial) for name, value in row.items()}}
    bound = refused and len(rows) <= CountLineFormSet.max_num           # over it only a part would be built, and drawn
    lines = CountLineFormSet(sent if bound else None, prefix='lots', initial=initial)
    return {'location': location, 'day': day, 'lines': lines, 'later': _later(location, day, moment),
            'pairs': [(line, lot, quantity) for line, (lot, quantity) in zip(lines.forms, rows, strict=True)]}


def _voided_lots(lines):
    """The lots of a count's posted lines that were voided since its dialog was drawn: their lines go, so it is said."""
    gone = [line['lot'].value() for line in lines.forms if line.is_bound and 'lot' in line.errors]
    return InventoryLot.all_objects.filter(pk__in=[pk for pk in gone if _is_uuid(pk or '')], is_deleted=True)


@permission_required(VOID, raise_exception=True)
def void(request, pk):
    """Voids an operation, with the reason."""
    operation = get_object_or_404(InventoryOperation.objects.select_related('location', 'supplier'), pk=pk)
    if not services.may_void(request.user, taking=TreatmentDraw.objects.filter(operation=operation).exists()):
        raise PermissionDenied                  # a taking names its treatment (SPEC 8.1): never a dialog that refuses
    lines = list(operation.lines.select_related('location', 'lot__item__feed', 'lot__item__medicine'))
    back = _back(request)
    context = _context(operation=operation, lines=lines, heading=_('Void operation'), back_url=back)
    if request.method == 'POST':
        form = VoidForm(request.POST)
        if form.is_valid():
            try:
                services.void(request.user, operation, form.cleaned_data['reason'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('%(operation)s of %(date)s voided.') % {
                    'operation': operation.get_kind_display(), 'date': shown_date(operation.date)})
                return done(request, back)
        return dialogs.page(request, 'inventory/void.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'inventory/void.html', {**context, 'form': VoidForm()})


# ---- Operations › Feeding › Feed plan (inventory/feed_plan.py; its props and file: inventory/feed_plan_page.py) ----
FILES = ('csv', 'excel')          # the files of the feed plan: a program's, and one for a spreadsheet


def _feed_plan_page(request, title, context):
    eyebrow, group = feed_plan_page.eyebrow()
    context.update(title=title, eyebrow=eyebrow, group=group)
    return render_page(request, 'inventory/feed_plan_next.html' if is_next(request) else 'inventory/feed_plan.html',
                       context)


@permission_required(VIEW, raise_exception=True)
def feed_plan(request):
    """The feed plan: a row per site and feed, the notices, a chart per row; `?format=csv` every day as a file
    (`excel`: for a spreadsheet of the reader's language). The plan is read once (feed_plan.plan)."""
    plan = feed_plan_read.plan()
    site, sites = query.named(request.GET.get('site', ''), feed_plan_page.sites_of(plan), Site.objects)
    chosen = str(site.pk) if site is not None else ''
    lines = [line for line in plan.lines if not chosen or str(line.site.pk) == chosen]
    if request.GET.get('format') in FILES:
        return feed_plan_page.file_response(lines, 'feed-plan', excel=request.GET['format'] == 'excel')
    kept = {'site': chosen} if chosen else {}
    files = {form: f"{reverse('inventory:feed_plan')}?{urlencode({**kept, 'format': form})}" for form in FILES}
    return _feed_plan_page(request, _('Feed plan'), {
        'props': feed_plan_page.page_props(request, plan, lines, sites, chosen, files),
        'charts': feed_plan_page.charts_props(lines), 'lines': lines})


@permission_required(VIEW, raise_exception=True)
def feed_plan_line(request, site_pk, feed_pk):
    """A feed at a site: its row, the batches in units that eat it, every day's need and projected stock, its chart;
    `?format=csv` or `excel` its days as a file. 404 when the plan has no such row."""
    site = get_object_or_404(Site.all_objects, pk=site_pk)
    feed = get_object_or_404(Feed.all_objects, pk=feed_pk)
    plan = feed_plan_read.plan()
    line = next((each for each in plan.lines if each.site.pk == site.pk and each.feed.pk == feed.pk), None)
    if line is None:
        raise Http404
    if request.GET.get('format') in FILES:
        return feed_plan_page.file_response([line], f'feed-plan-{site.code}-{feed.code}',
                                            excel=request.GET['format'] == 'excel')
    title = _('Feed plan · %(feed)s · %(site)s') % {'feed': feed.name, 'site': site.name}
    page = reverse('inventory:feed_plan_line', args=[site.pk, feed.pk])
    files = {form: f'{page}?format={form}' for form in FILES}
    return _feed_plan_page(request, title, {
        'props': feed_plan_page.line_props(request, plan, line, title, files),
        'charts': feed_plan_page.charts_props([line]), 'line': line})
