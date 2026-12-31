"""A site's reports of one year on one page: every week, month and year it reports for with where it stands (not due yet, to
file, a draft, overdue, filed, filed on records that changed since, closed, nothing to report, not counted), the way into each,
what is missing, and the notices and the yearly duties outside this system beside them.

No rule of its own: what is owed, by when and why not is the due list's (due.due_of), whether the records still give what was
filed too (due.no_longer_match), the kinds are the site's by its type and production form (due.owed). The planned slaughter is
reported per slaughter facility, not per site (kinds.BY_FACILITY), so it is not here."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from urllib.parse import urlencode

from django.db.models import Min, Q
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy

from farm.stock.dates import shown_date

from . import due, periods
from .kinds import EVENTS, KINDS, PERIODIC, SITE, ReportKind
from .models import DueClosure, Report

NOT_DUE, NOTHING, UNCOUNTED, DUE, DRAFT, OVERDUE, FILED, CHANGED, CLOSED = (
    'not_due', 'nothing', 'uncounted', 'due', 'draft', 'overdue', 'filed', 'changed', 'closed')
# Each state's words and its chip (templates/ui/_chip.html).
STATES = {
    NOT_DUE: (gettext_lazy('Not due yet'), 'neutral'), NOTHING: (gettext_lazy('Nothing to report'), 'neutral'),
    UNCOUNTED: (gettext_lazy('Not counted'), 'nodata'), DUE: (gettext_lazy('To file'), 'accent'),
    DRAFT: (gettext_lazy('Draft'), 'note'), OVERDUE: (gettext_lazy('Overdue'), 'critical'),
    FILED: (gettext_lazy('Filed'), 'ok'), CHANGED: (gettext_lazy('Records changed since'), 'warning'),
    CLOSED: (gettext_lazy('Closed without filing'), 'neutral'),
}
MISSING = (OVERDUE, CHANGED, DUE, DRAFT)           # what waits for a person, the most pressing first


@dataclass(frozen=True)
class Item:
    """One report of the year: a period's, or a notice (`period` None)."""
    kind: str
    period: object
    state: str
    note: str = ''            # its deadline, when it was filed, or why there is none
    url: str = ''             # the report, or the page that starts it for who may
    name: str = ''            # a notice's own: what it is about

    @property
    def words(self):
        return STATES[self.state][0]

    @property
    def tone(self):
        return STATES[self.state][1]

    @property
    def alike(self):
        """What the page puts periods beside each other on one line by: they stand alike, and there is nothing to open."""
        return self.url or (self.state, self.note)

    @property
    def label(self):
        """What it is, on a line of its own: Sea lice · Week 5 of 2026."""
        return f'{ReportKind(self.kind).label} · {self.name or self.period.label()}'


@dataclass(frozen=True)
class Month:
    name: str
    cells: tuple              # (the kind's name, its Items of the month) for each kind the page has a column of


@dataclass
class Year:
    site: object
    year: int
    headings: tuple = ()                            # the weekly and monthly kinds it reports: the table's columns
    months: list = field(default_factory=list)      # its Months; none for a site with no such kind
    others: list = field(default_factory=list)      # the yearly reports and the notices
    duties: list = field(default_factory=list)      # reports.duties.DutyLine of the year
    not_set_up: object = None                       # due.SetUp

    @property
    def items(self):
        return [item for month in self.months for _name, items in month.cells for item in items] + self.others

    @property
    def missing(self):
        """What waits for a person, the most pressing first: owed and not filed, or filed on records that changed since."""
        return sorted((item for item in self.items if item.state in MISSING), key=lambda item: MISSING.index(item.state))


def periods_of(grain, year):
    """The periods of `year`: its months, itself, or the ISO weeks numbered in it."""
    if grain == periods.WEEK:                       # 4 January is always in week 1, 28 December in the last one
        return periods.periods_between(grain, date(year, 1, 4), date(year, 12, 28))
    return periods.periods_between(grain, date(year, 1, 1), date(year, 12, 31))


def years_of(site, today=None):
    """The years to choose from, the newest first: from the site's reports-from date, or its first report's, to this one."""
    this = (today or periods.oslo_today()).year
    first = Report.objects.filter(site=site).aggregate(first=Min('period_start'))['first']
    return list(range(this, min((day.year for day in (site.reports_from, first) if day), default=this) - 1, -1))


def of(site, year, user, today=None):
    """The Year of `site` (a Site), with the ways in `user` may use."""
    today = today or periods.oslo_today()
    asked = {grain: periods_of(grain, year) for grain in (periods.WEEK, periods.MONTH, periods.YEAR)}
    # its first week may begin in the year before it, its last end in the year after
    span = min(asked[periods.WEEK][0].start, date(year, 1, 1)), max(asked[periods.WEEK][-1].end, date(year, 12, 31))
    reports = Report.objects.filter(site=site).filter(Q(period_start__isnull=True) | Q(period_start__range=span))
    wanted = {period for found in asked.values() for period in found}
    owed, existing = due.due_of(site, reports, wanted.__contains__, span, today)
    rows = {(row.kind, row.period): row for row in owed.rows if row.period is not None}
    changed = {report.pk for report in due.no_longer_match(today, reports.filter(
        Q(period_start__isnull=False) | Q(occurred_on__isnull=True) | Q(occurred_on__year=year)))}
    closed = {(row.kind, row.period_start): row.reason
              for row in DueClosure.objects.filter(site=site, period_start__range=span)}
    may_start = user.has_perm('reports.add_report')

    def way(report=None, row=None):
        if report is not None:
            return reverse('reports:report_detail', args=[report.pk])
        return f"{reverse('reports:report_create')}?{urlencode(row.start_query)}" if may_start and row is not None else ''

    def standing(filed, draft):
        """(state, note, address) of what was filed, and of the correction started of it."""
        note = _('filed %(day)s') % {'day': shown_date(periods.oslo_today(filed.submitted_at))}
        if draft is not None:
            note = _('%(filed)s; a correction is started') % {'filed': note}
        return CHANGED if filed.pk in changed else FILED, note, way(draft or filed)

    def item(kind, period):
        row = rows.get((kind, period))
        filed, draft = existing.standing(existing.get((kind, site.pk, None, period.start, None)))
        if row is not None:
            state = OVERDUE if row.overdue else DRAFT if row.report else DUE
            return Item(kind, period, state, ' · '.join(part for part in (
                _('by %(day)s') % {'day': shown_date(row.deadline)}, _('Draft') if row.overdue and row.report else '',
                row.note) if part), way(row.report or row.corrects, row))
        if filed is not None:
            state, note, url = standing(filed, draft)
            return Item(kind, period, state, note, url)
        if (kind, period.start) in closed:
            return Item(kind, period, CLOSED, closed[kind, period.start], way(draft))
        if draft is not None:
            return Item(kind, period, DRAFT, url=way(draft))
        if period.end >= today:
            return Item(kind, period, NOT_DUE)
        if site.reports_from is None:
            return Item(kind, period, UNCOUNTED, _('no reports-from date'))
        if period.end < site.reports_from:
            return Item(kind, period, NOTHING, _('before the reports-from date'))
        if set_up is not None and set_up.species and owes[kind] == due.SALMONID:      # not known to be salmonids, or not
            return Item(kind, period, UNCOUNTED, _('no official code for %(species)s') % {
                'species': ', '.join(set_up.species)})
        return Item(kind, period, NOTHING, _('no fish it is asked for'))

    set_up = next(iter(owed.not_set_up), None)
    owes = {**{key[0]: due.ANY for key in existing}, **dict(due.owed(site))}       # and any other kind it has a report of
    kinds = [kind for kind in PERIODIC if KINDS[kind].scope == SITE and kind in owes]
    columns = [(ReportKind(kind).label, kind, asked[KINDS[kind].grain]) for kind in kinds if KINDS[kind].grain != periods.YEAR]
    found = Year(site, year, tuple(name for name, _kind, _periods in columns),
                 duties=[line for line in owed.duties if line.year == year], not_set_up=set_up)
    for month in asked[periods.MONTH] if columns else ():
        found.months.append(Month(month.label(), tuple(
            (name, [item(kind, period) for period in each if _month_of(period) == month]) for name, kind, each in columns)))
    found.others = [item(kind, asked[periods.YEAR][0]) for kind in kinds if KINDS[kind].grain == periods.YEAR]
    found.others += _notices(owed.rows, reports, year, way, standing, existing)
    return found


def _month_of(period):
    """The month a period stands in on the page: a week's by its Thursday, as the week is numbered."""
    if period.grain == periods.WEEK:
        return periods.Period.of(periods.MONTH, period.start + timedelta(days=3))
    return period


def _notices(rows, reports, year, way, standing, existing):
    """The notices of the year: those owed, by the day of what they are about, and those written, the newest first."""
    found, written = [], set()
    for row in rows:
        if row.period is None and (day := _day_of(row)).year == year:
            found.append((day, Item(row.kind, None, OVERDUE if row.overdue else DRAFT if row.report else DUE,
                                    _('at once'), way(row.report or row.corrects, row), row.about or shown_date(day))))
            written |= {report.pk for report in (row.report, row.corrects) if report is not None}
    for report in reports:
        if report.kind not in EVENTS or report.corrects_id is not None:
            continue
        filed, draft = existing.standing(report)
        day = (draft or filed).occurred_on or periods.oslo_today(report.created_at)       # a draft may give no day yet
        if day.year != year or {each.pk for each in (filed, draft) if each is not None} & written:
            continue
        state, note, url = standing(filed, draft) if filed is not None else (DRAFT, '', way(draft))
        found.append((day, Item(report.kind, None, state, note, url, shown_date(day))))
    return [item for _day, item in sorted(found, key=lambda each: each[0], reverse=True)]


def _day_of(row):
    """The day a notice owed is about: its health event's, its escape's, or the day fish came or left."""
    if row.event is None:
        return row.occurred_on
    return row.event.operation.date if row.kind == ReportKind.ESCAPE else row.event.date
