"""How the server's processes write their own log (config/settings.py, LOGGING)."""
import logging

from django.db import Error


class Dated(logging.Formatter):
    """A line with its time, level and logger. The words of a database error are its first message only: what PostgreSQL
    adds to it, "Failing row contains (...)" and "Key (...)=(...) already exists", is what somebody typed, and this log is
    kept outside the activity log's rules on privacy and erasure (SEC-7; the database's own log: deploy/compose.yml)."""

    def __init__(self):
        super().__init__('%(asctime)s %(levelname)s %(name)s: %(message)s')

    def formatException(self, ei):
        text, error, seen = super().formatException(ei), ei[1], set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            said = str(error)
            if '\n' in said and (isinstance(error, Error) or hasattr(error, 'diag')):
                text = text.replace(said, f'{said.splitlines()[0]} (the row is not logged)')
            error = error.__cause__ or error.__context__
        return text
