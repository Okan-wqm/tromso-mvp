"""The health controls of a site (LAW-16; akvakulturdriftsforskriften § 13, § 50, § 50a and § 62, read on lovdata.no on
2026-11-03): a veterinarian or a fish-health biologist controls the fish so many times a year, by what the site produces and how
many fish it has; with fish for a part of the year the number is reduced in proportion. The numbers are rows a person may edit
(farm.models.HealthControlRule, Setup › Reference data › Health controls). A control is a health event of the kind "Vet or
fish-health visit"; two on one day are one. Said on Company › Sites and on Operations › Health events: how many of how many this
year, and when there should have been more by now; and on a live delivery, how old the last one is (`before_delivery`). Nothing is
refused.

The fish are the production fish of the whole site, the most it held on a day of the year (farm.stock.read.production_changes),
the visits every one of the site: the duty is the site's, and a visit to confidential work left out would call it behind when it
is not. Both are read as the system, and what is said of them is numbers alone: that some of the visits are in confidential work,
never the day of one whoever is looking may not read (its event is on no list of theirs). Fish there today are taken to stay until
the end of the year."""
from calendar import isleap
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils.translation import gettext as _

from core import sealing
from farm.models import HealthControlRule, HealthEvent
from farm.models.health import EventKind
from farm.stock import read as stock_read
from farm.stock.dates import shown_date, site_today

from . import withdrawal

DAY = timedelta(days=1)


@dataclass(frozen=True)
class Controls:
    """The health controls of one site this year, until today."""
    form: str                       # its production form, '' when it is not set
    held: int                       # how many there were
    last: date = None               # the last one, of any year
    asked: int = None               # how many the rule asks for in the year; None: no rule holds for the site
    by_now: int = 0                 # how many of them by today, spread evenly over the days with fish
    came: date = None               # the day the site got the fish it has, from empty; None: it has none
    rule: object = None
    unread: bool = False            # some of this year's are in confidential work whoever is looking may not read ...
    last_unread: bool = False       # ... and so is the last one: its day is not said

    @property
    def behind(self):
        return self.asked is not None and self.held < self.by_now

    def said(self):
        if self.asked is not None:
            said = [_('%(held)s of %(asked)s this year') % {'held': self.held, 'asked': self.asked}]
        elif self.form or self.came is None:
            return ''
        else:
            said = [_('%(held)s this year. How many are asked for is not known: the site’s production form is not set.') % {
                'held': self.held}]
        if self.unread:
            said.append(_('some of them in confidential work that is not shared with you'))
        if self.behind:
            said.append(_('%(count)s should have been made by now; none is recorded') % {'count': self.by_now} if self.last is None
                        else _('%(count)s should have been made by now') % {'count': self.by_now} if self.last_unread
                        else _('%(count)s should have been made by now; the last one was on %(date)s') % {
                            'count': self.by_now, 'date': shown_date(self.last)})
        return ' · '.join(said)


def _held_fish(events, today):
    """(the most production fish the site held on a day of this year, the days of it with fish until today, the day the fish it
    has now came, or None) after the ledger's `events` (stock_read.production_changes)."""
    first, fish, most, days, came, since = date(today.year, 1, 1), 0, 0, 0, None, None
    for day, _order, _pk, change in [*events, (today + DAY, 0, None, 0)]:
        if fish > 0:                                                    # held from `since` until this change
            days += max(0, (min(day, today + DAY) - max(since, first)).days)
            if day > first:
                most = max(most, fish)
        if day > today:
            break
        came = day if fish <= 0 < fish + change else came if fish + change > 0 else None
        fish, since = fish + change, day
        if day >= first:
            most = max(most, fish)
            days += int(fish <= 0 and change < 0)                       # the day they left, they were there
    return most, min(days, (today - first).days + 1), came


def of_sites(sites, on=None):
    """{site id: Controls} of these sites today (`on`: on that day), four queries whatever their number (one more for a person
    from whom something is hidden)."""
    rules, wanted = defaultdict(list), {site.pk: site for site in sites}
    if not wanted:
        return {}
    for rule in HealthControlRule.objects.order_by('from_fish'):
        rules[rule.production_form].append(rule)
    with sealing.system('the health controls of a site: how many, of every fish and visit there'):
        changes = stock_read.production_changes(list(wanted))
        visits = defaultdict(lambda: defaultdict(set))                  # {site id: {day: the ids of its visits}}
        for site_id, day, pk in HealthEvent.objects.filter(site__in=wanted, kind=EventKind.VET_VISIT).values_list(
                'site_id', 'date', 'pk'):
            visits[site_id][day].add(pk)
    now = {site_id: on or site_today(site) for site_id, site in wanted.items()}
    made = {site_id: sorted(day for day in visits[site_id] if day <= now[site_id]) for site_id in wanted}
    hidden = withdrawal.hidden_rows(HealthEvent, {pk for site_id, days in made.items() for day in days
                                                  if day.year == now[site_id].year or day == days[-1]
                                                  for pk in visits[site_id][day]})
    found = {}
    for site_id, site in wanted.items():
        today, days_made = now[site_id], made[site_id]
        most, days, came = _held_fish(changes.get(site_id, []), today)
        unread = {day for day in days_made if visits[site_id][day] <= hidden}
        facts = {'form': site.production_form, 'held': sum(day.year == today.year for day in days_made),
                 'last': days_made[-1] if days_made else None, 'came': came,
                 'unread': any(day.year == today.year for day in unread),
                 'last_unread': bool(days_made) and days_made[-1] in unread}
        rule = next((rule for rule in reversed(rules[site.production_form]) if most and most >= rule.from_fish), None)
        if rule is None:
            found[site_id] = Controls(**facts)
            continue
        year = 365 + isleap(today.year)
        left = (date(today.year, 12, 31) - today).days if came is not None else 0
        found[site_id] = Controls(**facts, asked=max(1, round(rule.per_year * (days + left) / year)),
                                  by_now=rule.per_year * days // year, rule=rule)
    return found


def before_delivery(unit, day):
    """[note] of the health controls before fish of `unit` leave the site alive on `day`: that none was made since the site got its
    fish (§ 13), or that the last one is older than its rule allows (§ 62: three weeks), else when it was. Nothing for a site no
    rule holds for."""
    site = unit.production_department.site
    controls = of_sites([site], on=day)[site.pk] if site is not None else None
    if controls is None or controls.rule is None:
        return []
    said, last, oldest = {'site': site.name}, controls.last, controls.rule.before_delivery_days
    if last is None or controls.came is not None and last < controls.came:
        return [_('No health control at %(site)s is recorded since its fish came: at least one is made before fish leave the site '
                  '(akvakulturdriftsforskriften § 13).') % said]
    said['date'] = shown_date(last)
    old = oldest is not None and last < day - timedelta(days=oldest)
    if old:
        said.update(days=oldest, reference=controls.rule.reference or _('Reference data › Health controls'))
    if controls.last_unread:                                            # counted all the same, its day not said
        return [_('The last health control at %(site)s is more than %(days)s days old, and in confidential work that is not shared '
                  'with you. Before fish leave alive the last one is at most %(days)s days old (%(reference)s).') % said if old
                else _('The last health control at %(site)s is in confidential work that is not shared with you.') % said]
    if old:
        return [_('The last health control at %(site)s was on %(date)s. Before fish leave alive the last one is at most %(days)s '
                  'days old (%(reference)s).') % said]
    return [_('The last health control at %(site)s was on %(date)s.') % said]
