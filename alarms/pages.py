"""Company › Alarms › Alarms and Alarm snoozes in the new look (behind `?ui=next`, core.ui.is_next): drawn by the shared list
page (island `list-page`, frontend/islands/ui/ListPage.tsx) from props made here with core/listprops.py's words. Each is read
by its view in alarms/views.py exactly as for the classic page (the same rows, the same page of them, the same filter) and
worded with the classic template's msgids (templates/alarms/alarm_list.html, alarm_snoozes.html), so core.pagesays holds
each new page to its old one. The pages' safety lines (whether the alarms are checked and sent, nothing sent while no
transport is connected, the units that need a look, the worker, a flood) stay the server's, above the list and first, as
the classic page says them (templates/alarms/_list_above_next.html, _list_head_next.html)."""
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import listprops as L
from core.templatetags.dates import site_clock

DASH = '—'


def moment(value, where):
    """A moment on the clock of `where` (a site; none: the company's), dd.mm.yyyy HH:MM, as the classic page says it."""
    return formats.date_format(site_clock(value, where), 'DATETIME_FORMAT')


def severity(alarm):
    """An alarm's severity as the classic page's badge: critical in red, any other as a warning."""
    return L.chip('critical' if alarm.severity == 'critical' else 'warning', alarm.get_severity_display())


def alarm_list_props(request, page, state, label, can_acknowledge):
    """Alarms: open ones first, each with its severity, what and where, when it opened, when and why it cleared, whether anyone could be
    notified and at which level, and whether it was acknowledged; Acknowledge
    on the rows in `can_acknowledge` (alarm ids). An open alarm's row carries its severity's edge."""
    def what(alarm):
        snoozed = (_('Snoozed until %(until)s') % {'until': moment(alarm.snoozed_until, alarm.site)}
                   if alarm.snoozed_until else '')
        return L.cell(alarm.summary, href=reverse('alarms:alarm_detail', args=[alarm.pk]), strong=True,
                      sub=[alarm.get_source_display(), snoozed])

    def cleared(alarm):
        if alarm.is_cleared:
            return L.cell(moment(alarm.clearance.cleared_at, alarm.site), sub=[alarm.clearance.get_cause_display()])
        return L.cell(chip=L.chip('neutral', _('Open')))

    def notified(alarm):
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
               L.column('opened', _('Opened')), L.column('cleared', _('Cleared')), L.column('notified', _('Notified')),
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
        filters=[L.choice('state', _('Show'), state, [('open', _('Open alarms')), ('all', _('Every alarm'))])],
        empty=_('No alarm is open.') if state == 'open' else _('No alarm yet.'),
        page=page, pager_query=f'state={state}')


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
        'alarm': L.cell(snooze.alarm.summary, href=reverse('alarms:alarm_detail', args=[snooze.alarm_id]), strong=True,
                        sub=[snooze.alarm.get_severity_display()]),
        'by': L.cell(person(snooze.user)),
        'at': L.cell(moment(snooze.shelved_at, snooze.alarm.site)),
        'until': L.cell(moment(snooze.until, snooze.alarm.site)),
        'why': L.cell(snooze.reason),
        'state': state(snooze),
    }) for snooze in page.object_list]
    return L.page_props(
        request, label=label, columns=columns, rows=rows,
        notices=[L.notice('help', 'info', _('A snoozed alarm is still raised, kept and cleared; nobody is notified of it and '
                                            'it is not escalated until the snooze ends. Snooze an open alarm on its page.'))],
        empty=_('No alarm has been snoozed.'), page=page)
