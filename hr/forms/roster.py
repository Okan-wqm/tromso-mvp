from datetime import timedelta

from django import forms
from django.db.models import Q
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from core.crud import DRAFT, TabbedForm, tab_fields
from core.widgets import DayInput
from farm.stock.dates import site_today

from .. import rules, scope
from ..models import Employee, Shift, ShiftAssignment

TABS = [('details', _('Details'), ['employee', 'day', 'shift', 'note'])]


class ShiftAssignmentForm(TabbedForm):
    """One cell of the roster: a person's plan for a day. The person is chosen among the people of the user's team (so a
    forged id fails the ordinary choice check); no shift is planned off. The form reads what was typed: the plan is
    hr.services.plan_day's, the one write path of the roster with the batch plan (`plan_shifts`), which checks the day is
    the user's to plan, never their own, and runs the rules on the plan as it would be after the save: a blocking finding
    is an error on the form, a warning is told after the save. A cleared cell is a delete (logged)."""

    again = ('day', 'shift')

    tabs = TABS
    fixed_after_creation = ('employee', 'day')

    class Meta:
        model = ShiftAssignment
        fields = tab_fields(TABS)
        help_texts = {
            'shift': _('The shift the person starts on this day; none means planned off.'),
            'note': _('A remark for the person and their leads: the person reads it on their schedule. It is not shown in the log.'),
        }
        widgets = {
            'day': DayInput(),
            'note': forms.TextInput(),
        }

    def __init__(self, *args, user=None, realm=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        # a new record's person is chosen among the team in the panel's realm (an existing one keeps its person)
        chosen_in = realm if self.instance._state.adding else None
        employees = scope.team(user, realm=chosen_in) if user is not None else Employee.objects.none()
        self.fields['employee'].queryset = employees.select_related('user')
        self.fields['employee'].label_from_instance = lambda employee: employee.full_name
        # the active shifts, and the plan's own even when it was made inactive since (kept on the old plans): else its
        # page would offer none for it and a save of a note would plan the person off (review R10-1)
        self.fields['shift'].queryset = Shift.objects.filter(Q(status=Shift.Status.ACTIVE) | Q(pk=self.instance.shift_id))
        self.fields['shift'].empty_label = _('Planned off')
        self.fields['shift'].required = False


def week_said(monday):
    """A week by its first and last day, as the schedule's own heading names it."""
    return f"{date_format(monday, 'DATE_FORMAT')} – {date_format(monday + timedelta(days=6), 'DATE_FORMAT')}"


class CopyWeekForm(forms.Form):
    """The week a plan is copied to, and a tick for each person with days to copy (hr.services.week_copy, `read` for a week),
    shown before anything is saved. Not ticked: a person whose copied days break a rule that stands in the way, since the copy
    is made whole or not at all. Another week reads everything again (data-refresh), nothing saved."""

    WEEKS = 26           # half a year ahead: a rotation planned further is copied again from there
    to = forms.ChoiceField(label=_('Copy to'), widget=forms.Select(attrs={'data-refresh': DRAFT}))
    people = forms.MultipleChoiceField(
        label=_('People to copy'), widget=forms.CheckboxSelectMultiple(attrs={'class': 'choices'}),
        error_messages={'required': _('Tick at least one person.'),
                        'invalid_choice': _('One of these people has nothing to copy to this week any more. Look at the '
                                            'list again.')})

    def __init__(self, data=None, *, start, read):
        super().__init__(None if data is not None and DRAFT in data else data)
        this = rules.monday(site_today(None))
        weeks = {monday.isoformat(): monday for n in range(self.WEEKS + 1)
                 if (monday := this + timedelta(days=7 * n)) != start}
        after = (start + timedelta(days=7)).isoformat()
        asked = data.get('to') if data is not None else after
        self.monday = weeks.get(asked) or next(iter(weeks.values()))
        self.fields['to'].choices = [
            (key, f"{gettext('Week %(number)s') % {'number': monday.isocalendar()[1]}}: {week_said(monday)}")
            for key, monday in weeks.items()]
        self.rows = read(self.monday)
        self.offered = [row for row in self.rows if row.changes]
        self.fields['people'].choices = [(str(row.employee.pk), self._said(row)) for row in self.offered]
        self.initial = {'to': self.monday.isoformat(),
                        'people': [str(row.employee.pk) for row in self.offered if not row.blocks]}

    @staticmethod
    def _said(row):
        said = ngettext('%(count)d day', '%(count)d days', len(row.changes)) % {'count': len(row.changes)}
        return f'{row.employee.full_name}: {said}'

    def clean_to(self):
        return self.monday          # the choice is one of the weeks offered, and this one was read for it

    def marked(self):
        """[(row, [sentence])] of the people whose copied days break a rule, the ones it stops first."""
        return sorted(((row, [f'{date_format(item.day, "DATE_FORMAT")}: {rules.text(item)}' for item in row.findings])
                       for row in self.offered if row.findings), key=lambda each: not each[0].blocks)

    def left_out(self):
        """[sentence] of the days of the copied week that would not be copied, and why."""
        planned, unused, not_theirs = (sum(getattr(row, name) for row in self.rows) for name in
                                       ('planned', 'unused', 'not_theirs'))
        return [said % {'count': count} for count, said in (
            (planned, ngettext('%(count)d day has a plan in that week already and stays as it is.',
                               '%(count)d days have a plan in that week already and stay as they are.', planned)),
            (unused, ngettext('%(count)d day has a shift that is no longer in use.',
                              '%(count)d days have a shift that is no longer in use.', unused)),
            (not_theirs, ngettext('%(count)d day is of a person who is not yours to plan, or not employed, in that week.',
                                  '%(count)d days are of people who are not yours to plan, or not employed, in that week.',
                                  not_theirs))) if count]
