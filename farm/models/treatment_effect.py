"""What a treatment did (farm/health/effect.py): written once, the latest word counting. A later look at the same treatment is another
row, so what was first thought of it is kept."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.models import SealedManager

from .health import Treatment


class EffectResult(models.TextChoices):
    GOOD = 'good', _('As expected')
    POOR = 'poor', _('Poorer than expected')
    NONE = 'none', _('No effect')
    UNKNOWN = 'unknown', _('Cannot be said')


CONCLUSION_MESSAGE = _('Say what was found: the likely cause, whether the sensitivity is examined, and what is done now; or why the '
                       'effect cannot be said.')


class TreatmentEffect(models.Model):
    """How a treatment worked, as somebody judged it on a day. For a medicine against sea lice it is the evaluation luseforskriften
    § 9 asks after every treatment, by authorised animal-health personnel; of a poor effect the cause and the sensitivity."""

    id = models.BigAutoField(primary_key=True)
    created_at = models.DateTimeField(_('Recorded at'), auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name=_('Recorded by'))
    treatment = models.ForeignKey(Treatment, on_delete=models.PROTECT, related_name='effects', verbose_name=_('Treatment'))
    evaluated_on = models.DateField(_('Evaluated on'))
    evaluated_by = models.CharField(_('Evaluated by'), max_length=200)
    result = models.CharField(_('Effect'), max_length=10, choices=EffectResult.choices)
    injuries = models.CharField(_('Injuries and deaths after it'), max_length=500, blank=True)
    conclusion = models.TextField(_('Conclusion'), max_length=2000, blank=True)

    objects = SealedManager()

    class Meta:
        db_table = 'treatment_effects'
        ordering = ['id']
        verbose_name = _('effect of a treatment')
        verbose_name_plural = _('effects of treatments')
        constraints = [
            models.CheckConstraint(condition=Q(result__in=EffectResult.values), name='chk_treatment_effects_result'),
            models.CheckConstraint(condition=~Q(evaluated_by=''), name='chk_treatment_effects_by'),
            models.CheckConstraint(condition=Q(result=EffectResult.GOOD) | ~Q(conclusion=''), name='chk_treatment_effects_conclusion',
                                   violation_error_message=CONCLUSION_MESSAGE),
        ]

    def __str__(self):
        return f'{self.treatment_id} · {self.result}'

    def clean(self):
        """What it lacks, on its field; the database holds the same."""
        if self.result and self.result != EffectResult.GOOD and not self.conclusion.strip():
            raise ValidationError({'conclusion': CONCLUSION_MESSAGE})
