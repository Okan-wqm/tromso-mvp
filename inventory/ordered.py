"""What a medicine of the store was ordered for (LAW-2, 28.12.2026). A medicine is prescribed and ordered for one treatment
of the fish of one site: Mattilsynet's guidance says that what is left of it is not stored at the site for later use, and that
it is not used at another site; the store supported both without a word. A delivery's line says the prescription and the site
it was ordered for (InventoryLine.prescription_ref, ordered_for; left empty, the site is its location's), and from the lines
that brought a lot:

    asked(kind, lot, ...)     what taking the lot for a treatment, or moving it, is asked about: other fish than it was
                              ordered for, or another site. A tick (MEDICINE_ACK), stored on the operation and logged as
                              critical: never a refusal
    leftovers(rows)           the stock left of a lot after the treatments that used it: returned, or handed in for destruction

One lot number may come twice, for two prescriptions or two sites: it was ordered for each of them. A lot no delivery brought
(found at a count) says nothing of its order: only what is left of it after a treatment is asked about."""
from dataclasses import dataclass, field

from django.db.models import Max
from django.utils.translation import gettext as _

from core import sealing

from farm.models import Treatment
from farm.stock.dates import shown_date, site_today

from .models import InventoryLine, LineKind, OperationKind


@dataclass
class Order:
    """What the live deliveries of a lot say it was ordered for: {site id: name} and {prescription in capitals: as given};
    `unsaid` when one of them gives no prescription."""
    sites: dict = field(default_factory=dict)
    prescriptions: dict = field(default_factory=dict)
    unsaid: bool = False

    @property
    def sites_said(self):
        return ', '.join(sorted(self.sites.values()))

    @property
    def prescriptions_said(self):
        return ', '.join(self.prescriptions.values())


def _key(prescription):
    return ''.join(prescription.split()).upper()


def order_of(lot):
    """The Order of a lot, from every live delivery of it, read as the store (a delivery is sealed for nobody)."""
    found = Order()
    with sealing.system('the store'):
        lines = list(InventoryLine.objects.filter(lot=lot, kind=LineKind.IN, operation__is_deleted=False)
                     .select_related('ordered_for', 'location__site').order_by('operation__date', 'id'))
    for line in lines:
        site = line.ordered_for or line.location.site
        found.sites[site.pk] = site.name
        if line.prescription_ref:
            found.prescriptions.setdefault(_key(line.prescription_ref), line.prescription_ref)
        else:
            found.unsaid = True
    return found


def _used_before(lot, treatment):
    """The latest treatment that took from the lot and was over before `treatment` began (id, last day), or None: read as
    the store, since what is left over is left over whoever may read the treatment."""
    with sealing.system('the store'):
        return (InventoryLine.objects.filter(lot=lot, operation__is_deleted=False,
                                             operation__draw__treatment__end_date__lt=treatment.start_date)
                .exclude(operation__draw__treatment=treatment.pk)
                .order_by('-operation__draw__treatment__end_date')
                .values_list('operation__draw__treatment', 'operation__draw__treatment__end_date').first())


def asked(kind, lot, location=None, treatment=None):
    """[what is said] of taking a medicine's `lot` for `treatment` (kind ISSUE), or of moving it to `location` (kind
    TRANSFER), as whoever is looking may read it; empty for a feed, and when nothing is unusual."""
    from .services import lot_label
    if lot.item.medicine_id is None:
        return []
    order, said = order_of(lot), []
    params = {'lot': lot_label(lot), 'medicine': lot.item, 'sites': order.sites_said}
    if kind == OperationKind.TRANSFER:
        if order.sites and location.site_id not in order.sites:
            said.append(_('Lot %(lot)s of %(medicine)s was ordered for %(sites)s, and %(location)s is at %(site)s: a medicine '
                          'ordered for one site is not used at another.') % {
                **params, 'location': location.code, 'site': location.site.name})
        return said
    if kind != OperationKind.ISSUE or treatment is None:
        return []
    with sealing.system('the store'):
        unit = treatment.units.select_related('production_department__site').first()
    site = unit.production_department.site if unit is not None else None
    if site is not None and order.sites and site.pk not in order.sites:
        said.append(_('Lot %(lot)s of %(medicine)s was ordered for %(sites)s, and these fish are at %(site)s: a medicine '
                      'ordered for one site is not used at another.') % {**params, 'site': site.name})
    given = _key(treatment.prescription_ref)
    if given and given in order.prescriptions:
        return said                                           # ordered for this very treatment
    if given and order.prescriptions and not order.unsaid:
        said.append(_('Lot %(lot)s of %(medicine)s was ordered on prescription %(ordered)s, and this treatment is on '
                      '%(given)s: a medicine is given to the fish it was prescribed for.') % {
            **params, 'ordered': order.prescriptions_said, 'given': treatment.prescription_ref})
        return said
    before = _used_before(lot, treatment)
    if before is not None:
        pk, ended = before
        sealing.name(Treatment, [pk])
        if pk in sealing.hidden_among(Treatment, [pk]):
            said.append(_('What is left of lot %(lot)s of %(medicine)s after an earlier treatment is not kept for later use: '
                          'it is returned to the pharmacy or handed in for destruction.') % params)
        else:
            said.append(_('What is left of lot %(lot)s of %(medicine)s after the treatment that ended on %(date)s is not kept '
                          'for later use: it is returned to the pharmacy or handed in for destruction.') % {
                **params, 'date': shown_date(ended)})
    return said


def leftovers(rows):
    """The stock rows (inventory.read.Bucket) of a medicine's lot that treatments have used and none uses any more: every
    treatment that took from it is over on its site's day. Read as the store: that something is left says no more of a
    treatment than the book does (a taking hidden from the person is in it too)."""
    rows = [row for row in rows if row.item.medicine_id is not None and row.quantity > 0]
    if not rows:
        return []
    with sealing.system('the store'):
        last = dict(InventoryLine.objects.filter(lot__in={row.lot.pk for row in rows}, operation__is_deleted=False,
                                                 operation__draw__isnull=False)
                    .values('lot').annotate(last=Max('operation__draw__treatment__end_date')).values_list('lot', 'last'))
    return [row for row in rows if row.lot.pk in last and last[row.lot.pk] < site_today(row.site)]
