"""A sentence the product writes and keeps, made of parts, so it can be said again in any language: an alarm opens in
English at three at night and is read in Norwegian on the phone and in Turkish on the page.

What is kept is the activity log's own form of a word (`{'msgid', 'context'}`, core.audit.message), with the values the
sentence holds `with` it, each as what it is: a name, a place or a unit as it stands, a count as a number, a figure as
`{'number': '5.80'}` (said with the language's decimal sign and the decimals it was written with), a count of many as
`{'many': 50000}` (its digits grouped as the language groups them), an age as `{'age': [3,
'hour']}`, and a word or a sentence inside it in this same form, as deep as it goes. A sentence of no values has an empty
`with`: that tells it from a word. Nothing is kept that the sentence does not say, so words that leave a value out leave it
out of what is kept too.

`say(words, **values)` builds one and `again(made_of)` says a kept one in the language in force; both give a `Sentence`: a
str that knows what it is made of, so a function that told a page its words tells an alarm its parts by the same answer.
Only the whole Sentence knows them: `str()` of it, a slice and an f-string around it are plain words."""
from decimal import Decimal

from django.conf import settings
from django.utils import formats, translation
from django.utils.functional import Promise
from django.utils.html import avoid_wrapping
from django.utils.timesince import TIME_STRINGS, timesince
from django.utils.translation import gettext, pgettext

from .text import lower


class Sentence(str):
    """Words in the language they were said in, and what they are made of (`made_of`, what is kept)."""

    def __new__(cls, words, made_of=None):
        found = super().__new__(cls, words)
        found.made_of = made_of
        return found


def context_of(text):
    """What a label says it is a word of (`pgettext_lazy('leave status', 'Approved')`: a leave's status), None for a plain one.
    Read from the lazy label itself: words already made of it (`str`, `get_status_display()`) no longer know."""
    if not isinstance(text, Promise):
        return None
    made_by, args, named = text.__reduce__()[1][:3]
    return (args[0] if args else named['context']) if made_by is pgettext else None


def _word(text):
    """A label or a text to translate, as it is kept: its msgid, with its context when it has one."""
    context = context_of(text)
    with translation.override(settings.LANGUAGE_CODE):
        return {'msgid': str(text), **({'context': context} if context else {})}


def _kept(value):
    """A value of a sentence as it is kept: a label (lazy) is a word, a plain text a name."""
    if isinstance(value, Sentence):
        return value.made_of
    if isinstance(value, Promise):
        return _word(value)
    if isinstance(value, (Decimal, float)):
        return {'number': format(Decimal(str(value)), 'f')}
    return value if isinstance(value, int) else str(value)


def say(words, **values):
    """`words` (the label itself, lazy, with its %(name)s) filled with `values`, in the language in force. Words of
    placeholders and signs alone ('%(place)s: %(what)s') are given as they are: no language writes them otherwise."""
    return again({**_word(words), 'with': {name: _kept(value) for name, value in values.items()}})


def small(words):
    """A label inside a sentence, in lower case as the language writes it (core.text.lower)."""
    return again({**_word(words), 'small': True})


def joined(by, parts):
    """The parts one after another with `by` between them."""
    names = [f'part{place}' for place in range(len(parts))]
    return say(by.join(f'%({name})s' for name in names), **dict(zip(names, parts)))


def many(count):
    """A count that can be long, a sentence of its own: 50,000 fish, 50 000 fisk."""
    return again({'many': int(count)})


def age(since, until):
    """How old something was at `until`, as Django's timesince says it in one unit: '3 hours'."""
    with translation.override(settings.LANGUAGE_CODE):
        count, unit = timesince(since, until, depth=1).split('\xa0')
    return again({'age': [int(count), unit.removesuffix('s')]})


def again(made_of):
    """What is kept of a sentence, or of a value in one, said in the language in force."""
    if not isinstance(made_of, dict):                      # a name, a place, a unit, a count: the same in every language
        return made_of
    if 'number' in made_of:
        words = formats.number_format(made_of['number'])
    elif 'many' in made_of:
        words = formats.number_format(made_of['many'], 0, use_l10n=True, force_grouping=True)
    elif 'age' in made_of:
        count, unit = made_of['age']
        words = avoid_wrapping(TIME_STRINGS[unit] % {'num': count})
    else:
        msgid, context = made_of['msgid'], made_of.get('context')                 # names: the extraction reads literals
        words = pgettext(context, msgid) if context else gettext(msgid)
        if made_of.get('with'):
            words = words % {name: again(value) for name, value in made_of['with'].items()}
        if made_of.get('small'):
            words = lower(words)
    return Sentence(words, made_of)
