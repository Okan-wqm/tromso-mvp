"""What waits for a person's own act among the rows of Needs attention on Production › Overview: the health events Mattilsynet has
not been told of, the units whose deaths are raised, the harvests found inside a medicine withdrawal and not dealt with, the sites
over the sea-lice limit, the sites whose daily round is not recorded, what was seen on the fish and nobody looked into, the plans
whose day passed, the treatments that begin tomorrow, the courses nobody has said were given as planned, the treatments whose effect
nobody has evaluated, the units whose fish wait out degree-days with no water temperature of today, the probes whose calibration day
has come or is near, and the times ahead when nobody is on shift whom the alarms count on. Each is read by its own area's one reader,
only for a person who may open the page where it is dealt with, and absent when there is none. Its words are finished here once, and
both looks draw them (templates/_production_overview.html, config/production_props.py): the head's chips say `head`, once each."""
from dataclasses import dataclass
from datetime import timedelta

from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _, ngettext

from alarms import read as alarms_read
from core import ui
from core.navigation import name_of
from farm import words
from farm.harvest import read as harvest_read
from farm.health import cases, effect, notices, read as health_read
from farm.health.rises import beside, chip
from farm.health.views import EFFECT, LAST_DAY, PLANNED
from farm.models import Treatment
from farm.stock import looked, raised
from farm.stock.dates import earliest, local_today, shown_date
from farm.stock.services import RECORD
from farm.templatetags.health import lice
from farm.water import due, parameters
from farm.water.views import RECORD as WATER_RECORD
from sensors import read as sensors_read
from sensors.words import calibration_said

LISTED = 5          # the plans, the courses, the units and the probes a row names; how many more there are is said


@dataclass(frozen=True)
class Ask:
    """One row: its kind (`data-attention`) and key, its chip (the icon, the text), what it is about, what to do, the page
    where that is done, and what the page's head says of it."""
    kind: str
    key: str
    icon: str
    chip: str
    title: str
    text: str
    url: str
    link: str
    head: str
    status: str = 'warning'         # or 'critical': such a row stands above every other
    # what a page that only counts them says (config/company_props.py): how many its head counts, what is wrong, the page of them all
    count: int = 1
    said: str = ''
    page: str = ''


def _named(names, count):
    """The first of them, and how many more there are."""
    more = count - len(names)
    return ', '.join([*names, *([_('and %(more)s more') % {'more': more}] if more > 0 else [])])


def inside(user):
    """The harvests for food and the live deliveries found inside a medicine withdrawal that nobody has written off as dealt with
    (farm.health.cases), the newest first: critical, for a person who may read the stock."""
    if not user.has_perm('farm.view_stockoperation'):
        return []
    found = cases.waiting()
    if not found:
        return []
    head = ngettext('%(count)s harvest or delivery inside a withdrawal, not dealt with',
                    '%(count)s harvests or deliveries inside a withdrawal, not dealt with', len(found)) % {'count': len(found)}
    page, rows = f"{reverse('farm:stock_records')}?inside=1", []
    for case in found[:LISTED]:
        line = case.operation.movements.all()[0]
        url = cases.url(user, case, page)
        rows.append(Ask('withdrawal-case', f'withdrawal-case-{case.operation.pk}', 'octagon', _('Inside a withdrawal'),
                        f'{case.operation.kind_label()} {shown_date(case.operation.date)} · {line.unit.code} · {line.batch.code}',
                        ' '.join(case.said), url or page, str(words.WHAT_WAS_DONE) if url else _('Stock records'), head, 'critical',
                        len(found), case.said[0], page))
    if len(found) > LISTED:
        rows.append(Ask('withdrawal-case', 'withdrawal-case-more', 'octagon', _('Inside a withdrawal'),
                        _('and %(more)s more') % {'more': len(found) - LISTED}, '', page, _('Stock records'), head, 'critical', len(found),
                        '', page))
    return rows


def to_notify(user):
    """The health events Mattilsynet is to be told of at once and has not been (farm.health.notices.waiting: a listed disease suspected
    or found, dyrehelseforskriften § 7; an event serious for the fish's welfare, akvakulturdriftsforskriften § 14), above everything
    else until the notice is filed: for everyone who works with the fish of the site or their health, since § 7 binds each of them.
    Who may not read the health events is told the site and the duty, not the event; who may file the notice gets the way to it."""
    may_read = user.has_perm('farm.view_healthevent')
    if not (may_read or user.has_perm('farm.view_stockoperation')):
        return []
    events = notices.waiting()
    listed = sum(event.notifiable for event in events)
    other = len(events) - listed
    heads = {True: notices.heading(True, listed), False: notices.heading(False, other)}
    page = reverse('farm:healthevent_list') if may_read else reverse('farm:production_units')
    rows = []
    for event in sorted(events, key=lambda each: (not each.notifiable, each.date)):
        start = notices.start_url(event, user) if may_read else ''
        said = (str(event) if may_read
                else _('a listed disease is suspected or confirmed') if event.notifiable
                else _('an event was serious for the welfare of the fish'))
        ask = (notices.why(event) if start else
               _('Mattilsynet has not been told. Tell it at once, by telephone if need be, and tell who is responsible for the fish’s health: '
                 'whoever suspects a listed disease must notify it (dyrehelseforskriften § 7).') if event.notifiable else
               _('Mattilsynet has not been told. Tell who is responsible for the fish’s health: it is to be told at once '
                 '(akvakulturdriftsforskriften § 14).'))
        rows.append(Ask('notice', f'notice-{event.pk}', 'octagon', _('Notify Mattilsynet'), event.site.name,
                        f'{said[:1].upper()}{said[1:]}. {ask}', start or page,
                        _('Record the notice') if start else _('Health events') if may_read else _('Production units'),
                        heads[event.notifiable], 'critical', listed if event.notifiable else other, said, page))
    return rows


def deaths(user):
    """The units whose deaths are raised now (farm.stock.raised), the critical first, each with what is done about it
    (farm.health.rises): for a person who may read the stock."""
    if not user.has_perm('farm.view_stockoperation'):
        return []
    rises = list(raised.now().values())
    critical = sum(found.critical for found in rises)
    heads = {True: ngettext('%(count)s unit with critical mortality', '%(count)s units with critical mortality', critical)
             % {'count': critical},
             False: ngettext('%(count)s unit with raised mortality', '%(count)s units with raised mortality', len(rises) - critical)
             % {'count': len(rises) - critical}}
    counts, page = {True: critical, False: len(rises) - critical}, reverse('farm:production_units')
    said = beside(user, rises[:max(critical, LISTED)])
    rows = [Ask('mortality', f'mortality-{rise.found.unit.pk}', 'octagon' if rise.found.critical else 'alert', chip(rise.found),
                rise.found.unit.code, f'{rise.found.said}. {rise.asks}', rise.url, rise.link, heads[rise.found.critical],
                'critical' if rise.found.critical else 'warning', counts[rise.found.critical], str(rise.found.said), page)
            for rise in said]
    if len(rises) > len(said):
        rows.append(Ask('mortality', 'mortality-more', 'alert', _('Raised mortality'),
                        _('and %(more)s more') % {'more': len(rises) - len(said)},
                        ', '.join(found.unit.code for found in rises[len(said):]), page, _('Production units'), heads[False],
                        count=counts[False], page=page))
    return rows


def sea_lice(user):
    """The sites at sea over the sea-lice limit at their last week of counts (farm.health.read.lice_over): critical over the
    regulation's, a warning over the site's own stricter one."""
    if not user.has_perm('farm.view_licecount'):
        return []
    weeks = health_read.lice_over()
    health_read.count_stocked(weeks)
    law = sum(week.over_limit for week in weeks)
    heads = {True: ngettext('%(count)s site over the sea-lice limit', '%(count)s sites over the sea-lice limit', law) % {'count': law},
             False: ngettext('%(count)s site over its own sea-lice limit', '%(count)s sites over their own sea-lice limit',
                             len(weeks) - law) % {'count': len(weeks) - law}}
    page, rows = reverse('farm:lice_counts'), []
    for week in weeks:
        said = _('week %(week)s, last counted %(day)s: %(average)s adult female lice per fish, and it must be below %(limit)s (%(counted)s of '
                 '%(stocked)s units counted)') % {
                     'week': week.week, 'day': shown_date(max(count.date for count in week.counts)),
                     'average': lice(week.adult_females), 'limit': lice(week.limit if week.over_limit else week.judged.own),
                     'counted': len(week.counts), 'stocked': week.stocked}
        do = (_('Bring the lice down at once, by slaughtering the fish if nothing else does it (luseforskriften § 8), and count again: this '
                'stands until a count is below the limit.') if week.over_limit else
              _('This is the site’s own limit, before the regulation’s %(limit)s: act now, and count again.') % {'limit': lice(week.limit)})
        rows.append(Ask('lice', f'lice-{week.site.pk}', 'octagon' if week.over_limit else 'alert', _('Sea lice'), week.site.name,
                        f'{said[:1].upper()}{said[1:]}. {do}', f"{page}?{urlencode({'site': week.site.pk})}", _('Sea-lice counts'),
                        heads[week.over_limit], 'critical' if week.over_limit else 'warning',
                        law if week.over_limit else len(weeks) - law, said, page))
    return rows


def rounds(user):
    """The sites with units whose fish nobody is recorded as having looked at today, once the hour set for the daily round has come
    (farm.stock.looked.missing), and those of yesterday until the hour set for them (`forgotten`): a row a site and day, naming the
    units, and the way to record the round there."""
    if not user.has_perm('farm.view_stockoperation'):
        return []
    today, before = looked.missing(), looked.forgotten()
    count, count_before = (sum(len(each.units) for each in found) for found in (today, before))
    head = ngettext('%(count)s unit with no round today', '%(count)s units with no round today', count) % {'count': count}
    head_before = ngettext('%(count)s unit with no round yesterday', '%(count)s units with no round yesterday', count_before) % {
        'count': count_before}
    rows = []
    for each in [*today, *before]:
        site, late = each.site, each in before
        records = site is not None and user.has_perm(RECORD)
        asked = {'site': site.pk, **({'date': each.day.isoformat()} if late else {})} if records else {}
        address = f"{reverse('farm:mortality_round')}?{urlencode(asked)}" if records else reverse('farm:production_units')
        units = {'units': _named([unit.code for unit in each.units], len(each.units)), 'day': shown_date(each.day)}
        rows.append(Ask('round', f'round-{"yesterday-" if late else ""}{site.pk if site else "none"}', 'list-checks', _('No round'),
                        site.name if site else _('No site'),
                        (_('Nobody is recorded as having looked for dead fish yesterday, %(day)s, in %(units)s. Record that round if somebody '
                           'looked; if nobody did, look now.') if late else
                         _('Nobody is recorded as having looked for dead fish today in %(units)s. Look, and record the round, also when '
                           'there are none.')) % units,
                        address, _('Mortality round') if records else _('Production units'), head_before if late else head, page=address))
    return rows


def observations(user):
    """The sites where somebody reported something seen on the fish and nobody has looked into it: an open observation without a
    diagnosis, an assessment or a recommendation, last written by whoever reported it (farm.health.read.unanswered). For a person who
    may write on it, and did not report it."""
    if not user.has_perm('farm.change_healthevent'):
        return []
    rows, sites = [], {}
    for event in health_read.unanswered(user):
        sites.setdefault(event.site, []).append(event)
    count = sum(map(len, sites.values()))
    head = ngettext('%(count)s observation to look into', '%(count)s observations to look into', count) % {'count': count}
    for site, events in sites.items():
        named = [' '.join(filter(None, (', '.join(unit.code for unit in event.units.all()) or str(words.WHOLE_SITE), shown_date(event.date),
                                        f"({', '.join(map(str, event.sign_labels()))})" if event.signs else ''))) for event in events]
        rows.append(Ask('observation', f'observation-{site.pk}', 'stethoscope', _('Observation'), site.name, _(
            '%(events)s. Look into it: write what it is or what to do, or close it.') % {'events': _named(named[:LISTED], len(named))},
            reverse('farm:healthevent_edit', args=[events[0].pk]) if len(events) == 1 else
            f"{reverse('farm:healthevent_list')}?{urlencode({'site': site.pk, 'kind': 'observation', 'state': 'open'})}",
            _('Health event') if len(events) == 1 else _('Health events'), head, page=reverse('farm:healthevent_list')))
    return rows


def plans(user):
    """The harvests and transports planned for a day that has passed (farm.harvest.read.overdue_plans)."""
    if not ui.may_open(user, 'farm:handlingplanitem_list'):
        return []
    plans = harvest_read.overdue_plans(LISTED)
    if not plans.count:
        return []
    title = ngettext('%(count)s overdue plan', '%(count)s overdue plans', plans.count) % {'count': plans.count}
    names = [f'{plan.get_kind_display()} {plan.unit.code} {shown_date(plan.date)}' for plan in plans.first]
    return [Ask('plans', 'plans', 'clock', _('Overdue'), title, _(
        '%(plans)s. Record what was done from its plan, move the plan to a new day, or cancel it.') % {
            'plans': _named(names, plans.count)}, plans.url, _('Harvest plan'), title)]


def courses(user):
    """The courses whose planned last day has come and nobody has confirmed (farm.health.read.last_days_open), as long as the
    day can still be changed (farm.health.services.change_last_day): for a person who may say it. The older ones wait on
    Treatments."""
    if not (user.has_perm('farm.change_treatment') and ui.may_open(user, 'farm:treatments')):
        return []
    first = earliest()
    courses = health_read.last_days_open(since=first)
    if not courses:
        return []
    title = ngettext('%(count)s last day to confirm', '%(count)s last days to confirm', len(courses)) % {'count': len(courses)}
    names = [f"{course.medicine.name if course.medicine else course.get_method_display()} "
             f"{'+'.join(unit.code for unit in course.units.all())} {shown_date(course.end_date)}" for course in courses[:LISTED]]
    text = _('%(courses)s. Say whether each was given until its planned last day: the withdrawal counts from that day.') % {
        'courses': _named(names, len(courses))}
    return [Ask('last-day', 'last-day', 'clock', str(words.GIVEN_AS_PLANNED), title,
                f"{text} {_('A last day older than %(date)s cannot be changed.') % {'date': shown_date(first)}}",
                f"{reverse('farm:treatments')}?{urlencode({'show': LAST_DAY, 'from': first.isoformat()})}", _('Treatments'),
                title)]


def planned(user):
    """The courses that begin today or tomorrow and were planned before (farm.health.read.begins_by), for a person who reads the
    treatments: whoever gives them is told the day before."""
    if not (user.has_perm('farm.view_treatment') and ui.may_open(user, 'farm:treatments')):
        return []
    found = health_read.begins_by(local_today() + timedelta(days=1))
    if not found:
        return []
    title = ngettext('%(count)s planned treatment begins tomorrow', '%(count)s planned treatments begin tomorrow', len(found)) % {
        'count': len(found)}
    names = [f"{each.what} {'+'.join(unit.code for unit in each.units.all())} {shown_date(each.start_date)}" for each in found[:LISTED]]
    return [Ask('planned', 'planned', 'calendar', str(words.PLANNED), title, _(
        '%(treatments)s. See that the medicine is there and that whoever gives it knows the dose.') % {
            'treatments': _named(names, len(found))},
        f"{reverse('farm:treatments')}?{urlencode({'show': PLANNED})}", _('Treatments'), title)]


def effects(user):
    """The treatments whose effect nobody has said, so many days after their last (farm.health.effect.waiting): for a person who may
    say it."""
    if not (user.has_perm(effect.RECORD) and ui.may_open(user, 'farm:treatments')):
        return []
    found = effect.waiting()
    if not found:
        return []
    title = ngettext('%(count)s treatment without an evaluated effect', '%(count)s treatments without an evaluated effect', len(found)) % {
        'count': len(found)}
    names = [f"{each.what} {'+'.join(unit.code for unit in each.units.all())} {shown_date(each.end_date)}" for each in found[:LISTED]]
    return [Ask('effect', 'effect', 'clock', str(words.EFFECT_NOT_EVALUATED), title, _(
        '%(treatments)s. Say how each worked, before the same medicine is used again.') % {'treatments': _named(names, len(found))},
        f"{reverse('farm:treatments')}?{urlencode({'show': EFFECT})}", _('Treatments'), title)]


def _temperatures(user, holds, here):
    """The units whose fish wait out the degree-days of a medicine withdrawal (`holds`: the page's own read of what is in force
    today) and whose water has no temperature of today, at the unit or at its loop (farm.water.due.measured_today): for a person
    who may record one. A unit that reader leaves out is one they may not be told of."""
    waiting = [hold['unit'] for hold in holds if any(_adding_up(block, hold['unit']) for block in hold['blocks'])]
    if not waiting or not user.has_perm(WATER_RECORD):
        return []
    today = due.measured_today(waiting, parameters.TEMPERATURE)
    missing = [unit for unit in waiting if today.units.get(unit.pk) is False]
    if not missing:
        return []
    chip = _('No temperature today')
    text = _('No water temperature measured today. Their medicine withdrawal counts degree-days: a day without one is counted at '
             'an assumed temperature, or as 0 °C.')
    if today.sensors_failed:
        text = f"{text} {_('Live sensor values could not be read: samples only.')}"
    query = {**({'unit': missing[0].pk} if len(missing) == 1 else {}), 'next': here}
    return [Ask('temperature', 'temperature', 'droplet', chip, _named([unit.code for unit in missing[:LISTED]], len(missing)), text,
                f"{reverse('farm:water_record')}?{urlencode(query)}", _('Record water sample'), chip)]


def _adding_up(block, unit):
    """Whether today's temperature counts for the end of a withdrawal: its degree-days are not reached yet (`approximate`: the end
    is projected, or not known until a temperature is), and the course's last day has passed."""
    return block.approximate and isinstance(block.source, Treatment) and block.source.end_date < local_today(unit)


def _calibrations(user):
    """The probes whose calibration day has passed, is today or is near (sensors.read.calibrations_due), each with its day: for a
    person who may record a calibration."""
    if not (user.has_perm('sensors.change_channel') and ui.may_open(user, 'sensors:channel_list')):
        return []
    probes = sensors_read.calibrations_due()
    if not probes:
        return []
    title = ngettext('%(count)s probe to calibrate', '%(count)s probes to calibrate', len(probes)) % {'count': len(probes)}
    names = [f'{probe.channel}: {calibration_said(probe)[1]}' for probe in probes[:LISTED]]
    text = _('%(probes)s. Calibrate each and record it on its channel, also when nothing had to be changed.') % {
        'probes': _named(names, len(probes))}
    return [Ask('calibration', 'calibration', 'clock', _('To calibrate'), title, text,
                f"{reverse('sensors:channel_list')}?calibration=due", _('Sensor channels'), title)]


def shifts(user):
    """The times nobody is on shift whom the alarm recipient rules count on, in the words of Alarm recipients
    (alarms.read.EmptyShift), with the page the person mends them on."""
    recipients = ui.url_open(user, 'alarms:recipientrule_list')
    url = recipients or ui.url_open(user, 'hr:production_shiftassignment_list', 'hr:shiftassignment_list')
    if not url:
        return []
    rows = []
    for index, shift in enumerate(alarms_read.empty_shifts_for(user)):
        chip = _('Nobody on shift for alarms') if shift.cannot or shift.empty else _('No shift plan yet for alarms')
        rows.append(Ask('shift', f'shift-{index}', 'alert', chip, shift.where, ' '.join(shift.said), url,
                        name_of(url), chip))
    return rows


def asks(user, holds, here):
    """The rows for this person; `holds`: farm.stock.views.overview's, `here`: the page a dialog comes back to."""
    return [*to_notify(user), *deaths(user), *inside(user), *sea_lice(user), *rounds(user), *observations(user), *shifts(user),
            *_temperatures(user, holds, here), *planned(user), *courses(user), *effects(user), *plans(user), *_calibrations(user)]


def heads(rows):
    """What the page's head says of them: [(icon, text)], each text once."""
    return list({row.head: (row.icon, row.head) for row in rows}.values())
