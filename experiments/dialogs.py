"""Experiments' dialogs in the new look (core/dialogs.py): Start, Copy, End, and a tank of a running experiment released or
replaced, each opened as a page and drawn by the record-form island from the same form, view and address as the classic
dialog, with what the classic dialog says before its fields read from the very partial it includes
(experiments/_start_intro.html, _copy_intro.html, _end_intro.html, _amend_intro.html). Start draws the design's findings as the edit page
does (`findings_blocks`): the errors, which block starting (Start switched off, as in the classic dialog; the service
refuses a start while there are any), and the warnings with the box that goes on past them, asked only when there are
warnings. An experiment no longer a draft (to start) or not running (to end), or a
template, keeps the classic page: it says so, with nothing to send."""
from django.utils.translation import gettext_lazy as _

from core import formpanels
from core.dialogs import props, register, said

from . import words


def findings_blocks(findings):
    """What is wrong with a design (experiments.design.Assessment), as the edit page's Design tab and the Start dialog draw
    it: the errors to fix before it can start, the warnings to read before it starts; [] without an assessment."""
    if not findings:
        return []
    return [block for block in (
        formpanels.notices(words.TO_FIX_BEFORE_IT_CAN_START, [each.text for each in findings.errors], 'critical'),
        formpanels.notices(words.TO_READ_BEFORE_IT_STARTS, [each.text for each in findings.warnings])) if block]


@register('experiments/experiment_start.html')
def start(request, context):
    experiment, form, findings = context['object'], context['form'], context.get('findings')
    if experiment.status != 'draft' or experiment.is_template:
        return None
    asks = bool(findings and findings.warnings)
    blocks = [*said(request, 'experiments/_start_intro.html', context), *findings_blocks(findings)]
    if not asks:      # the box's refusal said as the classic dialog says it without the box
        blocks += [formpanels.notice(error, 'warning') for error in form.errors.get('start_ack', ())]
    return props(request, context, blocks, submit=_('Start'), leave_out=() if asks else ['start_ack'],
                 submit_disabled=bool(findings and findings.errors))


@register('experiments/experiment_copy.html')
def copy(request, context):
    return props(request, context, said(request, 'experiments/_copy_intro.html', context), submit=_('Copy'))


@register('experiments/experiment_end.html')
def end(request, context):
    if context['object'].status != 'running':
        return None
    return props(request, context, said(request, 'experiments/_end_intro.html', context), submit=context['heading_text'])


@register('experiments/experiment_amend.html')
def amend(request, context):
    return props(request, context, said(request, 'experiments/_amend_intro.html', context), submit=context['heading_text'])
