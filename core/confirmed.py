"""Whether a record is still the one the person saw: the version their page carried, compared with the record as read
now. One comparison (`unchanged`) and its sentences (`changed_meanwhile`) for an edit, a row list and a delete, below
the views: crud (core.crud) and the services that lock in their own order (hr.services) both use them. A delete asks
`as_confirmed` last, after the scope, the record's own rule and the reach, so a record the person may not delete is
refused for that (a 404 or a 403), never as unconfirmed or changed."""
from django.core.exceptions import ValidationError
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext as _

from .models import AuditedModel


class NotConfirmed(Exception):
    """A delete posted without the version its confirmation showed: it confirmed nothing (crud answers 400)."""


class ChangedMeanwhile(ValidationError):
    """The record was changed (or deleted) after the person's confirmation showed it: nothing is deleted, said."""


def unchanged(seen, record):
    """Whether `record` (as read now, locked or not) is still the one the person saw: its version is the one their page
    carried (`seen`, posted as text or cleaned as a number). A record without a version (not an AuditedModel) has
    nothing to compare. The one comparison of an edit, a row list and a delete."""
    return not isinstance(record, AuditedModel) or str(seen) == str(record.version)


def confirmation(record, plan=None):
    """What the confirmation of a delete posts back (its `version` field): the record's version, and with it, when the
    delete takes other records along or clears their link, a digest of which those are (`plan`: core.softdelete.
    plan_delete's). A department made under a site after its confirmation was opened was deleted with it, never named
    (COR-4). What the delete leaves as it is (a unit's samples) changes all day and is no part of it. None for a record
    without a version. A record its service alone writes is compared by its version, under the service's own lock."""
    if not isinstance(record, AuditedModel):
        return None
    if plan is None or record.service_written or not (plan.cascade or plan.detach):
        return record.version
    along = sorted([f'{item._meta.label_lower} {item.pk}' for item in plan.cascade]
                   + [f'{item._meta.label_lower} {item.pk} {link}' for item, link in plan.detach])
    return f'{record.version}.{salted_hmac("core.confirmed", " ".join(along), algorithm="sha256").hexdigest()[:32]}'


def changed_meanwhile(name, deleting=False):
    """The sentence of a record changed since the person read it: for an edit or a row list, the form shows their
    version; for a delete, the confirmation showed another record than the one now there. The one place of both
    sentences."""
    if deleting:
        # Translators: %(name)s is the kind of record in lower case (e.g. site).
        return _('This %(name)s was changed while you were looking at it: check it and delete it again.') % {
            'name': name}
    # Translators: %(name)s is the kind of record in lower case (e.g. site).
    return _('Someone else changed this %(name)s while you were editing it. The form now shows their version; make '
             'your changes again.') % {'name': name}


def not_saved(sentence, entered):
    """Either sentence of an edit that was not saved with what the person had entered (core.readable.entered; [] for nothing)
    after it, to make the change again from: the form they come back to shows the record as it is stored."""
    if not entered:
        return sentence
    return f"{sentence} {_('What you had entered is not saved: %(entered)s') % {'entered': '; '.join(entered)}}"


def own_save_crossed(name):
    """The sentence of an edit crossed by the person's own earlier save of the record (a save they stopped that had
    reached the server, review D5-5), when what they send now differs from it."""
    # Translators: %(name)s is the kind of record in lower case (e.g. site).
    return _('Your earlier save of this %(name)s was recorded (a save you stopped may still have reached the server), so '
             'this one was not. The form now shows what is saved; make your changes again.') % {'name': name}


def as_confirmed(current, seen, name, plan=None):
    """A delete goes on only for the record its confirmation showed, with what it said goes along: `seen` is what the
    confirmation posted (`confirmation`; '' or None: none), `current` the record as read now (under the lock of whoever
    deletes; None when it is gone meanwhile), `plan` what deleting it takes along as read now, `name` its kind for the
    sentence. A versioned record (an AuditedModel) posted without a version raises NotConfirmed; one gone or changed
    since, or taking other records along now, raises ChangedMeanwhile. A record without a version has nothing to
    confirm. Asked last, after every other refusal of the delete."""
    if current is not None and not isinstance(current, AuditedModel):
        return
    if seen is None or str(seen) == '':
        raise NotConfirmed(name)
    if current is None or str(seen) != str(confirmation(current, plan)):
        raise ChangedMeanwhile(changed_meanwhile(name, deleting=True))
