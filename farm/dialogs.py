"""The farm's dialogs in the new look (core/dialogs.py: the one mechanism, its builders registered here): a stock operation
(a mortality, a weighing, a transfer, a grading, a cull, a harvest), a new batch and an opening balance, a batch's details,
a feeding, a treatment, its last day, a sea-lice count and the voids of a stock operation, a feeding, a treatment, a count
and a health event, opened as a page and drawn by the record-form island from the same form, view, address and context
as the classic dialog.

What a dialog says before its fields is rendered by the very partial its classic template includes
(farm/_operation_context.html, _feeding_intro.html, a void's entry …) and read as the island's blocks, so its words have
one source. A handling check's warnings, and the box to go on past them, are the form's (`form.handling`,
farm.handling.check), never worked out here. A weighing's estimate (farm/_operation_lines.html) is drawn again as its
fields change: the island posts the form as a draft (the fields' data-refresh, TabbedForm.refresh_on) and the view draws
the page again with the estimate for what was entered, saving nothing."""
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from core import dialogs, formpanels
from core.crud import Fieldset
from core.dialogs import register, said, voiding

from . import words
from .forms.stock import MEDICINE_FIELDS
from .models.health import MedicineSource


def _handling(form):
    """A handling check's blocks (farm/_handling_panel.html: Before handling, its notes, its warnings, why a second person
    must approve) and the fields the classic panel leaves out: its box, unless there are warnings a tick may go past."""
    if 'handling_ack' not in form.fields:
        return [], []
    handling = getattr(form, 'handling', None)
    if handling is None:                                # a sample whose fish were not sedated asks nothing
        return [], ['handling_ack']
    title = formpanels.said(words.BEFORE_HANDLING)
    blocks = [formpanels.help_text(f'{title}: {note}') for note in handling.notes]
    if not blocks and not handling.warnings:
        blocks.append(formpanels.help_text(title))
    if not handling.warnings:
        return blocks, ['handling_ack']
    # a warning's message is a method of the check (the classic template calls it)
    blocks.append(formpanels.notices(title, [warning.message() if callable(warning.message) else warning.message
                                             for warning in handling.warnings]))
    if handling.second_person:
        blocks.append(formpanels.notice(handling.second_person, 'warning'))
        return blocks, ['handling_ack']
    return blocks, []


def _dialog(request, context, intro, *, fieldsets=None, grid=None, submit=None):
    """A farm dialog's props: core.dialogs.props with the handling check's blocks after the dialog's own, and the save that
    goes on to the next unit (farm/onward.py) where the view offers one."""
    handling, hidden = _handling(context['form'])
    return dialogs.props(request, context, [*intro, *handling], fieldsets=fieldsets, grid=grid, leave_out=hidden,
                         last=['handling_ack'], submit=submit, again=context.get('onward'))


@register('farm/stock_operation.html')
def operation(request, context):
    """A stock operation on one unit (farm/stock_operation.html: a mortality, a weighing, a cull, a harvest, a transfer, a
    grading), its rows (the units a transfer's or a grading's fish go into) posted with it. The classic dialog stays where
    the island cannot draw it all: no fish to record (its notice and Close)."""
    form, rows = context.get('form'), context.get('rows')
    if not form:
        return None
    grid = dialogs.rows_grid(rows, legend=form.rows_label, add=words.ADD_UNIT) if rows is not None else None
    intro = [*said(request, 'farm/_operation_context.html', context), *said(request, 'farm/_operation_lines.html', context)]
    return _dialog(request, context, intro, grid=grid)


@register('farm/stock_input.html')
def stock_input(request, context):
    """A new batch (farm.stock.views.stock_input) or an opening balance (farm.stock.opening): who the fish are, how many
    arrive at what weight, and the units they go into, whose fish add up to the fish arriving (what the classic dialog
    says before its fields, farm/_stock_input_intro.html, and of its units, _stock_input_units.html, in that order)."""
    rows, asked = context['rows'], list(context['form'].fields)
    intro = [*said(request, 'farm/_stock_input_intro.html', context), *said(request, 'farm/_stock_input_units.html', context)]
    question, *answers = MEDICINE_FIELDS
    return dialogs.props(request, context, intro,
                         # what goes with a "Yes" stands folded right under the question, open once it is filled in or asked for
                         fieldsets=[Fieldset('', asked[:asked.index(question) + 1]),
                                    Fieldset(_('The medicine given before, with “Yes”'), answers, rare=True)],
                         submit=context.get('submit_label') or _('Stock the batch'),
                         grid=dialogs.rows_grid(rows, legend=words.UNITS, add=words.ADD_UNIT))


@register('farm/stock_batch.html')
def batch_details(request, context):
    """What a batch says of itself (farm/_batch_intro.html: what the stocking fixed); no form to draw for who may only read
    it: the classic dialog."""
    if context['form'] is None:
        return None
    return dialogs.props(request, context, said(request, 'farm/_batch_intro.html', context), submit=_('Save'))


@register('farm/feeding_form.html')
def feeding(request, context):
    """Record feeding (farm/feeding_form.html): the unit and its fish, the split, a fast, the next meal filled in."""
    intro = [*said(request, 'farm/_operation_context.html', context), *said(request, 'farm/_operation_lines.html', context),
             *said(request, 'farm/_feeding_intro.html', context)]
    return _dialog(request, context, intro)


@register('farm/treatment_form.html')
def treatment(request, context):
    """Record treatment (farm/treatment_form.html): its fields in the classic groups, the handling check last."""
    return _dialog(request, context, said(request, 'farm/_treatment_intro.html', context), fieldsets=[
        Fieldset('', ['units']),
        Fieldset(words.WHAT_WAS_GIVEN, ['method', 'medicine', 'reason', 'start_date', 'end_date', 'bath_minutes']),
        Fieldset(words.DOSE_AND_AMOUNT, ['dose_value', 'dose_unit', 'amount_value', 'amount_unit']),
        Fieldset(words.WHERE_THE_MEDICINE_CAME_FROM, ['medicine_source']),
        Fieldset(MedicineSource.OUTSIDE.label, ['outside_supplier', 'outside_lots', 'outside_reference'], rare=True),
        Fieldset(words.PRESCRIPTION, ['prescribed_by', 'prescription_ref', 'withdrawal_degree_days', 'withdrawal_days', 'vet', 'health_event']),
        Fieldset('', ['partial_reason', 'notes'])])


@register('farm/treatment_last_day.html')
def last_day(request, context):
    """Change the last day; its button says so when the dialog asks whether the course was given as planned."""
    return _dialog(request, context, said(request, 'farm/_last_day_intro.html', context), submit=context.get('submit'))


@register('farm/treatment_paperwork.html')
def paperwork(request, context):
    """Complete the paperwork (farm/treatment_paperwork.html): the treatment, then only its missing details."""
    return _dialog(request, context, said(request, 'farm/_paperwork_intro.html', context))


@register('farm/water_record.html')
def water_sample(request, context):
    """Record water sample: where and when, then what was measured in its groups (WaterSampleForm.fieldsets)."""
    return _dialog(request, context, said(request, 'farm/_water_record_intro.html', context),
                   fieldsets=context['form'].fieldsets(), submit=_('Record sample'))


@register('farm/treatment_effect.html')
def treatment_effect(request, context):
    return _dialog(request, context, said(request, 'farm/_treatment_effect_intro.html', context), submit=_('Save'))


@register('farm/treatment_copy.html')
def treatment_copy(request, context):
    """The copies of a prescription (farm/treatment_copy.html): those kept, each opened by its name, and another added."""
    kept = [formpanels.link(reverse('farm:prescription_file', args=[copy.pk]), copy.file_name, 'file-text') for copy in context['copies']]
    return _dialog(request, context, [*said(request, 'farm/_treatment_copy_intro.html', context), *kept], submit=_('Save'))


@register('farm/withdrawal_case.html')
def withdrawal_case(request, context):
    """What was done about a harvest found inside a withdrawal (farm/withdrawal_case.html): the case, then who was told and when."""
    return _dialog(request, context, said(request, 'farm/_withdrawal_case_intro.html', context), submit=_('Save'), fieldsets=[
        Fieldset(words.WHO_WAS_TOLD, ['receiver_told', 'receiver_told_at', 'vet_told', 'vet_told_at', 'authority_told',
                                      'authority_told_at', 'not_told']),
        Fieldset(words.THE_FISH, ['outcome', 'note'])])


@register('farm/lice_form.html')
def lice(request, context):
    return _dialog(request, context, said(request, 'farm/_lice_intro.html', context))


# The voids: what is voided (the classic dialog's own entry), the reason, Void as the danger button.
register('farm/stock_void.html')(voiding('farm/_stock_void_entry.html'))
register('farm/feeding_void.html')(voiding('farm/_feeding_void_entry.html'))
register('farm/lice_void.html')(voiding('farm/_lice_void_entry.html'))
register('farm/health_event_void.html')(voiding('farm/_event_void_entry.html'))

register('farm/temperature_day_again.html')(voiding('farm/_temperature_day_entry.html', submit=words.WORK_OUT_AGAIN))
register('farm/floor_lift.html')(voiding('farm/_floor_entry.html', submit=words.LIFT_THE_FLOOR))


def _void_or_correct(partial):
    """The void of a record that can be corrected in one save instead (`again_url`, for whoever may record one)."""
    def build(request, context):
        correct = formpanels.link(context['again_url'], words.CORRECT, 'pencil') if context.get('again_url') else None
        return dialogs.props(request, context, [*said(request, partial, context), correct], submit=words.VOID, danger=True)
    return build


register('farm/treatment_void.html')(_void_or_correct('farm/_treatment_void_entry.html'))
register('farm/water_void.html')(_void_or_correct('farm/_water_void_entry.html'))
