from django import forms
from django.utils.translation import gettext_lazy as _

from core.crud import CodedFormMixin, TabbedForm, tab_fields
from farm.models import Site
from core.widgets import DayInput

from ..models import Holiday, SchedulingSettings, Shift, WorkingTimeGroup
from ..models.scheduling import FORGOTTEN_RANGE, MAX_FORGOTTEN_HOURS, MIN_FORGOTTEN_HOURS, span_minutes

SHIFT_TABS = [('details', _('Details'), ['name', 'code', 'starts_at', 'ends_at', 'break_minutes', 'grace_minutes',
                                         'tone', 'status'])]
HOLIDAY_TABS = [('details', _('Details'), ['day', 'name', 'site'])]
SETTINGS_TABS = [
    ('limits', _('Limits'), ['standard_week_minutes', 'max_day_minutes', 'min_rest_minutes', 'rest_rule',
                             'min_weekly_rest_minutes', 'max_consecutive_days', 'holiday_eve_from']),
    ('breaks', _('Breaks'), ['break_after_minutes', 'long_day_minutes', 'long_break_minutes']),
    ('days', _('Days and punches'), ['working_weekdays', 'punch_window_minutes', 'absent_after_minutes',
                                     'forgotten_after_hours']),
]
GROUP_TABS = [('details', _('Details'), ['name', 'code', 'week_minutes', 'averaging_weeks', 'max_day_minutes',
                                         'max_week_minutes', 'basis', 'status'])]


class ShiftForm(CodedFormMixin, TabbedForm):
    tabs = SHIFT_TABS

    class Meta:
        model = Shift
        fields = tab_fields(SHIFT_TABS)
        help_texts = {
            'starts_at': _('Wall-clock time on the site. A shift that ends at or before its start ends the next day.'),
            'break_minutes': _('Unpaid: it is taken off the planned hours. At most 240, shorter than the shift.'),
            'grace_minutes': _('Minutes after the start before an arrival counts as late (at most 120).'),
            'tone': _('Which of the eight colours of the schedule the shift is shown in, 1 to 8.'),
            'status': _('Inactive: kept on the old plans, not offered for new ones.'),
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Morning')}),
            'code': forms.TextInput(attrs={'placeholder': _('e.g. MORN'), 'data-uppercase': ''}),
            'starts_at': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
            'ends_at': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
        }

    def clean(self):
        """An active shift, with the punch window a person may clock in before it, is never longer than the hours after
        which a clock-in counts as forgotten (Scheduling settings): a person on it could not clock out at its end. The
        settings form holds the other side."""
        cleaned = super().clean()
        start, end = cleaned.get('starts_at'), cleaned.get('ends_at')
        if start and end and start != end and cleaned.get('status') == Shift.Status.ACTIVE:
            settings = SchedulingSettings.get()
            if span_minutes(start, end) + settings.punch_window_minutes > settings.forgotten_after_hours * 60:
                self.add_error('ends_at', _(
                    'This shift and the %(window)s minutes a person may clock in before it are longer than the '
                    '%(hours)s hours after which a clock-in counts as forgotten (Scheduling settings): raise that '
                    'limit first.') % {'window': settings.punch_window_minutes, 'hours': settings.forgotten_after_hours})
        return cleaned


class HolidayForm(TabbedForm):
    tabs = HOLIDAY_TABS

    class Meta:
        model = Holiday
        fields = tab_fields(HOLIDAY_TABS)
        help_texts = {'site': _('Leave it empty for a day that is a holiday on every site.')}
        widgets = {
            'day': DayInput(),
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Christmas Day')}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['site'].queryset = Site.objects.all()
        self.fields['site'].empty_label = _('Every site')

    def clean_name(self):
        return self.cleaned_data['name'].strip()


class WorkingTimeGroupForm(CodedFormMixin, TabbedForm):
    tabs = GROUP_TABS

    class Meta:
        model = WorkingTimeGroup
        fields = tab_fields(GROUP_TABS)
        help_texts = {
            'week_minutes': _('The ordinary week, or the average week when the hours are averaged.'),
            'averaging_weeks': _('1: every week is held to the ordinary week. More: the average of these weeks is, on the Team '
                                 'overview, and a single week is marked only over the longest single week.'),
            'max_day_minutes': _('A planned shift with more working time than this is marked.'),
            'max_week_minutes': _('Used when the hours are averaged over more than one week.'),
            'basis': _('The law, the agreement and its date the figures come from.'),
            'status': _('Inactive: kept for the people in it, not offered for others.'),
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Shift and weekend work')}),
            'code': forms.TextInput(attrs={'placeholder': _('e.g. SHIFT38'), 'data-uppercase': ''}),
        }


class SchedulingSettingsForm(TabbedForm):
    tabs = SETTINGS_TABS
    # Declared so that a blank and an absurd value are each refused with one sentence that says why (the model's field
    # would add Django's own for a negative number); the range and the shifts are checked in its clean method.
    forgotten_after_hours = forms.IntegerField(
        label=SchedulingSettings._meta.get_field('forgotten_after_hours').verbose_name,
        help_text=_('A clock-in still open after this many hours counts as a forgotten clock-out: the board says so '
                    'instead of present, the person is told to ask their lead, and the lead closes it on the '
                    'Attendance page with the real time and a reason. Default 16 hours; 1 to 168, and not shorter '
                    'than the longest active shift with the punch window before it.'),
        error_messages={'required': _('Say after how many hours an open clock-in counts as a forgotten clock-out.')})

    class Meta:
        model = SchedulingSettings
        fields = tab_fields(SETTINGS_TABS)
        help_texts = {
            'standard_week_minutes': _('The ordinary week of everyone who is in no working time group. A planned week over '
                                       'it is marked. Starts at 40 hours: confirm it with the company’s agreements.'),
            'max_day_minutes': _('A planned shift with more working time than this is marked, for everyone who is in no '
                                 'working time group. Starts at 9 hours.'),
            'min_rest_minutes': _('The shortest rest between two shifts of one person. Starts at 11 hours; set it no looser '
                                  'than the law and your written agreements allow.'),
            'rest_rule': _('Warn: a plan with a rest shorter than the minimum is saved with a notice. Block: it is refused. '
                           'Two shifts that overlap are always refused; the hours, the weekly rest, the days in a row and '
                           'holidays always warn.'),
            'min_weekly_rest_minutes': _('The longest free time of a week is at least this, without a break in it; else the '
                                         'week is marked. Starts at 35 hours; 0 turns the check off.'),
            'max_consecutive_days': _('The most days in a row one person is planned. Starts at 6.'),
            'holiday_eve_from': _('A shift still on after this time on the day before a holiday is marked. Empty: only work '
                                  'on the holiday itself is marked.'),
            'break_after_minutes': _('A longer shift without any break is saved with a warning. Starts at 5 h 30 min.'),
            'long_day_minutes': _('A shift with this much working time or more needs the longer break. Starts at 8 hours.'),
            'long_break_minutes': _('The break such a shift needs at least; a shorter one is saved with a warning. Starts at '
                                    '30 minutes.'),
            'working_weekdays': _('The days a leave request is charged for (public holidays are taken out). '
                                  'Default Monday to Friday.'),
            'punch_window_minutes': _('How long before a shift starts a clock-in counts for it. Default 2 hours.'),
            'absent_after_minutes': _('Minutes after the start with no clock-in before a person is shown as absent. '
                                      'Default 30.'),
        }
        widgets = {'holiday_eve_from': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M')}

    def clean_working_weekdays(self):
        days = self.cleaned_data['working_weekdays']
        if not days:
            raise forms.ValidationError(_('Tick at least one weekday.'))
        return days

    def clean_forgotten_after_hours(self):
        hours = self.cleaned_data['forgotten_after_hours']
        if not MIN_FORGOTTEN_HOURS <= hours <= MAX_FORGOTTEN_HOURS:
            raise forms.ValidationError(FORGOTTEN_RANGE)
        return hours

    def clean(self):
        """The limit is never shorter than an active shift and the punch window before it: a stretch begins at the
        clock-in, which may come the whole window before the shift, so a person on the shift would count as forgotten
        before it ends and could not clock out (the shift form holds the other side: `ShiftForm.clean`). Both values
        are this form's, so a wider window alone is held to it too."""
        cleaned = super().clean()
        hours, window = cleaned.get('forgotten_after_hours'), cleaned.get('punch_window_minutes')
        if hours is None or window is None:
            return cleaned
        longest = max(Shift.objects.filter(status=Shift.Status.ACTIVE), key=lambda shift: shift.span_minutes,
                      default=None)
        if longest is not None and longest.span_minutes + window > hours * 60:
            self.add_error('forgotten_after_hours', _(
                'The shift %(shift)s and the %(window)s minutes a person may clock in before it are longer than '
                '%(hours)s hours: a person on it would count as forgotten before it ends.')
                % {'shift': longest, 'window': window, 'hours': hours})
        return cleaned
