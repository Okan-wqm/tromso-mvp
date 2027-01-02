from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext, gettext_lazy as _

from core import seeded
from core.models import AuditedModel

from .feeding import FeedTarget

PERCENTS = ('day_warning', 'day_critical', 'week_warning', 'week_critical')
LEAST, MOST = Decimal('0.001'), Decimal(100)


def _percent(name):
    return models.DecimalField(name, max_digits=6, decimal_places=3, validators=[MinValueValidator(LEAST), MaxValueValidator(MOST)])


class MortalityLimit(AuditedModel):
    """From which share of the fish in a unit their deaths are raised, and from which they are critical: on one day and in seven
    days, by the kind of fish and from a weight up (farm/stock/raised.py judges by them; seeded by farm 0098 with their sources).
    The row with the largest weight the fish have reached holds. A share is over a limit when it is more than it.
    `least_dead`: fewer dead fish than this, on the day or in the seven days, are never a rise: one fish of a small tank is a
    large share of it and says nothing."""

    target = models.CharField(_('Fish'), max_length=12, choices=FeedTarget.choices, default=FeedTarget.PRODUCTION)
    from_weight_g = models.DecimalField(_('From (g)'), max_digits=9, decimal_places=2, default=0,
                                        validators=[MinValueValidator(0), MaxValueValidator(1_000_000)])
    day_warning = _percent(_('Raised on a day (%)'))
    day_critical = _percent(_('Critical on a day (%)'))
    week_warning = _percent(_('Raised in 7 days (%)'))
    week_critical = _percent(_('Critical in 7 days (%)'))
    least_dead = models.PositiveIntegerField(_('From (dead fish)'), default=3,
                                             validators=[MinValueValidator(1), MaxValueValidator(1_000_000)])
    reference = models.CharField(_('Source'), max_length=500, blank=True)

    class Meta:
        db_table = 'mortality_limits'
        ordering = ['-target', 'from_weight_g']
        verbose_name = _('mortality limit')
        verbose_name_plural = _('mortality limits')
        constraints = [
            models.UniqueConstraint(fields=['target', 'from_weight_g'], condition=Q(is_deleted=False),
                                    name='uq_mortality_limits_live',
                                    violation_error_message=_('These fish already have a limit from this weight.')),
            models.CheckConstraint(condition=Q(target__in=FeedTarget.values), name='chk_mortality_limits_target'),
            models.CheckConstraint(condition=Q(from_weight_g__gte=0), name='chk_mortality_limits_weight'),
            models.CheckConstraint(condition=Q(day_warning__gte=LEAST, day_critical__gte=F('day_warning'), day_critical__lte=MOST),
                                   name='chk_mortality_limits_day',
                                   violation_error_message=_('Critical is at or above raised, and at most 100 %.')),
            models.CheckConstraint(condition=Q(week_warning__gte=LEAST, week_critical__gte=F('week_warning'), week_critical__lte=MOST),
                                   name='chk_mortality_limits_week',
                                   violation_error_message=_('Critical is at or above raised, and at most 100 %.')),
            models.CheckConstraint(condition=Q(least_dead__gte=1), name='chk_mortality_limits_least'),
        ]

    shown_reference = seeded.shown('reference')

    def __str__(self):
        return gettext('%(fish)s · from %(weight)s') % {'fish': self.get_target_display(), 'weight': self.from_said}

    @property
    def from_said(self):
        """The weight it holds from, in words: 500 g, 0 g."""
        from ..templatetags.stock import grams
        return grams(Decimal(self.from_weight_g)) if self.from_weight_g else gettext('%(value)s g') % {'value': 0}

    def clean(self):
        """The two rules between the fields, each said at the critical field it is about."""
        super().clean()
        errors = {}
        for span in ('day', 'week'):
            raised, critical = getattr(self, f'{span}_warning'), getattr(self, f'{span}_critical')
            if raised is not None and critical is not None and critical < raised:
                errors[f'{span}_critical'] = ValidationError(_('Critical is at or above raised, and at most 100 %.'))
        if errors:
            raise ValidationError(errors)
