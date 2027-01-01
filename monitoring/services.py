"""Monitoring's writes besides its tabs (core.crud): the copy of a card template. Rules live here, never in a view (the
data-layering audit, L-1): who may (core.access.require), the one-time key of the button that asked (core.models.
EntryKey: a double click makes one copy), a name of its own taken even when another copy takes one at the same moment,
the copy logged as a new record."""
from core import access, audit, copies
from core.models import EntryKey

from .cards import validate
from .models import CardTemplate

ADD, CHANGE = 'monitoring.add_cardtemplate', 'monitoring.change_cardtemplate'


def copy_template(user, source, key=None):
    """A copy of `source` (the way to change a built-in): its description, layout, measure and flip target, a name of
    its own (core.copies), logged as a new record. `key`: the one-time key the button was sent with; the same key again returns
    the copy it made, and so does the same key sent at once (copies take turns, core.copies.make). Returns the copy."""
    from .resources import CardTemplateResource as resource
    access.require(user, ADD)

    def create(name):
        made = None if key is None else EntryKey.record_of(key, CardTemplate)
        if made is not None:
            return made
        copy = CardTemplate.objects.create(
            name=name, description=source.description, layout=validate.shown(source.layout), schema_version=source.schema_version,
            expanded=source.expanded, measure_w=source.measure_w, measure_h=source.measure_h, created_by=user,
            updated_by=user)
        if key is not None:
            EntryKey.note(key, copy)
        audit.record_create(user, copy, resource.recorded(copy), entity_type=resource.entity_type())
        return copy

    return copies.make(CardTemplate, source.shown_name, create)
