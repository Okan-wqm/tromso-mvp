from django import forms
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from core import asking, navigation
from core.crud import CodedFormMixin, TabbedForm, tab_fields
from core.widgets import DayInput
from farm.stock.dates import site_today

from .. import leave, scope, services
from ..models import Employee, LeaveAllowance, LeaveRequest, LeaveType
from ..names import by_name

TYPE_TABS = [('details', _('Details'), ['name', 'code', 'annual_days', 'needs_approval', 'status'])]
ALLOWANCE_TABS = [('details', _('Details'), ['employee', 'leave_type', 'year', 'days', 'note'])]
REQUEST_TABS = [('request', _('Request'), ['employee', 'leave_type', 'first_day', 'last_day', 'reason'])]


class LeaveTypeForm(CodedFormMixin, TabbedForm):
    tabs = TYPE_TABS

    class Meta:
        model = LeaveType
        fields = tab_fields(TYPE_TABS)
        help_texts = {
            'annual_days': _('The days a person may take of this type in a year, counted on the working weekdays of Scheduling '
                             'settings; empty for no limit. Five weeks are 25 days counted Monday to Friday; the 25 days of the '
                             'Holidays Act count Saturdays too, which is four weeks and a day.'),
            'needs_approval': _('Off: a request of this type is granted the moment it is filed, with no decider.'),
            'status': _('Inactive: kept on the old requests, not offered for new ones.'),
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Annual leave')}),
            'code': forms.TextInput(attrs={'placeholder': _('e.g. ANNUAL'), 'data-uppercase': ''}),
            'annual_days': forms.TextInput(attrs={'inputmode': 'decimal'}),
        }
        localized_fields = ['annual_days']


class LeaveAllowanceForm(TabbedForm):
    """Extra leave days of one person, one type and one year; the three are chosen once. Only a type with a yearly
    allowance has something to add to."""

    again = ('leave_type', 'year', 'days')

    tabs = ALLOWANCE_TABS
    fixed_after_creation = ('employee', 'leave_type', 'year')

    class Meta:
        model = LeaveAllowance
        fields = tab_fields(ALLOWANCE_TABS)
        help_texts = {
            'leave_type': _('The types with a yearly allowance.'),
            'days': _('Added to the days a year of the type, for this person and year only; a negative number takes days away.'),
            'note': _('Such as: carried over from last year by the agreement of a day; the extra week from the year of 60.'),
        }
        widgets = {'days': forms.TextInput(attrs={'inputmode': 'decimal'})}
        localized_fields = ['days']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = site_today(None)
        self.fields['employee'].queryset = Employee.objects.filter(
            Q(left_on__isnull=True) | Q(left_on__gte=today) | Q(pk=self.instance.employee_id)).select_related('user').order_by(*by_name())
        self.fields['leave_type'].queryset = LeaveType.objects.filter(
            Q(status=LeaveType.Status.ACTIVE, annual_days__isnull=False) | Q(pk=self.instance.leave_type_id))
        if self.instance._state.adding:
            self.fields['year'].initial = today.year

    def clean_days(self):
        days = self.cleaned_data['days']
        if days == 0:
            raise ValidationError(_('Give the number of days, not 0.'))
        return days


class LeaveRequestForm(TabbedForm):
    """A request for leave: for oneself, or by a lead for a person of their team. It is filed pending (or granted at once
    for a type that needs no approval) and decided by someone else (hr.services.decide_leave), so the status and the decision
    are not here. The reason is the person's own words: the form shows it to them and to the holders of Everyone only
    (hr.scope.sees_reason). A request can be changed while it is pending; the person is chosen once. The form reads what
    was typed and says the days out of order on their field; what a request must keep (inside the employment, a day
    charged, the yearly allowance, pending to be changed, a reason only its person writes) is hr.services.file_leave's
    and change_leave's, the one write path the tab hands its save to."""

    tabs = REQUEST_TABS
    fixed_after_creation = ('employee',)

    class Meta:
        model = LeaveRequest
        fields = tab_fields(REQUEST_TABS)
        help_texts = {
            'first_day': _('The first day away.'),
            'last_day': _('The last day away; the days charged are counted without weekends and holidays.'),
            'reason': _('Only you and the people who see every employee can read this.'),
        }
        widgets = {
            'first_day': DayInput(),
            'last_day': DayInput(),
            'reason': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, user=None, realm=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        # a new record's person is chosen among the team in the panel's realm (an existing one keeps its person)
        chosen_in = realm if self.instance._state.adding else None
        employees = scope.team(user, realm=chosen_in) if user is not None else Employee.objects.none()
        self.fields['employee'].queryset = employees.select_related('user')
        self.fields['employee'].label_from_instance = lambda employee: employee.full_name
        own = Employee.objects.filter(user=user).first() if user is not None else None
        if self.instance._state.adding and own is not None and not self.is_bound:
            self.initial.setdefault('employee', own.pk)
        # the active types, and the request's own even when it was deactivated since: its page draws what it is (review
        # R10-1); a change of the request is still told the type is no longer active (services._check_leave)
        active = LeaveType.objects.filter(status=LeaveType.Status.ACTIVE)
        self.fields['leave_type'].queryset = LeaveType.objects.filter(
            Q(status=LeaveType.Status.ACTIVE) | Q(pk=self.instance.leave_type_id))
        # What the person named in the form has left of each kind this year, for who may read it (a lead who files for
        # someone of the team reads it on that person's page, or here once the person is chosen and the form comes back).
        whose = self.instance.employee if not self.instance._state.adding else self._named(employees) if self.is_bound else own
        left = leave.left_this_year(whose, site_today(None)) if whose is not None and scope.sees_type(user, whose) else []
        said = [f"{whose.full_name}: {'; '.join(str(item) for item in left)}."] if left else []
        if not active.exists():
            # An empty list with no word of why was a dead end (flow fault B-03): say what is missing and where it is.
            # Where: by the menu's own names (core.navigation.trail, as the correction window's refusal says its page,
            # B-07), so the sentence follows the menu; Leave types has no menu line, it is a part of Shift planning settings.
            said.append(_(
                'There is no active leave type yet, so a request cannot be filed. Leave types are added in '
                '%(where)s › %(types)s, by a person whose role may.') % {
                'where': navigation.trail('hr.view_schedulingsettings', _('Shift planning settings')),
                'types': _('Leave types')})
        if said:
            asking.remark(self, 'leave_type', ' '.join(said))
        if not self.instance._state.adding and not scope.sees_reason(user, self.instance.employee):
            del self.fields['reason']          # the person's own words: not for a lead

    def _named(self, employees):
        """The person a sent form names, among those the user may file for, or None."""
        try:
            return employees.filter(pk=self.data.get(self.add_prefix('employee')) or None).first()
        except (ValidationError, ValueError):
            return None

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('first_day') is not None and cleaned.get('last_day') is not None:
            # The days in order, on their field before the table's check answers in its place (the service again).
            try:
                services.check_days(cleaned['first_day'], cleaned['last_day'])
            except ValidationError as error:
                for field, messages in error.message_dict.items():
                    self.add_error(field, messages)
        return cleaned


class LeaveCancelForm(forms.Form):
    """What the dialog that cancels a request carries: the version of the request it shows."""

    version = forms.IntegerField(required=False, widget=forms.HiddenInput())


class LeaveDecisionForm(LeaveCancelForm):
    """The note of a leave request's approval or rejection (hr.views.approve, reject), as the classic dialog asks it
    (hr/leave_approve.html, leave_reject.html): seen by the person, not written to the log. Its length is the request's
    column's; a longer note is refused by services.decide_leave, which reads the posted note."""

    note = forms.CharField(label=_('Note'), required=False, widget=forms.Textarea(attrs={'rows': 3}),
                           max_length=LeaveRequest._meta.get_field('decision_note').max_length,
                           help_text=_('Seen by the person; it is not written to the log.'))
