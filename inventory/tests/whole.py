"""The store read from its counts (`read.folds_since`) held against its whole book, feeding by feeding (`read.folds`): what
the one says otherwise than the other. Every store test ends with it (helpers.StoreTestCase)."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from .. import read

ZERO = Decimal(0)


def _said(book, first, sites, days):
    """What a book says from `first` ({site id: day}, or None: ever) on, as {what: figure}, a figure of nothing left out."""
    def asked(site, day):
        return first is None or day >= first[site]
    said = defaultdict(lambda: ZERO)
    for bucket in book.segments:
        site = book.places[bucket[0]].site
        for day in days:
            if asked(site, day + timedelta(days=1)):
                said[('balance', bucket, day)] = book.balance(bucket, day)
    for draw in book.draws:
        if asked(draw.site, draw.day):
            said[('drawn', draw.site, draw.bucket, draw.day, draw.expired)] += draw.kg
    for site, day, kilos in book.uncovered:
        if asked(site, day):
            said[('uncovered', site, day)] += kilos
    for variance in book.variances:
        if asked(book.places[variance.op.location].site, variance.op.day):
            said[('book', variance.op.id, variance.bucket)] = variance.book
            said[('counted', variance.op.id, variance.bucket)] = variance.counted
    return {what: figure for what, figure in said.items() if figure}


def differences(first=None, items=None):
    """[(item, what, the whole book's figure, the narrow one's)] for the book asked from `first` ({site id: day}; None: the
    whole of it) on: the balances at the end of every day from the one before it to today (of the whole book: of a week),
    and all that happened."""
    whole, narrow, sites = read.folds(items), read.folds_since(first, items), read.sites()
    last = max(read.site_today(site) for site in sites.values())
    start = min(first.values()) - timedelta(days=1) if first else last - timedelta(days=7)
    days = [start + timedelta(days=n) for n in range(max((last - start).days, 0) + 1)]
    found = [] if set(whole) == set(narrow) else [('items', set(whole), set(narrow))]
    for pk in set(whole) & set(narrow):
        plain, quick = _said(whole[pk], first, sites, days), _said(narrow[pk], first, sites, days)
        found += [(pk, what, plain.get(what, ZERO), quick.get(what, ZERO))
                  for what in plain.keys() | quick.keys() if plain.get(what, ZERO) != quick.get(what, ZERO)]
        latest = whole[pk].last_movement()
        found += [(pk, ('last', bucket), latest.get(bucket), day)
                  for bucket, day in narrow[pk].last_movement().items() if latest.get(bucket) != day]
    return found
