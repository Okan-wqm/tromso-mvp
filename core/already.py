"""A create form sent again after its first sending was recorded (reviews D5-1, D6): the one answer of every create
service that keys its record with the form's one-time token (core.models.EntryKey) and raises AlreadyRecorded on the
second sending, and of a create that returns the record its first sending made (an experiment's copy).

The second sending records nothing, and the person is told what happened instead of being sent back in silence:
- what they sent the second time is what was recorded: "Already recorded; nothing more was saved";
- they changed something before sending again (the save they stopped with Esc had reached the server; a page back
  from history, a value corrected, Save again): a warning that names the recorded values of what they changed and
  that their change was NOT saved;
- the record was voided since: that it was, and to record it anew with a new form.
Each links to the record as recorded (`recorded_page`, core:recorded), which a person who may record such records may
open; from there a person who may void it is led to its void, anyone else is told to ask someone who may.

How the two sendings are compared: the view sends its forms inside `sending(...)`, and EntryKey.note, in the
transaction that writes the record, keeps what they held (`values`) with the key (EntryKey.sent). The second sending's
forms give their values the same way, the key is found by the form's token (the key's primary key), and `answer`
compares them. What is compared is what the person entered: every field of the forms and their rows but a form's own
bookkeeping (its token, a version, a fingerprint of warnings: `BOOKKEEPING`) and the ticks of a question (`*_ack`),
which belong to one sending. A hidden field that is no bookkeeping (a unit's only batch, a fixed point) is kept: it says
what the record is about. A record whose key holds no values (written before this was kept, by a path that sends no
form, or cleared after ENTRY_KEY_SENT_DAYS: `clear_kept_sendings`) is said to be recorded already, with the advice to
check it.

Text a person writes (a note, a reason, a name) is kept as a keyed digest of its own (`_digest`, apart from the activity
log's), never as the text: the comparison needs only to know that it changed. Only the fields `CLEAR` names, codes and
numbers typed as text (a lot number, a reference), are kept as typed, to be named back: a text field nobody listed is a
digest (review D7-5). The database viewer masks the column."""
import datetime
import hashlib
import hmac
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from django import forms
from django.conf import settings
from django.contrib import messages
from django.db import models
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.html import format_html
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from core.dates import read_day, show_day, stored_moment

# A form's own bookkeeping, never what a person entered: its one-time key, its version, the rows' management.
BOOKKEEPING = frozenset({'token', 'entry_key', 'version', 'shown_mark', 'DELETE', 'ORDER', 'TOTAL_FORMS',
                         'INITIAL_FORMS', 'MIN_NUM_FORMS', 'MAX_NUM_FORMS'})
# The text fields kept as typed (named back in the warning), each a code or a number typed as text, by name: every other
# text field of a sending is kept as a digest (core.tests_already holds each name to a field of a sending's form).
CLEAR = frozenset({'lot_number', 'reference', 'supplier_batch_ref', 'size_class', 'currency', 'prescription_ref'})
# What a round's sample keeps beside its own row: the round it was part of (its form's token).
ROUND = '__round'


class AlreadyRecorded(Exception):
    """The form was sent before and its record is written: nothing more to do. `operation` (the record) is the name
    the farm's services gave it first."""

    def __init__(self, record):
        super().__init__(record)
        self.record = self.operation = record


_SENDING = ContextVar('core_already_sending', default=None)


@contextmanager
def sending(*forms_, parts=None, round_key=None):
    """What the forms hold is kept with the key of the record their sending writes (EntryKey.note asks `sent`). Each
    argument is a form, a formset or a list of forms. A sending that writes several records under several keys (a
    water round: a sample a row) gives `parts`, {key: the forms of that record}: each key keeps its own part, what the
    forms in `forms_` hold (the round's header, small: every key, so a key read without the others still has it, review
    D7-6) and its `round_key` (the round's token): a round's keys keep its rows once, not each the whole round (D6-5)."""
    state = {'shared': values(*forms_), 'parts': None if parts is None else {
        key: values(*(each if isinstance(each, (list, tuple)) else [each])) for key, each in parts.items()},
        'round': None if round_key is None else str(round_key)}
    kept = _SENDING.set(state)
    try:
        yield
    finally:
        _SENDING.reset(kept)


def sent(key=None):
    """What the sending under way keeps with `key` (`values`), or None outside `sending`."""
    state = _SENDING.get()
    if state is None:
        return None
    if state['parts'] is None:
        return state['shared']
    found = {**state['shared'], **state['parts'].get(key, {})}
    if state['round'] is not None:
        found[ROUND] = state['round']
    return found


def _forms(*forms_):
    """Every form of the arguments, in order, each with its row number (None: a form of its own)."""
    for each in forms_:
        if each is None:
            continue
        if isinstance(each, forms.BaseForm):
            yield None, each
        else:
            for number, form in enumerate(getattr(each, 'forms', each), start=1):
                yield number, form


def _compared(field, name):
    """Whether a field is compared: none of a form's bookkeeping, not the tick of a question."""
    return name not in BOOKKEEPING and not name.endswith('_ack')


def _text(field, name):
    """Text a person writes, kept as a digest: a text field `CLEAR` does not name."""
    return (isinstance(field, forms.CharField) and not isinstance(field, forms.UUIDField)
            and name not in CLEAR)


def _digest(text):
    """The keyed digest a kept text is compared by: an HMAC under the activity log's key, labelled as this module's, so
    no digest here ever equals one the log keeps of a private value (review D6-4)."""
    from core.audit import digest_key
    return hmac.new(digest_key().encode(), b'core.already\x00' + text.encode(), hashlib.sha256).hexdigest()[:16]


def _canonical(field, name, value):
    """A cleaned value as the database's JSON keeps it and compares it: None for nothing entered."""
    if value is None or value == '' or value == [] or value == ():
        return None
    if isinstance(value, models.Model):
        return str(value.pk)
    if isinstance(value, (models.QuerySet, list, tuple, set, frozenset)):
        return sorted(str(_canonical(field, name, item)) for item in value)
    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f')
    if isinstance(value, (int, float)):
        return format(Decimal(str(value)).normalize(), 'f')
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if _text(field, name):
        return {'digest': _digest(str(value).strip())}
    return str(value)


def values(*forms_):
    """{a field's name in the page (with its row's prefix): what was entered} of every compared field of the forms
    that holds something; a formset's row that is blank, or marked for removal, holds nothing."""
    found = {}
    for _number, form in _forms(*forms_):
        data = getattr(form, 'cleaned_data', None) or {}
        if data.get('DELETE'):
            continue
        for name, field in form.fields.items():
            if not _compared(field, name):
                continue
            value = _canonical(field, name, data.get(name))
            if value is not None:
                found[form.add_prefix(name)] = value
    return found


def _shown(field, value):
    """A kept value as the person reads it, in their language."""
    if value is None:
        return _('nothing')
    if isinstance(value, dict):
        return _('another text')
    if isinstance(value, bool):
        return _('Yes') if value else _('No')
    if isinstance(value, list):
        return ', '.join(_shown(field, item) for item in value) or _('nothing')
    if isinstance(field, forms.ModelChoiceField):
        found = field.queryset.filter(pk=value).first()        # as the form offers it (a record gone from it: its key)
        return field.label_from_instance(found) if found is not None else value
    if isinstance(field, forms.ChoiceField):
        flat = {}
        for key, label in field.choices:
            if isinstance(label, (list, tuple)):
                flat.update({str(inner): text for inner, text in label})
            else:
                flat[str(key)] = label
        return str(flat.get(value, value))
    if isinstance(field, (forms.DecimalField, forms.FloatField, forms.IntegerField)):
        return formats.number_format(Decimal(value), use_l10n=True)
    if isinstance(field, forms.DateTimeField):
        moment = stored_moment(value)                        # on the clock it was typed on (its offset)
        return formats.date_format(moment, 'SHORT_DATETIME_FORMAT') if moment else value
    if isinstance(field, forms.DateField):
        return show_day(read_day(value)) or value
    return str(value)


def changed(recorded, now, *forms_):
    """The texts of what the second sending changed, each "label: the recorded value", in the forms' order (a field
    only one of them holds, a row only one of them has, included)."""
    fields = {}
    for number, form in _forms(*forms_):
        # a field the second sending no longer asked (why fish do not go to food, of fish now for food) keeps its words; not a
        # record it chose: whether the person may read that, its queryset said
        gone = {name: field for name, field in form.base_fields.items()
                if name not in form.fields and not isinstance(field, forms.ModelChoiceField)}
        for name, field in {**form.fields, **gone}.items():
            label = str(field.label or name)
            fields[form.add_prefix(name)] = (field, _('Row %(number)d, %(field)s') % {'number': number, 'field': label}
                                             if number is not None else label)
    seen, texts = {ROUND}, []
    for key in [*fields, *sorted(set(recorded) | set(now))]:
        if key in seen:
            continue
        seen.add(key)
        if recorded.get(key) != now.get(key):
            field, label = fields.get(key, (None, key))
            texts.append(f'{label}: {_shown(field, recorded.get(key))}')
    return texts


def _keys(forms_):
    """The one-time keys of a sending: the token of its first form that has one."""
    for _number, form in _forms(*forms_):
        token = (getattr(form, 'cleaned_data', None) or {}).get('token')
        if token is not None:
            return [token]
    return []


def kept(keys, record=None):
    """What the sending under `keys` kept (merged, a round's rows from each of its samples' keys), or None when none
    kept anything; found by the keys, the table's primary key (review D6-5). Without keys, by the record (a path that
    has no token at hand)."""
    from core.models import EntryKey
    found = EntryKey.objects.filter(key__in=list(keys)) if keys else EntryKey.objects.filter(
        entity_type=record._meta.label_lower, entity_id=str(record.pk))
    merged = None
    for each in found.filter(sent__isnull=False).values_list('sent', flat=True):
        merged = {**(merged or {}), **each}
    if merged is not None:
        merged.pop(ROUND, None)
    return merged


def recorded_page(key, back, void=None):
    """The address of the record a key made, as recorded (core:recorded), back to `back`; `void` names its void."""
    query = {'next': back, **({'void': void} if void else {})}
    return f'{reverse("core:recorded", args=[key])}?{urlencode(query)}'


def answer(request, already, *forms_, back, shown_at, keys=None):
    """The answer to a second sending (`already`, the AlreadyRecorded its service raised): what was recorded and what
    became of the change, said on the page `back` leads to, and that page. The flash links to the record as recorded
    (`recorded_page`), whose void `shown_at` names. `keys`: the sending's keys when they are not its first form's
    token (a round's, one a sample)."""
    from core.crud import done
    record = already.record
    keys = list(keys) if keys is not None else _keys(forms_)
    if getattr(record, 'is_deleted', False):
        messages.warning(request, _('This was recorded before and has been voided since; nothing was saved. Record it '
                                    'again with a new form.'))
        return done(request, back)
    from core.models import EntryKey
    written = list(EntryKey.objects.filter(key__in=keys).values_list('key', 'created_at')[:1]) if keys else []
    # linked only where the page opens for the person: their right to record such records, or their own sending within
    # the days its values are kept (`page`; review R10-6)
    meta = record._meta
    opens = bool(written) and (request.user.has_perm(f'{meta.app_label}.add_{meta.model_name}') or written[0][1] >= (
        timezone.now() - datetime.timedelta(days=settings.ENTRY_KEY_SENT_DAYS)))
    link = format_html(' <a href="{}">{}</a>', recorded_page(written[0][0], back, shown_at),
                       _('Open the record')) if opens else ''
    first = kept(keys, record)
    if first is None:
        messages.warning(request, format_html('{}{}', _('Already recorded; nothing more was saved. Check that it holds what '
                                                         'you meant.'), link))
    else:
        texts = changed(first, values(*forms_), *forms_)
        if not texts:
            messages.info(request, format_html('{}{}', _('Already recorded; nothing more was saved.'), link))
        else:
            messages.warning(request, format_html('{}{}', _(
                'This was already recorded with %(values)s; your change was NOT saved. Open the record to correct it.')
                % {'values': '; '.join(texts)}, link))
    return done(request, back)


def page(request, key):
    """The record a sending's key made, as recorded (core:recorded, linked from `answer`): what its activity-log entry
    says it recorded, and whether it was voided since. For a person who may record records of its kind (its model's own
    add right, review D7-4), and for the person who recorded it while they may read such records and for the days its
    sending's values are kept (an opening balance is a stock operation recorded under another right; R8-5, R9-3); a person who may void it (its model's delete right) is led to its void (the page `void` names, its
    address checked), anyone else is told to ask someone who may (review D6-3). The key is the link's capability: only
    the person who sent the form is ever shown it (the flash of their second sending)."""
    from django.apps import apps
    from django.core.exceptions import PermissionDenied
    from django.http import Http404
    from django.urls import NoReverseMatch
    from django.utils.http import url_has_allowed_host_and_scheme

    from core import audit
    from core.crud import render_page
    from core.models import AuditLog, EntryKey
    # asked before anything is looked up: a person who holds no right at all has nothing here (core.tests_routes)
    if not request.user.get_all_permissions():
        raise PermissionDenied
    entry = EntryKey.objects.filter(key=key).first()
    if entry is None:
        raise Http404
    model = apps.get_model(entry.entity_type)
    meta = model._meta
    record = EntryKey.record_of(key, model)
    if record is None:
        raise Http404
    # its own entries only: another table's row of the same number is another record (review D7-4)
    created = audit.about(audit.entity_types(model), record.pk).filter(
        action=AuditLog.Action.CREATE).order_by('created_at').first()
    # its recorder, while they may still read such records (review R8-5) and no longer than a sending's values are kept
    # (ENTRY_KEY_SENT_DAYS: the days a second sending comes in; R9-3)
    from django.conf import settings
    from django.utils import timezone
    recorder = (created is not None and created.user_id == request.user.pk
                and request.user.has_perm(f'{meta.app_label}.view_{meta.model_name}')
                and entry.created_at >= timezone.now() - datetime.timedelta(days=settings.ENTRY_KEY_SENT_DAYS))
    if not request.user.has_perm(f'{meta.app_label}.add_{meta.model_name}') and not recorder:
        raise PermissionDenied
    back = request.GET.get('next', '')
    if not (back.startswith('/') and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()})):
        back = ''
    voided = bool(getattr(record, 'is_deleted', False))
    void_url = ''
    name = request.GET.get('void', '')
    if not voided and name.endswith(('void', 'delete')) and request.user.has_perm(f'{meta.app_label}.delete_{meta.model_name}'):
        try:
            void_url = reverse(name, args=[record.pk]) + (f'?{urlencode({"next": back})}' if back else '')
        except NoReverseMatch:
            void_url = ''
    rows = [(label, new) for label, _old, new in created.shown_changes()] if created is not None else []
    return render_page(request, 'core/recorded.html', {
        'heading': _('Recorded: %(record)s') % {'record': meta.verbose_name}, 'record': record, 'rows': rows,
        'when': created.created_at if created is not None else None, 'by': created.user_name if created else '',
        'voided': voided, 'void_url': void_url, 'may_void': request.user.has_perm(
            f'{meta.app_label}.delete_{meta.model_name}'), 'back_url': back})


def clear_kept(now=None):
    """Clears what the keys of sendings older than ENTRY_KEY_SENT_DAYS kept (review D6-4): a second sending comes within
    minutes or days, so what a form held is kept no longer than that; a key stays (it still finds its record), and a
    sending sent again after it is told it was recorded, with the advice to check it. Returns how many were cleared. Run
    daily by the server's jobs (`manage.py clear_kept_sendings`, deploy/web/jobs.sh); the index on the keys kept since
    (core migration 0027) keeps it to the rows it clears (review D7-6)."""
    from django.conf import settings
    from django.utils import timezone

    from core.models import EntryKey
    before = (now or timezone.now()) - datetime.timedelta(days=settings.ENTRY_KEY_SENT_DAYS)
    return EntryKey.objects.filter(sent__isnull=False, created_at__lt=before).update(sent=None)
