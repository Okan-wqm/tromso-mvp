"""Every rule of the reports, checked from scratch over all of them (the way farm/stock/integrity.py checks the stock): what
a filed report keeps is what it was filed with, and every filing the activity log holds still has its report. The services, the
forms and the database's triggers hold these on every write; this finds a row that got past them (a hand edit with the triggers
off, a restored backup, a bug). `manage.py check_reports` prints what it finds; the tests run it after their writes. Its messages
are for the developer, in English."""
from core import audit
from core.models import AuditLog
from farm.models import EscapeRecord

from .compute import FORMAT_VERSION
from .compute.common import content_hash
from .models import Report, ReportSnapshot

LEGACY = 0           # the format of a notice recorded on the health event before notices existed
HASH = 'Content hash'        # the filing's own line of its log entry (reports.services.submit, in the log's English)


def _filings():
    """{report id: (its name in the log, the hash of the content it was filed with)}, from the activity log: append-only, so it
    says what was filed whatever became of the rows."""
    return {entry.entity_id: (entry.entity_label, entry.changes[HASH][1]) for entry in AuditLog.objects.filter(
        entity_type=audit.entity_type_of(Report), changes__has_key=HASH).order_by('created_at')}


def _not_its_own(report, content):
    """In what the report's own row is not what its frozen content says it was filed as: its kind, period or day, the health
    event or the escape it tells of, and its site or facility. A site may be renamed or given another number after the filing, so it
    is another one only when nothing of it is as the content names it."""
    at, place = (report.site, content.get('identity')) if report.site_id else (report.facility, content.get('facility'))
    event, escape = content.get('health_event'), content.get('escape')
    own = [('kind', report.kind, content.get('kind'))]
    if report.period_start is not None:
        own.append(('period', report.period.key, content.get('period')))
    if report.occurred_on is not None:
        own.append(('day', report.occurred_on.isoformat(), content.get('occurred_on')))
    if report.health_event_id is not None:
        own.append(('health event', str(report.health_event_id), event.get('id') if isinstance(event, dict) else event))
    if report.escape_id is not None:
        own.append(('escape', str(report.escape.operation_id), escape and escape['id']))
    found = [f'its {what} is {row}, the content it was filed with says {filed}'
             for what, row, filed in own if filed is not None and row != filed]
    if place:
        names = {'site': at.name, 'site_code': getattr(at, 'code', None), 'lokalitetsnummer': getattr(at, 'lokalitetsnummer', None),
                 'name': at.name, 'approval_number': getattr(at, 'approval_number', None)}
        said = {key: place[key] for key in names if place.get(key) not in (None, '')}
        if said and not any(names[key] == value for key, value in said.items()):
            found.append(f'it is of {at}, the content it was filed with names {", ".join(map(str, said.values()))}')
    return found


def problems():
    """Every broken rule of the reports, as sentences; empty when they add up."""
    found, filings = [], _filings()
    snapshots = {snapshot.report_id: snapshot for snapshot in ReportSnapshot.objects.all()}
    reports = list(Report.all_objects.select_related('site', 'facility', 'health_event', 'escape', 'corrects'))
    for report in reports:
        name = f'{report.get_kind_display()} {report.pk}'
        snapshot, (_name, logged) = snapshots.get(report.pk), filings.pop(str(report.pk), ('', None))
        if report.submitted_at is None:
            if logged is not None:
                found.append(f'{name} is a draft, and the activity log has its filing.')
            if snapshot is not None:
                found.append(f'{name} is a draft and has a frozen content.')
        elif snapshot is None:
            found.append(f'{name} was filed and has no frozen content.')
        else:
            if snapshot.format_version not in (LEGACY, FORMAT_VERSION):
                found.append(f'{name} has a content of format {snapshot.format_version}, which this version does not know.')
            if snapshot.content_sha256 != content_hash(snapshot.content):
                found.append(f'{name}: the frozen content does not match its hash.')
            if logged not in (None, snapshot.content_sha256):
                found.append(f'{name}: the hash of the frozen content is not the one the activity log has of its filing.')
            found.extend(f'{name}: {said}.' for said in _not_its_own(report, snapshot.content))
        if report.corrects_id is not None:
            original = report.corrects
            if original.submitted_at is None:
                found.append(f'{name} corrects {original.pk}, which was never filed.')
            same = (original.kind, original.site_id, original.facility_id, original.period_start, original.occurred_on,
                    original.health_event_id, original.escape_id) == (
                report.kind, report.site_id, report.facility_id, report.period_start, report.occurred_on,
                report.health_event_id, report.escape_id)
            if not same:
                found.append(f'{name} corrects {original.pk}, which is not of the same report.')
        if report.health_event_id and report.site_id and report.health_event.site_id != report.site_id:
            found.append(f'{name} is of a site other than its health event’s.')
        if report.escape_id and report.site_id:
            line = EscapeRecord.all_objects.get(pk=report.escape_id).operation.movements.select_related(
                'unit__production_department').first()
            if line is None or line.unit.production_department.site_id != report.site_id:
                found.append(f'{name} is of a site other than its escape’s.')
    report_ids = {report.pk for report in reports}
    for report_id in snapshots:
        if report_id not in report_ids:
            found.append(f'A frozen content belongs to no report ({report_id}).')
    for report_id, (label, _hash) in filings.items():
        found.append(f'{label} ({report_id}) was filed, as the activity log says, and the report is gone: a filed report is '
                     f'never deleted.')
    return found
