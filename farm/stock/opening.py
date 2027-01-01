"""Company › Administration › Opening balances (F-197): the fish the farm already had when it started using the platform,
registered once by the platform owner (services.record_opening_balance) and listed for who may read them. Registering is
the stocking dialog's form and unit rows with the takeover day, the real stocking date and the source document."""
from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.urls import reverse
from django.utils.translation import gettext as _

from core import already, dialogs, navigation
from core.crud import done, render_page
from core.ui import is_next

from ..forms.stock import InputLineFormSet, OpeningBalanceForm, stockable_units
from ..models import OpeningBalance, StockMovement
from ..templatetags.stock import number
from . import again
from .services import OPENING_PERM, AlreadyRecorded
from .views import _lines, _unit_choices

READ = 'farm.view_openingbalance'


def _context(**extra):
    place = navigation.place(READ)
    return {'title': place.entry.label, 'eyebrow': place.heading, **extra}


@permission_required(READ, raise_exception=True)
def opening_balances(request):
    """Every opening balance, newest first, voided ones marked: batch, units, fish, takeover day, real stocking date, year
    class, document and who registered it."""
    rows = (OpeningBalance.all_objects.select_related('operation__created_by', 'operation__deleted_by')
            .prefetch_related(Prefetch('operation__movements', StockMovement.objects.select_related('unit', 'batch')))
            .order_by('-operation__date', '-operation__created_at'))
    context = _context(rows=rows, can_register=request.user.has_perm(OPENING_PERM))
    if is_next(request):
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': _list_props(request, context)})
    return render_page(request, 'farm/opening_balances.html', context)


def _list_props(request, context):
    """The new look's list (the shared list page, core/listprops.py) of the classic page's rows, in its words
    (farm/opening_balances.html): a voided balance stays listed, marked Voided and struck through."""
    from core import listprops as L
    from core.templatetags.dates import company_clock
    from django.utils import formats

    from ..templatetags.stock import fish

    def day(value):
        return formats.date_format(value, 'DATE_FORMAT') if value else '–'
    columns = [L.column('batch', _('Batch')), L.column('units', _('Units')), L.column('fish', _('Fish'), numeric=True),
               L.column('takeover', _('Takeover day')), L.column('stocked', _('Stocked on')),
               L.column('year', _('Year class')), L.column('document', _('Source document')),
               L.column('by', _('Registered by'))]
    rows = []
    for row in context['rows']:
        operation, lines = row.operation, list(row.operation.movements.all())
        batch = lines[0].batch if lines else None
        rows.append(L.row(row.pk, {
            'batch': L.cell(batch.code if batch else '–', strong=True,
                            chips=[L.chip('neutral', _('Voided'))] if operation.is_deleted else ()),
            'units': L.cell(', '.join(line.unit.code for line in lines)),
            'fish': L.cell(' + '.join(fish(line.count_delta) for line in lines)),
            'takeover': L.cell(day(operation.date)),
            'stocked': L.cell(day(batch.input_date if batch else None)),
            'year': L.cell(batch.year_class if batch and batch.year_class else '–'),
            'document': L.cell(row.document),
            'by': L.cell(f"{operation.created_by or '–'} · "
                         f"{formats.date_format(company_clock(operation.created_at), 'DATETIME_FORMAT')}"),
        }, voided=operation.is_deleted))
    add = (reverse('farm:opening_balance_create'), _('Register an opening balance')) if context['can_register'] else None
    return L.page_props(request, label=context['title'], columns=columns, rows=rows, add=add,
                        how=[L.how(_('The fish already on the farm when it started using the program: their real stocking date, and their '
                                     'count and weight on the takeover day.'), _('What stands here'), figures=False),
                             L.how(_('Only the owner of the program registers one, as its stocking date is older than any other record may '
                                     'be. Each is in the activity log as critical.'), _('Who registers one'), figures=False)],
                        empty=_('No opening balance is registered.'))


@permission_required(OPENING_PERM, raise_exception=True)
def opening_balance_create(request):
    """Registers an opening balance: the platform owner's right only."""
    kwargs = {'form_kwargs': _unit_choices(stockable_units()), 'prefix': 'units'}
    back = reverse('farm:opening_balances')
    page = _context(heading=_('Register an opening balance'), back_url=back,
                    intro=_('Fish the farm already had when it started using the platform: their real stocking date and '
                            'year class, and their count and average weight on the takeover day. The batch number is '
                            'given on saving.'),
                    submit_label=_('Register the opening balance'))
    replaced = page['replaced'] = again.asked(request, 'opening')
    if request.method == 'POST':
        form = OpeningBalanceForm(request.POST)
        rows = InputLineFormSet(request.POST, **kwargs)
        lines = _lines(form, rows)
        if lines is not None:
            try:
                with already.sending(form, rows):
                    operation = form.save(request.user, lines)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, rows, back=back, shown_at='farm:stock_void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                batch = operation.movements.first().batch
                messages.success(request, _('Opening balance %(batch)s registered: %(count)s fish in %(units)s.') % {
                    'batch': batch.code, 'count': number(form.cleaned_data['count']),
                    'units': ', '.join(unit.code for unit, _count in lines)})
                return done(request, back)
        return dialogs.page(request, 'farm/stock_input.html', {**page, 'form': form, 'rows': rows}, refused=True)
    form, initial = OpeningBalanceForm(), []
    if replaced is not None:
        said, initial = again.initial(replaced)
        form.initial.update(said)
    return dialogs.page(request, 'farm/stock_input.html', {**page, 'form': form,
                                                           'rows': InputLineFormSet(initial=initial, **kwargs)})
