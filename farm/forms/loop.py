"""How the unit's form says a changed system, and a system's form a changed parent (FAC-1, FAC-V1): moved at a moment, or
entered wrongly from the start. What was entered goes to farm/loops.py with the save (Tank.save, System.save)."""
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _, gettext_lazy

from core.dates import moment_name, on_clock

from .. import loops
from ..models.site import zone_of
from .water import SiteClockField

MOVED_AT, CORRECTED = 'loop_moved_at', 'loop_corrected'


def moved_at_field():
    return SiteClockField(label=gettext_lazy('Moved on'), required=False)


def corrected_field():
    return forms.BooleanField(label=gettext_lazy('It was entered wrongly'), required=False)


class MovesLoop:
    """The two questions of a form whose `loop_link` (a unit's system, a system's parent) changes the water of days gone
    by: shown on an existing record as soon as another one is chosen, never else. Left empty, it moved now. The form
    declares the two fields (`moved_at_field`, `corrected_field`) and puts them in its tab, behind the link."""

    loop_link = None

    def __init__(self, *args, **kwargs):
        record = kwargs.get('instance')
        if record is not None and not record._state.adding:
            self.refresh_on = (*self.refresh_on, self.loop_link)        # another one asks when it moved
        super().__init__(*args, **kwargs)
        if not self.loop_changes():
            del self.fields[MOVED_AT], self.fields[CORRECTED]
            return
        now = getattr(self.instance, self.loop_link)
        words = {'place': now} if now is not None and not self.loop_hidden() else None
        self.fields[MOVED_AT].help_text = _(
            'When it happened, on the clock of the site; empty: now. The days before keep the water they had.')
        self.fields[CORRECTED].help_text = (
            _('It never was in %(place)s: the days since that was entered are read from the water chosen here instead.')
            % words if words else
            _('It was in the system chosen here all along: the days since its last change are read from its water.'))

    def loop_hidden(self):
        """Whether what the record is in now is not shown to the person."""
        return False

    def loop_changes(self):
        """Whether the form has another system than the record is stored with."""
        if self.instance._state.adding or self.loop_link not in self.fields:
            return False
        chosen, was = self.current(self.loop_link), getattr(self.instance, f'{self.loop_link}_id')
        if chosen is None and self.loop_hidden():
            return False                                    # not shown, so kept
        return (chosen.pk if chosen is not None else None) != was

    def loop_site(self):
        """The site whose clock a move is typed on."""
        raise NotImplementedError

    def clean(self):
        cleaned = super().clean()
        self.instance.loop_move = None
        if MOVED_AT not in self.fields:
            return cleaned
        wall, corrected = cleaned.get(MOVED_AT), cleaned.get(CORRECTED)
        if corrected and wall is not None:
            self.add_error(MOVED_AT, _('Say when it was moved, or that it was entered wrongly, not both.'))
        elif corrected or wall is not None:
            chosen, at = cleaned.get(self.loop_link), None
            if wall is not None:
                zone = zone_of(self.loop_site())
                try:
                    at = on_clock(wall, zone)
                except ValidationError as error:
                    self.add_error(MOVED_AT, error)
                    return cleaned
                refused = loops.refusal(self.instance, at, zone)
                if refused:
                    self.add_error(MOVED_AT, refused)
                    return cleaned
            self.instance.loop_move = loops.Move(chosen.pk if chosen is not None else None, at, bool(corrected))
        return cleaned


def said(record, site):
    """{label: value} of how a changed system was entered, for the activity log beside the change (a resource's
    `snapshot`): empty for a move now, which the entry's own time says."""
    move = record.loop_move
    if move is None:
        return {}
    if move.correct:
        return {str(_('It was entered wrongly')): str(_('Yes'))}
    return {str(_('Moved on')): moment_name(move.at.astimezone(zone_of(site)))}
