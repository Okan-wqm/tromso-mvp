"""The one write path of the health records that are not edited on a form: treatments (record, change the
last day, void), sea-lice counts (record, void) and the void of a health event (a health event is recorded
and edited on its form, farm/forms/health.py). Each runs in one transaction with the stock's own rules where
they are the same: the units locked as a stock operation locks them (so a treatment and a harvest of a unit
take turns), the farm's dates (farm/stock/dates.py), the form's token, and one void for every daily record
(farm.stock.services.voided). The other way round, the stock service refuses an operation that would leave a
treatment or a count without fish on its day.

A failure raises ValidationError (a dict of field to message) and nothing is written.

The treatment rules (the source's write-time checks, fish-health/services/treatment-application.service.ts:
84-134, on our own lists): a bath, a medicated feed, an injection or a dip names its medicine, and is given the
way the medicine is (its administration), so the lice report's method follows from it; a treatment without a
medicine names none; "other" (method or reason) says what it was in the notes; a vaccination uses a vaccine
and a vaccine is a vaccination; a dose and an amount come with their units (the model's checks). All units on
one site, each holding fish on the first day; the first day follows the date rule of every daily record, the
last day, and the first, may be planned up to PLANNED_DAYS ahead.

Before a treatment the fish fast (the shared handling check, farm/handling/check.py, kind treatment: a
withdrawal is no reason to warn before one): every unit is checked on the first day, except for medicated feed,
which is the feeding itself. Too short a fast is a warning; the person goes on by acknowledging the warnings they
were shown, which are stored on the treatment (HandlingAcknowledgement) and make its log entry critical (owner
decision: warn, never block).

Where the medicine came from (plan/medicine-stock/SPEC.md 2.5, 4.1, 4.7; H1, N1) is asked with no default: a source
not said, or a medicine brought with no supplier, is a warning gone past with the same box, logged critical, and the
treatment is marked until Complete the paperwork fills what is missing; it never refuses a treatment (no record would
be no withdrawal). What contradicts itself is refused (farm.models.health.source_errors, the database's checks)."""
import hashlib
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import access, audit, sealing
from core.models import AuditLog, EntryKey
from core.softdelete import reaches_hidden
from core.text import capfirst, lower
from farm.feeding import read as feeding_read
from farm.handling import check, withdrawal as registry
from farm.health import (advice, arrival, chitin, courses, dose, effect, late, lice, partial, prescriptions, read as health_read,
                         repeated, store, withdrawal)
from farm import withdrawal_gate as gate
from farm.models import (HealthEvent, LiceCount, Medicine, MedicineWithdrawal, Tank, Treatment,
                         WithdrawalFloor)
from farm.models.handling import HandlingKind
from farm.models.health import (
    MEDICINAL, OUTSIDE_FIELDS, PAPERWORK_FIELDS, PLANNED_DAYS, PRESCRIPTION_FIELDS, AmountUnit, MedicineSource,
    MedicineKind, TreatmentMethod, TreatmentReason,
    source_errors,
)
from farm.stock import read as stock_read
from farm.stock.dates import check_date, earliest, earliest_today, shown_date, sites_of
from farm.stock.services import AlreadyRecorded, lock_fish, locked, locked_event, refuse_withheld, voided
from farm.water.degree_days import MISSING

# The fields the activity log shows for a new treatment and a new lice count.
TREATMENT_FIELDS = ['units', 'method', 'medicine', 'reason', 'sampled_for', 'start_date', 'end_date', 'dose_value', 'dose_unit',
                    'amount_value', 'amount_unit', 'bath_minutes', *PRESCRIPTION_FIELDS, 'vet',
                    'health_event', 'medicine_source', 'outside_supplier', 'outside_lots', 'outside_reference',
                    'partial_reason', 'notes']
COUNT_FIELDS = ['unit', 'date', 'fish_counted', 'adult_females', 'mobile', 'attached', 'notes']
# The methods that have a bath time.
BATHS = (TreatmentMethod.BATH, TreatmentMethod.DIP, TreatmentMethod.FRESHWATER)


@audit.in_english
def treatment_label(treatment, units=None):
    """How the activity log names a treatment: what, where, which medicine and when, in English."""
    units = units if units is not None else list(treatment.units.all())
    what = treatment.medicine.name if treatment.medicine_id else treatment.get_method_display()
    return (f'{_("Treatment")} · {", ".join(sorted(unit.code for unit in units))} · '
            f'{what} · {treatment.start_date.isoformat()}–{treatment.end_date.isoformat()}')


@audit.in_english
def count_label(count):
    return f'{_("Sea-lice count")} · {count.unit.code} · {count.date.isoformat()}'


@audit.in_english
def event_label(event):
    return f'{_("Health event")} · {event.site} · {event}'


def _already(model, token):
    if token is not None:
        done = EntryKey.record_of(token, model)
        if done is not None:
            raise AlreadyRecorded(done)


def _site_key(unit):
    department = unit.production_department
    return ('site', department.site_id) if department.site_id else ('department', department.pk)


def _has_fish(unit, day, kind):
    return health_read.has_fish_for(kind, feeding_read.book_on(unit, day))


def _no_fish(unit, day):
    return _('%(unit)s holds no fish on %(date)s.') % {'unit': unit.code, 'date': shown_date(day)}


def _check_first_day(start_date, units):
    """A prescription may be entered before its first day (the vet's finding 13), up to PLANNED_DAYS ahead; how long ago the day was
    does not matter (farm.health.late asks about it)."""
    if start_date > earliest_today(units) + timedelta(days=PLANNED_DAYS):
        raise ValidationError({'date': _('The first day can be planned at most %(days)d days ahead.') % {'days': PLANNED_DAYS}})


def _check_last_day(start_date, end_date, units):
    if end_date < start_date:
        raise ValidationError({'end_date': _('The last day cannot be before the first.')})
    latest = earliest_today(units) + timedelta(days=PLANNED_DAYS)
    if end_date > latest:
        raise ValidationError({'end_date': _('The last day can be planned at most %(days)d days ahead.') % {
            'days': PLANNED_DAYS}})


def _check_medicine(method, reason, medicine, replaced=None):
    medicinal = method in MEDICINAL
    if medicinal and medicine is None:
        raise ValidationError({'medicine': _('A bath, medicated feed, injection or dip names its medicine.')})
    if not medicinal and medicine is not None:
        raise ValidationError({'medicine': _('A treatment without a medicine names none: choose a bath, medicated '
                                             'feed, injection or dip as the method.')})
    if medicine is None:
        if reason == TreatmentReason.VACCINATION:
            raise ValidationError({'reason': _('A vaccination is given with a vaccine.')})
        return
    medicine = Medicine.all_objects.get(pk=medicine.pk)
    given = replaced is not None and replaced.medicine_id == medicine.pk      # it was given: its correction may say so
    if (medicine.is_deleted or medicine.status != Medicine.Status.ACTIVE) and not given:
        raise ValidationError({'medicine': _('%(medicine)s is inactive: a new treatment takes an active medicine.')
                               % {'medicine': medicine}})
    if method != medicine.administration:
        raise ValidationError({'method': _('%(medicine)s is given as %(administration)s.') % {
            'medicine': medicine, 'administration': lower(medicine.get_administration_display())}})
    if medicine.is_vaccine != (reason == TreatmentReason.VACCINATION):
        raise ValidationError({'reason': _('A vaccine is given as a vaccination, and a vaccination with a vaccine.')})


def _check_event(event, units, day):
    """The health event a treatment names: live, of the site of its units, not dated after it. Its edit asks the same from
    the other side (`event_named`). Read under its lock, so an event being voided or moved is not named (HLT-V4)."""
    event = locked_event(event)
    site_ids = {unit.production_department.site_id for unit in units}
    if event.is_deleted or site_ids != {event.site_id}:
        raise ValidationError({'health_event': _('Choose a health event of the site of these units.')})
    if event.date > day:
        raise ValidationError({'health_event': _('The health event is dated %(date)s, after this treatment.') % {
            'date': shown_date(event.date)}})


# ---- treatments ---------------------------------------------------------------------------------------
@dataclass
class TreatmentHandling:
    """What a treatment's dialog asks before it is saved, as one: the handling check over its units
    (farm.handling.check.assess for each: the fast) and what else the law asks of it (`reported`: LeftOutOfLiceReport,
    farm.health.chitin's); the warnings, the notes (named by unit when there are several) and one fingerprint for the
    form's box. The fast protects fish: going on past it is stored and logged as critical; a report's warning is logged
    with the entry. What the treatment does to the withdrawals (harvests already recorded inside the one it creates) is
    the withdrawal guard's, asked through its own box (farm.health.withdrawal.guarded)."""
    assessments: list = field(default_factory=list)
    reported: list = field(default_factory=list)
    paperwork: list = field(default_factory=list)
    said: list = field(default_factory=list)        # said and never asked: a treatment for sea lice away from the sea

    @property
    def handling_warnings(self):
        return [warning for assessment in self.assessments for warning in assessment.warnings]

    @property
    def warnings(self):
        return self.handling_warnings + self.reported + self.paperwork

    @property
    def notes(self):
        if len(self.assessments) == 1:
            return [*self.said, *self.assessments[0].notes]
        return self.said + [f'{assessment.unit.code}: {note}' for assessment in self.assessments for note in assessment.notes]

    @property
    def fingerprint(self):
        keys = [f'{assessment.unit.pk}:{assessment.fingerprint}' for assessment in self.assessments
                if assessment.warnings] + [found.key() for found in self.reported + self.paperwork]
        return hashlib.sha256('|'.join(keys).encode()).hexdigest()[:20] if keys else ''

    def messages(self):
        return [warning.message() for warning in self.warnings]

    @property
    def second_person(self):
        """Why these warnings cannot be gone past by a tick, or '' (check.needs_second_person, as an Assessment says it):
        the handling panel of either look asks it of every handling check it draws."""
        return check.second_person_text() if check.needs_second_person(self) else ''


@dataclass(frozen=True)
class LeftOutOfLiceReport:
    """A sea-lice medicine given for another reason (farm.health.lice.left_out_of_lice_report): the weekly sea-lice report
    will not list the treatment. A warning of the treatment's dialog, never a refusal (hydrogen peroxide is also an AGD
    treatment)."""
    medicine: Medicine
    reason: str

    warning = ''                             # not a handling warning: nothing is stored but the log entry
    critical = False                         # right sometimes: the entry is an ordinary one

    def key(self):
        return f'lice_report:{self.medicine.pk}:{self.reason}'

    def message(self):
        return _('%(medicine)s is a sea-lice medicine, given here for “%(reason)s”: the weekly sea-lice report to '
                 'Mattilsynet lists only the treatments for sea lice, so this one will not be in it.') % {
            'medicine': self.medicine, 'reason': TreatmentReason(self.reason).label}


def not_at_sea(site):
    """What a sea-lice count, or a treatment for sea lice, on a site that is not at sea says (10-G5): nothing is refused,
    the wrong unit or a site set up as the wrong type is seen."""
    return _('%(site)s is not a sea site (%(type)s): sea lice live in sea water, and its counts are in no weekly average '
             'and no sea-lice report. Is it the right unit, and is the site’s type right?') % {
        'site': site.name, 'type': site.get_type_display()}


@dataclass(frozen=True)
class MissingPaperwork:
    """A detail of a treatment's medicine record that is not said (farm.health.read.missing_details;
    plan/medicine-stock/SPEC.md 4.1, 5.9; H1; LAW-6): the source, who supplied a medicine brought for the treatment, the
    amount used, the prescriber, the prescription's number or its withdrawal. A warning gone past with the dialog's box, never a
    refusal: the treatment is saved (its withdrawal counts), its log entry is critical, and it is marked until Complete
    the paperwork fills the detail (farm.health.read.missing_paperwork)."""
    field: str                              # one of farm.models.health.PAPERWORK_FIELDS
    medicine: Medicine

    warning = ''                             # not a handling warning: nothing is stored but the log entry

    def key(self):
        return f'paperwork:{self.field}:{self.medicine.pk}'

    def message(self):
        if self.field == 'medicine_source':
            return _('Where the medicine came from is not said: the treatment is saved and marked until it is '
                     'completed.')
        if self.field == 'outside_supplier':
            return _('Who supplied it is not said: the treatment is saved and marked until it is completed.')
        if self.field == 'amount_value':
            return _('The amount used is not said, and the medicine record must hold it: the treatment is saved and '
                     'marked until it is completed.')
        if self.field == 'prescribed_by':
            return _('%(medicine)s is prescription only, and who prescribed it is not said: the treatment is saved and '
                     'marked until it is completed.') % {'medicine': self.medicine}
        if self.field == 'withdrawal_degree_days':
            return _('%(medicine)s is prescription only, and the withdrawal on the prescription is not said: only the '
                     'product’s is counted, which may be shorter. The treatment is saved and marked until it is '
                     'completed.') % {'medicine': self.medicine}
        return _('%(medicine)s is prescription only, and the prescription’s number is not said: the treatment is saved '
                 'and marked until it is completed.') % {'medicine': self.medicine}


@dataclass(frozen=True)
class OffTheProductText:
    """A dose or a length other than the product text's (farm.health.product_text): asked as it is entered, because a figure
    typed wrong and a prescription off the text look the same, and said with what it does to the withdrawal."""
    rule: object                             # the course's Rule, of one withdrawal row

    warning = ''                             # not a handling warning: nothing is stored but the log entry
    critical = False                         # a vet may prescribe it: the withdrawal counts it

    def key(self):
        course = self.rule.treatment
        return f'off_text:{self.rule.row.pk}:{course.dose_value}:{course.dose_unit}:{":".join(self.rule.off)}:{self.rule.degree_days}'

    def message(self):
        return ' '.join([*self.rule.said(), _('The withdrawal counted is %(rule)s. Is it what the prescription says?') % {
            'rule': self.rule.text()}])


def product_text_asked(units, course):
    """(what a course of `units` given otherwise than its product text says asks, [what could not be compared]): by the
    medicine's withdrawal row of every species that was in the units on its days."""
    if course.medicine_id is None or course.start_date is None or not units:
        return [], []
    last = max(course.start_date, course.end_date or course.start_date)
    course.end_date = last
    with sealing.system('the species in the treated units: which withdrawal rows a course is held by'):
        met = stock_read.Spans().met([unit.pk for unit in units], course.start_date, last)
        species = {batch.species_id for batch in stock_read.batches_of(met).values()}
        rows = list(MedicineWithdrawal.objects.filter(medicine=course.medicine_id))
    found = {row.pk: row for row in (withdrawal.row_for(rows, each) for each in species or {None}) if row is not None}
    rules = [withdrawal.Rule.of(row, None, course) for _pk, row in sorted(found.items())]
    return ([OffTheProductText(rule) for rule in rules if rule.off],
            list(dict.fromkeys(filter(None, (rule.not_compared() for rule in rules)))))


def paperwork(units, last_day, medicine, source, supplier, amount=None, prescribed_by='', prescription_ref='',
              prescribed_withdrawal=False):
    """[MissingPaperwork] of a treatment with `medicine` to `last_day`, by the one rule of what is missing
    (farm.health.read.missing_details, which the treatment's marker reads too)."""
    over = last_day is None or last_day <= _today(units)
    return [MissingPaperwork(name, medicine) for name in health_read.missing_details(
        medicine, source, supplier, amount, prescribed_by, prescription_ref, prescribed_withdrawal, over=over)]


def handling(units, day, method, medicine=None, reason=None, source='', supplier=None, last_day=None, amount=None,
             prescribed_by='', prescription_ref='', partial_reason='', amount_unit='', dose_value=None, dose_unit='',
             without=None, bath_minutes=None, prescribed_degree_days=None, prescribed_days=None, sampled_for=''):
    """What a treatment of `units` from `day` to `last_day` with `medicine` for `reason` asks before it is saved
    (TreatmentHandling): a first day longer ago than other records may be dated (farm.health.late), the fast before it (nothing for medicated feed, which is the feeding itself), whether the weekly
    sea-lice report leaves it out, a chitin synthesis inhibitor used again too soon or too near a shrimp field
    (farm.health.chitin), the same substance given to the same fish again (farm.health.repeated), the other cages of the site when sea lice are treated in some (farm.health.partial;
    `partial_reason`: why they are left out), an amount far from what its dose gives (farm.health.dose, which says what it
    cannot compare), a dose or a length other than the product text's (`OffTheProductText`), and what its medicine record does
    not say (`paperwork`: where the medicine came from, the amount, the prescription and its withdrawal); no fast before a day is chosen. `without`: the id of the treatment it is entered in place of, which counts
    no more among the site's. `sampled_for`: the sedative of fish taken out for a sample (`sampled`): no fast is asked for, since the unit
    itself is not treated, and what its medicine record lacks is said, not asked: that dialog has no place for it, and the treatment
    stays marked until it is completed."""
    units = sorted(units, key=lambda unit: unit.code)
    reported = late.asked(units, day)
    if reason and lice.left_out_of_lice_report(medicine, reason):
        reported.append(LeftOutOfLiceReport(medicine, reason))
    if method in MEDICINAL:
        reported += chitin.asked(units, day, last_day, medicine, without)
        reported += repeated.asked(units, day, last_day, medicine, without)
    reported += partial.asked(units, day, reason, medicine, partial_reason, without)
    missing = paperwork(units, last_day, medicine if method in MEDICINAL else None, source, supplier, amount,
                        prescribed_by, prescription_ref, prescribed_degree_days is not None or prescribed_days is not None)
    away = {unit.production_department.site for unit in units} if reason == TreatmentReason.SEA_LICE else ()
    said = [not_at_sea(site) for site in sorted(away, key=str) if not lice.at_sea(site)]
    off, unchecked = dose.compare(units, day, last_day, method, medicine, dose_value, dose_unit, amount, amount_unit)
    reported += [off] if off is not None else []
    said += [unchecked] if unchecked else []
    if day is not None and units and day > earliest_today(units):
        said.append(_('Planned: it begins on %(date)s. The fast is checked as the fish were fed until now, and not again on that day.') % {
            'date': shown_date(day)})
    if method in MEDICINAL:
        course = Treatment(method=method, medicine=medicine, start_date=day, end_date=last_day or day,
                           dose_value=dose_value, dose_unit=dose_unit or '', bath_minutes=bath_minutes,
                           withdrawal_degree_days=prescribed_degree_days, withdrawal_days=prescribed_days)
        asks, unknown = product_text_asked(units, course)
        reported += asks
        said += unknown
    if sampled_for:
        if missing:
            said.append(_('Where the medicine came from, the amount and the prescription are written on Treatments afterwards: the '
                          'treatment is marked there until they are.'))
        return TreatmentHandling(reported=reported, said=said)
    if day is None or not units or method == TreatmentMethod.IN_FEED:
        return TreatmentHandling(reported=reported, paperwork=missing, said=said)
    return TreatmentHandling([check.assess(HandlingKind.TREATMENT, unit, day) for unit in units], reported, missing, said)


def _lock_fish(unit_ids, first):
    """The fish of the units from `first` on, locked as a harvest locks them (farm.stock.services.lock_fish: batches,
    then units, then the batches read again under the unit locks), so a treatment and a harvest of the same fish take
    turns and the withdrawal guard sees every harvest committed before it. Returns (the units, the batch ids)."""
    units, batch_ids = lock_fish(unit_ids, first)
    return list(units.values()), batch_ids


def _today(units):
    return earliest_today(units)


# What a health write is told of a unit whose fish data the person may not read today, or of a record dated where they
# may not read it (farm.stock.services.refuse_withheld, the guard of every fish write: core-fixes-6 A1); nothing of the
# record's day, its fish or its work.
WITHHELD = gettext_lazy('A unit of this record is in confidential work whose fish data is not shared with you: you '
                        'cannot record or void its health records.')


ENTERED_ONCE = gettext_lazy('A treatment is entered again in place of one recorded here, once.')


def _units_of(treatment_id):
    """The ids of the units of a stored treatment, as stored (the guard reads them as stored: refuse_withheld)."""
    return list(Treatment.units.through.objects.filter(treatment_id=treatment_id).values_list('tank_id', flat=True))


# The rights of the health records (farm/health/views.py asks the same); each writer below asks its own here too (the
# data-layering audit, L-6).
TREATMENTS = {'view': 'farm.view_treatment', 'add': 'farm.add_treatment', 'change': 'farm.change_treatment',
              'delete': 'farm.delete_treatment'}
COUNTS = {'view': 'farm.view_licecount', 'add': 'farm.add_licecount', 'delete': 'farm.delete_licecount'}
EVENTS = {'view': 'farm.view_healthevent', 'add': 'farm.add_healthevent', 'delete': 'farm.delete_healthevent'}


def record_treatment(user, *, units, method, reason, start_date, end_date, medicine=None, dose_value=None,
                     dose_unit='', amount_value=None, amount_unit='', bath_minutes=None, prescribed_by='',
                     prescription_ref='', vet=None, health_event=None, notes='', handling_ack=None, token=None,
                     withdrawal_ack=None, medicine_source='', outside_supplier=None, outside_lots='',
                     outside_reference='', partial_reason='', replaces=None, void_reason='', withdrawal_degree_days=None,
                     withdrawal_days=None, sampled_for=''):
    """A course given to the fish of `units` from `start_date` to `end_date` (see the module's rules);
    `handling_ack` is the fingerprint of the warnings the person went on past (the fast, the lice report, the paperwork:
    the amount, the prescription and where the medicine came from: `medicine_source`, and for one brought for the treatment
    `outside_supplier`, `outside_lots`, `outside_reference`; sea lice treated in some of the site's cages only:
    `partial_reason`). `withdrawal_degree_days`, `withdrawal_days`: the withdrawal the prescription gives; the longer of it and
    the product's holds the fish. The withdrawal it creates goes through the withdrawal guard (harvests already recorded inside it
    are asked about).
    `replaces`: the treatment it is entered again in place of, corrected, once (the suggestions, C5). A voided one is only
    named. A live one is voided here, for `void_reason`, in the same write: the guard sees the two as one change, so the fish
    are held without a gap and only what the correction itself does to a withdrawal is asked about. `sampled_for`: the sample whose fish it sedated (`sampled`)."""
    access.require(user, TREATMENTS['add'])
    if not units:
        raise ValidationError({'units': _('Choose the units that were treated.')})
    if len({unit.pk for unit in units}) != len(units):
        raise ValidationError({'units': _('Each unit can be listed once.')})
    with transaction.atomic():
        # first, before anything of its days is read: "… holds no fish on …" and the fast of a day inside a cell the
        # person may not read are the cell's (core-fixes-6 A1)
        # `own`: the seal's other parent, the batch a medicine came with, is of a record with no units (HLT-2)
        refuse_withheld(user, [unit.pk for unit in units], dated=(Treatment, (start_date, end_date)), message=WITHHELD,
                        own=True)
        replaced, locked_units, every, batch_ids = _in_place_of(user, replaces, [unit.pk for unit in units], start_date)
        _already(Treatment, token)
        _enterable(replaced)
        for unit in locked_units:
            if unit.is_deleted:
                raise ValidationError({'units': _('%(unit)s is deleted.') % {'unit': unit.code}})
        if len({_site_key(unit) for unit in locked_units}) > 1:
            raise ValidationError({'units': _('A treatment is of the units of one site: record one for each site.')})
        _check_first_day(start_date, locked_units)
        _check_last_day(start_date, end_date, locked_units)
        _check_medicine(method, reason, medicine, replaced)
        if method == TreatmentMethod.OTHER or reason == TreatmentReason.OTHER:
            if not notes.strip():
                raise ValidationError({'notes': _('Say what it was: the method or the reason is “other”.')})
        if bath_minutes is not None and method not in BATHS:
            raise ValidationError({'bath_minutes': _('Only a bath, a dip or a freshwater bath has a bath time.')})
        if health_event is not None:
            _check_event(health_event, locked_units, start_date)
        for unit in sorted(locked_units, key=lambda item: item.code):
            if not _has_fish(unit, start_date, 'treatment'):
                raise ValidationError({'units': _no_fish(unit, start_date)})
        outside = {'outside_supplier': outside_supplier, 'outside_lots': outside_lots.strip(),
                   'outside_reference': outside_reference.strip()}
        refused = source_errors(method, medicine_source, amount_value, amount_unit, outside)
        if refused:
            raise ValidationError(refused)
        checked = handling(locked_units, start_date, method, medicine, reason, medicine_source, outside_supplier,
                           last_day=end_date, amount=amount_value, prescribed_by=prescribed_by,
                           prescription_ref=prescription_ref, partial_reason=partial_reason, amount_unit=amount_unit,
                           dose_value=dose_value, dose_unit=dose_unit, without=replaced.pk if replaced else None,
                           bath_minutes=bath_minutes, prescribed_degree_days=withdrawal_degree_days,
                           prescribed_days=withdrawal_days, sampled_for=sampled_for)
        check.require_acknowledged(checked, handling_ack, user=user)

        def write():
            if replaced is not None and not replaced.is_deleted:
                _void_for(user, replaced, void_reason)
            treatment = Treatment(
                method=method, medicine=medicine, reason=reason, sampled_for=sampled_for, start_date=start_date,
                end_date=end_date, dose_value=dose_value, dose_unit=dose_unit, amount_value=amount_value, amount_unit=amount_unit,
                bath_minutes=bath_minutes, prescribed_by=prescribed_by.strip(), prescription_ref=prescription_ref.strip(),
                withdrawal_degree_days=withdrawal_degree_days, withdrawal_days=withdrawal_days,
                vet=vet, health_event=health_event, medicine_source=medicine_source, **outside,
                partial_reason=partial_reason.strip(), notes=notes.strip(), replaces=replaced,
                created_by=user, updated_by=user)
            treatment.full_clean()
            treatment.save()
            if token is not None:
                EntryKey.note(token, treatment)
            treatment.units.set(locked_units)
            if replaced is not None:
                courses.carry(user, replaced, treatment)
                effect.carry(user, replaced, treatment)
                prescriptions.carry(user, replaced, treatment)
                _carry_floors(user, replaced, treatment)
            for assessment in checked.assessments:
                if assessment.warnings:
                    check.acknowledge(treatment, assessment)
            with audit.source_language():
                values = audit.snapshot(treatment, TREATMENT_FIELDS)
                critical = _acknowledged(values, checked)
                if replaced is not None:
                    values[str(_('Entered again in place of'))] = treatment_label(replaced)
                audit.record_create(user, treatment, values, label=treatment_label(treatment, locked_units),
                                    severity=AuditLog.Severity.CRITICAL if critical else AuditLog.Severity.NORMAL)
            return treatment

        return withdrawal.guarded(user, batch_ids, _today(every), write, seen=withdrawal_ack)


def sedatives():
    """The medicines fish can be sedated with for a sample."""
    return Medicine.objects.filter(status=Medicine.Status.ACTIVE, kind=MedicineKind.ANAESTHETIC)


def sedation_asks(unit, day, medicine, sampled_for):
    """What the sedation of a sample says and asks before it is saved (`handling`)."""
    return handling([unit], day, medicine.administration, medicine, TreatmentReason.SEDATION, last_day=day, sampled_for=sampled_for)


def sampled(user, write, *, unit, day, medicine, sampled_for, handling_ack=None, withdrawal_ack=None):
    """(the record, the treatment or None): `write(withdrawal_ack)`, the record of a sample of a unit's fish (a sea-lice count, a
    weighing), and the treatment that the sedative they were given is (the vet's finding 14 of 02.01.2027), both or neither. The
    fish go back among the others, so the whole unit waits out the sedative's withdrawal, as after any treatment of it. The
    sedation is written first: it locks the fish as every write does, before the count locks its unit. One with the same medicine
    recorded there that day already (the fish counted were weighed too) is not recorded again."""
    if medicine is None:
        return write(withdrawal_ack), None
    if not user.has_perm(TREATMENTS['add']):
        raise ValidationError({'medicine': _('A sedation is recorded as a treatment, and you may not record treatments: ask somebody who '
                                             'may to record it, and save this without it.')})
    with transaction.atomic():
        _lock_fish([unit.pk], day)
        given = Treatment.objects.filter(units=unit, medicine=medicine, reason=TreatmentReason.SEDATION, start_date__lte=day,
                                         end_date__gte=day, before_batch=None)
        if given.exists():
            return write(withdrawal_ack), None
        treatment = record_treatment(
            user, units=[unit], method=medicine.administration, medicine=medicine, reason=TreatmentReason.SEDATION, start_date=day,
            end_date=day, sampled_for=sampled_for, handling_ack=handling_ack, withdrawal_ack=withdrawal_ack)
        return write(None), treatment


def sedation_said(treatment):
    """What the save of a sample says of the sedation it recorded: what holds the fish now, and until when."""
    [reached] = withdrawal.of_treatments([treatment]).values()
    return ' '.join([_('Recorded on Treatments: %(medicine)s, %(why)s.') % {'medicine': treatment.medicine, 'why': lower(treatment.why)},
                     *(f'{each.code}: {registry.held_until(each.withdrawal.until, each.withdrawal.estimated)}.' for each in reached
                       if each.withdrawal is not None)])


def _in_place_of(user, replaces, unit_ids, first):
    """(the treatment `replaces` names, locked, or None; the units of `unit_ids`; those and the units of the replaced one; the
    batches): the fish of both treatments are locked together, batches, units and then the treatment, and a treatment the person
    may not read is refused first."""
    if replaces is None:
        units, batch_ids = _lock_fish(unit_ids, first)
        return None, units, units, batch_ids
    refuse_withheld(user, _units_of(replaces.pk), [(Treatment, [replaces.pk])], message=WITHHELD, own=True)
    began = Treatment.all_objects.filter(pk=replaces.pk).values_list('start_date', flat=True).first()
    units, batch_ids = _lock_fish(sorted({*unit_ids, *courses.units_of([replaces.pk])}), min(first, began or first))
    replaced = (Treatment.all_objects.select_for_update(of=('self',)).select_related('medicine').filter(pk=replaces.pk).first())
    if replaced is None:
        raise ValidationError({NON_FIELD_ERRORS: ENTERED_ONCE})
    return replaced, [unit for unit in units if unit.pk in set(unit_ids)], units, batch_ids


def _enterable(replaced):
    if replaced is not None and (replaced.before_batch_id is not None
                                 or health_read.entered_again([replaced.pk]).exists()):
        raise ValidationError({NON_FIELD_ERRORS: ENTERED_ONCE})


def _void_for(user, treatment, reason):
    """The void of a live treatment that is entered again corrected in the same write: by the rules of a void of its own (its
    right, its reason, the farm's window, the takings that hold it)."""
    access.require(user, TREATMENTS['delete'])
    if not reason.strip():
        raise ValidationError({'void_reason': _('Say what was wrong: the treatment recorded before is voided with it.')})
    _takings_hold(treatment)
    units = list(treatment.units.select_related('production_department__site'))
    voided(user, treatment, reason, sites_of(units), treatment_label(treatment, units), day=late.counted_from(treatment))


def _acknowledged(values, checked):
    """Adds the warnings gone past to the log entry's values, in English; whether there were handling or paperwork
    warnings among them, or a course the law does not allow yet (the entry is then critical: H1, a treatment saved past
    missing paperwork)."""
    handling_warnings = checked.handling_warnings
    if handling_warnings:
        # stored with the records the words name (a fast's feeding), said to each reader when read (core.audit.sealed)
        values[str(gettext_lazy('Handling warnings acknowledged'))] = audit.sealed(
            lambda: ' '.join(warning.message() for warning in checked.handling_warnings))
    if checked.reported:
        # a course of a chitin synthesis inhibitor named in the words (farm.health.chitin) is said to who may read it; a cage
        # of confidential work (farm.health.partial) to nobody
        words = audit.sealed(lambda: ' '.join(getattr(warning, 'logged', warning.message)() for warning in checked.reported))
        values[str(gettext_lazy('Warnings acknowledged'))] = words if words[audit.SEALED] else words['words']
    if checked.paperwork:
        values[str(gettext_lazy('Paperwork warnings acknowledged'))] = ' '.join(
            warning.message() for warning in checked.paperwork)
    return bool(handling_warnings or checked.paperwork or any(warning.critical for warning in checked.reported))


def taken_said(takings, each):
    """What a treatment took from the store, in the person's words (SPEC 4.4, 4.5): (its total, its unit, each taking
    said by `each`, a text with %(lot)s, %(date)s and %(location)s, joined); `takings`: farm.health.store.Taking."""
    from farm.templatetags.feeding import amount
    total = sum((taking.quantity for taking in takings), Decimal(0))
    unit = str(AmountUnit(health_read.STORE_UNITS[takings[0].unit]).label)
    said = '; '.join(each % {'lot': taking.lot or '-', 'date': shown_date(taking.day), 'location': taking.location}
                     for taking in takings)
    return amount(total), unit, said


def _not_before_they_came(treatment):
    """What fish were given before they came is an answer about their batch: its day and its details are not changed here,
    it is voided and answered again."""
    if treatment.before_batch_id is not None:
        raise ValidationError({NON_FIELD_ERRORS: _('This was given before the fish came: void it, and answer the question '
                                                   'again in the batch’s details.')})


def _takings_hold(treatment, end_date=None):
    """A store treatment's live takings hold it (SPEC 4.4, 5.8): it is not voided while one exists, nor its last day
    (`end_date`) moved before one; void the issue first. Read under the treatment's lock, as the system (a taking the
    person may not see holds it too). With no store registered the answer is unknown: refused, never "nothing taken"."""
    if treatment.medicine_source != MedicineSource.STORE:
        return
    try:
        days = store.provider().live_draw_days(treatment.pk)
    except store.StoreUnavailable as error:
        raise ValidationError({NON_FIELD_ERRORS: str(error)}) from None
    if end_date is not None:
        later = [day for day in days if day > end_date]
        if later:
            raise ValidationError({'end_date': _(
                'Medicine was taken from the store for this treatment on %(date)s, after the new last day: void that '
                'issue first (Operations › Storage › Movements).') % {'date': shown_date(max(later))}})
        return
    if days:
        takings = store.provider().draws_of([treatment.pk]).get(treatment.pk, [])
        if not takings:
            raise ValidationError({NON_FIELD_ERRORS: _(
                'This treatment took medicine from the store: void that issue first (Operations › Storage › '
                'Movements), then the treatment.')})
        shown, unit, said = taken_said(takings, _('lot %(lot)s on %(date)s in %(location)s'))
        raise ValidationError({NON_FIELD_ERRORS: _(
            'This treatment took %(amount)s %(unit)s of %(medicine)s from the store (%(takings)s): void that issue '
            'first (Operations › Storage › Movements), then the treatment.') % {
            'amount': shown, 'unit': unit, 'medicine': treatment.medicine, 'takings': said}})


def _treatment_fish(treatment_id, first):
    """Locks the fish of the units a stored treatment was given in, those it went on in after a move among them (_lock_fish), before
    the treatment itself."""
    return _lock_fish(sorted(courses.units_of([treatment_id])), first)


def change_last_day(user, treatment, end_date, withdrawal_ack=None):
    """The course ended on another day than planned, or goes on longer: the withdrawal counts from the new
    last day. Logged with the old and new day; refused for a voided treatment, and outside the backdating
    window (neither the old nor the new last day may be older than it, unless it was recorded inside it: farm.health.late). Through the withdrawal guard: a longer
    withdrawal that reaches over a harvest already recorded, or a shorter one that frees fish held today, is asked
    about. The units and their batches are locked first, as a harvest locks them.
    The day said while it is asked whether the course was given as planned (the suggestions, A8; read.last_day_open) is the
    answer, kept with who and when: the planned day itself, however old by then (it moves nothing), or the day it was really
    last given. A day still to come takes an answer back: it is asked again on that day."""
    access.require(user, TREATMENTS['change'])
    with transaction.atomic():
        start = Treatment.all_objects.filter(pk=treatment.pk).values_list('start_date', flat=True).first()
        refuse_withheld(user, _units_of(treatment.pk), [(Treatment, [treatment.pk])], message=WITHHELD,
                        dated=(Treatment, (start or end_date, end_date)), own=True)
        _units, batch_ids = _treatment_fish(treatment.pk, start or end_date)
        treatment = Treatment.all_objects.select_for_update(of=('self',)).get(pk=treatment.pk)
        units = list(treatment.units.select_related('production_department__site'))
        if treatment.is_deleted:
            raise ValidationError({NON_FIELD_ERRORS: _('This treatment is voided.')})
        _not_before_they_came(treatment)
        _takings_hold(treatment, end_date)
        _check_last_day(treatment.start_date, end_date, units)
        as_planned = end_date == treatment.end_date
        if as_planned and not health_read.last_day_open(treatment):
            return treatment
        first = max(earliest(unit) for unit in units)
        if not as_planned and min(end_date, treatment.end_date) < first > late.recorded_day(treatment):
            raise ValidationError({'end_date': _('A last day older than %(date)s cannot be changed.') % {
                'date': shown_date(first)}})

        def write():
            with audit.source_language():
                given = end_date <= earliest_today(units)
                # the planned day confirmed is logged as that, and an answer taken back; another day said is that change
                said = (['end_date', 'end_confirmed_at'] if as_planned or (treatment.end_confirmed_at and not given)
                        else ['end_date'])
                before = audit.snapshot(treatment, said)
                treatment.end_date = end_date
                treatment.end_confirmed_at = timezone.now() if given else None
                treatment.end_confirmed_by = user if given else None
                treatment.updated_by = user
                treatment.version += 1
                treatment.save(update_fields=['end_date', 'end_confirmed_at', 'end_confirmed_by', 'updated_by', 'version',
                                              'updated_at'])
                audit.record_update(user, treatment, before, audit.snapshot(treatment, said),
                                    label=treatment_label(treatment, units))
            return treatment

        return withdrawal.guarded(user, batch_ids, _today(units), write, seen=withdrawal_ack)


def void_treatment(user, treatment, reason, withdrawal_ack=None):
    """The undo: the treatment stops counting, with its reason, and its withdrawal with it: through the withdrawal guard
    (fish held today that it frees, and the medicated feedings it covered, now of unknown end, are asked about)."""
    access.require(user, TREATMENTS['delete'])
    with transaction.atomic():
        start = Treatment.all_objects.filter(pk=treatment.pk).values_list('start_date', flat=True).first()
        refuse_withheld(user, _units_of(treatment.pk), [(Treatment, [treatment.pk])], message=WITHHELD)
        _units, batch_ids = _treatment_fish(treatment.pk, start)
        treatment = (Treatment.all_objects.select_for_update(of=('self',)).select_related('medicine')
                     .get(pk=treatment.pk))
        units = list(treatment.units.select_related('production_department__site'))
        if not treatment.is_deleted:
            _takings_hold(treatment)

        def write():
            if treatment.before_batch_id is None:
                voided(user, treatment, reason, sites_of(units), treatment_label(treatment, units), day=late.counted_from(treatment))
            else:                                     # an answer about the fish, corrected whenever it is found wrong
                voided(user, treatment, reason, (), arrival.label(treatment))
                arrival.reopened(user, treatment.before_batch)
            return treatment

        return withdrawal.guarded(user, batch_ids, _today(units), write, seen=withdrawal_ack)


def complete_paperwork(user, treatment, *, medicine_source='', outside_supplier=None, outside_lots='',
                       outside_reference='', amount_value=None, amount_unit='', prescribed_by='', prescription_ref='',
                       withdrawal_degree_days=None, withdrawal_days=None, dose_ack=False, withdrawal_ack=None):
    """Complete the paperwork (plan/medicine-stock/SPEC.md 4.7; N1; LAW-6): the details of a treatment's medicine record
    (where the medicine came from, the amount used, the prescription and its withdrawal) that were not said when it was saved past their
    warning, or not known before its course was over, filled in later with Treatments: Edit. It fills empty
    fields only: the source is set only from blank, and a value already recorded is never changed nor cleared (void the
    treatment and record it again), so no taking from the store ends on a treatment whose source is not the store. The
    completed record is held to the same rules as a new one (source_errors), and an amount far from what the dose gives is
    asked about as there (`dose_ack`, the person's tick; the log entry is then critical). Refused for a voided treatment; logged
    with the old and new values. It goes through the withdrawal guard as every write of a treatment does: the prescription's
    withdrawal can hold the fish longer, and a harvest recorded since may then lie inside it."""
    access.require(user, TREATMENTS['change'])
    given = {'medicine_source': medicine_source or '', 'outside_supplier': outside_supplier,
             'outside_lots': (outside_lots or '').strip(), 'outside_reference': (outside_reference or '').strip(),
             'amount_value': amount_value, 'amount_unit': amount_unit or '',
             'prescribed_by': (prescribed_by or '').strip(), 'prescription_ref': (prescription_ref or '').strip(),
             'withdrawal_degree_days': withdrawal_degree_days, 'withdrawal_days': withdrawal_days}
    with transaction.atomic():
        start = Treatment.all_objects.filter(pk=treatment.pk).values_list('start_date', flat=True).first()
        refuse_withheld(user, _units_of(treatment.pk), [(Treatment, [treatment.pk])], message=WITHHELD)
        _units, batch_ids = _treatment_fish(treatment.pk, start)
        treatment = Treatment.all_objects.select_for_update(of=('self',)).get(pk=treatment.pk)
        units = list(treatment.units.select_related('production_department__site'))
        if treatment.is_deleted:
            raise ValidationError({NON_FIELD_ERRORS: _('This treatment is voided.')})
        _not_before_they_came(treatment)
        changes = {}
        for name, value in given.items():
            if value in (None, ''):
                continue
            stored = getattr(treatment, name)
            if stored in (None, ''):
                changes[name] = value
            elif stored != value:
                raise ValidationError({name: _('%(field)s is already recorded: a treatment’s recorded details are not '
                                               'changed; void it and record it again.') % {
                    'field': capfirst(Treatment._meta.get_field(name).verbose_name)}})
        as_completed = {name: changes.get(name, getattr(treatment, name)) for name in PAPERWORK_FIELDS}
        amount, unit = as_completed['amount_value'], as_completed['amount_unit']
        refused = source_errors(treatment.method, as_completed['medicine_source'], amount, unit,
                                {name: as_completed[name] for name in OUTSIDE_FIELDS})
        if (amount is None) != (not unit):
            refused.setdefault('amount_value' if amount is None else 'amount_unit',
                               _('An amount needs its unit, and a unit its amount.'))
        if refused:
            raise ValidationError(refused)
        if not changes:
            return treatment
        off = dose.of(treatment, amount, unit)[0] if 'amount_value' in changes else None
        if off is not None and not dose_ack:
            raise ValidationError({'dose_ack': off.message()})

        def write():
            with audit.source_language():
                before = audit.snapshot(treatment, list(PAPERWORK_FIELDS))
                for name, value in changes.items():
                    setattr(treatment, name, value)
                treatment.clean_fields(exclude=[each.name for each in Treatment._meta.fields if each.name not in changes])
                treatment.updated_by = user
                treatment.version += 1
                treatment.save(update_fields=[*changes, 'updated_by', 'version', 'updated_at'])
                after = audit.snapshot(treatment, list(PAPERWORK_FIELDS))
                if off is not None:
                    after[str(gettext_lazy('Warnings acknowledged'))] = off.message()
                audit.record_update(user, treatment, before, after, label=treatment_label(treatment, units),
                                    severity=AuditLog.Severity.CRITICAL if off is not None else AuditLog.Severity.NORMAL)
            return treatment

        return withdrawal.guarded(user, batch_ids, _today(units), write, seen=withdrawal_ack)


# ---- sea-lice counts ----------------------------------------------------------------------------------
def record_lice_count(user, *, unit, day, fish_counted, adult_females, mobile, attached, notes='', token=None):
    """The lice found on the fish examined in `unit` on `day`, in total per stage. The unit holds fish that
    day; one live count per unit and day (a correction is a void and a new count)."""
    access.require(user, COUNTS['add'])
    with transaction.atomic():
        # first, before anything of the day is read (core-fixes-6 A1)
        refuse_withheld(user, [unit.pk], dated=(LiceCount, day), message=WITHHELD)
        unit = locked(Tank, {unit.pk})[unit.pk]
        _already(LiceCount, token)
        if unit.is_deleted:
            raise ValidationError({'unit': _('%(unit)s is deleted.') % {'unit': unit.code}})
        check_date(day, [unit])
        if not _has_fish(unit, day, 'lice_count'):
            raise ValidationError({'date': _no_fish(unit, day)})
        if LiceCount.objects.filter(unit=unit, date=day).exists():
            raise ValidationError({'date': _('%(unit)s already has a count on %(date)s: void it first to correct '
                                             'it.') % {'unit': unit.code, 'date': shown_date(day)}})
        count = LiceCount(unit=unit, date=day, fish_counted=fish_counted, adult_females=adult_females, mobile=mobile,
                          attached=attached, notes=notes.strip(), created_by=user, updated_by=user)
        count.full_clean()
        count.save()
        if token is not None:
            EntryKey.note(token, count)
        with audit.source_language():
            audit.record_create(user, count, audit.snapshot(count, COUNT_FIELDS), label=count_label(count))
        return count


def void_lice_count(user, count, reason):
    access.require(user, COUNTS['delete'])
    with transaction.atomic():
        refuse_withheld(user, [count.unit_id], [(LiceCount, [count.pk])], message=WITHHELD)
        count = (LiceCount.all_objects.select_for_update(of=('self',))
                 .select_related('unit__production_department__site').get(pk=count.pk))
        voided(user, count, reason, sites_of([count.unit]), count_label(count))
        return count


# ---- health events ------------------------------------------------------------------------------------
def void_event(user, event, reason):
    """A health event recorded by mistake stops counting, with its reason. Refused while a live treatment or
    stock operation names it (void or re-record those first), and outside the site's backdating window. Whether one
    names it is read as the system, so a record the person may not read holds the event all the same (a course of a
    trial naming an event of an open tank: read through the sealed managers, it let the void through, REVIEW-1 of
    core-fixes-6a, its fix-round check); how many is said as the person may read them, and with no number when they
    may read none of them (the delete plan's rule, core.softdelete.held)."""
    access.require(user, EVENTS['delete'])
    with transaction.atomic():
        refuse_withheld(user, list(HealthEvent.units.through.objects.filter(healthevent_id=event.pk)
                                   .values_list('tank_id', flat=True)), [(HealthEvent, [event.pk])], message=WITHHELD)
        event = HealthEvent.all_objects.select_for_update(of=('self',)).select_related('site').get(pk=event.pk)
        naming = (stock_read.naming_event(event), Treatment.objects.filter(health_event=event))
        with sealing.system('the void of a health event: every record that names it, as stored'):
            every = sum(rows.count() for rows in naming)
        if every:
            seen = sum(rows.count() for rows in naming)          # as the person
            if not seen:
                raise ValidationError({NON_FIELD_ERRORS: reaches_hidden()})
            raise ValidationError({NON_FIELD_ERRORS: ngettext(
                '%(count)d record names this event (mortality, cull or treatment): void it first.',
                '%(count)d records name this event (mortality, cull or treatment): void them first.',
                seen) % {'count': seen}})
        voided(user, event, reason, [event.site], event_label(event))
        advice.given(user, event)
        return event


def event_named(user, event):
    """The rule of a health event and the live records that name it, asked from the event's side when its day or its units
    change (HLT-7; `_check_event` here and in farm.stock.services ask it when they are recorded): no treatment, mortality
    or cull that names it is dated before it, and it covers the units of the mortalities and culls (a treatment is of its
    site only). Under the event's lock, after the write. Read as the system; a record the person may not read is not
    said, only that it is there."""
    earlier = (Treatment.objects.filter(health_event=event, start_date__lt=event.date).order_by('start_date'),
               stock_read.naming_event(event).filter(date__lt=event.date))
    covered = set(HealthEvent.units.through.objects.filter(healthevent_id=event.pk).values_list('tank_id', flat=True))
    beside = stock_read.units_naming_event(event).exclude(pk__in=covered)

    def held(rows, field, say):
        with sealing.system('a health event against every record that names it, as stored'):
            stored = [rows_.values_list('pk', flat=True).first() for rows_ in rows]
        if not any(stored):
            return
        seen = next(filter(None, (rows_.first() for rows_ in rows)), None)            # as the person
        raise ValidationError({field if seen else NON_FIELD_ERRORS: say(seen) if seen else reaches_hidden()})

    held(earlier, 'date', lambda record: _(
        'A record of %(date)s names this event, so the event is not dated after it: void that record first, or keep the '
        'date.') % {'date': shown_date(record.date)})
    if covered:
        held([beside], 'units', lambda unit: _(
            'A mortality or a cull of %(unit)s names this event: keep %(unit)s ticked, or void that record first.') % {
            'unit': unit.code})


# ---- floors: an end that does not move earlier unasked ---------------------------------------------------
@audit.in_english
def floor_label(floor):
    return f'{treatment_label(floor.treatment)} · {floor.batch.code}'


def _floor(user, treatment, batch_id, not_before, origin, reason, said):
    """One floor, logged as critical with its day, what is `said` beside it and its reason. Inside the withdrawal gate."""
    floor = WithdrawalFloor.objects.create(treatment=treatment, batch_id=batch_id, not_before=not_before, origin=origin,
                                           reason=reason[:500], created_by=user)
    with audit.source_language():
        audit.record(user, AuditLog.Action.CREATE, floor, {
            str(_('Not before')): [None, not_before.isoformat() if not_before else str(_('unknown'))],
            **{str(label): [None, value] for label, value in said.items()},
            str(_('Reason')): [None, reason]}, label=floor_label(floor), severity=AuditLog.Severity.CRITICAL)
    return floor


def _carry_floors(user, replaced, treatment):
    """The live floors of the treatment one is entered in place of go with it, for the batches the new one reaches: a floor is a
    decision about the course (its end is not moved earlier unasked), and only `lift_floor` ends it, never a corrected number.
    Not one whose day has passed (it holds nobody: `set_floors`), nor of a treatment without a medicine (nothing to hold). Read
    as the system: a batch the person may not see keeps its floor too."""
    if treatment.medicine_id is None:
        return
    with sealing.system('the floors of a treatment entered again in its place: each goes on holding its fish'):
        today = _today(list(treatment.units.all()))
        floors = [floor for floor in WithdrawalFloor.objects.filter(treatment=replaced, lifted_at__isnull=True)
                  if floor.holds_on(today)]
        reached = {part.batch.pk for part in withdrawal.of_treatments([treatment])[treatment.pk]} if floors else set()
        for floor in floors:
            if floor.batch_id in reached:
                _floor(user, treatment, floor.batch_id, floor.not_before, floor.origin, floor.reason,
                       {_('Entered again in place of'): treatment_label(replaced)})


def set_floors(moved, origin, reason):
    """A WithdrawalFloor for each Moved of `moved` (farm.health.withdrawal.earlier): the end the withdrawal had (none:
    unknown) stays the earliest day its fish go to food, whatever the days add up to now. Not a write of a person:
    the daily closing of probe days and a landing call it for the ends that would move earlier with nobody there to
    be asked; each is logged as critical, with what moved it (`Moved.why`). Never at a day already past on the clock
    of the course's units (it would hold nobody: REVIEW-2, N-6). Inside the withdrawal gate. Returns the floors."""
    found = []
    with transaction.atomic(), gate.opened('a floor: the end a withdrawal had, kept'):
        for each in moved:
            if each.was is not None and each.was <= _today(list(each.treatment.units.all())):
                continue
            why = f'{reason} {each.why}'.strip()
            now = (str(_('no withdrawal of these fish any more')) if each.now is None
                   else each.now.settled.isoformat() if each.now.settled else str(_('unknown')))
            found.append(_floor(None, each.treatment, each.batch_id, each.was, origin, why, {_('The days counted give'): now}))
    return found


def past_moved(was, now):
    """'' when the end of a withdrawal moved earlier only because days that were projected (not over, or not closed
    yet) are now counted from the water: a projection met the water, and the fish go when the days say (the
    coordinator's decision N-5 of REVIEW-2). Else what moved, said for the floor: the days counted before that count
    higher now ("2026-11-25: 3.00 -> 10.00 °C"); a day that was projected and is now counted at an ASSUMPTION (closed
    with no probe day that counts and nothing else measured: the species' assumed temperature, capped or not, or 0 °C)
    above the projection it replaced, which is not the water (REVIEW-3, R3-3); or that the course no longer reaches the
    fish. `was` and `now`: the withdrawal before and after."""
    if now is None:
        return 'The course no longer reaches these fish.'
    before = was.accrual.values if was.accrual is not None else {}
    after = now.accrual.values if now.accrual is not None else {}
    hows = now.accrual.hows if now.accrual is not None else {}
    projected = was.accrual.projected_at if was.accrual is not None else None
    raised = [f'{day.isoformat()}: {value} -> {after[day]} °C' for day, value in sorted(before.items())
              if day in after and after[day] > value]
    assumed = [f'{day.isoformat()}: {after[day]} °C' for day in sorted(after)
               if day not in before and hows.get(day) in MISSING and projected is not None
               and after[day] > max(projected, Decimal(0))]
    said = []
    if raised:
        said.append('Days already counted count higher now: ' + '; '.join(raised) + '.')
    if assumed:
        said.append(f'Days closed with no probe day that counts are counted at an assumption above the projection '
                    f'({projected:.2f} °C) they replaced: ' + '; '.join(assumed) + '.')
    return ' '.join(said)


def unattended(write, origin, reason, before=None):
    """A write of a withdrawal input that nobody can be asked about (the daily closing of probe days): the withdrawals
    in force are read, `write()` is made inside the withdrawal gate, they are read again, and every one whose end the
    write would move EARLIER, or end, BECAUSE A DAY ALREADY COUNTED MOVED (a day closed or added at a higher value than
    it was counted at; not a projection replaced by the day it projected: `past_moved`) keeps the end it had as a
    floor (`set_floors`): never an earlier end without a question. An end that moves later is the safe direction: the
    harvests it brings inside a withdrawal are listed by `check_withdrawal` as every harvest inside one is. A
    withdrawal a live floor already holds at that end or later gets no second one. Returns (what `write()` returned,
    the floors).

    `before`: what to judge against instead of `ends_now()` before the write: the closing's catch-up in steps gives the
    withdrawals as they stood before its first step (farm/water/services.py catch_up_probe_days), so each step floors
    what the whole catch-up at once would have."""
    with transaction.atomic():
        before = withdrawal.ends_now() if before is None else before
        with gate.opened('a write nobody can be asked about: an earlier end is floored'):
            result = write()
        moved = []
        for each in withdrawal.earlier(withdrawal.settled_ends(before)):
            why = past_moved(before[(each.treatment.pk, each.batch_id)], each.now)
            if why:
                moved.append(replace(each, why=why))
        floors = set_floors(_not_held(moved), origin, reason)
    return result, floors


def _not_held(moved):
    """The withdrawals of `moved` no live floor already holds at their end (`was`) or later: a floor is set once."""
    live = defaultdict(list)
    for floor in WithdrawalFloor.objects.filter(lifted_at__isnull=True,
                                                treatment_id__in={each.treatment.pk for each in moved}):
        live[(floor.treatment_id, floor.batch_id)].append(floor.not_before)
    return [each for each in moved if not any(
        held is None or (each.was is not None and held >= each.was)
        for held in live[(each.treatment.pk, each.batch_id)])]


def acknowledge_inside(user, reason, withdrawal_ack=None):
    """Says of every harvest and live delivery found inside a medicine withdrawal without a word from anybody
    (withdrawal.unacknowledged) that a person has looked at it: the guard's own question, asked after the fact. One
    acknowledgement per harvest and withdrawal, and a critical log entry on each harvest with the reason. It changes no
    withdrawal, and is refused where a second person must approve, as every going on past a withdrawal is. Returns how many."""
    access.require(user, TREATMENTS['change'])
    reason = (reason or '').strip()
    if not reason:
        raise ValidationError({'reason': _('Say what was found and who decided.')})
    with transaction.atomic():
        found = withdrawal.Change(harvested=withdrawal.unacknowledged())
        if found.warnings:
            check.require_acknowledged(found, withdrawal_ack or '', field=withdrawal.FIELD, user=user,
                                       refused=lambda errors: withdrawal.WithdrawalChanged(found, errors))
        per_harvest = {}
        for each in found.harvested:
            per_harvest.setdefault(each.operation_id, []).append(each)
        for its in per_harvest.values():
            withdrawal.acknowledge(user, its[0].line.operation, withdrawal.Change(harvested=its), why=reason)
    return len(found.harvested)


def lift_floor(user, floor, reason, withdrawal_ack=None):
    """Lifts a floor: the withdrawal ends where the days counted put it. Through the withdrawal guard, which asks the
    Released question when fish held today would go to food earlier (and the second person where the setting asks);
    logged with its reason. Refused for a floor already lifted."""
    access.require(user, TREATMENTS['change'])
    reason = (reason or '').strip()
    if not reason:
        raise ValidationError({'reason': _('Say why the floor is lifted.')})
    with transaction.atomic():
        stored = WithdrawalFloor.objects.select_related('treatment').get(pk=floor.pk)
        _units, batch_ids = _treatment_fish(stored.treatment_id, stored.treatment.start_date)
        floor = WithdrawalFloor.objects.select_for_update(of=('self',)).select_related('treatment', 'batch').get(
            pk=floor.pk)
        if floor.lifted_at is not None:
            raise ValidationError({NON_FIELD_ERRORS: _('This floor is already lifted.')})
        units = list(floor.treatment.units.select_related('production_department__site'))

        def write():
            floor.lifted_at, floor.lifted_by, floor.lift_reason = timezone.now(), user, reason
            floor.save(update_fields=['lifted_at', 'lifted_by', 'lift_reason'])
            with audit.source_language():
                audit.record(user, AuditLog.Action.UPDATE, floor, {str(_('Reason for lifting')): [None, reason]},
                             label=floor_label(floor), severity=AuditLog.Severity.CRITICAL)
            return floor

        return withdrawal.guarded(user, batch_ids | {floor.batch_id}, _today(units), write, seen=withdrawal_ack)
