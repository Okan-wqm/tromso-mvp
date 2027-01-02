"""What the health records read of the notices (farm/health/notices.py, D-4): which health events Mattilsynet has been told
of, with which diagnosis, and where a person starts the notice for one. The farm never imports the reports; this provider is
registered in the app's `ready()`."""
from urllib.parse import urlencode

from django.db.models import Exists, OuterRef
from django.urls import reverse

from farm.health.notices import Notified

from .kinds import ReportKind
from .models import HEALTH_EVENT_KINDS, Report


def diagnosis_told(content):
    """The diagnosis the frozen content of a filed notice names, '' when it names none. A notice recorded before notices existed
    (format 0) has it at its top, beside the event's id."""
    event = content.get('health_event')
    return (event.get('diagnosis') if isinstance(event, dict) else content.get('diagnosis')) or ''


def standing_notices(events):
    """{health event id: its disease notice as it stands now} of the events that have one: a draft (the first notice or a
    correction), else what was filed last. An event has one first notice and every report one correction at most
    (uq_regulatory_reports_event_notice, uq_regulatory_reports_correction), so one is left that nothing corrects."""
    corrected = Exists(Report.objects.filter(corrects=OuterRef('pk')))
    return {report.health_event_id: report for report in Report.objects.filter(
        ~corrected, kind=ReportKind.DISEASE, health_event__in=events)}


class DiseaseNotices:
    def told(self, events):
        """{health event id: Notified} of the events a notice was filed for (a disease notice, or a welfare notice that
        came of the event): when and with which receipt is the first filing's, the diagnoses are those the notices name as
        they were filed last, so what a correction replaced is not told any more. Of two filed in one minute the first is the
        one made first: a correction is made after what it corrects."""
        filed = list(Report.objects.filter(kind__in=HEALTH_EVENT_KINDS, health_event__in=events,
                                           submitted_at__isnull=False).select_related('snapshot').order_by('submitted_at', 'created_at'))
        replaced = {report.corrects_id for report in filed}
        first, diagnoses = {}, {}
        for report in filed:
            first.setdefault(report.health_event_id, report)
            if report.pk not in replaced:
                diagnoses.setdefault(report.health_event_id, set()).add(diagnosis_told(report.snapshot.content))
        return {event: Notified(report.submitted_at, report.reference, frozenset(diagnoses.get(event, ())) - {''})
                for event, report in first.items()}

    def start_url(self, event, user):
        """Where a person who may start reports goes to notify of the event: the new-notice page filled from it, or the page
        of the notice it has already, a draft to file or a filed one to correct (a second notice is refused); where a person who
        may only tell Mattilsynet of a health event records that they did (reports/notice.py); '' for a person who may neither."""
        if not user.has_perm('reports.add_report'):
            return (f'{reverse("reports:notice")}?{urlencode({"health_event": event.pk})}'
                    if user.has_perm('reports.notify_report') else '')
        standing = standing_notices([event]).get(event.pk)
        if standing is not None:
            return reverse('reports:report_detail', args=[standing.pk])
        return f'{reverse("reports:report_create")}?{urlencode({"health_event": event.pk})}'
