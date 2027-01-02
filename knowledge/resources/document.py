from urllib.parse import quote

from django.contrib import messages
from django.db.models import Count, IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy as _, ngettext, pgettext

from core import audit, listprops as L
from core.crud import Resource, filter_by
from core.text import capfirst
from farm.models import Species
from farm.models.species import in_reading_order, with_linked_species

from .. import services
from ..forms import DocumentForm
from ..models import Document, KnowledgeEntry, TextStatus, Topic
from ..search import matching_pages, not_searched, plain, search_documents

# Of the documents a search could not look into, how many it names: the rest are counted.
SCANS_NAMED = 5


def entry_counts():
    """How many live knowledge entries cite each document, as a subquery (no GROUP BY over the search's columns)."""
    cited = (KnowledgeEntry.objects.filter(document=OuterRef('pk')).order_by().values('document')
             .annotate(count=Count('pk')).values('count'))
    return Coalesce(Subquery(cited, output_field=IntegerField()), Value(0))


def label(name):
    return capfirst(Document._meta.get_field(name).verbose_name)


class DocumentResource(Resource):
    """Company › Knowledge › Document library: the documents, searched by their words (knowledge.search), filtered by topic,
    species and year; a read page with the reference, the file and the entries taken from it."""

    model = Document
    form_class = DocumentForm
    name, plural = _('document'), _('documents')
    url_prefix = 'knowledge/library'
    list_template = 'knowledge/document_list.html'
    detail_template = 'knowledge/document_detail.html'
    icon = 'book-open'
    page_size = 50
    # The list in the new look (core/listprops.py), in the classic list's words (knowledge/document_list.html).
    search_placeholder = _('Search titles, authors, abstracts and the text of the PDFs')
    empty_text = _('An article, report, book or regulation the company relies on: its reference, its abstract and its PDF, '
                   'whose text is searched.')

    @classmethod
    def queryset(cls):
        return with_linked_species(Document.objects.all()).annotate(entry_count=entry_counts())

    @classmethod
    def search(cls, objects, query):
        return search_documents(objects, query)

    @classmethod
    def filter_list(cls, request, objects):
        chosen_topic = request.GET.get('topic', '')
        if chosen_topic not in Topic.values:
            chosen_topic = ''
        species = in_reading_order(Species.objects)
        years = [(year, year) for year in Document.objects.exclude(year=None).order_by('-year')
                 .values_list('year', flat=True).distinct()]

        def narrowed(documents):
            if chosen_topic:
                documents = documents.filter(topics__contains=[chosen_topic])
            documents, chosen_species = filter_by(request, documents, 'species', species, 'species')
            documents, chosen_year = filter_by(request, documents, 'year', years, 'year')
            return documents, chosen_species, chosen_year

        objects, chosen_species, chosen_year = narrowed(objects)
        return objects, {
            'topics': Topic.choices, 'chosen_topic': chosen_topic,
            'species_choices': species, 'chosen_species': chosen_species,
            'years': [year for year, _label in years], 'chosen_year': chosen_year,
            'unsearched': cls.unsearched(narrowed(cls.scoped(request, Document.objects.all()))[0])
            if request.GET.get('q', '').strip() else None,
        }

    @classmethod
    def unsearched(cls, documents):
        """What a search of `documents` could not look into (knowledge.search.not_searched): the sentence that says how many, and
        the first of them; None when it looked into all."""
        found = not_searched(documents)
        count = found.count()
        if not count:
            return None
        said = ngettext('The text of %(count)d document could not be searched: none was read from its PDF, as with a scan.',
                        'The text of %(count)d documents could not be searched: none was read from their PDFs, as with scans.',
                        count) % {'count': count}
        if count > SCANS_NAMED:
            said += ' ' + gettext('The first %(count)d by title:') % {'count': SCANS_NAMED}
        return {'text': said, 'named': list(found[:SCANS_NAMED])}

    @classmethod
    def list_filters(cls, view, context):
        return [
            L.choice('topic', _('Topic'), context['chosen_topic'], [('', _('All topics')), *context['topics']]),
            L.choice('species', pgettext('singular', 'Species'), context['chosen_species'],
                     [('', _('All species')), *((species.pk, species.shown_name) for species in context['species_choices'])]),
            L.choice('year', _('Year'), context['chosen_year'], [('', _('All years')), *((year, year) for year in context['years'])]),
        ]

    list_sorts = {'document': 'title', 'year': 'year', 'entries': 'entry_count'}

    @classmethod
    def list_rows(cls, view, objects, context):
        """Each document: its short title (its read page, the search kept), its citation and venue, the best page of a
        search with its passage (its words unmarked: text, not HTML), the year, topics, species, its PDF (pages and what
        reading its text gave) and how many entries cite it."""
        query = context.get('query', '')

        def title(document):
            href = reverse('knowledge:document_detail', args=[document.pk]) + (f'?q={quote(query)}' if query else '')
            cited = ' · '.join(part for part in (document.short_citation() if document.authors else '', document.venue) if part)
            hit = ''
            if getattr(document, 'hit_text', ''):
                hit = f"{gettext('p. %(page)s') % {'page': document.hit_label or document.hit_page}} {plain(document.hit_text)}"
            # in a search the passage found is what the row is read for: it stands, the citation goes to the fold-out
            return L.cell(document.short_title(), href=href, strong=True, sub=[hit, cited], keep=1 if hit else None)

        def file(document):
            if not document.file:
                return L.cell('–')
            pages = (ngettext('%(count)s page', '%(count)s pages', document.page_count) % {'count': document.page_count}
                     if document.page_count else '')
            return L.cell('PDF', href=reverse('knowledge:document_file', args=[document.pk]),
                          sub=[' · '.join(part for part in (pages, str(document.get_text_status_display())) if part)])

        unsearched, notices = context.get('unsearched'), []
        if unsearched:
            first, *others = [(view.url('detail', document.pk), document.short_title()) for document in unsearched['named']]
            notices.append(L.notice('unsearched', 'info', unsearched['text'], first, others))
        return {
            'notices': notices,
            'columns': [L.column('document', _('Document')), L.column('year', _('Year')), L.column('topics', _('Topics')),
                        L.column('species', pgettext('plural', 'Species')), L.column('file', _('File')),
                        L.column('entries', _('Entries'), numeric=True)],
            'rows': [L.row(document.pk, {
                'document': title(document),
                'year': L.cell(document.year or '–'),
                'topics': L.cell(', '.join(str(each) for each in document.topic_labels()) or '–'),
                'species': L.cell(document.species_names() or '–'),
                'file': file(document),
                'entries': L.cell(document.entry_count),
            }, L.edit_delete(view, context, document, document.short_title())) for document in objects],
        }

    @classmethod
    def detail_extras(cls, request, document):
        query = request.GET.get('q', '').strip()
        user = request.user
        return {
            'query': query,
            'matches': matching_pages(document, query) if query and document.page_count else [],
            'can_read_entries': user.has_perm('knowledge.view_knowledgeentry'),
            'entries': document.entries.select_related('reviewed_by'),
            'add_entry_url': (f"{reverse('knowledge:knowledgeentry_create')}?document={document.pk}"
                              if user.has_perm('knowledge.add_knowledgeentry') else ''),
        }

    @classmethod
    def snapshot(cls, document):
        """The form's fields, the file by its own name (not the storage's), and what reading its text gave; never
        the text itself. Where each upload is stored (`Stored file`) is kept as a private value (audit.private): another
        PDF of the same name and pages put in its place is a change the log shows (core/tests_logged_fields.py), and the
        stored name, which no one is shown, stays unsaid, as does its digest."""
        values = super().snapshot(document)
        values[str(label('file'))] = document.file_name or None
        values[str(_('Stored file'))] = audit.private(document.file.name) if document.file else None
        values[str(label('text_status'))] = audit.message(TextStatus(document.text_status).label) if document.file else None
        values[str(label('page_count'))] = None if document.page_count is None else str(document.page_count)
        return values

    @classmethod
    def edited(cls, request, record, write, seen):
        """The entries that cite it are locked before it is: an edit of its file or reference takes their reviews back."""
        services.lock_cited(record)
        return write()

    @classmethod
    def after_save(cls, request, document, created):
        """Takes back the reviews of the entries that cite it when it became another source, and says so; says what reading
        a new file gave: a scan, or a file that could not be read, is worth knowing at once."""
        changed = getattr(document, 'source_changes', [])
        returned = services.source_changed(request.user, document, changed) if changed else 0
        if returned:
            messages.warning(request, ngettext(
                '%(count)d reviewed entry that cites it is a draft again, until it is reviewed anew.',
                '%(count)d reviewed entries that cite it are drafts again, until they are reviewed anew.',
                returned) % {'count': returned})
        if not getattr(document, 'text_read', False):
            return
        say = messages.success if document.text_status == TextStatus.EXTRACTED else messages.warning
        say(request, document.text_summary())
