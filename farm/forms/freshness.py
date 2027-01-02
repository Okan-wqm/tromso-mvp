"""Making a value count as fresh for longer: asked once, logged as critical, never refused (9-G3, MON-V2). How long a value
says something about the water now decides what every page calls "no recent data" and when its alarm comes: one edit of a
parameter's hours (Water value age limits) or of a probe's heartbeats (its channel) could keep a dead oxygen probe or the last
sample of a hall whose rounds stopped "fresh" for weeks, and nothing said so. Shorter is always free."""
from django import forms
from django.utils.translation import gettext as _, gettext_lazy

ACK = 'longer_fresh_ack'


def longer_fresh(seconds, was, default=None):
    """Whether a freshness of `seconds` is longer than it `was` (None: a new record) and than the default, where there is
    one: what is asked, and what its log entry marks as critical."""
    return seconds > max(was or 0, default or 0)


def time_text(seconds):
    """A freshness in words: 3 min, 12 h, 20 d, 1 d 12 h."""
    parts = []
    for unit, words in ((86400, _('%(count)d d')), (3600, _('%(count)d h')), (60, _('%(count)d min')), (1, _('%(count)d s'))):
        count, seconds = divmod(seconds, unit)
        if count:
            parts.append(words % {'count': count})
    return ' '.join(parts)


class AsksLongerFresh:
    """A TabbedForm that sets how long a value is fresh: `ask_longer_fresh`, called from its `clean`, shows a box at the end
    of the tab `longer_fresh_tab` once the save would make it longer, and stops the save until the box is ticked."""

    longer_fresh_tab = None         # the key of the tab with the fields that decide it

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound:
            self.fields[ACK] = forms.BooleanField(
                label=gettext_lazy('It may count as fresh for that long'), required=False,
                help_text=gettext_lazy('Tick it only when that is meant. The activity log marks it as critical.'))

    def ask_longer_fresh(self, seconds, was, default=None):
        if not longer_fresh(seconds, was, default):
            del self.fields[ACK]
            return
        self.tabs = [(key, label, [*names, ACK] if key == self.longer_fresh_tab else names)
                     for key, label, names in self.tabs]
        if not self.cleaned_data.get(ACK):
            self.add_error(ACK, _('A value will count as fresh for %(new)s (until now %(old)s): for that long after the last '
                                  'value nothing says “no recent data” and no alarm tells that new ones stopped.') % {
                'new': time_text(seconds), 'old': time_text(was or default)})
