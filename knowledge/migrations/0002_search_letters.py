"""The library's search vectors fold their letters as every search of the farm does (core/find.py; audit COM-3, COM-8); a
page's holds the words whole that a line's end breaks (COM-C1), and of a page longer than PostgreSQL keeps in one vector the
beginning (COM-7).

A generated column cannot be altered: each is dropped with its index and made again, worked out by the database from the
texts, which do not change. The table is locked meanwhile (measured in README, Knowledge). The expressions are written out
here as they were on this day; the models' are knowledge/models/common.py."""
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import migrations, models

FOLDED = "lower(translate(normalize((%(expressions)s)::text, NFKC), 'İIı\u0307', 'iii'))"
WHOLE = r"regexp_replace(%(expressions)s, '[-\u2010\u00AD][[:space:]]*\n[[:space:]]*([[:alpha:]])', '\1', 'g')"


def text(expression, template):
    return models.Func(expression, template=template, output_field=models.TextField())


def weighted(*fields):
    found = None
    for name, weight in fields:
        vector = SearchVector(text(name, FOLDED), config='simple', weight=weight)
        found = vector if found is None else found + vector
    return found


def page():
    searched = text(text('text', FOLDED), 'left(%(expressions)s, 200000)')
    whole = models.Func(SearchVector(text(searched, WHOLE), config='simple'), function='strip',
                        output_field=SearchVectorField())
    return models.Func(SearchVector(searched, config='simple', weight='D'), whole, template='(%(expressions)s)',
                       arg_joiner=' || ', output_field=SearchVectorField())


def made_again(model, index, expression):
    return [
        migrations.RemoveIndex(model, index),
        migrations.RemoveField(model, 'search_vector'),
        migrations.AddField(model, 'search_vector', models.GeneratedField(
            expression=expression, output_field=SearchVectorField(), db_persist=True, verbose_name='Search vector')),
        migrations.AddIndex(model, GinIndex(fields=['search_vector'], name=index)),
    ]


class Migration(migrations.Migration):

    dependencies = [
        ('knowledge', '0001_knowledge'),
    ]

    operations = [
        *made_again('document', 'ix_documents_search',
                    weighted(('title', 'A'), ('authors', 'B'), ('abstract', 'C'), ('venue', 'D'))),
        *made_again('documentpage', 'ix_document_pages_search', page()),
        *made_again('knowledgeentry', 'ix_knowledge_entries_search',
                    weighted(('statement', 'A'), ('quote', 'B'), ('section', 'C'), ('citation', 'C'), ('expert', 'D'))),
    ]
