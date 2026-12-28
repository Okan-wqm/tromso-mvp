"""Medicine the fish were given before they came (HLT-2; the health audit of 27.12.2026: fish bathed at the supplier's
three days before they were stocked were harvested for food under "No medicine withdrawal in force").

The question is asked of every batch stocked or taken over (an opening balance), with no default, and never refuses the
fish: **"Medicine before they came, withdrawal not over?" No / Yes / Not known** (`Batch.medicine_before`; blank: the
batch came before it was asked). What was given is a `Treatment` marked `before_batch`, so that everything that reads a
withdrawal reads it: the lots, the floors, the guard, check_withdrawal, the food refusal and the Treatments list.

- **Yes**: the medicine and its real last day. It holds the whole batch from its first day here, wherever its fish go.
  Days count from the real last day. Degree-days count from the day after the fish came only: the water before is unknown
  and counts nothing, so the end is later, never earlier, and the withdrawal's words say so.
- **Not known**: a treatment without a medicine on the day the fish came, the last day it can have been given on: an
  unknown end, held for the days such an end holds (rule 8 of farm/health/withdrawal.py), then listed as unresolved.
- **Not asked**: holds nobody. The handling check says so in the place of "No medicine withdrawal in force." while an
  unknown end would still hold the fish (farm/handling/check.py).

It is no treatment of this farm: the sea-lice report leaves it out (recorded as one of the arrival day it went to the
authority as a bath given here), it asks for no paperwork and takes nothing from the store.

A wrong answer is corrected as any record is: the treatment is voided with its reason (Health › Treatments), and the
question answered again in the batch's details. Written only inside the withdrawal guard (farm.stock.services)."""
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _, gettext_lazy

from core import audit
from farm.models import StockMovement, Treatment
from farm.models.stock import MedicineBefore, MovementKind
from farm.stock.dates import shown_date

FIELDS = ['units', 'before_batch', 'method', 'medicine', 'start_date', 'end_date', 'prescription_ref']


def came(batch):
    """(the day the batch's fish came: the date of its stocking, the takeover day of an opening balance; the ids of the
    units they were stocked into), from the ledger as stored."""
    lines = list(StockMovement.objects.filter(batch=batch, kind=MovementKind.INPUT, operation__is_deleted=False)
                 .values_list('operation__date', 'unit_id'))
    return min((day for day, _unit in lines), default=None), {unit_id for _day, unit_id in lines}


def rows(batch):
    """The live records of what a batch was given before it came, or of that being unknown."""
    return list(Treatment.objects.filter(before_batch=batch).select_related('medicine').order_by('start_date', 'pk'))


def went_with(operation, batch):
    """The medicines a voided stocking took with it: the records of what its fish were given before they came that were
    voided with it (one voided before was wrong and stays so), the last given last. The dialog that enters the stocking
    again starts from them (farm/stock/again.py): typed again without its medicine, a batch would be held by nothing."""
    return list(Treatment.all_objects.filter(before_batch=batch, medicine__isnull=False, is_deleted=True,
                                             deleted_at__gte=operation.deleted_at)
                .select_related('medicine').order_by('end_date', 'pk'))


def check_answer(answer, medicine, last_day, prescription_ref, day):
    """Raises, on its field, what an answer lacks or says too much of; `day`: the day the fish came."""
    errors = {}
    if answer == MedicineBefore.GIVEN:
        if medicine is None:
            errors['medicine_given'] = _('Which medicine? If it is not in the list, add it in Reference data › Medicines '
                                         'first, or answer “Not known” until it is.')
        if last_day is None:
            errors['medicine_last_day'] = _('When was it last given? Without the day, answer “Not known”.')
        elif last_day > day:
            errors['medicine_last_day'] = _('The fish came on %(date)s: a treatment that ended after that is recorded '
                                            'under Health › Treatments, from the day they came.') % {
                'date': shown_date(day)}
    else:
        for name, value in (('medicine_given', medicine), ('medicine_last_day', last_day),
                            ('medicine_prescription', (prescription_ref or '').strip())):
            if value:
                errors[name] = _('Only with the answer “Yes”.')
    if errors:
        raise ValidationError(errors)


def write(user, batch, units, day, answer, medicine=None, last_day=None, prescription_ref=''):
    """The Treatment of an answer (None for "No"): called by the stock's write path inside the withdrawal guard, with the
    batch and the units it was stocked into, on the day it came."""
    if answer not in (MedicineBefore.GIVEN, MedicineBefore.UNKNOWN):
        return None
    given = answer == MedicineBefore.GIVEN
    last = last_day if given else day
    treatment = Treatment(before_batch=batch, method=medicine.administration if given else '',
                          medicine=medicine if given else None, reason='', start_date=last, end_date=last,
                          prescription_ref=(prescription_ref or '').strip() if given else '',
                          created_by=user, updated_by=user)
    treatment.full_clean(exclude=['method', 'reason'])
    treatment.save()
    treatment.units.set(units)
    with audit.source_language():
        audit.record_create(user, treatment, audit.snapshot(treatment, FIELDS), label=label(treatment))
    return treatment


def reopened(user, batch):
    """After the last record of what a batch was given before it came is voided: the question is not answered any more, so
    the batch says "not asked" until it is (logged on the batch). Under the locks of the void."""
    if batch.medicine_before == MedicineBefore.NONE or rows(batch):
        return
    answered(user, batch, '')


def answered(user, batch, answer):
    """Keeps the batch's answer, logged as an update of it."""
    with audit.source_language():
        before = audit.snapshot(batch, ['medicine_before'])
        batch.medicine_before = answer
        batch.version += 1
        batch.updated_by = user
        batch.save(update_fields=['medicine_before', 'version', 'updated_by', 'updated_at'])
        audit.record_update(user, batch, before, audit.snapshot(batch, ['medicine_before']))


def label(treatment):
    """How the activity log names it, in English: before the fish of which batch came, what and when."""
    what = treatment.medicine.name if treatment.medicine_id else audit.english(MedicineBefore.UNKNOWN.label)
    return (f'{audit.english(gettext_lazy("Given before the fish came"))} · {treatment.before_batch.code} · {what} · '
            f'{treatment.end_date.isoformat()}')
