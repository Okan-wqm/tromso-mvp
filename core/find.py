"""What a search counts as the same letters (FAC-4, COM-3, COM-8): one rule for every search box, in the database and in
Python, held equal by core/tests_find.py.

Capitals and small letters are the same, as they were; and İ, I, ı and i are one letter, whatever language typed them
(PostgreSQL and Python each lower the Turkish İ and I their own way, so İzmir was not found by izmir or IZMIR); a letter
written in two parts (Å as A and a ring, as a Mac writes a file's name) or in another form (the ₂ of CO₂) is the letter it
stands for. Other marks count: cift does not find çift.

- `matching(query, *fields)`: the condition "one of these text fields holds `query`", for a queryset's filter;
- `matches(query, *texts)`: the same of texts already read;
- `fold(text)` and `folded(expression)`: the text the two compare, in Python and in SQL. Every function in `folded` is
  immutable, so it may stand in a generated column or an index; it is a plain Func, so a migration keeps it as it was.

The knowledge library has its own full-text search (knowledge/search.py); an address compares as Django compares one."""
import unicodedata
from functools import reduce
from operator import or_

from django.db.models import CharField, Func, Q, TextField
from django.db.models.lookups import IContains

_DOT = '\u0307'            # what is left of İ in a lower case that follows no language: an i and a dot above it
_ONE_I = str.maketrans('İIıΣ', 'iiiσ', _DOT)       # Σ: Python lowers one at a word's end to ς, PostgreSQL never
_FOLDED = f"lower(translate(normalize(({{}})::text, NFKC), 'İIı{_DOT}', 'iii'))"


def fold(text):
    """The letters of `text` a search compares."""
    return unicodedata.normalize('NFKC', str(text)).translate(_ONE_I).lower()


def folded(expression):
    """`fold` in SQL."""
    return Func(expression, template=_FOLDED.format('%(expressions)s'), output_field=TextField())


@CharField.register_lookup
@TextField.register_lookup
class Finds(IContains):
    """`<field>__finds=text`: the field holds the text, its letters folded; % and _ in the text are themselves."""
    lookup_name = 'finds'

    def get_prep_lookup(self):
        return fold(self.rhs)

    def process_lhs(self, compiler, connection, lhs=None):
        # text of ASCII alone, most of what is stored, needs no folding but its capitals'
        sql, params = super().process_lhs(compiler, connection, lhs)
        return (f'CASE WHEN octet_length({sql}) = char_length({sql}) THEN lower({sql}) ELSE {_FOLDED.format(sql)} END',
                (*params,) * 4)

    def get_rhs_op(self, connection, rhs):
        return f'LIKE {rhs}'


def matching(query, *fields):
    """The condition "one of `fields` holds `query`"."""
    return reduce(or_, (Q(**{f'{field}__finds': query}) for field in fields), Q())


def matches(query, *texts):
    """Whether one of `texts` holds `query`; an empty text holds nothing."""
    wanted = fold(query)
    return any(wanted in fold(text) for text in texts if text)
