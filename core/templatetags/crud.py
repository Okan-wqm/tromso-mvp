import re

from django import forms, template

from core import asking, listprops
from core.crud import mount_of, mounted_name
from core.formpayload import none_yet

register = template.Library()


@register.filter
def mounted(url_name, request):
    """The route `url_name` under the mount the page came by (core.crud.Mount): a link or form on a page served twice stays
    in the place it was opened from. `{% url 'hr:leaverequest_approve'|mounted:request pk %}`."""
    return mounted_name(url_name, mount_of(request))


@register.simple_tag
def named(label, *values):
    """A value as a small line under its cell, as the new look's lists say it (core.listprops.named):
    `<span class="row-sub">{% named fw.avg_weight share.avg_weight_g|grams %}</span>`."""
    return listprops.named(label, *values)


@register.simple_tag
def entry_key():
    """A fresh one-time key (core.crud.ENTRY_KEY, core.models.EntryKey) for a form that creates a record outside a crud
    dialog, such as a Copy button: the same form sent twice, by a double click or a retried request, creates one record.
    `<form ...>{% entry_key %}...`."""
    import uuid

    from django.utils.html import format_html

    from core.crud import ENTRY_KEY
    return format_html('<input type="hidden" name="{}" value="{}">', ENTRY_KEY, uuid.uuid4())


# A field's help longer than this is a reference note (a scale, a conversion, a source: "As a pH meter or kit calibrated
# with NBS/NIST buffers reads it, …"), shown as a tooltip where a page asks for it; shorter, it is a hint and stays under
# the field ("At most 20 characters"). README › Frontend: field notes.
NOTE_LONGER_THAN = 80


@register.filter
def is_noted(field, notes):
    """Whether `field`'s help is drawn as a note (a tooltip on its field, an ⓘ button beside its label) rather than as text
    under it: only where the page asks for notes (`notes`, registration/_field.html: the calculator in the new look), only
    for a single control, and only for a help longer than NOTE_LONGER_THAN characters."""
    return bool(notes) and not field.use_fieldset and field.widget_type != 'checkbox' and \
        len(str(field.help_text or '')) > NOTE_LONGER_THAN


@register.simple_tag
def asked(field):
    """How a field asks (core/asking.py): its words and unit, whether it may stay empty, its hint and the rest of its help,
    what was filled in for the person. `{% asked field as ask %}`."""
    return asking.asked(field)


@register.filter
def drawn(field):
    """The field as `{{ field }}` draws it, drawn once: for a template that also asks of it whether it lists anything."""
    return str(field)


_OFFERS = re.compile(r'<option value="[^"]')


@register.filter
def nothing_to_choose(field, box):
    """What the picklist `field` says when it must be answered and lists nothing (core.formpayload.none_yet); `box`: the
    field as drawn. '' for every other field."""
    return none_yet(field, _OFFERS.search(box)) if isinstance(field.field.widget, forms.Select) else ''
