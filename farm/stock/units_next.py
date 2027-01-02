"""Production › Production units in the new look (farm.stock.views.production_units behind `?ui=next`): the table on the
shared list page (island `list-page`, frontend/islands/ui/ListPage.tsx, words of core/listprops.py) from the rows the view
read for the classic page, worded as templates/farm/production_units.html words them (the same msgids, the same
filters: the classic page's filter buttons are the toolbar's selects with the same values), and beside it the unit's
drawer the server draws as on the classic page (templates/farm/_unit_drawer.html: every section of it, nothing dropped).

A row's code opens the unit's drawer (`?unit=`, the filters kept), its Edit the unit's form (farm:tank_edit, only with
the right to change units; the design opens the drawer for both). A water value is said with its origin and age
(owner rule A1), a warning or critical one in its status chip, a stale one as stale: never as OK."""
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, gettext_lazy

from core import listprops as L
from farm.feeding.read import FED_HIDDEN
from farm.health.rises import chip as rise_chip
from farm.templatetags.feeding import fcr, fed_on
from farm.templatetags.health import harvest_from
from farm.templatetags.stock import density, fish, grams, join_codes, kilos, percent
from farm.templatetags.water import decided, reading_figure, sample_clock, source, status_label
from farm.water.evaluate import Status

FCR_SAID = gettext_lazy(
    'bFCR is the biological feed conversion ratio: the feed given per kg of growth, dead fish credited, from stocking to the '
    'last weighing.')
# 7-G2: the stay's, the batch's under it
SURVIVAL_SAID = gettext_lazy(
    '“Survival here” is of the fish that came into this unit, since they came. Only dead fish lower it: fish taken as samples '
    'are not counted as deaths.')
# and of the column of the dead
DEAD_SAID = gettext_lazy(
    'Recorded as dead in this unit today and over the last 7 days, and their share of the fish that were in it. Fish that came '
    'later are counted from the day they came. By day, the oldest first: 0 is a day somebody looked and found none, a dash a day '
    'with nothing recorded, which does not say that none died. Culled, sampled and escaped fish are not counted.')
# a value that cannot be evaluated is never drawn as an OK one: its figure in the warning chip, as its point's status
VALUE_CHIP = {'critical': 'critical', 'warning': 'warning', 'stale': 'stale', 'unevaluated': 'warning'}
POINT_CHIP = {'critical': 'critical', 'warning': 'warning', 'unevaluated': 'warning', 'ok': 'ok', 'stale': 'stale',
              'not_measured': 'nodata'}


def point_said(water):
    """A point's status in words, as farm/_water_chip.html says it ("Warning, no recent data" when only old values are)."""
    if water.old_alert:
        return _('%(status)s, no recent data') % {'status': status_label(water.status)}
    return str(status_label(water.status))


WAS = {'critical': lambda: _('Stale, was critical'), 'warning': lambda: _('Stale, was warning')}


def was_said(reading):
    """What a stale value that was critical or a warning says beside its figure, the first of it in the row: the classic title's words (farm/
    _water_value.html: its status and what it was, the moment of its sample, how it was worked out, its provenance and
    note) but its age, which the origin line under it says already, so the line stays short in a narrow column."""
    parts = [WAS[reading.old_alert](), formats.date_format(sample_clock(reading.sample), 'DATETIME_FORMAT')]
    if reading.derived:
        parts.append(_('worked out from the sensors') if reading.sample.live else _('worked out from the sample'))
    parts += [str(each) for each in (reading.provenance, reading.note) if each]
    return [str(part) for part in parts]


def value_cell(reading, latest=True, whole=False):
    """One latest water value (farm/_water_face.html): its figure (in its status's chip when it is a warning, critical
    or stale), what was measured when it is stored converted, the unit's own older value a status keeps, and where it
    came from and how old it is. No value is "no data", never a dash. A stale value that was critical or a warning when
    it was taken (Reading.old_alert, F-244) keeps its stale chip and says in words what it was ("Stale, was critical"
    and the sample's moment; its age is the origin line's): never only "stale".

    `latest=False`: a value of a sample in the history (farm/_water_cell.html): no origin line (the row says the sample's
    source and moment), and no value is "–". `whole`: also what the classic title says besides the status a chip draws
    (Water chemistry, where a value is read for itself): that it was worked out, and by what (`provenance`, long: a closed
    disclosure under the value, `listprops.cell` `more`), why it could not be (`note`: the "?" is never left without its
    reason), and a status no chip draws in words (cannot be evaluated, no limit)."""
    if reading is None:
        return L.cell(_('no data') if latest else '–')
    figure = '?' if reading.value is None else str(reading_figure(reading))
    sub = [reading.measured or '', getattr(reading, 'last_own_said', '') if reading.last_own else '']
    more, first = None, []          # `first`: what stands in the line under the value whatever else there is to say
    if whole and not reading.old_alert:
        if reading.status in (Status.UNEVALUATED, Status.NO_LIMIT):
            first.append(str(status_label(reading.status)))
        worked = ''
        if reading.derived:
            worked = _('worked out from the sensors') if reading.sample.live else _('worked out from the sample')
        # how it was worked out or converted (`provenance`: a formula and its inputs, long) is in the row's fold-out, under the
        # words that say it was ("worked out from the sample", or what was measured)
        summary = worked or reading.measured
        if reading.provenance and summary:
            more = L.details(summary, [reading.provenance])
        else:
            sub += [str(each) for each in (worked, reading.provenance) if each]
        if reading.note:
            first.append(str(reading.note))           # why a "?" could not be worked out: always in sight
    if reading.old_alert:
        was, *when = was_said(reading)
        first.append(was)
        sub = [' · '.join(when), *sub]
    if latest:
        said = source(reading)          # how old it is stands under it; where it came from, in the fold-out
        first.append(str(said['age']))
        sub.insert(0, str(said['origin']))
    # (a value whose status another fresh value decided keeps its own tone and says that value: the monitoring cards' and
    # the drawer's one rule, farm/templatetags/water.py decided; REVIEW-FINAL-3 F3-3), its point left to the drawer and
    # the reason, which name it, so a long point name never makes the row tall (REVIEW-FINAL-4 F4-7)
    seen = decided(reading)
    alert = None
    if seen is not None:
        # (in the decided status's tone, as the classic list's line: REVIEW-FINAL-5 F5-6)
        alert = L.chip(VALUE_CHIP.get(seen.status, 'neutral'),
                       _('worst %(value)s · %(source)s') % {'value': seen.figure, 'source': seen.source})
    tone = VALUE_CHIP.get(seen.own if seen is not None else reading.status)
    said = {'sub': [*first, *sub], 'keep': len(first) or None, 'more': more, 'alert': alert}
    return L.cell(chip=L.chip(tone, figure), **said) if tone else L.cell(figure, **said)


def unit_cell(row):
    unit, stock = row['unit'], row['stock']
    department = unit.production_department
    sub = [department.name + (f', {department.site.name}' if department.site else ''), unit.name]
    chips, old = [], None
    if row['water']:
        water = row['water']
        chips.append(L.chip(POINT_CHIP.get(water.status, 'neutral'), status_label(water.status)))
        if water.old_alert:             # its values are old: a line of its own, in the status's tone
            old = L.chip(POINT_CHIP.get(water.status, 'neutral'), _('no recent data'))
    for found in (mix_chips(stock.size_mixes if stock else ()), placement_chips(row['placements'])):
        chips += found[0]
        sub += found[1]
    return L.cell(unit.code, href=row['href'], strong=True, sub=sub, keep=1, chips=chips, alert=old)


def mix_chips(mixes):
    """([chip], [sub-line]) of a unit's size mixes (farm/_size_mixes.html): a warning chip each, its lots on a line."""
    chips, sub = [], []
    for mix in mixes:
        chips.append(L.chip('warning', _('Mixed sizes: %(heavy)s and %(light)s (limit %(limit)s)') % {
            'heavy': mix.heaviest.text, 'light': mix.lightest.text, 'limit': _times(mix.limit)}))
        sub.append(f'{mix.heavy.code} · {mix.light.code}')
    return chips, sub


def placement_chips(placements):
    """([chip], [sub-line]) of a unit's placements (farm/_placements.html): an accent chip each, its title on a line."""
    chips, sub = [], []
    for chip in placements:
        chips.append(L.chip('accent', chip.label))
        if chip.title:
            sub.append(chip.title)
        if chip.notice:
            chips.append(L.chip('warning', _('Care instructions')))
            sub.append(chip.notice)
    return chips, sub


def _times(value):
    from farm.templatetags.stock import times
    return times(value)


def batch_cell(row):
    stock = row['stock']
    if stock is None:
        if row.get('sealed'):
            return L.cell(_('In confidential work — fish data not shared'), href=row['href'])
        if row['takes_fish']:
            return L.cell(_('Empty — ready to stock'), href=row['href'])
        return L.cell(_('Empty · %(status)s') % {'status': row['unit'].get_status_display()}, href=row['href'])
    sub = []
    if stock.batches:
        species = stock.batches[0].species
        sub.append(species.shown_name)
    if stock.cleaner:
        sub.append(_('Cleaner fish: %(batches)s · %(fish)s fish') % {
            'fish': fish(stock.cleaner_stock.count), 'batches': join_codes(stock.cleaner_stock.batches)})
    kept, chips = len(sub), []
    if row['withdrawal']:               # the fish are held, not the unit: beside their batch, with when each may be harvested
        chips.append(L.chip('hold', _('Withdrawal')))
        sub += [f'{block.batch.code}: {harvest_from(block)}' for block in row['withdrawal']]
    return L.cell(join_codes(stock.batches) if stock.batches else row['unit'].code, href=row['href'], sub=sub, keep=kept, chips=chips)


def fish_cell(stock):
    """How many fish stand in the unit, the figure read first; under it their weight, biomass and survival here."""
    if stock is None:
        return L.cell(fish(None))
    return L.cell(fish(stock.count), keep=1, sub=[L.named(_('Avg. weight'), grams(stock.avg_weight_g)),
                                          L.named(_('Biomass'), kilos(stock.held_kg)),   # the estimate, as density's
                                          *survival_said(stock)])


def dead_cell(row):
    """The dead of today and lately, and under a chip which limit they are over when they are raised (farm/stock/raised.py)."""
    rise = row['rise']
    return L.cell(row['dead'][0], sub=[*([str(rise.said)] if rise is not None else []), *row['dead'][1]],
                  chips=[L.chip(rise.level, rise_chip(rise))] if rise is not None else ())


def density_cell(stock):
    if stock is None:
        return L.cell('–')
    # the design's: the density, and under it the share of the unit's capacity as a gauge (the classic page's .ui-gauge:
    # the bar and the share in words, so the bar is never the only cue; over capacity also said by its chip)
    share = percent(stock.capacity)         # of the capacity, as the column's head says
    # at the estimate now where one was given, said with its age (REVIEW-06-08 M2)
    said = [stock.estimate.said] if stock.estimate is not None and stock.estimate.said else []
    return L.cell(density(stock.density), gauge=L.gauge(stock.capacity, share, 'critical' if stock.over_capacity else None),
                  chips=[L.chip('critical', _('Over'))] if stock.over_capacity else (), sub=said)


def survival_said(stock):
    """The stay's survival and the batch's since it was stocked, for a unit of one batch (7-G2), as a small line of
    templates/farm/production_units.html; in place of the stay's, why it is not shown (REVIEW-1 M5)."""
    only = stock.one_batch
    batch = _('batch %(percent)s') % {'percent': percent(only.batch_survival, 1)} \
        if only is not None and only.batch_survival is not None else ''
    return [L.named(_('Survival here'), percent(stock.survival, 1), batch),
            '' if stock.stay_seen else _('part of this stay is in confidential work')]


def fed_cell(feeding):
    """The last feeding, and under it the stay's bFCR ("bFCR: 1.05") or why there is none."""
    if not feeding:
        return L.cell('–')
    conversion = feeding.conversion
    # (what is said of the day itself stays under it, short; the bFCR waits in the fold-out, for the water beside it needs the room)
    return L.cell(fed_on(feeding.last_fed, feeding.today), keep=int(bool(feeding.last_fed_hidden or feeding.last_fed_in)), sub=[
        str(FED_HIDDEN) if feeding.last_fed_hidden else
        _('in %(unit)s') % {'unit': feeding.last_fed_in.code} if feeding.last_fed_in else '',
        L.named(_('bFCR'), fcr(conversion.biological)), '' if conversion.biological else conversion.why_no_biological])


def units_props(request, context):
    """The list page's props of Production units from the view's `context` (the classic page's)."""
    show_feeding, show_water = context['show_feeding'], context['show_water']
    params = context['params']
    # the fish, the dead, the water and the last feeding in sight on an office screen: the rest is said under them (core/listprops.py
    # named). The dead are said in words ("none recorded in 7 days"), which wrap: no column of figures
    columns = [L.column('unit', _('Unit'), wide='long'), L.column('batch', _('Batch'), wide=False),
               L.column('fish', _('Fish'), numeric=True, help=SURVIVAL_SAID), L.column('dead', _('Dead fish'), wide=False, help=DEAD_SAID),
               L.column('density', _('Density · capacity'), phone=False)]
    if show_water:
        columns += [L.column('temperature', _('Temp. (°C)'), numeric=True), L.column('oxygen', _('O₂ (mg/L)'), numeric=True)]
    if show_feeding:
        columns.append(L.column('fed', _('Last fed'), help=FCR_SAID))
    can_edit = request.user.has_perm('farm.change_tank')
    rows = []
    for row in context['rows']:
        unit, stock = row['unit'], row['stock']
        water = row['water']
        cells = {
            'unit': unit_cell(row), 'batch': batch_cell(row), 'fish': fish_cell(stock),
            'dead': dead_cell(row), 'density': density_cell(stock),
        }
        if show_feeding:
            cells['fed'] = fed_cell(row['feeding'])
        if show_water:
            readings = water.readings if water else {}
            cells['temperature'] = value_cell(readings.get('temperature_c'))
            cells['oxygen'] = value_cell(readings.get('oxygen_mg_l'))
        actions = [L.link(row['href'], _('Open %(unit)s') % {'unit': unit.code}, 'search', word=_('Show'))]
        if can_edit:
            actions.append(L.link(reverse('farm:tank_edit', args=[unit.pk]), _('Edit %(name)s') % {'name': unit.code},
                                  'pencil', word=_('Edit')))
        rise = row['rise']
        status = 'critical' if (water and water.status == 'critical') or (rise and rise.critical) else (
            'warning' if (water and water.status == 'warning') or (stock and stock.over_capacity) or rise else None)
        rows.append(L.row(unit.pk, cells, actions, status=status))
    filters = []
    if context['site_buttons']:
        filters.append(_buttons_choice('site', _('Site'), context['site_buttons'], params))
    if len(context['kind_buttons']) > 2:
        filters.append(_buttons_choice('kind', _('Kind'), context['kind_buttons'], params, first=_('All kinds')))
    filters.append(_buttons_choice('occupancy', _('Fish'), context['occupancy_buttons'], params,
                                   first=_('Stocked and empty')))
    filters.append(L.choice('status', _('Status'), context['chosen_status'],
                            [('', _('All statuses')), *context['statuses']]))
    if not context['units']:
        setup = {'href': reverse('farm:tank_list'), 'label': _('Add them in Setup › Tanks, ponds & cages.')} \
            if context['can_setup'] else None
        empty = {'title': _('No production units yet'), 'text': _('Fish are held in the tanks, ponds and cages of Setup.'),
                 'link': setup, 'add': None}
    else:
        empty = {'title': _('No units match these filters.'), 'text': None,
                 'link': {'href': context['clear_url'], 'label': _('Clear filters')}, 'add': None}
    search = _('Search unit, batch or species')
    here = request.get_full_path()
    return {
        'csrfToken': '',
        'tabs': L.tabs(_('Fish'), [(here if current else href, label, context['stocked'] if current else None, current)
                                   for href, label, current in context['tabs']]),
        'toolbar': L.bar(request, search, filters,
                         search={'name': 'q', 'value': context['query'], 'label': search, 'placeholder': search},
                         keep=[('unit', params['unit'])] if params['unit'] else []),
        **L.over(()), 'lines': [], 'foot': [], 'how': L.explained(columns),
        'table': L.table(_('Production units, scrolls sideways'), columns, rows),
        'empty': empty,
        'pager': None,
    }


def _buttons_choice(name, label, buttons, params, first=None):
    """The classic page's row of filter buttons ("All" and one per option, farm.stock.views._buttons) as a select of the
    same values: the first is "All" (or `first`, the design's "All kinds" where a bare "All" in a select would not say
    of what), each other the value its link sets."""
    from urllib.parse import parse_qs, urlsplit
    options = []
    for at, button in enumerate(buttons):
        value = parse_qs(urlsplit(button['href']).query).get(name, [''])[0]
        options.append((value, first if at == 0 and first is not None else button['label']))
    return L.choice(name, label, params[name], options)

