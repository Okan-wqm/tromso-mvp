import uuid

from django.contrib import messages
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_lazy as _, pgettext

from core import audit, formpanels, listprops as L
from core.dates import company_zone
from core.crud import Resource, filter_by
from core.text import capfirst
from farm.models import Species
from farm.models.species import in_reading_order, with_linked_species

from .. import checking, words
from ..forms import KnowledgeEntryForm
from ..models import Document, KnowledgeEntry, SourceKind, Topic
from ..search import search_entries

REVIEW_FIELDS = ('status', 'reviewed_by', 'reviewed_at')


class KnowledgeEntryResource(Resource):
    """Company › Knowledge › Knowledge entries: what the company knows, each with its source; searched by its words
    and its document's (knowledge.search), filtered by topic, species, status and kind of source; a read page with
    the source and the review."""

    model = KnowledgeEntry
    form_class = KnowledgeEntryForm
    name, plural = _('knowledge entry'), _('knowledge entries')
    url_prefix = 'knowledge/entries'
    list_template = 'knowledge/entry_list.html'
    detail_template = 'knowledge/entry_detail.html'
    form_template = 'knowledge/entry_form.html'
    icon = 'lightbulb'
    page_size = 50
    # The list in the new look (core/listprops.py), in the classic list's words (knowledge/entry_list.html).
    search_placeholder = _('Search the statements, quotes and sources')
    empty_text = _('A piece of knowledge in your own words, with its source: a document of the library, another published '
                   'source, or an expert’s or your own observation.')

    @classmethod
    def next_panels(cls, view, form, entry, extra):
        """knowledge/entry_form.html in the new look: an existing entry's Review tab (knowledge/_review.html), its status
        and, for a person who may edit entries, the buttons that mark it reviewed or take it back to draft."""
        if entry is None:
            return []
        reviewed = entry.status == 'reviewed'
        state = formpanels.status(
            {'kind': 'ok' if reviewed else 'neutral', 'text': str(entry.get_status_display())},
            words.reviewed_by(entry) if reviewed else words.NOT_REVIEWED_YET_AI_AGENTS_WILL)
        blocks = [state]
        if cls.allows('change') and view.request.user.has_perm(cls.perm('change')):
            action = reverse('knowledge:entry_review', args=[entry.pk])
            source = [('source_version', entry.document.version)] if entry.document_id else []
            if reviewed:
                blocks.append(formpanels.post(action, words.BACK_TO_DRAFT, [('version', entry.version), ('status', 'draft')]))
            blocks += [formpanels.post(action, words.REVIEW_IT_AGAIN if reviewed else words.MARK_AS_REVIEWED,
                                       [('version', entry.version), ('status', 'reviewed'), *source], primary=True),
                       formpanels.help_text(words.REVIEWING_SAYS_THE_STATEMENT_AND_ITS)]
        return [formpanels.panel('review', words.REVIEW, blocks)]

    @classmethod
    def queryset(cls):
        return with_linked_species(KnowledgeEntry.objects.select_related('document', 'reviewed_by', 'created_by'))

    @classmethod
    def search(cls, objects, query):
        return search_entries(objects, query)

    @classmethod
    def form(cls, request, *args, **kwargs):
        """A new entry opened from a document's page (?document=) starts with that document as its source."""
        chosen = request.GET.get('document', '')
        if not args and 'instance' not in kwargs and 'draft' not in kwargs and chosen:
            document = Document.objects.filter(pk=chosen).first() if _is_uuid(chosen) else None
            if document is not None:
                kwargs['initial'] = {'source_kind': SourceKind.DOCUMENT, 'document': document.pk}
        return cls.form_class(*args, **kwargs)

    @classmethod
    def filter_list(cls, request, objects):
        chosen_topic = request.GET.get('topic', '')
        if chosen_topic in Topic.values:
            objects = objects.filter(topics__contains=[chosen_topic])
        else:
            chosen_topic = ''
        species = in_reading_order(Species.objects)
        objects, chosen_species = filter_by(request, objects, 'species', species, 'species')
        objects, chosen_status = filter_by(request, objects, 'status', KnowledgeEntry.Status.choices, 'status')
        objects, chosen_source = filter_by(request, objects, 'source', SourceKind.choices, 'source_kind')
        return objects, {
            'topics': Topic.choices, 'chosen_topic': chosen_topic,
            'species_choices': species, 'chosen_species': chosen_species,
            'statuses': KnowledgeEntry.Status.choices, 'chosen_status': chosen_status,
            'sources': SourceKind.choices, 'chosen_source': chosen_source,
        }

    @classmethod
    def list_filters(cls, view, context):
        return [
            L.choice('topic', _('Topic'), context['chosen_topic'], [('', _('All topics')), *context['topics']]),
            L.choice('species', pgettext('singular', 'Species'), context['chosen_species'],
                     [('', _('All species')), *((species.pk, species.shown_name) for species in context['species_choices'])]),
            L.choice('source', _('Source'), context['chosen_source'], [('', _('All sources')), *context['sources']]),
            L.choice('status', _('Status'), context['chosen_status'], [('', _('All statuses')), *context['statuses']]),
        ]

    list_sorts = {'source': 'source_kind', 'status': 'status'}

    @classmethod
    def list_rows(cls, view, objects, context):
        """Each entry: its statement (its read page) with who added it and when, its topics, species, its source and the
        kind of it, and its review (the status as its chip, who reviewed it); Edit and Delete for who may."""
        def added(entry):
            when = formats.date_format(timezone.localtime(entry.created_at, company_zone()), 'DATE_FORMAT')
            return gettext('Added by %(who)s, %(when)s') % {'who': entry.created_by or '–', 'when': when}

        def actions(entry):
            found = []
            if context.get('can_change'):
                found.append(L.link(view.url('edit', entry.pk), gettext('Edit the entry'), 'pencil'))
            if context.get('can_delete'):
                found.append(L.link(view.url('delete', entry.pk), gettext('Delete the entry'), 'trash', danger=True))
            return found

        return {
            'columns': [L.column('statement', _('Statement')), L.column('topics', _('Topics')),
                        L.column('species', pgettext('plural', 'Species')), L.column('source', _('Source')),
                        L.column('status', _('Status'))],
            'rows': [L.row(entry.pk, {
                'statement': L.cell(entry, href=view.url('detail', entry.pk), strong=True, sub=[added(entry)]),
                'topics': L.cell(', '.join(str(each) for each in entry.topic_labels())),
                'species': L.cell(entry.species_names() or '–'),
                'source': L.cell(entry.source_label(), sub=[entry.get_source_kind_display()]),
                'status': L.cell(chip=L.chip(L.BADGE_CHIP.get(entry.status, 'neutral'), entry.get_status_display()),
                                  sub=[entry.reviewed_by or '']),
            }, actions(entry)) for entry in objects],
        }

    @classmethod
    def detail_extras(cls, request, entry):
        return {
            'can_review': request.user.has_perm('knowledge.change_knowledgeentry'),
            'review_url': reverse('knowledge:entry_review', args=[entry.pk]),
            'can_read_library': request.user.has_perm('knowledge.view_document'),
            'quote_place': checking.quote_place(entry),
        }

    @classmethod
    def snapshot(cls, entry):
        """The form's fields, and the review: its status, who reviewed it and when."""
        values = super().snapshot(entry)
        values.update(audit.snapshot(entry, REVIEW_FIELDS))
        label = str(capfirst(KnowledgeEntry._meta.get_field('reviewed_at').verbose_name))
        values[label] = entry.reviewed_at.isoformat(timespec='seconds') if entry.reviewed_at else None
        return values

    @classmethod
    def after_save(cls, request, entry, created):
        if getattr(entry, 'returned_to_draft', False):
            messages.warning(request, gettext('It was reviewed; after this change it is a draft again, until it is '
                                              'reviewed anew.'))
        for doubt in checking.doubts(entry):
            messages.warning(request, doubt)


def _is_uuid(text):
    try:
        uuid.UUID(text)
    except ValueError:
        return False
    return True
