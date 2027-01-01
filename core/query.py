"""What a page reads from its address (`?page=2`, `?before=…`, `?year=2026`): one rule for the numbers and the years
of every query parameter (F-006, F-176, F-120). A value that is not well formed, or lies outside what a page can show,
is taken as not given (None), so the page shows its default as it does for a stale link, and never fails: digits
Python's `str.isdigit()` takes but `int()` does not (², ٣), a number past the database's bigint, a year outside the
calendar. Days, moments and periods are core.dates' (`read_day`, `read_moment`, `read_period`, cross review F8), whose
calendar the years here keep."""
import re

from django import forms
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.core.paginator import Paginator
from django.db.models import Case, F, IntegerField, OrderBy, QuerySet, Value, When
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


class Sorting:
    """How a person asked for a list to be sorted by pressing a column's head: `?sort=name`, or `?sort=-name` the other way round.
    `values`: {the key of a column: what it is sorted by}, a field's path, an expression or an annotation's name (several in a tuple), or,
    for rows that are no queryset, a function of a row. Only what is in it is sorted by: the address can name no other field. Rows that
    tie keep the list's own order, rows without the value come last either way, and a field of choices goes by the order of the
    choices (draft, active, closed), not of their letters. A list whose order has a meaning (a tree, a ladder) gives no values."""
    PARAM = 'sort'

    def __init__(self, request, values):
        asked = request.GET.get(self.PARAM, '')
        self.request, self.values, self.down = request, values, asked.startswith('-')
        self.key = key if (key := asked.removeprefix('-')) in values else None

    def applied(self, rows):
        if self.key is None:
            return rows
        if hasattr(rows, 'sorted_by'):          # rows worked out a page at a time from their records (hr's OnePage)
            return rows.sorted_by(self)
        value = self.values[self.key]
        if not isinstance(rows, QuerySet):
            read = value if callable(value) else lambda row: _of(row, value)
            found = [(read(row), row) for row in rows]
            return [*(row for _said, row in sorted((each for each in found if each[0] is not None), key=lambda each: each[0], reverse=self.down)),
                    *(row for said, row in found if said is None)]
        rows = ordered(rows)
        by = [self._by(rows, each) for each in (value if isinstance(value, tuple) else (value,))]
        return rows.order_by(*by, *(rows.query.order_by or rows.model._meta.ordering))

    def _by(self, rows, value):
        if isinstance(value, str):
            value = _said(rows, value) or _declared(rows.model, value) or F(value)
        elif isinstance(value, OrderBy):        # one of a list's own expressions (hr.names.by_name)
            value = value.expression
        return value.desc(nulls_last=True) if self.down else value.asc(nulls_last=True)

    @property
    def kept(self):
        """The sorting as the pages of the list keep it in their address."""
        return {self.PARAM: f"{'-' if self.down else ''}{self.key}"} if self.key else {}

    def _address(self, value):
        left = self.request.GET.copy()
        for name in (self.PARAM, 'page', 'ui'):
            left.pop(name, None)
        if value:
            left[self.PARAM] = value
        return f'?{left.urlencode()}'

    def head(self, key):
        """What the head of the column `key` is: {'href': the next press (up, down, the list's own order), 'direction': as it is now};
        None for a column that is not sorted by."""
        if key not in self.values:
            return None
        now = None if key != self.key else 'descending' if self.down else 'ascending'
        return {'href': self._address({None: key, 'ascending': f'-{key}', 'descending': ''}[now]), 'direction': now}

    def choice(self, columns):
        """The same as a choice, for a phone, whose cards have no heads; None when nothing can be sorted by."""
        from django.utils.translation import gettext as _
        named = [(each['key'], each['label']) for each in columns if each['key'] in self.values]
        if not named:
            return None
        options = [('', _('The usual order')), *((f'{way}{key}', f'{label} {arrow}') for key, label in named for way, arrow in (('', '↑'), ('-', '↓')))]
        return {'name': self.PARAM, 'label': _('Sort by'), 'value': (f"{'-' if self.down else ''}{self.key}" if self.key else ''),
                'options': [{'value': value, 'label': label} for value, label in options]}


def _of(row, path):
    """What a record that is in no queryset any more is sorted by: the value at `path`, a field of choices by their order, text
    whatever its case; None for none."""
    if isinstance(path, tuple):
        found = [_of(row, each) for each in path]
        return None if found[0] is None else tuple((each is None, each) for each in found)
    *way, name = path.split('__')
    for each in way:
        row = getattr(row, each) if row is not None else None
    value = getattr(row, name, None) if row is not None else None
    try:
        order = [each for each, _label in row._meta.get_field(name).flatchoices]
    except (AttributeError, FieldDoesNotExist):
        order = []
    if value in order:
        return order.index(value)
    return None if value in (None, '') else value.casefold() if isinstance(value, str) else value


def _said(rows, path):
    """A day of a standing row (an assignment) that is withheld from whoever is looking (core.sealing.withheld_days) is no day to sort
    by either: its row comes last with those that have none, for its place among the others would tell the day it does not say. None
    for any other field, and for a person from whom nothing is hidden."""
    from . import sealing
    seal = sealing.seal_of(rows.model)
    if seal is None or not seal.standing or path not in seal.day or not sealing.hidden_cells(rows.model):
        return None
    return Case(When(pk__in=[row.pk for row in rows if path in sealing.withheld_days(row)], then=None), default=F(path))


def _declared(model, path):
    """A field of choices in the order its choices are declared in, as an expression; None for any other field."""
    for name in path.split('__'):
        try:
            field = model._meta.get_field(name)
        except (FieldDoesNotExist, AttributeError):         # an annotation, a lookup in a JSON value
            return None
        model = field.related_model
    if not field.flatchoices:
        return None
    return Case(*(When(**{path: value}, then=Value(at)) for at, (value, _label) in enumerate(field.flatchoices)),
                output_field=IntegerField())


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
