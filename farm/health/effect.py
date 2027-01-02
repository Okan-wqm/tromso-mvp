"""What a treatment did: an open item until somebody has said it (the vet's finding 10 of 02.01.2027: three baths of azamethiphos in
twelve days, and no place for how any of them worked).

luseforskriften § 9 (read on lovdata.no on 2027-01-02): "Behandlingseffekten skal evalueres etter hver gjennomført behandling med
legemiddel. Ved mangelfull effekt av gjennomført behandling skal årsaksforhold umiddelbart utredes, og følsomhet for legemiddel skal
undersøkes spesifikt", by authorised animal-health personnel. The program asks it of every treatment that is to cure something, with a
medicine or without (a thermal or a mechanical one injures the fish), not of a vaccination or a sedation.

`facts` says what the records know: the sea-lice counts before and after, and the dead before, during and after it. What a person
thinks of them is a `TreatmentEffect`, written once; the latest counts. `waiting`: the treatments whose effect nobody has said
`core.platform.treatment_effect_days` after their last day; one recorded before the program asked (`effect_asked`) is not one of
them, and can be said all the same."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import access, audit, platform, sealing
from core.models import AuditLog
from farm.models import Treatment, TreatmentEffect
from farm.models.health import MedicineKind, TreatmentReason
from farm.models.treatment_effect import EffectResult
from farm.stock import read as stock_read
from farm.stock.dates import earliest_today, local_today, shown_date
from farm.templatetags.stock import number, percent

from . import courses, read

RECORD = 'farm.change_treatment'
CURES_NOTHING = (TreatmentReason.VACCINATION, TreatmentReason.SEDATION)
GIVES_NOTHING = (MedicineKind.VACCINE, MedicineKind.ANAESTHETIC)
FIELDS = ('evaluated_on', 'evaluated_by', 'result', 'injuries', 'conclusion')
COUNT_BEFORE_DAYS = 14            # a count longer before the first day says little of the lice that were treated
DEAD_DAYS = 7                     # the days before and after it whose dead are compared
SEEN = gettext_lazy('What the records said then')


def said_of(treatment):
    """Whether a treatment has an effect to say: a live one, given here, that is to cure something."""
    return not (treatment.is_deleted or treatment.before_batch_id is not None or treatment.reason in CURES_NOTHING
                or (treatment.medicine is not None and treatment.medicine.kind in GIVES_NOTHING))


def latest(treatment):
    """The latest word on its effect, or None (`effects` prefetched by who reads many)."""
    effects = list(treatment.effects.all())
    return effects[-1] if effects else None


def sayable(treatment):
    """Whether its effect can be said now: its last day has come."""
    return said_of(treatment) and treatment.end_date <= earliest_today(treatment.units.all())


def due(treatment):
    """Whether its effect is an open item: asked, said by nobody, and the days to see it in have passed."""
    return (treatment.effect_asked and said_of(treatment) and latest(treatment) is None
            and treatment.end_date + timedelta(days=platform.treatment_effect_days()) <= earliest_today(treatment.units.all()))


def waiting():
    """The treatments the person looking may see whose effect is an open item (`due`), the oldest first."""
    asked = (Treatment.objects.filter(before_batch__isnull=True, effect_asked=True, effects__isnull=True,
                                      end_date__lte=local_today() - timedelta(days=platform.treatment_effect_days() - 1))
             .exclude(reason__in=CURES_NOTHING).exclude(medicine__kind__in=GIVES_NOTHING).select_related('medicine')
             .prefetch_related('units__production_department__site', 'effects').order_by('end_date', 'created_at'))
    return [treatment for treatment in asked if due(treatment)]


def _change(before, after):
    """-88 %, from the averages of two counts; '' where there were none before."""
    return '' if not before else percent((Decimal(after) - Decimal(before)) / Decimal(before) * 100, 0)


def against_lice(treatment):
    return treatment.reason == TreatmentReason.SEA_LICE


def counts(treatment):
    """{unit id: (the last live sea-lice count of the days before its last day, the first one after it)} of the units a treatment
    was given in; None where there is none. A count of the days it was given on is before it."""
    given = courses.places(treatment)
    found = defaultdict(lambda: [None, None])
    for count in sorted(read.lice_counts(list(given), min(given.values()) - timedelta(days=COUNT_BEFORE_DAYS), earliest_today(
            treatment.units.all()) + timedelta(days=1)), key=lambda each: (each.date, each.created_at)):
        if count.date <= treatment.end_date:
            found[count.unit_id][0] = count
        elif found[count.unit_id][1] is None:
            found[count.unit_id][1] = count
    return {unit_id: tuple(found[unit_id]) for unit_id in given}


def _lice_said(unit, before, after):
    from farm.templatetags.health import per_fish
    if before is None and after is None:
        return _('%(unit)s: no sea-lice count before it or since.') % {'unit': unit.code}
    if after is None:
        return _('%(unit)s: %(females)s adult female and %(mobile)s mobile lice per fish on %(date)s; no count since it.') % {
            'unit': unit.code, 'females': per_fish(before, 'adult_females'), 'mobile': per_fish(before, 'mobile'), 'date': shown_date(before.date)}
    if before is None:
        return _('%(unit)s: %(females)s adult female and %(mobile)s mobile lice per fish on %(date)s; no count before it.') % {
            'unit': unit.code, 'females': per_fish(after, 'adult_females'), 'mobile': per_fish(after, 'mobile'), 'date': shown_date(after.date)}
    changes = [change for stage in ('adult_females', 'mobile') if (change := _change(before.per_fish(stage), after.per_fish(stage)))]
    said = _('%(unit)s: adult female lice per fish %(females)s on %(date)s, %(females_now)s on %(date_now)s; mobile lice %(mobile)s, '
             '%(mobile_now)s.') % {
                 'unit': unit.code, 'females': per_fish(before, 'adult_females'), 'date': shown_date(before.date), 'mobile': per_fish(before, 'mobile'),
                 'females_now': per_fish(after, 'adult_females'), 'date_now': shown_date(after.date), 'mobile_now': per_fish(after, 'mobile')}
    return f'{said} ({", ".join(changes)})' if changes else said


def facts(treatment):
    """[what the records know of a treatment's effect, a sentence each], for who may read them: the sea-lice counts of each unit when
    it was against lice, and the dead of the days before it, of its own days and after."""
    units = {unit.pk: unit for unit in treatment.units.all()}
    for move in courses.live_moves(treatment):
        if move.goes_on:
            units.setdefault(move.unit_id, move.unit)
    given = {unit_id: first for unit_id, first in courses.places(treatment).items() if unit_id in units}
    if not given:
        return []
    found = []
    if against_lice(treatment):
        found += [_lice_said(units[unit_id], *pair) for unit_id, pair in sorted(counts(treatment).items(), key=lambda each: units[each[0]].code)]
    first, last, days = treatment.start_date, treatment.end_date, timedelta(days=DEAD_DAYS)
    dead = [stock_read.died_between(list(given), *span) for span in (
        (first - days, first - timedelta(days=1)), (first, last), (last + timedelta(days=1), last + days))]
    for unit_id in sorted(given, key=lambda each: units[each].code):
        # a day without a record says nothing of whether any died: "none recorded", never 0
        before, during, after = (number(each[unit_id]) if unit_id in each else _('none recorded') for each in dead)
        since = min((local_today(units[unit_id]) - last).days, DEAD_DAYS)
        said = _('%(unit)s, dead: %(before)s in the %(days)s days before it, %(during)s on its own days') % {
            'unit': units[unit_id].code, 'before': before, 'during': during, 'days': DEAD_DAYS}
        found.append((f'{said}.' if since < 1 else ngettext('%(said)s, %(after)s in the %(days)s day after.', '%(said)s, %(after)s in the '
                                                            '%(days)s days after.', since) % {'said': said, 'after': after, 'days': since}))
    return found


def record(user, treatment, *, evaluated_on, evaluated_by, result, injuries='', conclusion=''):
    """Writes what a treatment did, with Treatments: Edit: added to what was said before, never in its place. An effect as expected
    against sea lice with no count since it has to say how it was seen. In the log with what the records said then, critical when it
    was poor or none."""
    access.require(user, RECORD)
    with transaction.atomic():
        treatment = Treatment.objects.select_for_update(of=('self',)).select_related('medicine').get(pk=treatment.pk)
        if not sayable(treatment):
            raise ValidationError(_('The effect of a treatment is said from its last day on.'))
        errors = {}
        if evaluated_on < treatment.start_date or evaluated_on > local_today(treatment.units.all()[0]):
            errors['evaluated_on'] = _('Choose a day from the first day of the treatment until today.')
        if result == EffectResult.GOOD and not conclusion.strip() and against_lice(treatment):
            uncounted = sorted(unit.code for unit in treatment.units.all() if counts(treatment).get(unit.pk, (None, None))[1] is None)
            if uncounted:
                errors['conclusion'] = _('No sea-lice count since the treatment in %(units)s: count first, or say how the effect was '
                                         'seen.') % {'units': ', '.join(uncounted)}
        if errors:
            raise ValidationError(errors)
        last = latest(treatment)
        values = {'evaluated_on': evaluated_on, 'evaluated_by': evaluated_by.strip(), 'result': result, 'injuries': injuries.strip(),
                  'conclusion': conclusion.strip()}
        if last is not None and last.created_by_id == user.pk and all(getattr(last, name) == value for name, value in values.items()):
            return last                             # the same form sent twice
        effect = TreatmentEffect(treatment=treatment, created_by=user, **values)
        effect.full_clean()
        effect.save()
        with audit.source_language():
            said = {label: [None, value] for label, value in audit.snapshot(effect, FIELDS).items() if value}
            audit.record(user, AuditLog.Action.UPDATE, treatment, {**said, str(SEEN): [None, audit.sealed(lambda: _named(treatment))]},
                severity=AuditLog.Severity.CRITICAL if result in (EffectResult.POOR, EffectResult.NONE) else AuditLog.Severity.NORMAL)
    return effect


def _named(treatment):
    """The facts as the log keeps them: judged, when read, by the treatment they are of."""
    sealing.name(Treatment, [treatment.pk])
    return ' '.join(facts(treatment))


def carry(user, replaced, treatment):
    """The latest word on the effect goes with a treatment entered again in its place, corrected: what it did is what it did."""
    with sealing.system('the effect of a treatment goes with the one entered in its place'):
        effect = latest(replaced)
        if effect is not None and said_of(treatment) and treatment.start_date <= effect.evaluated_on:
            TreatmentEffect.objects.create(treatment=treatment, created_by=user, **{name: getattr(effect, name) for name in FIELDS})


def said(treatment):
    """"Effect: poorer than expected (27.12.2026, Havet Fiskehelse): moved to another substance", '' while nobody has said it."""
    effect = latest(treatment)
    if effect is None:
        return ''
    text = _('Effect: %(result)s (%(date)s, %(name)s)') % {
        'result': str(effect.get_result_display()).lower(), 'date': shown_date(effect.evaluated_on), 'name': effect.evaluated_by}
    more = ' · '.join(part for part in (effect.injuries, effect.conclusion) if part)
    return f'{text}: {more}' if more else text
