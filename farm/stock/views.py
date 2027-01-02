"""Operations › Production units: every tank, pond and cage of Setup with the fish in it now, and the
operations on them (the platform's /sites/tanks). It is a read page, not a CRUD tab: one table, a
drawer for the unit picked (`?unit=`), and the operation dialogs, each a URL that renders its form in
the shared dialog (templates/modal_base.html, frontend/components.ts) or as a page, posts to itself
and goes back to the page with the drawer open (core.crud.done).

Every filter and the open drawer live in the query string, so a view can be linked to and the back
button works. Who may do what: reading the page needs view on the stock operations, recording one
add, voiding one delete (config/access.py); the buttons a person cannot use are not shown, and the
views refuse them too. The feeding figures (FCR, last fed, the drawer's Feeding part) come from the
feeding records (farm/feeding), whose dialog the drawer offers first; the Temp. and O₂ columns, the
status dot and the drawer's Water section from the water samples (farm/water), for people who may read
them; the drawer's Health section from the health records (farm/health), and the medicine withdrawal (the row's
mark and the drawer's Harvest and handling section) through the handling check (farm/handling)."""
import uuid
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import formats
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _, gettext_lazy, ngettext, pgettext

from core import already, dialogs, navigation
from core.find import matches
from core.ui import is_next
from core.confirmed import ChangedMeanwhile
from core.crud import DRAFT, done, render_page
from core.platform import correction_window_days
from core.query import named
from core.people import recorder
from core.templatetags.dates import company_clock

from ..feeding import read as feeding_read, views as feeding_views
from ..feeding.projection import blind_said, outside_said
from ..health import arrival, cases, read as health_read, services as health_services, views as health_views
from ..health.rises import beside
from ..forms.stock import (
    BatchDetailsForm, BatchInputForm, CountCorrectionForm, CullForm, DeliveryForm, DiseaseAsked, EscapeForm, GradingForm, HarvestForm, InputLineFormSet, MortalityForm,
    PlannedForm, StockVoidForm, TransferForm, WeighingForm, destinations, kept_rows, stockable_units,
)
from ..harvest import read as harvest_read, views as harvest_views
from .. import onward, placements, recording, words
from ..handling import check
from ..models import Batch, HandlingPlanItem, Site, StockOperation, Tank, UnitRound
from ..models.feeding import FeedTarget
from ..models.stock import AdjustmentReason, CullMethod, takes_fish
from ..templatetags.stock import fish, grams, number, tonnes, weighed_said
from ..water import views as water_views
from . import again, at_sea, looked, loops, raised, read, records, said, services
from .services import AlreadyRecorded

VIEW, RECORD, VOID = services.VIEW, services.RECORD, services.VOID
FILTERS = ('q', 'site', 'kind', 'occupancy', 'status')
NO_SITE = 'none'
STOCKED, EMPTY = 'stocked', 'empty'
HISTORY = 20    # operations listed in the drawer


# ---- the query string ----------------------------------------------------------------------------
def _params(request):
    return {key: request.GET.get(key, '').strip() for key in (*FILTERS, 'unit')}


def _kept(params, **changes):
    return {key: value for key, value in {**params, **changes}.items() if value and key in (*FILTERS, 'unit')}


def _query(params, **changes):
    return urlencode(_kept(params, **changes))


def page_url(params, **changes):
    """The page with these filters (and drawer), one or more of them changed; empty ones left out."""
    query = _query(params, **changes)
    return reverse('farm:production_units') + (f'?{query}' if query else '')


def _place():
    place = navigation.place(VIEW)
    return place.entry.label, place.section.label


def _context(**extra):
    title, section = _place()
    return {'title': title, 'eyebrow': f'{section} · {title}', **extra}


# ---- the page ------------------------------------------------------------------------------------
def _site_key(unit):
    site = unit.production_department.site
    return str(site.pk) if site else NO_SITE


def _matches(unit, stock, params, sealed=False):
    """Whether a unit passes the filters. A unit whose fish data the person may not read (`sealed`, read.withheld) is
    never "empty": it is kept with the stocked ones (sealing-hotfix REVIEW-1 M-2)."""
    site, kind, occupancy, status, query = (params[key] for key in ('site', 'kind', 'occupancy', 'status', 'q'))
    if site and _site_key(unit) != site:
        return False
    if kind and unit.kind != kind:
        return False
    occupied = stock is not None or sealed
    if occupancy == STOCKED and not occupied or occupancy == EMPTY and occupied:
        return False
    if status and unit.status != status:
        return False
    if query:
        words = [unit.code, unit.name]
        if stock is not None:
            for batch in (share.batch for share in stock.shares):
                words += [batch.code, batch.called, batch.species.common_name, batch.species.local_name,
                          batch.species.scientific_name]
        return matches(query, *words)
    return True


def _clean(params, units, sites):
    """Drops a filter value that names nothing there is (as the tabs do). `sites`: those offered."""
    valid = {
        'site': set(sites),
        'kind': set(Tank.Kind.values), 'occupancy': {STOCKED, EMPTY}, 'status': set(Tank.Status.values),
        'unit': {str(unit.pk) for unit in units},
    }
    return {key: value if key not in valid or value in valid[key] else '' for key, value in params.items()}


def _buttons(params, key, options, all_label):
    """A row of filter buttons: "All" and one per option, each a link that changes only this filter."""
    return [{'label': all_label, 'href': page_url(params, **{key: ''}), 'pressed': not params[key]}] + [
        {'label': label, 'href': page_url(params, **{key: value}), 'pressed': params[key] == value}
        for value, label in options]


@permission_required(VIEW, raise_exception=True)
def production_units(request):
    units = list(Tank.objects.select_related('production_department__site', 'system'))
    units.sort(key=lambda unit: (unit.production_department.site.name if unit.production_department.site else '',
                                 unit.production_department.name, unit.code))
    stock = read.stock_of(units)
    sealed = read.withheld(units)
    sites = {}
    for unit in units:
        site = unit.production_department.site
        sites[_site_key(unit)] = site.name if site else _('No site')
    params = _params(request)
    if params['site'] not in sites:                       # a site without a unit: none of its units is the answer
        site, _offered = named(params['site'], (), Site.objects)
        if site is not None:
            sites[str(site.pk)] = site.name
    params = _clean(params, units, sites)
    shown = [unit for unit in units if _matches(unit, stock.get(unit.pk), params, unit.pk in sealed)]
    site_options = sorted(((key, name) for key, name in sites.items() if key != NO_SITE), key=lambda item: item[1])
    if NO_SITE in sites:
        site_options.append((NO_SITE, sites[NO_SITE]))
    round_site = params['site'] or (next(iter(sites)) if len(sites) == 1 else '')
    kinds_present = {unit.kind for unit in units}
    drawer_unit = next((unit for unit in units if str(unit.pk) == params['unit']), None)
    recent = list(records.with_related(records.of_lines(unit=drawer_unit))[:HISTORY]) if drawer_unit else []
    # the drawer says beside each weighing it lists what it corrected
    feeding = feeding_views.unit_figures(request.user, stock, details=[drawer_unit] if drawer_unit else (),
                                         corrected_from=min((operation.date for operation in recent), default=None))
    # density and capacity at the estimate (REVIEW-06-08 M2), the one reader for the list and the drawer, computed as the
    # system for everyone who may see the stock (H1 of REVIEW-1 of core-fixes-5)
    feeding_read.with_estimates(stock, user=request.user)
    biomass, estimated = read.held_together(stock[unit.pk] for unit in shown if unit.pk in stock)
    water = water_views.unit_water(request.user, shown)
    withdrawals = check.in_force_now([unit for unit in shown if unit.pk in stock])
    chips = placements.of(shown, request.user)
    dead = read.deaths_lately([unit for unit in shown if unit.pk not in sealed], stock)
    # whose deaths are raised (farm/stock/raised.py), and what is done about the drawer's unit, also one the filters leave out
    rises = raised.judged(shown, stock, dead)
    of_drawer = ([] if drawer_unit is None else [found for found in [rises.get(drawer_unit.pk)] if found is not None]
                 if drawer_unit in shown else list(raised.now([drawer_unit]).values()))

    context = _context(
        units=units, stocked=len(stock), tabs=records.tabs('units'),
        rows=[{'unit': unit, 'stock': stock.get(unit.pk), 'feeding': feeding.get(unit.pk),
               'water': water.get(unit.pk), 'withdrawal': withdrawals.get(unit.pk), 'placements': chips.get(unit.pk, ()),
               'dead': said.dead_said(dead.get(unit.pk)), 'rise': rises.get(unit.pk), 'selected': unit is drawer_unit, 'sealed': unit.pk in sealed,
               'href': page_url(params, unit=str(unit.pk)), 'takes_fish': takes_fish(unit) and unit.pk not in sealed}
              for unit in shown],
        biomass=biomass, biomass_estimated=estimated,
        count_line=ngettext('%(count)d unit', '%(count)d units', len(shown)) % {'count': len(shown)},
        show_feeding=request.user.has_perm(feeding_views.VIEW),
        show_water=request.user.has_perm(water_views.VIEW), water_critical=water_views.critical_count(water),
        params=params, query=params['q'],
        search_hidden=[(key, params[key]) for key in (*FILTERS, 'unit') if key != 'q' and params[key]],
        status_hidden=[(key, params[key]) for key in (*FILTERS, 'unit') if key != 'status' and params[key]],
        site_buttons=_buttons(params, 'site', site_options, _('All sites')) if len(site_options) > 1 else [],
        kind_buttons=_buttons(params, 'kind', [(value, label) for value, label in _kind_options()
                                               if value in kinds_present], _('All')),
        occupancy_buttons=_buttons(
            params, 'occupancy', [(STOCKED, pgettext('occupancy', 'Stocked')), (EMPTY, _('Empty'))], _('All')),
        statuses=Tank.Status.choices, chosen_status=params['status'],
        clear_url=page_url({}, unit=params['unit']),
        can_record=request.user.has_perm(RECORD), can_void=request.user.has_perm(VOID),
        can_setup=request.user.has_perm('farm.view_tank'),
        new_batch_url=reverse('farm:stock_input') + _with_query(_query(params, unit='')),
        # the day's dead on one page (farm/stock/mortality_round.py), of the site filtered by or the only one there is
        round_url=reverse('farm:mortality_round') + _with_query('' if round_site in ('', NO_SITE) else f'site={round_site}'),
    )
    if drawer_unit is not None:
        context.update(_drawer(request, drawer_unit, stock.get(drawer_unit.pk), feeding.get(drawer_unit.pk),
                               params, recent, sealed=drawer_unit.pk in sealed),
                       drawer_rises=beside(request.user, of_drawer), **_looked_today(drawer_unit))
    if is_next(request):
        # the new look: the table on the shared list page, the drawer as the server draws it (farm/stock/units_next.py)
        from .units_next import units_props
        return render_page(request, 'farm/production_units_next.html', {**context, 'props': units_props(request, context)})
    return render_page(request, 'farm/production_units.html', context)


def _kind_options():
    """The kind filter's buttons, in the plural (the source's labels)."""
    return [(Tank.Kind.TANK, _('Tanks')), (Tank.Kind.POND, _('Ponds')), (Tank.Kind.CAGE, _('Cages'))]


def _with_query(query):
    return f'?{query}' if query else ''


def _without_voids(part, sealed):
    """The feeding part of a drawer, its records offered for no void when the unit's fish data is withheld from the
    person (the feeding service refuses them its writes)."""
    if sealed:
        for item in part.get('feedings', ()):
            item['void_url'] = ''
    return part


def _drawer(request, unit, stock, feeding, params, operations, sealed=False):
    """The drawer of one unit: its fish, its feeding, the handling check of a harvest today, its health, the
    operations that make sense for it (feeding first, the daily one), its recent history (`operations`, the last HISTORY)."""
    query = _with_query(_query(params, unit=str(unit.pk)))
    can_record = request.user.has_perm(RECORD)
    earliest = services.earliest(unit)
    # A weighing's line compares the estimate it replaced with what was weighed (farm/feeding/projection.py).
    corrections = ({(correction.batch_id, correction.day): correction for correction in feeding.corrections}
                   if feeding else {})
    harvest_read.add_book(line for operation in operations for line in operation.movements.all())
    history, past, inside = [], records.gone_past(operations), cases.of(operation.pk for operation in operations)
    # a voided one is entered again in its place (farm/stock/again.py), while its day may still be dated
    links = records.links(request.user, operations, _kept(params, unit=str(unit.pk)), sealed, lambda operation: earliest)
    for operation in operations:
        item = records.entry(operation, unit, past, inside)
        void_url, again_url = links.get(operation.pk, ('', ''))
        history.append({
            **item, 'void_url': void_url, 'again_url': again_url,
            'case_url': cases.url(request.user, item['case'], request.get_full_path()),
            'corrections': [{'correction': corrections[(line.batch_id, operation.date)], 'batch': line.batch}
                            for line in item['lines'] if line.kind == 'weighing' and line.unit_id == unit.pk
                            and not operation.is_deleted and (line.batch_id, operation.date) in corrections]})
    # A unit whose fish data the person may not read (`sealed`) offers no stock or feeding dialog and is never "ready
    # to stock": the services refuse them its writes (sealing-hotfix REVIEW-1 M-2).
    open_to_fish = takes_fish(unit) and not sealed
    actions = []
    # An empty unit whose fish left on a day that may still be dated offers the same dialogs, for a record of such a
    # day (S-04); the drawer says so.
    left = read.left_within([unit], services.earliest).get(unit.pk, []) if stock is None and not sealed else []
    if (stock is not None or left) and request.user.has_perm(feeding_views.RECORD):
        feeding_form = recording.KINDS['feeding']
        actions.append({'label': feeding_form.action, 'url': feeding_form.address(unit) + query})
    if can_record and (stock is not None or left):
        actions += [{'label': heading, 'url': reverse(f'farm:stock_{kind}', args=[unit.pk]) + query}
                    for kind, (_form, heading) in OPERATIONS.items()]
        if open_to_fish and stock is not None:
            actions.append({'label': _('Stock another batch'), 'url': reverse('farm:stock_input') + query})
    for index, action in enumerate(actions):
        action['primary'] = index == 0 and stock is not None
    return {
        **_without_voids(feeding_views.drawer(request, unit, stock, feeding, query), sealed),
        **water_views.drawer(request, unit),
        **harvest_views.drawer(request, unit, stock),
        **health_views.drawer(request, unit, page_url(params, unit=str(unit.pk))),
        # every alert the unit's monitoring card counts for this person, by the card's own rule: the drawer the card's "N
        # more alerts" opens heads with them, outside the Water section (REVIEW-FINAL-3 F3-2, REVIEW-FINAL-4 F4-4)
        'drawer_alerts': _card_alerts(request, unit),
        'feeding': feeding,
        # Each batch with its feed and FCR (read.figures keeps the order of the stock's shares; None: no feeding rights).
        'batch_rows': list(zip(stock.shares, feeding.shares if feeding else [None] * len(stock.shares)))
        if stock is not None else [],
        # Today's ration of each batch, at its estimated weight (farm/feeding/projection.py).
        'ration_rows': _ration_rows(stock, feeding),
        # the systems it is in, against their max biomass (XCK-2)
        'drawer_loads': loops.loads([unit.pk]).values(),
        # a unit at sea: the density of an open cage, the fish one unit may hold, and the fallow of its site
        # (farm/stock/at_sea.py; LAW-7, LAW-9, LAW-10)
        'drawer_density': at_sea.density(unit, stock),
        'drawer_room': at_sea.room(unit, stock),
        'drawer_fallow': _fallow_said(unit) if stock is None else '',
        'drawer': unit, 'drawer_stock': stock, 'drawer_sealed': sealed, 'history': history, 'actions': actions,
        'records_url': f"{reverse('farm:stock_records')}?{urlencode({'unit': unit.pk, 'voided': '1'})}",
        'left': left,
        'window_days': correction_window_days(),
        'drawer_placements': placements.of([unit], request.user).get(unit.pk, ()),
        'drawer_days': stock.days(services.local_today(unit)) if stock else None,
        'stock_url': reverse('farm:stock_input') + query if can_record and open_to_fish else '',
        'close_url': page_url(params, unit=''),
        'takes_fish': open_to_fish,
        'edit_unit_url': reverse('farm:tank_edit', args=[unit.pk]) if request.user.has_perm('farm.change_tank') else '',
    }


def _fallow_said(unit):
    """What the ledger says of the fallow of the unit's site, '' on land."""
    site = unit.production_department.site
    found = at_sea.standing([site]) if site is not None else {}       # a department without a site (F-212)
    if site is None or site.pk not in found:
        return ''
    fallow = found[site.pk]
    return at_sea.WITHHELD if fallow is None else fallow.said(services.local_today(unit))


def _looked_today(unit):
    """What is known of today's round of the drawer's unit (looked.py): the record that somebody looked and found none dead, or
    whether nobody is known to have looked, and whether the hour for it has passed; and whether yesterday's was forgotten."""
    today = services.local_today(unit)
    row = looked.rounds([unit], today, today).get((unit.pk, today))
    dead = -sum(line.count_delta for lines in read.deaths_on([unit.pk], today).values() for line in lines) if row is not None else 0
    return {'drawer_round': row, 'drawer_round_said': looked.said(row, dead) if row is not None else '',
            'drawer_unseen': bool(looked.missing([unit], early=True)), 'drawer_unseen_late': bool(looked.missing([unit])),
            'drawer_forgotten': bool(looked.forgotten([unit]))}


def _card_alerts(request, unit):
    """[(state key, reason)] the unit's card says to this person, None when they could not be read."""
    from monitoring import read as monitoring_read      # (monitoring reads farm: never imported at farm's load)
    return monitoring_read.card_reasons(unit, request.user)


def _ration_rows(stock, feeding):
    """[(batch, projection.ShareDay, why there is no ration)] of the drawer's unit today."""
    if stock is None or feeding is None or feeding.ration is None:
        return []
    batches = {share.batch.pk: share.batch for share in stock.shares}
    return [(batches[share.batch_id], share, share.end.why(batches[share.batch_id]))
            for share in feeding.ration.shares if share.batch_id in batches]


# ---- the dialogs ---------------------------------------------------------------------------------
def _back(request, unit=None):
    """Where a dialog goes back to: the page it was opened from (`next`, a local address: the feeding list,
    the harvest plan), else this page, filters kept, with the drawer of `unit` open."""
    target = request.GET.get('next', '')
    if target.startswith('/') and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    params = _params(request)
    return page_url(params, unit=str(unit.pk) if unit is not None else params['unit'])


def _refused(request, template, context):
    """The form again, with the reasons it was not saved."""
    response = render_page(request, template, context)
    response.status_code = 422
    return response


@permission_required(RECORD, raise_exception=True)
def stock_input(request):
    """A new batch, into one unit (the drawer's, preselected) or several."""
    chosen = request.GET.get('unit', '')
    preselected = Tank.objects.filter(pk=chosen).first() if _is_uuid(chosen) else None
    kwargs = {'form_kwargs': _unit_choices(stockable_units()), 'prefix': 'units'}
    heading = (_('Stock unit %(unit)s') % {'unit': preselected.code} if preselected and
               takes_fish(preselected) else _('New batch'))
    stopped = health_read.movement_warnings([preselected] if preselected else stockable_units(), request.user)
    replaced = again.asked(request, 'input')
    if request.method == 'POST':
        form = BatchInputForm(request.POST)
        rows = InputLineFormSet(request.POST, **kwargs)
        lines = _lines(form, rows)
        if lines is not None:
            try:
                with already.sending(form, rows):
                    operation = form.save(request.user, lines)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, rows, back=_back(request, _first_unit(recorded.operation)),
                                      shown_at='farm:stock_void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                batch = operation.movements.first().batch
                messages.success(request, ' '.join(filter(None, [
                    _('Batch %(batch)s stocked: %(count)s fish into %(units)s.') % {
                        'batch': batch.code, 'count': number(form.cleaned_data['count']),
                        'units': ', '.join(unit.code for unit, _count in lines)},
                    state_now(request.user, lines[0][0]) if len(lines) == 1 else ''])))
                return done(request, _back(request, lines[0][0]))
        return dialogs.page(request, 'farm/stock_input.html', _context(form=form, rows=rows, heading=heading, stopped=stopped,
                                                                       replaced=replaced, back_url=_back(request)), refused=True)
    form = BatchInputForm(unit=preselected)
    initial = [{'unit': preselected.pk}] if preselected and takes_fish(preselected) else []
    if replaced is not None:
        said, initial = again.initial(replaced)
        form.initial.update(said)
    rows = InputLineFormSet(initial=initial, **kwargs)
    return dialogs.page(request, 'farm/stock_input.html', _context(form=form, rows=rows, heading=heading, stopped=stopped,
                                                                   replaced=replaced, back_url=_back(request)))


def _is_uuid(value):
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _unit_choices(units):
    """The units a row of a form can send fish to, each labelled with its room (form_kwargs of the rows); the room is
    worked out when a label is first drawn (`_Rooms`), never for a save that is not drawn again."""
    return {'units': units, 'labels': _Rooms(units)}


class _Rooms:
    """{unit id: its label} of `_unit_choice`, read the first time one is asked (REVIEW-1 of core-fixes-5, M1): the room
    at the estimate (M2) is one walk of the stock's lineage, which a dialog pays for only when it draws its list."""

    def __init__(self, units):
        self.units = units
        self.found = None

    def __bool__(self):
        return True

    def get(self, pk, default=None):
        if self.found is None:
            units = list(self.units)
            stock = feeding_read.with_estimates(read.stock_of(units))
            sealed = read.withheld(units)
            self.found = {unit.pk: _unit_choice(unit, stock.get(unit.pk), unit.pk in sealed) for unit in units}
        return self.found.get(pk, default)


def _unit_choice(unit, stock, sealed=False):
    """A unit in the stocking form's list: its code, name and room: T-01 · Start tank — 820 kg free. A unit whose fish data
    the person may not read (`sealed`, read.withheld) says so, with no room: never "empty" (REVIEW-1 of core-fixes-5, H1;
    sealing-hotfix REVIEW-1 M-2)."""
    if sealed:
        return f'{unit.code} · {unit.name} — {_("In confidential work — fish data not shared")}'
    if stock is None:
        room = _('empty, %(max)s kg max') % {'max': number(unit.max_biomass_kg or 0)}
    else:
        free = (unit.max_biomass_kg or 0) - stock.held_kg
        room = _('%(free)s kg free') % {'free': number(max(free, 0))}
    return f'{unit.code} · {unit.name} — {room}'


def _lines(form, rows):
    """[(unit, fish)] when the form and its rows are valid and add up; None otherwise (errors set)."""
    form_valid, rows_valid = form.is_valid(), rows.is_valid()
    if not (form_valid and rows_valid):
        return None
    lines = [(row.cleaned_data['unit'], row.cleaned_data['count']) for row in rows.forms
             if row.cleaned_data and row.cleaned_data.get('unit')]
    if not lines:
        form.add_error(None, _('Choose the unit the fish go into.'))
        return None
    units = [unit for unit, _count in lines]
    if len(set(units)) != len(units):
        form.add_error(None, _('Each unit can be listed once.'))
        return None
    placed = sum(count for _unit, count in lines)
    if placed != form.cleaned_data['count']:
        form.add_error('count', _('The units take %(placed)s fish, but %(count)s arrive: the split must add up.') % {
            'placed': number(placed), 'count': number(form.cleaned_data['count'])})
        return None
    return lines


def _first_unit(operation):
    line = operation.movements.order_by('id').first()
    return line.unit if line else None


# The operations on a unit's fish, in the order the drawer offers them: kind -> (form, heading).
OPERATIONS = {
    'mortality': (MortalityForm, recording.KINDS['mortality'].action),
    'weighing': (WeighingForm, recording.KINDS['weighing'].action),
    'transfer': (TransferForm, recording.KINDS['transfer'].action),
    'grading': (GradingForm, recording.KINDS['grading'].action),
    'cull': (CullForm, recording.KINDS['cull'].action),
    'harvest': (HarvestForm, recording.KINDS['harvest'].action),
    'delivery': (DeliveryForm, recording.KINDS['delivery'].action),
    'escape': (EscapeForm, gettext_lazy('Record escape')),
    'count': (CountCorrectionForm, gettext_lazy('Count correction')),
}


def _recorded(operation):
    """What the flash message says after an operation."""
    lines = list(operation.movements.select_related('unit', 'batch'))
    line = lines[0]
    params = {'count': number(abs(line.count_delta)), 'batch': line.batch.code, 'unit': line.unit.code}
    if operation.kind == 'mortality':
        return _('Mortality recorded: %(count)s fish of %(batch)s in %(unit)s.') % params
    if operation.kind == 'cull':
        text = _('Cull recorded: %(count)s fish of %(batch)s in %(unit)s.') % params
        return text if operation.cull_method != CullMethod.NOT_STUNNED else text + ' ' + _(
            'They were killed without being stunned: fish must be stunned first (akvakulturdriftsforskriften § 34). Tell whoever is '
            'responsible for the fish’s health, and void the record and enter it again if it is not what happened.')
    if operation.kind in ('transfer', 'grading'):
        moved = [item for item in lines if item.kind == 'transfer_in']
        text = (_('Transfer recorded: %(count)s fish of %(batch)s from %(unit)s to %(units)s.')
                if operation.kind == 'transfer' else
                _('Grading recorded: %(count)s fish of %(batch)s from %(unit)s to %(units)s.'))
        return text % {**params, 'count': number(sum(item.count_delta for item in moved)),
                       'units': ', '.join(item.unit.code for item in moved)}
    if operation.kind == 'delivery':
        return _('Delivery recorded: %(count)s fish of %(batch)s from %(unit)s to %(destination)s.') % {
            **params, 'destination': operation.delivery_record.destination}
    if operation.kind == 'adjustment' and line.reason == AdjustmentReason.COUNT_CORRECTION:
        text = (_('Count corrected: %(count)s more fish of %(batch)s in %(unit)s.') if line.count_delta > 0 else
                _('Count corrected: %(count)s fewer fish of %(batch)s in %(unit)s.'))
        return text % params
    if operation.kind == 'adjustment':
        return (_('Suspected escape of %(batch)s from %(unit)s recorded.') if line.uncounted else
                _('Escape recorded: %(count)s fish of %(batch)s from %(unit)s.')) % params
    if operation.kind == 'harvest':
        harvest = next(item for item in lines if item.kind == 'harvest')
        text = _('Harvest recorded: %(count)s fish of %(batch)s from %(unit)s, %(kilos)s kg weighed.') % {
            **params, 'count': number(-harvest.count_delta), 'kilos': number(harvest.measured_weight_kg, 1)}
        gone = said.not_for_food(operation.harvest_record)
        return f'{text} {" · ".join(gone)}.' if gone else text
    return _('Weighing recorded: %(batch)s in %(unit)s, average %(weight)s g.') % {
        **params, 'weight': number(line.avg_weight_g, 2)}


def state_now(user, *units):
    """What `units` hold now, a sentence for each, said after a save's own message (`_recorded`, a feeding's, a treatment's, a
    water sample's; the suggestions, A9): the fish left, their mean weight with the day it was measured, so it is never
    taken for today's, and when they were last fed, for who may read the feedings; the cleaner fish beside them with their
    own. Nothing for a unit whose fish the person may not read (read.withheld), and nothing of why; nothing for who may not
    read the stock. One read of these units' stock and one of their last feeding."""
    if not user.has_perm(VIEW):
        return ''
    units = read.data_shown(units)
    stock = read.stock_of(units)
    of_kind = {target: {pk: part for pk, item in stock.items() if (part := item.of(target)).count}
               for target in FeedTarget.values}
    fed = {target: feeding_read.last_fed_in(parts) for target, parts in of_kind.items()} \
        if user.has_perm(feeding_views.VIEW) else {}
    said = []
    for unit in units:
        kinds = []
        for target, parts in of_kind.items():
            if unit.pk not in parts:
                continue
            part = parts[unit.pk]
            words = (_('%(count)s cleaner fish, mean weight %(weight)s (%(measured)s)') if target == FeedTarget.CLEANER_FISH
                     else _('%(count)s fish, mean weight %(weight)s (%(measured)s)')) % {
                'count': fish(part.count), 'weight': grams(part.avg_weight_g), 'measured': weighed_said(part)}
            kinds.append(f'{words}, {check.last_fed_said(fed[target][unit.pk], unit, services.local_today(unit))}' if fed else words)
        said.append(_('%(unit)s now: %(state)s.') % {'unit': unit.code, 'state': '; '.join(kinds) or _('no fish')})
    return ' '.join(said)


def _then_now(request, operation):
    """`_recorded` and the state of the unit the operation was recorded on; of the unit the fish went to as well when they all
    went to one."""
    lines = list(operation.movements.select_related('unit__production_department__site').order_by('id'))
    unit, *others = {line.unit_id: line.unit for line in lines}.values()
    return ' '.join(filter(None, [_recorded(operation),
                                  state_now(request.user, unit, *(others if len(others) == 1 else ()))]))


def _events(request, unit):
    """The health events a mortality or a cull of `unit` can be recorded under, for people who may read them
    (None otherwise): the live ones of its site that concern it, open or closed within the backdating window."""
    if not request.user.has_perm('farm.view_healthevent') or unit.production_department.site is None:
        return None
    return health_read.concerning([unit.pk], closed_since=services.earliest(unit)).order_by('-date', '-created_at')


def _plan(request, unit, form_class):
    """The open plan a harvest or transfer is recorded from (`?plan=`, Operations › Harvest plan), or None."""
    chosen = request.GET.get('plan', '')
    if not issubclass(form_class, PlannedForm) or not _is_uuid(chosen):
        return None
    plan = (HandlingPlanItem.objects.filter(pk=chosen, unit=unit, kind=form_class.plan_kind)
            .select_related('operation', 'batch').first())
    return plan if plan is not None and plan.is_open else None


@permission_required(RECORD, raise_exception=True)
def record_operation(request, pk, kind):
    """An operation on the fish of one unit: mortality, a weighing, a transfer or split, a grading, a cull,
    a harvest. A transfer and a grading list the units the fish go into as rows (any unit that takes
    fish but this one). A harvest or a transfer recorded from a plan (`?plan=`) starts from it and fulfils it. One that
    enters a voided operation again (`?replaces=`, farm/stock/again.py) starts from what that one said."""
    if kind not in OPERATIONS:
        raise Http404
    unit = get_object_or_404(Tank.objects.select_related('production_department__site'), pk=pk)
    form_class, heading = OPERATIONS[kind]
    stock = read.stock_of([unit]).get(unit.pk)
    # The fish the record may be about: those in the unit now, and those that left it on a day that may still be
    # dated (flow fault S-04: a mortality or a weighing of a day before the harvest that emptied the unit). The
    # service decides on the record's own day.
    present = read.offered(unit, stock, services.earliest(unit))
    if form_class is HarvestForm:
        present = [share for share in present if not share.cleaner]      # cleaner fish are culled, not harvested
    plan = _plan(request, unit, form_class)
    withheld = bool(read.withheld([unit]))
    replaced = again.asked(request, kind, unit)
    context = _context(unit=unit, stock=stock, heading=heading, back_url=_back(request, unit), plan=plan,
                       replaced=replaced, window_days=correction_window_days(), withheld=withheld,
                       stopped=health_read.movement_warnings([unit], request.user) if issubclass(form_class, DiseaseAsked)
                       else (), onward=onward.offer(unit) if form_class.unit_by_unit and replaced is None else None)
    if not present or (withheld and request.method == 'GET'):
        # No fish now and none on a day that may still be dated, or fish whose data the person may not read: said, on a
        # GET and on a POST alike (a POST saves nothing, and says so with a refusal's status).
        response = dialogs.page(request, 'farm/stock_operation.html', context)
        if request.method == 'POST':
            response.status_code = 422
        return response
    # the units the rows can send fish to, for a form with rows only (a transfer, a grading): a mortality's dialog works
    # out no room (REVIEW-1 of core-fixes-5, M1)
    row_kwargs = {'form_kwargs': _unit_choices(destinations(unit)), 'prefix': 'rows'} if form_class.rows else {}
    form_kwargs = {'plan': plan} if issubclass(form_class, PlannedForm) else {}
    if request.method == 'POST' and DRAFT in request.POST and form_class.refresh_on:
        # A weighing's batch, date or weight changed, or where harvested fish go: the dialog again with the estimate, or the
        # facility asked for, for what was entered; nothing saved.
        form = form_class(unit=unit, present=present, **form_kwargs)
        form.starts_from(request.POST.dict())
        return dialogs.page(request, 'farm/stock_operation.html', {**context, 'form': form, 'rows': None,
                                                                  'estimate': _estimate(unit, form, request.user)})
    if request.method == 'POST':
        form = form_class(request.POST, unit=unit, present=present, events=_events(request, unit),
                          **form_kwargs)
        rows = form_class.rows(request.POST, **row_kwargs) if form_class.rows else None
        valid = form.is_valid() & (rows is None or rows.is_valid())
        if valid:
            try:
                with already.sending(form, rows):
                    operation = form.save(request.user, kept_rows(rows) if rows is not None else None)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, rows, back=_back(request, unit), shown_at='farm:stock_void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                # a mortality of 0 is the day's round of the unit, no operation (looked.py)
                messages.success(request, looked.recorded_said(*operation) if isinstance(operation, tuple) else _then_now(request, operation))
                if kind == 'escape':
                    messages.warning(request, said.escape_notice(operation))
                if getattr(form, 'sedation', None) is not None:
                    messages.warning(request, health_services.sedation_said(form.sedation))
                return onward.answer(request, _back(request, unit), lambda then: reverse(f'farm:stock_{kind}', args=[then]))
        return dialogs.page(request, 'farm/stock_operation.html', {**context, 'form': form, 'rows': rows,
                                                               'estimate': _estimate(unit, form, request.user)},
                            refused=True)
    form = form_class(unit=unit, present=present, events=_events(request, unit), **form_kwargs)
    if request.GET.get('batch') in form.present:
        form.initial['batch'] = request.GET['batch']
    planned_leg = plan is not None and plan.destination_unit_id
    initial = [{'unit': plan.destination_unit_id, 'count': plan.planned_count}] if planned_leg else []
    if replaced is not None:
        entered, initial = again.initial(replaced)      # what the voided one said, to be put right
        form.starts_from(entered)
    rows = form_class.rows(initial=initial, **row_kwargs) if form_class.rows else None
    return dialogs.page(request, 'farm/stock_operation.html', {**context, 'form': form, 'rows': rows,
                                                              'estimate': _estimate(unit, form, request.user)})


def _value(form, name):
    """A field's value as the dialog has it (posted, drafted or its default), parsed; None when it is not valid."""
    try:
        return form.fields[name].clean(form[name].value())
    except ValidationError:
        return None


def _estimate(unit, form, user):
    """The weighing dialog's line: the batch's estimated average on the day chosen, before the weighing (the walk's
    projection, farm/feeding/projection.py), and how the weight entered compares with it; what is incomplete or partly
    at the table's nearest temperature, its feeding days counted only for `user` with the feeding right (REVIEW-2 M2:
    farm.feeding.read.counts_shown, the one rule of every estimate's sentence). None for another operation, or when the
    batch and day give none."""
    if not isinstance(form, WeighingForm):
        return None
    # nothing of a day a record of the unit would be hidden on (core-fixes-6 A1: the service's guard, read.day_shown)
    day, batch_id = read.day_shown([unit], _value(form, 'date')), str(form['batch'].value() or '')
    if day is None or batch_id not in form.present or day > services.local_today(unit):
        return None
    # from the batch's measured point on (REVIEW-1 of core-fixes-5, M1): its estimate is the same as every feeding's
    unit_day = feeding_read.project([unit.pk], [(unit.pk, day)], measured_from=True).days.get((unit.pk, day))
    share = next((share for share in (unit_day.shares if unit_day else []) if str(share.batch_id) == batch_id), None)
    if share is None:
        return None
    average, count, kilos = (_value(form, name) for name in ('avg_weight_g', 'sample_count', 'sample_weight_kg'))
    entered = average if average is not None else kilos * 1000 / count if count and kilos else None
    [counted] = (feeding_read.counts_shown(user, share.counted_feedings) if share.blind_days or share.outside_days
                 else [True])
    unread = read.day_unread(share.batch_id, share.measured_on)
    return {'day': day, 'estimated_g': share.start_g, 'since': share.measured_on,
            'blind_said': blind_said(share.blind_days, counted, share.blind_on),
            # 8-G1, as every page that shows it (REVIEW-1 of core-fixes-4, L3)
            'outside_said': outside_said(share.outside_days, counted),
            'days': (day - share.measured_on).days if share.measured_on and not unread else None, 'entered_g': entered,
            'difference_g': entered - share.start_g if entered is not None else None,
            'difference_pct': 100 * (entered - share.start_g) / share.start_g if entered is not None else None}


@permission_required('farm.view_stockoperation', raise_exception=True)
def batch_details(request, pk):
    """All a batch says of itself (XCK-6: its strain, supplier, the supplier's batch number, name and notes were entered and
    shown nowhere), for who may read the stock; put right in the same dialog by who may record it, logged on the batch, and
    the question answered whether its fish were given medicine before they came. What the stocking fixed (origin, species,
    stage, date) is read only."""
    batch = get_object_or_404(Batch.objects.select_related('species', 'supplier'), pk=pk)
    chosen = _params(request)['unit']
    unit = Tank.objects.filter(pk=chosen).first() if _is_uuid(chosen) else None
    may_correct = request.user.has_perm(RECORD) and not batch.stocking_unseen
    context = _context(batch=batch, may_correct=may_correct, back_url=_back(request, unit),
                       came=arrival.came(batch)[0], given=arrival.rows(batch), cases=cases.of_batch(batch),
                       heading=_('Batch details: %(batch)s') % {'batch': batch.code})
    if request.method == 'POST':
        if not may_correct:
            raise PermissionDenied
        form = BatchDetailsForm(request.POST, instance=batch)
        if form.is_valid():
            try:
                form.save(request.user)
            except ChangedMeanwhile as crossed:
                # corrected by someone else since the dialog opened: the dialog again with their version (STK-8), as an
                # edit of any record is (core.crud)
                messages.error(request, crossed.message)
                return done(request, request.get_full_path())
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('Batch details saved: %(batch)s.') % {'batch': batch.code})
                return done(request, _back(request, unit))
        return dialogs.page(request, 'farm/stock_batch.html', {**context, 'form': form}, refused=True)
    form = BatchDetailsForm(instance=batch) if may_correct else None
    return dialogs.page(request, 'farm/stock_batch.html', {**context, 'form': form})


@permission_required(VOID, raise_exception=True)
def void_operation(request, pk):
    """Voids an operation, with the reason. One voided already, by someone else at the same moment or by the person's own
    void whose answer was lost, says who voided it, when and why, on the page it goes back to (STK-V1)."""
    operation = get_object_or_404(StockOperation.all_objects.select_related('deleted_by', 'escape_record',
                                                                            'opening_balance'), pk=pk)
    lines = list(operation.movements.select_related('unit', 'batch'))
    chosen = _params(request)['unit']
    unit = Tank.all_objects.filter(pk=chosen).first() if _is_uuid(chosen) else None
    context = _context(operation=operation, lines=lines, heading=_('Void operation'),
                       back_url=_back(request, unit))
    if operation.is_deleted:
        return _voided_already(request, operation, _back(request, unit))
    if request.method == 'POST':
        form = StockVoidForm(request.POST)
        if form.is_valid():
            try:
                services.void(request.user, operation, form.cleaned_data['reason'],
                              withdrawal_ack=form.cleaned_data['withdrawal_ack'],
                              ack=form.cleaned_data['over_capacity_ack'], size_mix_ack=form.cleaned_data['size_mix_ack'])
            except ValidationError as error:
                operation.refresh_from_db()
                if operation.is_deleted:                    # someone else's void was the first of the two
                    return _voided_already(request, operation, _back(request, unit))
                form.add_service_error(error)
            else:
                messages.success(request, _('%(operation)s of %(date)s voided.') % {
                    'operation': operation.kind_label(), 'date': services.shown_date(operation.date)})
                return done(request, _back(request, unit))
        return dialogs.page(request, 'farm/stock_void.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/stock_void.html', {**context, 'form': StockVoidForm()})


@permission_required(VOID, raise_exception=True)
def void_round(request, pk):
    """Voids "looked, none dead" of a unit and day, with the reason (farm/stock/looked.py)."""
    row = get_object_or_404(UnitRound.objects.select_related('unit__production_department__site', 'created_by'), pk=pk)
    context = _context(row=row, row_said=looked.said(row), heading=_('Void round'), back_url=_back(request, row.unit))
    if request.method == 'POST':
        form = StockVoidForm(request.POST)
        if form.is_valid():
            try:
                looked.void(request.user, row, form.cleaned_data['reason'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('The round of %(date)s in %(unit)s is voided: nobody is recorded as having looked there.') % {
                    'date': services.shown_date(row.date), 'unit': row.unit.code})
                return done(request, context['back_url'])
        return dialogs.page(request, 'farm/round_void.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/round_void.html', {**context, 'form': StockVoidForm()})


def _voided_already(request, operation, back):
    messages.warning(request, _('%(operation)s of %(date)s was voided already by %(name)s, %(moment)s: “%(reason)s”. '
                                'Nothing more was changed.') % {
        'operation': operation.kind_label(), 'date': services.shown_date(operation.date),
        'name': recorder(operation.deleted_by),
        'moment': formats.date_format(company_clock(operation.deleted_at), 'DATETIME_FORMAT'),
        'reason': operation.void_reason})
    return done(request, back)


def overview_tiles(user, units=None, stock=None):
    """The production overview's stock figures: units with fish, fish (with the number of batches they are in), biomass
    (for people who may read the stock), at the estimate as Production units shows it, and said so (STK-5). `units` and
    `stock`: the read already made (`overview`)."""
    if not user.has_perm(VIEW):
        return []
    units = list(Tank.objects.all()) if units is None else units
    stock = read.stock_of(units) if stock is None else stock
    biomass, estimated = read.held_together(feeding_read.with_estimates(stock).values())
    url = reverse('farm:production_units')
    return [
        {'key': 'stocked', 'label': _('Stocked units'), 'count': len(stock), 'of': len(units),
         'url': f'{url}?occupancy={STOCKED}'},
        {'key': 'fish', 'label': _('Fish'), 'count': fish(sum(item.count for item in stock.values())), 'url': url,
         'batches': len({batch.pk for item in stock.values() for batch in item.batches})},     # those fish's alone
        {'key': 'biomass', 'label': _('Biomass'), 'count': tonnes(biomass), 'url': url,
         'sub': words.ESTIMATED_SINCE if estimated else None},
    ]


def overview(user):
    """The overview's stock part, from ONE read of the stock: the tiles (`overview_tiles`) and the units whose
    fish are under a medicine withdrawal today (`holds`: [(unit, [WithdrawalBlock])] in the units' order, each a link to
    its drawer), what Production units marks on the row (farm.handling.check.in_force_now, asked here once for the page). None for a person who may
    not read the stock."""
    if not user.has_perm(VIEW):
        return None
    units = list(Tank.objects.select_related('production_department__site', 'system').order_by('code'))
    stock = read.stock_of(units)
    stocked = [unit for unit in units if unit.pk in stock]
    blocks = check.in_force_now(stocked)
    return {'tiles': overview_tiles(user, units, stock),
            'holds': [{'unit': unit, 'blocks': blocks[unit.pk], 'url': page_url({}, unit=str(unit.pk))}
                      for unit in stocked if unit.pk in blocks]}
