"""The store's dialogs in the new look (core/dialogs.py): Receive delivery with its lines, a lot leaving a location (Issue,
Write off, Return to supplier, Transfer) and the void of an operation, each opened as a page and drawn by the record-form
island from the same form, view and address as the classic dialog (inventory/dialog.html, void.html): a delivery's lines
as the dialog's rows, "nothing is in stock" said before the fields, a void's entry read from the very partial the classic
dialog includes (inventory/_void_entry.html). Count a location keeps its classic dialog: its two lists (the book's lots,
each with what the book holds, and the lots found) wait for a branch of their own."""
from core import formpanels
from core.dialogs import props, register, rows_grid, voiding


@register('inventory/dialog.html')
def operation(request, context):
    rows = context.get('rows')
    intro = [formpanels.help_text(context['intro'])] if context.get('intro') else []      # what it is for (a taking)
    if context.get('empty'):
        intro.append(formpanels.notice(context['empty'], 'warning'))
    if context.get('again'):
        intro.append(formpanels.notice(context['again']))          # entered again in a voided one's place
    return props(request, context, intro,
                 grid=rows_grid(rows, legend=context['rows_label'], add=context['add_label']) if rows is not None else None)


register('inventory/void.html')(voiding('inventory/_void_entry.html'))
