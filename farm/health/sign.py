"""The withdrawal sign of a site (LAW-12; akvakulturdriftsforskriften § 15, read on lovdata.no on 2026-11-03): from the first day
of a medicine that holds fish back until its withdrawal has ended, a sign stands beside the site number, to be seen from the sea
and any other natural way in; not for the sedatives and anaesthetics of a routine sea-lice count. The program cannot see the
sign: it says when it must stand and when it can come down, on the site (Company › Sites) and as a treatment is saved, worked out
from the withdrawals as every page reads them (farm.health.withdrawal.Reader), never kept.

Said of the withdrawals whoever is looking may read, and of no other: that fish in confidential work are treated is not told by the
sign either (experiments/tests/test_confidential.py: a hidden trial makes no difference to what an outsider reads). A sign that
stands for such fish alone, or longer because of them, is therefore its team's to put up: nobody else at the site will be told by
the program. The team is told so here, as it records the treatment and on the trial's own page (`Sign.confidential`)."""
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils.translation import gettext as _

from core import sealing
from farm.handling.withdrawal import harvest_from
from farm.models import Batch, StockMovement, Tank
from farm.stock import read as stock_read
from farm.stock.dates import shown_date

from . import withdrawal

DAY = timedelta(days=1)
TAKE_DOWN_DAYS = 14                 # how long after the last withdrawal ended the site still says that the sign can come down


@dataclass(frozen=True)
class Sign:
    """What the sign of one site does today, as whoever is looking may be told."""
    until: date = None              # up: the first day no fish here is held (None: unknown)
    about: bool = False
    units: tuple = ()               # up: the codes of the units whose fish are held
    anaesthetic: bool = False       # up: for nothing but anaesthetics, all given in courses the person may read
    down: date = None               # down since this day: the withdrawal of the last fish held here had ended
    confidential: frozenset = frozenset()   # the ids of the units of confidential work it is or was for, when nobody else is told

    def said(self):
        if self.down is not None:
            return _('No fish shown to you here is in a withdrawal since %(date)s: the sign can come down when that is so of every '
                     'fish of the site.') % {'date': shown_date(self.down)}
        said = _('It must stand beside the site number, seen from the sea and the way in: %(end)s (%(units)s).') % {
            'end': harvest_from(self.until, self.about), 'units': ', '.join(self.units)}
        if self.anaesthetic:
            said += ' ' + _('Not when it was the sedation of a routine sea-lice count.')
        if self.confidential:
            said += ' ' + _('Fish held here are in confidential work: its team puts the sign up and leaves it until then, because '
                            'people the work is not shared with are not told.')
        return said


def _holds_back(hold):
    """Whether a hold is a duty to hold fish back: not the days of a course whose medicine has no withdrawal (0 days)."""
    rule = hold.rule
    return rule is None or bool(rule.degree_days or rule.days)


def _last_day(hold, today):
    """The last day until `today` that the hold's fish were here and held."""
    return min([today, *(day for day in (hold.left, hold.ends - DAY if hold.ends else None) if day is not None)])


def _readable(holds):
    """Those of `holds` ([(hold, the last day its fish were held here)]) whoever is looking may read: in a unit whose fish they may
    read on that day, of a batch they may read."""
    if not holds or not any(sealing.reach().hidden.values()):
        return holds
    places = sealing.hidden_places(StockMovement, {(hold.unit_id, day) for hold, day in holds})
    batches = withdrawal.hidden_rows(Batch, {hold.batch_id for hold, _day in holds})
    return [(hold, day) for hold, day in holds if (hold.unit_id, day) not in places and hold.batch_id not in batches]


def _end(hold):
    """What the latest of several holds is told by: an unknown end is the latest of all."""
    return hold.until is None, hold.until or date.min


def _its_teams(holds, anyone, key):
    """The ids of the units of confidential work among `holds` ([(hold, day)]) when the sign is up to its team: fish everybody may
    read (`anyone`) hold it up for a shorter time by `key`, or not at all."""
    told, theirs = [], []
    for hold, day in holds:
        (told if id(hold) in anyone else theirs).append((hold, day))
    alone = theirs and (not told or max(map(key, theirs)) > max(map(key, told)))
    return frozenset(hold.unit_id for hold, _day in theirs) if alone else frozenset()


def of_sites(sites):
    """{site id: Sign} of the sites whose sign must stand today, or can come down since a few days, as whoever is looking may be
    told. One reader of the withdrawals for each today the sites are on, whatever the number of units."""
    holds, today_at = [], {}
    with sealing.system('the withdrawal sign of a site: what holds its fish, wherever they were treated'):
        units = {unit.pk: unit for unit in Tank.all_objects.filter(production_department__site__in=[site.pk for site in sites])
                 .select_related('production_department__site')}
        spans = stock_read.spans() if units else {}
        for today, members in withdrawal.site_days(units.values()).items():
            here, first = {unit.pk for unit in members}, today - TAKE_DOWN_DAYS * DAY
            batch_ids = stock_read.between(spans, here, first, today)
            if not batch_ids:
                continue
            for hold in withdrawal.Reader(batch_ids, today, spans, first=first, last=today).lots():
                if hold.unit_id not in here or not _holds_back(hold) or max(hold.since, hold.start) > today:
                    continue
                last = today if hold.on(today) else _last_day(hold, today)
                if last >= max(first, hold.since, hold.start):
                    holds.append((hold, last))
                    today_at[units[hold.unit_id].production_department.site_id] = today
    holds = _readable(holds)
    if not holds:
        return {}
    with sealing.as_nobody():
        anyone = {id(hold) for hold, _day in _readable(holds)}
    unsaid, found, by_site = withdrawal.withheld([hold for hold, _day in holds]), {}, {}
    for hold, day in holds:
        by_site.setdefault(units[hold.unit_id].production_department.site_id, []).append((hold, day))
    for site_id, those in by_site.items():
        up = [(hold, day) for hold, day in those if hold.on(today_at[site_id])]
        if up:
            latest = max((hold for hold, _day in up), key=_end)
            found[site_id] = Sign(latest.until, latest.estimated or latest.waits,
                                  tuple(sorted({units[hold.unit_id].code for hold, _day in up})),
                                  anaesthetic=all(hold.treatment is not None and hold.treatment.sedates
                                                  and (type(hold.source), hold.source.pk) not in unsaid for hold, _day in up),
                                  confidential=_its_teams(up, anyone, lambda each: _end(each[0])))
        else:
            found[site_id] = Sign(down=max(day for _hold, day in those) + DAY,
                                  confidential=_its_teams(those, anyone, lambda each: each[1]))
    return found
