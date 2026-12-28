from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from .. import scope


def offer_manager(form, editor):
    """The Manager field of a department's form, a production department's (farm.forms) as an office department's: anyone who
    can sign in, and the person already chosen after their account is deactivated. For an `editor` who names no manager
    (hr.scope.names_managers) it shows who it is and why it is not theirs to change; so does, once the department is there,
    what an office department stands under, whose manager reaches its people too. A disabled field keeps what is stored,
    whatever is sent, so the rest of the department is still theirs to make and to edit."""
    fields, department = form.fields, form.instance
    fields['manager'].queryset = get_user_model().objects.filter(
        Q(is_active=True) | Q(pk=department.manager_id)).order_by('username')
    fields['manager'].empty_label = _('No manager')
    if scope.names_managers(editor):
        return
    for name in scope.DECIDE_REACH:
        if name in fields and (name == 'manager' or not department._state.adding):
            fields[name].disabled = True
            fields[name].help_text = _('Decides whose people a person sees: chosen by those whose role has Everyone on '
                                       'Employees.')
