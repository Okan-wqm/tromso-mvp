from datetime import time

from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from core import seeded
from core.dates import day_name
from core.fields import ChoiceArrayField
from core.models import CODE, CODE_MESSAGE, AuditedModel, CodedMixin
from farm.models import Site

MAX_BREAK, MAX_GRACE, TONES = 240, 120, 8


class Weekday(models.IntegerChoices):
    """Python's weekday numbers, Monday 0 (a week is the ISO week: it starts on Monday, no setting)."""
    MONDAY = 0, _('Monday')
    TUESDAY = 1, _('Tuesday')
    WEDNESDAY = 2, _('Wednesday')
    THURSDAY = 3, _('Thursday')
    FRIDAY = 4, _('Friday')
    SATURDAY = 5, _('Saturday')
    SUNDAY = 6, _('Sunday')


def span_minutes(starts_at, ends_at):
    """The minutes between two wall-clock times; an end at or before the start means the next day. (A shift is a
    length, not a pair of instants: the instants come from the day and the site's zone, hr.clock.)"""
    start = starts_at.hour * 60 + starts_at.minute
    end = ends_at.hour * 60 + ends_at.minute
    return (end - start) % (24 * 60) or 24 * 60


class Shift(CodedMixin, AuditedModel):
    """A shift pattern the roster uses: a name, a code, the wall-clock start and end (an end at or before the start is
    the next day), an unpaid break, a grace in minutes before a late arrival counts, and a tone 1-8 (a CSS class: no
    colour value is ever stored). Owner data: nothing is seeded."""

    class Status(models.TextChoices):
        ACTIVE = 'active', _('Active')
        INACTIVE = 'inactive', _('Inactive')

    name = models.CharField(_('Name'), max_length=50)
    code = models.CharField(_('Code'), max_length=20, validators=[RegexValidator(CODE, CODE_MESSAGE)])
    starts_at = models.TimeField(_('Starts at'))
    ends_at = models.TimeField(_('Ends at'))
    break_minutes = models.PositiveSmallIntegerField(_('Break (minutes)'), default=0,
                                                     validators=[MaxValueValidator(MAX_BREAK)])
    grace_minutes = models.PositiveSmallIntegerField(_('Grace (minutes)'), default=0,
                                                     validators=[MaxValueValidator(MAX_GRACE)])
    tone = models.PositiveSmallIntegerField(_('Tone'), default=1,
                                            validators=[MinValueValidator(1), MaxValueValidator(TONES)])
    status = models.CharField(_('Status'), max_length=10, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        db_table = 'shifts'
        ordering = ['starts_at', 'code']
        verbose_name = _('shift')
        verbose_name_plural = _('shifts')
        constraints = [
            models.UniqueConstraint(fields=['code'], condition=Q(is_deleted=False), name='uq_shifts_code_live',
                                    violation_error_message=_('Another shift already uses this code.')),
            models.CheckConstraint(condition=Q(code__regex=CODE), name='chk_shifts_code',
                                   violation_error_message=CODE_MESSAGE),
            models.CheckConstraint(condition=~Q(starts_at=F('ends_at')), name='chk_shifts_span',
                                   violation_error_message=_('A shift cannot start and end at the same time.')),
            models.CheckConstraint(condition=Q(break_minutes__gte=0, break_minutes__lte=MAX_BREAK),
                                   name='chk_shifts_break',
                                   violation_error_message=_('The break is between 0 and 240 minutes.')),
            models.CheckConstraint(condition=Q(grace_minutes__gte=0, grace_minutes__lte=MAX_GRACE),
                                   name='chk_shifts_grace',
                                   violation_error_message=_('The grace is between 0 and 120 minutes.')),
            models.CheckConstraint(condition=Q(tone__gte=1, tone__lte=TONES), name='chk_shifts_tone',
                                   violation_error_message=_('The tone is between 1 and 8.')),
            models.CheckConstraint(condition=Q(status__in=['active', 'inactive']), name='chk_shifts_status'),
        ]

    @property
    def span_minutes(self):
        return span_minutes(self.starts_at, self.ends_at)

    @property
    def paid_minutes(self):
        """The planned minutes without the break (the instants' length changes on a day the clocks change: hr.clock)."""
        return self.span_minutes - self.break_minutes

    def clean(self):
        super().clean()
        if self.starts_at and self.ends_at and self.break_minutes is not None \
                and self.break_minutes >= span_minutes(self.starts_at, self.ends_at):
            from django.core.exceptions import ValidationError
            raise ValidationError({'break_minutes': _('The break must be shorter than the shift.')})


class Holiday(AuditedModel):
    """A day that is not a working day: for every site (no site) or for one. Typed in by HR, never seeded (the
    country's days are the owner's data). A leave request is not charged for a holiday (hr.leave)."""

    day = models.DateField(_('Day'))
    name = models.CharField(_('Name'), max_length=100)
    site = models.ForeignKey(Site, null=True, blank=True, on_delete=models.PROTECT, related_name='holidays',
                             verbose_name=_('Site'))

    class Meta:
        db_table = 'holidays'
        ordering = ['day', 'name']
        verbose_name = _('holiday')
        verbose_name_plural = _('holidays')
        constraints = [
            # One holiday a day for every site and one for each site; the missing site counts as one value.
            models.UniqueConstraint(fields=['day', 'site'], condition=Q(is_deleted=False), nulls_distinct=False,
                                    name='uq_holidays_day_site_live',
                                    violation_error_message=_('This day is already a holiday for this site.')),
        ]
        indexes = [models.Index(fields=['day'])]

    shown_name = seeded.shown('name')

    def __str__(self):
        return f'{self.shown_name} ({day_name(self.day)})'


def default_weekdays():
    return [0, 1, 2, 3, 4]


class RestRule(models.TextChoices):
    WARN = 'warn', _('Warn')
    BLOCK = 'block', _('Block')


# The bounds of the forgotten clock-out limit: under an hour everyone at work would count as forgotten, past a week a
# forgotten clock-out would never be found. The form also refuses a limit shorter than an active shift.
MIN_FORGOTTEN_HOURS, MAX_FORGOTTEN_HOURS = 1, 168
FORGOTTEN_RANGE = _('Give a whole number of hours from 1 to 168 (a week).')


MAX_DAY, MAX_WEEK = 1440, 10080          # the minutes there are in a day and in a week


class WorkingTimeGroup(CodedMixin, AuditedModel):
    """The ordinary working time of a kind of work, for the people who do not have the company's standard week: its hours
    a week, over how many weeks they are averaged, and the longest day and single week. A person is in one group or in
    none (then Shift planning settings' standard week and longest day are theirs). Seeded with the figures of the Working
    Environment Act § 10-4 and § 10-5 as starting values HR confirms and changes (hr 0016); the figures warn
    (hr.rules.Limits), they never refuse a plan."""

    class Status(models.TextChoices):
        ACTIVE = 'active', _('Active')
        INACTIVE = 'inactive', _('Inactive')

    name = models.CharField(_('Name'), max_length=100)
    code = models.CharField(_('Code'), max_length=20, validators=[RegexValidator(CODE, CODE_MESSAGE)])
    week_minutes = models.PositiveIntegerField(_('Week (minutes)'), validators=[MinValueValidator(1), MaxValueValidator(MAX_WEEK)])
    averaging_weeks = models.PositiveSmallIntegerField(
        _('Averaged over (weeks)'), default=1, validators=[MinValueValidator(1), MaxValueValidator(52)])
    max_day_minutes = models.PositiveIntegerField(_('Longest day (minutes)'), default=540,
                                                  validators=[MinValueValidator(1), MaxValueValidator(MAX_DAY)])
    max_week_minutes = models.PositiveIntegerField(_('Longest single week (minutes)'), default=2880,
                                                   validators=[MinValueValidator(1), MaxValueValidator(MAX_WEEK)])
    basis = models.CharField(_('Basis'), max_length=300, blank=True)
    status = models.CharField(_('Status'), max_length=10, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        db_table = 'working_time_groups'
        ordering = ['name']
        verbose_name = _('working time group')
        verbose_name_plural = _('working time groups')
        constraints = [
            models.UniqueConstraint(fields=['code'], condition=Q(is_deleted=False), name='uq_working_time_groups_code_live',
                                    violation_error_message=_('Another working time group already uses this code.')),
            models.CheckConstraint(condition=Q(code__regex=CODE), name='chk_working_time_groups_code',
                                   violation_error_message=CODE_MESSAGE),
            models.CheckConstraint(
                condition=Q(week_minutes__gte=1, week_minutes__lte=F('max_week_minutes'), max_week_minutes__lte=MAX_WEEK),
                name='chk_working_time_groups_week',
                violation_error_message=_('The longest single week cannot be shorter than the week.')),
            models.CheckConstraint(condition=Q(averaging_weeks__gte=1, averaging_weeks__lte=52),
                                   name='chk_working_time_groups_averaging',
                                   violation_error_message=_('The hours are averaged over 1 to 52 weeks.')),
            models.CheckConstraint(condition=Q(max_day_minutes__gte=1, max_day_minutes__lte=MAX_DAY),
                                   name='chk_working_time_groups_day',
                                   violation_error_message=_('The longest day is between 1 and 1440 minutes.')),
            models.CheckConstraint(condition=Q(status__in=['active', 'inactive']), name='chk_working_time_groups_status'),
        ]

    shown_name, shown_basis = seeded.shown('name'), seeded.shown('basis')


class SchedulingSettings(AuditedModel):
    """The scheduling limits and defaults, one row for the company (a database check keeps it one). Each setting has
    exactly one reader (hr.rules, hr.leave, hr.read); a default is a labelled default, not the law: none of the statutory
    figures is verified, so none is a constraint here. A person may be stricter than the law, never asked to be less: a
    value looser than the default it starts with is saved with a warning (`looser`)."""

    # The figures that follow a legal limit: (field, whether a smaller value is the looser one). Their defaults are the
    # law's as the audit of 2026-12 read them (Working Environment Act chapter 10), for HR to confirm.
    FOLLOW_THE_LAW = (('standard_week_minutes', False), ('max_day_minutes', False), ('min_rest_minutes', True),
                      ('min_weekly_rest_minutes', True), ('break_after_minutes', False), ('long_day_minutes', False),
                      ('long_break_minutes', True))

    singleton = models.BooleanField(default=True, editable=False)
    standard_week_minutes = models.PositiveIntegerField(_('Standard week (minutes)'), default=2400,
                                                        validators=[MaxValueValidator(10080)])
    min_rest_minutes = models.PositiveIntegerField(_('Minimum rest between shifts (minutes)'), default=660,
                                                   validators=[MaxValueValidator(1440)])
    max_consecutive_days = models.PositiveSmallIntegerField(
        _('Most working days in a row'), default=6, validators=[MinValueValidator(1), MaxValueValidator(14)])
    # What a short rest does (hr.rules): an overlap and a shift on approved leave always refuse the plan, the hours, the
    # days in a row, the weekly rest and a holiday always warn.
    rest_rule = models.CharField(_('A rest shorter than the minimum'), max_length=5,
                                 choices=RestRule.choices, default=RestRule.WARN)
    working_weekdays = ChoiceArrayField(models.PositiveSmallIntegerField(choices=Weekday.choices),
                                        default=default_weekdays, verbose_name=_('Working weekdays'))
    punch_window_minutes = models.PositiveSmallIntegerField(
        _('Punch window (minutes)'), default=120, validators=[MaxValueValidator(720)])
    absent_after_minutes = models.PositiveSmallIntegerField(
        _('Absent after (minutes)'), default=30, validators=[MaxValueValidator(240)])
    # How long a clock-in may stay open before it counts as a forgotten clock-out (hr.rules.forgotten, its one rule; the
    # owner, 2026-11-10, F-095: 16 hours until HR sets another). 1 to 168 hours, a database check.
    forgotten_after_hours = models.PositiveSmallIntegerField(
        _('A clock-in counts as forgotten after (hours)'), default=16,
        validators=[MinValueValidator(MIN_FORGOTTEN_HOURS, FORGOTTEN_RANGE),
                    MaxValueValidator(MAX_FORGOTTEN_HOURS, FORGOTTEN_RANGE)])

    max_day_minutes = models.PositiveIntegerField(_('Longest working day (minutes)'), default=540,
                                                  validators=[MinValueValidator(1), MaxValueValidator(MAX_DAY)])
    min_weekly_rest_minutes = models.PositiveIntegerField(_('Shortest weekly rest (minutes)'), default=2100,
                                                          validators=[MaxValueValidator(MAX_WEEK)])
    break_after_minutes = models.PositiveIntegerField(_('A break is needed in a shift longer than (minutes)'), default=330,
                                                      validators=[MaxValueValidator(MAX_DAY)])
    long_day_minutes = models.PositiveIntegerField(_('A longer break is needed from (minutes of work)'), default=480,
                                                   validators=[MaxValueValidator(MAX_DAY)])
    long_break_minutes = models.PositiveSmallIntegerField(_('The longer break (minutes)'), default=30,
                                                          validators=[MaxValueValidator(MAX_BREAK)])
    # Work after this hour on the evening before a holiday counts as holiday work; empty: only the holiday's own hours.
    holiday_eve_from = models.TimeField(_('The evening before a holiday counts from'), default=time(18), null=True, blank=True)

    class Meta:
        db_table = 'scheduling_settings'
        verbose_name = _('scheduling settings')
        verbose_name_plural = _('scheduling settings')
        constraints = [
            models.UniqueConstraint(fields=['singleton'], name='uq_scheduling_settings_singleton'),
            models.CheckConstraint(condition=Q(singleton=True), name='chk_scheduling_settings_singleton'),
            models.CheckConstraint(condition=Q(standard_week_minutes__lte=10080), name='chk_scheduling_week'),
            models.CheckConstraint(condition=Q(min_rest_minutes__lte=1440), name='chk_scheduling_rest'),
            models.CheckConstraint(condition=Q(max_consecutive_days__gte=1, max_consecutive_days__lte=14),
                                   name='chk_scheduling_consecutive'),
            models.CheckConstraint(condition=Q(rest_rule__in=['warn', 'block']), name='chk_scheduling_rule'),
            models.CheckConstraint(condition=Q(working_weekdays__contained_by=Weekday.values)
                                   & Q(working_weekdays__len__gt=0), name='chk_scheduling_weekdays'),
            models.CheckConstraint(condition=Q(punch_window_minutes__lte=720), name='chk_scheduling_punch_window'),
            models.CheckConstraint(condition=Q(absent_after_minutes__lte=240), name='chk_scheduling_absent_after'),
            models.CheckConstraint(condition=Q(forgotten_after_hours__gte=MIN_FORGOTTEN_HOURS,
                                               forgotten_after_hours__lte=MAX_FORGOTTEN_HOURS),
                                   name='chk_scheduling_forgotten_after', violation_error_message=FORGOTTEN_RANGE),
            models.CheckConstraint(condition=Q(max_day_minutes__gte=1, max_day_minutes__lte=MAX_DAY), name='chk_scheduling_day'),
            models.CheckConstraint(condition=Q(min_weekly_rest_minutes__lte=MAX_WEEK), name='chk_scheduling_weekly_rest'),
            models.CheckConstraint(condition=Q(break_after_minutes__lte=MAX_DAY, long_day_minutes__lte=MAX_DAY,
                                               long_break_minutes__lte=MAX_BREAK), name='chk_scheduling_breaks'),
            # Changed, never deleted: a DELETE is refused by the database too (hr 0014, KeepRows).
            models.CheckConstraint(condition=Q(is_deleted=False), name='chk_scheduling_settings_kept'),
        ]

    def __str__(self):
        return str(_('Shift planning settings'))

    def looser(self):
        """The limits set looser than the figure they start with, as (the field, the starting value): what the page and a
        save warn of. Nothing is refused: a written agreement may allow it, and only HR knows whether there is one."""
        found = []
        for name, smaller_is_looser in self.FOLLOW_THE_LAW:
            field, value = self._meta.get_field(name), getattr(self, name)
            if value < field.default if smaller_is_looser else value > field.default:
                found.append((field, field.default))
        return found

    @property
    def weekday_labels(self):
        """The working weekdays by name, for the page."""
        labels = dict(Weekday.choices)
        return [labels[day] for day in self.working_weekdays]

    @classmethod
    def get(cls):
        """The one row, made by the migration (hr 0003) and kept by the database (hr 0014: never deleted). A read only:
        a database without it is broken, and says so here (DoesNotExist) rather than run on defaults."""
        return cls.objects.get()
