"""The copy of a treatment's prescription (farm/health/prescriptions.py): a file, kept as it came."""
from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.models import SealedManager
from core.uploads import NAME_LENGTH

from .health import Treatment


class PrescriptionCopy(models.Model):
    """A PDF or a photo of a prescription, with the treatment it was given for. Written once: the prescriptions are kept for at least
    five years (restkontrollforskriften § 8), a voided treatment's too, and a corrected prescription is another copy beside the first."""

    id = models.BigAutoField(primary_key=True)
    created_at = models.DateTimeField(_('Recorded at'), auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name=_('Recorded by'))
    treatment = models.ForeignKey(Treatment, on_delete=models.PROTECT, related_name='prescription_copies', verbose_name=_('Treatment'))
    file = models.FileField(_('Copy of the prescription'), upload_to='farm/prescriptions/')
    file_name = models.CharField(_('File name'), max_length=NAME_LENGTH)
    file_size = models.PositiveIntegerField(_('File size (bytes)'))
    digest = models.CharField(_('SHA-256 of the file'), max_length=64)

    objects = SealedManager()

    class Meta:
        db_table = 'prescription_copies'
        ordering = ['id']
        verbose_name = _('copy of a prescription')
        verbose_name_plural = _('copies of prescriptions')
        constraints = [models.UniqueConstraint(fields=['treatment', 'digest'], name='uq_prescription_copies_file')]

    def __str__(self):
        return self.file_name
