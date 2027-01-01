"""A copy of a record a person asks for (Duplicate, Copy): the name it gets and the making of it, one rule for every kind (a
feeding protocol, a temperature profile, a card template; the name a copied experiment is offered)."""
import re

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import UniqueConstraint
from django.utils.translation import gettext as _, override

from .models import violated_constraint

# How often a copy is tried again when a record typed by hand takes its name at the same moment: each try reads the names again.
TRIES = 5


def _ending(number):
    """What stands behind the name of the `number`th copy, in the language that is on: " (copy)", " (copy 2)"."""
    return (_('%(name)s (copy)') % {'name': ''} if number == 1 else
            _('%(name)s (copy %(number)d)') % {'name': '', 'number': number})


def _without_ending(name):
    """`name` without the ending a copy gave it, in whichever language: the copy of a copy is the next copy of the first."""
    for code, _language in settings.LANGUAGES:
        with override(code):
            numbered = re.escape(_ending(2)).replace('2', r'\d+')
            name = re.sub(f'(?:{re.escape(_ending(1))}|{numbered})$', '', name)
    return name


def copy_name(model, name):
    """The first free name of a copy of `name`: "Smolt RAS (copy)", then "(copy 2)" and so on, in the person's language. Free is
    what no record of `model` the person may read has, whatever the case. The name is cut (…) where it would not fit its
    column with its ending, so a long name is copied like any other."""
    base, room = _without_ending(name), model._meta.get_field('name').max_length
    taken = {each.lower() for each in model.objects.values_list('name', flat=True)}
    number = 1
    while True:
        ending = _ending(number)
        fits = base if len(base) + len(ending) <= room else base[:room - len(ending) - 1].rstrip() + '…'
        if f'{fits}{ending}'.lower() not in taken:
            return f'{fits}{ending}'
        number += 1


def make(model, name, create):
    """What `create(the copy's name)` makes, in one transaction. Copies of one kind take turns (an advisory lock on the names of
    `model`), so two made at the same moment get two names; a name taken by hand meanwhile is read again, `TRIES` times. Any
    other refusal is the caller's to say."""
    for attempt in range(TRIES):
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'{model._meta.db_table}.name'])
                return create(copy_name(model, name))
        except IntegrityError as error:
            if not isinstance(violated_constraint(model, error), UniqueConstraint) or attempt == TRIES - 1:
                raise
