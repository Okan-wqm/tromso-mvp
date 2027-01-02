"""The new look's lists (core/listprops.py, island `list-page`) of Operations › Harvest's two tabs, Harvest plan and
Production plans (farm/resources/harvest_plan.py: `list_rows`, `list_filters`), worded as their classic templates word
them (templates/farm/plan_item_list.html, production_plan_list.html: the same msgids) from the rows the one list view
(core.crud.ListView) read for the classic page: each plan's derived status, planned against actual, the fast it asks of its
unit, and a medicine withdrawal on its day said in the server's own words (farm.handling.withdrawal via `harvest_from`),
never left out. The strip of the Harvest group's pages stays the server's (farm/_harvest_tabs.html above the island)."""
from django.template.defaultfilters import floatformat
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import listprops as L

from .. import words
from ..feeding.ration import SPECIES_OPTIMUM
from ..feeding.read import FED_HIDDEN
from ..models.harvest import PlanKind, PlanStatus
from ..templatetags.feeding import fed_on
from ..templatetags.health import harvest_from
from ..templatetags.stock import fish, grams, kilos, weighed_said

DASH = '–'
STATUS_CHIP = {PlanStatus.PLANNED: 'accent', PlanStatus.OVERDUE: 'warning', PlanStatus.DONE: 'ok',
               PlanStatus.CANCELLED: 'neutral'}


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT') if day else DASH


def _place(unit):
    department = unit.production_department
    return department.name + (f' · {department.site.name}' if department.site else '')


def _unit(unit):
    return L.cell(unit.code, strong=True, sub=[_place(unit)])


def plan_filters(view, context):
    chosen = context['chosen']
    return [
        L.choice('kind', str(words.PLAN), chosen['kind'], [('', str(words.HARVESTS_AND_TRANSPORTS)), *context['kinds']]),
        L.choice('status', str(words.STATUS), chosen['status'], [('', str(words.ALL_STATUSES)), *context['statuses']]),
        L.choice('site', str(words.SITE), chosen['site'], [('', str(words.ALL_SITES)), *((s.pk, s.name) for s in context['sites'])]),
        L.choice('unit', str(words.UNIT), chosen['unit'],
                 [('', str(words.ALL_UNITS)), *((u.pk, f'{u.code} · {u.name}') for u in context['units'])]),
        L.day('from', str(words.FROM), chosen['from']), L.day('to', str(words.TO), chosen['to']),
    ]


def _before(row):
    """What a plan asks before its handling: the fast, a medicine withdrawal on its day (or that it was not checked),
    the earliest suitable day when it decides, more planned that day than the slaughter facility takes, the plan's notes."""
    item, text, held, lines, chips, worry = row['item'], None, [], [], [], None
    if row['fast']:
        text = str(row['fast'].brief())
        if (why := str(row['fast'].why())) != str(row['fast'].first()):
            lines.append(why)
    if row['withdrawal']:
        chips.append(L.chip('hold', _('Withdrawal')))
        worry = 'critical'
    for block in row['withdrawal'] or ():
        # the plan's own batch stands in the row; another of the unit is named
        held.append(harvest_from(block) if block.batch.pk == item.batch_id else
                    _('%(batch)s: medicine withdrawal, %(end)s') % {'batch': block.batch.code, 'end': harvest_from(block)})
    if row['withdrawal'] is None and row['status'] not in (PlanStatus.DONE, PlanStatus.CANCELLED):
        chips.append(L.chip('warning', str(words.MEDICINE_WITHDRAWAL_NOT_CHECKED)))
        worry = worry or 'warning'
    earliest = row['earliest']
    if earliest is not None and (said := earliest.text()):
        lines.append(str(said))
        if earliest.holds(item.date):
            worry = worry or 'warning'
    load, over = row['load'], None
    if load is not None and load.text():
        if load.over:
            over, worry = L.chip('warning', load.text()), worry or 'warning'
        else:
            lines.append(load.text())
    if item.notes:
        lines.append(item.notes)
    return L.cell(text, sub=held + lines, keep=len(held), chips=chips, alert=over), worry


def plan_items(view, objects, context):
    """Harvest plan: the planned harvests and transports with their status, planned against actual and what each asks
    before its handling; Record harvest / Record transfer opens the stock's form started from the plan."""
    request, resource = view.request, view.resource
    rows = []
    for row in objects:
        item = row['item']
        before, worry = _before(row)
        if row['status'] == PlanStatus.OVERDUE:
            worry = worry or 'warning'
        actions = []
        if row['record_url']:
            actions.append(L.link(row['record_url'], str(words.RECORD_HARVEST) if item.kind == PlanKind.HARVEST
                                  else str(words.RECORD_TRANSFER), 'package-check' if item.kind == PlanKind.HARVEST
                                  else 'truck', labelled=True))
        if context.get('can_change') and resource.allowed(request, item, 'change'):
            actions.append(L.link(view.url('edit', item.pk), str(words.EDIT_OR_CANCEL), 'pencil'))
        if context.get('can_delete') and resource.allowed(request, item, 'delete'):
            actions.append(L.link(view.url('delete', item.pk), str(words.DELETE), 'trash', danger=True))
        target = item.facility.name if item.facility else (item.destination_unit.code if item.destination_unit else DASH)
        carrier = ' · '.join(part for part in ((item.transport.name if item.transport else ''), item.vessel) if part)
        rows.append(L.row(item.pk, {
            'date': L.cell(_day(item.date), chips=[L.chip(STATUS_CHIP.get(row['status'], 'neutral'), row['status'].label)], sub=[
                formats.time_format(item.time, 'TIME_FORMAT') if item.time else '',
                _('slaughter %(day)s') % {'day': _day(item.slaughter_on)} if item.slaughter_on else '',
                item.cancelled_reason or '']),
            'plan': L.title(view, context, item, item.get_kind_display(), sub=[L.named(str(words.GOES_TO), target, carrier)]),
            'unit': L.cell(item.unit.code, strong=True, keep=1, sub=[f'{item.batch.code} · {item.batch.species.shown_name}', _place(item.unit)]),
            'planned': L.cell(_('%(fish)s fish') % {'fish': fish(item.planned_count)} if item.planned_count else DASH,
                              sub=[kilos(item.planned_kg) if item.planned_kg else '', L.named(str(words.ACTUAL), *(
                                  (_('%(fish)s fish') % {'fish': fish(row['actual_count'])}, kilos(row['actual_kg']))
                                  if row.get('actual_count') is not None else ()))]),
            'before': before,
        }, actions, status=None if row['status'] in (PlanStatus.DONE, PlanStatus.CANCELLED) else worry,
            voided=row['status'] == PlanStatus.CANCELLED))
    return {
        'columns': [L.column('date', str(words.DATE)), L.column('plan', str(words.PLAN)), L.column('unit', str(words.UNIT)),
                    L.column('planned', str(words.PLANNED), numeric=True), L.column('before', str(words.BEFORE_HANDLING))],
        'others': [L.link(context['plan_transport_url'], str(words.PLAN_TRANSPORT), 'truck')] if context.get('can_add') else [],
        'notices': [L.notice('how', 'neutral', str(words.A_PLAN_IS_DONE_WHEN_THE_HARVEST))],
        'rows': rows,
    }


def production_filters(view, context):
    """By site (when there is more than one), by unit and by batch: each a choice of what is in stock now."""
    sites = [L.choice('site', str(words.SITE), context['chosen_site'],
                      [('', str(words.ALL_SITES)), *((site.pk, site.name) for site in context['sites'])])]
    return [*(sites if len(context['sites']) > 1 else []),
            L.choice('unit', str(words.UNIT), context['chosen_unit'],
                     [('', str(words.ALL_UNITS)), *((unit.pk, unit.code) for unit in context['units'])]),
            L.choice('batch', str(words.BATCH), context['chosen_batch'],
                     [('', str(words.ALL_BATCHES)), *((batch.pk, batch.code) for batch in context['batches'])])]


def _expected(row):
    return L.named(str(words.EXPECTED_HARVEST), _day(row['expected']))


def _forecast(row):
    forecast = row.get('forecast')
    if not forecast:
        return L.cell(DASH, sub=[_expected(row)])
    said = row['forecast_said']
    # a plan read at a stand-in temperature: a warning line of its own, in its tone (REVIEW-6 L-1)
    # in the row what to doubt it for, in a few words; the whole of each in its fold-out
    doubts = [_('stand-in temperature') if forecast.stand_in_note else '', _('old temperature') if forecast.stale else '',
              ngettext('%(count)s plan not counted', '%(count)s plans not counted', len(forecast.not_counted))
              % {'count': len(forecast.not_counted)} if forecast.not_counted else '']
    doubts = ' · '.join(doubt for doubt in doubts if doubt)
    return L.cell(grams(forecast.now_g), sub=[*said['lines'], _expected(row)],
                  chips=[L.chip('ok', str(words.TARGET_REACHED))] if said['reached_already'] else (),
                  alert=L.chip('warning', doubts) if doubts else None)


def forecast_said(forecast, outside=''):
    """What a row says under its estimate now, once for both looks (the classic template draws the same lines): the day
    the target is reached and at what temperature (a temperature profile's, or the measured one held), then the feed to it and the economic
    FCR of those days; why it is not reached (`warn`); or that the fish are there already (`reached_already`).
    `outside`: its days fed outside the table as said to the reader (forecast.outside_words, the page's one question)."""
    from ..templatetags.feeding import fcr, feed_kg
    said = {'lines': [], 'reached_already': False, 'warn': False}
    if forecast.reached and (not forecast.planned or forecast.at_target_already):
        said['reached_already'] = True             # there already (still fed today: the plan has today, nothing more)
    elif not forecast.reached:
        said['lines'], said['warn'] = ([str(forecast.why)] if forecast.why else []), True
    else:
        if forecast.profiles and forecast.held is None and forecast.stand_in is None:
            reached = _('target on %(date)s, on the temperature profile %(profile)s') % {
                'date': _day(forecast.day), 'profile': ', '.join(profile.name for profile in forecast.profiles)}
        elif forecast.held is None and forecast.stand_in is not None:
            reached = (_('target on %(date)s, at %(temperature)s °C, the species’ optimum temperature')
                       if forecast.stand_in.kind == SPECIES_OPTIMUM else
                       _('target on %(date)s, at %(temperature)s °C, the default temperature for rations')) % {
                'date': _day(forecast.day), 'temperature': floatformat(forecast.stand_in.value_c, '1')}
        elif forecast.today_at is not None:             # it ends today: no later day, so nothing is held (HRP-8)
            reached = _('target on %(date)s, at today’s measured %(temperature)s °C') % {
                'date': _day(forecast.day), 'temperature': floatformat(forecast.today_at.value_c, '1')}
        else:
            reached = _('target on %(date)s, at %(temperature)s °C held') % {
                'date': _day(forecast.day), 'temperature': floatformat(forecast.temperature_c, '1')}
        said['lines'] = [reached, _('%(feed)s of feed to the target · FCR on feed given %(fcr)s · economic FCR '
                                    '%(efcr)s') % {
            'feed': feed_kg(forecast.curve.feed_kg), 'fcr': fcr(forecast.curve.fcr_on_feed_given),
            'efcr': fcr(forecast.curve.economic_fcr)}]
        if forecast.stale:
            said['lines'].append(str(forecast.stale))       # a temperature held that is not fresh is said, never silent
    if forecast.stand_in_note:                              # a plan read at a stand-in temperature (REVIEW-5 P5-2)
        said['lines'].append(str(forecast.stand_in_note))
        said['warn'] = True
    said['lines'] += forecast.departures_said                # fish planned to leave, and plans not counted (11-G6)
    said['warn'] = said['warn'] or bool(forecast.not_counted)
    if outside:                                             # its estimate counted feed outside the table (8-G1)
        said['lines'].append(outside)
        said['warn'] = True
    return said


def _withdrawal(row):
    """The fish's withdrawal today, in the server's words: Not checked, the blocks (each with its end), or None: the chip and the lines
    that stand beside the fish (every end: one of two told alone would let fish go too early), and the whole of it for the fold-out."""
    said = row['earliest'].text() if row['earliest'] is not None else ''
    earliest = [str(said)] if said else []
    if row['withdrawal'] is None:
        return [L.chip('warning', str(words.MEDICINE_WITHDRAWAL_NOT_CHECKED))], [], L.cell(str(words.NOT_CHECKED), sub=earliest)
    if row['withdrawal']:
        # the row's own batch is named in it already
        said = [harvest_from(block) if row['share'] is not None and block.batch.pk == row['share'].batch.pk
                else f'{block.batch.code}: {harvest_from(block)}' for block in row['withdrawal']]
        return [L.chip('hold', _('Withdrawal'))], said, L.cell(said[0], sub=said[1:] + earliest)
    return [], [], L.cell(str(words.NONE), sub=earliest)


def production_plans(view, objects, context):
    """Production plans: every batch in stock in each unit it is in, its book average, its target weight (or Set target),
    the estimate now and the day the target is reached, its expected harvest, its last feeding and its withdrawal; Plan
    harvest starts a planned harvest; the plans of batches no longer in stock follow."""
    can_change, can_add, can_delete = context.get('can_change'), context.get('can_add'), context.get('can_delete')
    rows = []
    for row in objects:
        plan, share = row['plan'], row['share']
        target = None
        if plan is not None:
            target = L.cell(grams(plan.target_weight_g),
                            href=reverse(f"farm:productionplan_{'edit' if can_change else 'detail'}", args=[plan.pk]))
        delete = [L.link(reverse('farm:productionplan_delete', args=[plan.pk]), str(words.DELETE), 'trash', danger=True)] \
            if plan is not None and can_delete else []
        if share is None:
            rows.append(L.row(f'gone-{plan.pk}', {
                'unit': L.cell(DASH), 'batch': L.cell(plan.batch.code, sub=[
                    plan.batch.species.shown_name, str(words.NO_LONGER_IN_STOCK)]), 'target': target}, delete))
            continue
        batch = share.batch
        if target is None:
            target = L.cell(str(words.SET_TARGET), href=f"{reverse('farm:productionplan_create')}?batch={batch.pk}") \
                if can_add else L.cell(DASH)
        held, ends, withdrawal = _withdrawal(row)
        weighed = weighed_said(share)            # 7-G3: a stocking's mean weight is said with its day, "as stocked"
        actions = [L.link(row['growth_url'], str(words.GROWTH_PLAN), 'chart-line', labelled=True)]
        if row['plan_harvest_url']:
            actions.append(L.link(row['plan_harvest_url'], str(words.PLAN_HARVEST), 'calendar', labelled=True))
        rows.append(L.row(f"{row['unit'].pk}-{batch.pk}", {
            'unit': _unit(row['unit']),
            'batch': L.cell(batch.code, href=row['batch_plan_url'], chips=held, keep=len(ends) or 2, sub=[
                *ends, batch.species.shown_name, _('%(fish)s fish') % {'fish': fish(share.count)},
                L.named(str(words.AVG_WEIGHT), grams(share.avg_weight_g)), weighed]),
            'target': target,
            'forecast': _forecast(row),
            'fed': L.cell(fed_on(row['last_fed'], row['today']), sub=[str(FED_HIDDEN) if row['last_fed_hidden'] else '']),
            'withdrawal': withdrawal,
        }, actions + delete, status='critical' if row['withdrawal'] else None))
    return {
        'columns': [L.column('unit', str(words.UNIT)), L.column('batch', str(words.BATCH)),
                    L.column('target', str(words.TARGET_WEIGHT), numeric=True),
                    L.column('forecast', str(words.ESTIMATED_NOW_TARGET_REACHED)),
                    L.column('fed', str(words.LAST_FED)),
                    L.column('withdrawal', str(words.MEDICINE_WITHDRAWAL), folded=True)],
        'notices': [L.notice('how', 'neutral', str(words.THE_TARGET_WEIGHT_EACH_BATCH_IS_GROWN)),
                    # the feed these batches will eat, against the store (inventory/feed_plan.py), for who may read it
                    *([L.notice('feed-plan', 'neutral', _('Which feed every batch will eat, when it runs out and when to '
                                                          'order it:'),
                                link=(reverse('inventory:feed_plan'), _('Feed plan')))]
                      if view.request.user.has_perm('inventory.view_inventoryoperation') else [])],
        'rows': rows,
    }
