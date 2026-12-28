"""What the library and the knowledge entries share: the topics, the languages, and how their text is made
searchable."""
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import models
from django.db.models import Func
from django.utils.translation import gettext_lazy as _

from core.find import folded

# Every stored text is analysed with PostgreSQL's `simple` configuration: lower case, every word kept as written,
# no stemming, whatever the language. The library holds English, Norwegian and Turkish texts, often several in
# one document (a Norwegian report with an English abstract), so no one language's stemmer suits a stored text;
# the stemming is done on the query side instead, in every language (knowledge.search). Its letters are folded first, as
# every search of the farm folds them (core.find): CO₂ is found by co2, SAĞLIK by sağlık and Balık by balik.
SEARCH_CONFIG = 'simple'
# How much of one page is searched. PostgreSQL keeps at most 1 MB in one vector; a page of print has 3,000 to 6,000
# characters, and the worst text measured (long Cyrillic words, each hyphenated and none twice) takes 4.4 bytes for each,
# so a page this long always fits. A longer one is a table or a poster printed as one page: it is stored and shown whole.
PAGE_SEARCHED = 200_000
# A word broken at a line's end (nephro-⏎calcinosis): the hyphen, or a soft one, the line's end and the next letter.
_BROKEN = r"regexp_replace(%(expressions)s, '[-\u2010\u00AD][[:space:]]*\n[[:space:]]*([[:alpha:]])', '\1', 'g')"


class Topic(models.TextChoices):
    """What a piece of knowledge is about. An AI agent that watches one part of the farm (the water, the
    purchasing) will read the entries of its topics."""
    WATER_QUALITY = 'water_quality', _('Water quality')
    FEEDING = 'feeding', _('Feeding')
    HEALTH = 'health', _('Health')
    GROWTH = 'growth', _('Growth')
    WELFARE = 'welfare', _('Welfare')
    HARVEST = 'harvest', _('Harvest')
    PROCUREMENT = 'procurement', _('Procurement and logistics')
    EQUIPMENT = 'equipment', _('Equipment')
    REGULATION = 'regulation', _('Regulation')
    OTHER = 'other', _('Other')


class Language(models.TextChoices):
    """The language a document is written in (ISO 639-1)."""
    ENGLISH = 'en', _('English')
    NORWEGIAN = 'no', _('Norwegian')
    TURKISH = 'tr', _('Turkish')
    SWEDISH = 'sv', _('Swedish')
    DANISH = 'da', _('Danish')
    ICELANDIC = 'is', _('Icelandic')
    GERMAN = 'de', _('German')
    FRENCH = 'fr', _('French')
    SPANISH = 'es', _('Spanish')
    OTHER = 'other', _('Other language')


def search_vector(*weighted):
    """The search vector of a row: each (field, weight) analysed with SEARCH_CONFIG and weighted (A counts most,
    D least), for a GeneratedField, so the database keeps it in step with the text whatever writes the row."""
    vectors = [SearchVector(folded(name), config=SEARCH_CONFIG, weight=weight) for name, weight in weighted]
    combined = vectors[0]
    for vector in vectors[1:]:
        combined = combined + vector
    return combined


def page_vector(name):
    """The search vector of a page's text (PAGE_SEARCHED of it): its words as they stand, and beside them the words that a
    line's end breaks, whole. The second reading adds words without their places (strip), so it changes no rank."""
    text = Func(folded(name), template=f'left(%(expressions)s, {PAGE_SEARCHED})', output_field=models.TextField())
    whole = Func(text, template=_BROKEN, output_field=models.TextField())
    return Func(SearchVector(text, config=SEARCH_CONFIG, weight='D'),
                Func(SearchVector(whole, config=SEARCH_CONFIG), function='strip', output_field=SearchVectorField()),
                template='(%(expressions)s)', arg_joiner=' || ', output_field=SearchVectorField())


def topic_labels(values):
    """The labels of a record's topics, in the order of the topics."""
    return [Topic(value).label for value in values or []]
