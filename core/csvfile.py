"""The cells of the files a page gives as comma-separated text (a report, a growth plan, a feed plan, an experiment's raw
data): what a cell may hold, in one place, and the two files a page gives of the same rows, a program's and a spreadsheet's."""
import csv
import io
import itertools
import re
from decimal import Decimal

from django.http import HttpResponse, StreamingHttpResponse
from django.utils import formats
from django.utils.http import content_disposition_header

from .dbgrid import formula_safe

NUMBER = re.compile(r'-?[0-9]+(\.[0-9]+)?')


def guarded(value):
    """`value` as a cell may hold it: text a spreadsheet would run as a formula is marked (core.dbgrid.formula_safe), a plain
    number written as text is not: "-120.0" is the kilos of a counting error, and marked it is no number any more (HRP-13)."""
    if not isinstance(value, str) or NUMBER.fullmatch(value):
        return value
    return formula_safe(value)


class Echo:
    """The 'file' a csv writer writes to: it hands each line back instead of keeping it."""

    def write(self, line):
        return line


def csv_lines(rows, end='\r\n'):
    """The lines of a long file, one at a time as they are sent (a table's export, an experiment's raw data), each ending in
    `end`."""
    writer = csv.writer(Echo(), lineterminator=end)
    yield '\ufeff'   # the byte order mark Excel needs to read the UTF-8 (æ, ø, å)
    for row in rows:
        yield writer.writerow(row)


class Name(str):
    """A cell that names something (an organisation number, a unit's number): never a figure, whatever its digits say."""


PART = 2000         # the rows of a long file written and sent at a time


def answer(rows, name, excel=False, long=False):
    """`rows`, the header first, as the file `name`.csv a page answers with: a program's (a comma between the cells, a decimal
    point, whatever the reader's language), or the one to open in a spreadsheet (`for_excel`), `name`-excel.csv. `long`: a
    file that grows with the farm's years, sent as it is read, a part of some rows at a time. Its first part is made before
    the answer is, so what goes wrong with the reading is an error page, and the language is the reader's; `rows` must
    come from one statement (`.iterator()`), which sees one moment, by the seal's rules as they were when it began."""
    texts = _texts(rows, excel)
    content_type = 'text/csv; charset=utf-8'
    if long:
        first = next(texts)
        response = StreamingHttpResponse(itertools.chain([first], texts), content_type=content_type)
    else:
        response = HttpResponse(''.join(texts), content_type=content_type)
    response['Content-Disposition'] = content_disposition_header(True, f'{name}-excel.csv' if excel else f'{name}.csv')
    return response


def _texts(rows, excel):
    """The file's text, PART rows at a time."""
    comma = excel and formats.get_format('DECIMAL_SEPARATOR') == ','
    out = io.StringIO()
    writer = csv.writer(out, delimiter=';' if comma else ',')
    if excel:
        out.write('\ufeff')
    rows = iter(rows)
    while True:
        part = list(itertools.islice(rows, PART))
        writer.writerows([_excel(cell, comma) if excel else guarded(cell) for cell in row] for row in part)
        yield out.getvalue()
        if len(part) < PART:
            return
        out.seek(0)
        out.truncate()


def for_excel(rows):
    """`rows` as the text of a file to open in a spreadsheet set to the reader's language (HRP-15): the byte order mark that
    has Excel read æ, ø and ı, and the cells apart and the decimals written as that language's spreadsheet reads them, a
    semicolon and a comma where the decimal sign is a comma. A program's file opened there made 12.5 a day in May, and in
    Turkish 2.125 two thousand. Days stay ISO, which every language's spreadsheet reads as a day."""
    return ''.join(_texts(rows, True))


def _excel(cell, comma):
    if isinstance(cell, Name):
        # a name of digits a spreadsheet would rewrite ("007", "1.10") is marked as text, as a formula is
        return f"'{cell}" if NUMBER.fullmatch(cell) and not re.fullmatch(r'0|[1-9][0-9]*', cell) else guarded(cell)
    if isinstance(cell, (float, Decimal)):
        cell = f'{Decimal(str(cell)):f}'
    if isinstance(cell, str) and NUMBER.fullmatch(cell):
        return cell.replace('.', ',') if comma else cell
    return guarded(cell)
