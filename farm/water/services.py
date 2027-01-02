"""The one write path of the water samples. Every sample is written here, in one transaction, and so is
every void: the forms call these functions and the views show what they refuse on the field it concerns.

- `record` writes one sample, `record_round` the samples of a round (the morning round of a hall),
  all of them or none. A sample is at a sampling point (farm/models/water_point.py): a place on a unit, on a
  system's loop or on a piece of equipment. Each locks the owners of its points and the points in
  primary-key order, refuses a point that is deleted, inactive or on a deleted owner, refuses a form sent twice
  (its key), checks the time and every value, writes the rows and their activity-log rows.
- The time: not in the future and at most the correction window back, on the clock of the point's site, the
  rule of every daily record (farm/stock/dates.py; WQ-10).
- A value: inside its parameter's plausible range and at its precision (farm/water/parameters.py); the
  database checks both again. At least one value per sample; nothing is required beyond that (WQ-08).
- `void` is the undo, as for a stock operation: the sample stops counting and stays in the history with
  its reason; a correction is a void and a new entry, in one write (`record`'s `replaces`). Samples are never edited (WQ-12), with one exception: after a
  formula change the NBS pH of a pH measured on another scale is converted again from what was measured
  (farm/water/rederive.py, `manage.py rederive_ph`), each rewrite logged with its old value.

A failure raises ValidationError, a dict of field to message: 'measured_at', 'point', a parameter's
code, 'reason' or NON_FIELD_ERRORS; for a round, a row's errors are under ('row', index). Nothing is
written."""
import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from time import monotonic, perf_counter
from zoneinfo import ZoneInfo

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import connection, transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import access, audit, platform, sealing
from core.models import AuditLog, EntryKey
from core.text import capfirst
from farm import loops
from farm.health import withdrawal
from farm.models import (ClosingBaseline, ClosingCatchUp, Equipment, ProbeDay, ProbeDayClosing, SamplingPoint, System,
                         Tank, WaterMeasurement)
from farm.models.health import FloorOrigin
from farm.models.water import (BASIS_COLUMNS, NBS, PH_SCALE_COLUMNS, PHOSPHATE_UNIT_COLUMNS, PhosphateUnit, PhScale,
                               ProbeDayHow)
from farm.models.water_point import EQUIPMENT, SYSTEM, UNIT, local_time, owner_key, site_of
from farm.stock import dates, read as stock_read
from farm.stock.services import AlreadyRecorded, lock_fish
from farm.stock.unusual import fingerprint

from . import messages, parameters, sources, unusual
from .degree_days import unmeasured_since, zone_key
from .read import (POINT_RELATED, WINDOW, Context, counts_at, gives_value, late_results_of, middles_over, oxygen_basis,
                   ph_on_nbs, salted_in_waters, tiers, tiers_over)

DAY = timedelta(days=1)
logger = logging.getLogger(__name__)

# What the activity log shows of a sample: where it was taken, its source, its values and its notes (and its
# time, which the entry carries).
LOGGED = ['point', 'source', *parameters.COLUMNS, *BASIS_COLUMNS, *PH_SCALE_COLUMNS, *PHOSPHATE_UNIT_COLUMNS, 'notes']
# The scale a pH is on unless said otherwise, NBS: farm.models.water's (services.NBS, as the forms name it).
# The unit a phosphate is in unless said otherwise: phosphorus (PO₄-P, mg/L as P), as it is stored.
AS_P = parameters.AS_P
# The most rows a round takes (a hall's points; the form shows them all on one page).
ROUND_ROWS = 200
OWNERS = ((UNIT, Tank), (SYSTEM, System), (EQUIPMENT, Equipment))


def earliest(point):
    """The first day a sample at this point may be dated (and the oldest one that may be voided): the window
    of every daily record (farm/stock/dates.py)."""
    return dates.site_earliest(site_of(point))


def _check_time(measured_at, points):
    if measured_at > timezone.now():
        raise ValidationError({'measured_at': _('The time cannot be in the future.')})
    for point in points:
        if local_time(measured_at, point).date() < earliest(point):
            raise ValidationError({'measured_at': dates.too_old(_('Samples can be dated at most %(days)d days '
                                                                    'back.'))})


def decimals_said(parameter):
    """A value with more decimals than its parameter keeps: "At most 1 decimal.", "At most 2 decimals." (the number's own
    grammar, behaviour catalogue 4-G3)."""
    return ngettext('At most %(decimals)d decimal.', 'At most %(decimals)d decimals.', parameter.decimals) % {
        'decimals': parameter.decimals}


def value_errors(values):
    """{code: message} for the values outside their parameter's range or precision."""
    errors = {}
    for code, value in values.items():
        parameter = parameters.get(code)
        if not parameter.plausible(value):
            errors[code] = _('Between %(low)s and %(high)s: check the value.') % {
                'low': parameter.low, 'high': parameter.high}
        elif not parameter.precise(value):
            errors[code] = decimals_said(parameter)
    return errors


def _locked_points(points):
    """The points, locked for this transaction with their owners, in primary-key order (the owners first: units,
    systems, equipment; then the points). A point that is deleted or inactive, or whose owner is deleted, takes no
    sample: the reason is on 'point'. Returns the locked rows, owners loaded, in the order given. The locked owners are
    keyed by `owner_key` (rows of three tables: review 1 of water-tank-owner, F1)."""
    owners = {}
    for owner_type, model in OWNERS:
        pks = sorted({getattr(point, f'{owner_type}_id') for point in points if getattr(point, f'{owner_type}_id')})
        owners.update({owner_key(owner): owner
                       for owner in model.all_objects.select_for_update(of=('self',)).in_bulk(pks).values()})
    related = [path.removeprefix('point__') for path in POINT_RELATED]
    locked = SamplingPoint.all_objects.select_for_update(of=('self',)).select_related(*related).in_bulk(
        sorted(point.pk for point in points))
    found = [locked[point.pk] for point in points]
    for point in found:
        owner = owners[owner_key(point.owner)]          # the locked row of the point's owner
        if owner.is_deleted:
            raise ValidationError({'point': _('%(point)s is deleted.') % {'point': owner.code}})
        if point.is_deleted:
            raise ValidationError({'point': _('%(point)s is deleted.') % {'point': point}})
        if not point.is_active:
            raise ValidationError({'point': _('%(point)s is inactive: it takes no new samples.') % {'point': point}})
    return found


def _sample(user, point, measured_at, source, values, notes, basis=None, measured=None, replaces=None):
    provenance = {}
    for code, found in (basis or {}).items():
        provenance.update(found.fields(code))
    return WaterMeasurement(point=point, measured_at=measured_at, source=source, notes=notes.strip(), created_by=user,
                            updated_by=user, replaces=replaces, **values, **provenance, **(measured or {}))


def on_nbs(point, values, scale, measured_at=None):
    """(the values with their pH on the NBS scale, the sample's provenance of it) for a pH measured on `scale` (NBS, or
    a PhScale). Every pH is stored on the NBS scale (the one scale every page, limit and calculation reads): one
    measured on the total, the seawater or the free scale is put on it here by the core (chemcore/core/src/scale.rs),
    with the temperature and the salinity of the SAME sample, never ones looked up, for sea water of 5 ‰ or more only;
    what was measured, its scale and the formula version are the provenance. NBS, or no pH: the values as they are and
    no provenance. Refused (ValidationError, a dict of field to message) for an unknown scale, without the sample's own
    temperature or salinity, or where the water is not sea water (the core's rule, Equilibria.takes_ph_scale)."""
    if scale in (NBS, '', None):
        return values, {}
    if scale not in PhScale.values:
        raise ValidationError({'ph_scale': _('Choose a pH scale.')})
    if values.get(parameters.PH) is None:
        return values, {}
    missing = {code: str(messages.PH_NEEDED) for code in (parameters.TEMPERATURE, parameters.SALINITY)
               if values.get(code) is None}
    if missing:
        raise ValidationError(missing)
    # salt added as soon as one unit of its water, at the sample's time (None: now), says so
    measured_at = measured_at or timezone.now()
    origin = Context([point], measured_at - WINDOW, at=measured_at).scale_origin_at(point)
    # The one conversion, a sensor's too (read.ph_on_nbs): refused where the core takes no pH on that scale, or with the
    # core's reason where it cannot work the water out at all (the review of the audit, C5).
    found = ph_on_nbs(values[parameters.PH], scale, values[parameters.TEMPERATURE], values[parameters.SALINITY], origin)
    if found.value is None:
        raise ValidationError({'ph_scale': str(messages.PH_NOT_SEA if found.refused == 'not_sea'
                                               else messages.refused(found.error))})
    return ({**values, parameters.PH: found.value},
            {'ph_scale': scale, 'ph_as_measured': values[parameters.PH], 'ph_converted_formula': found.formula})


def as_p(values, unit):
    """(the values with their phosphate as phosphorus, the sample's provenance of it) for a phosphate entered in
    `unit` (AS_P, or a PhosphateUnit). Every phosphate is stored as P (the one unit every page, limit and calculation
    reads): one entered as PO₄ is put on P here by the molar masses (parameters.phosphate_as_p, the one place), at
    the column's precision; what was entered and its unit are the provenance (the independent review of 2026-11-16,
    R3: a PO₄ reading typed as P is 3.07 times too much in every dose). As P, or no phosphate: the values as they are
    and no provenance. Refused (ValidationError, a dict of field to message) for an unknown unit, and for a value
    below 0, with more decimals than the column keeps, or outside the phosphorus's range: the range is the
    phosphorus's whatever the unit (parameters.phosphate_in_range: as PO₄ up to PO4_HIGH, the bound the calculator
    has too)."""
    if unit in (AS_P, '', None):
        return values, {}
    if unit not in PhosphateUnit.values:
        raise ValidationError({'phosphate_unit': _('Choose the phosphate’s unit.')})
    entered = values.get(parameters.PHOSPHATE)
    if entered is None:
        return values, {}
    parameter = parameters.get(parameters.PHOSPHATE)
    if not parameter.precise(entered):
        raise ValidationError({parameters.PHOSPHATE: decimals_said(parameter)})
    converted = parameters.phosphate_as_p(entered, unit).quantize(parameter.step, rounding=ROUND_HALF_UP)
    if not parameters.phosphate_in_range(entered, unit):          # the one bound of every door (parameters.PO4_HIGH)
        raise ValidationError({parameters.PHOSPHATE: str(messages.phosphate_range(converted))})
    return ({**values, parameters.PHOSPHATE: converted}, {'phosphate_unit': unit, 'phosphate_as_measured': entered})


BASIS_NEEDED = {
    parameters.TEMPERATURE: gettext_lazy(
        'Needed with the oxygen: no fresh temperature here at that time to work the other unit out with.'),
    # Never a suggestion of fresh water's 0: a typed salinity is stored as a measurement (review 2, R2-7), naming the
    # units salt was added to (messages.salinity_needed, review 3, R3-8).
    parameters.SALINITY: messages.salinity_needed(),
}


def _basis(rows, measured_at, by_row=False, required=False):
    """{index: {code: Basis}} of the rows' oxygen (read.oxygen_basis: found by the server at each row's point and the
    sample's time, never taken from the form); a row with an oxygen and nothing fresh to work it out with is refused,
    its reason on the parameter ('{index}-{code}' for a round, the code alone for one sample), when `required` (the
    forms: a person entering an oxygen is asked for what it needs); else such a row is written without a basis and its
    other unit is not worked out, said so on the pages."""
    found, missing = oxygen_basis(rows, measured_at)
    if missing and required:
        keys = (lambda index, code: f'{index}-{code}') if by_row else (lambda index, code: code)
        salted = salted_in_waters([rows[index][0] for index, codes in missing.items()
                                   if parameters.SALINITY in codes], measured_at)
        raise ValidationError({keys(index, code): str(messages.salinity_needed(salted[rows[index][0].pk])
                                                      if code == parameters.SALINITY else BASIS_NEEDED[code])
                               for index, codes in missing.items() for code in codes})
    return found


@audit.in_english
def label(sample):
    """How the activity log names a sample: where and when, on the site's clock, so a search for a unit's
    code finds it."""
    return f'{capfirst(str(WaterMeasurement._meta.verbose_name))} · {sample.point} · ' \
           f'{local_time(sample.measured_at, sample.point):%Y-%m-%d %H:%M}'


def _log_create(user, sample, late='', passed=(), replaced=None):
    """`passed`: the questions about its values the person went past (`_ask`), kept as they were said: the entry is then critical."""
    with audit.source_language():
        changes = {str(_('Measured at')): [None, local_time(sample.measured_at, sample.point).isoformat()]}
        changes.update({label_: [None, value] for label_, value in audit.snapshot(sample, LOGGED).items()
                        if value is not None})
        if late:
            changes[str(_('Late result'))] = [None, late]
        if passed:
            changes[str(_('Unusual figures confirmed'))] = [None, audit.sealed(lambda: ' '.join(say() for say in passed))]
        if replaced is not None:
            changes[str(_('Entered again in place of'))] = [None, str(replaced)]
        audit.record(user, AuditLog.Action.CREATE, sample, changes, label=label(sample),
                     severity=AuditLog.Severity.CRITICAL if passed else AuditLog.Severity.NORMAL)


def _late_words(samples):
    """{sample id: its late result's words} (the owner's decision on review 5 of derived-fresh: a late NH₃ critical or
    warning is kept in the log with its sample, never an alarm; read.late_results_of), in the log's source language
    (English at rest, translated at display). ONE read for all the samples of a write. It never blocks the write: when
    the read fails (each in a savepoint, so the write's transaction stays usable), each point is read on its own, so one
    unreadable point does not strip the others' words, and the samples of a point that fails say so in their entry
    ("Late result: could not be checked"): the record says the check did not run, the server log why."""
    def read(group):
        with transaction.atomic(), audit.source_language():
            return late_results_of(group)

    try:
        return read(samples)
    except Exception:
        logger.exception('The late results of %d water samples could not be read together; each point on its own.',
                         len(samples))
    found, by_point = {}, {}
    for sample in samples:
        by_point.setdefault(sample.point_id, []).append(sample)
    for group in by_point.values():
        try:
            found.update(read(group))
        except Exception:
            logger.exception('The late results of the water samples at %s could not be worked out.', group[0].point)
            with audit.source_language():
                found.update({sample.pk: str(messages.LATE_UNCHECKED) for sample in group
                              if gives_value(lambda code, sample=sample: getattr(sample, code))})
    return found


def _write(user, samples, keys, passed=(), replaced=None):
    """Writes the samples, each logged (with its late result's words, one read for all), and each one's form key (None:
    none) in the one table (core.models.EntryKey). `passed`: the questions about their values gone past (`_ask`). `replaced`: the one the
    sample is entered again in place of."""
    WaterMeasurement.objects.bulk_create(samples)
    late = _late_words(samples)
    for sample, key in zip(samples, keys):
        _log_create(user, sample, late.get(sample.pk, ''), [far for far in passed if far.point.pk == sample.point_id],
                    replaced)
        if key is not None:
            EntryKey.note(key, sample)
    return samples


def _ask(rows, measured_at, ack):
    """The questions about values far from the last ones (farm/water/unusual.py) that a person goes past, as they are said now; asked
    (ValidationError on 'unusual_ack') while `ack` is not their fingerprint. None asked when no person is there to answer (`ack`
    None: a command, an import)."""
    asked = [] if ack is None else unusual.questions(rows, measured_at)
    shown = fingerprint(asked)
    if ack != shown and asked:
        refusal = ValidationError({'unusual_ack': [say() for say in asked]})
        refusal.unusual = shown
        raise refusal
    return asked


def _values(values):
    """The values entered, without the empty ones."""
    return {code: value for code, value in values.items() if value is not None}


# Who may read the water samples, record one and void one (the pages and the readers ask the same); asked here too (the data-layering audit,
# L-6).
VIEW, RECORD, VOID = 'farm.view_watermeasurement', 'farm.add_watermeasurement', 'farm.delete_watermeasurement'


def record(user, *, point, measured_at, source, values, notes='', token=None, require_basis=False,
           withdrawal_ack=None, ph_scale=NBS, phosphate_unit=AS_P, unusual_ack=None, replaces=None, void_reason=''):
    """One sample at one sampling point (a place on a unit, a system's loop or a piece of equipment). Returns the
    sample. `ph_scale`: the scale its pH was measured on (`on_nbs`); NBS unless said. `phosphate_unit`: the unit its
    phosphate was entered in (`as_p`); as P unless said. `unusual_ack`: what the person says to `_ask`.
    `replaces`: the id of the sample it is entered again in place of, corrected, once (the suggestions, C5). One not voided yet is voided
    in the same write, with `void_reason`, by the rules of a void of its own: the withdrawal guard reads the two as one change, and
    nothing of the new one (the oxygen's basis, the last value it is compared with) is worked out from the old."""
    access.require(user, RECORD)
    values = _values(values)
    with transaction.atomic():
        replaced = None if replaces is None else _in_place_of(replaces)
        fish = _fish_of([point], measured_at, replaced)
        (point,) = _locked_points([point])
        if token is not None:
            done = EntryKey.record_of(token, WaterMeasurement)
            if done is not None:
                raise AlreadyRecorded(done)
        if replaced is not None:
            replaced = _in_place_of(replaces, lock=True)
            if not replaced.is_deleted:
                access.require(user, VOID)
                if not void_reason.strip():
                    raise ValidationError({'void_reason': _('Say what was wrong: the sample recorded before is voided with it.')})
                _voidable(replaced)
        _check_time(measured_at, [point])
        if not values:
            raise ValidationError({NON_FIELD_ERRORS: _('Enter at least one value.')})
        values, entered = as_p(values, phosphate_unit)          # first: the range checked below is the phosphorus's
        errors = value_errors(values)
        if errors:
            raise ValidationError(errors)

        def write():
            if replaced is not None and not replaced.is_deleted:
                _voided(user, replaced, void_reason.strip())
            stored, measured = on_nbs(point, values, ph_scale, measured_at)
            errors = value_errors({parameters.PH: stored[parameters.PH]}) if measured else {}
            if errors:
                raise ValidationError(errors)
            basis = _basis([(point, stored)], measured_at, required=require_basis).get(0)
            passed = _ask([(point, stored)], measured_at, unusual_ack)
            return _write(user, [_sample(user, point, measured_at, source, stored, notes, basis, {**measured, **entered},
                                         replaced.pk if replaced is not None else None)], [token], passed, replaced)[0]

        return withdrawal.guarded(user, *fish, write, seen=withdrawal_ack, measured=True)


ENTERED_ONCE = gettext_lazy('A sample is entered again in place of one recorded here, once.')


def _in_place_of(pk, lock=False):
    """The sample a corrected one is entered again in place of, as the person may read it; refused when there is none or it is entered
    again already. `lock`: locked until the end, so two people cannot both correct it."""
    rows = WaterMeasurement.all_objects.select_related(*POINT_RELATED)
    sample = (rows.select_for_update(of=('self',)) if lock else rows).filter(pk=pk).first()
    if sample is None or (lock and WaterMeasurement._base_manager.filter(replaces=sample.pk).exists()):
        raise ValidationError({NON_FIELD_ERRORS: ENTERED_ONCE})
    return sample


def row_key(token, point):
    """The key of one row of a round: the round's key and the point, so the same round sent twice records
    each of its samples once (a hypertable's unique key includes the time, which a round shares)."""
    return uuid.uuid5(token, f'point:{point.pk}')


def record_round(user, *, measured_at, source, rows, token=None, require_basis=False, withdrawal_ack=None,
                 ph_scale=NBS, phosphate_unit=AS_P, unusual_ack=None):
    """The samples of a round, at one time and from one source: `rows` = [(point, values, notes)]. A row
    with no value is skipped; the rest are written together or not at all. Returns the samples. `ph_scale`: the scale
    the round's pHs were measured on (`on_nbs`, each row with its own temperature and salinity); NBS unless said.
    `phosphate_unit`: the unit the round's phosphates were entered in (`as_p`); as P unless said. `unusual_ack`: what the
    person says to `_ask`, of all its rows."""
    access.require(user, RECORD)
    rows = [(point, _values(values), notes) for point, values, notes in rows]
    rows = [(point, values, notes) for point, values, notes in rows if values]
    if not rows:
        raise ValidationError({NON_FIELD_ERRORS: _('Enter at least one value.')})
    if len({point.pk for point, _values_, _notes in rows}) != len(rows):
        raise ValidationError({NON_FIELD_ERRORS: _('Each point can be listed once.')})
    if len(rows) > ROUND_ROWS:
        raise ValidationError({NON_FIELD_ERRORS: _('A round takes at most %(rows)d rows.')
                               % {'rows': ROUND_ROWS}})
    with transaction.atomic():
        fish = _fish_of([point for point, _values_, _notes in rows], measured_at)
        points = _locked_points([point for point, _values_, _notes in rows])
        keys = [row_key(token, point) if token is not None else None for point in points]
        if token is not None:
            done = next(filter(None, (EntryKey.record_of(key, WaterMeasurement) for key in keys)), None)
            if done is not None:
                raise AlreadyRecorded(done)
        _check_time(measured_at, points)
        errors, entered = {}, {}
        for index, (_point, values, notes) in enumerate(rows):
            try:
                values, entered[index] = as_p(values, phosphate_unit)   # first: the range is the phosphorus's
            except ValidationError as refused:
                errors.update({f'{index}-{code}': reasons for code, reasons in refused.message_dict.items()})
                continue
            rows[index] = (_point, values, notes)
            for code, message in value_errors(values).items():
                errors[f'{index}-{code}'] = message
        if errors:
            raise ValidationError(errors)
        measured = {}
        for index, (point, (_point, values, notes)) in enumerate(zip(points, rows)):
            try:
                values, measured[index] = on_nbs(point, values, ph_scale, measured_at)
            except ValidationError as refused:
                errors.update({f'{index}-{code}': reasons for code, reasons in refused.message_dict.items()})
                continue
            if measured[index]:
                errors.update({f'{index}-{code}': message
                               for code, message in value_errors({parameters.PH: values[parameters.PH]}).items()})
            rows[index] = (_point, values, notes)
            measured[index] = {**measured[index], **entered[index]}
        if errors:
            raise ValidationError(errors)
        basis = _basis([(point, values) for point, (_point, values, _notes) in zip(points, rows)], measured_at,
                       by_row=True, required=require_basis)
        passed = _ask([(point, values) for point, (_point, values, _notes) in zip(points, rows)], measured_at, unusual_ack)
        return withdrawal.guarded(user, *fish, lambda: _write(user, [
            _sample(user, point, measured_at, source, values, notes, basis.get(index), measured.get(index))
            for index, (point, (_point, values, notes)) in enumerate(zip(points, rows))], keys, passed),
            record_of=lambda samples: samples[0], seen=withdrawal_ack, measured=True)


def void(user, sample, reason, withdrawal_ack=None):
    """The undo: the sample stops counting, with its reason, and stays in the history. Refused for samples
    older than the backdating window."""
    access.require(user, VOID)
    reason = reason.strip()
    if not reason:
        raise ValidationError({'reason': _('Say why it is voided.')})
    with transaction.atomic():
        stored = WaterMeasurement.all_objects.select_related(*POINT_RELATED).get(pk=sample.pk)
        fish = _fish_of([stored.point], stored.measured_at)
        sample = (WaterMeasurement.all_objects.select_for_update(of=('self',)).select_related(*POINT_RELATED)
                  .get(pk=sample.pk))
        _voidable(sample)
        return withdrawal.guarded(user, *fish, lambda: _voided(user, sample, reason), seen=withdrawal_ack)


def _voidable(sample):
    if sample.is_deleted:
        raise ValidationError({NON_FIELD_ERRORS: _('This sample is already voided.')})
    if local_time(sample.measured_at, sample.point).date() < earliest(sample.point):
        raise ValidationError({NON_FIELD_ERRORS: dates.too_old(_('Samples older than %(days)d days cannot be '
                                                                 'voided.'))})


def _voided(user, sample, reason):
    sample.void_reason = reason
    sample.soft_delete(user)
    with audit.source_language():
        audit.record(user, AuditLog.Action.VOID, sample, {str(_('Reason for voiding')): [None, reason]}, label=label(sample))
    return sample


def _fish_of(points, measured_at, replaced=None):
    """(batch ids, the farm's today) of a sample's write for the withdrawal guard (farm.health.withdrawal.guarded): a
    temperature counts in the degree-days of the withdrawals of the fish of the point's unit, or of the units of its
    system on its day, from that day on, so a backdated or voided one can bring a harvest inside a withdrawal or free fish held today.
    Their batches and units are locked first, as a stock operation locks them (farm.stock.services.lock_fish); a point of
    equipment holds no fish. `replaced`: the sample voided in the same write, whose fish are locked together with these. And
    the fish that left since, which it counts for too (`were_there`)."""
    day = local_time(measured_at, points[0]).date()
    places = [(point, None) for point in points]
    reached, before = units_reached(places, day), [(places, day)]
    if replaced is not None:
        was, place = local_time(replaced.measured_at, replaced.point).date(), [(replaced.point, None)]
        reached, day = reached | units_reached(place, was), min(day, was)
        before.append((place, was))
    units, batch_ids = lock_fish(reached, day, also=lambda: set().union(*(were_there(*each) for each in before)))
    return batch_ids, dates.earliest_today(units.values())


def units_reached(places, first):
    """{unit id} whose fish a temperature at `places` ([(point or None, system or None)]) on the day `first` or later
    counts for: a unit's point its unit's, a system's point or its own sensors those of every unit in the system on that day
    or since, in it still or moved out again (farm/loops.py; FAC-1). One that came later does not read that day, but the
    days nobody measured in the system after it came count no more than what was measured there before
    (farm/water/degree_days.py `system_cap`). THE one answer for the withdrawal guard of a sample, a corrected and a
    backfilled probe day and a probe moved over its closed days: a backfill named for one tank writes the loop's days too,
    so its loop neighbours are asked about as well (WAT-V2, 27.12.2026). A day more before, whatever the clock: a unit too
    many is only asked about."""
    unit_ids, system_ids = set(), set()
    for point, system in places:
        if point is not None and point.unit_id:
            unit_ids.add(point.unit_id)
        elif system is not None or (point is not None and point.system_id):
            system_ids.add(system.pk if system is not None else point.system_id)
    # as stored: read as the person, a trial's tank on the loop was left out of the guard
    return unit_ids | loops.units_ever_in(system_ids, datetime.combine(first - DAY, time.min, tzinfo=UTC))


def were_there(places, day):
    """{batch id} of the fish in the units of `units_reached` on the days nobody had measured in the unit before `day`, up
    to now, those that left before `day` among them. Such days are counted at the species' assumed temperature, but no higher
    than the first one measured after them, whether the fish are still there or not (farm/water/degree_days.py `unit_cap`):
    so a first cold sample in a tank moves the withdrawal of the fish that left it before. The withdrawal guard was not told
    of them: it brought a harvest of theirs inside a withdrawal with nobody asked (found 1.1.2027).

    How far back that is, is the unit's own (`unmeasured_since`): to the last day measured in it. **The first temperature of
    a unit nobody ever measured counts for every day before it**, so a harvest of years ago can come inside its withdrawal
    by it, and all the fish that were ever there are asked about: once in the life of a unit, and bounded by nothing the
    books say (a day at 0 °C or below adds no degree-day, so no withdrawal is too old to be moved)."""
    reached = units_reached(places, day)
    # As stored, as what it bounds is read: to a person from whom a trial's tank on the loop is hidden, one measured every
    # week was one never measured, and each sample of theirs on that loop asked about ten years of its fish.
    with sealing.system('the last day a unit was measured, as stored: how far back a temperature counts'):
        since = unmeasured_since(Tank.all_objects.select_related('production_department__site').filter(pk__in=reached), day)
    first = {unit_id: since.get(unit_id) or date.min for unit_id in reached}
    return {batch_id for _unit_id, batch_id in stock_read.there_since_each(first)}


# ---- probe days: a temperature probe's closed days (farm.models.ProbeDay) --------------------------------------
# The one writer of the probe days the degree-days read (farm/water/degree_days.py): the daily job closes each day once
# it is over on the place's clock; a person backfills history or corrects a day, through the withdrawal guard. The
# sensors' readings are asked through the water's sources (farm/water/sources.py `covered`), here and nowhere else.
TEMPERATURE = parameters.get(parameters.TEMPERATURE)
PROBE_STEP = Decimal('0.01')
PROBE_BOUND = Decimal('999.99')          # what the column holds: a mean beyond it is kept at it and never counts
# The advisory lock the daily closing holds (a constant of this one use: "probe" in ASCII).
CLOSING_LOCK = 0x70726F6265


class SensorsUnread(Exception):
    """The sensors could not be read: no probe day is written and no day closed (the days stay not closed)."""


def probe_places(first=None):
    """[(target, point or None, system or None, clock)] of every place a probe day is closed for: the places of every
    live unit's tiers (`_places_of`, the one resolver: its own-water points, never an inlet, and its system's loop
    point or own sensors), and every live system's loop point and own sensors; `clock`: the time zone its days are
    counted on. With `first`, those of any day from it on: a point made inactive since too (`_pending`)."""
    found = {place[0]: place
             for place in _places_of(Tank.objects.select_related('production_department__site'), first)}
    systems = {system.pk: system for system in System.objects.select_related('site')}
    for system in systems.values():
        target = (sources.SYSTEM, system.pk)
        found.setdefault(target, (target, None, system, zone_key(system.site)))
    for loop in middles_over(systems.values(), since=_before(first)):
        found.setdefault((sources.POINT, loop.pk), ((sources.POINT, loop.pk), loop, None, zone_key(site_of(loop))))
    return list(found.values())


def _before(first):
    """A moment before the day `first` begins on any clock; None for no day (now)."""
    return None if first is None else datetime.combine(first, time.min, tzinfo=UTC) - DAY


def _probe_rows(places, days, hours, hold, how, user=None, note=''):
    """The ProbeDay rows (not saved) of every channel that answers for `places` on each of `days` (farm-local days on
    each place's clock): the mean rounded down to 0.01 °C, and whether the day counts: the channel has a range, at
    least `hours` of the day's hours hold a good reading and as many hours are covered, and the mean lies inside the
    temperature's plausible range. SensorsUnread when a source failed: nothing is made of a partial answer."""
    asks, keys = [], []
    for target, point, system, clock in places:
        zone = ZoneInfo(clock)
        for day in days:
            start = datetime.combine(day, time.min, tzinfo=zone)
            asks.append((target, start, datetime.combine(day + DAY, time.min, tzinfo=zone)))
            keys.append((point, system, day))
    if not asks:
        return []
    answer = sources.covered(asks, TEMPERATURE.code, hold)
    if answer.failed:
        raise SensorsUnread('The sensors could not be read: no probe day was written.')
    rows = []
    for index, covered in sorted(answer.values.items()):
        point, system, day = keys[index]
        for each in sorted(covered, key=lambda found: found.channel_no):
            if abs(each.mean) < 1000:
                # (a mean summed over a day's seconds: 14 °C all day is 13.999999999999998, never 13.99)
                kept = Decimal(repr(round(each.mean, 6))).quantize(PROBE_STEP, rounding=ROUND_FLOOR)
            else:                                  # beyond what the column holds: kept at its bound, never counted
                kept = PROBE_BOUND if each.mean > 0 else -PROBE_BOUND
            counts = (each.ranged and each.hours >= hours and each.seconds >= hours * 3600
                      and TEMPERATURE.low <= kept <= TEMPERATURE.high)
            rows.append(ProbeDay(point=point, system=system, day=day, channel_no=each.channel_no, mean_c=kept,
                                 covered_seconds=int(each.seconds), hours=each.hours, readings=each.readings,
                                 ranged=each.ranged, hours_needed=hours, hold_seconds=each.hold, counts=counts, how=how,
                                 created_by=user, note=note))
    return rows


def _rows_for_a_person(*args):
    """`_probe_rows` for what a person asked (a backfill, a correction): sensors that could not be read are said in words,
    with nothing written, never as an error of the server."""
    try:
        return _probe_rows(*args)
    except SensorsUnread:
        raise ValidationError({NON_FIELD_ERRORS: _('The sensors could not be read, so nothing was changed. Try again '
                                                   'later.')}) from None


def _unwritten(rows):
    """The rows of `rows` whose place, day and channel have no live row yet (a backfilled or corrected day stands)."""
    if not rows:
        return []
    taken = set(ProbeDay.objects.filter(voided_at__isnull=True, day__in={row.day for row in rows})
                .values_list('point_id', 'system_id', 'day', 'channel_no'))
    return [row for row in rows if (row.point_id, row.system_id, row.day, row.channel_no) not in taken]


@dataclass
class Closed:
    """What a run of the closing did: the rows written, the closings, the floors, how many (clock, day) were left for
    the next run (its budget spent), and the catch-ups it ended with days of their own not closed (`Unclosed`)."""
    rows: list = field(default_factory=list)
    closings: list = field(default_factory=list)
    floors: list = field(default_factory=list)
    left: int = 0
    unclosed: list = field(default_factory=list)


@dataclass
class Unclosed:
    """A catch-up ended with days of its own not closed (review 4, R4-5): its clock, the last of its days, the last day
    closed on that clock (None: none), and how many baselines it dropped. Its clock has no place now (a site's time zone
    was changed during the catch-up): what is left of its days is closed later on the new clock, judged afresh."""
    clock: str
    through: date
    closed_through: date | None
    baselines: int

    def __str__(self):
        closed = f'closed through {self.closed_through.isoformat()}' if self.closed_through else 'none closed'
        return f'{self.clock} through {self.through.isoformat()} ({closed})'


def close_probe_days(now=None):
    """The closing of every day that is over, at once (`catch_up_probe_days` with no budget): (the rows written, the
    closings, the floors)."""
    closed = catch_up_probe_days(now)
    return closed.rows, closed.closings, closed.floors


def catch_up_probe_days(now=None, *, days=None, budget=None, clock=None, on_step=None, on_wait=None):
    """The daily job (manage.py close_probe_days, the server's jobs): for every clock a place is on, closes each day
    that is over on it and not closed yet, oldest first (the first run closes yesterday alone: history is not made
    here, `backfill_probe_days`): writes the probe days of every probe bound at a place that day and the day's
    closing. A write nobody can be asked about (farm.health.services.unattended): a withdrawal in force whose end the
    closed days would move EARLIER keeps the end it had as a floor. SensorsUnread: nothing more is written, the days
    not closed stay so (and so pending for the degree-days).

    In steps, so that a long catch-up (the jobs stopped for days) keeps what it did: `days` (None: all) are closed per
    transaction, oldest first, each under the closing's lock; once `budget` seconds of `clock` have passed no further
    step is begun, and the days left are the next run's (`Closed.left`). However the catch-up is cut, its floors are
    the ones the run that began it would have set, had it closed every day then (review 4, R4-4: that run, not one at
    the time the catch-up ends, is the reference). The days it began with (farm.ClosingCatchUp: the last one pending on
    each clock) and the withdrawals as they stood then (`_baseline`, farm.ClosingBaseline) are written in the SAME
    transaction as the first step that leaves days to close; while they exist, only those days are closed, each step
    of that run or the next judged against the baselines; the step that closes the last of them removes both. The days
    that became over since are a catch-up of their own, judged against the withdrawals as the catch-up's days left them:
    what that run would have left, followed by the normal closings (the review of the catch-up, N1 and R1). So nothing
    is freed earlier than that run, had it finished, followed by the normal closings. A run stopped, killed or cut off
    between two steps therefore leaves the judgement on the database with the days it closed, never only in its
    memory. A course recorded during a catch-up is judged against what it was first seen as. While a withdrawal's
    baseline exists, the withdrawal waits: no fish are freed on a half-closed state (farm/health/withdrawal.py, R7). A
    catch-up whose days no place's clock has pending any more ends, and one ended with days of its own not closed (its
    clock has no place now: a site's time zone was changed during it) is logged as an error and listed in
    `Closed.unclosed` (review 4, R4-5), whichever step ends it (with two clocks, the step that closes the other
    clock's last day: REVIEW-followups-1 F1-3).

    `on_step(step, seconds)`, when given, is called with each step's [(clock, day, places)] before the step begins
    (`seconds` None) and after it is committed (its time in seconds): a run cut inside a step (the jobs' time limit) has
    the step it was in named before it (review 4, R4-7). `on_wait()`, when given, is called before a step waits for the
    closing's lock that another closing holds (REVIEW-followups-1 F1-5)."""
    from farm.health import services as health_services
    now = now or timezone.now()
    clock = clock or monotonic                # read when called: the monotonic clock, or a test's
    started = clock()
    closed = Closed()
    while True:
        with transaction.atomic():
            # One closing at a time (REVIEW-2, N-10): a second job waits here, then finds the days closed. A wait is said
            # before it begins (REVIEW-followups-1 F1-5): a run the jobs' time limit cuts there names it, not a step.
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_try_advisory_xact_lock(%s)', [CLOSING_LOCK])
                if not cursor.fetchone()[0]:
                    if on_wait:
                        on_wait()
                    cursor.execute('SELECT pg_advisory_xact_lock(%s)', [CLOSING_LOCK])
            pending = _pending(now)
            pinned = dict(ClosingCatchUp.objects.values_list('timezone', 'through'))
            todo = [each for each in pending if not pinned or each[1] <= pinned.get(each[0], each[1] - DAY)]
            if pinned and not todo:
                # its days are closed, yet it is there: closed by another way (a run of an older release), or a clock
                # no place is on any more; what is pending now is a catch-up of its own
                closed.unclosed += _end_catch_up(pinned)
                continue
            if not todo:
                return closed
            before = _baseline()
            first = todo[0][1]
            step = [each for each in todo if days is None or each[1] < first + days * DAY]
            left = len(todo) - len(step)
            if on_step:
                on_step(step, None)
            began = perf_counter()
            rows, closings, floors = _close(step, health_services, before)
            if left:
                _keep_baseline(before)
                if not pinned:
                    ClosingCatchUp.objects.bulk_create([
                        ClosingCatchUp(timezone=clock_name, through=max(day for name, day, _p in todo if name == clock_name))
                        for clock_name in {name for name, _day, _places in todo}])
            elif pinned:
                # its last day: a pinned clock with days of its own not closed (no place on it any more) is said here
                # too, not only when no clock has a day left (REVIEW-followups-1 F1-3)
                closed.unclosed += _end_catch_up(pinned)
        if on_step:
            on_step(step, perf_counter() - began)
        closed.rows += rows
        closed.closings += closings
        closed.floors += floors
        remaining = len(pending) - len(step)
        if remaining and budget is not None and clock() - started >= budget:
            closed.left = remaining
            return closed


def _end_catch_up(pinned=None):
    """The catch-up's days are closed: its baselines and its days go, in the transaction of its last step. Ended with
    its days no longer pending (`pinned`, {clock: its last day}), the clocks whose days are not all closed are returned
    ([Unclosed]) and logged as an error: its baselines are dropped with days of theirs unjudged (review 4, R4-5)."""
    dropped, _by_model = ClosingBaseline.objects.all().delete()
    ClosingCatchUp.objects.all().delete()
    if not pinned:
        return []
    last = dict(ProbeDayClosing.objects.filter(timezone__in=pinned).values('timezone').annotate(last=Max('day'))
                .values_list('timezone', 'last'))
    unclosed = [Unclosed(name, through, last.get(name), dropped) for name, through in sorted(pinned.items())
                if last.get(name) is None or last[name] < through]
    if unclosed:
        logger.error('a catch-up of the probe days ended with days of its own not closed: %s; %d baselines dropped. '
                     'A clock no place is on any more (a time zone changed during the catch-up): what is left of its '
                     'days is closed later on the new clock, judged against the withdrawals as they stand then.',
                     '; '.join(str(each) for each in unclosed), dropped)
    return unclosed


def _baseline():
    """{(treatment id, batch id): the withdrawal to judge against}: as it stood when the catch-up began (its
    ClosingBaseline) where there is one, else as it stands now (`ends_now`): a catch-up's first step, or a course
    recorded since it began (judged against what it was first seen as: its row is written with that step)."""
    found = withdrawal.ends_now()
    for kept in ClosingBaseline.objects.all():
        found[(kept.treatment_id, kept.batch_id)] = withdrawal.from_kept(kept.settled, kept.accrual)
    return found


def _keep_baseline(before):
    """The withdrawals of `before` that have no ClosingBaseline yet, written: in the transaction of the step."""
    have = set(ClosingBaseline.objects.values_list('treatment_id', 'batch_id'))
    ClosingBaseline.objects.bulk_create([
        ClosingBaseline(treatment_id=treatment_id, batch_id=batch_id, settled=held.settled,
                        accrual=withdrawal.kept_accrual(held.accrual))
        for (treatment_id, batch_id), held in before.items() if (treatment_id, batch_id) not in have])


def _pending(now):
    """[(clock, day, places)] of the days over and not closed yet, oldest first, each clock's in turn on a day."""
    by_clock = defaultdict(list)
    last = dict(ProbeDayClosing.objects.values('timezone').annotate(last=Max('day')).values_list('timezone', 'last'))
    # a point made inactive since a day not closed yet still counted on it (FAC-V2), on none after
    for place in probe_places(min([day + DAY for day in last.values()], default=now.date() - 2 * DAY)):
        by_clock[place[3]].append(place)
    todo = []
    for clock, places in sorted(by_clock.items()):
        yesterday = now.astimezone(ZoneInfo(clock)).date() - DAY
        day = last[clock] + DAY if clock in last else yesterday
        while day <= yesterday:
            midnight = datetime.combine(day, time.min, tzinfo=ZoneInfo(clock))
            todo.append((clock, day, [place for place in places if place[1] is None or counts_at(place[1], midnight)]))
            day += DAY
    return sorted(todo, key=lambda each: (each[1], each[0]))


def _close(todo, health_services, before):
    """Closes the days of `todo` in the transaction it is called in: (rows, closings, floors)."""
    hours, hold, _cap, _tolerance = platform.degree_day_rules()

    def write():
        written, closings = [], []
        for clock, day, places in todo:
            rows = _unwritten(_probe_rows(places, [day], hours, hold, ProbeDayHow.CLOSED))
            ProbeDay.objects.bulk_create(rows)
            closing = ProbeDayClosing.objects.create(timezone=clock, day=day, hours_needed=hours, hold_seconds=hold,
                                                     probe_days=sum(row.counts for row in rows))
            with audit.source_language():
                audit.record(None, AuditLog.Action.CREATE, closing, {
                    str(_('Day')): [None, day.isoformat()], str(_('Time zone')): [None, clock],
                    str(_('Probe days written')): [None, len(rows)],
                    str(_('Probe days that count')): [None, closing.probe_days]}, label=str(closing))
            closings.append(closing)
            written += rows
        return written, closings

    days = sorted({day for _clock, day, _places in todo})
    reason = f'The probe days of {days[0].isoformat()} to {days[-1].isoformat()} were closed by the daily job.'
    (written, closings), floors = health_services.unattended(write, FloorOrigin.CLOSING, reason, before=before)
    return written, closings, floors


def _places_of(units, first=None):
    """The probe places of some units (`probe_places`'s shape): the places of their tiers now, or, with `first`, on any day
    from it on (farm.water.read.tiers_over: a unit moved since had its loop's of then)."""
    units, found = list(units), {}
    if first is None:
        tiered = tiers(units, nested=False)
    else:
        tiered = {pk: timeline.everywhere for pk, timeline in tiers_over(units, _before(first), nested=False).items()}
    for unit_tiers in tiered.values():
        for tier in unit_tiers:
            points = {(sources.POINT, point.pk): point for point in tier.points}
            for target, _origin in tier.targets:
                point = points.get(target)
                site = site_of(point) if point is not None else tier.owner.site
                found[target] = (target, point, None if point is not None else tier.owner, zone_key(site))
    return list(found.values())


def backfill_probe_days(user, *, units, first, last, reason, withdrawal_ack=None):
    """History, asked for by a person: the probe days of the places of `units` from `first` to `last` (days that are
    over), worked out from the readings and the bindings AS THEY STAND NOW, with today's hours and hold, each row
    marked backfilled with the reason; a place, day and channel that has a live row keeps it. Through the withdrawal
    guard, for the fish of every unit those places give a temperature (`units_reached`: a loop's probe days are its other
    units' too): a withdrawal it would end earlier, or a recorded harvest it would bring inside one, is asked about first.
    Returns the rows written."""
    access.require(user, RECORD)
    reason = (reason or '').strip()
    if not reason:
        raise ValidationError({'reason': _('Say why the probe days are backfilled.')})
    units = list(units or ())
    if not units or first is None or last is None or first > last:
        raise ValidationError({NON_FIELD_ERRORS: _('Name the units and a first and a last day.')})
    places = _places_of(units, first)
    now = timezone.now()
    if any(last >= now.astimezone(ZoneInfo(clock)).date() for _target, _point, _system, clock in places):
        raise ValidationError({'last': _('Only days that are over can be backfilled.')})
    hours, hold, _cap, _tolerance = platform.degree_day_rules()
    days = [first + offset * DAY for offset in range((last - first).days + 1)]

    def write():
        rows = _unwritten(_rows_for_a_person(places, days, hours, hold, ProbeDayHow.BACKFILLED, user, reason))
        ProbeDay.objects.bulk_create(rows)
        if rows:
            with audit.source_language():
                audit.record(user, AuditLog.Action.CREATE, rows[0], {
                    str(_('First day')): [None, first.isoformat()], str(_('Last day')): [None, last.isoformat()],
                    str(_('Units')): [None, ', '.join(sorted(unit.code for unit in units))],
                    str(_('Probe days written')): [None, len(rows)],
                    str(_('Probe days that count')): [None, sum(row.counts for row in rows)],
                    str(_('Reason')): [None, reason]}, label=str(_('Probe days backfilled')))
        return rows

    reached = {unit.pk for unit in units} | units_reached(
        ((point, system) for _target, point, system, _clock in places), first)
    measured = [(point, None if point is not None else system) for _target, point, system, _clock in places]
    return withdrawal.guarded_units(user, reached, first, write, seen=withdrawal_ack,
                                    also=lambda: were_there(measured, first),
                                    record_of=lambda rows: rows[0])


def correct_probe_day(user, row, reason, withdrawal_ack=None):
    """A closed probe day corrected: the row is voided (who, when, why) and the day is worked out again from the
    readings and the bindings as they stand now, with today's hours and hold, as a new row marked corrected (none
    when the channel answers nothing for the day any more). Through the withdrawal guard. Returns the new row or
    None."""
    access.require(user, VOID)
    reason = (reason or '').strip()
    if not reason:
        raise ValidationError({'reason': _('Say why the probe day is corrected.')})
    with transaction.atomic():
        row = ProbeDay.objects.select_related('point__unit__production_department__site', 'point__system__site',
                                              'system__site').get(pk=row.pk)
        if row.voided_at is not None:
            raise ValidationError({NON_FIELD_ERRORS: _('This probe day is already voided.')})
        target = (sources.POINT, row.point_id) if row.point_id else (sources.SYSTEM, row.system_id)
        clock = zone_key(site_of(row.point) if row.point_id else row.system.site)
        hours, hold, _cap, _tolerance = platform.degree_day_rules()

        def write():
            # The row locked after the fish, as `void` locks a sample: of two corrections at once the second waits, then
            # finds it voided and is told so, never the database's refusal of a second live row (WAT-C1).
            if ProbeDay.objects.select_for_update().get(pk=row.pk).voided_at is not None:
                raise ValidationError({NON_FIELD_ERRORS: _('This probe day is already voided.')})
            row.voided_at, row.voided_by, row.void_reason = timezone.now(), user, reason
            row.save(update_fields=['voided_at', 'voided_by', 'void_reason'])
            made = [each for each in _rows_for_a_person([(target, row.point, row.system, clock)], [row.day], hours, hold,
                                                        ProbeDayHow.CORRECTED, user, reason)
                    if each.channel_no == row.channel_no]
            ProbeDay.objects.bulk_create(made)
            with audit.source_language():
                audit.record(user, AuditLog.Action.VOID, row, {
                    str(_('Reason for voiding')): [None, reason],
                    str(_('Mean (°C)')): [str(row.mean_c), str(made[0].mean_c) if made else None]}, label=str(row))
            return made[0] if made else None

        reached = units_reached([(row.point, row.system)], row.day)
        return withdrawal.guarded_units(user, reached, row.day, write, seen=withdrawal_ack,
                                        also=lambda: were_there([(row.point, row.system)], row.day),
                                        record_of=lambda _made: row)
