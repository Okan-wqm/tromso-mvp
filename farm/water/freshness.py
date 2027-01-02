"""The staleness rules the water is read by, the user's reference data (alarm plan §7c, cross review F10), never the
code's:
- per parameter, how long a value says something about the water now (farm.WaterFreshness, `hours`): an older one is
  shown stale, never OK, and never clears an alarm;
- how far ahead of the server's clock a value may be stamped and still count as fresh (the platform settings' clock
  tolerance, `tolerance`): one moment for two clocks. A value further ahead, up to the ingest contract's hour
  (evaluate.MAX_AHEAD), still decides its unit's status and its alarm is never delayed (alarms/sources.py seen_at).
- per parameter, how often the farm samples it (the same row, `sample_days`): what the water round lists as waiting
  (farm/water/due.py), and how far from the last value, and under what value, one typed is asked about (`ask_change`, `ask_below`;
  farm/water/unusual.py). They judge no value.
A live value's freshness is its channel's (sensors.Channel `fresh_s`: its heartbeat times its own `fresh_heartbeats`).
A worked-out value (NH₃-N, NH₄-N: a parameter with declared `inputs`) is never fresher than its oldest input
(`derived_until`): it stops being fresh when the first value it was worked out from does, never later than its own row.

The rows are read once and kept in the process until one of them is saved (a signal, farm/apps.py), a request starts
(Django's request_started) or the alarm loop starts a pass (alarms/engine.py): a change takes effect on the next page and
the next pass, and a page asks the database once, not once per value.

Reading them is a read and nothing else (the data-layering audit, M-1): the values in force are the rows, seeded by the
migrations (farm 0037, 0042, 0044: one per water parameter) and kept by the database (farm 0051: a row is changed,
never deleted). There is no default in the code to stand in for them. A parameter without its row cannot be said fresh
or stale, so `hours` refuses it (Missing): the page fails and the alarm pass's water step fails, and a failed step is
itself a critical alarm (alarms/sources.py supervise), never a value judged by a rule the farm did not set. When the
rows cannot be read at all, the database's error goes to the caller the same way."""
import threading
from datetime import timedelta

# How long a freshness may be, in hours: at least an hour, at most a year. The refusal of nonsense, never a value in force.
FRESH_HOURS_BOUNDS = (1, 8760)

# How long a sampling interval may be, in days.
SAMPLE_DAYS_BOUNDS = (1, 365)

_held = {}
_lock = threading.Lock()


class Missing(LookupError):
    """A water parameter has no freshness row: its values can be judged neither fresh nor stale."""

    def __init__(self, code):
        super().__init__(f'The water parameter {code!r} has no freshness row (Setup › Reference data › Water value age limits): '
                         f'its values cannot be judged fresh or stale. The rows are seeded by the migrations and never '
                         f'deleted; restore the database from its backup.')
        self.code = code


def forget(*args, **kwargs):
    """Drops the rows held: the next use reads them again (a row saved, a request started, an alarm pass started)."""
    _held.pop('rules', None)


def _load():
    from core import platform
    from farm.models import WaterFreshness
    rows = list(WaterFreshness.objects.values_list('parameter', 'fresh_hours', 'sample_days', 'ask_change', 'ask_below'))
    return {'hours': {code: hours for code, hours, *_rest in rows},
            'sample_days': {code: days for code, _hours, days, *_rest in rows if days is not None},
            'ask_change': {code: change for code, *_rest, change, _below in rows if change is not None},
            'ask_below': {code: below for code, *_rest, below in rows if below is not None},
            'tolerance': timedelta(seconds=platform.clock_tolerance_seconds())}


def _rules():
    held = _held.get('rules')
    if held is None:
        with _lock:
            held = _held.get('rules')
            if held is None:
                held = _held['rules'] = _load()
    return held


def hours(code):
    """How many hours a value of the parameter says something about the water now (Missing without its row); a calculated CO₂
    takes the CO₂'s."""
    from .parameters import limit_code
    try:
        return _rules()['hours'][limit_code(code)]
    except KeyError:
        raise Missing(code) from None


def fresh_for(code):
    return timedelta(hours=hours(code))


def sample_days():
    """{parameter: days} of the parameters the farm samples at an interval; one without is not reminded of."""
    return dict(_rules()['sample_days'])


def ask_change():
    """{parameter: how far from the last value at its point a value typed is asked about}; one without is never asked about."""
    return dict(_rules()['ask_change'])


def ask_below():
    """{parameter: the value under which one typed is asked about}; one without is never asked about."""
    return dict(_rules()['ask_below'])


def tolerance():
    """How far ahead of the server's clock a value may be stamped and still count as fresh."""
    return _rules()['tolerance']


def fresh_until(code, at, seconds=None):
    """The moment a measured value of `code` taken at `at` stops being fresh: a live value `seconds` after it (its
    channel's heartbeats times its fresh heartbeats), else the parameter's hours after it."""
    return at + (timedelta(seconds=seconds) if seconds is not None else fresh_for(code))


def derived_until(code, at, inputs):
    """The moment a worked-out value of `code` (one with declared `inputs`, farm/water/parameters.py) worked out at `at`
    stops being fresh: a worked-out value is never fresher than its oldest input (the coordinator's decision of
    2026-11-26), so the earliest moment any of its inputs stops being fresh, and never later than its own row's hours.
    `inputs`: {input code: the moment that input stops being fresh (`fresh_until`), or None where no measured value of
    it entered (the salinity 0 assumed in fresh water; an input missing, so nothing was worked out)}, for exactly the
    inputs the parameter declares: one left out or one not declared is refused (ValueError), never silently skipped."""
    from .parameters import get
    declared = get(code).inputs
    if not declared:
        raise ValueError(f'{code} is not a worked-out parameter: it declares no inputs')
    if set(inputs) != set(declared):
        raise ValueError(f'{code} is worked out from {sorted(declared)}, not {sorted(inputs)}')
    return min([fresh_until(code, at), *(end for end in inputs.values() if end is not None)])
