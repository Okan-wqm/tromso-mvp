"""The texts the product itself writes into the farm's rows (the ready weight source, the notes of the starting handling rules, the
questions for the authorities, the sampling points a new unit starts with), said in the reader's language: one rule, for every page.

The row holds the English the product wrote, for good. While a field is still word for word a text the product writes into it, a
page says it through the catalogs; once the farm has changed it, it is the farm's own words, shown as typed in every language.
Nothing marks a row: the text itself is asked, so a row changed and put back is the product's again.

Which texts those are is not written twice: settings.SEEDED_WORDS (config/seeded.py) reads them from the seeds, the migrations' own
constants and the code that makes a unit's points. `core.catalogs` takes them into the catalogs from there, and
core/tests_seeded.py walks the rows of a new database, so a seed nobody named or translated fails.

- `said(record, name)`: the text of a field as a page says it; a model names its own with `shown_name = seeded.shown('name')`;
- `words(model, name, text)`: the same of a text already read. The product's words come as a `core.sentences.Sentence`, so a
  sentence of parts that holds them keeps them as a word, not as a name: an alarm says "T-01 · Middle" in its reader's language;
- `stored(model, name, text, held)`: what an edit form saves: a text typed as the product's `held` one is said, in any of the
  languages, is that text, so a save in Turkish stores no translation (TabbedForm);
- `matching(model, query, fields)`: a search finds the row by the words its reader sees (Resource.search);
- `logged(field, text)`: a value of the activity log, where its field is known (AuditLog.shown_changes).

What stays as the product wrote it, in every language: names of laws and authorities, the authorities' own Norwegian categories,
codes, and the files for other programs, which keep what the database holds."""
import functools

from django.conf import settings
from django.db.models import Q
from django.utils import translation
from django.utils.module_loading import import_string
from django.utils.translation import gettext

from .find import matches
from .sentences import again


@functools.cache
def seeds():
    """{model label: {field: (text, ...)}}: what the product writes, by where it writes it."""
    return import_string(settings.SEEDED_WORDS)()


def texts():
    """Every text, for the catalogs."""
    return sorted({text for fields in seeds().values() for found in fields.values() for text in found})


def fields(model):
    """The fields of `model` the product writes texts into."""
    return seeds().get(model._meta.label, {}).keys()


def _of(model, name):
    return seeds().get(model._meta.label, {}).get(name, ())


def words(model, name, text):
    """`text` of the field `name` of `model` in the active language while it is the product's, else as it is."""
    return again({'msgid': text}) if isinstance(text, str) and text in _of(model, name) else text


def said(record, name):
    return words(type(record), name, getattr(record, name))


def shown(name):
    """The property of a model that says its field `name`: `shown_name = seeded.shown('name')`."""
    return property(lambda record: said(record, name), doc=f'`{name}` as a page says it (core.seeded).')


def stored(model, name, text, held):
    """What an edit form that showed the field saves of `text`, typed over the `held` one: the held text while it is still what it
    says in one of the product's languages (the person's, or the one they had when the page was drawn), else what was typed."""
    if held not in _of(model, name):
        return text
    for language, _label in settings.LANGUAGES:
        with translation.override(language):
            if text == gettext(held):
                return held
    return text


def _field_at(model, path):
    """(model, field name) a search field's path ends at: 'point__name' of a binding is a sampling point's name."""
    *links, name = path.split('__')
    for link in links:
        model = model._meta.get_field(link).related_model
    return model, name


def matching(model, query, fields):
    """The condition "one of `fields` is a text of the product whose words in the active language hold `query`"; the stored text
    itself is the search's own business (core.find.matching)."""
    found = Q()
    for path in fields:
        named = [text for text in _of(*_field_at(model, path)) if gettext(text) != text and matches(query, gettext(text))]
        if named:
            found |= Q(**{f'{path}__in': named})
    return found


def logged(field, text):
    """A value of the log whose field is `field`, the text of the field itself or the name of the record it points at ("Shift, night
    or weekend work (SHIFT38)", the code after it): in the active language while it is the product's. The log keeps it in English."""
    if field is None or not isinstance(text, str):
        return text
    if field.related_model is None:
        return words(field.model, field.name, text)
    name, bracket, code = text.partition(' (')
    return words(field.related_model, 'name', name) + bracket + code
