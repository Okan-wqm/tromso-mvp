"""A course against the product text of its medicine: was it given in a larger dose, or for another length of time, than the text
gives the withdrawal for? THE one place that says so; the withdrawal (farm/health/withdrawal.py `Rule`) and the treatment's dialog
read it.

Regulation (EU) 2019/6, art. 115 no. 1 d and no. 2, as Mattilsynet words it for fish ("Tilbakeholdelsestider (artikkel 115)", read on
mattilsynet.no on 2.1.2027): at least the stated withdrawal × 1.5 "ved større dose eller annen behandlingslengde enn oppgitt i
preparatomtalen": a LARGER dose, and ANOTHER length, a shorter one too. The factor is the platform owner's
(core.platform.off_text_withdrawal), never below the regulation's.

The dose and the length are of the medicine's withdrawal row (MedicineWithdrawal), because that is what its withdrawal is stated for.
The length of a bath or a dip is its minutes, of any other course its days; an injection has none unless the text gives one. A row
the vet has set has no product text, so nothing is compared. What is not known is said with its reason, never passed over."""
from dataclasses import dataclass

from django.utils.translation import gettext as _, ngettext

from farm.health import courses
from farm.models.health import DoseUnit, TreatmentMethod, WithdrawalBasis
from farm.stock.dates import shown_date
from farm.templatetags.feeding import exact
from farm.water.degree_days import degree_days_text

DOSE, LENGTH = 'dose', 'length'
IN_MINUTES = (TreatmentMethod.BATH, TreatmentMethod.DIP)


@dataclass(frozen=True)
class Compared:
    """`off`: in what the course is off the text (DOSE, LENGTH); `unknown`: what could not be compared, each (DOSE or LENGTH, why:
    a code of `_WHY`)."""
    off: tuple = ()
    unknown: tuple = ()


NOTHING = Compared()
_WHY = {
    'no text': lambda medicine: _('the product text’s dose and length are not recorded for %(medicine)s (Reference data › Medicines › '
                                  'Withdrawal)') % {'medicine': medicine},
    'no text dose': lambda medicine: _('the product text’s dose is not recorded for %(medicine)s (Reference data › Medicines › '
                                       'Withdrawal)') % {'medicine': medicine},
    'no text length': lambda medicine: _('the product text’s length of a course is not recorded for %(medicine)s (Reference data › '
                                         'Medicines › Withdrawal)') % {'medicine': medicine},
    'no dose': lambda medicine: _('the dose given is not recorded'),
    'units': lambda medicine: _('the two doses are in different units'),
    'no minutes': lambda medicine: _('the bath time is not recorded'),
    'before': lambda medicine: _('the dose and the length given before the fish came are not recorded'),
}


def length_of(course):
    """(how long a course was: minutes of a bath or a dip, None when not recorded, or days; whether it is minutes)."""
    if course.method in IN_MINUTES:
        return course.bath_minutes, True
    return (course.end_date - course.start_date).days + 1, False


def _lengths(course):
    """[(how long, whether minutes, the day it stopped or None)]: of the course, and of each part of its fish it did not go on for
    when they were moved in the middle of it (farm/health/courses.py)."""
    length, minutes = length_of(course)
    return [(length, minutes, None), *(((move.operation.date - course.start_date).days + 1, False, move.operation.date)
                                       for move in courses.live_moves(course)
                                       if not move.goes_on and not minutes and move.operation.date >= course.start_date)]


def _off_length(row, course):
    """The first of `_lengths` that is another length than the text's, or None."""
    return next(((length, minutes, stopped) for length, minutes, stopped in _lengths(course)
                 if (row.length_max is not None and length > row.length_max)
                 or (row.length_min is not None and length < row.length_min)), None)


def compare(row, course):
    """The Compared of a course (a Treatment, stored or not) with the medicine's withdrawal row for its fish."""
    if row is None or row.basis == WithdrawalBasis.VET:
        return NOTHING
    has_dose, has_length = row.dose_value is not None, row.length_min is not None or row.length_max is not None
    if course.before_batch_id is not None:                # only its medicine and its last day are asked (farm/health/arrival.py)
        return Compared(unknown=((DOSE, 'before'), (LENGTH, 'before')))
    asks_length = course.method != TreatmentMethod.INJECTION
    if not has_dose and not has_length and asks_length:
        return Compared(unknown=((DOSE, 'no text'), (LENGTH, 'no text')))
    off, unknown = [], []
    if not has_dose:
        unknown.append((DOSE, 'no text dose'))
    elif course.dose_value is None:
        unknown.append((DOSE, 'no dose'))
    elif course.dose_unit != row.dose_unit:
        unknown.append((DOSE, 'units'))
    elif course.dose_value > row.dose_value:
        off.append(DOSE)
    if has_length:
        if length_of(course)[0] is None:
            unknown.append((LENGTH, 'no minutes'))
        elif _off_length(row, course):
            off.append(LENGTH)
    elif asks_length:
        unknown.append((LENGTH, 'no text length'))
    return Compared(tuple(off), tuple(unknown))


def _lasting(count, minutes):
    return (ngettext('%(count)d minute', '%(count)d minutes', count) if minutes
            else ngettext('%(count)d day', '%(count)d days', count)) % {'count': count}


def _text_length(row, minutes):
    """What the text says of the length: 10 days, 7 to 10 days, at most 10 days, at least 7 days."""
    least, most = row.length_min, row.length_max
    if least is None:
        return _('at most %(length)s') % {'length': _lasting(most, minutes)}
    if most is None:
        return _('at least %(length)s') % {'length': _lasting(least, minutes)}
    if least == most:
        return _lasting(most, minutes)
    return _('%(least)s to %(length)s') % {'least': least, 'length': _lasting(most, minutes)}


def _dose(value, unit):
    return f'{exact(value)} {DoseUnit(unit).label}'


def text_of(row):
    """What a withdrawal row's product text is stated for, as the Medicines page and the activity log say it: at most 10 mg/kg
    biomass per day for 7 to 10 days; '' when neither is recorded."""
    said = []
    if row.dose_value is not None:
        said.append(_('at most %(dose)s') % {'dose': _dose(row.dose_value, row.dose_unit)})
    if row.length_min is not None or row.length_max is not None:
        said.append(_('for %(length)s') % {'length': _text_length(row, row.medicine.administration in IN_MINUTES)})
    return ' '.join(said)


def off_said(row, course, off):
    """[why a course is off its product text], a sentence each."""
    said = []
    if DOSE in off:
        said.append(_('The dose was %(dose)s, and the product text says at most %(text)s.') % {
            'dose': _dose(course.dose_value, course.dose_unit), 'text': exact(row.dose_value)})
    if LENGTH in off:
        length, minutes, stopped = _off_length(row, course)
        words = {'length': _lasting(length, minutes), 'text': _text_length(row, minutes)}
        said.append(_('It was given for %(length)s, and the product text says %(text)s.') % words if stopped is None else
                    _('It stopped after %(length)s for the fish moved on %(date)s, and the product text says %(text)s.') % {
                        **words, 'date': shown_date(stopped)})
    return said


def unknown_said(course, unknown, factor, least=0):
    """What could not be compared, why, and what it would do to the withdrawal (`factor` times as long; of a text that says none
    `least` degree-days); '' for nothing."""
    if not unknown:
        return ''
    what = {name for name, _why in unknown}
    params = {'why': '; '.join(dict.fromkeys(_WHY[why](course.medicine) for _name, why in unknown)), 'factor': exact(factor)}
    if what == {DOSE, LENGTH}:
        text = _('Its dose and length could not be compared with the product text: %(why)s.')
    elif DOSE in what:
        text = _('Its dose could not be compared with the product text: %(why)s.')
    else:
        text = _('Its length could not be compared with the product text: %(why)s.')
    if least:
        then = _('Given otherwise than the text says, it holds the fish for at least %(least)s.') % {'least': degree_days_text(least)}
    else:
        then = _('Given in a larger dose or for another length than the text says, its withdrawal is %(factor)s times as long.') % params
    return f'{text % params} {then}'
