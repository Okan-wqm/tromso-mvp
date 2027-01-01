"""The helpers that write inside their caller's transaction say so, and check it (the data-layering audit, L-13): there is
no ATOMIC_REQUESTS, so atomicity is explicit everywhere, and a helper that locks a row and writes several must never run
in autocommit, where its lock would end at its first statement and a failure would leave half its writes."""
from contextlib import contextmanager

from django.db import connection, transaction
from django.db.transaction import TransactionManagementError


def required(what):
    """Refuses (TransactionManagementError) unless a transaction is open on the default connection: `what` names the
    helper, so the message says whose caller forgot it."""
    if not connection.in_atomic_block:
        raise TransactionManagementError(f'{what} writes inside its caller\'s transaction: open one '
                                         f'(transaction.atomic) around the call.')


@contextmanager
def snapshot():
    """One read-only REPEATABLE READ transaction around an answer's reads (the system's reading, the person's, the
    store's): every statement in it sees the database as it stood at its first, so a feeding saved meanwhile is in all of
    them or in none, and never shows as a difference (review REVIEW-6 F6-5, the coordinator). Read only: nothing an
    answer reads may write, and the database refuses it if it does. Inside a transaction already open (a test's, a
    caller's), the reads join it: its isolation was set by its own first statement."""
    if connection.in_atomic_block:
        yield
        return
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        yield
