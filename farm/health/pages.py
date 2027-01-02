"""Operations › Health's read pages in the new look (behind `?ui=next`, core.ui.is_next): Treatments and Sea-lice counts,
drawn by the shared list page (island `list-page`, core/listprops.py) from props made here. Each page is read by its view
in farm/health/views.py exactly as for the classic page (the same rows, the same page of them, the same filters) and
worded with the classic templates' msgids (templates/farm/treatment_list.html, lice_list.html), so core.pagesays holds
each new page to its old one.

Food safety: the withdrawal a treatment puts on each batch is said in the server's own words (farm.handling.withdrawal:
`held_until`, and why it holds: `withdrawal_reason`), a batch held today in the hold chip; the unresolved old courses
(an unknown end that no longer holds the fish) are a warning above the list, each with what gives it an end. A site's
weekly lice average at or over its limit says "Over the limit" in a critical chip, with the limit beside it."""
from django.template.defaultfilters import floatformat
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import listprops as L
from core.people import recorder
from core.templatetags.dates import company_clock, site_clock

from .. import words
from ..templatetags.health import held_until, lice, lice_limit_said, lice_samples_said, per_fish, lift_label, recorded_late, unit_voidable, withdrawal_reason
from . import courses
from .withdrawal import prescribed_text

DASH = '–'


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT')


def _voided(record):
    return _('voided by %(name)s: %(reason)s') % {
        'reason': record.void_reason, 'name': recorder(record.deleted_by)}


# ---- Treatments ------------------------------------------------------------------------------------
def _days(treatment, running, unconfirmed=False, planned=False):
    """The first and the last day, whether it still runs or has not begun yet, and, from the last day of a course planned ahead on, that nobody has
    said yet that it was given as planned (read.last_day_open), or who did."""
    sub = []
    if treatment.end_date != treatment.start_date:
        sub.append(_('to %(date)s') % {'date': _day(treatment.end_date)})
    sub.append(confirmed(treatment))
    chips = [L.chip('accent', str(words.PLANNED if planned else words.RUNNING))] if running or planned else []
    if unconfirmed:
        chips.append(L.chip('warning', str(words.GIVEN_AS_PLANNED)))
    if said := recorded_late(treatment):
        sub.append(said)
        chips.append(L.chip('warning', str(words.RECORDED_LATE)))
    return L.cell(_day(treatment.start_date), sub=sub, chips=chips)


def confirmed(treatment):
    """Who said, and when, that the course was given until its last day; '' when nobody was asked or has answered."""
    if treatment.end_confirmed_at is None:
        return ''
    return _('last day confirmed by %(name)s, %(date)s') % {
        'name': treatment.end_confirmed_by.get_username(),
        'date': formats.date_format(company_clock(treatment.end_confirmed_at), 'DATETIME_FORMAT')}


def _units(treatment):
    units = list(treatment.units.all())
    if not units:
        return L.cell(DASH)
    site = units[0].production_department.site
    return L.cell(', '.join(unit.code for unit in units), strong=True, sub=[
        site.name if site else '', _('Not every unit: %(reason)s') % {'reason': treatment.partial_reason}
        if treatment.partial_reason else '', *courses.moves_said(treatment)])


def _treatment(row):
    """What was given and why, its prescription, and what it did: said, or still to be said."""
    treatment = row['treatment']
    medicine = treatment.medicine
    sub = []
    said = [treatment.get_method_display(), medicine.active_substance] if medicine else []
    said.append(treatment.why)
    if treatment.bath_minutes:
        said.append(_('%(minutes)s min') % {'minutes': treatment.bath_minutes})
    sub.append(' · '.join(str(part) for part in said))
    if treatment.health_event:
        sub.append(str(treatment.health_event))
    sub.append(L.named(str(words.PRESCRIPTION), treatment.prescribed_by or DASH, treatment.prescription_ref,
                       treatment.vet.name if treatment.vet else '', prescribed_text(treatment)))
    sub.append(row['effect'])
    chips = [L.chip('warning', str(words.EFFECT_NOT_EVALUATED))] if row['effect_due'] else []
    return L.cell(treatment.what, sub=sub, chips=chips)


def _dose(row):
    """The dose, the amount and where the medicine came from (SPEC 4.5), the missing paperwork marked."""
    treatment = row['treatment']
    dose = (f'{floatformat(treatment.dose_value, "-3")} {treatment.get_dose_unit_display()}'
            if treatment.dose_value is not None else DASH)
    amount = (f'{floatformat(treatment.amount_value, "-3")} {treatment.get_amount_unit_display()}'
              if treatment.amount_value is not None else '')
    missing = row['paperwork_missing'] and not treatment.is_deleted
    chips = [L.chip('warning', str(words.PAPERWORK_MISSING))] if missing else []
    said = row['source']
    if row['not_taken'] and not treatment.is_deleted:
        chips.append(L.chip('warning', said))           # a store treatment that took nothing yet: amber (SPEC 4.5)
        said = ''
    # the chip says that papers are missing; which, the fold-out
    return L.cell(dose, sub=[amount, said], keep=int(bool(amount)) if missing else None, chips=chips)


def _batches(parts, floors=()):
    """Each batch the treatment reached, where, and the withdrawal it puts on it in the server's words (until when, and
    why); a batch held today in the hold chip; the floors that kept an end from moving earlier (XCK-7)."""
    if not parts:
        return L.cell(str(words.NO_FISH_FOUND_IN_THESE_UNITS_ON), sub=floors)
    held, free, why, chips = [], [], [], []         # every withdrawal's end stands in the row; why it holds, and the others, in the fold-out
    for part in parts:
        line = part.code
        if part.where:
            line += ' (' + ', '.join(part.where) + (f", {str(words.SHARED_A_UNIT)}" if part.shared else '') + ')'
        if part.withdrawal:
            line += f' · {held_until(part.withdrawal)}'
            held.append(line)
            why.append((f'{part.code}: ' if len(parts) > 1 else '') + str(withdrawal_reason(part.withdrawal)))
            if part.held:
                chips.append(L.chip('hold', part.code))
        else:
            free.append(line)
    first, *others = [*held, *free]
    return L.cell(first, sub=[*others, *why, *floors], keep=max(len(held) - 1, 0), chips=chips)


def _by(treatment, past=()):
    sub = [formats.date_format(company_clock(treatment.created_at), 'DATETIME_FORMAT'), *past, treatment.notes or '']
    if treatment.is_deleted:
        sub.append(_voided(treatment))
    chips = [L.chip('critical', str(words.HANDLING_WARNING_ACKNOWLEDGED))] if treatment.acknowledgements.all() else ()
    return L.cell(recorder(treatment.created_by), sub=sub, chips=chips)


def treatments_props(request, context):
    """Treatments: every treatment, newest first, the batches it reached and the withdrawal it puts on each."""
    params, choices = context['params'], context['choices']
    columns = [L.column('days', str(words.DAYS)), L.column('units', str(words.UNITS)), L.column('treatment', str(words.TREATMENT)),
               L.column('dose', str(words.DOSE_AMOUNT)), L.column('batches', str(words.BATCHES_AND_WITHDRAWAL)),
               L.column('by', str(words.RECORDED_BY), folded=True)]
    rows = []
    for row in context['rows']:
        treatment = row['treatment']
        actions = []
        if not treatment.is_deleted:
            if row['take_url']:
                actions.append(L.link(row['take_url'], str(words.TAKE_FROM_THE_STORE), 'plus', labelled=True))
            if row['paperwork_url']:
                actions.append(L.link(row['paperwork_url'], str(words.COMPLETE_THE_PAPERWORK), 'pencil',
                                      labelled=True))
            if row['copy_url']:
                actions.append(L.link(row['copy_url'], str(words.COPY_OF_THE_PRESCRIPTION), 'plus', labelled=True))
            if row['effect_url']:
                actions.append(L.link(row['effect_url'], str(words.EVALUATE_THE_EFFECT), 'check-circle', labelled=True))
            if row['last_day_url']:
                actions.append(L.link(row['last_day_url'], str(words.GIVEN_AS_PLANNED if row['last_day_open'] else words.LAST_DAY),
                                      'calendar', labelled=True))
            actions += [L.link(url, lift_label(batch), 'calendar', labelled=True) for batch, url in row['lift_urls']]
            if row['void_url'] and unit_voidable(treatment):
                actions.append(L.link(row['void_url'], str(words.VOID), 'x', danger=True, labelled=True))
        elif row['again_url']:
            actions.append(L.link(row['again_url'], _('Enter again'), 'repeat', labelled=True))
        actions += [L.link(url, name, 'file-text', labelled=True) for name, url in row['copies']]
        held = any(part.held for part in row['batches'])
        days = _days(treatment, row['running'], row['last_day_open'], row['planned'])
        if treatment.is_deleted:
            days['chips'].append(L.chip('neutral', str(words.VOIDED)))
        rows.append(L.row(treatment.pk, {
            'days': days, 'units': _units(treatment), 'treatment': _treatment(row), 'dose': _dose(row),
            'batches': _batches(row['batches'], row['floors']),
            'by': _by(treatment, row['past']),
        }, actions, voided=treatment.is_deleted, status='warning' if held and not treatment.is_deleted else None))
    filters = [
        L.choice('site', str(words.SITE), params['site'], [('', str(words.ALL_SITES)), *((s.pk, s.name) for s in choices['site'])]),
        L.choice('unit', str(words.UNIT), params['unit'],
                 [('', str(words.ALL_UNITS)), *((u.pk, f'{u.code} · {u.name}') for u in choices['unit'])]),
        L.choice('batch', str(words.BATCH), params['batch'], [('', str(words.ALL_BATCHES)), *(
            (b.pk, b.code + (f' · {b.name}' if b.name else '')) for b in choices['batch'])]),
        L.choice('method', str(words.METHOD), params['method'], [('', str(words.ALL_METHODS)), *choices['method']]),
        L.choice('medicine', str(words.MEDICINE), params['medicine'],
                 [('', str(words.ALL_MEDICINES)), *((m.pk, m.name) for m in choices['medicine'])]),
        L.choice('show', str(words.SHOW), params['show'], [('', str(words.ALL_TREATMENTS)),
                                                     (context['under_withdrawal'], str(words.UNDER_WITHDRAWAL_TODAY)),
                                                     (context['last_day'], str(words.LAST_DAY_TO_CONFIRM)),
                                                     (context['planned'], str(words.PLANNED)),
                                                     (context['effect'], str(words.EFFECT_NOT_EVALUATED)),
                                                     (context['by_a_floor'], str(words.HELD_BY_A_FLOOR)),
                                                     (context['vaccinations'], str(words.VACCINATIONS))]),
        L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to']),
        L.check('voided', str(words.SHOW_VOIDED), params['voided']),
    ]
    old, days = context['unresolved'], context['unknown_days']
    notices = [L.notice('unresolved', 'warning', ngettext(
        '%(count)d old course has no known end of its withdrawal: the fish are no longer held.',
        '%(count)d old courses have no known end of their withdrawal: the fish are no longer held.', len(old)) % {'count': len(old)},
        detail=ngettext('A withdrawal with no known end holds the fish for %(days)s day after the course (Platform settings). Give each an end.',
                        'A withdrawal with no known end holds the fish for %(days)s days after the course (Platform settings). Give each an '
                        'end.', days) % {'days': days}, items=old)] if old else []
    if context['filtered']:
        empty = {'title': str(words.NO_TREATMENT_MATCHES_THESE_FILTERS), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': str(words.NO_TREATMENT_RECORDED_YET), 'text': str(words.A_BATH_A_MEDICATED_FEED_AN_INJECTION), 'link': None, 'add': None}
    return L.page_props(request, label=context['title'], columns=columns, rows=rows, filters=filters, notices=notices,
                        add=(context['record_url'], str(words.RECORD_TREATMENT)) if context['record_url'] else None,
                        sorting=context['sorting'], count=(context['page'].paginator.count, context['there_are'], context['count_line']),
                        empty=empty, page=context['page'],
                        pager_query=context['pager_query'])


# ---- Sea-lice counts --------------------------------------------------------------------------------
def _week_row(week):
    counted = ', '.join(count.unit.code for count in week.counts)
    sub = []
    if week.stocked:
        sub.append(_('%(counted)s of %(stocked)s units with fish that week') % {'counted': len(week.counts),
                                                                                'stocked': week.stocked})
    small = lice_samples_said(week)
    over = ([L.chip('critical', str(words.OVER_THE_LIMIT))] if week.over_limit
            else [L.chip('warning', _('Over the site’s own limit'))] if week.over_own else ())
    return L.row(f'{week.site.pk if week.site else "none"}-{week.year}-{week.week}', {
        'week': L.cell(_('Week %(week)s, %(year)s') % {'week': week.week, 'year': week.year}, strong=True),
        'site': L.cell(week.site.name if week.site else DASH, sub=[
            str(words.AREA_NOT_SET_THE_STRICTER_LIMIT_APPLIES) if week.area_unknown else '']),
        'adult': L.cell(lice(week.adult_females), strong=bool(over), chips=over),
        'limit': L.cell(lice(week.limit), sub=lice_limit_said(week)),
        'mobile': L.cell(lice(week.mobile)), 'attached': L.cell(lice(week.attached)),
        'units': L.cell(counted or None, sub=[*sub, *small]),
    }, status='critical' if week.over_limit else ('warning' if week.over_own or small else None))


def _count_row(row):
    count = row['count']
    unit = count.unit
    department = unit.production_department
    sub = [formats.date_format(site_clock(count.created_at, department.site), 'DATETIME_FORMAT'), count.notes or '']
    if count.is_deleted:
        sub.append(_voided(count))
    actions = [L.link(row['void_url'], str(words.VOID), 'x', danger=True, labelled=True)] \
        if row['void_url'] and unit_voidable(count) else []

    def stage(name, value):
        return L.cell(value, sub=[_('%(value)s per fish') % {'value': per_fish(count, name)}])
    return L.row(count.pk, {
        'date': L.cell(_day(count.date), chips=[L.chip('neutral', str(words.VOIDED))] if count.is_deleted else ()),
        'unit': L.cell(unit.code, strong=True, sub=[department.name + (
            f' · {department.site.name}' if department.site else '')]),
        'fish': L.cell(count.fish_counted),
        'adult': stage('adult_females', count.adult_females), 'mobile': stage('mobile', count.mobile),
        'attached': stage('attached', count.attached),
        'by': L.cell(recorder(count.created_by), sub=sub),
    }, actions, voided=count.is_deleted)


def _waiting_row(row):
    waits, department = row['waits'], row['waits'].unit.production_department
    return L.row(waits.unit.pk, {
        'unit': L.cell(waits.unit.code, strong=True, sub=[f'{department.name} · {department.site.name}']),
        'last': L.cell(_day(waits.counted) if waits.counted else str(words.NEVER_COUNTED) if waits.by else None),
        'by': L.cell(_day(waits.by) if waits.by else str(words.NOT_KNOWN), sub=[waits.why],
                     chips=[L.chip('warning', str(words.OVERDUE))] if waits.overdue else ()),
    }, [L.link(row['record_url'], str(words.RECORD_COUNT), 'plus', labelled=True)] if row['record_url'] else [],
        status='warning' if waits.overdue else None)


def _on_land(context):
    """[what explains] the sites whose counts are in no weekly average, when there are any."""
    return [L.how(_('%(sites)s: not at sea. Their counts are in the list of counts.') % {'sites': context['on_land']},
                  _('Not in the weekly averages'))] if context['on_land'] else []


def lice_props(request, context):
    """Sea-lice counts: the sites' weekly averages against the statutory limit and the units that wait for their count this week
    (sections above the list), then every count."""
    params, choices = context['params'], context['choices']
    owed, waiting = [line for each in context['owed'] for line in each.lines], None
    if context['waiting']:
        waiting = L.section('waiting', str(words.WAITING_FOR_THIS_WEEKS_COUNT), [
            L.column('unit', str(words.UNIT)), L.column('last', str(words.LAST_COUNTED)), L.column('by', str(words.COUNT_BY))],
            [_waiting_row(row) for row in context['waiting']], lines=owed)
    weeks = None
    if context['weeks']:
        shown = context['weeks_shown']
        weeks = L.section('weeks', str(words.WEEKLY_AVERAGES), [
            L.column('week', str(words.WEEK)), L.column('site', str(words.SITE)),
            L.column('adult', str(words.ADULT_FEMALES_PER_FISH), numeric=True, help=words.A_SITE_AVERAGES_THE_AVERAGES_OF_ITS),
            L.column('limit', str(words.LIMIT), numeric=True, help=words.LICE_LIMIT_HELP),
            L.column('mobile', str(words.MOBILE_PER_FISH), numeric=True),
            L.column('attached', str(words.ATTACHED_PER_FISH), numeric=True), L.column('units', str(words.UNITS_COUNTED))],
            [_week_row(week) for week in context['weeks']], lines=[ngettext(
                'The latest week of counts, per site.', 'The latest %(weeks)s weeks of counts, per site.', shown)
                % {'weeks': shown}], how=_on_land(context))
    columns = [L.column('date', str(words.DATE)), L.column('unit', str(words.UNIT)), L.column('fish', str(words.FISH_EXAMINED), numeric=True),
               L.column('adult', str(words.ADULT_FEMALES), numeric=True), L.column('mobile', str(words.MOBILE), numeric=True),
               L.column('attached', str(words.ATTACHED), numeric=True), L.column('by', str(words.RECORDED_BY))]
    filters = [
        L.choice('site', str(words.SITE), params['site'], [('', str(words.ALL_SITES)), *((s.pk, s.name) for s in choices['site'])]),
        L.choice('unit', str(words.UNIT), params['unit'],
                 [('', str(words.ALL_UNITS)), *((u.pk, f'{u.code} · {u.name}') for u in choices['unit'])]),
        L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to']),
        L.check('voided', str(words.SHOW_VOIDED), params['voided']),
    ]
    if context['filtered']:
        empty = {'title': str(words.NO_COUNT_MATCHES_THESE_FILTERS), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': str(words.NO_SEA_LICE_COUNT_RECORDED_YET), 'text': str(words.LICE_ARE_COUNTED_AT_LEAST_EVERY_7),
                 'link': None, 'add': None}
    props = L.page_props(request, label=context['title'], columns=columns, rows=[_count_row(row) for row in context['rows']],
                         filters=filters, add=(context['record_url'], str(words.RECORD_SEA_LICE_COUNT))
                         if context['record_url'] else None,
                         lines=[] if waiting else owed, how=() if weeks else _on_land(context), empty=empty,
                         sorting=context['sorting'], count=(context['page'].paginator.count, context['there_are'], context['count_line']),
                         page=context['page'], pager_query=context['pager_query'],
                         sections=[section for section in (weeks, waiting) if section])
    return props
