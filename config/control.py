"""What Company › Administration › Control centre (core.control) says of this farm: its areas in the order of the menu, what holds
each, and what of each needs a look now. Every sign is read by the area's own reader, the one its own pages and the company
overview ask; an area without one says nothing of itself ("–"), never that it is in order."""
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy, ngettext

from core.control import CRITICAL, WARNING, Area, Sign


def _count(words, count):
    return words % {'count': count}


def facility(user):
    """The stocked units that need a look, worst first, as the status strip counts them (alarms.read.attention)."""
    if not user.has_perm('alarms.view_alarm'):
        return None
    from alarms import read as alarms
    from core import ui
    found = alarms.attention()
    bad = found.critical + found.unreadable
    return [Sign(CRITICAL if at == 0 and bad else WARNING, text, reverse(ui.MONITORING))
            for at, text in enumerate(ui.attention_said(found, alarms=False))]


def storage(user):
    if not user.has_perm('inventory.view_inventoryoperation'):
        return None
    from inventory import read as inventory
    found, url = inventory.overview(), reverse('inventory:storage')
    return [Sign(WARNING, words, url) for count, words in (
        (len(found.expired), _count(ngettext('%(count)s lot past its expiry date', '%(count)s lots past their expiry date',
                                             len(found.expired)), len(found.expired))),
        (len(found.low), _count(ngettext('%(count)s item below its reorder level', '%(count)s items below their reorder level',
                                         len(found.low)), len(found.low))),
        (len(found.over), _count(ngettext('%(count)s place over its capacity', '%(count)s places over their capacity',
                                          len(found.over)), len(found.over)))) if count]


def reports(user):
    from config.views import _upcoming
    found = _upcoming(user)
    if found is None:
        return None
    url, signs = reverse('reports:report_list'), []
    late = len(found['late']) + len(found['late_duties'])
    if late:
        signs.append(Sign(WARNING, _count(ngettext('%(count)s overdue', '%(count)s overdue', late), late), url))
    if found['at_once']:
        now = len(found['at_once'])
        signs.append(Sign(WARNING, _count(ngettext('%(count)s notice to file at once', '%(count)s notices to file at once', now),
                                          now), url))
    return signs


def tasks(user):
    if not user.has_perm('tasks.view_task'):
        return None
    from tasks import read as tasks
    from tasks.models import Task
    late = tasks.counts(Task.objects.all())['overdue']
    return [Sign(WARNING, _count(ngettext('%(count)s overdue', '%(count)s overdue', late), late),
                 reverse('tasks:task_list'))] if late else []


def people(user):
    if not user.has_perm('hr.view_leaverequest'):
        return None
    from hr import read as hr
    from hr.scope import OFFICE, PRODUCTION
    waiting = hr.pending_leave(user, OFFICE) + hr.pending_leave(user, PRODUCTION)
    return [Sign(WARNING, _count(ngettext('%(count)s leave request to decide', '%(count)s leave requests to decide', waiting),
                                 waiting), reverse('hr:leaverequest_list'))] if waiting else []


def sensors(user):
    """The overview's own tiles (sensors.views.state_tiles) that are red or yellow there."""
    from sensors.pages import state_tile
    from sensors.views import state_tiles
    now = timezone.now()
    tiles = state_tiles(user, now)
    if not tiles:
        return None
    return [Sign(tile['status'], f"{tile['label']}: {tile['figure']}", tile['href'])
            for tile in (state_tile(each, now) for each in tiles) if tile['status']]


def alarms(user):
    if not user.has_perm('alarms.view_alarm'):
        return None
    from alarms import read as alarms
    from core import ui
    found = alarms.attention()
    return [Sign(CRITICAL if found.alarms_critical else WARNING, text, reverse('alarms:alarm_list'))
            for what, text in ui.attention_words(found) if what == ui.ALARMS]


def server(user):
    """What the farm's server said of itself (core.server.state), its first sentence."""
    if not user.has_perm('core.view_serverline'):
        return None
    from core import server
    told = server.state()['told']
    return [] if told.tone == 'ok' else [Sign(told.tone, told.title, reverse('core:server'))]


# `holds`: the apps, and of `farm` the modules of its models, whose records are the area's (core/tests_control.py: every table the
# database viewer shows is in one area). `signs`: what of it needs a look.
AREAS = (
    Area('facility', gettext_lazy('Facility'), 'building', signs=facility, holds=(
        'farm.models.site', 'farm.models.production_department', 'farm.models.system', 'farm.models.tank',
        'farm.models.equipment', 'farm.models.loop_period')),
    Area('fish', gettext_lazy('Fish and stock'), 'fish', holds=('farm.models.stock', 'farm.models.species', 'farm.models.supplier')),
    Area('water', gettext_lazy('Water'), 'droplet', holds=(
        'farm.models.water', 'farm.models.water_point', 'farm.models.temperature_profile')),
    Area('feeding', gettext_lazy('Feeding'), 'utensils', holds=(
        'farm.models.feed', 'farm.models.feeding', 'farm.models.feeding_protocol')),
    Area('health', gettext_lazy('Health'), 'stethoscope', holds=(
        'farm.models.health', 'farm.models.lice_rule', 'farm.models.control_rule', 'farm.models.handling')),
    Area('harvest', gettext_lazy('Harvest'), 'package-check', holds=('farm.models.harvest',)),
    Area('storage', gettext_lazy('Storage'), 'package', signs=storage, holds=('inventory',)),
    Area('tasks', gettext_lazy('Tasks'), 'list-checks', signs=tasks, holds=('tasks',)),
    Area('alarms', gettext_lazy('Alarms'), 'bell', signs=alarms, holds=('alarms',)),
    Area('sensors', gettext_lazy('Sensors'), 'radio', signs=sensors, holds=('sensors',)),
    Area('monitoring', gettext_lazy('Monitoring'), 'monitor', holds=('monitoring',)),
    Area('reports', gettext_lazy('Reports'), 'file-text', signs=reports, holds=('reports',)),
    Area('research', gettext_lazy('Research'), 'flask', holds=('experiments',)),
    Area('people', gettext_lazy('People'), 'users', signs=people, holds=('hr',)),
    Area('messages', gettext_lazy('Messages'), 'message-square', holds=('messaging',)),
    Area('knowledge', gettext_lazy('Knowledge'), 'book-open', holds=('knowledge',)),
    Area('administration', gettext_lazy('Administration'), 'shield', signs=server, holds=('core', 'django.contrib.auth')),
)

# What no page does and one should (the data map's gaps, core.datamap), said for whoever runs the farm: {kind of record: why
# not, and what to do instead}.
GAPS = {
    'messaging.Assistant': gettext_lazy('The assistant is not part of the program yet: nobody can make one.'),
    'messaging.Conversation': gettext_lazy('A conversation is not deleted: a person leaves it, and what was written stays.'),
}

# The kinds whose deleted rows the page Deleted records does not list, and why.
NOT_LISTED = {
    'messaging.Participant': 'a person who left a channel: who is in a private channel is its members’ to know, and they '
                             'are added again there',
    'messaging.Conversation': 'nothing deletes a conversation',
    'messaging.Assistant': 'not built yet',
}
