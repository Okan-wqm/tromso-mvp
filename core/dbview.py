"""The pages of Administration › Database: the tables (core.database) and one table's data and
structure (core.dbgrid). Strictly read-only: only GET (and HEAD) is accepted, and nothing here writes but the read
log's row of an export (core.AccessEvent, with the reason typed for it)."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from . import database, listprops as L, sealing, ui
from .crud import render_page
from .csvfile import csv_lines
from .models import AccessEvent
from .dbgrid import DELETED_MODES, EXPORT_LIMIT, Grid
from .text import alphabetical


def platform_admin_only(view):
    return permission_required(database.PERMISSION, raise_exception=True)(require_safe(view))


def shown_table(name):
    table = database.find(name)
    if table is None:
        raise Http404('No such table.')
    return table


@platform_admin_only
def overview(request):
    # by the name shown first, in the reader's own alphabet
    sections = [{'label': label, 'tables': [{'table': table, **table.counts(quick=True)}
                                            for table in sorted(tables, key=lambda table: alphabetical(table.label))]}
                for label, tables in database.sections() if tables]
    if ui.is_next(request):
        # the shared list page, a plate per section (core/database/overview.html's words)
        return render_page(request, 'crud/list_next.html', {'title': _('Database'), 'group': _('Administration'),
                                                            'props': overview_props(request, sections)})
    return render(request, 'core/database/overview.html', {'sections': sections})


def overview_props(request, sections):
    """The tables in the new look (island `list-page`): a plate per section of the application, each table's name (its
    page) over the database's own for it, what it holds, its rows (an estimate said so) and its deleted rows, as the
    classic page says them."""
    def rows(entry):
        if not entry['estimated']:
            return L.cell(f"> {entry['rows']}" if entry.get('more') else entry['rows'])
        return L.cell(f"≈ {entry['rows']}", sub=[_('An estimate from the database’s statistics')])

    def deleted(entry):
        if entry['deleted']:
            return L.cell(chip=L.chip('neutral', entry['deleted']))
        return L.cell('0' if entry['deleted'] == 0 else '–')

    table_rows, groups = [], []
    for at, section in enumerate(sections):
        keys = []
        for entry in section['tables']:
            table = entry['table']
            keys.append(table.name)
            table_rows.append(L.row(table.name, {
                'table': L.cell(table.label, sub=[table.name], href=reverse('core:database_table', args=[table.name]),
                                strong=True),
                'holds': L.cell(table.description, cut=True), 'rows': rows(entry), 'deleted': deleted(entry)}))
        groups.append(L.group(f'section-{at}', section['label'], keys))
    return L.page_props(
        request, label=_('Database'),
        columns=[L.column('table', _('Table')), L.column('holds', _('What it holds')),
                 L.column('rows', _('Rows'), numeric=True), L.column('deleted', _('Deleted'), numeric=True)],
        rows=table_rows, groups=groups,
        how=[L.how(_('Every table the program stores, as it is in the database. Nothing here can be changed.'), _('What stands here'),
                   figures=False),
             L.how(_('A deleted record is only marked as deleted: it is still in its table, and counted here.'), _('Deleted records'),
                   figures=False)],
        empty=_('Nothing yet'))


@platform_admin_only
def browse(request, name):
    table = shown_table(name)
    structure = table.structure()
    sealing.note_reads(sealing.work_ids(sealing.narrow(table.model._base_manager.all())), 'core:database_table')
    return render(request, 'core/database/table.html', {
        'table': table, 'counts': table.counts(), 'structure': structure,
        'grid': Grid(table, structure, request.GET),
        'deleted_modes': DELETED_MODES, 'export_limit': EXPORT_LIMIT,
    })


@platform_admin_only
def export(request, name):
    """The rows of the view as CSV, for a typed reason (owner decision C2.2), each export in the read log."""
    table = shown_table(name)
    reason = ' '.join(request.GET.get('reason', '').split())[:300]
    if not reason:
        messages.error(request, _('Say why you export it.'))
        query = urlencode([(key, value) for key, value in request.GET.items() if key != 'reason'])
        return redirect(reverse('core:database_table', args=[name]) + (f'?{query}' if query else ''))
    sealing.log_access(AccessEvent.Kind.EXPORT, 'table', table.name, route='core:database_export', reason=reason)
    sealing.note_reads(sealing.work_ids(sealing.narrow(table.model._base_manager.all())), 'core:database_export')
    response = StreamingHttpResponse(csv_lines(Grid(table, table.structure(), request.GET).export()),
                                     content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{table.name}.csv"'
    return response
