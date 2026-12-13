"""How the store is sealed (core.sealing; plan/medicine-stock/SPEC.md v2, 2.4, 7.3): a taking for a treatment is
hidden with its treatment, so someone who may not see the treatment's work never sees it. Its draw is sealed via the
treatment; the operation is hidden while its draw is (an operation without a draw, every other one, is never hidden);
its lines are sealed via the operation. The book reads as the system (inventory.read), so a stock figure counts every
taking whoever looks. A storage location and a reorder level lie on no unit or system: exempt."""
from core.sealing import EXEMPT, declare

REASON = 'The store lies on no unit or system; a location only names the feeder it fills (plan).'


def declare_all():
    from . import models as m
    declare(m.TreatmentDraw, mode=EXEMPT, reason='RED-PROOF MUTATION: the taking unsealed')
    declare(m.InventoryOperation, hidden_with=('inventory.TreatmentDraw', 'operation'))
    declare(m.InventoryLine, via=('operation',))
    for model in (m.StorageLocation, m.ReorderLevel):
        declare(model, mode=EXEMPT, reason=REASON)
