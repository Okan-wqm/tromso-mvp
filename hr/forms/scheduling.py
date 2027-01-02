from django import forms
from django.utils import dateformat, formats
from django.utils.translation import gettext, gettext_lazy as _

from core.crud import DRAFT, CodedFormMixin, TabbedForm, tab_fields
from farm.models import Site
from farm.stock.dates import site_today
from core.widgets import ClockInput, DayInput

from .. import norway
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
    rare = ('tone', 'status')
    again = ()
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
            'starts_at': ClockInput(),
            'ends_at': ClockInput(),
        }

    def clean(self):
        """An active shift, with the punch window a person may clock in before it, is never longer than the hours after
        which a clock-in counts as forgotten (Shift planning settings): a person on it could not clock out at its end. The
        settings form holds the other side."""
        cleaned = super().clean()
        start, end = cleaned.get('starts_at'), cleaned.get('ends_at')
        if start and end and start != end and cleaned.get('status') == Shift.Status.ACTIVE:
            settings = SchedulingSettings.get()
            if span_minutes(start, end) + settings.punch_window_minutes > settings.forgotten_after_hours * 60:
                self.add_error('ends_at', _(
                    'This shift and the %(window)s minutes a person may clock in before it are longer than the '
                    '%(hours)s hours after which a clock-in counts as forgotten (Shift planning settings): raise that '
                    'limit first.') % {'window': settings.punch_window_minutes, 'hours': settings.forgotten_after_hours})
        return cleaned


class HolidayForm(TabbedForm):
    again = ('site',)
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


class NorwayHolidaysForm(forms.Form):
    """The public holidays of a year with a tick each (hr.norway), shown before anything is saved. Ticked: the days to come
    that are in no list yet. Not ticked, and said: a day already gone, which would change what past leave was charged, and
    one the company took away itself. A day that is a holiday of every site already is no choice: `there` names it, and it
    stays as it is. Another year draws the list again (data-refresh), nothing saved."""

    YEARS = 6             # this year and the next five: further ahead nobody plans leave
    year = forms.TypedChoiceField(label=_('Year'), coerce=int, widget=forms.Select(attrs={'data-refresh': DRAFT}))
    days = forms.MultipleChoiceField(
        label=_('Days to add'), widget=forms.CheckboxSelectMultiple(attrs={'class': 'choices'}),
        help_text=_('Each is added for every site, under the name you read here. You can change or delete it afterwards like '
                    'any other holiday.'),
        error_messages={'required': _('Tick at least one day.'),
                        'invalid_choice': _('The list was drawn for another year. Look at the days again.')})

    def __init__(self, data=None, **kwargs):
        """`data`: what was posted. A draft (another year chosen) is a list drawn anew for that year."""
        self.today = site_today(None)
        super().__init__(None if data is not None and DRAFT in data else data, **kwargs)
        years = range(self.today.year, self.today.year + self.YEARS)
        self.fields['year'].choices = [(year, str(year)) for year in years]
        asked = str(data.get('year', '')) if data is not None else ''
        self.shown_year = int(asked) if asked in map(str, years) else self._next_year(years)
        self.offered, self.there = self._days(self.shown_year)
        days = self.fields['days']
        # a day added since the list was drawn (the same form sent twice, a colleague) is an answer, not an error: it is there
        days.choices = [(day.isoformat(), name) for day, name in norway.public_holidays(self.shown_year)]
        days.widget.choices = [(day.isoformat(), self._said(day, name, why)) for day, name, why in self.offered]
        self.initial = {'year': self.shown_year, 'days': [day.isoformat() for day, _name, why in self.offered if why is None]}

    def _days(self, year):
        """([(day, name, why it is not ticked or None)], [(day, the name it has)] of those there already)."""
        rows = Holiday.all_objects.filter(day__year=year, site=None).order_by('-is_deleted')
        stored = {row.day: row for row in rows}                      # the live one last: it is the day's
        offered, there = [], []
        for day, name in norway.public_holidays(year):
            row = stored.get(day)
            if row is not None and not row.is_deleted:
                there.append((day, row.shown_name))
            else:
                offered.append((day, name, gettext('taken away before') if row is not None
                                else gettext('already gone') if day < self.today else None))
        return offered, there

    def _next_year(self, years):
        """The first year with a day to come that is not in the list: at Christmas it is the next one."""
        return next((year for year in years if any(why is None for _day, _name, why in self._days(year)[0])), years[0])

    @staticmethod
    def _said(day, name, why):
        said = f'{formats.date_format(day, "DATE_FORMAT")} {dateformat.format(day, "l")}: {name}'
        return f'{said} ({why})' if why else said

    def there_said(self):
        return '; '.join(f'{formats.date_format(day, "DATE_FORMAT")} {name}' for day, name in self.there)

    def clean_days(self):
        """[(day, name)] of the days ticked that are not there by now."""
        return [(day, name) for day, name, _why in self.offered if day.isoformat() in self.cleaned_data['days']]


class WorkingTimeGroupForm(CodedFormMixin, TabbedForm):
    rare = ('averaging_weeks', 'max_day_minutes', 'max_week_minutes', 'basis', 'status')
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
        widgets = {'holiday_eve_from': ClockInput()}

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
