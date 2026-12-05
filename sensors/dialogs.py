"""Sensors' dialog in the new look (core/dialogs.py): Move device, opened as a page and drawn by the record-form island
from the same form, view and address as the classic dialog (sensors/device_move.html). Where each channel lands
(sensors/bindings.py `plan_device`) is drawn as a table read only after the fields, under its title, said again as the
device, the place or the role changes (the form's `refresh_on`: the island posts a draft and the view draws the page
again, moving nothing); a channel that cannot go there says why in its row, and then nothing moves."""
from django.utils.translation import gettext_lazy as _

from core import formpanels, listprops as L
from core.dialogs import props, register


def landing(plan):
    """The landing of each channel (the classic dialog's table: the channel, where it is now, where it is from then),
    under its title in sight, as the classic dialog's heading."""
    if not plan:
        return None
    retired = _('retired or deleted: leaves its place')
    return formpanels.table(_('Where each channel goes'), [
        L.column('channel', _('Channel')), L.column('now', _('Now')), L.column('then', _('From then'))], [
        L.row(index, {
            'channel': L.cell(step.channel.code, strong=True, sub=[
                step.channel.get_quantity_display() if step.moves else f'{step.channel.get_quantity_display()} · {retired}']),
            'now': L.cell(step.current.target if step.current else _('Not placed')),
            'then': L.cell(chip=L.chip('critical', step.reason)) if step.reason else L.cell(step.place or _('Not placed'))})
        for index, step in enumerate(plan)], caption=True)


@register('sensors/device_move.html')
def device_move(request, context):
    """The landing after the fields and before Move device, as the classic dialog draws it, in a polite live region: a
    draft's answer says where each channel will land before the person presses Move device (review M1)."""
    return props(request, context, after=[landing(context['plan'])], submit=_('Move device'))
