"""Company › Alarms › Alarms and Alarm snoozes in the new look (behind `?ui=next`, core.ui.is_next): drawn by the shared list
page (island `list-page`, frontend/islands/ui/ListPage.tsx) from props made here with core/listprops.py's words. Each is read
by its view in alarms/views.py exactly as for the classic page (the same rows, the same page of them, the same filter) and
worded with the classic template's msgids (templates/alarms/alarm_list.html, alarm_snoozes.html), so core.pagesays holds
each new page to its old one. The pages' safety lines (whether the alarms are checked and sent, nothing sent while no
transport is connected, the units that need a look, the worker, a flood) stay the server's, above the list and first, as
the classic page says them (templates/alarms/_list_above_next.html, _list_head_next.html)."""
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import listprops as L, navigation
from core.people import person_name
from core.templatetags.dates import site_clock
from farm.water import parameters

from .models import Source

DASH = '–'
# What is said of an alarm with no notification that is not for want of anybody to notify (read.mark_untold).
UNTOLD = {'critical': gettext_lazy('Through its critical alarm'), 'next': gettext_lazy('Whom to notify is being worked out')}
MOST_PEOPLE = 10            # the people What opens most names above its lines (each line names its own, all of them)
TUNED = gettext_lazy('How long a value must hold before it is an alarm, and how far it must come back to end it, are set here:')


def moment(value, where):
    """A moment on the clock of `where` (a site; none: the company's), dd.mm.yyyy HH:MM, as the classic page says it."""
    return formats.date_format(site_clock(value, where), 'DATETIME_FORMAT')


def severity(alarm):
    """An alarm's severity as the classic page's badge: critical in red, any other as a warning."""
    return L.chip('critical' if alarm.severity == 'critical' else 'warning', alarm.get_severity_display())


def units_notices(note, at):
    """What the Alarms page says of the units that need a look on Monitoring (`note`: alarms.views.units_note), as they were at
    `at`: [] when none does."""
    if not note:
        return []
    monitoring = (note['url'], _('See them on Monitoring')) if note['url'] else None
    dated = _('As it was at %(at)s.') % {'at': moment(at, None)}
    if note.get('failed'):
        return [L.notice('units-unread', 'critical', _('The units that need a look could not be read here.'), link=monitoring, detail=dated)]
    status, said = note['status'], [_('On the Monitoring screen: %(units)s.') % {'units': note['text']}]
    if note['unalarmed']:
        said.append(ngettext('%(count)s unit with critical or warning water has no open alarm.',
                             '%(count)s units with critical or warning water have no open alarm.', note['unalarmed'])
                    % {'count': note['unalarmed']})
    return [L.notice('units', status, ' '.join(said), link=monitoring, detail=dated)]


def flood_notices(floods):
    """Each flood of open alarms of one kind (alarms.floods), a warning each."""
    return [L.notice('flood', 'warning', _('Alarm flood: %(size)s open %(severity)s alarms of one kind since %(since)s.') % {
        'size': flood.size, 'severity': flood.alarms[0].get_severity_display(), 'since': moment(flood.since, flood.alarms[0].site)},
        items=[flood.alarms[0].about], detail=_('Each is listed below; a person gets one message for them. The first:'))
        for flood in floods]


def shown(state):
    """The page's filter: the open alarms, every alarm, or the alarms counted by what opens them (alarms/tally.py)."""
    return L.choice('state', _('Show'), state, [('open', _('Open alarms')), ('all', _('Every alarm')),
                                                ('most', _('What opens most'))])


def alarm_list_props(request, page, state, label, can_acknowledge):
    """Alarms: open ones first, each with its severity, what and where, when it opened, when and why it cleared, whether anyone could be
    notified and at which level, and whether it was acknowledged; Acknowledge
    on the rows in `can_acknowledge` (alarm ids); `untold` is on each alarm (read.mark_untold). An open alarm's row carries its severity's edge."""
    def what(alarm):
        snoozed = (_('Snoozed until %(until)s') % {'until': moment(alarm.snoozed_until, alarm.site)}
                   if alarm.snoozed_until else '')
        return L.cell(alarm.said, href=reverse('alarms:alarm_detail', args=[alarm.pk]), strong=True,
                      sub=[alarm.get_source_display()], alert=L.chip('warning', snoozed) if snoozed else None)

    def cleared(alarm):
        if alarm.is_cleared:
            return L.cell(moment(alarm.clearance.cleared_at, alarm.site), sub=[alarm.clearance.get_cause_display()])
        return L.cell(chip=L.chip('neutral', _('Open')))

    def notified(alarm):
        if alarm.untold:
            return L.cell(UNTOLD[alarm.untold])
        if not alarm.notifications_count:
            return L.cell(chip=L.chip('critical', _('Nobody to notify')))
        said = ngettext('%(people)s notification', '%(people)s notifications', alarm.notifications_count) % {
            'people': alarm.notifications_count}
        return L.cell(said, sub=[_('level %(level)s') % {'level': alarm.top_level} if alarm.top_level else ''])

    def actions(alarm):
        if alarm.pk not in can_acknowledge:
            return []
        return [L.post(reverse('alarms:alarm_acknowledge', args=[alarm.pk]), _('Acknowledge'), 'check-circle',
                       fields=[('state', state), ('page', page.number)], labelled=True)]

    columns = [L.column('severity', _('Severity')), L.column('what', _('What')), L.column('where', _('Where')),
               L.column('opened', _('Opened')), L.column('cleared', _('Cleared'), phone=False), L.column('notified', _('Notified')),
               L.column('acknowledged', _('Acknowledged'))]
    rows = [L.row(alarm.pk, {
        'severity': L.cell(chip=severity(alarm)),
        'what': what(alarm),
        'where': L.cell(alarm.production_department or alarm.site or DASH),
        'opened': L.cell(moment(alarm.opened_at, alarm.site)),
        'cleared': cleared(alarm),
        'notified': notified(alarm),
        'acknowledged': L.cell(_('Yes') if alarm.acknowledgements_count else DASH),
    }, actions(alarm), status=None if alarm.is_cleared else ('critical' if alarm.severity == 'critical' else 'warning'))
        for alarm in page.object_list]
    return L.page_props(
        request, label=label, columns=columns, rows=rows,
        filters=[shown(state)],
        empty=_('No alarm is open.') if state == 'open' else _('No alarm yet.'),
        page=page, pager_query=f'state={state}')


def most_said(alarms, start, end):
    """What was counted, and from when until when (the company's clock)."""
    return _('Alarms counted: %(alarms)s, opened from %(start)s to %(end)s. Each is in one of three: somebody acknowledged it, '
             'the system cleared it and nobody has acknowledged it, or it is open and nobody has. Notifications are the ones '
             'written for people about these alarms, sent or waiting.') % {
                 'alarms': formats.localize(alarms), 'start': moment(start, None), 'end': moment(end, None)}


def most_clipped(days):
    return ngettext('A page shows at most %(days)s day: the first day was moved.',
                    'A page shows at most %(days)s days: the first day was moved.', days) % {'days': days}


def most_tuned(user):
    """Where the times and the distances of every alarm are set, for who may read them: [(address, name)]."""
    return [(entry.url(), entry.label) for entry in (navigation.place(perm).entry for perm in (
        'alarms.view_severitypolicy', 'alarms.view_parameterdeadband')) if entry.allowed_for(user)]


def _record(user, label, name, pk):
    """A record's edit page for who may edit it, else its read page for who may read it, else ''."""
    for verb, page in (('change', 'edit'), ('view', 'detail')):
        if user.has_perm(f'{label}.{verb}_{name}'):
            return reverse(f'{label}:{name}_{page}', args=[pk])
    return ''


def most_lines(user, rows, limited):
    """The lines of What opens most for both looks: each what opened (a link to the newest), its figures, whom it called
    (by name for who may read the alarm recipients) and the way to the rule or the limit it comes from, for who may open that. `limited`: the
    parameters some water limit judges; `untold` is on each newest alarm (read.mark_untold)."""
    named = user.has_perm('alarms.view_recipientrule')

    def what(row):
        alarm, place = row.newest, row.place
        if row.source == Source.WATER_LIMIT and place is not None and alarm.parameter in parameters.NAMED:
            judged = _('Dissolved oxygen') if alarm.parameter in parameters.SAME_QUANTITY else parameters.get(alarm.parameter).label
            return f'{judged} · {place.code}'
        if row.rule is not None and (row.rule.channel_id or row.channel is not None):
            return str(row.rule) if row.rule.channel_id else f'{row.rule} · {row.channel}'
        return alarm.said

    def lead(row):
        """What it comes from: (address, name, icon), the address '' where there is none to open."""
        if row.source == Source.WATER_LIMIT:
            entry = navigation.place('farm.view_waterlimit').entry
            codes = {parameters.limit_code(row.newest.parameter), parameters.SAME_QUANTITY.get(row.newest.parameter)} & limited
            asked = f"?{urlencode({'parameter': codes.pop()})}" if len(codes) == 1 else ''     # both units: the whole list
            return entry.url() + asked if entry.allowed_for(user) else '', entry.label, 'gauge'
        if row.rule is not None and not row.rule.is_deleted:
            return _record(user, 'sensors', 'alarmrule', row.rule.pk), _('Alarm rule'), 'bell'
        if row.newest.device is not None and not row.newest.device.is_deleted:
            return _record(user, 'sensors', 'device', row.newest.device.pk), _('Device'), 'cpu'
        return '', '', ''

    def off(rule):
        if rule is None or rule.is_active and not rule.is_deleted:
            return ''
        return _('Deleted') if rule.is_deleted else _('Inactive')
    return [{
        'key': row.newest.pk, 'chip': severity(row.newest), 'what': what(row),
        'alarm': reverse('alarms:alarm_detail', args=[row.newest.pk]),
        'sub': [str(said) for said in (
            row.newest.get_source_display(), off(row.rule), row.newest.production_department or row.newest.site,
            _('Last opened %(moment)s') % {'moment': moment(row.newest.opened_at, row.newest.site)}) if said],
        'opened': formats.localize(row.opened), 'acknowledged': formats.localize(row.acknowledged),
        'cleared': formats.localize(row.cleared), 'waiting': formats.localize(row.waiting),
        'notifications': formats.localize(row.notifications),
        'told': ngettext('to %(people)s person', 'to %(people)s people', len(row.told)) % {'people': len(row.told)}
        if row.told else UNTOLD[row.newest.untold] if row.newest.untold else _('Nobody to notify'),
        'who': [f'{person_name(each.person)}: {formats.localize(each.notifications)}' for each in row.told] if named else [],
        'lead': lead(row)} for row in rows]


def most_people(user, people):
    """Who got most of the notifications, for who may read the alarm recipients: {'title', 'text', 'items'}, the first
    MOST_PEOPLE by name and how many more; None for anybody else, and when nobody was notified."""
    if not people or not user.has_perm('alarms.view_recipientrule'):
        return None
    items = [ngettext('%(person)s: %(notifications)s, about %(alarms)s alarm', '%(person)s: %(notifications)s, about %(alarms)s alarms',
                      each.alarms) % {'person': person_name(each.person), 'notifications': formats.localize(each.notifications),
                                      'alarms': formats.localize(each.alarms)} for each in people[:MOST_PEOPLE]]
    more = len(people) - MOST_PEOPLE
    if more > 0:
        items.append(ngettext('and %(more)s more person', 'and %(more)s more people', more) % {'more': formats.localize(more)})
    return {'title': _('Who got most notifications'), 'items': items,
            'text': ngettext('%(people)s person was notified.', '%(people)s people were notified.', len(people)) % {
                'people': formats.localize(len(people))}}


def most_columns():
    """(key, its column's words, whether it is a figure) of What opens most, for both looks."""
    return [('severity', _('Severity'), False), ('what', _('What'), False), ('opened', _('Times opened'), True),
            ('acknowledged', _('Acknowledged'), True), ('cleared', _('Cleared, not acknowledged'), True),
            ('waiting', _('Open, not acknowledged'), True), ('notifications', _('Notifications'), True)]


def most_props(request, context):
    """What opens most in the new look: `context` is the classic page's (alarms.views.opens_most)."""
    rows = [L.row(line['key'], {
        'severity': L.cell(chip=line['chip']), 'what': L.cell(line['what'], href=line['alarm'], strong=True, sub=line['sub']),
        **{key: L.cell(line[key]) for key in ('opened', 'acknowledged', 'cleared', 'waiting')},
        'notifications': L.cell(line['notifications'], sub=[line['told']],
                                more=L.details(_('Who'), line['who']) if line['who'] else None),
    }, [L.link(*line['lead'], labelled=True)] if line['lead'][0] else ())
        for line in context['lines']]
    return L.page_props(
        request, label=context['title'], columns=[L.column(*each) for each in most_columns()], rows=rows,
        filters=[shown(context['state']), L.day('from', _('From'), context['first']), L.day('to', _('To'), context['last'])],
        notices=[L.notice('clipped', 'warning', context['clipped'])] if context['clipped'] else (), lines=[context['said']],
        how=[L.how(**context['people'])] if context['people'] else (),
        foot=[L.foot(TUNED, *context['tuned'])] if context['tuned'] else (), empty=_('No alarm opened on these days.'), page=context['page'], pager_query=context['pager_query'])


def snoozes_props(request, page, in_force, label):
    """Alarm snoozes: every snooze, newest first: the alarm and its severity, who snoozed it, from when until when, why, and
    whether it is in force, ran out or was ended early (and by whom); what a snooze does, said above them."""
    def person(user):
        return user.get_full_name() or user.get_username()

    def state(snooze):
        if snooze.pk in in_force:
            return L.cell(chip=L.chip('neutral', _('In force')))
        if getattr(snooze, 'end', None) is not None:             # no row of its end: it ran out
            return L.cell(_('Ended early by %(person)s, %(at)s') % {
                'person': person(snooze.end.user), 'at': moment(snooze.end.ended_at, snooze.alarm.site)})
        return L.cell(_('Ran out'))

    columns = [L.column('alarm', _('Alarm')), L.column('by', _('Snoozed by')), L.column('at', _('Snoozed at')),
               L.column('until', _('Snoozed until')), L.column('why', _('Why')), L.column('state', _('State'))]
    rows = [L.row(snooze.pk, {
        'alarm': L.cell(snooze.alarm.said, href=reverse('alarms:alarm_detail', args=[snooze.alarm_id]), strong=True,
                        sub=[snooze.alarm.get_severity_display()]),
        'by': L.cell(person(snooze.user)),
        'at': L.cell(moment(snooze.shelved_at, snooze.alarm.site)),
        'until': L.cell(moment(snooze.until, snooze.alarm.site)),
        'why': L.cell(snooze.reason, cut=True),
        'state': state(snooze),
    }) for snooze in page.object_list]
    return L.page_props(
        request, label=label, columns=columns, rows=rows,
        how=[L.how(_('The alarm is still raised, kept and cleared. Nobody is notified of it, and it goes to nobody else, until the snooze '
                     'ends.'), _('What a snooze does'), figures=False),
             L.how(_('On the page of an open alarm.'), _('Where to snooze'), figures=False)],
        empty=_('No alarm has been snoozed.'), page=page)
