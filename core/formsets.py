"""The one way a list of rows is made (Django's formsets): a request never decides how many rows the server builds.

Django builds as many rows as the form that was sent says, up to a thousand over the list's own limit, and every row reads
its choices, is checked and is drawn again under the refusal. So each list names its limit (`max_num`) here and its ceiling
follows from it: the limit and SPARE rows more. Between the two a list is refused with every row still shown as typed;
above the ceiling only the first rows are built, and it is refused as well (Django's own rule for `absolute_max`).

SPARE is for the rows a person adds and takes out again before saving: they are sent too, marked for removal, and are not
counted against the limit. core/tests_formsets.py holds every list of the project to these two functions."""
from django import forms
from django.forms.formsets import INITIAL_FORM_COUNT, TOTAL_FORM_COUNT
from django.utils.functional import cached_property
from django.utils.translation import ngettext_lazy

SPARE = 50


class RowsSaid(forms.BaseFormSet):
    """What a list says over its limit, unless it has its own words (`default_error_messages`), and a count below zero refused
    as a missing one is: read as "no rows", it would save an empty list in the place of the stored one."""

    default_error_messages = {
        'too_many_forms': ngettext_lazy('This list has at most %(num)d row.', 'This list has at most %(num)d rows.', 'num'),
    }

    @cached_property
    def management_form(self):
        form = super().management_form
        if self.is_bound:
            for name in (TOTAL_FORM_COUNT, INITIAL_FORM_COUNT):
                if form.cleaned_data[name] < 0:
                    form.add_error(name, self.error_messages['missing_management_form'] % {'field_names': form.add_prefix(name)})
                    form.cleaned_data[name] = 0
        return form


def _limited(max_num, formset, options):
    if 'absolute_max' in options:
        raise TypeError('The ceiling follows from max_num (core.formsets.SPARE): give max_num only.')
    if formset is forms.BaseFormSet:
        said = RowsSaid
    else:                                                       # after it, so that its own words come before these
        said = type(formset.__name__, (formset, RowsSaid), {'__module__': formset.__module__, '__doc__': formset.__doc__})
    return {'extra': 0, 'validate_max': True, **options, 'formset': said, 'max_num': max_num, 'absolute_max': max_num + SPARE}


def formset_factory(form, *, max_num, formset=forms.BaseFormSet, **options):
    """Django's `formset_factory` with a limit that must be given, held (`validate_max`) and bounds what is built."""
    return forms.formset_factory(form, **_limited(max_num, formset, options))


def inlineformset_factory(parent_model, model, *, max_num, formset=forms.BaseInlineFormSet, **options):
    """Django's `inlineformset_factory`, the same way."""
    return forms.inlineformset_factory(parent_model, model, **_limited(max_num, formset, options))
