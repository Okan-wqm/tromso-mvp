"""What Company › Administration › Control centre (core.control) says of this farm: its areas in the order of the menu, what holds
each, and what of each needs a look now. Every sign is read by the area's own reader, the one its own pages and the overviews
ask; what a page warns of above its list has its sign here, or its reason to have none (core/tests_control.py NOTICES). An area
without a reader says nothing of itself ("–"), and one whose readers found nothing says "Nothing waiting", no more than that."""
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core.control import CRITICAL, WARNING, Area, Sign


def _count(words, count):
    return words % {'count': count}


def _counted(rows):
    """[Sign] of the (status, count, words, url) that are not nought; `words`: count -> text."""
    return [Sign(status, _count(words(count), count), url) for status, count, words, url in rows if count]


def _joined(*parts):
    """The signs of an area read by several readers, each None for a person who may not read its part; None when all are."""
    read = [part for part in parts if part is not None]
    return [sign for part in read for sign in part] if read else None


def _asked(asks, url=''):
    """[Sign] of the rows of Production › Overview that wait for a person's own act (config.attention.Ask), each once; `url`: the
    page of all that a sign counts, where each row has one of its own."""
    return list({ask.head: Sign(CRITICAL if ask.status == CRITICAL else WARNING, ask.head, url or ask.url) for ask in asks}.values())


def stock(user):
    """The units whose deaths are raised (farm.stock.raised), the critical first, those nobody looked in today or yesterday
    (farm.stock.looked), and the kinds of fish in stock whose deaths no limit judges; before them the notices Mattilsynet has not
    had, for who may not read them under Fish health."""
    if not user.has_perm('farm.view_stockoperation'):
        return None
    from config import attention
    from farm.stock import raised
    told = [] if user.has_perm('farm.view_healthevent') else _asked(attention.to_notify(user))
    limits = reverse('farm:mortalitylimit_list' if user.has_perm('farm.view_mortalitylimit') else 'farm:production_units')
    return [*told, *_asked(attention.deaths(user), reverse('farm:production_units')), *_asked(attention.rounds(user)),
            *(Sign(WARNING, _('%(fish)s: no mortality limit is on file, so no rise in their deaths is said') % {'fish': target.label}, limits)
              for target in raised.unjudged())]


def facility(user):
    return _joined(_units(user), _places(user))


def _units(user):
    """The stocked units that need a look, worst first, as the status strip counts them (alarms.read.attention)."""
    if not user.has_perm('alarms.view_alarm'):
        return None
    from alarms import read as alarms
    from core import ui
    found = alarms.attention()
    bad = bool(found.critical) + bool(found.unreadable)         # said first, each on its own
    return [Sign(CRITICAL if at < bad else WARNING, text, reverse(ui.MONITORING))
            for at, text in enumerate(ui.attention_said(found, alarms=False))]


# What of the farm's structure hangs in the air, as its own lists say above them: (the model, which of them, the words, the list, its
# filter that shows them).
def _loose():
    from core.widgets import NONE
    from farm.models import Equipment, ProductionDepartment, System
    return (
        (ProductionDepartment, Q(site__isnull=True), lambda n: ngettext(
            '%(count)s production department on no site', '%(count)s production departments on no site', n),
         'farm:productiondepartment_list', f'?site={NONE}'),
        (System, Q(production_department__isnull=True), lambda n: ngettext(
            '%(count)s system in no department', '%(count)s systems in no department', n),
         'farm:system_list', f'?production_department={NONE}'),
        (System, System.flow_unstated(), lambda n: ngettext(
            '%(count)s system with no water flow stated', '%(count)s systems with no water flow stated', n), 'farm:system_list', ''),
        (Equipment, Equipment.in_no_system(), lambda n: ngettext(
            '%(count)s piece of equipment in no system', '%(count)s pieces of equipment in no system', n),
         'farm:equipment_list', f'?system={NONE}'))


def _places(user):
    may = [each for each in _loose() if user.has_perm(f'farm.view_{each[0]._meta.model_name}')]
    return _counted((WARNING, model.objects.filter(which).count(), words, reverse(route) + asked)
                    for model, which, words, route, asked in may) if may else None


def water(user):
    """What the water page, its limits, its points and its temperature days warn of."""
    from farm.water import days_page, points, read, views
    found = views.overview(user)
    if found is None:
        return None
    limits, borrowed = (read.missing_limits(), read.borrowed_limits()) if user.has_perm('farm.view_waterlimit') else ((), ())
    shares = points.share_notes() if user.has_perm('farm.view_samplingpoint') else ()
    return [
        *_counted([
            (CRITICAL, found['critical'], lambda n: ngettext(
                '%(count)s sampling point with a critical value', '%(count)s sampling points with a critical value', n),
             found['critical_url']),
            (WARNING, found['warning'], lambda n: ngettext(
                '%(count)s sampling point with a warning value', '%(count)s sampling points with a warning value', n),
             found['warning_url']),
            (WARNING, len(found['unmeasured']), lambda n: ngettext(
                '%(count)s unit with fish and no water value', '%(count)s units with fish and no water value', n), found['url']),
            (WARNING, len(found['unevaluated']), lambda n: ngettext(
                '%(count)s sampling point with a value that cannot be judged',
                '%(count)s sampling points with a value that cannot be judged', n), found['url']),
            (WARNING, len(limits), lambda n: ngettext(
                '%(count)s kind of fish with a value no limit judges', '%(count)s kinds of fish with a value no limit judges', n),
             reverse('farm:waterlimit_list')),
            (WARNING, len(borrowed), lambda n: ngettext(
                '%(count)s kind of fish whose eggs or alevins are judged by the limits of grown fish',
                '%(count)s kinds of fish whose eggs or alevins are judged by the limits of grown fish', n),
             reverse('farm:waterlimit_list')),
            (WARNING, len(shares), lambda n: ngettext(
                '%(count)s place whose outlets do not add up to 100 %%', '%(count)s places whose outlets do not add up to 100 %%', n),
             reverse('farm:samplingpoint_list'))]),
        *([Sign(WARNING, _('The live sensor values could not be read'), found['url'])] if found['sensors_failed'] else []),
        *([Sign(WARNING, _('The closing of the temperature days is catching up'), reverse('farm:temperature_days'))]
          if days_page.catching_up() else [])]


def health(user):
    """What the health records and the treatments warn of: a listed disease Mattilsynet has not been told of first."""
    return _joined(_health_events(user), _lice(user), _courses(user))


def _health_events(user):
    if not user.has_perm('farm.view_healthevent'):
        return None
    from config import attention
    from farm.health import controls, notices
    url, waiting = reverse('farm:healthevent_list'), notices.waiting()
    listed = sum(event.notifiable for event in waiting)
    return _joined(_counted([
        (CRITICAL, listed, lambda n: notices.heading(True, n), url),
        (CRITICAL, len(waiting) - listed, lambda n: notices.heading(False, n), url),
        (WARNING, len(controls.behind()), lambda n: ngettext(
            '%(count)s site behind on its health controls', '%(count)s sites behind on their health controls', n), url)]),
        _asked(attention.observations(user)))


def _lice(user):
    """The sites at sea over the sea-lice limit (config.attention.sea_lice)."""
    from config import attention
    return _asked(attention.sea_lice(user), reverse('farm:lice_counts')) if user.has_perm('farm.view_licecount') else None


def _courses(user):
    if not user.has_perm('farm.view_treatment'):
        return None
    from config import attention
    from farm.health import withdrawal
    return [*_asked(attention.courses(user)), *_asked(attention.effects(user)), *_counted([(WARNING, len(withdrawal.unresolved()), lambda n: ngettext(
        '%(count)s old course whose withdrawal has no known end', '%(count)s old courses whose withdrawal has no known end', n),
        reverse('farm:treatments'))])]


def harvest(user):
    """The harvests and deliveries found inside a medicine withdrawal and not dealt with (farm.health.cases), then the plans whose day
    has passed (farm.harvest.read.overdue_plans)."""
    from config import attention
    inside = attention.inside(user) if user.has_perm('farm.view_stockoperation') else None
    return _joined(None if inside is None else _asked(inside, inside[0].page if inside else ''),
                   _asked(attention.plans(user)) if user.has_perm('farm.view_handlingplanitem') else None)


def _lots(rows):
    """How many lots `rows` (inventory.read.Bucket, one per lot and place) are of."""
    return len({row.lot.pk for row in rows})


# Everything the Storage page warns of: {the list of inventory.read.Overview it stands in: (how many, the words)}. A list added there
# without words here fails core/tests_control.py: the board would say "Nothing waiting" over it.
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
    """What the Storage page warns of (inventory.views._overview), the feeds the Feed plan says to order, and the batches whose need
    it does not count whole, as its own notices say: with them it cannot be said that no feed is to order."""
    if not user.has_perm('inventory.view_inventoryoperation'):
        return None
    from farm.health import read as health
    from farm.stock.dates import site_today
    from inventory import feed_plan, feed_plan_page, read as inventory, services
    found, url, plan = inventory.overview(), reverse('inventory:storage'), reverse('inventory:feed_plan')
    planned = feed_plan.plan()
    lines, doubts = planned.lines, feed_plan_page.doubts(planned.seen.stays)
    uncounted = {stay.label for stay in doubts.pop('incomplete')}
    reserved = {stay.label for stays in doubts.values() for stay in stays} - uncounted
    now, soon = (sum(line.status == status for line in lines) for status in (feed_plan.CRITICAL, feed_plan.WARNING))
    waiting = len(health.waiting_for_store(site_today(None))) if user.has_perm(services.TREATMENT_READ) else 0
    return _counted([
        (CRITICAL, now, lambda n: ngettext('%(count)s feed to order now', '%(count)s feeds to order now', n), plan),
        (CRITICAL, len(uncounted), lambda n: ngettext(
            '%(count)s batch whose feed need is not counted', '%(count)s batches whose feed need is not counted', n), plan),
        *((WARNING, count(getattr(found, name)), words, url) for name, (count, words) in STORAGE.items()),
        *((WARNING, sum(1 for item in found.site_items if getattr(item, name)), words, url)
          for name, words in STORAGE_ITEMS.items()),
        (WARNING, waiting, lambda n: ngettext('%(count)s treatment waiting for its medicine',
                                              '%(count)s treatments waiting for their medicine', n), url),
        (WARNING, soon, lambda n: ngettext('%(count)s feed to look at in the feed plan',
                                           '%(count)s feeds to look at in the feed plan', n), plan),
        (WARNING, len(reserved), lambda n: ngettext(
            '%(count)s batch the feed plan counts with a reservation', '%(count)s batches the feed plan counts with a reservation', n),
         plan)])


def reports(user):
    from config.views import _upcoming
    found = _upcoming(user)
    if found is None:
        return None
    url, late, now, unset = reverse('reports:report_list'), found.get('overdue', 0), len(found['at_once']), len(found['not_set_up'])
    from reports import due
    return _counted([
        (CRITICAL, len(due.no_longer_match()), lambda n: ngettext(
            '%(count)s filed report its records no longer give', '%(count)s filed reports their records no longer give', n), url),
        (WARNING, late, lambda n: ngettext('%(count)s overdue', '%(count)s overdue', n), url),
        (WARNING, now, lambda n: ngettext('%(count)s notice to file at once', '%(count)s notices to file at once', n), url),
        # what such a site owes is not known, so nothing is due for it: that is not "nothing waiting"
        (WARNING, unset, lambda n: ngettext('%(count)s site not set up for reports', '%(count)s sites not set up for reports', n), url)])


def tasks(user):
    """The overdue tasks, and the recurring ones whose tasks for today are not made yet: those are in no count."""
    if not user.has_perm('tasks.view_task'):
        return None
    from tasks import read as tasks
    from tasks.models import Task
    url = reverse('tasks:task_list')
    return _counted([
        (WARNING, tasks.counts(Task.objects.all())['overdue'], lambda n: ngettext('%(count)s overdue', '%(count)s overdue', n), url),
        (WARNING, len(tasks.unplanned()), lambda n: ngettext(
            '%(count)s recurring task not planned up to today', '%(count)s recurring tasks not planned up to today', n), url)])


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
    return _counted([
        (WARNING, left, lambda n: ngettext('%(count)s forgotten clock-out', '%(count)s forgotten clock-outs', n),
         ui.url_open(user, *ui.TODAY)),
        (WARNING, waiting, lambda n: ngettext('%(count)s leave request to decide', '%(count)s leave requests to decide', n),
         reverse('hr:leaverequest_list'))])


def sensors(user):
    """The overview's own tiles (sensors.views.state_tiles) that are red or yellow there, and the channels whose silence raises no
    alarm (sensors.alarms.uncovered)."""
    from sensors.alarms import uncovered
    from sensors.pages import state_tile
    from sensors.views import state_tiles
    now = timezone.now()
    tiles = state_tiles(user, now)
    if not tiles:
        return None
    return [*(Sign(tile['status'], f"{tile['label']}: {tile['figure']}", tile['href'])
              for tile in (state_tile(each, now) for each in tiles) if tile['status']),
            *_counted([(WARNING, len(uncovered()) if user.has_perm('sensors.view_alarmrule') else 0, lambda n: ngettext(
                '%(count)s channel whose silence raises no alarm', '%(count)s channels whose silence raises no alarm', n),
                reverse('sensors:alarmrule_list'))])]


def alarms(user):
    """Whether anybody checks and sends the alarms at all (alarms.watch), first: without it no open alarm means nothing. Then the
    open ones, and the times ahead when nobody is on shift whom they count on."""
    if not user.has_perm('alarms.view_alarm'):
        return None
    from alarms import read as alarms, watch
    from alarms.models import Channel
    from alarms.transports import connected_channels
    from config import attention
    from core import ui
    url, found, watched = reverse('alarms:alarm_list'), alarms.attention(), watch.state()
    return [*([] if watched.checked else [Sign(CRITICAL, watched.said, url)]),
            *(Sign(CRITICAL if found.alarms_critical else WARNING, text, url)
              for what, text in ui.attention_words(found) if what == ui.ALARMS),
            *([] if Channel.PUSH in connected_channels() else [
                Sign(WARNING, _('Nothing is sent until the push transport is connected.'), url)]),
            *_asked(attention.shifts(user))]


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
    Area('fish', gettext_lazy('Fish and stock'), 'fish', signs=stock, holds=(
        'farm.models.stock', 'farm.models.species', 'farm.models.supplier')),
    Area('water', gettext_lazy('Water'), 'droplet', signs=water, holds=(
        'farm.models.water', 'farm.models.water_point', 'farm.models.temperature_profile')),
    Area('feeding', gettext_lazy('Feeding'), 'utensils', holds=(
        'farm.models.feed', 'farm.models.feeding', 'farm.models.feeding_protocol')),
    Area('health', gettext_lazy('Health'), 'stethoscope', signs=health, holds=(
        'farm.models.health', 'farm.models.lice_rule', 'farm.models.control_rule', 'farm.models.mortality_limit',
        'farm.models.handling', 'farm.models.prescription_copy', 'farm.models.treatment_effect')),
    Area('harvest', gettext_lazy('Harvest'), 'package-check', signs=harvest, holds=(
        'farm.models.harvest', 'farm.models.withdrawal_case')),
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
    'messaging.Participant': 'a person in a channel, one row each time: who was in it is read in its activity log, and a person who '
                             'left is added again there',
    'messaging.Assistant': 'not built yet',
}
