"""Small and large letters in the person's language. Python's str.lower() follows no language: the Turkish dotted capital İ becomes
"i̇" (an i with a combining dot above) and the dotless capital I an i with a dot, so a translated word put in the middle
of a sentence reads wrong in Turkish (F-160). `lower` is the one way the app lowers a translated word, `capfirst` the one
way it begins a line with one; templates get both by the same names (core/templatetags/wording.py). `alphabetical` orders
translated words as the person's alphabet does."""
from django.utils import translation
from django.utils.functional import keep_lazy_text
from django.utils.translation import gettext as _

# The languages whose capital I and İ lower to ı and i (Turkish, and Azerbaijani which writes them alike).
DOTTED = {'tr', 'az'}
# The alphabets whose order is not that of the letters' code points.
ALPHABETS = {'tr': 'abcçdefgğhıijklmnoöpqrsştuüvwxyz', 'nb': 'abcdefghijklmnopqrstuvwxyzæøå'}


def lower(text, language=None):
    """`text` in lower case as `language` (default: the active one) writes it."""
    text = str(text)
    language = (language or translation.get_language() or '').split('-')[0]
    if language in DOTTED:
        text = text.replace('İ', 'i').replace('I', 'ı')
    return text.lower()


@keep_lazy_text
def capfirst(text):
    """`text` with its first letter large, as the active language writes it: the Turkish i is a large İ, where Django's own
    capfirst writes 'Ilaç'. The one way the app begins a line with a translated word."""
    text = str(text or '')
    return _upper(text[:1]) + text[1:]


def alphabetical(text):
    """The key that sorts a list of translated words as the active language's alphabet does: ç after c, å after ø."""
    alphabet = ALPHABETS.get((translation.get_language() or '').split('-')[0], '')
    return [(alphabet.find(letter), letter) for letter in lower(text)]


def first_named(names, count):
    """The first of them as a sentence names them, and how many more of the `count` there are: "T-01, T-02 and 7 more"."""
    more = count - len(names)
    return ', '.join([*names, *([_('and %(more)s more') % {'more': more}] if more > 0 else [])])


def upper(text):
    """`text` in large letters as the active language writes it (the initials of a name)."""
    return _upper(str(text))


def _upper(text):
    if (translation.get_language() or '').split('-')[0] in DOTTED:
        text = text.replace('i', 'İ')
    return text.upper()
