"""How the health figures read on the page, in the person's language: a lice average to three decimals, a
medicine's withdrawal rules per species, the withdrawal line of a unit or a batch, and whether a record may still be voided."""
from decimal import ROUND_HALF_UP, Decimal

from django import template
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from ..handling import withdrawal as registry
from ..health import assessment, late, notices, withdrawal
from ..stock.dates import earliest, site_earliest
from .stock import DASH, number

register = template.Library()


@register.filter
def lice(value):
    """An average of lice per fish: 0.18, and 0.496 where the third decimal says something: 0.50 beside the limit 0.50,
    with no "Over the limit", contradicted the judgement (HLT-5). The filed report writes three decimals."""
    if value in (None, ''):
        return DASH
    value = Decimal(value).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
    return number(value, 2 if value == round(value, 2) else 3)


@register.filter
def lice_limit_said(week):
    """What stands beside the limit of a site's week (farm.health.read.LiceWeek): the decision it comes from when it is not the
    area's, the site's own stricter one, and where to go when none is on file."""
    judged, said = week.judged, []
    if judged.value is None:
        said.append(_('No limit is on file for this week: Setup › Reference data › Sea-lice limits.'))
    elif judged.decision is not None:
        said.append(_('In place of the area’s: %(reference)s') % {'reference': judged.decision.reference})
    if judged.own is not None:
        said.append(_('The site’s own limit: %(limit)s') % {'limit': lice(judged.own)})
    return said


@register.filter
def lice_samples_said(week):
    """The units of a site's week with fewer fish examined than the regulation asks for, and than the site itself does."""
    said = []
    asked, own = week.own_samples
    for least, counts, text in ((week.minimum_fish, week.small_samples, _('Fewer than %(fish)s fish examined in:')),
                                (asked, own, _('Fewer than the site’s own %(fish)s fish examined in:'))):
        if counts:
            said.append(text % {'fish': least} + ' ' + ', '.join(count.unit.code for count in counts))
    return said


@register.filter
def lice_rule_weeks(rule):
    """Weeks 16–21, or the whole year."""
    if (rule.first_week, rule.last_week) == (1, 53):
        return _('the whole year')
    return _('weeks %(first)s–%(last)s') % {'first': rule.first_week, 'last': rule.last_week}


@register.filter
def lice_rule_held(rule):
    """The days it holds, when it does not always: from 01.03.2027, to 31.08.2027."""
    said = []
    if rule.valid_from:
        said.append(_('from %(date)s') % {'date': formats.date_format(rule.valid_from, 'DATE_FORMAT')})
    if rule.valid_to:
        said.append(_('to %(date)s') % {'date': formats.date_format(rule.valid_to, 'DATE_FORMAT')})
    return ', '.join(said)


@register.filter
def lice_rule_asks(rule):
    """below 0.2 · at least 20 fish"""
    if rule.kind == rule.Kind.LIMIT:
        return _('below %(limit)s') % {'limit': lice(rule.value)}
    return _('at least %(count)s fish') % {'count': int(rule.value)}


@register.filter
def per_fish(count, stage):
    """A count's average of a stage per fish examined: 0.18"""
    return lice(count.per_fish(stage))


@register.filter
def told_of(told, event):
    """The Notified of a health event (farm.health.notices), or None when Mattilsynet has not been told of its diagnosis."""
    return notices.told_of(told, event)


@register.filter
def told_otherwise(told, event):
    """What Mattilsynet was told of the event instead of its diagnosis (farm.health.notices), or ''."""
    return notices.told_otherwise(told, event)


@register.filter
def assessment_asked(event):
    """What § 7 still asks of an event with no cause yet (farm.health.assessment), or ''."""
    return assessment.asked(event)


@register.filter
def welfare_asked(event):
    """What § 14 asks of a rise in mortality nobody has answered for (farm.health.assessment), or ''."""
    return assessment.welfare_asked(event)


@register.filter
def owes_notice(event):
    """Whether Mattilsynet is to be told of it (farm.health.notices.owes)."""
    return notices.owes(event)


@register.filter
def assessment_recorded(event):
    """The days a health event was assessed on (farm.health.assessment), or ''."""
    return assessment.recorded(event)


@register.filter
def withdrawal_rule(medicine):
    """A medicine's withdrawal on one line: 150 degree-days, 7 days, or both; per species when they differ."""
    return withdrawal.rules_text(medicine)


@register.filter
def withdrawal_lines(medicine):
    """[(who, Rule)] of a medicine's withdrawal rows, for the Medicines list."""
    return withdrawal.rule_lines(medicine)


@register.filter
def harvest_from(item):
    """The end of a withdrawal (a Withdrawal of the health records or a WithdrawalBlock of the registry) in the one
    wording of every page (farm.handling.withdrawal.harvest_from): harvest from 14.12.2026, "about" when projected, or
    end unknown."""
    if item is None:
        return DASH
    return registry.harvest_from(item.until, getattr(item, 'approximate', getattr(item, 'estimated', False)))


@register.filter
def held_until(item):
    """The end of a Withdrawal as the Treatments list says it, both days (farm.handling.withdrawal.held_until): until
    13.12.2026 (harvest from 14.12.2026)."""
    if item is None:
        return DASH
    return registry.held_until(item.until, getattr(item, 'approximate', getattr(item, 'estimated', False)))


@register.filter
def withdrawal_reason(item):
    """Why a Withdrawal holds the fish."""
    return withdrawal.describe(item)


@register.filter
def prescribed_withdrawal(treatment):
    """The withdrawal a course's prescription gives: withdrawal 500 degree-days; '' when it is not said."""
    return withdrawal.prescribed_text(treatment)


@register.filter
def lift_label(batch):
    """The action that lifts the floor under a batch's withdrawal: a treatment may have one for each batch it reached."""
    return _('Lift the floor of %(batch)s') % {'batch': batch}


@register.filter
def unit_voidable(record):
    """Whether a treatment or a lice count is still inside the backdating window of every one of its units (a treatment's from the day
    it was recorded: farm.health.late). What fish
    were given before they came is an answer about them, corrected whenever it is found wrong."""
    if getattr(record, 'before_batch_id', None) is not None:
        return not record.is_deleted
    if hasattr(record, 'units'):
        day, units = late.counted_from(record), list(record.units.all())
    else:
        day, units = record.date, [record.unit]
    return not record.is_deleted and all(day >= earliest(unit) for unit in units)


@register.filter
def recorded_late(treatment):
    """That a treatment was entered longer after its first day than other records may be: recorded 43 days after its first day; ''
    for one recorded in time."""
    days = late.days_late(treatment)
    return ngettext('recorded %(count)s day after its first day', 'recorded %(count)s days after its first day', days) % {
        'count': days} if days else ''


@register.filter
def event_voidable(event):
    """Whether a health event is still inside its site's backdating window."""
    return not event.is_deleted and event.date >= site_earliest(event.site)
