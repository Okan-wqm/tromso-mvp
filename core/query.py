"""What a page reads from its address (`?page=2`, `?before=…`, `?year=2026`): one rule for the numbers and the years
of every query parameter (F-006, F-176, F-120). A value that is not well formed, or lies outside what a page can show,
is taken as not given (None), so the page shows its default as it does for a stale link, and never fails: digits
Python's `str.isdigit()` takes but `int()` does not (², ٣), a number past the database's bigint, a year outside the
calendar. Days, moments and periods are core.dates' (`read_day`, `read_moment`, `read_period`, cross review F8), whose
calendar the years here keep."""
import re

from django import forms
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import QuerySet
from django.utils.functional import cached_property

from . import dates, numbers

LARGEST = 2 ** 63 - 1      # a bigint, the widest whole number a query compares with

_DIGITS = re.compile(r'[0-9]{1,19}')


def number(value, *, least=0, most=LARGEST):
    """The whole number written in ASCII digits, from `least` to `most`; None for anything else (a sign, a space,
    another script's digits, an exponent)."""
    if not isinstance(value, str) or not _DIGITS.fullmatch(value):
        return None
    found = int(value)
    return found if least <= found <= most else None


def ordered(rows):
    """The rows of a list in their own order, or else the model's (a filter that counts with a GROUP BY drops it: Django leaves
    Meta.ordering out of such queries), with the key last: rows that tie (two feedings of one time, a whole round saved in
    one moment) would else come in any order, another one at each reading, so that a row stood on two pages and another on
    none. A union, a part of a list, rows counted together and values told apart (`distinct`: the key beside them would tell
    every row apart again, and a page would say one value twice and leave another out) are in the order they came in."""
    made = rows.query
    if made.combinator or made.is_sliced or isinstance(made.group_by, tuple) or made.distinct and made.values_select:
        return rows
    order = [*(made.order_by or rows.model._meta.ordering)]
    return rows.order_by(*order, *([] if order and order[-1] in ('pk', '-pk', 'id', '-id') else ['pk']))


class Pages(Paginator):
    """The pages of a list; `more`: whether there are rows past them, which are not counted (AsFar)."""
    more = False


class AsFar(Pages):
    """The pages of the first `most` of a table's rows; `more`: there are others, not counted."""

    def __init__(self, rows, size, most):
        super().__init__(rows, size)
        self.most = most

    @cached_property
    def found(self):
        return self.object_list.order_by().values('pk')[:self.most + 1].count()

    @property
    def count(self):
        return min(self.found, self.most)

    @property
    def more(self):
        return self.found > self.most


def paged(rows, size, asked, most=None):
    """The page `asked` (the address's text, or a number) of a list's `rows`, `size` of them a page: the one way a list is
    cut, rows of the database `ordered` first. Anything else (a list in tree order) is in the order it came in. `most`: the
    pages end there and no row past it is counted (`AsFar`), for a table too long to ask of each row whether it is the person's."""
    rows = ordered(rows) if isinstance(rows, QuerySet) else rows
    return (Pages(rows, size) if most is None else AsFar(rows, size, most)).get_page(asked)


def year(value):
    """A year of the calendar core.dates reads."""
    return number(value, least=dates.FIRST.year, most=dates.LAST.year)


def named(value, offered, every):
    """(the record a list's filter names in the address, or None; what the filter offers, that record among them, a list).
    `offered`: the records the filter offers, often only those with a row on the list; `every`: all the person may see of the kind
    (a queryset or a manager). A record without a row stays chosen, and the list is empty and says so: dropped, a link to a tank that was
    never treated showed every tank's treatments, and so did the list once the last row of the tank chosen was voided. A
    value that names nothing is dropped, and so is a record hidden from the person: the managers do not find it either, so the
    two are told apart by nothing."""
    offered = list(offered)
    found = next((each for each in offered if str(each.pk) == value), None)
    if found is None and value:
        try:
            found = every.filter(pk=value).first()
        except (ValidationError, ValueError):           # no id at all
            pass
        if found is not None and str(found.pk) == value:
            offered.append(found)
        else:
            found = None
    return found, offered


def chosen(params, choices, every):
    """{key: the record the filter of that key names, or None} (`named`), for each key of `every`; `params` and `choices` are put right:
    a value that names nothing is '', and what a filter offers is a list with the record chosen in it."""
    found = {}
    for key, among in every.items():
        found[key], choices[key] = named(params[key], choices[key], among)
        if found[key] is None:
            params[key] = ''
    return found


def starting(form_class, params, names):
    """{field: value} a link's address starts a new form with (?unit=…&date=2026-11-06&planned_kg=1234.500): the fields
    `names` that `params` gives, a number and a date as such, read as an address writes them (a machine's text, never as
    a person types them: core.numbers), so their boxes show them the page's way and read them back the same. One that is
    not well formed is left out, as a stale link's is."""
    found = {}
    for name in names:
        text, field = params.get(name), form_class.base_fields[name]
        value = numbers.from_address(text) if isinstance(field, forms.IntegerField) \
            else dates.read_day(text) if isinstance(field, forms.DateField) else text
        if value is not None and value != '':
            found[name] = value
    return found
