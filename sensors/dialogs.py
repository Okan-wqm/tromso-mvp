"""Sensors' dialog in the new look (core/dialogs.py): Move device, opened as a page and drawn by the record-form island
from the same form, view and address as the classic dialog (sensors/device_move.html). Where each channel lands
(sensors/bindings.py `plan_device`) is drawn as a table read only, said again as the device, the place or the role
changes (the form's `refresh_on`: the island posts a draft and the view draws the page again, moving nothing); a channel
that cannot go there says why in its row, and then nothing moves."""
from django.utils.translation import gettext_lazy as _

from core import formpanels, listprops as L
from core.dialogs import props, register


def landing(plan):
    """The landing of each channel (the classic dialog's table: the channel, where it is now, where it is from then)."""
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
        for index, step in enumerate(plan)])


@register('sensors/device_move.html')
def device_move(request, context):
    return props(request, context, [landing(context['plan'])], submit=_('Move device'))
