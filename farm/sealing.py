"""How the farm's records are sealed (core.sealing): a record on a sealed cell, dated inside it, does not exist for someone
the cell's owner has not granted. Declared once here, read by the managers. Farm records are facts (an `oversee`
holder sees them); the unit and the system themselves are sealed only while today is inside a cell, so a booking for next
month never hides the fish a technician feeds today."""
from django.db.models import Exists, OuterRef, Q, Sum

from core.sealing import EXEMPT, declare, hidden, seal_of, unsealed


def _in_an_open_unit(part):
    """Whether fish of the batch (OuterRef('pk')) are in a unit not hidden from the person today, as stored."""
    from . import models as m
    unit_hidden = hidden(seal_of(m.Tank), part)
    lines = unsealed(m.StockMovement).filter(batch=OuterRef('pk'), operation__is_deleted=False).order_by()
    if unit_hidden is not None:
        lines = lines.filter(~Exists(unsealed(m.Tank).filter(unit_hidden, pk=OuterRef('unit'))))
    return Exists(lines.values('unit').annotate(fish=Sum('count_delta')).filter(fish__gt=0))


def declare_all():
    from . import models as m
    from .models.stock import MovementKind

    # The places themselves, while today is inside a cell.
    declare(m.Tank, part='systems', unit='pk')
    declare(m.System, part='systems', system='pk')
    declare(m.EquipmentSystem, part='systems', system='system')
    # What a unit was in, and a system nested in, over time: rows about the places above, hidden with either of the two.
    declare(m.UnitSystemPeriod, part='systems', unit='unit', system='system')
    declare(m.SystemParentPeriod, part='systems', system=('system', 'parent'))
    declare(m.SamplingPoint, part='water', unit='unit', system='system')
    declare(m.Equipment, mode=EXEMPT, reason='A piece of equipment is plant shared by systems (a pump, a feeder); its '
                                             'links to a sealed system are sealed (EquipmentSystem), its readings by '
                                             'their channel bindings.')
    declare(m.FeederCalibration, mode=EXEMPT, reason='A feeder\'s calibration belongs to the equipment, not to a cell.')

    # The stock: each line on its unit and day; an operation, a batch shown while one of its lines is.
    declare(m.StockMovement, unit='unit', day='operation__date')
    declare(m.StockOperation, any_of=('farm.StockMovement', 'operation'))
    declare(m.Batch, any_of=('farm.StockMovement', 'batch'), there=_in_an_open_unit, made_by=Q(kind=MovementKind.INPUT))
    declare(m.EscapeRecord, via=('operation',))
    declare(m.DeliveryRecord, via=('operation',))
    declare(m.HarvestRecord, via=('operation',))
    declare(m.OpeningBalance, via=('operation',))
    declare(m.UnitRound, unit='unit', day='date')
    declare(m.WithdrawalAcknowledgement, via=('batch', 'harvest'))
    declare(m.WithdrawalCase, via=('batch', 'operation'))
    declare(m.WithdrawalCaseStep, via=('operation',))
    declare(m.HandlingAcknowledgement, via=('operation', 'treatment'))
    declare(m.ProductionPlan, via=('batch',))
    declare(m.HandlingPlanItem, unit='unit', day='date', via=('destination_unit', 'batch', 'operation'))

    # Feeding, health, water.
    declare(m.FeedingRecord, unit='unit', day='date')
    declare(m.ProtocolAssignment, unit='unit', day=('valid_from', 'valid_until'), via=('batch',), standing=True)
    declare(m.TemperatureProfileAssignment, unit='unit', day=('valid_from', 'valid_until'), via=('batch',), standing=True)
    # What fish were given before they came lies on days before any cell of theirs: hidden with the batch it came with.
    declare(m.Treatment, unit='units', day=('start_date', 'end_date'), via=('before_batch',))
    declare(m.HealthEvent, unit='units', day='date')
    # Their units' rows (the many-to-many tables Django makes), hidden with their treatment or event (review L8).
    declare(m.Treatment.units.through, via=('treatment',))
    declare(m.HealthEvent.units.through, via=('healthevent',))
    declare(m.TreatmentMove, via=('treatment', 'operation'))
    declare(m.TreatmentEffect, via=('treatment',))
    declare(m.PrescriptionCopy, via=('treatment',))
    declare(m.LiceCount, unit='unit', day='date')
    declare(m.WaterMeasurement, part='water', unit='point__unit', system='point__system', day='measured_at')

    # The degree-days' facts: a probe's closed day as its water samples are (on its point's unit or system, or the
    # system whose own sensors it is), and a floor with its course and batch.
    declare(m.ProbeDay, part='water', unit='point__unit', system=('point__system', 'system'), day='day')
    declare(m.ProbeDayClosing, mode=EXEMPT, reason='A day closed on one clock for every place: a date and a time zone, '
                                                   'no unit, system or fish.')
    declare(m.WithdrawalFloor, via=('treatment', 'batch'))
    declare(m.ClosingBaseline, via=('treatment', 'batch'))
    declare(m.ClosingCatchUp, mode=EXEMPT, reason='The days a catch-up of probe days began with on one clock: a date '
                                                  'and a time zone, no unit, system or fish.')
