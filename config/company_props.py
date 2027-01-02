"""Company › Overview in words, from config.company.overview: the props of the new look's island (frontend/islands/company.tsx)
and what the classic page draws (templates/_company_overview.html).

Every word and figure is finished here, in the request's language; the two looks only draw them. What the old page and the
area pages already say keeps their own msgids (the upcoming reports, the board's tiles, the activity log's sentences), so
a page says the same thing in both looks (core.pagesays holds the new page to the old one)."""
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext as _, ngettext, pgettext

from core import listprops as L, ui
from core.dates import company_zone
from core.formprops import by, when
from core.navigation import name_of
from core.text import capfirst
from farm.templatetags.stock import fish as whole, kilos, number, tonnes
from farm.words import ESTIMATED_SINCE

from .company import overview


def count_of(said, number):
    """An ngettext sentence (called with its literals, so makemessages finds them) with its number put in."""
    return said % {'count': number}


def upcoming_props(upcoming):
    """reports/_upcoming.html in words."""
    from reports.kinds import ReportKind
    if upcoming is None:
        return None
    items = []
    for line in upcoming['duties']:
        overdue = line.status == 'overdue'
        items.append({'key': f'duty-{line.duty.code}-{line.site.pk}-{line.year}', 'status': 'critical' if overdue else None,
                      'text': f'{line.duty.title} · {line.site.name} · {line.year}',
                      'sub': [formats.date_format(line.deadline, 'DATE_FORMAT'), *([_('Overdue')] if overdue else [])],
                      'link': {'href': upcoming['duties_url'], 'label': _('Outside this system')}})
    for index, row in enumerate(upcoming['rows']):
        parts = [str(ReportKind(row.kind).label), str(row.place), *([str(row.period.label())] if row.period else [])]
        sub = [formats.date_format(row.deadline, 'DATE_FORMAT') if row.deadline else _('at once'),
               *([_('Overdue')] if row.overdue else [])]
        items.append({'key': f'row-{index}', 'status': 'critical' if row.overdue else None, 'text': ' · '.join(parts),
                      'sub': sub, 'link': None})
    if upcoming['rows']:
        label = (_('and %(count)s more: all reports') % {'count': upcoming['more']}) if upcoming['more'] else _('All reports')
        empty = None
    else:
        label = _('All reports')
        empty = None if upcoming['not_set_up'] else _('No report is due.')
    sites = len(upcoming['not_set_up'])
    return {
        'title': _('Upcoming reports'), 'items': items, 'empty': empty,
        'badge': count_of(ngettext('%(count)s overdue', '%(count)s overdue', upcoming['overdue']), upcoming['overdue']) if upcoming['overdue'] else None,
        'link': {'href': upcoming['url'], 'label': label},
        'notSetUp': count_of(ngettext(
            '%(count)s site with fish is not set up for reports: what it owes is not known.',
            '%(count)s sites with fish are not set up for reports: what they owe is not known.', sites), sites) if sites else None,
    }


def _water_chip(water, now):
    """A site's water in a chip, as the design words it: its worst value as the Water page judges it ("CO₂ (mg/L) 15.6"),
    with "No recent data" when that value is old, a critical one first; then a unit with fish whose oxygen has no fresh
    value ("O₂ (mg/L): no recent data", critical: owner decision of 2026-11-23, PointWater.silent_oxygen, for every
    viewer); then a warning value; else "No recent data · <age>" for a point whose values grew old; else "Not measured",
    "Not all judged" (a point has a value that is not judged) or OK, which says so where the limits of grown fish judge eggs or
    alevins (read.PointWater.said). The count of critical and warning points stays the
    tiles' and the Water page's."""
    from django.utils.timesince import timesince

    from farm.water.messages import no_fresh_oxygen_short
    from farm.water.read import said_value
    if water is None:
        return None
    worst = water['worst']
    if worst is not None and (worst[1] == 'critical' or not water.get('silent')):
        reading, judged, old = worst
        text = f'{reading.parameter.short} {said_value(reading)}'
        return {'kind': 'critical' if judged == 'critical' else 'warning',
                'text': f"{text} · {_('No recent data')}" if old else text}
    if water.get('silent'):
        return {'kind': 'critical', 'text': str(no_fresh_oxygen_short())}
    if water['stale_since'] is not None:
        return {'kind': 'stale', 'text': f"{_('No recent data')} · {timesince(water['stale_since'], now, depth=1)}"}
    if not water['measured']:
        return {'kind': 'nodata', 'text': _('Not measured')}
    if water.get('partly'):
        return {'kind': 'neutral', 'text': _('Not all judged')}
    if water.get('borrowed'):
        return {'kind': 'neutral', 'text': _('OK, by the limits of grown fish')}
    return {'kind': 'ok', 'text': _('OK')}


def _sites_said(status, count):
    """How many sites have a status, as one counted sentence: a language bends the status's word to the number ("1 aktiv",
    "2 aktive")."""
    return count_of({
        'active': ngettext('%(count)s active', '%(count)s active', count),
        'maintenance': ngettext('%(count)s under maintenance', '%(count)s under maintenance', count),
        'inactive': ngettext('%(count)s inactive', '%(count)s inactive', count),
        'closed': ngettext('%(count)s closed', '%(count)s closed', count),
    }[status], count)


def _urgent(asks):
    """A tile, before every other, for each thing that is urgent on a site (config.attention.Ask; those of one head together):
    how many, and the first of them in words."""
    heads = {}
    for ask in asks:
        heads.setdefault(ask.head, []).append(ask)
    return [{'key': f'urgent-{at}', 'label': rows[0].chip, 'figure': whole(rows[0].count), 'href': rows[0].page,
             'status': rows[0].status, 'statusLabel': _('Critical') if rows[0].status == 'critical' else _('Warning'),
             'sub': f'{rows[0].title}: {rows[0].said}' if rows[0].said else rows[0].title,
             'sub2': ', '.join(row.title for row in rows[1:]) or None}
            for at, rows in enumerate(heads.values())]


def _tiles(user, found, now):
    tiles = []
    tiles += _urgent(found['urgent'])
    sites, alarms, people, reports, messages = (found[key] for key in ('sites', 'alarms', 'people', 'reports', 'messages'))
    if sites is not None:
        tiles.append({'key': 'sites', 'label': _('Sites'), 'figure': whole(sites['count']), 'href': reverse('farm:site_list'),
                      'sub': ' · '.join(_sites_said(value, count) for value, count in sites['by_status']) or None})
        stocked = [row for row in sites['rows'] if row['biomass_kg'] is not None]
        if stocked:
            units = sum(row['units_stocked'] for row in stocked)
            tiles.append({'key': 'biomass', 'label': _('Biomass'),
                          'figure': tonnes(sum(row['biomass_kg'] for row in stocked)),
                          'sub': ' · '.join([
                              count_of(ngettext('%(count)s unit stocked', '%(count)s units stocked', units), units),
                              *([_('estimated')] if any(row['estimated'] for row in stocked) else [])]),
                          'href': reverse('farm:production_units')})
    if alarms is not None:
        # alarms.read.attention, the one reader: the figure counts open alarms, by severity under it; its units (their water
        # as the alarm engine judges it now) are said on the plate Open alarms, never mixed with the Water chips' points
        found = alarms['attention']
        tiles.append({'key': 'alarms', 'label': _('Open alarms'), 'figure': whole(found.alarms),
                      'href': reverse('alarms:alarm_list'), 'status': found.status or None,
                      'statusLabel': {'critical': _('Critical'), 'warning': _('Warning')}.get(found.status),
                      'sub': ' · '.join(_alarm_counts(found)) or None})
    if people is not None:
        tiles.append({'key': 'on_site', 'label': _('On site now'), 'figure': whole(people['on_site']),
                      'href': ui.url_open(user, *ui.TODAY) or None, 'sub': ' · '.join(f'{name} {count}' for name, count in people['board'].split_sites)
                      or _('Everyone clocked in, all teams')})
    if reports is not None:
        late = len(reports['late']) + len(reports['late_duties'])
        tiles.append({'key': 'reports', 'label': _('Reports due'), 'figure': whole(reports['count']),
                      'href': reports['url'], 'status': 'warning' if late else None,
                      'statusLabel': _('Warning') if late else None,
                      'sub': count_of(ngettext('%(count)s overdue', '%(count)s overdue', late), late) if late else None})
    if messages is not None:
        tiles.append({'key': 'messages', 'label': _('Unread messages'), 'figure': whole(messages['unread']),
                      'href': reverse('messaging:inbox'),
                      'sub': count_of(ngettext('in %(count)s conversation', 'in %(count)s conversations', messages['conversations']), messages['conversations'])
                      if messages['unread'] else None})
    return tiles


def _read_from(tiles, now, estimated):
    """Where each figure of `tiles` comes from and when it was read, behind "How it is worked out" at the plate's foot: the
    page it is read from, by the menu's own name, and the moment, on the company's clock."""
    time = formats.time_format(timezone.localtime(now, company_zone()), 'TIME_FORMAT')
    sources = {'sites': str(_('Sites')), 'biomass': _('Stock records at %(clock)s') % {'clock': time}, 'alarms': f"{_('Alarms')} · {time}",
               'on_site': ' · '.join(filter(None, [name_of(next((tile['href'] for tile in tiles if tile['key'] == 'on_site'), None)), time])), 'reports': f"{_('Regulatory reports')} · {time}",
               'messages': f"{_('Messages')} · {time}"}
    for tile in tiles:                                     # what is urgent (_urgent): the page its row leads to
        sources.setdefault(tile['key'], ' · '.join(filter(None, [name_of(tile['href']), time])))
    return L.explained([], [
        L.how(capfirst(str(ESTIMATED_SINCE)), _('Biomass')) if estimated else None,
        L.how(_('Everyone clocked in, all teams'), _('On site now')) if any(tile['key'] == 'on_site' for tile in tiles) else None,
        L.how('', _('Where the figures come from'), items=[f"{tile['label']}: {sources[tile['key']]}" for tile in tiles])])


def _alarm_counts(found):
    """The open alarms by severity: "1 critical · 2 warnings"."""
    warnings = found.alarms - found.alarms_critical
    return [*([count_of(ngettext('%(count)s critical', '%(count)s critical', found.alarms_critical), found.alarms_critical)]
              if found.alarms_critical else []),
            *([count_of(ngettext('%(count)s warning', '%(count)s warnings', warnings), warnings)] if warnings else [])]


def units_said(found):
    """The units' line of an Attention: the one wording (core.ui.attention_said) without the alarms, whose count is the
    figure it stands under."""
    from core.ui import attention_said
    return attention_said(found, alarms=False)


def farm_wide_said(found):
    """A site's open alarms hold the farm-wide ones (they are about every site): how many of its figure they are."""
    return [ngettext('%(count)s of them for the whole farm', '%(count)s of them for the whole farm', found.farm_wide)
            % {'count': found.farm_wide}] if found.farm_wide else []


def _site_water(row, now):
    """A site's water in one judgement: the points' chip (_water_chip) unless it would say OK while the site's stocked units
    are flagged on the cards' ladder (alarms.read.attention: critical, cannot be read, warning, no recent data, no limit);
    then the units' line in the worst status, so the row never says "OK" beside a critical unit."""
    chip, found = _water_chip(row['water'], now), row['attention']
    flagged = units_said(found) if found is not None else []
    if flagged and (chip is None or chip['kind'] in ('ok', 'neutral')):
        return {'kind': 'critical' if found.critical or found.unreadable else 'warning', 'text': ' · '.join(flagged)}
    return chip


def _sites(user, sites, now):
    return {
        'title': _('Sites'), 'link': {'href': reverse('farm:site_list'), 'label': _('Sites')},
        'columns': {'site': _('Site'), 'units': _('Units stocked'), 'biomass': _('Biomass'),
                    'water': _('Water'), 'alarms': _('Open alarms'), 'onSite': _('On site now')},
        'rows': [{
            'key': str(row['site'].pk), 'name': row['site'].name,
            'sub': f"{row['site'].code} · {row['site'].get_type_display()}",
            'href': reverse('farm:site_edit', args=[row['site'].pk]) if user.has_perm('farm.change_site') else None,
            'status': 'critical' if (row['water'] or {}).get('critical') or getattr(row['attention'], 'status', '') == 'critical'
                      else 'warning' if (row['water'] or {}).get('warning') or getattr(row['attention'], 'status', '')
                      else None,
            'units': None if row['units_stocked'] is None else whole(row['units_stocked']),
            'biomass': None if row['biomass_kg'] is None else tonnes(row['biomass_kg']),
            'water': _site_water(row, now),
            'alarms': None if row['attention'] is None else {
                'figure': whole(row['attention'].alarms),
                # why the row's edge is critical or warning: the farm-wide alarms it holds and its units' line
                'sub': ' · '.join([*farm_wide_said(row['attention']), *units_said(row['attention'])]) or None},
            'onSite': None if row['on_site'] is None else whole(row['on_site']),
        } for row in sites['rows']],
        'none': '–',
        'empty': _('No sites yet') if not sites['rows'] else None}


def _alarms(alarms):
    return {
        'title': _('Open alarms'), 'link': {'href': reverse('alarms:alarm_list'), 'label': _('Alarms')},
        'columns': {'severity': _('Severity'), 'what': _('What')},
        'rows': [{'key': str(alarm.pk), 'severity': str(alarm.get_severity_display()),
                  'kind': 'critical' if alarm.severity == 'critical' else 'warning', 'what': alarm.said,
                  'href': reverse('alarms:alarm_detail', args=[alarm.pk]),
                  'where': ' · '.join(filter(None, [str(alarm.point) if alarm.point_id else '',
                                                    alarm.site.name if alarm.site_id else '', when(alarm.opened_at)]))}
                 for alarm in alarms['rows']],
        'more': (_('and %(count)s more: all alarms') % {'count': alarms['more']}) if alarms['more'] else None,
        # "No alarm is open." only when nothing needs a look (Attention.quiet, the strip's rule); with no alarm row but a
        # unit flagged, the plate says the units' line instead of an empty state
        # (and only when it lists no alarm either: the reading may be a few seconds old, the list is live)
        'empty': _('No alarm is open.') if alarms['attention'].quiet and not alarms['rows'] else None,
        'units': {'tone': 'critical' if alarms['attention'].critical or alarms['attention'].unreadable else 'warning',
                  'text': ' · '.join(units_said(alarms['attention']))} if units_said(alarms['attention']) else None}


def _people(people):
    board = people['board']
    words = {'upcoming': _('Upcoming'), 'here': _('Here now'), 'not_in': _('Not in yet'), 'absent': _('Absent'),
             'on_leave': _('On leave'), 'forgotten': _('Clock-out forgotten'), 'done': pgettext('attendance', 'Done')}
    tiles = [{'key': 'planned', 'label': _('Planned today'), 'figure': whole(board.planned)}]
    for tile in board.tiles:
        if tile.key == 'forgotten' and not tile.count:
            continue
        warn = tile.key in ('absent', 'forgotten') and tile.count
        tiles.append({'key': tile.key, 'label': words.get(tile.key, words['done']), 'figure': whole(tile.count),
                      'status': 'warning' if warn else None, 'statusLabel': _('Warning') if warn else None,
                      'sub': ngettext('%(late)s late', '%(late)s late', board.late) % {'late': board.late}
                      if tile.key == 'here' and board.late else None})
    if people['to_decide'] is not None:
        tiles.append({'key': 'to_decide', 'label': _('Leave to decide'), 'figure': whole(people['to_decide']),
                      'href': reverse('hr:leaverequest_list')})
    return {'title': _('Office people today'), 'link': {'href': reverse('hr:today'), 'label': name_of(reverse('hr:today'))},
            'tiles': tiles}


def _feed(feed):
    from inventory.templatetags.inventory import cover_base
    rows = []
    for row in feed['rows']:
        short = [_('%(location)s, below the reorder level of %(level)s') % {'location': location.code, 'level': kilos(level)}
                 for location, item, _quantity, level in feed['low']
                 if location.site_id == row.site.pk and item.pk == row.item.pk]
        rows.append({'key': f'{row.site.pk}-{row.item.pk}', 'item': str(row.item), 'site': row.site.name,
                     'onHand': kilos(row.on_hand),
                     'cover': number(row.cover_days, 1) if row.cover_days is not None else None,
                     'status': 'warning' if short else None,
                     'note': ' · '.join(text for text in (cover_base(row), *short) if text) or None})
    return {'title': _('Feed on hand'), 'link': {'href': reverse('inventory:storage'), 'label': _('Storage')},
            'columns': {'item': _('Site · item'), 'onHand': _('On hand'), 'cover': _('Days of cover')},
            'rows': rows, 'none': '–', 'empty': _('Nothing on hand') if not rows else None}


def _messages(messages):
    def last_text(row):
        if row.last is None:
            return ''
        return _('Message deleted') if row.last.is_deleted else row.last.body
    return {'title': _('Unread messages'), 'link': {'href': reverse('messaging:inbox'), 'label': _('Messages')},
            'rows': [{'key': str(row.conversation.pk), 'title': str(row.title),
                      'href': reverse('messaging:conversation', args=[row.conversation.pk]),
                      'text': last_text(row), 'when': when(row.last.created_at) if row.last is not None else ''}
                     for row in messages['rows']],
            'empty': _('No unread messages') if not messages['rows'] else None}


def _activity(entries):
    return {'title': _('Recent activity'), 'link': {'href': reverse('core:activity_log'), 'label': _('Activity log')},
            'critical': _('Critical'),
            'entries': [{'key': str(entry.pk), 'action': str(entry.get_action_display()),
                         'critical': entry.severity == 'critical',
                         'record': f'{capfirst(str(entry.shown_type()))} · {entry.shown_label()}',
                         'by': by(entry.recorder), 'when': when(entry.created_at)}
                        for entry in entries],
            'empty': _('Nothing to show.') if not entries else None}


def _knowledge(entries):
    return {'title': _('Latest knowledge entries'),
            'link': {'href': reverse('knowledge:knowledgeentry_list'), 'label': _('Knowledge entries')},
            'rows': [{'key': str(entry.pk), 'text': entry.statement, 'source': entry.source_label(),
                      'href': reverse('knowledge:knowledgeentry_detail', args=[entry.pk]),
                      'kind': 'ok' if entry.reviewed_by_id else 'neutral',
                      'chip': str(entry.get_status_display())} for entry in entries],
            'empty': _('No knowledge entries yet') if not entries else None}


def overview_props(user, moment=None, found=None):
    """The overview's blocks in words, for both looks (the island's props; templates/_company_overview.html): the ones the
    person may read, `found` by config.company.overview; a block the person may not read is left out (None), and who may
    read none of them is told so (`empty`)."""
    found = overview(user, moment) if found is None else found
    now = found['now']
    tiles = _tiles(user, found, now)
    blocks = {
        'today': {'title': _('Company today'),
                  'meta': _('Worked out %(when)s · %(zone)s') % {'when': when(now), 'zone': found['zone']},
                  'tiles': tiles, 'how': _read_from(tiles, now, any(row.get('estimated') for row in (found['sites'] or {}).get('rows', ())))},
        'sites': _sites(user, found['sites'], now) if found['sites'] is not None else None,
        'alarms': _alarms(found['alarms']) if found['alarms'] is not None else None,
        # the office's people, for who may open their page: a person whose HR is all in Production sees none of them, and
        # the plate said 0 planned and led to a page that refused them (COR-7); the on-site tile above counts everyone
        'people': _people(found['people']) if found['people'] is not None and ui.may_open(user, 'hr:today') else None,
        'upcoming': upcoming_props(found['reports']),
        'feed': _feed(found['feed']) if found['feed'] is not None else None,
        'messages': _messages(found['messages']) if found['messages'] is not None else None,
        'activity': _activity(found['activity']) if found['activity'] is not None else None,
        'knowledge': _knowledge(found['knowledge']) if found['knowledge'] is not None else None,
    }
    nothing = not blocks['today']['tiles'] and not any(block for name, block in blocks.items() if name != 'today')
    return {**blocks, 'empty': {'title': _('Your role opens none of the company’s figures yet.'),
                                'text': _('The pages your role opens are in the menu.')} if nothing else None}
