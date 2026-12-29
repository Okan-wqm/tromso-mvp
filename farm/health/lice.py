"""The sea-lice rules a site is judged by. The limits and the sample sizes are rows a person may edit (farm.models.LiceRule,
Setup › Reference data › Sea-lice limits; LAW-14), seeded with what lakselusforskriften (FOR-2012-12-05-1140, last amended by
FOR-2023-12-14-2087) states; read on lovdata.no on 2026-11-03. A site can have rows of its own: a decision in place of the
area's (a zone's rules, § 5; Mattilsynet's permission of a higher limit for broodstock, § 8), and the farm's own stricter limit,
which is said beside the regulation's and never instead of it. `Rules` says what holds in a week.

- § 8: the average of adult female lice per fish on the site must at all times be below ("færre enn") 0.2
  from Monday of week 16 to Sunday of week 21 in Nord-Trøndelag and southwards, and from Monday of week 21
  to Sunday of week 26 in Nordland, Troms and Finnmark; below 0.5 the rest of the year. A site at the limit
  is over it.
- Vedlegg 1 point 2 and 3: at least 20 fish are counted in every cage from Monday of week 14 to Sunday of
  week 21 (Nord-Trøndelag and southwards) or of week 19 to week 26 (Nordland, Troms and Finnmark), at least
  10 the rest of the year.
- Vedlegg 1 point 6: a cage's average per stage is the lice of that stage on all fish examined in it divided
  by the fish examined; the site's average is the sum of the cages' averages divided by the number of
  cages. Every cage weighs the same, however many fish were examined in it (the source weighted the cages
  by their fish, HLT-22).
- § 6: lice are counted at least every 7 days at 4 °C or above, every 14 days below.

The weeks are ISO weeks (Monday to Sunday), as the regulation's "mandag i uke … søndag i uke" reads. Which
area a site is in is set on the site (Facility › Sites); a site without one is judged by the stricter of the
two areas, and the page says so.

Which treatments the weekly lice report lists: those given for sea lice (the reason). A sea-lice medicine given for
another reason is right sometimes (hydrogen peroxide is also an AGD treatment) and is never refused, but it is left out of
the report: `left_out_of_lice_report` is that rule, read by the treatment's dialog (a warning) and the report (audit F-083,
F-239)."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from core.dates import week_start

SOUTH, NORTH = 'south', 'north'
AREAS = (SOUTH, NORTH)


@dataclass(frozen=True)
class Asked:
    """What is asked of a site in one ISO week: the regulation's `value` (None: no row on file holds that week, which the page
    says), the `decision` it comes from when it stands in place of the area's, and the site's `own` value when it asks for
    more than that."""
    value: object = None
    decision: object = None
    own: object = None


class Rules:
    """The sea-lice limits on file (farm.models.LiceRule), read once for a page: `Rules.load()`."""

    def __init__(self, rows):
        self.of_area, self.of_site = defaultdict(list), defaultdict(list)
        for row in rows:
            if row.site_id is None:
                self.of_area[(row.kind, row.area)].append(row)
            else:
                self.of_site[(row.kind, row.site_id)].append(row)

    @classmethod
    def load(cls):
        from farm.models import LiceRule       # the site's model reads this module's areas
        return cls(LiceRule.objects.all())

    def limit(self, site, year, week):
        """The adult female lice per fish `site` must average below in this ISO week: the lowest of its area's rows; for a
        site without an area, of the two areas'."""
        return self._asked('limit', site, year, week, min)

    def sample(self, site, year, week):
        """The fewest fish to examine in a cage in this ISO week: the largest of its area's rows."""
        asked = self._asked('sample', site, year, week, max)
        whole = [None if value is None else int(value) for value in (asked.value, asked.own)]
        return Asked(value=whole[0], decision=asked.decision, own=whole[1])

    def of_the_area(self, kind, area, week):
        """The value the area's rows ask for in the ISO week, whatever days they hold; None when no row covers it. What a
        site's own value is weighed against when it is entered (farm.models.LiceRule.clean)."""
        rows = [row for row in self._area(kind, area) if row.first_week <= week <= row.last_week]
        return (min if kind == 'limit' else max)((row.value for row in rows), default=None)

    def _area(self, kind, area):
        return [row for each in ([area] if area in AREAS else AREAS) for row in self.of_area[(kind, each)]]

    def _asked(self, kind, site, year, week, strictest):
        monday = week_start(year, week)
        sunday = monday + timedelta(days=6)

        def holding(rows):
            """The rows of a day or more of this week."""
            return [row for row in rows if row.first_week <= week <= row.last_week
                    and (row.valid_from is None or row.valid_from <= sunday)
                    and (row.valid_to is None or row.valid_to >= monday)]

        rows = holding(self._area(kind, site.lice_area if site is not None else ''))
        of_site = holding(self.of_site[(kind, site.pk)]) if site is not None else []
        # a decision stands in the area's place in the weeks it covers whole; in a week it covers in part both hold, and the
        # strictest counts
        decisions = [row for row in of_site if row.in_place]
        if any(row.valid_from <= monday and (row.valid_to is None or row.valid_to >= sunday) for row in decisions):
            rows = decisions
        else:
            rows += decisions
        asked = strictest(rows, key=lambda row: row.value) if rows else None
        value = asked.value if asked is not None else None
        own = strictest((row.value for row in of_site if not row.in_place), default=None)
        if own is not None and value is not None and strictest(own, value) == value:
            own = None                                              # the regulation asks for as much, or more
        return Asked(value, asked if asked is not None and asked.in_place else None, own)


def over(average, limit):
    """Whether a site's average of adult female lice breaks the limit: it must be below it. With no limit on file nothing is
    judged, and the page says so."""
    return limit is not None and average >= limit


def at_sea(site):
    """Whether the regulation's weekly average and limit are of this site: the salmonids at sea (§ 2), the rule by which the
    sea-lice report is owed (reports/due.py). A unit on no site is not known to be on land: it is judged."""
    from farm.models.site import Site          # the site's model reads this module's areas
    return site is None or site.type == Site.Type.SEA_CAGE


def left_out_of_lice_report(medicine, reason):
    """Whether a treatment with `medicine` for `reason` is a sea-lice medicine the weekly sea-lice report leaves out: it
    lists the treatments for sea lice only."""
    from farm.models.health import MedicineKind, TreatmentReason   # the models read this module's limits (Site)
    return medicine is not None and medicine.kind == MedicineKind.LICE and reason != TreatmentReason.SEA_LICE
