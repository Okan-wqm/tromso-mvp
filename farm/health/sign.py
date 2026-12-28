"""The withdrawal sign of a site (LAW-12; akvakulturdriftsforskriften § 15, read on lovdata.no on 2026-11-03): from the first day
of a medicine that holds fish back until its withdrawal has ended, a sign stands beside the site number, to be seen from the sea
and any other natural way in; not for the sedatives and anaesthetics of a routine sea-lice count. The program cannot see the
sign: it says when it must stand and when it can come down, on the site (Company › Sites) and as a treatment is saved, worked out
from the withdrawals as every page reads them (farm.health.withdrawal.Reader), never kept. It binds the site whoever treated, so
it is read as the system and says to everyone that a sign must stand; of a course the person may not read it says no more than
its end, as every withdrawal does (`farm.health.withdrawal.withheld`): not that it was an anaesthetic."""
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils.translation import gettext as _

from core import sealing
from farm.handling.withdrawal import harvest_from
from farm.models import Tank
from farm.stock import read as stock_read
from farm.stock.dates import shown_date

from . import withdrawal

DAY = timedelta(days=1)
TAKE_DOWN_DAYS = 14                 # how long after the last withdrawal ended the site still says that the sign can come down


@dataclass(frozen=True)
class Sign:
    """What the sign of one site does today, as whoever is looking may be told (`hidden`: fish they may not read are held)."""
    until: date = None              # up: the first day no fish here is held (None: unknown)
    about: bool = False
    units: tuple = ()               # up: the codes of the units whose fish are held
    hidden: bool = False
    anaesthetic: bool = False       # up: for nothing but anaesthetics, all given in courses the person may read
    down: date = None               # down since this day: the withdrawal of the last fish held here had ended

    def said(self):
        if self.down is not None:
            return _('It can come down: no fish here is in a withdrawal since %(date)s.') % {'date': shown_date(self.down)}
        if self.hidden:
            return _('It must stand beside the site number: fish here are in a withdrawal, some of them in confidential work that is '
                     'not shared with you.')
        said = _('It must stand beside the site number, seen from the sea and the way in: %(end)s (%(units)s).') % {
            'end': harvest_from(self.until, self.about), 'units': ', '.join(self.units)}
        if self.anaesthetic:
            said += ' ' + _('Not when it was the sedation of a routine sea-lice count.')
        return said


def _holds_back(hold):
    """Whether a hold is a duty to hold fish back: not the days of a course whose medicine has no withdrawal (0 days)."""
    rule = hold.rule
    return rule is None or bool(rule.degree_days or rule.days)


def _last_day(hold, today):
    """The last day until `today` that the hold's fish were here and held."""
    return min([today, *(day for day in (hold.left, hold.ends - DAY if hold.ends else None) if day is not None)])


def of_sites(sites):
    """{site id: Sign} of the sites whose sign must stand today, or can come down since a few days. One reader of the
    withdrawals for each today the sites are on, whatever the number of units."""
    with sealing.system('the withdrawal sign of a site: fish held in confidential work are held all the same'):
        units = {unit.pk: unit for unit in Tank.all_objects.filter(production_department__site__in=[site.pk for site in sites])
                 .select_related('production_department__site')}
        spans = stock_read.spans() if units else {}
        held, past = {}, {}
        for today, members in withdrawal.site_days(units.values()).items():
            here, first = {unit.pk for unit in members}, today - TAKE_DOWN_DAYS * DAY
            batch_ids = stock_read.between(spans, here, first, today)
            if not batch_ids:
                continue
            for hold in withdrawal.Reader(batch_ids, today, spans, first=first, last=today).lots():
                if hold.unit_id not in here or not _holds_back(hold) or max(hold.since, hold.start) > today:
                    continue
                site_id = units[hold.unit_id].production_department.site_id
                if hold.on(today):
                    held.setdefault(site_id, []).append(hold)
                else:
                    last = _last_day(hold, today)
                    if last >= max(first, hold.since, hold.start):
                        past[site_id] = max(last, past.get(site_id, last))
    unread = stock_read.withheld(list(units.values()))
    unsaid = withdrawal.withheld([hold for holds in held.values() for hold in holds])
    found = {site_id: Sign(down=last + DAY) for site_id, last in past.items() if site_id not in held}
    for site_id, holds in held.items():
        latest = max(holds, key=lambda hold: (hold.until is None, hold.until or date.min))
        found[site_id] = Sign(latest.until, latest.estimated or latest.waits,
                              tuple(sorted({units[hold.unit_id].code for hold in holds})),
                              hidden=any(hold.unit_id in unread for hold in holds),
                              anaesthetic=all(hold.treatment is not None and hold.treatment.sedates
                                              and (type(hold.source), hold.source.pk) not in unsaid for hold in holds))
    return found
