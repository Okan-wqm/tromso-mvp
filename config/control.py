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
    bad = bool(found.critical) + bool(found.unreadable)         # said first, each on its own
    return [Sign(CRITICAL if at < bad else WARNING, text, reverse(ui.MONITORING))
            for at, text in enumerate(ui.attention_said(found, alarms=False))]


def _lots(rows):
    """How many lots `rows` (inventory.read.Bucket, one per lot and place) are of."""
    return len({row.lot.pk for row in rows})


# Everything the Storage page warns of: {the list of inventory.read.Overview it stands in: (how many, the words)}. A list added there
# without words here fails core/tests_control.py: the board would say "In order" over it.
STORAGE = {
    'expired': (_lots, lambda n: ngettext('%(count)s lot past its expiry date', '%(count)s lots past their expiry date', n)),
    'undelivered': (len, lambda n: ngettext('%(count)s feed fed and never delivered', '%(count)s feeds fed and never delivered', n)),
    'low': (len, lambda n: ngettext('%(count)s item below its reorder level', '%(count)s items below their reorder level', n)),
    'over': (len, lambda n: ngettext('%(count)s place over its capacity', '%(count)s places over their capacity', n)),
    'stranded': (_lots, lambda n: ngettext('%(count)s lot in a deleted place', '%(count)s lots in deleted places', n)),
    'leftover': (_lots, lambda n: ngettext('%(count)s lot of medicine left over', '%(count)s lots of medicine left over', n)),
    'expiring': (_lots, lambda n: ngettext('%(count)s lot expires soon', '%(count)s lots expire soon', n)),
    'emptied': (lambda rows: len({place.pk for place, _item, _day in rows}),
                lambda n: ngettext('%(count)s emptied place to count', '%(count)s emptied places to count', n)),
}
# The same of the items of a site (inventory.read.SiteItem), by the figure that is not nought.
STORAGE_ITEMS = {
    'uncovered': lambda n: ngettext('%(count)s item fed beyond the stock', '%(count)s items fed beyond the stock', n),
    'expired_used': lambda n: ngettext('%(count)s item fed from an expired lot', '%(count)s items fed from expired lots', n),
}


def storage(user):
    """What the Storage page warns of (inventory.views._overview), and the feeds the Feed plan says to order."""
    if not user.has_perm('inventory.view_inventoryoperation'):
        return None
    from farm.health import read as health
    from farm.stock.dates import site_today
    from inventory import feed_plan, read as inventory, services
    found, url, plan = inventory.overview(), reverse('inventory:storage'), reverse('inventory:feed_plan')
    lines = feed_plan.plan().lines
    now, soon = (sum(line.status == status for line in lines) for status in (feed_plan.CRITICAL, feed_plan.WARNING))
    waiting = len(health.waiting_for_store(site_today(None))) if user.has_perm(services.TREATMENT_READ) else 0
    counted = [
        (CRITICAL, now, lambda n: ngettext('%(count)s feed to order now', '%(count)s feeds to order now', n), plan),
        *((WARNING, count(getattr(found, name)), words, url) for name, (count, words) in STORAGE.items()),
        *((WARNING, sum(1 for item in found.site_items if getattr(item, name)), words, url)
          for name, words in STORAGE_ITEMS.items()),
        (WARNING, waiting, lambda n: ngettext('%(count)s treatment waiting for its medicine',
                                              '%(count)s treatments waiting for their medicine', n), url),
        (WARNING, soon, lambda n: ngettext('%(count)s feed to look at in the feed plan',
                                           '%(count)s feeds to look at in the feed plan', n), plan)]
    return [Sign(status, _count(words(count), count), where) for status, count, words, where in counted if count]


def reports(user):
    from config.views import _upcoming
    found = _upcoming(user)
    if found is None:
        return None
    url, late, now, unset = reverse('reports:report_list'), found.get('overdue', 0), len(found['at_once']), len(found['not_set_up'])
    return [Sign(WARNING, _count(words, count), url) for count, words in (
        (late, ngettext('%(count)s overdue', '%(count)s overdue', late)),
        (now, ngettext('%(count)s notice to file at once', '%(count)s notices to file at once', now)),
        # what such a site owes is not known, so nothing is due for it: that is not "in order"
        (unset, ngettext('%(count)s site not set up for reports', '%(count)s sites not set up for reports', unset))) if count]


def tasks(user):
    if not user.has_perm('tasks.view_task'):
        return None
    from tasks import read as tasks
    from tasks.models import Task
    late = tasks.counts(Task.objects.all())['overdue']
    return [Sign(WARNING, _count(ngettext('%(count)s overdue', '%(count)s overdue', late), late),
                 reverse('tasks:task_list'))] if late else []


def people(user):
    """The leave requests the person may decide, and the clock-outs forgotten, whose people still count as on site."""
    leave, clocked = user.has_perm('hr.view_leaverequest'), user.has_perm('hr.view_attendancerecord')
    if not leave and not clocked:
        return None
    from core import ui
    from hr import read as hr
    from hr.models import SchedulingSettings
    from hr.scope import OFFICE, PRODUCTION
    waiting = hr.pending_leave(user, OFFICE) + hr.pending_leave(user, PRODUCTION) if leave else 0
    left = hr.muster(timezone.now(), SchedulingSettings.get().forgotten_after_hours)[2] if clocked else 0
    return [Sign(WARNING, _count(words, count), url) for count, words, url in (
        (left, ngettext('%(count)s forgotten clock-out', '%(count)s forgotten clock-outs', left), ui.url_open(user, *ui.TODAY)),
        (waiting, ngettext('%(count)s leave request to decide', '%(count)s leave requests to decide', waiting),
         reverse('hr:leaverequest_list'))) if count]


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
}

# The kinds whose deleted rows the page Deleted records does not list, and why.
NOT_LISTED = {
    'messaging.Participant': 'a person who left a channel: who is in a private channel is its members’ to know, and they '
                             'are added again there',
    'messaging.Assistant': 'not built yet',
}
