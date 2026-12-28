from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext as _now, gettext_lazy as _

from core.models import AuditedModel

from ..health import lice
from .site import Site

LAST_WEEK = 53
PLACE_MESSAGE = _('A rule is of one area or of one site: choose one of the two.')
DECISION_MESSAGE = _('A value that replaces the area’s is a decision of Mattilsynet or a zone’s rule: choose the site and give '
                     'the decision’s reference and the day it holds from.')


class LiceRuleKind(models.TextChoices):
    LIMIT = 'limit', _('Limit: adult female lice per fish')
    SAMPLE = 'sample', _('Sample: fish examined in each cage')


class LiceRule(AuditedModel):
    """A sea-lice limit, or how many fish are examined in a cage, in some weeks of the year (LAW-14, F8; farm/health/lice.py
    judges by them). The rows of an area are the regulation's (lakselusforskriften § 8 and Vedlegg 1, seeded by farm 0087);
    of those that hold in a week the strictest counts: the lowest limit, the largest sample. A row of a site is one of two:

    - **in place of the area's** (`in_place`): a zone's rules (§ 5), or Mattilsynet's permission of a higher limit for
      broodstock (§ 8). A decision, with its reference and the day it holds from;
    - **the farm's own**, stricter than the area's in one of its weeks at least: said beside the regulation's value, never
      instead of it."""

    Kind, Area = LiceRuleKind, Site.LiceArea

    kind = models.CharField(_('What it sets'), max_length=10, choices=LiceRuleKind.choices)
    area = models.CharField(_('Area'), max_length=10, blank=True, choices=Site.LiceArea.choices)
    # CASCADE: a site's own rules go with it (core.softdelete lists them).
    site = models.ForeignKey(Site, null=True, blank=True, on_delete=models.CASCADE, related_name='lice_rules',
                             verbose_name=_('Site'))
    first_week = models.PositiveSmallIntegerField(_('First week'), default=1,
                                                  validators=[MinValueValidator(1), MaxValueValidator(LAST_WEEK)])
    last_week = models.PositiveSmallIntegerField(_('Last week'), default=LAST_WEEK,
                                                 validators=[MinValueValidator(1), MaxValueValidator(LAST_WEEK)])
    value = models.DecimalField(_('Value'), max_digits=7, decimal_places=3,
                                validators=[MinValueValidator(Decimal('0.001')), MaxValueValidator(1000)])
    in_place = models.BooleanField(_('In place of the area’s value'), default=False)
    valid_from = models.DateField(_('Holds from'), null=True, blank=True)
    valid_to = models.DateField(_('Holds to'), null=True, blank=True)
    reference = models.CharField(_('Source or decision'), max_length=500, blank=True)

    class Meta:
        db_table = 'lice_rules'
        ordering = ['kind', F('site__name').asc(nulls_first=True), '-area', 'first_week', '-last_week']
        verbose_name = _('sea-lice limit')
        verbose_name_plural = _('sea-lice limits')
        constraints = [
            models.CheckConstraint(condition=Q(kind__in=LiceRuleKind.values), name='chk_lice_rules_kind'),
            models.CheckConstraint(condition=Q(area='', site__isnull=False) | Q(area__in=Site.LiceArea.values, site__isnull=True),
                                   name='chk_lice_rules_place', violation_error_message=PLACE_MESSAGE),
            models.CheckConstraint(condition=Q(first_week__gte=1, last_week__lte=LAST_WEEK, first_week__lte=F('last_week')),
                                   name='chk_lice_rules_weeks',
                                   violation_error_message=_('The weeks go from the first to the last, 1 to 53. For weeks over '
                                                             'the new year, add two rows.')),
            models.CheckConstraint(condition=Q(value__gt=0), name='chk_lice_rules_value'),
            models.CheckConstraint(condition=Q(valid_to__isnull=True) | Q(valid_from__isnull=True) | Q(valid_to__gte=F('valid_from')),
                                   name='chk_lice_rules_days',
                                   violation_error_message=_('The last day cannot be before the first.')),
            models.CheckConstraint(condition=Q(in_place=False) | (Q(site__isnull=False, valid_from__isnull=False)
                                                                  & ~Q(reference='')),
                                   name='chk_lice_rules_in_place', violation_error_message=DECISION_MESSAGE),
            models.CheckConstraint(condition=Q(kind=LiceRuleKind.LIMIT) | Q(value__gte=1), name='chk_lice_rules_sample',
                                   violation_error_message=_('A sample is a whole number of fish.')),
        ]

    def __str__(self):
        # its value left out: the record's name in the log stays the same when the value is changed
        return _now('%(kind)s · %(place)s · weeks %(first)s–%(last)s') % {
            'kind': self.get_kind_display(), 'place': self.site.name if self.site_id else self.get_area_display(),
            'first': self.first_week, 'last': self.last_week}

    def clean(self):
        """The rules between fields, with the error on the field to change; the database checks them too."""
        super().clean()
        errors = {}
        if bool(self.area) == bool(self.site_id):
            errors['site'] = ValidationError(PLACE_MESSAGE)
        if self.in_place and not (self.site_id and self.reference.strip() and self.valid_from):
            errors['in_place'] = ValidationError(DECISION_MESSAGE)
        if self.kind == LiceRuleKind.SAMPLE and self.value is not None and self.value != self.value.to_integral_value():
            errors['value'] = ValidationError(_('A sample is a whole number of fish.'))
        if not errors and self.site_id and not self.in_place and None not in (self.value, self.first_week, self.last_week):
            self._check_stricter(errors)
        if errors:
            raise ValidationError(errors)

    def _check_stricter(self, errors):
        """The farm's own value asks for more than the area's in one of its weeks at least: one that never does would stand
        on file and change nothing."""
        rules, limit = lice.Rules(type(self).objects.filter(site=None)), self.kind == LiceRuleKind.LIMIT
        asked = [rules.of_the_area(self.kind, self.site.lice_area, week) for week in range(self.first_week, self.last_week + 1)]
        if all(value is not None and (self.value >= value if limit else self.value <= value) for value in asked):
            errors['value'] = ValidationError(
                _('The area’s own rules ask for as much, or more, in all these weeks. A site’s own value is stricter; one that '
                  'replaces the area’s is a decision: tick “In place of the area’s value”.'))
