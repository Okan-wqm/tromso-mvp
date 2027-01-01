"""The button "Try it on the last 7 days" of an alarm rule's form and what it answers (sensors/rehearsal.py), in the words of
both looks: the classic template reads `said` (sensors/_tryout.html), the new look's form its blocks (`blocks`).

The button asks for the form again as a draft (core.crud.DRAFT): what is typed stays, nothing is checked for a save and
nothing is written. The rule tried is the one typed, saved or not; a channel a sealed trial hides is not among the
channels the form knows, nor among those of a quantity (sensors/sealing.py), and nothing says that one is left out."""
from copy import copy
from datetime import timedelta

from django.utils import formats, timezone
from django.utils.translation import gettext as _, ngettext

from core import formpanels, listprops as L
from core.crud import DRAFT
from core.durations import span_said
from farm.water import unshown

from . import rehearsal

TRY = 'try-the-rule'                 # the button's value: no field's name
NOTHING = {'notices': (), 'table': None, 'rows': (), 'notes': ()}


def said(form):
    """What stands under the rule's fields: the button, and once it was pressed its answer: `notices`, (tone, text) each, and
    the `table` with its `rows`, None without one, and its `notes`. None for a default rule: a "No fresh value" goes by when
    readings came, which is not kept (rehearsal.playable)."""
    if form.instance.is_default:
        return None
    asked = form.draft is not None and form.draft.get(DRAFT) == TRY
    return {'title': _('What would it have done?'), 'button': _('Try it on the last 7 days'), 'name': DRAFT, 'value': TRY,
            'help': _('Plays the stored readings of the last 7 days as the alarms judge them, as if the rule as it stands '
                      'here had been made then. Nothing is saved.'),
            **NOTHING, **(_answer(form) if asked else {})}


def _answer(form):
    stored = None if form.instance._state.adding else copy(form.instance)
    typed = type(form)(form.draft, instance=copy(form.instance), user=form.user)
    if not typed.is_valid():
        wrong = [f'{typed.fields[name].label}: {" ".join(errors)}' if name in typed.fields else ' '.join(errors)
                 for name, errors in typed.errors.items()]
        return {'notices': [('warning', _('The rule cannot be tried yet. %(what)s') % {'what': ' '.join(wrong)})]}
    rule = typed.instance
    if not rehearsal.playable(rule):
        return {'notices': [('info', _(
            'A rule on “%(kind)s” cannot be tried: it goes by when readings and messages came, and that is not kept.') % {
                'kind': rule.get_kind_display()})]}
    from alarms.rules import current
    found = rehearsal.rehearse(rule, timezone.now(), current().off_delay(rule.severity), saved=stored)
    if not found.played:
        return {'notices': [('info', _('The rule covers no active channel now.'))]}
    notices = []
    if found.until - found.since < timedelta(days=rehearsal.DAYS):
        notices.append(('warning', _('Too many readings lie near the threshold to play all 7 days: only the last %(span)s '
                                     'were played.') % {'span': _span(found.until - found.since)}))
    if found.left_out:
        notices.append(('info', _('The first %(shown)s of %(all)s channels, in the order of their codes. Choose one channel '
                                  'to try another.') % {'shown': formats.localize(len(found.played)),
                                                        'all': formats.localize(len(found.played) + found.left_out)}))
    notes = [_('It says nothing of days without readings. Each reading is taken to have come when it was measured, and the '
               'channel’s settings to have been what they are now.')]
    if stored is not None:
        notes.append(_('“Did open” is how often this rule opened an alarm in these days, as it was set then.'))
    table = _table(rule, found, stored is not None)
    return {'notices': notices, 'table': table, 'notes': notes,
            # for the classic template: each row's cells in the columns' order, and whether each is a figure
            'rows': [[(row['cells'][column['key']], column['numeric']) for column in table['columns']]
                     for row in table['rows']]}


def _span(span):
    days = span // timedelta(days=1)
    return ngettext('%(days)d day', '%(days)d days', days) % {'days': days} if days else span_said(span)


def _table(rule, found, saved):
    """The columns and rows of core.listprops, a channel each."""
    columns = [L.column('channel', _('Channel')), L.column('would', _('Would have opened (times)'), numeric=True),
               *([L.column('did', _('Did open (times)'), numeric=True)] if saved else []),
               L.column('stood', _('Open in all')), L.column('last', _('Last opened')),
               L.column('days', _('Days with readings'))]
    return {'columns': columns, 'rows': [_row(rule, found, played, saved) for played in found.played]}


def _row(rule, found, played, saved):
    channel, openings = played.channel, sorted(played.openings, key=lambda each: each.opened_at)
    would = L.cell(formats.localize(len(openings)))
    stood = last = L.cell('—')
    if played.unsure:
        # what the stored values alone would say, named as that: most probes store only what moved by their deadband, and a
        # farm choosing a threshold is helped by it (core.listprops.cell draws the chip, the count under it)
        stored = [_('By the stored values: %(count)s') % {'count': formats.localize(len(openings))}] if played.days else []
        would = L.cell(chip=L.chip('warning', _('Not certain')), sub=[*stored, *_why(played)])
    elif not played.days:
        would = L.cell('—')
    elif openings:
        newest = openings[-1]
        stood = L.cell(span_said(sum(((each.closed_at or found.until) - each.opened_at for each in openings), timedelta())))
        last = L.cell(formpanels.moment(newest.opened_at, played.zone),
                      sub=[] if newest.closed_at else [_('still open')])
    return L.row(channel.pk, {
        'channel': L.cell(channel.code, strong=True, sub=[f'{channel.device.code} · {channel.get_quantity_display()}']),
        'would': would, **({'did': L.cell(formats.localize(played.opened))} if saved else {}), 'stood': stood, 'last': last,
        'days': L.cell(_days(played.days) or (_('None in these days') if played.zone else _('Not placed in these days')),
                       sub=[unshown.words()] if played.withheld else [])})


def _why(played):
    """Why what opened cannot be said (rehearsal.Played.unsure)."""
    said = {
        rehearsal.UNSTORED: _('What it read between two stored values is not kept (they lay closer than its deadband, '
                              '%(deadband)s), and it may have crossed the threshold there.') % {
            'deadband': formats.localize(played.channel.deadband)},
        rehearsal.CAME_LATE: _('Some readings came late, and when they came is not kept.')}
    return [said[why] for why in (rehearsal.UNSTORED, rehearsal.CAME_LATE) if why in played.unsure]


def _days(days):
    """Days as their runs: "26.12.2026 – 29.12.2026, 31.12.2026"."""
    runs = []
    for day in sorted(days):
        if runs and day - runs[-1][1] == timedelta(days=1):
            runs[-1][1] = day
        else:
            runs.append([day, day])
    show = lambda day: formats.date_format(day, 'DATE_FORMAT')
    return ', '.join(show(first) if first == last else f'{show(first)} – {show(last)}' for first, last in runs)


def blocks(form):
    """`said` as the record form's blocks after its fields (core/formpanels.py, Resource.next_after)."""
    found = said(form)
    if found is None:
        return []
    return [formpanels.heading(found['title']), formpanels.help_text(found['help']),
            *(formpanels.notice(text, tone) for tone, text in found['notices']),
            *([formpanels.table(found['title'], **found['table'])] if found['table'] else []),
            *(formpanels.help_text(text) for text in found['notes']),
            formpanels.button(found['button'], found['name'], found['value'])]
