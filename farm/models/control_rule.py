from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext, gettext_lazy as _

from core.models import AuditedModel

from .site import Site

FORMS = [form for form in Site.ProductionForm if form != Site.ProductionForm.OTHER]


class HealthControlRule(AuditedModel):
    """How many health controls a year a site of a production form has, from a number of fish up (LAW-16;
    farm/health/controls.py counts them): akvakulturdriftsforskriften § 62 (juveniles), § 50a (food fish) and § 50
    (broodstock), seeded by farm 0089. The rule with the largest number of fish the site reached in the year holds.
    `before_delivery_days`: before fish leave alive, the last control is no older than this (§ 62: three weeks)."""

    Form = Site.ProductionForm

    production_form = models.CharField(_('Production form'), max_length=10,
                                       choices=[(form.value, form.label) for form in FORMS])
    from_fish = models.PositiveIntegerField(_('From (fish)'), default=0, validators=[MaxValueValidator(100_000_000)])
    per_year = models.PositiveSmallIntegerField(_('Health controls a year'),
                                                validators=[MinValueValidator(1), MaxValueValidator(366)])
    before_delivery_days = models.PositiveSmallIntegerField(
        _('Before a live delivery, the last one at most (days) old'), null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(366)])
    reference = models.CharField(_('Source'), max_length=500, blank=True)

    class Meta:
        db_table = 'health_control_rules'
        ordering = ['-production_form', 'from_fish']
        verbose_name = _('health control rule')
        verbose_name_plural = _('health control rules')
        constraints = [
            models.UniqueConstraint(fields=['production_form', 'from_fish'], condition=Q(is_deleted=False),
                                    name='uq_health_control_rules_live',
                                    violation_error_message=_('This production form already has a rule from this number of fish.')),
            models.CheckConstraint(condition=Q(production_form__in=[form.value for form in FORMS]),
                                   name='chk_health_control_rules_form'),
            models.CheckConstraint(condition=Q(per_year__gte=1, per_year__lte=366), name='chk_health_control_rules_per_year'),
            models.CheckConstraint(condition=Q(before_delivery_days__isnull=True)
                                   | Q(before_delivery_days__gte=1, before_delivery_days__lte=366),
                                   name='chk_health_control_rules_delivery'),
        ]

    def __str__(self):
        return gettext('%(form)s · from %(fish)s fish') % {'form': self.get_production_form_display(), 'fish': self.from_fish}
