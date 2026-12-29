"""How the server's processes write their own log (config/settings.py, LOGGING; gunicorn's own: deploy/web/gunicorn.conf.py)."""
import logging
import re

from django.db import Error

LINK = ('accounts', 'reset')        # the fixed beginning of the one-time link in an account's mail (config/urls.py)


def _written(char):
    """A character of an address as it is, or as its percent sequence, itself perhaps written as one."""
    return rf'(?:{re.escape(char)}|%(?:25)*(?:{ord(char):02x}|{ord(char.upper()):02x}))'


_SLASHES = rf'(?:{_written("/")}|{_written(chr(92))})+'
_ONE_TIME = re.compile(rf'({_SLASHES.join("".join(map(_written, word)) for word in LINK)}(?:{_SLASHES})?).*', re.I)


class Dated(logging.Formatter):
    """A line with its time, level and logger. The words of a database error are its first message only: what PostgreSQL
    adds to it, "Failing row contains (...)" and "Key (...)=(...) already exists", is what somebody typed, and this log is
    kept outside the activity log's rules on privacy and erasure (SEC-7; the database's own log: deploy/compose.yml). Of the
    one-time link in an account's mail its fixed beginning is all: what follows holds the key, so the rest of the line goes,
    whatever it is (the proxy does the same: deploy/proxy)."""

    def __init__(self, layout='%(asctime)s %(levelname)s %(name)s: %(message)s', dates=None):
        super().__init__(layout, dates)

    def format(self, record):
        return _ONE_TIME.sub(r'\1(not logged)', super().format(record))

    def formatException(self, ei):
        text, error, seen = super().formatException(ei), ei[1], set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            said = str(error)
            if '\n' in said and (isinstance(error, Error) or hasattr(error, 'diag')):
                text = text.replace(said, f'{said.splitlines()[0]} (the row is not logged)')
            error = error.__cause__ or error.__context__
        return text
