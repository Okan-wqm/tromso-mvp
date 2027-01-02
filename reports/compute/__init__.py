"""Each kind of report's computation from the farm's records (one module per kind) and the one entry point the pages,
the exports, the filing and the "still matches?" check all call, so they cannot disagree."""
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from core import sealing

from .. import periods
from ..kinds import KINDS, ReportKind
from . import biomass, cleaner, lice, notices, slaughter, smolt
from .common import FORMAT_VERSION, Result, content_hash, fingerprint, fingerprints, flatten, said_to  # noqa: F401

# The kinds whose computation is built; a report of another kind cannot be started yet.
COMPUTE = {
    ReportKind.SEA_LICE: lambda report: lice.compute(report.site, report.period, report),
    ReportKind.SMOLT: lambda report: smolt.compute(report.site, report.period),
    ReportKind.CLEANER_FISH: lambda report: cleaner.compute(report.site, report.period, report),
    ReportKind.BIOMASS: lambda report: biomass.compute(report.site, report.period, report),
    ReportKind.SLAUGHTER_PLANNED: lambda report: slaughter.compute(report.facility, report.period,
                                                                    correction=bool(report.corrects_id)),
    ReportKind.LAND_STOCK: notices.land_stock,
    ReportKind.SITE_IN_USE: notices.site_change,
    ReportKind.SITE_EMPTIED: notices.site_change,
    ReportKind.ESCAPE: notices.event,
    ReportKind.DISEASE: notices.event,
    ReportKind.WELFARE: notices.event,
}


# The rows each kind reads, for the fingerprint, without computing a figure: what "the records no longer give what was
# filed" is checked by on the list, so the list never folds a ledger.
# The version of the rows each kind reads for its fingerprint, when they changed (1 before): a filed report keeps the
# version it was filed under (ReportSnapshot.scope_version), and is compared with the rows of that version, so a change of
# the rule flags no filing that was made under the old one (cross-review 2, 12). The version is the module's own
# (SCOPE_VERSION, with what changed), the default of its scope(): one source (cross-review 3, 7).
SCOPE_VERSIONS = {ReportKind.SEA_LICE.value: lice.SCOPE_VERSION,
                  ReportKind.SLAUGHTER_PLANNED.value: slaughter.SCOPE_VERSION,
                  ReportKind.BIOMASS.value: biomass.SCOPE_VERSION}

SCOPE = {
    ReportKind.SEA_LICE: lambda report, version, units: lice.scope(report.site, report.period, units, version),
    ReportKind.SMOLT: lambda report, version, units: smolt.scope(report.site, report.period, units),
    ReportKind.CLEANER_FISH: lambda report, version, units: cleaner.scope(report.site, report.period, units),
    ReportKind.BIOMASS: lambda report, version, units: biomass.scope(report.site, report.period, units, version),
    ReportKind.SLAUGHTER_PLANNED: lambda report, version, units: slaughter.scope(report.facility, report.period,
                                                                                 version=version),
    ReportKind.LAND_STOCK: lambda report, version, units: notices.land_stock_scope(report, units),
    ReportKind.SITE_IN_USE: lambda report, version, units: notices.site_change_scope(report, units),
    ReportKind.SITE_EMPTIED: lambda report, version, units: notices.site_change_scope(report, units),
    ReportKind.ESCAPE: lambda report, version, units: notices.event_scope(report),
    ReportKind.DISEASE: lambda report, version, units: notices.event_scope(report),
    ReportKind.WELFARE: lambda report, version, units: notices.event_scope(report),
}


def scope_version(kind):
    """The version of the rows a report of `kind` reads now (SCOPE_VERSIONS)."""
    return SCOPE_VERSIONS.get(str(kind), 1)


def scope(report, version=None, units=None):
    """The rows the report reads, as `compute` reads them (a pair of label and queryset each); of `version` (default:
    the current one), for a report filed under an earlier one. `units`: its site's units (stock.site_units), when they were
    read for several of its reports."""
    return SCOPE[report.kind](report, version or scope_version(report.kind), units)


# The kinds filed while their period runs, as their rules ask: the lice week and the planned slaughter.
FILED_WITHIN = (ReportKind.SEA_LICE, ReportKind.SLAUGHTER_PLANNED)


def before_its_end(kind, period, moment=None):
    """Whether a report of `kind` for `period` filed at `moment` (default: now) is filed before the period is over (the day in
    Oslo), so that its figures cannot be whole: such a filing is warned of, logged, and leaves the report owed until it is
    corrected (HRP-9). Never one of FILED_WITHIN, nor a notice."""
    return period is not None and kind not in FILED_WITHIN and periods.oslo_today(moment) <= period.end


def compute(report):
    """The report's Result as the records give it now, with the contact person the authority can ask (every report
    names one, Mattilsynet's `kontaktperson`). Read as the system: a legal figure counts every unit, a sealed
    experiment's too (core.sealing; who may open a report is the right to read reports, owner amendment C1)."""
    with sealing.system('the regulatory report'):
        result = COMPUTE[report.kind](report)
    result.content['contact'] = {'name': report.contact_name, 'email': report.contact_email,
                                 'phone': report.contact_phone}
    if not all(value.strip() for value in result.content['contact'].values()):
        result.problems.append(_('Give the contact person’s name, e-mail and telephone (the Contact person tab).'))
    if report.submitted_at is None and before_its_end(report.kind, report.period):
        result.warnings.append(_('%(period)s is not over before the end of %(day)s: what is recorded after this moment is '
                                 'not in the report. Filed now, it stays owed until it is corrected.') % {
            'period': report.period.label(), 'day': formats.date_format(report.period.end, 'DATE_FORMAT')})
    return result


def deadline_of(kind, place, period):
    """THE deadline of a report of `kind` for `place` (a site, or a slaughter facility) and `period` (a date in Oslo;
    None for a notice, filed at once): the rule's, and for a planned slaughter slaughter.deadline. The due list asks here,
    and every report through `deadline` (audit F-101: four readers once worked it out three ways)."""
    rule = KINDS[kind].deadline
    if rule is None or period is None:
        return None
    if kind == ReportKind.SLAUGHTER_PLANNED:
        return slaughter.deadline(place, period)
    return rule(period)


def _notice_owed(report):
    """notices.late_from of a notice as it is written now."""
    with sealing.system('the regulatory report'):
        return notices.late_from(report.kind, report.site, report.health_event or report.escape, report)


def overdue(report, now=None):
    """Whether a report not filed yet is past its deadline: the day in Oslo, and for a notice owed at once the moment
    notices.late_from gives (12a-G4). Never a correction (HRP-11), nor one closed without filing (the due list says it with its
    reason)."""
    if report.submitted_at is not None or report.corrects_id or report.is_closed:
        return False
    if report.period is None:
        return (now or timezone.now()) >= _notice_owed(report)[1]
    return report.deadline is not None and periods.oslo_today(now) > report.deadline


def lateness(report, submitted_at):
    """(the deadline, whether a filing at `submitted_at` comes after it) kept with the filing: for a notice the day it was
    owed from. A correction has neither (its first filing's stand)."""
    if report.corrects_id:
        return None, None
    if report.period is None:
        day, late = _notice_owed(report)
        return day, submitted_at >= late
    last = deadline(report)
    return last, last is not None and periods.oslo_today(submitted_at) > last


def deadline(report):
    """The report's deadline (Report.deadline, the list, the page, the filing): the one recorded when it was filed, which
    later records do not move, else deadline_of. A correction has none of its own: the deadline was the first filing's, which
    keeps it and whether it was late (HRP-11). A notice says "at once" until it is filed, and keeps the day it was owed from."""
    if report.submitted_at is not None and (report.deadline_on is not None or report.period is None):
        return report.deadline_on
    if report.corrects_id:
        return None
    return deadline_of(report.kind, report.facility if report.facility_id else report.site, report.period)
