"""Operations › Feeding's read pages in the new look (behind `?ui=next`, core.ui.is_next): the Meal board and Records
(Feeding records, and By unit and day), drawn by the shared list page (island `list-page`, frontend/islands/ui/ListPage.tsx)
from props made here with core/listprops.py's words. Each page is read by its view in farm/feeding/views.py exactly as for
the classic page (the same rows, the same page of them, the same filters) and worded with the classic templates' msgids
(templates/farm/meal_board.html, _meal_board_table.html, feeding_list.html, _feeding_days.html), so core.pagesays holds
each new page to its old one.

Safety: a unit whose ration cannot be worked out says why where its next meal would be, never a figure; a temperature that
is not fresh is drawn stale with its warning; an estimate that ran too long says "Weigh now" / "Weigh soon" in its chip;
an estimate with days without an expected FCR says it is incomplete. Record meal and Record feeding open the feeding form
as a page (its own address), never the classic dialog."""
from django.template.defaultfilters import floatformat
from django.template.loader import render_to_string
from django.utils import formats
from django.utils.html import strip_tags
from django.utils.translation import gettext as _, ngettext

from core import listprops as L
from core.pagesays import squash
from core.people import recorder

from .. import words
from ..stock.units_next import POINT_CHIP, mix_chips, placement_chips
from ..templatetags.feeding import age, celsius, day_meals, fcr, feed_kg, feed_said, weights
from ..templatetags.stock import fish, grams, kilos, measured_said, percent, tonnes

DASH = '–'


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT')


def _pellet(feed):
    """A feed's pellet size ("3 mm"), the classic template's words and figure (floatformat "-2"); '' without one."""
    if not feed.pellet_size_mm:
        return ''
    return _('%(size)s mm') % {'size': floatformat(feed.pellet_size_mm, '-2')}


def _department(unit, joint=', '):
    department = unit.production_department
    return department.name + (f'{joint}{department.site.name}' if department.site else '')


# ---- the meal board ------------------------------------------------------------------------------
def _next_meal(line, stops=False):
    """The next meal of a line; `stops`: the unit's water says do not feed (meal_water), which stands beside the amount before all else."""
    share, basis = line['share'], line['share'].end
    if basis.cleaner_fish:
        return L.cell(str(words.CLEANER_FISH_NO_FEEDING_TABLE_OF_THEIR))
    if line['why']:
        chips = [L.chip('hold', str(words.FASTING))] if line['fasting'] else ()
        return L.cell(str(line['why']), chips=chips, sub=[str(line['feed_until'])] if line['feed_until'] else (), keep=1)
    if share.next_meal_kg is not None:
        band = basis.band
        sub = [feed_said(band.feed)] if band else []
        if line['feed_until']:            # the first day of a fast that starts inside it (the owner, 2026-12-06)
            sub = [str(line['feed_until']), *sub]
        # a meal read at a stand-in temperature: a short warning beside its figure, seen on a phone too (REVIEW-5 P5-4)
        # where the water says do not feed, that is said beside the figure, and the stand-in in words under it
        stand_in = _('stand-in temperature') if basis.stand_in_note else ''
        alert = L.chip('critical', str(words.DO_NOT_FEED)) if stops else L.chip('warning', stand_in) if stand_in else None
        sub = [*sub, *([stand_in] if stops and stand_in else [])]
        return L.cell(feed_kg(share.next_meal_kg), figure=True, sub=sub, keep=len(sub), alert=alert)
    if share.ration_kg is not None:            # nothing left of the day's ration (ShareDay.left_kg, 8-G4)
        return L.cell(str(words.RATION_GIVEN))
    return L.cell(str(words.NO_DATA))


def _today(line):
    share, basis = line['share'], line['share'].end
    if basis.cleaner_fish or line['why']:
        return L.cell(DASH)
    meals = day_meals(share)
    sub = []
    if share.ration_kg is not None:            # what is left today: the one rule (ShareDay.left_kg, 8-G4)
        sub.append(_('%(kilos)s left') % {'kilos': feed_kg(share.left_kg)})
        if share.over_kg > 0:
            sub.append(_('%(kilos)s over the ration') % {'kilos': feed_kg(share.over_kg)})
        if share.elsewhere_said:               # fed before they were moved in: nothing of it is recorded here (FED-2)
            sub.append(share.elsewhere_said)
    pips = L.pips(meals.pips, meals.words) if meals.pips else None
    return L.cell(sub[0] if sub else None, sub=sub[1:], pips=pips)


def _ration(line):
    share, basis = line['share'], line['share'].end
    if basis.cleaner_fish:
        return L.cell('–')
    if line['why']:
        return L.cell(str(words.NO_DATA))
    sfr = basis.sfr
    sub = [_('%(meals)s × %(meal)s') % {'meals': share.planned_meals, 'meal': feed_kg(share.meal_kg)},
           f"{str(words.SFR)} {percent(sfr.value, 2)}"]
    if line['feed_until']:                # the day's ration is the share of the day before the fast's start
        sub.insert(1, str(line['feed_until']))
    if basis.sfr_columns:
        low, high = basis.sfr_columns
        sub.append(_('%(low)s at %(low_t)s, %(high)s at %(high_t)s') % {
            'low': percent(low.sfr_pct, 2), 'low_t': celsius(low.temperature_c),
            'high': percent(high.sfr_pct, 2), 'high_t': celsius(high.temperature_c)})
    return L.cell(feed_kg(share.ration_kg), sub=sub)       # its temperature and source: the Protocol column


def _batch(line):
    """The fish of a line: how many, their biomass and their weight (estimated, and as last measured), and "Weigh now"."""
    share = line['share']
    said = measured_said(share)                 # 7-G3: a stocking's mean weight is said with its day, "as stocked"
    chips = [L.chip('neutral', str(words.CLEANER_FISH))] if line['cleaner'] else []
    days, why = line['estimate_days'], ''            # what to do, in the chip; why, in the row's fold-out
    if line['drift'] == 'now':
        chips.append(L.chip('critical', _('Weigh now')))
        why = _('Weigh now: the estimate is not reliable') if days is None else ngettext(
            'Weigh now: the estimate is %(days)s day old', 'Weigh now: the estimate is %(days)s days old', days) % {'days': days}
    elif line['drift'] == 'soon':
        chips.append(L.chip('warning', _('Weigh soon')))
        why = '' if days is None else ngettext('Weigh soon: %(days)s day since the last measured weight',
                                              'Weigh soon: %(days)s days since the last measured weight', days) % {'days': days}
    if share.blind_days:
        chips.append(L.chip('warning', share.blind_said))
    if share.outside_days:                      # fed outside the table, counted at its nearest column (8-G1)
        chips.append(L.chip('warning', share.estimate_outside_said))
    return L.cell(line['batch'].code, sub=[_('%(fish)s fish · %(biomass)s est.') % {
        'fish': fish(share.fish), 'biomass': kilos(share.biomass_kg)},
        why, L.named(str(words.AVG_WEIGHT), grams(share.end_g)), said], keep=1, chips=chips)


def _water(row):
    """The unit's water status (meal_water), its temperature and what is not as it should be."""
    temperature, water = row['temperature'], row['meal_water']
    status = [L.chip(POINT_CHIP.get(water.status, 'neutral'), water.water.said)] if water.reads else []
    notes = water.notes
    if not temperature:
        return L.cell(str(words.NO_DATA), chips=status, sub=notes)
    if temperature.via == 'unit':
        where = _('unit, %(age)s ago') % {'age': age(temperature.age)}
    else:
        where = _('loop %(system)s, %(age)s ago') % {'system': temperature.point.code, 'age': age(temperature.age)}
    if temperature.fresh:
        return L.cell(celsius(temperature.value_c), sub=[where, *notes], chips=status)
    # never drawn as fresh: the stale chip on the figure, and its warning ("Based on the temperature from …")
    return L.cell(chip=L.chip('stale', celsius(temperature.value_c)), sub=[where, str(words.STALE), temperature.warning, *notes],
                  chips=status)


def _protocol(line, unit):
    basis = line['share'].end
    if basis.protocol:
        if basis.scope == 'batch_in_unit':
            via = _('via %(batch)s in %(unit)s') % {'batch': line['batch'].code, 'unit': unit.code}
        elif basis.scope == 'unit':
            via = _('via unit %(unit)s') % {'unit': unit.code}
        else:
            via = _('via batch %(batch)s') % {'batch': line['batch'].code}
        sub = [via]
        if basis.band:
            feed = basis.band.feed
            sub.append(' · '.join(part for part in (str(weights(basis.band)), feed.code, _pellet(feed),
                                                    _('FCR %(fcr)s') % {'fcr': fcr(basis.fcr)}) if part))
        # the temperature the ration is read at and its source; a stand-in as a warning (REVIEW-4 P4-1)
        if not line['why']:
            sub.append(str(basis.temperature_said))
        # a stand-in: a warning under the next meal (`_next_meal`), the whole of it here
        if basis.stand_in_note:
            sub.append(str(basis.stand_in_note))
        return L.cell(basis.protocol.name, sub=sub)
    if basis.cleaner_fish:
        return L.cell('–')
    return L.cell(str(words.NO_DATA))


def meal_board_props(request, context):
    """The Meal board's props from the view's `context` (the classic page's): a row per batch line of each unit with fish;
    the unit's own cells (its code with what it was fed today, the water, Record meal) on its first line."""
    params, choices = context['params'], context['choices']
    columns = [L.column('unit', str(words.UNIT)), L.column('next', str(words.NEXT_MEAL), help=words.NEXT_MEAL_HELP),
               L.column('today', str(words.TODAY), help=words.LEFT_TODAY_HELP),
               L.column('ration', str(words.RATION), numeric=True, folded=True, help=words.RATION_HELP),
               L.column('batch', str(words.BATCH), wide='long', help=words.ESTIMATE_HELP), L.column('water', str(words.WATER), wide=False),
               L.column('protocol', str(words.PROTOCOL), folded=True, help=words.RATION_TEMPERATURE_HELP)]
    rows = []
    for row in context['rows']:
        unit, day = row['unit'], row['day']
        actions = []
        if row['record_url']:
            actions.append(L.link(row['record_url'], str(words.RECORD_MEAL), 'utensils', labelled=True))
        if row['water_url']:
            actions.append(L.link(row['water_url'], str(words.RECORD_WATER_SAMPLE), 'droplet'))
        chips, sub = mix_chips(row['mixes'])
        chips_more, sub_more = placement_chips(row['placements'])
        # when its fish were last fed: with the unit's place, in the row's fold-out (a stand-in temperature stands under the next
        # meal it was read for, on a phone's card too: REVIEW-5 P5-4)
        fed = L.named(str(words.FED_TODAY), feed_kg(day.fed_kg) if day else feed_kg(0),
                      ngettext('%(meals)s meal', '%(meals)s meals', day.meals_done) % {'meals': day.meals_done}
                      if day and day.feedings else '')
        # water that says do not feed comes before everything else of the unit, in its first column for the same reason
        stops = row['meal_water'].stops
        unit_cell = L.cell(unit.code, strong=True, chips=chips + chips_more,
                           sub=[_department(unit), *sub, *sub_more, fed, row['last_fed']],
                           alert=L.chip('critical', ' '.join(stops)) if stops else None)
        for at, line in enumerate(row['lines']):
            first = at == 0
            status = 'critical' if line['drift'] == 'now' or first and stops else (
                'warning' if line['drift'] == 'soon' or line['share'].blind_days
                or (first and row['temperature'] and not row['temperature'].fresh) else None)
            rows.append(L.row(f"{unit.pk}-{line['batch'].pk}", {
                'unit': unit_cell if first else L.cell(None),
                'next': _next_meal(line, bool(stops)), 'today': _today(line),
                'ration': _ration(line), 'batch': _batch(line),
                'water': _water(row) if first else L.cell(None),
                'protocol': _protocol(line, unit),
            }, actions if first else (), status=status))
    filters = []
    if len(choices['site']) > 1:
        filters.append(L.choice('site', str(words.SITE), params['site'],
                                [('', str(words.ALL_SITES)), *((site.pk, site.name) for site in choices['site'])]))
    filters.append(L.choice('department', str(words.PRODUCTION_DEPARTMENT), params['department'],
                            [('', str(words.ALL_PRODUCTION_DEPARTMENTS)),
                             *((item.pk, item.name) for item in choices['department'])]))
    if choices['system']:
        filters.append(L.choice('system', str(words.SYSTEM), params['system'],
                                [('', str(words.ALL_SYSTEMS)), *((item.pk, item.name) for item in choices['system'])]))
    count = len(context['rows'])
    if context['filtered']:
        empty = {'title': str(words.NO_UNIT_WITH_FISH_MATCHES_THESE_FILTERS), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': str(words.NO_UNIT_HOLDS_FISH), 'text': str(words.THE_BOARD_LISTS_THE_UNITS_WITH_FISH),
                 'link': None, 'add': None}
    # what the program does not watch is said in sight (docs/design/system/README.md), once and without alarm
    lines = [' · '.join([ngettext('%(count)s unit', '%(count)s units', count) % {'count': count},
                         str(words.OVER_AND_UNDERFEEDING_ARE_NOT_FLAGGED_YET)])] if count else ()
    return L.page_props(request, label=context['title'], columns=columns, rows=rows, filters=filters,
                        how=L.hows(words.MEAL_BOARD_HOW), lines=lines, empty=empty, table_label=str(words.MEAL_BOARD_SCROLLS_SIDEWAYS),
                        add=(context['round_url'], _('Feeding round')) if context.get('round_url') else None)


# ---- Records ---------------------------------------------------------------------------------------
def _views(context):
    return L.tabs(str(words.RECORDS), [(item['url'], item['label'], None, item['current']) for item in context['views']])


def _unit_choices(units):
    return [(unit.pk, f'{unit.code} · {unit.name}') for unit in units]


def _batch_choices(batches):
    return [(batch.pk, batch.code + (f' · {batch.called}' if batch.called else '')) for batch in batches]


def _record_link(context):
    return (context['record_url'], str(words.RECORD_FEEDING)) if context.get('record_url') else None


def records_props(request, context):
    """Feeding records: every feeding, newest first, voided ones struck through with who voided them and why."""
    params, choices = context['params'], context['choices']
    columns = [L.column('date', str(words.DATE)), L.column('unit', str(words.UNIT)), L.column('batches', str(words.BATCHES_FED)),
               L.column('feed', str(words.FEED)), L.column('given', str(words.FEED_GIVEN), numeric=True),
               L.column('meals', str(words.MEALS), numeric=True), L.column('feeder', str(words.FEEDER)),
               L.column('by', str(words.RECORDED_BY)), L.column('notes', str(words.NOTES), folded=True)]
    from core.templatetags.dates import site_clock
    rows = []
    for row in context['rows']:
        record = row['record']
        unit = record.unit
        site = unit.production_department.site
        notes = []
        if record.high_rate_ack:
            notes.append(str(words.ABOVE_THE_USUAL_FEED_RATE_ACCEPTED))
        if record.water_ack:
            notes.append(str(words.FED_ALTHOUGH_THE_WATER_SAID_DO_NOT_FEED))
        if record.is_deleted:
            notes.append(_('voided by %(name)s: %(reason)s') % {
                'reason': record.void_reason, 'name': recorder(record.deleted_by)})
        feed = record.feed
        actions = [L.link(row['void_url'], str(words.VOID), 'x', danger=True, labelled=True)] if row['void_url'] else []
        if row.get('again_url'):
            actions.append(L.link(row['again_url'], _('Enter again'), 'repeat', labelled=True))
        rows.append(L.row(record.pk, {
            'date': L.cell(_day(record.date), sub=[formats.time_format(record.time, 'TIME_FORMAT') if record.time else ''],
                           chips=[L.chip('neutral', str(words.VOIDED))] if record.is_deleted else ()),
            'unit': L.cell(unit.code, strong=True, sub=[_department(unit, ' · ')]),
            'batches': L.cell(' + '.join(batch.code for batch in row['batches']) or DASH,
                              sub=[str(words.CLEANER_FISH) if record.target == 'cleaner_fish' else ''],
                              alert=L.chip('warning', str(words.FED_OUTSIDE_THE_TABLE)) if row['outside'] else None),
            'feed': L.cell(feed.name, sub=[feed.code + (f' · {_pellet(feed)}' if feed.pellet_size_mm else '')]),
            'given': L.cell(feed_kg(record.amount_kg)),
            'meals': L.cell(record.meals or DASH),
            'feeder': L.cell(record.feeder.name if record.feeder else DASH),
            'by': L.cell(recorder(record.created_by),
                         sub=[formats.date_format(site_clock(record.created_at, site), 'DATETIME_FORMAT')]),
            'notes': L.cell(record.notes or None, sub=notes, cut=True),
        }, actions, voided=record.is_deleted))
    filters = [
        L.choice('site', str(words.SITE), params['site'], [('', str(words.ALL_SITES)), *((s.pk, s.name) for s in choices['site'])]),
        L.choice('unit', str(words.UNIT), params['unit'], [('', str(words.ALL_UNITS)), *_unit_choices(choices['unit'])]),
        L.choice('batch', str(words.BATCH), params['batch'], [('', str(words.ALL_BATCHES)), *_batch_choices(choices['batch'])]),
        L.choice('feed', str(words.FEED), params['feed'], [('', str(words.ALL_FEEDS)), *((f.pk, str(f)) for f in choices['feed'])]),
        L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to']),
        L.check('voided', str(words.SHOW_VOIDED), params['voided']),
    ]
    if context['filtered']:
        empty = {'title': str(words.NO_FEEDING_MATCHES_THESE_FILTERS), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': str(words.NO_FEEDING_RECORDED_YET), 'text': str(words.FEED_GIVEN_TO_A_UNIT_IS_RECORDED),
                 'link': None, 'add': None}
    files = context['files']
    foot = [L.foot(context['file_holds'], (files['csv'], _('Download the feedings (CSV)')),
                   (files['excel'], str(words.FOR_EXCEL)))] if rows else ()
    return L.page_props(request, label=context['title'], tabs=_views(context), columns=columns, rows=rows, foot=foot,
                        filters=filters, add=_record_link(context), sorting=context['sorting'],
                        count=(context['page'].paginator.count, context['there_are'],
                               f"{context['count_line']} · {tonnes(context['kilos'])}"),
                        empty=empty, page=context['page'], pager_query=context['pager_query'])


def _correction(item):
    """A weighing against the estimate it replaced, in the classic partial's words (farm/_correction.html, rendered)."""
    return squash(strip_tags(render_to_string('farm/_correction.html', {
        'correction': item['correction'], 'batch': item['batch']})))


def _shares(row):
    lines = []
    for item in row['shares']:
        share, basis = item['share'], item['share'].end
        head = f"{item['batch'].code} · " + _('%(fish)s fish at %(weight)s est.') % {
            'weight': grams(share.end_g), 'fish': fish(share.fish)}
        if basis.cleaner_fish:
            said = str(words.CLEANER_FISH_NO_FEEDING_TABLE_OF_THEIR)
        elif item['why']:
            said = str(item['why'])
        else:
            said = ngettext('%(protocol)s: %(sfr)s %(said)s, %(meals)s meal',
                            '%(protocol)s: %(sfr)s %(said)s, %(meals)s meals', share.planned_meals) % {
                'protocol': basis.protocol.name, 'sfr': percent(basis.sfr.value, 2),
                'said': basis.temperature_said, 'meals': share.planned_meals}
            if share.over_kg > 0:
                said += ' · ' + _('%(kilos)s over the ration') % {'kilos': feed_kg(share.over_kg)}
        lines += [head, said]
        if share.elsewhere_said:
            lines.append(share.elsewhere_said)               # eaten that day in the unit they came from (FED-2)
        if share.outside_kg:
            lines.append(share.outside_said)                 # fed outside the table, counted at its nearest column (8-G1)
        if item['fast']:
            lines.append(str(item['fast']))                  # the fast's first day, fed until its start (review 3, L2)
        if basis.stand_in_note and not item['why']:
            lines.append(str(basis.stand_in_note))           # a ration read at a stand-in, said (REVIEW-4 P4-1)
    return lines


def days_props(request, context):
    """Records by unit and day: per unit and day the calculated ration, the feed given and the deviation, each batch's
    estimated weight and the basis of its ration or why there is none; a weighing's correction on a row of its own."""
    params, choices = context['params'], context['choices']
    columns = [L.column('date', str(words.DATE)), L.column('unit', str(words.UNIT)), L.column('batches', str(words.BATCHES)),
               L.column('calculated', str(words.CALCULATED), numeric=True, help=words.CALCULATED_HELP),
               L.column('given', str(words.GIVEN), numeric=True),
               L.column('deviation', str(words.DEVIATION), numeric=True, help=words.DEVIATION_HELP)]
    rows = []
    for row in context['day_rows']:
        unit, unit_day = row['unit'], row['unit_day']
        lines = _shares(row)
        calculated = unit_day.calculated_kg if unit_day else None
        deviation = unit_day.deviation_kg if unit_day else None
        warn = any(item['why'] and not item['share'].end.cleaner_fish for item in row['shares'])
        # a ration read at a stand-in temperature: the row is a warning, its note in the warning's tone (REVIEW-5 P5-6)
        stand_in = next((item['share'].end.stand_in_note for item in row['shares']
                         if item['share'].end.stand_in_note and not item['why']), '')
        warn = warn or bool(stand_in)
        rows.append(L.row(f'{unit.pk}-{row["day"].isoformat()}', {
            'date': L.cell(_day(row['day'])),
            'unit': L.cell(unit.code, strong=True, sub=[_department(unit, ' · ')],
                           chips=[L.chip('neutral', str(words.DELETED))] if unit.is_deleted else ()),
            'batches': L.cell(lines[0], sub=[line for line in lines[1:] if line != stand_in],
                              alert=L.chip('warning', stand_in) if stand_in else None)
            if lines else L.cell(str(words.NO_FISH_AT_THE_END_OF_THE)),
            'calculated': L.cell(feed_kg(calculated) if calculated is not None else DASH),
            'given': L.cell(feed_kg(row['given_kg']), sub=[_('and %(kilos)s to the cleaner fish') % {
                'kilos': feed_kg(row['cleaner_kg'])} if row['cleaner_kg'] else '']),
            'deviation': L.cell(feed_kg(deviation), strong=True, sub=[percent(unit_day.deviation_pct, 1)
                                                                      if unit_day.deviation_pct is not None else ''])
            if deviation is not None else L.cell(DASH),
        }, status='warning' if warn else None))
        for at, item in enumerate(row['corrections']):
            rows.append(L.row(f'{unit.pk}-{row["day"].isoformat()}-c{at}', {
                'date': L.cell(None), 'unit': L.cell(None), 'batches': L.cell(_correction(item))}))
    filters = []
    if len(choices['site']) > 1:
        filters.append(L.choice('site', str(words.SITE), params['site'],
                                [('', str(words.ALL_SITES)), *((s.pk, s.name) for s in choices['site'])]))
    filters += [L.choice('unit', str(words.UNIT), params['unit'], [('', str(words.ALL_UNITS)), *_unit_choices(choices['unit'])]),
                L.choice('batch', str(words.BATCH), params['batch'], [('', str(words.ALL_BATCHES)), *_batch_choices(choices['batch'])]),
                L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to'])]
    notices = []
    if context['clipped']:
        notices.append(L.notice('clipped', 'warning', ngettext(
            'A page shows at most %(days)s day: the first day was moved.',
            'A page shows at most %(days)s days: the first day was moved.', context['span']) % {'days': context['span']}))
    said = _('Given %(given)s') % {'given': feed_kg(context['given_kg'])}
    if context['calculated_kg'] is not None:
        said += ' · ' + _('calculated %(calculated)s') % {'calculated': feed_kg(context['calculated_kg'])}
    if context['cleaner_kg']:
        said += ' · ' + _('to the cleaner fish %(kilos)s') % {'kilos': feed_kg(context['cleaner_kg'])}
    if context['filtered']:
        empty = {'title': str(words.NO_UNIT_HELD_FISH_ON_THESE_DAYS_2), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = str(words.NO_UNIT_HELD_FISH_ON_THESE_DAYS)
    return L.page_props(request, label=context['title'], tabs=_views(context), columns=columns, rows=rows,
                        filters=filters, keep=[('view', 'days')], add=_record_link(context), notices=notices,
                        how=L.hows(words.DAYS_HOW), lines=[said], empty=empty, page=context['page'], pager_query=context['pager_query'])



def choose_props(request, context):
    """Record feeding from Records (farm/feeding_choose.html): the units with fish, and those whose fish left on a day that
    may still be dated, each opening its feeding form as a page; a unit's fish in the classic partial's words
    (farm/_feeding_choice.html)."""
    rows = []
    for item in context['units']:
        unit = item['unit']
        department = unit.production_department
        said = squash(strip_tags(render_to_string('farm/_feeding_choice.html', {'item': item}, request=request)))
        rows.append(L.row(unit.pk, {
            # the classic link's line: the code, the unit's name, its department and site
            'unit': L.cell(' · '.join(part for part in (unit.code, unit.name, department.name,
                                                        department.site.name if department.site else '') if part),
                           href=item['url'], strong=True),
            'fish': L.cell(said or None)}))
    return L.page_props(request, label=context['heading'], columns=[L.column('unit', str(words.UNIT)),
                                                                     L.column('fish', str(words.FISH))],
                        rows=rows, lines=[words.CHOOSE_THE_UNIT_THAT_WAS_FED],
                        empty={'title': str(words.NO_UNIT_HOLDS_FISH_A_FEEDING_NEEDS), 'text': None,
                               'link': {'href': context['back_url'], 'label': _('Cancel')}, 'add': None})
