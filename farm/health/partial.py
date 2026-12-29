"""Treating only some of a site's cages for sea lice (LAW-15; lakselusforskriften, read on lovdata.no on 2026-11-03). Vedlegg 1 point
7: before it, the lice are counted in every production unit; § 9: a medicine is given in every unit, unless it can be documented
that this is obviously unnecessary. Asked where the treatment is recorded and never refused: which cages have no count of the last
days (a warning gone past with the dialog's box), and, of a medicine, why the others are left out (the treatment's
`partial_reason`; left empty, a warning gone past). Only of salmonids at sea, as the regulation is; of every cage that holds them
that day, one filled the same day too (the regulation excepts none, and they can be counted before they are treated), and no empty
one."""
from dataclasses import dataclass
from datetime import timedelta

from django.utils.translation import gettext as _

from core import sealing
from farm.models import LiceCount, Tank, Treatment
from farm.models.health import TreatmentReason
from farm.models.species import SALMONID_CODES
from farm.stock import read as stock_read

from . import lice

COUNTED_DAYS = 7                    # § 6: at 4 °C or more the lice are counted at least every seventh day
ROUND_DAYS = 14                     # a cage treated for lice in these days before is one of the same round, not left out


@dataclass(frozen=True)
class NotCounted:
    """Cages of the site with no count in the days before a treatment of some of them."""
    site: object
    units: tuple                    # the codes, as whoever is looking may read them

    warning, critical = '', False   # not a handling warning: nothing is stored but the log entry

    def key(self):
        return f'lice_not_counted:{self.site.pk}:{",".join(self.units)}'

    def message(self):
        return _('Before only some units of %(site)s are treated for sea lice, the lice are counted in every unit. No count of the '
                 'last %(days)s days: %(units)s (lakselusforskriften, Vedlegg 1 point 7).') % {
            'site': self.site.name, 'days': COUNTED_DAYS, 'units': ', '.join(self.units)}


@dataclass(frozen=True)
class LeftOut:
    """Cages of the site a medicine against sea lice is not given to, and the reason is not said."""
    site: object
    units: tuple

    warning, critical = '', True    # saved past the law's rule with no reason: a critical entry

    def key(self):
        return f'lice_left_out:{self.site.pk}:{",".join(self.units)}'

    def message(self):
        return _('Not treated: %(units)s, and why is not said. A medicine against sea lice is given in every unit of the site unless '
                 'it can be documented that this is obviously unnecessary (lakselusforskriften § 9).') % {
            'units': ', '.join(self.units)}


def asked(units, day, reason, medicine, said, without=None):
    """[NotCounted, LeftOut] of a treatment of `units` for `reason` that starts on `day`, `said`: why the others are left out.
    `without`: the id of a treatment this one is entered in place of, which counts no more."""
    if reason != TreatmentReason.SEA_LICE or day is None or not units:
        return []
    site = units[0].production_department.site
    if site is None or not lice.at_sea(site):
        return []
    with sealing.system('the sea lice of a site: every cage with salmonids counts, also one of confidential work'):
        cages = {unit.pk: unit for unit in Tank.all_objects.filter(production_department__site=site)
                 .select_related('production_department__site')}
        presence = stock_read.Presence.of_units(set(cages))
        batches = {pk: [each for each in presence.batches.get(pk, ()) if presence.count_at_end(pk, each, day) > 0]
                   for pk in cages}
        kinds = stock_read.batches_of({each for held in batches.values() for each in held})
        salmonid = {pk for pk, held in batches.items()
                    if any(kinds[each].species.official_code in SALMONID_CODES for each in held)}
        treated = {unit.pk for unit in units} | set(Treatment.units.through.objects.filter(
            tank_id__in=salmonid, treatment__is_deleted=False, treatment__reason=TreatmentReason.SEA_LICE,
            treatment__start_date__lte=day, treatment__end_date__gt=day - timedelta(days=ROUND_DAYS))
            .exclude(treatment=without).values_list('tank_id', flat=True))
        others = salmonid - treated
        if not others:
            return []
        counted = set(LiceCount.objects.filter(unit__in=salmonid, date__lte=day, date__gt=day - timedelta(days=COUNTED_DAYS))
                      .values_list('unit_id', flat=True))
    unread = stock_read.withheld(list(cages.values()))

    def named(ids):
        codes = sorted(cages[pk].code for pk in ids if pk not in unread)
        return tuple([*codes, *([_('units of confidential work')] if any(pk in unread for pk in ids) else [])])
    found = [NotCounted(site, named(salmonid - counted))] if salmonid - counted else []
    return found + ([LeftOut(site, named(others))] if medicine is not None and not (said or '').strip() else [])
