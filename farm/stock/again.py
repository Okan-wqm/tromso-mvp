"""A voided stock operation entered again in its place (`?replaces=`; services `_entered_again`): THE way one is corrected
("void it and enter it again"). The link the lists give it, and what its dialog starts from: everything the voided one
said, to be put right. On its day the new one keeps the voided one's place in the order of the day (STK-3)."""
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.db.models import prefetch_related_objects
from django.urls import reverse

from ..health import arrival, courses
from ..models import Batch, HandlingPlanItem, StockOperation
from ..models.stock import MovementKind, OperationKind
from . import read


def dialog_of(operation):
    """The dialog an operation is recorded with: 'input', 'opening' or a key of farm.stock.views.OPERATIONS."""
    if operation.kind == OperationKind.INPUT:
        return 'opening' if operation.opening is not None else 'input'
    if operation.kind == OperationKind.ADJUSTMENT:
        return 'escape' if operation.escape is not None else 'count'
    return operation.kind


def _lines(operation):
    return sorted(operation.movements.all(), key=lambda line: line.pk)


def links(operations, query, may_open=False):
    """{operation id: the address of the dialog that enters it again} for the voided ones among `operations` not entered
    again yet (their lines read already). `query`: what the dialog goes back with; `may_open`: whether the person may
    register opening balances. A harvest or a move recorded from a plan that is open again fulfils it again. The service
    judges the day and the fish once more. Costs nothing when none is voided."""
    voided = {operation.pk: operation for operation in operations if operation.is_deleted}
    if not voided:
        return {}
    done = _entered_again(voided)
    plans = {item.operation_id: item for item in HandlingPlanItem.objects.filter(operation__in=voided)
             .select_related('operation') if item.is_open}
    found = {}
    for pk, operation in voided.items():
        lines, dialog = _lines(operation), dialog_of(operation)
        if pk in done or not lines or (dialog == 'opening' and not may_open):
            continue
        address = (reverse('farm:opening_balance_create') if dialog == 'opening' else reverse('farm:stock_input')
                   if dialog == 'input' else reverse(f'farm:stock_{dialog}', args=[lines[0].unit_id]))
        plan = {'plan': plans[pk].pk} if pk in plans else {}
        found[pk] = f'{address}?{urlencode({**query, "replaces": pk, **plan})}'
    return found


def _entered_again(pks):
    """The ids among `pks` that are entered again (a column, no join: whatever became of the new one)."""
    return set(StockOperation._base_manager.filter(replaces__in=list(pks)).values_list('replaces', flat=True))


def asked(request, dialog, unit=None):
    """The voided operation `?replaces=` names, for its own dialog (of its own `unit`), not entered again yet, or None."""
    value = request.GET.get('replaces', '')
    try:
        operation = (read.voided().filter(pk=value)
                     .select_related('harvest_record', 'escape_record', 'delivery_record', 'opening_balance').first())
    except (ValueError, ValidationError):           # no id at all
        return None
    if operation is None or dialog_of(operation) != dialog or _entered_again([operation.pk]):
        return None
    prefetch_related_objects([operation], 'movements')
    lines = _lines(operation)
    if not lines or (unit is not None and lines[0].unit_id != unit.pk):
        return None
    if dialog in ('input', 'opening'):
        # the medicines its fish came with: one is typed with a stocking, and the dialog says the others (HLT-2)
        operation.came_with = arrival.went_with(operation, lines[0].batch_id)
        operation.also_given = operation.came_with[:-1]
    return operation


def initial(operation):
    """(the fields, the rows) of the dialog that enters `operation` again: what it said."""
    lines = _lines(operation)
    line, dialog = lines[0], dialog_of(operation)
    fields = {'replaces': operation.pk, 'date': operation.date, 'batch': str(line.batch_id), 'notes': operation.notes,
              'mattilsynet_permission': operation.mattilsynet_permission}
    rows = []
    if dialog in ('mortality', 'cull', 'delivery', 'escape'):
        fields.update(count=-line.count_delta or None, measured_weight_kg=line.measured_weight_kg)
    if dialog in ('mortality', 'cull'):
        fields.update(health_event=operation.health_event_id, cause=line.reason, reason=line.reason)
        if dialog == 'cull':
            fields.update(method=operation.cull_method, medicine=operation.cull_medicine_id, by=operation.culled_by)
    elif dialog == 'delivery':
        record = operation.delivery_record
        fields.update(destination=record.destination, destination_site_number=record.destination_site_number)
    elif dialog == 'escape':
        record = operation.escape_record
        fields.update({name: getattr(record, name) for name in ('suspected', 'found_time', 'cause', 'health_status',
                                                                'recaptured')})
    elif dialog == 'count':
        fields.update(direction='more' if line.count_delta > 0 else 'fewer', count=abs(line.count_delta),
                      reason=operation.notes)
    elif dialog == 'weighing':
        fields.update(sample_count=line.sample_count, sample_weight_kg=line.sample_weight_kg,
                      avg_weight_g=None if line.sample_count else line.avg_weight_g, weight_source=line.weight_source_id)
    elif dialog == 'harvest':
        record, taken = operation.harvest_record, next(each for each in lines if each.kind == MovementKind.HARVEST)
        fields.update(count=-taken.count_delta, measured_weight_kg=taken.measured_weight_kg, everything=record.emptied,
                      purpose=record.purpose, facility=record.facility_id, transport=record.transport_id,
                      vessel=record.vessel, loss_reason=record.loss_reason)
    elif dialog in ('transfer', 'grading'):
        fields['reason'] = line.reason
        course = operation.course_moves.first()
        if course is not None:
            fields.update(course_goes_on=courses.GOES_ON if course.goes_on else courses.ENDS, course_by=course.carried_on_by)
        weights = {each.pair: each for each in lines if each.kind == MovementKind.TRANSFER_OUT}
        for each in lines:
            if each.kind == MovementKind.TRANSFER_IN:
                out = weights.get(each.pair, each)
                rows.append({'unit': each.unit_id, 'count': each.count_delta, 'avg_weight_g': out.avg_weight_g,
                             'size_class': each.size_class or out.size_class})
            elif each.kind == MovementKind.WEIGHING:
                fields['remainder_avg_weight_g'] = each.avg_weight_g
    elif dialog in ('input', 'opening'):
        batch = Batch.all_objects.get(pk=line.batch_id)
        fields = {'replaces': operation.pk, 'count': sum(each.count_delta for each in lines), 'avg_weight_g': line.avg_weight_g,
                  'mattilsynet_permission': operation.mattilsynet_permission,
                  **{name: getattr(batch, name) for name in (
                      'input_stage', 'origin', 'provenance', 'supplier_batch_ref', 'strain', 'year_class', 'name',
                      'medicine_before', 'input_date', 'expected_harvest_date', 'notes')},
                  'species': batch.species_id, 'supplier': batch.supplier_id}
        if operation.came_with:
            given = operation.came_with[-1]
            fields.update(medicine_given=given.medicine_id, medicine_last_day=given.end_date,
                          medicine_prescription=given.prescription_ref,
                          medicine_withdrawal_degree_days=given.withdrawal_degree_days, medicine_withdrawal_days=given.withdrawal_days)
        if dialog == 'opening':
            fields.update(day=operation.date, document=operation.opening.document)
        rows = [{'unit': each.unit_id, 'count': each.count_delta} for each in lines]
    # where a harvest's fish went is said also when it is nothing (no facility, nobody else carried them): its plan would
    # offer its own instead
    said_empty = ('facility', 'transport', 'vessel') if dialog == 'harvest' else ()
    return {name: value for name, value in fields.items() if value not in (None, '') or name in said_empty}, rows
