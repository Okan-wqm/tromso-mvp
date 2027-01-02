"""What can be recorded at one unit, a kind at a time: its name, its form with the unit filled in, the rights to record and
to read it, and where its records say their unit, their day and who made them. The unit's own drawer offers these forms
(farm.stock.views, farm.health.views), and so does a task that ends in one (tasks.models.Task.record_kind); the records are
made by those forms alone, and by nothing here.

`made` reads the live records of a kind through the sealed managers: what the person looking may not see is not among them,
and nothing says that it is there. An escape and a count correction are no kind here: they say what was found, and nobody
plans one."""
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from . import words
from .models import FeedingRecord, HealthEvent, LiceCount, StockMovement, StockOperation, Treatment, WaterMeasurement
from .models.stock import OperationKind
from .stock.dates import day_of, end_of, start_of


@dataclass(frozen=True)
class Kind:
    key: str
    label: str                  # what is recorded: Mortality
    action: str                 # the words of its button and its form: Record mortality
    route: str
    model: type                 # whose rights ask who may record and read it
    in_path: bool = False       # the unit stands in the form's address, not in ?unit=
    goes_back: bool = True      # its form goes back to where it was opened from; a tab's form stays on its new record
    rows: type = None           # the rows that say the unit and the day, when they are not the model's own
    of: str = ''                # their way to the record
    unit: str = 'unit'
    day: str = 'date'
    only: dict = field(default_factory=dict, hash=False)

    @property
    def record_right(self):
        return f'{self.model._meta.app_label}.add_{self.model._meta.model_name}'

    @property
    def read_right(self):
        return f'{self.model._meta.app_label}.view_{self.model._meta.model_name}'

    def address(self, unit, back=''):
        """Its form with `unit` filled in, which goes back to `back` (`goes_back`)."""
        query = {**({'next': back} if back and self.goes_back else {}), **({} if self.in_path else {'unit': unit.pk})}
        return reverse(self.route, args=[unit.pk] if self.in_path else []) + (f'?{urlencode(query)}' if query else '')

    def offered(self, user, unit=None, back=''):
        """(address, words) of its form, for a warning that asks for the record; None to who may not make it. Without a `unit`, the
        form asks which."""
        if not user.has_perm(self.record_right):
            return None
        return self.address(unit, back) if unit is not None else reverse(self.route), self.action


def _operation(kind, action):
    """An operation on the unit's fish: any line of it at the unit, while it counts."""
    return Kind(kind.value, kind.label, action, f'farm:stock_{kind.value}', StockOperation, in_path=True, rows=StockMovement,
                of='operation__', day='operation__date', only={'operation__kind': kind.value, 'operation__is_deleted': False})


# In the order a farm meets them: every day's first.
KINDS = {kind.key: kind for kind in (
    Kind('feeding', _('Feeding'), words.RECORD_FEEDING, 'farm:feeding_record', FeedingRecord, in_path=True),
    Kind('water', _('Water sample'), words.RECORD_WATER_SAMPLE, 'farm:water_record', WaterMeasurement, unit='point__unit',
         day='measured_at'),
    _operation(OperationKind.MORTALITY, _('Record mortality')),
    _operation(OperationKind.WEIGHING, _('Sampling weigh-in')),
    Kind('lice', _('Sea-lice count'), words.RECORD_SEA_LICE_COUNT, 'farm:lice_record', LiceCount),
    Kind('treatment', _('Treatment'), words.RECORD_TREATMENT, 'farm:treatment_record', Treatment, unit='units',
         day='start_date'),
    Kind('health_event', _('Health event'), _('Record health event'), 'farm:healthevent_create', HealthEvent, unit='units',
         goes_back=False),
    _operation(OperationKind.TRANSFER, _('Transfer / split')),
    _operation(OperationKind.GRADING, _('Grading')),
    _operation(OperationKind.CULL, _('Record cull')),
    _operation(OperationKind.HARVEST, _('Harvest')),
    _operation(OperationKind.DELIVERY, _('Deliver fish')),
)}
CHOICES = [(kind.key, kind.label) for kind in KINDS.values()]


@dataclass(frozen=True)
class Made:
    """A record there is: at which unit, on which day of the unit's own clock, by whom (a user's id) and when."""
    unit_id: object
    day: object
    by: object
    at: object


def made(kind, units, first, last):
    """[Made] the live records of `kind` at `units` dated `first` to `last`, the latest first, as the person looking may see
    them; a record with several lines at a unit is one."""
    units = {unit.pk: unit for unit in units}
    moments = kind.day == 'measured_at'
    # a sample has a moment: read a day wider than any clock is away, then dated on its own unit's
    span = (start_of(first - timedelta(days=1), None), end_of(last + timedelta(days=1), None)) if moments else (first, last)
    rows = (kind.rows or kind.model).objects.filter(**{f'{kind.unit}__in': list(units), f'{kind.day}__range': span, **kind.only})
    found = {}
    for pk, unit_id, day, by, at in rows.values_list(
            f'{kind.of}pk', kind.unit, kind.day, f'{kind.of}created_by', f'{kind.of}created_at'):
        found[pk, unit_id] = Made(unit_id, day_of(day, units[unit_id]) if moments else day, by, at)
    return sorted((each for each in found.values() if first <= each.day <= last), key=lambda each: (each.day, each.at),
                  reverse=True)
