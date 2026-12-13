"""The store's answer to the farm's store hook (farm.health.store; plan/medicine-stock/SPEC.md v2, 2.9): what each
treatment took from the store. Registered by inventory.apps when the store starts. `draws_of` and `taken` read through
the sealed managers, so they follow the caller's reading (a page: the person's; the lice report: the system's);
`live_draw_days` reads as the system, for the treatment's own writes (a void, an earlier last day), which a taking the
person may not see must still stop."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum

from core import sealing
from farm.health.store import Taking

from .models import InventoryLine


def _lines(treatment_ids):
    """The live takings' lines of these treatments, as far as the caller may see them."""
    return (InventoryLine.objects.filter(operation__draw__treatment__in=list(treatment_ids),
                                         operation__is_deleted=False)
            .select_related('operation__draw', 'lot__item', 'location').order_by('operation__date', 'id'))


class TakingsProvider:
    def may_take(self, user):
        """Whether `user` may take from the store for a treatment: the store's one rule (services.may_take)."""
        from .services import may_take
        return may_take(user)

    def draws_of(self, treatment_ids):
        found = defaultdict(list)
        for line in _lines(treatment_ids):
            found[line.operation.draw.treatment_id].append(Taking(
                day=line.operation.date, quantity=-line.quantity, unit=line.lot.item.unit, lot=line.lot.number,
                location=line.location.code))
        return dict(found)

    def taken(self, treatment_ids):
        rows = (InventoryLine.objects.filter(operation__draw__treatment__in=list(treatment_ids),
                                             operation__is_deleted=False)
                .values('operation__draw__treatment', 'lot__item__unit').annotate(total=Sum('quantity')))
        return {row['operation__draw__treatment']: (-row['total'] or Decimal(0), row['lot__item__unit']) for row in rows}

    @sealing.reads_as_system('the store')     # a taking the person may not see still stops a void or a last day
    def live_draw_days(self, treatment_id):
        return list(InventoryLine.objects.filter(operation__draw__treatment=treatment_id, operation__is_deleted=False)
                    .order_by('operation__date', 'id').values_list('operation__date', flat=True))
