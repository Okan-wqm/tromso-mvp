"""What is due: which reports and notices the farm owes the authorities now, read from the records, never stored
(docs/regulatory-reports.md, 5.2).

A site owes reports by what it produces and what it holds. Its **production form** (juveniles, food fish, broodstock) and
its type decide which, its **reports-from** date says from when they are listed (the periods before were filed elsewhere), and
the fish it held decide which periods: a week or month in which it held no fish of the kind owes nothing. A site that holds fish
and has no reports-from date or no production form is listed as "not set up for reports", never hidden. The periods run from
the reports-from date to the last closed one, minus those that have a filed report; a draft stays listed with its deadline
and an overdue mark, one the records do not ask for too: a person started it, and only a person takes it away (`_started`). Slaughter is owed per slaughter facility and week from the harvest plan, an escape or a disease from the
records of it with no filed notice. Every date is a calendar day in Europe/Oslo, whatever clock a site keeps.

Nothing here computes a figure of a report: that is reports/compute; this decides only which reports exist to be started."""
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta


from django.db.models import Exists, OuterRef, Prefetch, Q

from core import sealing
from core.platform import correction_window_days

from farm.health import assessment, diseases, notices
from django.utils import formats, timezone
from django.utils.translation import gettext as _, gettext_lazy

from farm.models import (
    Batch, EscapeRecord, HealthEvent, OpeningBalance, Site, SlaughterFacility, StockMovement, Tank,
)
from farm.harvest.read import went_for_food
from farm.models.harvest import FacilityStatus
from farm.models.species import SALMONID_CODES
from farm.stock.dates import shown_date
from farm.stock.read import Presence

from . import compute, health, periods
from .kinds import EVENTS, KINDS, PERIODIC, ReportKind
from . import duties
from .models import HEALTH_EVENT_KINDS, SITE_NOTICES, DueClosure, OutsideDutyDone, Report

SEA_SITE = Site.Type.SEA_CAGE
PRODUCTION_FORM = Site.ProductionForm
ANY, SALMONID, CLEANER, PRODUCTION = 'any', 'salmonid', 'cleaner', 'production'


@dataclass(frozen=True)
class DueRow:
    """One report owed: its kind, for whom (a site, a slaughter facility), the period (None for a notice), the deadline
    (None for a notice, which is filed at once), whether it has passed (a notice: compute.notices.late_from), the draft already started (or None), and
    the health event or escape a notice is about. `corrects`: the filed notice that no longer tells what is owed (its
    correction is what is owed, not a new report), and `note` says why."""
    kind: str
    place: object
    period: object = None
    deadline: date = None
    overdue: bool = False
    report: object = None
    event: object = None
    corrects: object = None
    note: str = ''
    occurred_on: object = None          # the day of a notice about no record: a site taken into use or emptied

    @property
    def about(self):
        """The health event or the escape a notice is about, as the pages name it; '' for a report of a period."""
        if self.event is None:
            return ''
        return str(self.event)

    @property
    def start_query(self):
        """The new-report page's address query that starts it: ?kind=&site= (or &facility=), &period=, &health_event= or
        &escape=."""
        query = {'kind': self.kind}
        if self.kind in (ReportKind.DISEASE, ReportKind.WELFARE):
            query['health_event'] = self.event.pk
        elif self.kind == ReportKind.ESCAPE:
            query['escape'] = self.event.pk
        else:
            query['facility' if self.kind == ReportKind.SLAUGHTER_PLANNED else 'site'] = self.place.pk
        if self.period is not None:
            query['period'] = self.period.key
        if self.occurred_on is not None:
            query['occurred_on'] = self.occurred_on.isoformat()
        return query


@dataclass
class SetUp:
    """A site that holds fish and is not set up for its reports: what is missing (its reports-from date, its production
    form, the official code of the species it holds: a species without one is not known to be a salmonid)."""
    site: object
    reports_from: bool = False
    production_form: bool = False
    species: list = field(default_factory=list)


DUE, UP_TO_DATE, NOT_DUE = 'due', 'up_to_date', 'not_due'
# The kinds of a site, the periodic ones first; a slaughter facility has the planned slaughter alone.
SITE_KINDS = tuple(kind for kind in PERIODIC if KINDS[kind].scope == 'site') + EVENTS
NO_FISH = {SALMONID: gettext_lazy('no salmonids in the sea at %(site)s since %(date)s'),
           CLEANER: gettext_lazy('no cleaner fish held at %(site)s since %(date)s'),
           PRODUCTION: gettext_lazy('no production fish held at %(site)s since %(date)s'),
           ANY: gettext_lazy('no fish held at %(site)s since %(date)s')}


@dataclass(frozen=True)
class Line:
    """Where one kind of report stands for one site or facility: due (`count` of them), up to date, or not due, and in
    plain words why when nothing is due."""
    kind: str
    place: object
    status: str
    reason: str = ''
    count: int = 0


@dataclass
class DueList:
    rows: list = field(default_factory=list)
    not_set_up: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    closed: list = field(default_factory=list)
    duties: list = field(default_factory=list)       # reports.duties.DutyLine: the annual duties outside this system

    def lines_of(self, kind):
        return [line for line in self.lines if line.kind == kind]


def owed(site):
    """[(kind, the fish that make it owed)] a site owes by its type and production form. Sea lice follow the salmonids at a
    sea site whatever it produces (§ 2 lakselusforskriften); the others follow the production form (D-13): juveniles the
    smolt report, food fish and broodstock at sea the monthly biomass, food fish at sea the cleaner fish too, and on land
    or in fresh water the yearly stock (§ 44a)."""
    sea = site.type == SEA_SITE
    form = site.production_form
    found = [(ReportKind.SEA_LICE, SALMONID)] if sea else []
    if form == PRODUCTION_FORM.SETTEFISK:
        found.append((ReportKind.SMOLT, ANY))
    if sea:
        # The cleaner-fish report is owed by every sea site whatever its permit (Altinn: "Gjelder alle typer
        # akvakulturtillatelser ... for fisk med produksjon i sjøvann").
        found.append((ReportKind.CLEANER_FISH, CLEANER))
    if form in (PRODUCTION_FORM.MATFISK, PRODUCTION_FORM.STAMFISK):
        found.append((ReportKind.BIOMASS, PRODUCTION) if sea else (ReportKind.LAND_STOCK, ANY))
    elif form == PRODUCTION_FORM.SETTEFISK and not sea:
        # Cleaner-fish juveniles and broodstock on land are under § 44a too (§ 3 i).
        found.append((ReportKind.LAND_STOCK, CLEANER))
    return found


def _category(batch):
    species = batch.species
    return {SALMONID: species.official_code in SALMONID_CODES, CLEANER: species.is_cleaner_fish,
            PRODUCTION: not species.is_cleaner_fish, ANY: True}


@sealing.reads_as_system('the regulatory due list')   # a duty is owed whoever looks (review F6): a sealed tank's
# notifiable disease is owed too; a row names its kind, its site and the event's diagnosis and day, as the filing does
def due(today=None):
    """The DueList as of `today` (in Oslo)."""
    today = today or periods.oslo_today()
    found = DueList()
    existing = _existing()
    found.closed = list(DueClosure.objects.select_related('site', 'facility', 'closed_by'))
    sites = list(Site.objects.order_by('name'))
    units = defaultdict(set)
    for unit_id, site_id in Tank.all_objects.filter(production_department__site__in=sites).values_list(
            'pk', 'production_department__site'):
        units[site_id].add(unit_id)
    presence = Presence.whether(set().union(*units.values()))                  # of every site at once
    for site in sites:
        _site(site, presence.only(units[site.pk]), today, existing, found)
    _slaughter(today, existing, found.rows)
    _escapes(today, existing, found.rows)
    _diseases(today, existing, found.rows)
    _lines_of_notices(sites, found, _unexplained(today, existing, found.rows))
    _lines_of_slaughter(found)
    _started(existing, today, found.rows)
    found.rows.sort(key=lambda row: (not row.overdue, row.deadline or date.min, str(row.kind), str(row.place)))
    found.duties.sort(key=lambda line: (line.status != duties.OVERDUE, line.deadline, line.site.name, line.duty.code))
    return found


@sealing.reads_as_system('the regulatory due list')   # as `due`, for one site
def due_of(site, reports, within, days, today=None):
    """(the DueList of `site` alone, its Existing): the periods `within` tells of, all in `days` (the first and the last),
    by the rules of `due`, and its notices of those days (one that is of a day outside them may be missing or be said of the
    day before). `reports`: the reports it may have started for them (reports/site_year.py: one year of them)."""
    today = today or periods.oslo_today()
    found, existing = DueList(), _existing(reports, site)
    # when the site was emptied is asked of every later day too (_site_notices)
    presence = Presence.of_units(list(Tank.all_objects.filter(production_department__site=site).values_list('pk', flat=True)),
                                 days[0], None if reports_its_use(site) else days[1])
    _site(site, presence, today, existing, found, within)
    _escapes(today, existing, found.rows, site)
    _diseases(today, existing, found.rows, site)
    _unexplained(today, existing, found.rows, site)
    _started(existing, today, found.rows, within)
    return found, existing


class Existing(dict):
    """The reports started, by key, their corrections, and the keys a person closed with a reason (DueClosure)."""
    closed = frozenset()
    done = {}
    corrections = {}
    site_notices = {}                   # (kind, site id) -> the notices that a site was taken into use or emptied

    def standing(self, report):
        """(what was filed last, the draft after it) of the report and its corrections; None for the one there is not."""
        filed = None
        while report is not None and report.submitted_at is not None:
            filed, report = report, self.corrections.get(report.pk)
        return filed, report


def _existing(reports=None, site=None):
    """{(kind, site id, facility id, period start, event id): the live original report} of every report started (`reports`:
    of these, of the one `site`)."""
    index, one = Existing(), {} if site is None else {'site': site}
    index.done = {(record.duty, record.site_id, record.year): record
                  for record in OutsideDutyDone.objects.filter(**one).select_related('recorded_by')}
    index.closed = frozenset((closure.kind, closure.site_id, closure.facility_id, closure.period_start, None)
                             for closure in DueClosure.objects.filter(**one))
    index.corrections, index.site_notices = {}, {}
    for report in Report.objects.all() if reports is None else reports:
        if report.corrects_id is not None:
            index.corrections[report.corrects_id] = report
            continue
        if report.kind in SITE_NOTICES:
            index.site_notices.setdefault((report.kind, report.site_id), []).append(report)
            continue
        key = (report.kind, report.site_id, report.facility_id, report.period_start,
               report.health_event_id or report.escape_id)
        index[key] = report
    return index


def _row(kind, place, period, today, existing, event=None):
    """The row of a report owed, or None when it was filed already. One filed before its period was over is owed until it is
    corrected (compute.before_its_end)."""
    key = (kind, place.pk if isinstance(place, Site) else None,
           place.pk if kind == ReportKind.SLAUGHTER_PLANNED else None, period.start if period else None,
           event.pk if event is not None else None)
    filed, draft = existing.standing(existing.get(key))
    if key in existing.closed or filed is not None and not compute.before_its_end(kind, period, filed.submitted_at):
        return None
    deadline = compute.deadline_of(kind, place, period)          # the one deadline (F-101)
    late = (today > deadline if deadline is not None else event is not None and filed is None
            and _asked_at(today) >= compute.notices.late_from(kind, place, event, draft)[1])
    return DueRow(kind, place, period, deadline, late, draft, event,
                  corrects=filed if draft is None else None,
                  note=_('filed on %(day)s, before the period was over') % {'day': formats.date_format(
                      periods.oslo_today(filed.submitted_at), 'DATE_FORMAT')} if filed is not None else '')


def _started(existing, today, rows, within=None):
    """Adds the drafts nothing in the records asks for (a site not set up for its reports, a period before its reports-from date, a
    month without fish): the list of reports says such a draft is overdue, so the count over it does too. `within`: only the periods
    it says yes to, and no notice (reports/site_year.py lists the notices written itself). Not one closed with a reason, and not one
    of a period still open before its deadline."""
    listed = {row.report.pk for row in rows if row.report is not None}
    notices_written = [] if within is not None else [each for found in existing.site_notices.values() for each in found]
    for key, report in [*existing.items(), *((None, each) for each in notices_written)]:
        period = report.period
        if report.submitted_at is not None or report.pk in listed or key in existing.closed:
            continue
        if within is not None and (period is None or not within(period)):
            continue
        place = report.facility if report.facility_id else report.site
        deadline = compute.deadline_of(report.kind, place, period) if period is not None else None
        late = today > deadline if deadline is not None else compute.overdue(report, _asked_at(today))
        if period is not None and period.end >= today and not late:
            continue
        rows.append(DueRow(ReportKind(report.kind), place, period, deadline, late, report, occurred_on=report.occurred_on,
                           note=_('started by hand: the records do not say it is owed')))


def _asked_at(today):
    """The moment the list is asked for: now, or the start of another day it is asked as of."""
    return timezone.now() if today == periods.oslo_today() else datetime.combine(today, time.min, periods.OSLO)


def _site(site, presence, today, existing, found, within=None):
    """The rows of a site: the periods from its reports-from date to the last closed one in which it held the fish of each
    kind it owes (`within`: of these only those it says yes to), or what is missing for it to be listed; and a line for each
    periodic kind, owed or not, with the reason when nothing is due. `presence`: when its units held fish."""
    owed_kinds = dict(owed(site))
    holds = bool(presence.timelines)              # a live line in one of its units, ever (farm.stock.read)
    batches = Batch.all_objects.select_related('species').in_bulk({batch for _unit, batch in presence.timelines})
    uncoded = sorted({str(batch.species) for batch in batches.values() if not batch.species.official_code})
    if (site.reports_from is None or not site.production_form or uncoded) and holds:
        found.not_set_up.append(SetUp(site, reports_from=site.reports_from is None,
                                      production_form=not site.production_form, species=uncoded))
    _site_notices(site, today, existing, presence, found)
    salmonids = any(_category(batch)[SALMONID] for batch in batches.values())
    found.duties.extend(duties.lines_of(site, today, existing.done, salmonids))
    for kind in SITE_KINDS:
        if KINDS[kind].grain == 'event':
            continue
        if kind not in owed_kinds:
            found.lines.append(Line(kind, site, NOT_DUE, _not_owed(site, kind)))
        elif site.reports_from is None:
            found.lines.append(Line(kind, site, NOT_DUE, _('no reports-from date: its periods are not counted')))
        else:
            found.lines.append(_periodic_line(site, kind, owed_kinds[kind], today, existing, presence, batches, found, within))


def reports_its_use(site):
    """Whether a site tells when it is taken into use and emptied (§ 44a): one of food fish or broodstock on land."""
    return site.type != SEA_SITE and site.production_form in (PRODUCTION_FORM.MATFISK, PRODUCTION_FORM.STAMFISK)


def _stays(presence):
    """[[the day fish came to an empty site, the day the last of them left or None]] from the ledger's counts."""
    change = defaultdict(int)
    for days, counts in presence.timelines.values():
        for day, count, before in zip(days, counts, [0, *counts]):
            change[day] += count - before
    stays, held = [], 0
    for day in sorted(change):
        before, held = held, held + change[day]
        if before <= 0 < held:
            stays.append([day, None])
        elif held <= 0 < before:
            stays[-1][1] = day
    return stays


def _site_notices(site, today, existing, presence, found):
    """A site taken into use, or emptied, on or after its reports-from date with no filed notice (12a-G8), from the days its
    first fish came and its last left. Fish the farm already had (an opening balance) take no site into use. A notice is of
    the stay it is dated in: the deliveries that follow the first, or a day the site stood empty, tell of the same one."""
    if site.reports_from is None or not reports_its_use(site):
        return
    stays = _stays(presence)
    already = set(OpeningBalance.objects.filter(
        operation__is_deleted=False, operation__movements__unit__production_department__site=site).values_list(
        'operation__date', flat=True)) if stays else set()
    following = [day for day, _left in stays[1:]] + [None]
    for (came, left), again in zip(stays, following):
        for kind, day, until in ((ReportKind.SITE_IN_USE, None if came in already else came, left),
                                 (ReportKind.SITE_EMPTIED, left, again)):
            if day is None or day < site.reports_from or day > today:
                continue
            of_it = [existing.standing(report) for report in existing.site_notices.get((kind, site.pk), ())]
            of_it = [(filed, draft) for filed, draft in of_it
                     if day <= (draft or filed).occurred_on and (until is None or (draft or filed).occurred_on < until)]
            if any(filed is not None for filed, _draft in of_it):
                continue
            draft = next((draft for _filed, draft in of_it), None)
            late = _asked_at(today) >= compute.notices.late_from(kind, site, report=draft, day=day)[1]
            found.rows.append(DueRow(kind, site, None, None, late, draft, note=shown_date(day), occurred_on=day))


def _periodic_line(site, kind, fish, today, existing, presence, batches, found, within=None):
    """The rows owed of a periodic kind at a site, added to the list, and its line."""
    rows, with_fish, open_fish = [], 0, False
    of_it = {batch_id for batch_id, batch in batches.items() if _category(batch)[fish]}
    there = presence.days_of(lot for lot in presence.timelines if lot[1] in of_it)
    left = iter(there)
    stay = next(left, None)
    for period in periods.periods_between(KINDS[kind].grain, site.reports_from, today - timedelta(days=1)):
        if within is not None and not within(period):
            continue
        while stay is not None and stay[1] is not None and stay[1] < period.start:       # both run on in time
            stay = next(left, None)
        if stay is None or stay[0] > period.end:
            continue
        if period.end >= today:
            open_fish = True                          # a period still open is owed when it has closed
            continue
        with_fish += 1
        row = _row(kind, site, period, today, existing)
        if row is not None:
            rows.append(row)
    found.rows.extend(rows)
    if rows:
        return Line(kind, site, DUE, count=len(rows))
    if with_fish:
        return Line(kind, site, UP_TO_DATE, _('every period since %(date)s with fish is filed') % {
            'date': shown_date(site.reports_from)})
    if open_fish:
        return Line(kind, site, NOT_DUE, _('owed once the month or week now running has closed'))
    return Line(kind, site, NOT_DUE, NO_FISH[fish] % {'site': site.name, 'date': shown_date(site.reports_from)})


def ruled_out(site, kind):
    """Why a site can never owe a kind, by its type: '' when it can (12a-G7). A report of a kind ruled out is not started by
    hand (reports/forms.py). A production form or a reports-from date not given yet, or a period without fish, rules nothing
    out: a person may know what the records do not."""
    sea = site.type == SEA_SITE
    if kind in (ReportKind.SEA_LICE, ReportKind.CLEANER_FISH) and not sea:
        return _('%(site)s is not a sea site') % {'site': site.name}
    if kind == ReportKind.BIOMASS and not sea:
        return _('%(site)s is on land: it reports its yearly stock') % {'site': site.name}
    if kind == ReportKind.SMOLT and sea and site.production_form != PRODUCTION_FORM.SETTEFISK:
        return _('%(site)s is not a juvenile (settefisk) site') % {'site': site.name}
    if kind == ReportKind.LAND_STOCK and sea:
        return _('%(site)s is at sea: it reports the monthly biomass') % {'site': site.name}
    if kind in SITE_NOTICES and sea:
        return _('only a site of food fish or broodstock on land reports it')
    return ''


def _not_owed(site, kind):
    """Why a site does not owe a periodic kind: its type or its production form (the same rules `owed` applies)."""
    if kind in (ReportKind.SEA_LICE, ReportKind.CLEANER_FISH):
        return _('%(site)s is not a sea site') % {'site': site.name}
    if not site.production_form:
        return _('site not set up: no production form')
    if site.production_form == PRODUCTION_FORM.OTHER:
        # Chapters 1, 2, 3 and 7 only apply to "annen produksjon" (§ 3 l); what else follows is not known (Q10).
        return _('research or other production reports none of the juvenile, biomass or yearly stock reports (§ 3 l: '
                 'only chapters 1, 2, 3 and 7 apply to it; unverified, Q10)')
    if kind == ReportKind.SMOLT:
        return _('%(site)s is not a juvenile (settefisk) site') % {'site': site.name}
    if kind == ReportKind.BIOMASS:
        if site.production_form == PRODUCTION_FORM.SETTEFISK:
            return _('a juvenile site reports smolt, not the monthly biomass')
        return _('%(site)s is on land: it reports its yearly stock') % {'site': site.name}
    if site.type == SEA_SITE:
        return _('%(site)s is at sea: it reports the monthly biomass') % {'site': site.name}
    return _('only a site of food fish, broodstock or cleaner-fish juveniles on land reports it')


def _lines_of_notices(sites, found, assessing):
    """The lines of the notices of every site: an escape, a listed disease, or a land site taken into use or emptied, owed,
    or why none is; a welfare event is started by a person when something happens, and an increased mortality still being
    assessed (`assessing`, of `_unexplained`) says what the regulation asks of it from its first day (LAW-13)."""
    counts = {}
    for row in found.rows:
        if row.kind in EVENTS:
            counts[(row.kind, row.place.pk)] = counts.get((row.kind, row.place.pk), 0) + 1
    nothing = {ReportKind.ESCAPE: _('no escape without a filed notice since %(date)s'),
               ReportKind.DISEASE: _('no listed disease without a filed notice since %(date)s'),
               ReportKind.SITE_IN_USE: _('no fish came to the empty site without a filed notice since %(date)s'),
               ReportKind.SITE_EMPTIED: _('the site was not emptied without a filed notice since %(date)s')}
    for site in sites:
        for kind in EVENTS:
            if kind in nothing and (kind not in SITE_NOTICES or reports_its_use(site)):
                if site.reports_from is None:
                    found.lines.append(Line(kind, site, NOT_DUE, _('no reports-from date: nothing is counted')))
                elif counts.get((kind, site.pk)):
                    found.lines.append(Line(kind, site, DUE, count=counts[(kind, site.pk)]))
                else:
                    found.lines.append(Line(kind, site, NOT_DUE, nothing[kind] % {
                        'date': shown_date(site.reports_from)}))
            elif kind == ReportKind.WELFARE:
                if counts.get((kind, site.pk)):
                    found.lines.append(Line(kind, site, DUE, count=counts[(kind, site.pk)]))
                elif site.pk in assessing:
                    found.lines.append(Line(kind, site, NOT_DUE, ' '.join(_still_unclear(event) for event in assessing[site.pk])))
                else:
                    found.lines.append(Line(kind, site, NOT_DUE, _(
                        'no increased mortality has stayed unexplained for 14 days; otherwise started by a person '
                        'when an event happens')))
            elif not site.production_form:
                found.lines.append(Line(kind, site, NOT_DUE, _('site not set up: no production form')))
            else:
                found.lines.append(Line(kind, site, NOT_DUE,
                                        _('only a site of food fish or broodstock on land reports it')))


def _lines_of_slaughter(found):
    """The planned slaughter of every active slaughter facility (and any other that has a plan): due, or why not."""
    counts = {}
    for row in found.rows:
        if row.kind == ReportKind.SLAUGHTER_PLANNED:
            counts[row.place.pk] = counts.get(row.place.pk, 0) + 1
    facilities = SlaughterFacility.objects.filter(
        Q(status=FacilityStatus.ACTIVE) | Q(pk__in=list(counts))).order_by('name')
    for facility in facilities:
        if counts.get(facility.pk):
            found.lines.append(Line(ReportKind.SLAUGHTER_PLANNED, facility, DUE, count=counts[facility.pk]))
        else:
            found.lines.append(Line(ReportKind.SLAUGHTER_PLANNED, facility, NOT_DUE,
                                    _('no planned or recorded harvest to %(facility)s is waiting for its notice') % {
                                        'facility': facility.name}))


def _slaughter(today, existing, rows):
    """A planned slaughter per facility and week, from the first week the site reports (its reports-from date): the duty
    arises from the harvest, planned or done (restkontrollforskriften § 9a), so a harvest that was never planned owes it
    too, and a week stays owed after it has passed until the notice is filed or a person closes it with a reason."""
    weeks, planned = {}, {}
    # Open or done, where it counts (slaughter.placed): a plan whose harvest was voided is planned again and still owed.
    plans = list(compute.slaughter.plans())
    wasted = {item.pk for item in compute.slaughter.wasted_of(plans)}      # destroyed or ensiled: no slaughter to report
    for item in plans:
        if item.pk in wasted:
            continue
        site = item.unit.production_department.site
        facility, day = compute.slaughter.placed(item)
        if site is None or site.reports_from is None or day < site.reports_from:
            continue
        key = (facility.pk, periods.Period.of(periods.WEEK, day))
        weeks[key] = facility
        planned.setdefault(key, []).append(item)
    # Every other harvest for food there ever was: those of a plan are owed with it.
    went = went_for_food(besides=[item.operation_id for item in plans if item.operation_id])
    since = dict(Site.all_objects.filter(reports_from__isnull=False).values_list('pk', 'reports_from'))
    unplanned = {(facility_id, periods.Period.of(periods.WEEK, day)) for facility_id, day, site_id in went
                 if site_id in since and day >= since[site_id]} - weeks.keys()
    facilities = SlaughterFacility.all_objects.in_bulk({facility_id for facility_id, _week in unplanned})
    weeks.update({key: facilities[key[0]] for key in sorted(unplanned, key=lambda key: (key[1].start, facilities[key[0]].name))})
    for (facility_id, period), facility in weeks.items():
        row = _row(ReportKind.SLAUGHTER_PLANNED, facility, period, today, existing)
        if row is not None:
            rows.append(replace(row, note=compute.slaughter.planned_late(planned.get((facility_id, period), ()), row.deadline)))


def _escapes(today, existing, rows, only=None):
    """An escape since its site's reports-from date (D-6) with no filed notice (`only`: at this site)."""
    lines = Prefetch('operation__movements', StockMovement.objects.select_related(
        'unit__production_department__site').order_by('id'))
    for escape in EscapeRecord.objects.select_related('operation').prefetch_related(lines):
        first = next(iter(escape.operation.movements.all()), None)
        site = first.unit.production_department.site if first is not None else None
        if (site is None or site.reports_from is None or escape.operation.date < site.reports_from
                or only is not None and site != only):
            continue
        row = _row(ReportKind.ESCAPE, site, None, today, existing, escape)
        if row is not None:
            rows.append(row)


def _diseases(today, existing, rows, only=None):
    """A health event of a listed disease, suspected or confirmed, since its site's reports-from date with no filed notice
    of that disease (the health records' own rule, farm/health/notices.py: asked once for all the events). When its notice was
    filed with another diagnosis, what is owed is the correction of it: a second notice of an event is refused."""
    events = list(HealthEvent.objects.filter(diagnosis__in=diseases.NOTIFIABLE, **({'site': only} if only else {}))
                  .select_related('site'))
    pending = [event for event in notices.pending(events) or []
               if event.site.reports_from is not None and event.date >= event.site.reports_from]
    if not pending:
        return
    told, standing = notices.told(pending), health.standing_notices(pending)
    for event in pending:
        report = standing.get(event.pk)
        filed = report is not None and report.submitted_at is not None
        late = not filed and _asked_at(today) >= compute.notices.late_from(ReportKind.DISEASE, event.site, event, report)[1]
        rows.append(DueRow(ReportKind.DISEASE, event.site, None, None, late, None if filed else report, event,
                           corrects=report if filed else None, note=notices.told_otherwise(told, event)))


def _unexplained(today, existing, rows, only=None):
    """A welfare notice for an event whose cause is still unclear after its second assessment (§ 7 second paragraph: notify as
    soon as practicable; farm/health/assessment.py): from the day the event says it was assessed again, whatever its kind
    (the paragraph names other signs of disease and a reduced production rate too), and an increased mortality from the end
    of the 14 days the regulation gives for it. Giving the event a diagnosis, or closing it with its outcome, says the cause
    is clear and ends the duty. And a welfare notice at once for an event serious for the welfare of the fish, whatever its cause
    and also once it is closed (akvakulturdriftsforskriften § 14; farm/health/notices.py `owes`), unless its disease is one that is
    notified as such (`_diseases`). Returns the mortalities whose second assessment is still to come, {site id: [event]}: the
    site's line says what is asked of them (`_still_unclear`)."""
    unexplained = Q(kind=HealthEvent.Kind.MORTALITY) | Q(reassessed_on__isnull=False)
    events = list(HealthEvent.objects.filter(unexplained & Q(diagnosis='', closed_on__isnull=True) | Q(serious_welfare=True),
                                             **({'site': only} if only else {}))
                  .exclude(diagnosis__in=diseases.NOTIFIABLE).select_related('site'))
    told, assessing = notices.told(events) or {}, {}
    for event in reversed(events):                          # the oldest first
        if event.pk in told or event.site.reports_from is None or event.date < event.site.reports_from:
            continue
        if assessment.owed_from(event) > today:
            assessing.setdefault(event.site_id, []).append(event)
            continue
        row = _row(ReportKind.WELFARE, event.site, None, today, existing, event)
        if row is not None:
            rows.append(row)
    return assessing


def _still_unclear(event):
    """What § 7 second paragraph asks of an increased mortality with no cause yet, and when its notice is owed."""
    return _('The increased mortality of %(day)s has no cause yet. %(asked)s If the cause is still unclear after the second one, '
             'notify Mattilsynet at once, also before that day: give the event the day of the second assessment, and its notice is '
             'due here. When the cause is known, give the event its diagnosis or close it (Operations › Health).') % {
        'day': shown_date(event.date), 'asked': assessment.asked(event)}


@sealing.reads_as_system('the regulatory due list')
def no_longer_match(today=None, reports=None):
    """The filed reports (of these `reports` alone, when given), not replaced by a correction, whose records have changed
    since they were filed. Only the rows a report reads are compared (compute.scope), never its figures; a report of a
    period that closed before the correction window (core.platform) cannot change and is not read again, a notice (it has
    no period) always is.

    A notice of a health event is listed when what it says of the event changed, not when the event's row did: closing the
    event is the normal end of every one, and changes nothing that was told. A planned slaughter likewise: deleting the unit
    its harvest emptied changes no figure of it (HRP-5). So such a report whose rows changed, and only it, is computed again
    (services.differences, as its page does)."""
    from .services import differences
    today = today or periods.oslo_today()
    recent = today - timedelta(days=correction_window_days())
    filed = ((Report.objects if reports is None else reports)
             .filter(submitted_at__isnull=False).exclude(snapshot__format_version=0)
             .filter(Q(period_start__isnull=True) | Q(period_start__gte=recent - timedelta(days=366)))   # a year at most
             .annotate(has_filed_correction=Exists(Report.objects.filter(corrects=OuterRef('pk'),
                                                                         submitted_at__isnull=False)))
             .select_related('snapshot', 'site', 'facility').defer('snapshot__content'))
    # A period older than the backdating window cannot change; a notice has no window and is always read again.
    asked = [report for report in filed
             if not (report.is_superseded or report.period and report.period.end < recent)]
    units = {site: compute.stock.site_units(site) for site in {report.site for report in asked if report.site_id}}
    scopes = [compute.scope(report, version=report.snapshot.scope_version,                       # as it was filed
                            units=units.get(report.site)) for report in asked]
    found = []
    for report, scope, now in zip(asked, scopes, compute.fingerprints(scopes)):
        # the database's word that nothing changed is enough; that something did is asked of the rows themselves
        filed_with = report.snapshot.sources_fingerprint
        if now == filed_with or compute.fingerprint(scope) == filed_with:
            continue
        if report.kind in (*HEALTH_EVENT_KINDS, ReportKind.SLAUGHTER_PLANNED):
            now = differences(report)
            if not (now['figures'] or now['identity']):
                continue
        found.append(report)
    return found
