"""The cells of the files a page gives as comma-separated text (a report, a growth plan, a feed plan, an experiment's raw
data): what a cell may hold, in one place."""
import re

from .dbgrid import formula_safe

NUMBER = re.compile(r'-?[0-9]+(\.[0-9]+)?')


def guarded(value):
    """`value` as a cell may hold it: text a spreadsheet would run as a formula is marked (core.dbgrid.formula_safe), a plain
    number written as text is not: "-120.0" is the kilos of a counting error, and marked it is no number any more (HRP-13)."""
    if not isinstance(value, str) or NUMBER.fullmatch(value):
        return value
    return formula_safe(value)
