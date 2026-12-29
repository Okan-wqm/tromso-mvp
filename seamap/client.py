"""The one way out to the services the map shows (Copernicus Marine's WMTS, EMODnet's base map): two hosts, https only, no
redirect followed, an answer's size bounded, a short time limit. What comes back is kept in this process's memory for a
while, bounded in bytes, so a map moved about does not ask twice.

A web process has four threads (deploy/web/gunicorn.conf.py) and a farm's own pages must never wait for a service abroad:
at most `SEAMAP_TILE_SLOTS` tiles and `SEAMAP_DATA_SLOTS` value questions are out at once per process; one more is refused
at once (Unavailable 'busy', a 503 the page tries again). A service that failed three times in a row is left alone for
half a minute (Unavailable 'down').

No name, no code and no e-mail address leaves with a request: only the layer, the day and a point of the map."""
import http.client
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings

COPERNICUS = 'wmts.marine.copernicus.eu'
BASE_MAP = 'tiles.emodnet-bathymetry.eu'
HOSTS = {COPERNICUS, BASE_MAP}
AGENT = 'sea-map/1.0'
FAILURES, REST = 3, 30          # failures in a row before a host is left alone, and for how many seconds


class Unavailable(Exception):
    """The service gave no answer to show: `reason` is 'busy' (our own slots are taken), 'timeout', 'down' or 'changed' (what
    it publishes is not in the unit the catalogue counts on)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Answer:
    status: int
    type: str
    body: bytes


class Kept:
    """A bounded store in memory: the least recently used goes first, each entry ends by its own time."""

    def __init__(self, limit):
        self.limit, self.size = limit, 0
        self._rows, self._asking = OrderedDict(), {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            row = self._rows.get(key)
            if row is None:
                return None
            if row[0] < time.monotonic():
                self._drop(key)
                return None
            self._rows.move_to_end(key)
            return row[1]

    def put(self, key, value, seconds, size=200):
        if size > self.limit:
            return
        with self._lock:
            if key in self._rows:
                self._drop(key)
            self._rows[key] = (time.monotonic() + seconds, value, size)
            self.size += size
            while self.size > self.limit:
                self._drop(next(iter(self._rows)))

    def once(self, key, make, wait=30):
        """What is kept under `key`, else what `make` gives ((value, seconds, size)), made by one thread at a time: another
        one that asks for the same waits for it at most `wait` seconds, then is Unavailable('busy')."""
        kept = self.get(key)
        if kept is not None:
            return kept
        with self._lock:
            asking = self._asking.setdefault(key, threading.Lock())
        if not asking.acquire(timeout=wait):
            raise Unavailable('busy')
        try:
            kept = self.get(key)                    # made while this one waited
            if kept is None:
                kept, seconds, size = make()
                self.put(key, kept, seconds, size)
            return kept
        finally:
            with self._lock:
                self._asking.pop(key, None)
            asking.release()

    def _drop(self, key):
        self.size -= self._rows.pop(key)[2]

    def clear(self):
        with self._lock:
            self._rows.clear()
            self.size = 0


class _Stay(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, never followed: a host outside the list cannot be reached through one inside it."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_Stay)
_state = {host: [0, 0.0] for host in HOSTS}      # host: [failures in a row, resting until]
_state_lock = threading.Lock()
_slots = {'tile': threading.BoundedSemaphore(settings.SEAMAP_TILE_SLOTS),
          'data': threading.BoundedSemaphore(settings.SEAMAP_DATA_SLOTS)}


@contextmanager
def slot(lane):
    """One of the process's places for a question abroad ('tile' or 'data'); none free: Unavailable('busy') at once."""
    if not _slots[lane].acquire(blocking=False):
        raise Unavailable('busy')
    try:
        yield
    finally:
        _slots[lane].release()


def _note(host, worked):
    with _state_lock:
        state = _state[host]
        state[0] = 0 if worked else state[0] + 1
        state[1] = time.monotonic() + REST if state[0] >= FAILURES else 0.0


def rest_over():
    """Forgets the failures (the tests' setUp)."""
    with _state_lock:
        for state in _state.values():
            state[:] = [0, 0.0]


def _body(response, timeout, limit):
    """The answer's body, at most a byte over `limit`. `timeout` bounds the whole of it and not only each read: an answer
    that trickles in is late, and must not hold its thread."""
    ends, parts, size = time.monotonic() + timeout, [], 0
    while size <= limit:
        part = response.read1(min(65536, limit + 1 - size))
        if not part:
            break
        parts.append(part)
        size += len(part)
        if time.monotonic() > ends:
            raise TimeoutError
    if size <= limit and getattr(response, 'length', None):
        raise ConnectionError(f'{response.length} bytes of the answer are missing')       # cut off: read1 says only "the end"
    return b''.join(parts)


def fetch(url, timeout=10, limit=8 * 1024 * 1024):
    """The answer to a GET of `url` (one of HOSTS). A 4xx is an answer (the service understood and said no); a 5xx, a
    broken connection or a late one is Unavailable."""
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme != 'https' or host not in HOSTS:
        raise ValueError(f'not a service of the map: {parts.scheme}://{host}')
    if _state[host][1] > time.monotonic():
        raise Unavailable('down')
    request = urllib.request.Request(url, headers={'User-Agent': AGENT})
    try:
        with _opener.open(request, timeout=timeout) as response:
            body = _body(response, timeout, limit)
            answer = Answer(response.status, response.headers.get_content_type(), body)
    except urllib.error.HTTPError as error:
        with error:
            if 400 <= error.code < 500 and error.code != 429:
                _note(host, True)
                return Answer(error.code, error.headers.get_content_type(), error.read(2000))
        _note(host, False)
        raise Unavailable('down') from error
    except TimeoutError as error:
        _note(host, False)
        raise Unavailable('timeout') from error
    except (OSError, http.client.HTTPException) as error:           # a URLError is an OSError
        _note(host, False)
        raise Unavailable('timeout' if isinstance(getattr(error, 'reason', None), TimeoutError) else 'down') from error
    if len(answer.body) > limit:
        _note(host, True)
        raise Unavailable('down')
    _note(host, True)
    return answer
