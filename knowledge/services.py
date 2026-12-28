"""The library's writes besides its tabs (core.crud): the review of a knowledge entry. Rules live here, never in a view
(the data-layering audit, L-1): who may (asked here, core.access.require), the row locked, the version the reviewer read,
the change logged like an edit."""
from django.db import transaction
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _

from core import access, atomic, audit
from core.crud import Crossed
from core.models import AuditLog

from .models import Document, EntryStatus, KnowledgeEntry


class SourceChanged(Crossed):
    """The document an entry cites changed since the reviewer read them."""


def review(user, pk, status, version, source_version=None):
    """Marks the entry reviewed by `user`, now (status reviewed), or takes it back to draft (status draft). Crossed when
    it changed since the person read it (`version`), SourceChanged when the document it cites did (`source_version`, None
    when the page did not say): a review covers the words and the source the reviewer saw. KnowledgeEntry.DoesNotExist for
    a deleted or unknown one. Returns the entry."""
    from .resources import KnowledgeEntryResource as resource
    access.require(user, resource.perm('change'))
    if status not in EntryStatus.values:
        raise ValueError(f'Not a status of a knowledge entry: {status!r}.')
    with transaction.atomic():
        entry = KnowledgeEntry.objects.select_for_update().get(pk=pk)
        if str(version) != str(entry.version):
            raise Crossed
        if status == EntryStatus.REVIEWED and entry.document_id and source_version is not None:
            # the entry before the document, as an edit of the document locks them (`cited`)
            document = Document.all_objects.select_for_update(no_key=True).get(pk=entry.document_id)
            if str(source_version) != str(document.version):
                raise SourceChanged
        before = resource.recorded(entry)
        if status == EntryStatus.REVIEWED:
            entry.review(user)
        else:
            entry.return_to_draft()
        entry.version += 1
        entry.updated_by = user
        entry.save()
        audit.record_update(user, entry, before, resource.recorded(entry), entity_type=resource.entity_type())
    return entry


def lock_cited(document):
    """Locks the entries that cite `document`, before the document itself (core.softdelete's lock order: what points at a
    record before the record), for an edit of the document that may undo their review. Inside the caller's transaction."""
    return list(KnowledgeEntry.all_objects.select_for_update(of=('self',)).filter(document=document).order_by('pk')
                .values_list('pk', flat=True))


def source_changed(user, document, changed):
    """The document is another source than the one the reviewers of its entries read: its file changed, or the DOI, the
    authors or the year of its reference (`changed`: their names, DocumentForm.source_changes). Its reviewed entries are
    drafts again, each logged with why: a review vouches for the statement and its source, and AI agents act on reviewed
    entries only (12b-G10). A deleted entry too, so a restore does not bring back a review of the source it had. Returns
    how many live entries it took back. Inside the transaction that saves the document."""
    from .resources import KnowledgeEntryResource as resource
    atomic.required('knowledge.services.source_changed')
    fields = [Document._meta.get_field(name) for name in changed]
    live = 0
    for entry in (KnowledgeEntry.all_objects.select_for_update(of=('self',))
                  .filter(document=document, status=EntryStatus.REVIEWED).order_by('pk')):
        before = resource.recorded(entry)
        entry.return_to_draft()
        entry.version += 1
        entry.updated_by = user
        entry.save()
        with audit.source_language():
            why = {str(_('Reason')): [None, audit.message(_('The document it cites changed'))],
                   str(_('Changed in the document')): [None, [audit.message(capfirst(field.verbose_name)) for field in fields]]}
            audit.record(user, AuditLog.Action.UPDATE, entry, {**audit.diff(before, resource.recorded(entry)), **why},
                         entity_type=resource.entity_type())
        live += not entry.is_deleted
    return live
