"""The store hook (plan/medicine-stock/SPEC.md v2, 2.9): what a treatment took from the farm's store, read without the
farm importing the store. The store registers its provider when it starts (inventory.apps → `register`); the farm reads
it through `provider()`:

- `draws_of(treatment ids)`: {treatment id: [Taking]}, each live taking's day, quantity, unit, lot number and location;
- `taken(treatment ids)`: {treatment id: (quantity, unit)}, the sum of its live takings, only for those with one;
- `live_draw_days(treatment id)`: the days of its live takings, read as the system (a taking the person may not see
  still stops a void or an earlier last day);
- `may_take(user)`: whether `user` may take from the store for a treatment, the store's one rule (Storage: Create and
  Treatments: Read): the Treatments list offers Take from the store, and a store treatment's save goes on to it, only
  then.

The provider reads through the sealed managers, so it follows the caller's reading: the person's on a page, every row
inside a system block (the lice report). With no provider registered, nothing is never "nothing taken": NoStore raises
StoreUnavailable, and a write that needs the answer (a void, a last day) is refused; nobody may take from a store that
is not there."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.utils.translation import gettext as _


class StoreUnavailable(RuntimeError):
    """The store's records cannot be read (no provider): never read as "nothing taken"."""

    def __init__(self):
        super().__init__(_('The store’s records are not available.'))


@dataclass(frozen=True)
class Taking:
    """One live taking for a treatment, as the farm shows it."""
    day: date
    quantity: Decimal
    unit: str                    # the store's unit: 'kg' or 'l'
    lot: str                     # the lot's number
    location: str                # the location's code


class NoStore:
    """No store registered: every question is refused, never answered "nothing"."""

    def draws_of(self, treatment_ids):
        raise StoreUnavailable()

    def taken(self, treatment_ids):
        raise StoreUnavailable()

    def live_draw_days(self, treatment_id):
        raise StoreUnavailable()

    def may_take(self, user):
        return False                    # no store to take from: Take from the store is offered to nobody


_provider = NoStore()


def register(provider):
    """The store's provider (inventory.takings.TakingsProvider), registered from its AppConfig.ready."""
    global _provider
    _provider = provider


def provider():
    return _provider
