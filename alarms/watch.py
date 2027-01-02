"""Whether the alarms are being checked and their notifications sent now, read from the alarm worker's row
(alarms.AlarmWorkerStatus) on the database's clock: the one verdict the health check (manage.py alarm_worker_health), the
pages' notice ({% alarm_watch %}), the dead man (alarms/worker.py) and the worker's own restart read. One query.

- `never`: no worker has ever run on this database: no alarm has been raised and nobody has been told of anything;
- `stopped`: the worker stopped (it says so when it ends);
- `stale`: no pass has finished for longer than the worker's own `stale_after` (it was killed, hangs, or cannot reach the
  database): nothing is being checked;
- `failing`: passes finish, but a step of each has failed for that long (the steps that failed are said): part of the
  alarms is not checked;
- `sender`: the alarms are checked, but the outbox's sender has not gone through the outbox for that long (its thread
  died or hangs): nobody is told;
- `undeliverable`: critical notifications of unacknowledged alarms (open or cleared) have failed longer than the
  escalation time (alarms/outbox.py): their people are not reached; or the alarm system's own alarm that alarms reach
  nobody has itself told nobody for that long (alarms/sources.py `untold`);
- otherwise the alarms are checked and sent, the last pass `age` seconds ago."""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models.functions import Now
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from core import elapsed
from core.dates import company_zone

from .models import AlarmWorkerStatus, WorkerState

NEVER, STOPPED, STALE, FAILING, SENDER, UNDELIVERABLE = (
    'never', 'stopped', 'stale', 'failing', 'sender', 'undeliverable')

HIDDEN = '…'
SECRET_LETTERS = 4             # a shorter setting ("x", "no") is no secret: its letters would be cut out of every sentence
# The names a secret goes by, in a setting's name and in a text.
_SECRET = r'passw|passphrase|pwd|secret|token|api.?key|credential|authorization|cookie'
_HIDES = (
    (re.compile(r'\b(\w[\w+.-]*://)\S+'), rf'\1{HIDDEN}'),                      # an address: its sign-in, its path's token
    (re.compile(rf'(?i)([\w-]*(?:{_SECRET})[\w-]*)["\']?\s*[=:].*'), rf'\1{HIDDEN}'),        # what follows such a name
    (re.compile(r'(?i)\b(bearer|basic)\s+\S+'), rf'\1 {HIDDEN}'),
    (re.compile(r'\S+@\S+'), HIDDEN),                                           # name:password@host, an e-mail address
    (re.compile(r'"[^"]*"|\'[^\']*\'|“[^”]*”'), HIDDEN),                         # a value quoted: a record's name
    (re.compile(r'\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{16,}'), HIDDEN),        # a key or an id by its look
)


def _secrets(value, named=False):
    """The texts held under a secret's name in `value`, walked down its dicts."""
    if isinstance(value, dict):
        for key, each in value.items():
            yield from _secrets(each, bool(re.search(rf'(?i){_SECRET}|_key$', str(key))))
    elif named and isinstance(value, str) and len(value) >= SECRET_LETTERS:
        yield value


def error_said(text):
    """An error's text as it may be kept on the worker's row and shown to whoever reads the alarms: its first line, with
    every secret this deployment holds, every address, sign-in, quoted value and key left out ("…"). An exception says
    what it was given: a transport's address with its token, a password, a row's values (XCK-11). The whole of it is in
    the worker's log."""
    said = next((line.strip() for line in str(text).splitlines() if line.strip()), '')
    held = _secrets({name: getattr(settings, name) for name in dir(settings) if name.isupper()})
    for secret in sorted(set(held), key=len, reverse=True):
        said = said.replace(secret, HIDDEN)
    for pattern, instead in _HIDES:
        said = pattern.sub(instead, said)
    return said


@dataclass(frozen=True)
class Watch:
    reason: str                     # '' when checked, else one of the reasons above
    last_pass_at: datetime | None   # when a pass last finished
    last_ok_pass_at: datetime | None
    since: datetime | None          # since when it is so: the last good pass, the last round, the oldest undelivered
    age: timedelta | None           # how long ago the last pass finished, on the database's clock
    failed_steps: str = ''
    row: AlarmWorkerStatus | None = None

    @property
    def checked(self):
        return not self.reason

    @property
    def said(self):
        """Why the alarms are not checked or not sent, since when, in words ('' while they are): the pages' notice
        (templates/alarms/_watch_notice.html) and the Control centre's sign."""
        if self.checked:
            return ''
        words = {'since': date_format(self.since.astimezone(company_zone()), 'DATETIME_FORMAT') if self.since else '',
                 'steps': self.failed_steps, 'count': self.row.undeliverable if self.row is not None else 0}
        return {
            NEVER: _('The alarms are NOT being checked: no alarm worker has run here. No alarm is raised and nobody is told.'),
            STOPPED: _('The alarms are NOT being checked since %(since)s: the alarm worker stopped. No alarm is raised and nobody is '
                       'told until it runs again.'),
            STALE: _('The alarms are NOT being checked since %(since)s: the alarm worker does not answer. No alarm is raised and '
                     'nobody is told until it runs again.'),
            SENDER: _("The alarm notifications are NOT being sent since %(since)s: the alarm worker's sender does not answer. The "
                      'alarms are raised and listed, but nobody is told.'),
            UNDELIVERABLE: ngettext(
                '%(count)s critical notification cannot be delivered, queued %(since)s: its people are NOT reached. Look at the open '
                'alarms and tell them another way.',
                '%(count)s critical notifications cannot be delivered, the oldest queued %(since)s: their people are NOT reached. '
                'Look at the open alarms and tell them another way.', words['count']),
            FAILING: _('Part of the alarms is NOT being checked since %(since)s: these steps of the alarm worker fail: %(steps)s.'),
        }[self.reason] % words

    @property
    def short(self):
        """The same in a few words, for the one line every page has at its top (core/ui.py `watch_item`), which leads to where
        `said` stands in full; '' while the alarms are checked and sent."""
        if self.checked:
            return ''
        count = self.row.undeliverable if self.row is not None else 0
        return {
            SENDER: _('Alarm notifications are NOT sent'),
            UNDELIVERABLE: ngettext('%(count)s critical notification NOT delivered', '%(count)s critical notifications NOT delivered',
                                    count) % {'count': count},
            FAILING: _('Part of the alarms is NOT checked'),
        }.get(self.reason) or _('Alarms are NOT being checked')

    @property
    def error(self):
        """The worker's last error as it may be shown ('' for none): a row written before `error_said` is cleaned too."""
        return error_said(self.row.last_error) if self.row is not None else ''


KEPT = 'alarms.watch.state'


def kept():
    """`state()` for what every open page asks (the line at the top of each: core/ui.py), kept as long as the count of the alarms
    beside it (settings.ATTENTION_CACHE_SECONDS), so a farm's pages ask the database once in that time."""
    from django.core.cache import cache

    seconds = settings.ATTENTION_CACHE_SECONDS
    found = cache.get(KEPT) if seconds else None
    if found is None:
        found = state()
        if seconds:
            cache.set(KEPT, found, seconds)
    return found


def state(name=None):
    """The verdict on worker `name` now; without one, on the worker that holds the alarms: the one that took the lock last,
    whatever its name (one is active per database, and a standby started under a name of its own takes over from it; the
    pages looked at the worker "alarms" and called the alarms unchecked while the other checked them)."""
    rows = AlarmWorkerStatus.objects.annotate(db_now=Now())
    row = (rows.filter(name=name) if name else rows.order_by('-started_at')).first()
    if row is None:
        return Watch(NEVER, None, None, None, None)
    limit = timedelta(seconds=row.stale_after_seconds)

    def silent(*moments):
        """Longer than the limit since the last of them (a time ahead of the clock is no sign of life: ALM-4)."""
        return all(moment is None or elapsed.since(moment, row.db_now) > limit for moment in moments)
    age = row.db_now - row.last_pass_at if row.last_pass_at else None
    since = row.last_ok_pass_at or row.started_at
    sent = max(row.last_send_at or row.started_at, row.started_at)
    if row.state == WorkerState.STOPPED:
        reason = STOPPED
    elif silent(row.last_pass_at):
        reason = STALE
    elif silent(row.last_ok_pass_at):
        reason = FAILING
    elif silent(row.last_send_at, row.started_at):
        reason, since = SENDER, sent
    elif row.undeliverable:
        reason, since = UNDELIVERABLE, row.undeliverable_since
    else:
        reason, since = '', None
    return Watch(reason, row.last_pass_at, row.last_ok_pass_at, since, age, row.failed_steps, row)
