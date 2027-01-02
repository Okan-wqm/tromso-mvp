"""Company › Administration › Server: what the farm's server said of itself last (ServerLine: its heartbeat's checks,
deploy/scripts/heartbeat.sh), in words for a person who does not run servers. Nothing is checked again here: the heartbeat's
verdict is the only one, and this module only says what it means and how old it is.

Past the platform owner's limit (core.platform.server_silent_minutes) the server is silent: then every check is not known, and
what it said last is named as that, with when. A word dated ahead of the clock is no fresher (core.elapsed.since).

A check's words (`Check.wrong`) are true of every way it can fail, "could not be asked" among them: the heartbeat's own line,
which says exactly what is wrong and may name folders and addresses, stays on the server. Every name the heartbeat gives a
check has its words here (core/tests_server_page.py holds the two together)."""
from dataclasses import dataclass, field
from datetime import timedelta

from django.contrib.auth.decorators import permission_required
from django.shortcuts import render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.timesince import timesince
from django.utils.translation import gettext as _, gettext_lazy, ngettext
from django.views.decorators.http import require_safe

from . import elapsed, platform
from .crud import render_page
from .durations import span_said
from .models import ServerLine
from .templatetags.dates import company_clock

POLL_SECONDS = 60
OK, NONE, WARNING, FAILING = (ServerLine.State.OK, ServerLine.State.NONE, ServerLine.State.WARNING, ServerLine.State.FAILING)
WORST_FIRST = (FAILING, WARNING, NONE, OK)
CHIP = {FAILING: 'critical', WARNING: 'warning', NONE: 'neutral', OK: 'ok'}


@dataclass(frozen=True)
class Check:
    group: str
    label: str              # a thing, not a sentence: it stands beside "In order" and beside "Not in order"
    wrong: str = ''         # what it means for the farm when it is not in order


GROUPS = (('backups', gettext_lazy('Backups')), ('called', gettext_lazy('Who is called')),
          ('program', gettext_lazy('The program')), ('sensors', gettext_lazy('Sensors')),
          ('records', gettext_lazy('The farm’s records')))
NO_CALL = gettext_lazy('It is not set up as it should be, or the watch outside the server did not take it: a failure may call nobody.')
CHECKS = {
    'backup': Check('backups', gettext_lazy('Backups and their copies off the server'), gettext_lazy(
        'A backup, its copy off the server or the care of the copies failed or is late, or this could not be asked. What was '
        'recorded after the last copy would be lost with the server.')),
    'backup proof': Check('backups', gettext_lazy('Trial restore of the newest backup'), gettext_lazy(
        'The last try to restore a backup failed, is overdue, is switched off or could not be asked: it is not known that the '
        'backups can be used.')),
    'disk': Check('program', gettext_lazy('Room on the disk'), gettext_lazy(
        'The disk is fuller than the limit set for it, or could not be measured. When it is full, nothing more can be '
        'recorded.')),
    'upgrade': Check('program', gettext_lazy('Upgrade of the program'), gettext_lazy(
        'A new version of the program, or the way back from one, was begun and stopped half way, and nobody is running it now; or '
        'the server cannot tell. Parts of the program may be missing until whoever runs the server goes on with it or takes it '
        'back.')),
    'release': Check('program', gettext_lazy('Last start of the program'), gettext_lazy(
        'The last start of the program did not end well. Whoever runs the server looks at it before the next restart.')),
    'client address': Check('program', gettext_lazy('Telling the visitors apart'), gettext_lazy(
        'Everybody counts as one visitor, or this could not be asked: too many tries by one person can keep all the others '
        'waiting at the sign-in.')),
    'certificate tls/fullchain.pem': Check('program', gettext_lazy('The certificate of the console'), gettext_lazy(
        'It ends soon, or cannot be read. Once it has ended, browsers refuse to open the console.')),
    'compose': Check('program', gettext_lazy('Contact with the parts of the program'), gettext_lazy(
        'The server could not ask the parts of the program how they are.')),
    'docker': Check('program', gettext_lazy('The system that runs the parts'), gettext_lazy(
        'The server could not ask the system that runs the parts of the program.')),
    'jobs': Check('program', gettext_lazy('Scheduled jobs')),
    'jobs loop': Check('program', gettext_lazy('Scheduled jobs'), gettext_lazy(
        'The scheduled jobs do not come round, or could not be asked: recurring tasks are not made and probe days not closed '
        'meanwhile.')),
    'sensors silence': Check('sensors', gettext_lazy('Arrival of sensor readings'), gettext_lazy(
        'No sensor reading has been stored for too long, or this could not be asked.')),
    'too old': Check('sensors', gettext_lazy('Age of the readings that arrive'), gettext_lazy(
        'A device sends readings older than the farm takes in, so they are not stored as readings, or this could not be asked. '
        'The device’s clock is most likely wrong.')),
    'kept loss': Check('sensors', gettext_lazy('Completeness of the sensor messages'), gettext_lazy(
        'Sensor messages were lost before they were stored, and nobody has said yet that they looked at it (Sensors › '
        'Sensors overview), or this could not be read.')),
    'kept waiting': Check('sensors', gettext_lazy('Storing of the sensor messages'), gettext_lazy(
        'Sensor messages wait to be stored, or it is not known whether any do. The server must not be restarted until this is '
        'in order.')),
    'sensors storage': Check('sensors', gettext_lazy('Keeping of the sensor data'), gettext_lazy(
        'Sensor data could be deleted by its age, its upkeep fails, or this could not be asked.')),
    'timescaledb': Check('sensors', gettext_lazy('Upkeep of the sensor history'), gettext_lazy(
        'The database’s own upkeep of the sensor history failed, is late or could not be asked: the disk fills faster.')),
    'probe days': Check('sensors', gettext_lazy('Closing of the probe days'), gettext_lazy(
        'Past probe days are not closed in time, or this could not be asked: medicine withdrawals wait for them and end later.')),
    'certificate mqtt/server.crt': Check('sensors', gettext_lazy('The certificate of the sensors’ broker'), gettext_lazy(
        'It ends soon, or cannot be read. Once it has ended, the sensors cannot send.')),
    'alarms worker': Check('called', gettext_lazy('Checking and sending of the alarms'), gettext_lazy(
        'The alarms are not being checked or not sent, or this could not be asked. Look at the units yourselves until it is in '
        'order.')),
    'alarms dead man': Check('called', gettext_lazy('A call when the alarms stop'), gettext_lazy(
        'Nobody is called when the server or its alarm worker stops, or this could not be read.')),
    'main check': Check('called', gettext_lazy('A call when a check fails'), NO_CALL),
    'kept loss check': Check('called', gettext_lazy('A call of its own for lost sensor messages'), NO_CALL),
    'too old check': Check('called', gettext_lazy('A call of its own for readings refused as too old'), NO_CALL),
}
# `service <name>`: the parts of the program (deploy/compose.yml), each with the group it is said in.
SERVICES = {
    'db': ('program', gettext_lazy('The database')), 'web': ('program', gettext_lazy('The console')),
    'jobs': ('program', gettext_lazy('The part for scheduled jobs')),
    'alarms': ('called', gettext_lazy('The alarm worker')), 'proxy': ('program', gettext_lazy('The web server')),
    'mosquitto': ('sensors', gettext_lazy('The sensors’ broker')),
    'ingest': ('sensors', gettext_lazy('The part that stores the readings')),
    'backup': ('backups', gettext_lazy('The part for backups')),
    'proof': ('backups', gettext_lazy('The part that tries the backups')),
}
NOT_RUNNING = gettext_lazy('This part of the program does not run, or does not answer as it should.')
# `jobs <name>`: a scheduled job that failed (deploy/web/jobs.sh).
JOBS = {
    'sensor_broker_sync': gettext_lazy('Scheduled job: the sensors’ passwords for their broker'),
    'generate_tasks': gettext_lazy('Scheduled job: recurring tasks'),
    'close_probe_days': gettext_lazy('Scheduled job: probe days'),
    'sensors_housekeeping': gettext_lazy('Scheduled job: clearing of old sensor messages'),
    'clearsessions': gettext_lazy('Scheduled job: clearing of ended sign-ins'),
    'clear_kept_sendings': gettext_lazy('Scheduled job: clearing of old copies of sent forms'),
}
JOB_FAILED = gettext_lazy('Its last run failed. It is tried again at its next turn.')
# `jobs check_...`: the records' own daily checks (CHECKS there), each with what the farm does about it.
RECORDS = {
    'check_stock': (gettext_lazy('Records of the fish'), gettext_lazy(
        'The records of the fish do not add up somewhere, or this check did not finish. Ask whoever runs the server for its '
        'list: it names each tank, batch and day. Put each right on the batch’s page, and do not rely on the numbers of '
        'those fish until then.')),
    'check_inventory': (gettext_lazy('Records of the store'), gettext_lazy(
        'What came into the store, was used and was counted does not add up somewhere, or this check did not finish. Ask '
        'whoever runs the server for its list: it names each item and day. Put each right in the store, and until then go '
        'by what stands on the shelf, not by the figure shown.')),
    'check_withdrawal': (gettext_lazy('Medicine withdrawal of the fish that left'), gettext_lazy(
        'Fish that may have gone to food left the farm inside a medicine withdrawal and nobody has answered for it, or this '
        'check did not finish. Ask whoever runs the server which fish and when, decide at once with the vet and the '
        'responsible manager what is to be done about them, and have the decision recorded.')),
    'check_hr': (gettext_lazy('Records of the staff'), gettext_lazy(
        'Something in the records of the staff does not agree, or this check did not finish. Ask whoever runs the server '
        'for its list: it names each person and record. Put each right under Company › HR.')),
    'check_reports': (gettext_lazy('Filed reports'), gettext_lazy(
        'A filed report is no longer what it was when it was filed, or does not fit the one it corrects, or this check did '
        'not finish. Ask whoever runs the server which report it is, and compare it with the copy that was sent in before '
        'you use it or correct it.')),
    'check_experiments': (gettext_lazy('Records of the experiments'), gettext_lazy(
        'A started experiment does not agree with its design somewhere, or this check did not finish. Ask whoever runs the '
        'server for its list: it names each experiment. Its lead puts it right on the experiment’s page before the results '
        'are used.')),
}
# The facts no check judges: (name, label, the check that judges what it is about).
FACTS = (('last dump', gettext_lazy('Last backup'), 'backup'), ('last ship', gettext_lazy('Last copy off the server'), 'backup'),
         ('last proof', gettext_lazy('Last proven restore'), 'backup proof'),
         ('disk used', gettext_lazy('Disk used'), 'disk'))


def check_of(name):
    """The words of the check of this name; a check this release does not know is shown by its name."""
    kind, _space, which = name.partition(' ')
    if kind == 'service' and which in SERVICES:
        return Check(*SERVICES[which], NOT_RUNNING)
    if kind == 'jobs' and which in JOBS:
        return Check('program', JOBS[which], JOB_FAILED)
    if kind == 'jobs' and which in RECORDS:
        return Check('records', *RECORDS[which])
    return CHECKS.get(name) or Check('program', name)


@dataclass(frozen=True)
class Row:
    label: str
    chip: str
    said: str               # the chip's words
    words: str = ''         # under the label
    status: str = ''        # the row's edge


@dataclass(frozen=True)
class Tile:
    label: str
    figure: str
    sub: str = ''
    status: str = ''


@dataclass(frozen=True)
class Told:
    tone: str
    title: str
    words: str = ''
    items: list = field(default_factory=list)


def _when(moment):
    return date_format(company_clock(moment), 'DATETIME_FORMAT')


def _ago(moment, now):
    if elapsed.ahead(moment, now):
        return _('Not known')
    gone = elapsed.between(moment, now)
    return _('%(age)s ago') % {'age': span_said(gone) if gone < timedelta(minutes=1) else timesince(moment, now, depth=1)}


def _told(lines, said_at, now, silent):
    """The page's first sentence: how the server is, or why that is not known."""
    if said_at is None:
        return Told('warning', _('Nothing has been heard from this server yet.'), _(
            'Its own check is set up when the server is installed: ask whoever runs it. Until then nothing is known here of its '
            'backups, its disk or its jobs.'))
    if silent:
        title = (_('The server’s last word is dated ahead of the clock, so how old it is is not known.')
                 if elapsed.ahead(said_at, now) else
                 _('Nothing has been heard from the server for %(age)s.') % {'age': timesince(said_at, now, depth=2)})
        return Told('critical', title, _(
            'How it is now is not known: its backups, its jobs and its alarms may have stopped. What it said last, %(when)s, '
            'stands below. Ask whoever runs the server to look at it now.') % {'when': _when(said_at)})
    for state, tone in ((FAILING, 'critical'), (WARNING, 'warning')):
        found = [str(check_of(line.name).label) for line in lines if line.state == state]
        if found:
            title = (ngettext('%(count)d check of the server is not in order.', '%(count)d checks of the server are not in order.',
                              len(found)) if state == FAILING else
                     ngettext('%(count)d check of the server gives a warning.', '%(count)d checks of the server give a warning.',
                              len(found))) % {'count': len(found)}
            return Told(tone, title, items=found)
    return Told('ok', _('No check of the server is out of order.'))


def _row(line, silent):
    check, state = check_of(line.name), line.state
    if silent:
        return Row(check.label, 'stale', _('Not known'), _('Last said: %(state)s') % {'state': line.get_state_display()})
    return Row(check.label, CHIP[state], line.get_state_display(), check.wrong if state in (FAILING, WARNING) else '',
               CHIP[state] if state in (FAILING, WARNING) else '')


def _tile(name, label, judge, facts, states, now, silent):
    fact, state = facts.get(name), states.get(judge)
    status = CHIP[state] if state in (FAILING, WARNING) and not silent else ''
    if fact is None:
        return Tile(label, _('Not yet') if state == NONE and not silent else _('Not known'), status=status)
    if fact.moment is None:
        figure, sub = f'{fact.amount} %', ''
    else:
        figure, sub = _ago(fact.moment, now), _when(fact.moment)
    if silent:
        return Tile(label, _('Not known'), _('Last said: %(state)s') % {'state': sub or figure})
    return Tile(label, figure, sub, status)


def state(now=None):
    """The page: what the server said last, how old that is, and what it means."""
    now = now or timezone.now()
    lines = list(ServerLine.objects.all())
    said_at = min((line.said_at for line in lines), default=None)
    limit = platform.server_silent_minutes()
    silent = said_at is None or elapsed.since(said_at, now) > timedelta(minutes=limit)
    checks = [line for line in lines if line.state]
    known = [*CHECKS, *(f'service {name}' for name in SERVICES)]
    checks.sort(key=lambda line: (WORST_FIRST.index(line.state) if not silent else 0,
                                  known.index(line.name) if line.name in known else len(known), line.name))
    facts, states = {line.name: line for line in lines if not line.state}, {line.name: line.state for line in checks}
    heard = Tile(_('Heard from the server'), _ago(said_at, now) if said_at else _('Not yet'), _when(said_at) if said_at else '',
                 'critical' if silent and said_at else '')
    return {
        'told': _told(checks, said_at, now, silent), 'said_at': said_at, 'silent': silent, 'limit': limit,
        'tiles': [heard, *(_tile(*fact, facts, states, now, silent) for fact in FACTS)] if lines else [],
        'groups': [(label, rows) for key, label in GROUPS
                   if (rows := [_row(line, silent) for line in checks if check_of(line.name).group == key])],
        'poll_seconds': POLL_SECONDS,
    }


def _allowed(view):
    return permission_required('core.view_serverline', raise_exception=True)(require_safe(view))


@_allowed
def server(request):
    return render_page(request, 'core/server.html', {'title': _('Server'), 'eyebrow': _('Administration'), **state()})


@_allowed
def server_now(request):
    """The page's body alone, as the page asks for it again (frontend/poll.ts): a page left open never keeps the last good word."""
    return render(request, 'core/_server.html', state())
