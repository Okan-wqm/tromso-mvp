"""Who has told Mattilsynet of a listed disease, and when (dyrehelseforskriften § 7: at once, on suspicion), or of an event that
was serious for the welfare of the fish (akvakulturdriftsforskriften § 14: at once, whatever its cause; HealthEvent.serious_welfare).
`owes` says which events owe a notice.

The fact is not a column of the health event: it is the filing of a disease notice, which the regulatory reports keep with
its frozen content, its channel and its receipt (Production › Reports). The health records read it through this registry,
as the handling check reads the medicine withdrawal (farm/handling/withdrawal.py), and the farm never imports the
reports. An app that keeps notices registers a provider in its `ready()`:

    from farm.health import notices
    notices.register(provider)

A provider has two methods: `told(events)` gives {event id: Notified} for the events of which Mattilsynet has been
told (a notice filed for it), with the diagnoses it was told of, and `start_url(event, user)` the address a person who may
start a notice for the event opens ('' for one who may not). With no provider registered `told` is None: "not checked",
which the pages never read as "not notified".

A notice tells of the diagnosis it named, not of the event for ever: when the event's diagnosis is another listed disease
than the one told, or none was named, the duty is there again (`told_of`), and `told_otherwise` says what was told."""
from dataclasses import dataclass, replace
from datetime import datetime

from django.db.models import Q
from django.utils import formats
from django.utils.translation import gettext as _, gettext_noop, ngettext

from core.templatetags.dates import site_clock

from .. import words
from ..models import HealthEvent
from . import diseases

_providers = []


@dataclass(frozen=True)
class Notified:
    at: datetime            # when it was told: the time the first notice was filed
    reference: str = ''     # the receipt or case number the authority gave
    diagnoses: frozenset = frozenset()      # the diagnoses the notices name as they were last filed; none: no disease was told


def register(provider):
    """Adds a provider (called once, from an app's ready())."""
    if provider not in _providers:
        _providers.append(provider)


def told(events):
    """{event id: Notified} of these events Mattilsynet has been told of; None when no provider is registered. The
    earliest telling counts when several providers know one, and every diagnosis any of them was told of."""
    if not _providers:
        return None
    found = {}
    for provider in _providers:
        for event_id, notified in provider.told(events).items():
            other = found.get(event_id)
            if other is not None:
                notified = replace(min(notified, other, key=lambda one: one.at),
                                   diagnoses=notified.diagnoses | other.diagnoses)
            found[event_id] = notified
    return found


def owes(event):
    """Whether Mattilsynet is to be told of the event: a listed disease, or an event serious for the fish's welfare."""
    return event.notifiable or event.serious_welfare is True


def told_of(told, event):
    """The Notified of an event whose diagnosis Mattilsynet was told of (`told`, as told() gives it), else None: a notice
    of another diagnosis, or of none, did not tell of a listed disease. Of an event told of for its welfare, any notice did."""
    notified = (told or {}).get(event.pk)
    if notified is None or event.notifiable and event.diagnosis not in notified.diagnoses:
        return None
    return notified if owes(event) else None


def told_otherwise(told, event):
    """What Mattilsynet was told of an event instead of its diagnosis: "told as Bacterial kidney disease (BKD) on 12.12.2026;
    now Infectious salmon anaemia (ISA)". '' when it was told of this diagnosis, or of nothing."""
    notified = (told or {}).get(event.pk)
    if notified is None or not event.notifiable or event.diagnosis in notified.diagnoses:
        return ''
    names = dict(diseases.CHOICES)
    said = {'day': formats.date_format(site_clock(notified.at, event.site), 'DATE_FORMAT'),
            'now': event.get_diagnosis_display(),
            'told': ', '.join(sorted(str(names.get(code, code)) for code in notified.diagnoses))}
    if not notified.diagnoses:
        return _('a notice filed on %(day)s named no diagnosis; now %(now)s') % said
    return _('told as %(told)s on %(day)s; now %(now)s') % said


def pending(events):
    """The live events that owe a notice (`owes`) and of which Mattilsynet has not been told (never told, or of a listed disease
    told of another), in the order given; None when not checked."""
    notified = told(events)
    if notified is None:
        return None
    return [event for event in events
            if owes(event) and not event.is_deleted and told_of(notified, event) is None]


OWING = Q(diagnosis__in=diseases.NOTIFIABLE) | Q(serious_welfare=True)          # `owes`, in the database


def waiting():
    """The live events that owe a notice Mattilsynet has not had (`pending`), the newest first; none when it is not checked."""
    return pending(list(HealthEvent.objects.filter(OWING).select_related('site'))) or []


def why(event):
    """Why Mattilsynet is to be told of it, and by which rule."""
    if event.notifiable:
        return str(words.A_LISTED_DISEASE_IS_SUSPECTED_OR_CONFIRMED)
    return _('An event was serious for the welfare of the fish: notify Mattilsynet at once (akvakulturdriftsforskriften § 14).')


def heading(listed, count):
    """How many events Mattilsynet is to be told of: listed diseases, or events serious for the welfare."""
    return (ngettext('%(count)s listed disease to notify Mattilsynet of', '%(count)s listed diseases to notify Mattilsynet of', count)
            if listed else ngettext('%(count)s event serious for the fish’s welfare to notify Mattilsynet of',
                                    '%(count)s events serious for the fish’s welfare to notify Mattilsynet of', count)) % {'count': count}


def start_url(event, user):
    """Where a person who may start the notice for the event goes; '' for one who may not, or with no provider."""
    for provider in _providers:
        url = provider.start_url(event, user)
        if url:
            return url
    return ''


# The label the activity log's old rows carry for the column this registry replaced (the health event's "Mattilsynet notified
# at"): kept in the catalogs so those rows stay translated.
LEGACY_LABELS = (gettext_noop('Mattilsynet notified at'),)
