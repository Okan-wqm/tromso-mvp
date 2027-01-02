"""The copy of a prescription with its treatment (the law review's L6 of 02.01.2027: the number, the prescriber and the lots had a place,
the paper itself had none). Regulation (EU) 2019/6 art. 108 asks the keeper of food animals for the record of a medicine, and
restkontrollforskriften § 8 for its prescriptions, kept for five years: a copy is never deleted here, nor with a voided treatment. A PDF or a
photo of the paper; stored as the library stores its files (core/uploads.py, core/sendfile.py), sent to whoever may read the treatment."""
import hashlib
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.template.defaultfilters import filesizeformat
from django.utils.translation import gettext as _, gettext_lazy

from core import access, audit, sealing, uploads
from core.models import AuditLog
from farm.models import PrescriptionCopy, Treatment

RECORD = 'farm.change_treatment'          # as the rest of the paperwork
KINDS = ('pdf', 'jpg', 'png')
LABEL = gettext_lazy('Copy of the prescription')


def takes_one(treatment):
    """Whether a treatment has a prescription to keep: one with a medicine given here (fish treated before they came have the
    supplier's record)."""
    return treatment.medicine_id is not None and treatment.before_batch_id is None


def attach(user, treatment, upload):
    """Keeps a copy with a live treatment, with Treatments: Edit; logged on it. The same file sent twice is one copy."""
    access.require(user, RECORD)
    limit = settings.KNOWLEDGE_MAX_FILE_BYTES
    if upload.size > limit:
        raise ValidationError({'file': _('The file is %(size)s; a copy of up to %(limit)s is taken.') % {
            'size': filesizeformat(upload.size), 'limit': filesizeformat(limit)}})
    kind = uploads.kind_of(upload, KINDS)
    if not kind:
        raise ValidationError({'file': _('This file is not a PDF, a JPG or a PNG.')})
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    with transaction.atomic():
        treatment = Treatment.objects.select_for_update(of=('self',)).get(pk=treatment.pk)
        if not takes_one(treatment):
            raise ValidationError(_('A treatment without a medicine has no prescription.'))
        have = treatment.prescription_copies.filter(digest=digest.hexdigest()).first()
        if have is not None:
            return have
        copy = PrescriptionCopy(treatment=treatment, created_by=user, digest=digest.hexdigest(), file_size=upload.size,
                                file_name=uploads.file_name(upload.name, f'prescription.{kind}'))
        copy.file.save(f'{uuid.uuid4().hex}.{kind}', upload, save=False)
        copy.save()
        with audit.source_language():
            audit.record(user, AuditLog.Action.UPDATE, treatment, {str(LABEL): [None, copy.file_name]})
    return copy


def carry(user, replaced, treatment):
    """The copies go with a treatment entered again in its place, corrected: the same files."""
    if not takes_one(treatment):
        return
    with sealing.system('the copies of a prescription go with the treatment entered in its place'):
        for copy in replaced.prescription_copies.all():
            PrescriptionCopy.objects.create(treatment=treatment, created_by=user, **{
                name: getattr(copy, name) for name in ('file', 'file_name', 'file_size', 'digest')})
