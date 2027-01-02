"""Fish that left the farm inside a medicine withdrawal and turned out to, after they had left (farm/health/cases.py): what was found,
and what was done about it. Both are written once: a case stands on its harvest for good, and what was done is added to it."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.models import SealedManager

from .handling import WithdrawalWarning
from .stock import Batch, OperationKind, StockOperation


class WithdrawalCase(models.Model):
    """One withdrawal that the fish of a harvest for food or of a live delivery were found inside. `opened_by` is who made the change
    that brought them inside and went on past the question; none when the daily check found it (a probe's day closed late, a release
    that counts otherwise, rows brought in). The withdrawal is named as an acknowledgement names it (WithdrawalAcknowledgement): its
    batch, its course or medicated feeding, and the end it had when it was found; what its end is now is worked out on read."""

    id = models.BigAutoField(primary_key=True)
    opened_at = models.DateTimeField(_('Found at'), auto_now_add=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                  verbose_name=_('Found by'))
    operation = models.ForeignKey(StockOperation, on_delete=models.PROTECT, related_name='withdrawal_cases',
                                  verbose_name=_('Harvest or live delivery'))
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name='+', verbose_name=_('Batch'))
    source = models.CharField(_('Withdrawal of'), max_length=80)
    until = models.DateField(_('Withdrawal until'), null=True, blank=True)       # None: unknown
    approximate = models.BooleanField(_('Withdrawal end estimated'), default=False)

    objects = SealedManager()

    class Meta:
        db_table = 'withdrawal_cases'
        ordering = ['id']
        verbose_name = _('harvest found inside a withdrawal')
        verbose_name_plural = _('harvests found inside a withdrawal')
        constraints = [models.UniqueConstraint(fields=['operation', 'batch', 'source'], name='uq_withdrawal_cases_once')]

    def __str__(self):
        return f'{self.operation_id} · {self.source}'

    @property
    def harvest(self):
        """The operation, as an acknowledgement names it (farm/handling/passed.py says both)."""
        return self.operation

    @property
    def warning(self):
        return WithdrawalWarning.DELIVERED if self.operation.kind == OperationKind.DELIVERY else WithdrawalWarning.HARVESTED


class FishOutcome(models.TextChoices):
    """What became of the fish of a case."""
    STOPPED = 'stopped', _('Held back: none went to food')
    RECALLED = 'recalled', _('Called back from the market')
    TO_FOOD = 'to_food', _('Went to food')
    HELD = 'held', _('Alive at the receiver, who holds them until the withdrawal has ended')
    OTHER = 'other', _('Something else')


# Who is told of fish that left inside a withdrawal, in the order a case asks: (the column with who it was, the one with when).
TOLD = ('receiver_told', 'vet_told', 'authority_told')


BOTH_MESSAGE = _('Say who was told and when: both or neither.')
OTHER_MESSAGE = _('Say what became of them.')
NOTHING_MESSAGE = _('Say who was told, or what became of the fish.')


def _told(name):
    """Who was told and when: both or neither."""
    return (Q(**{name: '', f'{name}_at__isnull': True})
            | ~Q(**{name: ''}) & Q(**{f'{name}_at__isnull': False}))


class WithdrawalCaseStep(models.Model):
    """What was done about a case: who was told (the slaughterhouse or the receiver, the vet, Mattilsynet) and when, and what became
    of the fish. A step says what it says and leaves the rest; the case is the steps together, the latest word on each counting."""

    id = models.BigAutoField(primary_key=True)
    created_at = models.DateTimeField(_('Recorded at'), auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name=_('Recorded by'))
    operation = models.ForeignKey(StockOperation, on_delete=models.PROTECT, related_name='withdrawal_case_steps',
                                  verbose_name=_('Harvest or live delivery'))
    receiver_told = models.CharField(_('Told at the slaughterhouse or the receiver'), max_length=200, blank=True)
    receiver_told_at = models.DateTimeField(_('Slaughterhouse or receiver told at'), null=True, blank=True)
    vet_told = models.CharField(_('Vet told'), max_length=200, blank=True)
    vet_told_at = models.DateTimeField(_('Vet told at'), null=True, blank=True)
    authority_told = models.CharField(_('Told at Mattilsynet'), max_length=200, blank=True)
    authority_told_at = models.DateTimeField(_('Mattilsynet told at'), null=True, blank=True)
    not_told = models.CharField(_('Who was not told, and why'), max_length=500, blank=True)
    outcome = models.CharField(_('What became of the fish'), max_length=10, choices=FishOutcome.choices, blank=True)
    note = models.CharField(_('Note'), max_length=500, blank=True)

    objects = SealedManager()

    class Meta:
        db_table = 'withdrawal_case_steps'
        ordering = ['id']
        verbose_name = _('what was done about a harvest inside a withdrawal')
        verbose_name_plural = _('what was done about harvests inside a withdrawal')
        constraints = [
            *(models.CheckConstraint(condition=_told(name), name=f'chk_withdrawal_case_steps_{name}',
                                     violation_error_message=BOTH_MESSAGE) for name in TOLD),
            models.CheckConstraint(condition=Q(outcome='') | Q(outcome__in=FishOutcome.values),
                                   name='chk_withdrawal_case_steps_outcome'),
            models.CheckConstraint(condition=~Q(outcome=FishOutcome.OTHER) | ~Q(note=''), name='chk_withdrawal_case_steps_other',
                                   violation_error_message=OTHER_MESSAGE),
            models.CheckConstraint(
                condition=~Q(receiver_told='', vet_told='', authority_told='', not_told='', outcome='', note=''),
                name='chk_withdrawal_case_steps_says', violation_error_message=NOTHING_MESSAGE),
        ]

    def __str__(self):
        return f'{self.operation_id}'

    def clean(self):
        """What a step lacks, on its field; the database holds the same."""
        errors, now = {}, timezone.now()
        for name in TOLD:
            who, at = getattr(self, name), getattr(self, f'{name}_at')
            if at is not None and not who:
                errors[name] = _('Who was told?')
            elif who and at is None:
                errors[f'{name}_at'] = _('When were they told?')
            elif at is not None and at > now:
                errors[f'{name}_at'] = _('That is still to come.')
        if self.outcome == FishOutcome.OTHER and not self.note:
            errors['note'] = OTHER_MESSAGE
        if errors:
            raise ValidationError(errors)
