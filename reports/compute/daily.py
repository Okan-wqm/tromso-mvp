"""The monthly report's days from January 2027 (LAW-1): per day, unit and cohort (species and year class) the fish at the
day's end with their average weight, and the fish lost that day, each loss under the authority's category of its recorded
cause. The shape is the one Fiskeridirektoratet's reporting interface takes (its "beholdning" and "tap" requests, OpenAPI
read 26.12.2026); what is a loss, and under what, is Mattilsynet's page's ("Nye krav til rapportering av tap i oppdrett fra
januar 2027", reviewed 09.11.2026): "Tap er fisk som ikke kan brukes til mat. Hvert tap føres på én av fire tapskategorier".

Nothing is counted here: the fish of each day are the ledger's fold (reports.compute.stock.each_day, one fold for the whole
month), the average weight is the D-7 rule's of that day (reports.compute.biomass), a loss is a ledger line of the day.
Which category a cause goes to is reference data (reports.LossPlacement), never a rule here: a cause without one is not
guessed, it keeps the report from being ready. A count adjustment without one (a recount, fish found missing when a unit
was emptied) is no loss of any category the authority names: it is in the day's holding, shown beside the losses and said."""
from datetime import timedelta
from decimal import Decimal

from django.utils.formats import date_format
from django.utils.translation import gettext as _

from core.dates import read_day
from farm.models.harvest import SLAUGHTER_REJECT
from farm.models.stock import MovementKind
from farm.stock import looked
from farm.stock.dates import local_today

from ..models import LossPlacement
from .common import note, species_code, unit_number, whole, year_class

ZERO = Decimal(0)
# The open questions (reports.OpenQuestion, migration 0015) the days rest on.
ADJUSTMENTS, NOT_FOOD = 'T2', 'T3'
# How an average weight was found, the weakest first: a cohort of several batches says its weakest.
WEAKEST = ('book_stale', 'projected', 'book')


def placements():
    """{(recorded as, cause): LossCategory} of the causes that have a category; a cause not here is not placed."""
    return {(row.kind, row.cause): row.category for row in LossPlacement.objects.filter(category__is_deleted=False)
            .select_related('category')}


def recorded_as(line, not_food):
    """(recorded as, cause) of a line that took fish out of the food chain or adjusted the count, as LossPlacement keys it;
    None for any other line. `not_food`: {operation id: HarvestRecord} of the harvests whose fish did not go to food: one of
    those has the slaughterhouse's own reason or a cull's, or '' when it was recorded before it was asked."""
    if line.kind in (MovementKind.MORTALITY, MovementKind.CULL, MovementKind.ADJUSTMENT):
        return str(line.kind), line.reason
    if line.kind == MovementKind.HARVEST and line.operation_id in not_food:
        reason = not_food[line.operation_id].loss_reason
        return (MovementKind.CULL.value if reason not in ('', SLAUGHTER_REJECT) else MovementKind.HARVEST.value), reason
    return None


def cohort_key(code, year, batch):
    """What the authority tells the fish of a unit apart by: "SAL 2026". A batch without its code or its year class (a
    problem of the report) is never added to another's: it goes by its own code."""
    return f'{code} {year}' if code and year else batch.code


def add(content, *, units, lines, batches, not_food, held, figures, questions, problems, warnings):
    """Puts the days into `content` ('days', and in 'categories' the words and code of every category used): `held` is
    stock.each_day of the month and of the day before it, `figures` {(day, unit id, batch id): the D-7 figure of that day},
    `lines` the month's (reports.compute.stock), `not_food` the harvests among them whose fish did not go to food
    (farm.harvest.read.not_for_food)."""
    placed, used = placements(), {}
    lines_of = {}
    for line in lines:
        lines_of.setdefault((line.date, line.unit_id), []).append(line)
    days, unplaced, adjusted, stale = {}, {}, 0, {}
    for day in sorted(held)[1:]:
        before, now = held[day - timedelta(days=1)], held[day]
        found = {}
        for unit in units:
            # every batch that was in the unit that day, one that left it too: the authority asks for the units that
            # "har eller har hatt fisk på denne dato"
            of_day = lines_of.get((day, unit.pk), [])
            present = {**{share.batch.pk: 0 for share in before.get(unit.pk, [])}, **{line.batch_id: 0 for line in of_day},
                       **{share.batch.pk: share.count for share in now.get(unit.pk, [])}}
            cohorts, grams, ways = {}, {}, {}
            for batch_id, fish in sorted(present.items(), key=lambda item: batches[item[0]].code):
                batch = batches[batch_id]
                code, year = species_code(batch.species, problems), year_class(batch, problems)
                key = cohort_key(code, year, batch)
                row = cohorts.setdefault(key, {'species': code, 'year_class': year, 'fish': 0})
                row['fish'] += fish
                if fish:
                    figure = figures[(day, unit.pk, batch_id)]
                    grams[key] = grams.get(key, ZERO) + figure['grams']
                    ways.setdefault(key, set()).add(figure['basis']['method'])
                    if figure['basis']['method'] == 'book_stale':
                        stale.setdefault((unit.pk, batch_id), []).append(figure['basis']['measured_on'])
                for line in of_day:
                    cause = recorded_as(line, not_food) if line.batch_id == batch_id else None
                    if cause is None:
                        continue
                    category = placed.get(cause)
                    if category is not None and line.count < 0:
                        used[str(category.pk)] = category
                        _count(row, 'lost', str(category.pk), -line.count)
                    elif cause[0] == MovementKind.ADJUSTMENT:
                        row['adjusted'] = row.get('adjusted', 0) + line.count
                        adjusted += 1
                    else:
                        _count(row, 'unplaced', ' '.join(cause).strip(), -line.count)
                        seen = unplaced.setdefault(cause, [0, set(), set()])
                        seen[0] -= line.count
                        seen[1].add(unit_number(unit))
                        seen[2].add(day)
            for key, row in cohorts.items():
                row['avg_weight_g'] = whole(grams[key] / row['fish']) if row['fish'] else 0
                if key in ways:
                    row['method'] = next(way for way in WEAKEST if way in ways[key])
            if cohorts:
                found[str(unit.pk)] = {'number': unit_number(unit), 'cohorts': cohorts}
        if found:
            days[day.isoformat()] = {'units': found}
    content['days'] = days
    content['categories'] = {key: {'category': str(category), 'official_code': category.official_code or None}
                             for key, category in used.items()}
    _say(content, units, batches, unplaced, adjusted, stale, problems, warnings)
    _unseen(held, units, warnings)
    if adjusted:
        questions.append(ADJUSTMENTS)


def _unseen(held, units, warnings):
    """Says on how many days of a unit with fish nobody is recorded as having looked for dead fish (farm/stock/looked.py): no fish
    lost is then what was recorded, not what was seen. Today is not over and is left out. Nothing of it is in the report's own
    figures: the authority asks for the fish lost alone."""
    with_fish = {day: {unit.pk for unit in units if now.get(unit.pk) and day < local_today(unit)}
                 for day, now in list(sorted(held.items()))[1:]}
    days = sum(len(ids) for ids in with_fish.values())
    unseen = looked.unseen(with_fish)
    if unseen:
        numbers = {unit.pk: unit_number(unit) for unit in units}
        warnings.append(_('No round is recorded on %(unseen)d of the month’s %(days)d unit days with fish (%(units)s): 0 fish lost there says '
                          'that none were recorded, not that somebody looked and found none (akvakulturdriftsforskriften § 16).') % {
            'unseen': sum(map(len, unseen.values())), 'days': days,
            'units': ', '.join(f'{number}: {count}' for number, count in sorted((numbers[pk], len(on)) for pk, on in unseen.items()))})


def _count(row, name, key, fish):
    row.setdefault(name, {})
    row[name][key] = row[name].get(key, 0) + fish


def _say(content, units, batches, unplaced, adjusted, stale, problems, warnings):
    """What keeps the days from being ready, and what the person should know."""
    for (kind, cause), (fish, numbers, on) in sorted(unplaced.items()):
        where = {'fish': fish, 'units': ', '.join(sorted(numbers)),
                 'days': ', '.join(date_format(day, 'DATE_FORMAT') for day in sorted(on))}
        if not cause:
            note(problems, _('Harvested from %(units)s (%(days)s): %(fish)d fish that did not go to food, and the harvest does '
                             'not say why: void it and record it again with the reason.') % where)
        else:
            placement = LossPlacement(kind=kind, cause=cause)
            note(problems, _('Lost in %(units)s (%(days)s): %(fish)d fish with the cause “%(cause)s”, which has no category of '
                             'the authority. Give the cause its category under Reports › Causes of loss, or correct the '
                             'records.') % {**where, 'cause': placement})
    if adjusted:
        warnings.append(_('Count adjustments are in the days’ fish but in no loss: the authority names no category for fish '
                          'found missing or found by a count (question T2).'))
    uncoded = sorted(row['category'] for row in content['categories'].values() if not row['official_code'])
    if uncoded:
        warnings.append(_('No code of the authority is entered for: %(categories)s (Reports › Loss categories). The '
                          'authority’s form names the category; its reporting interface needs the code.') % {
            'categories': ', '.join(uncoded)})
    numbers = {unit.pk: unit_number(unit) for unit in units}
    for (unit_id, batch_id), measured in stale.items():
        warnings.append(_('Days of the month with an old average weight of %(batch)s in unit %(unit)s: %(days)d. It was '
                          'last measured on %(date)s and cannot be projected from its feeding.') % {
            'batch': batches[batch_id].code, 'unit': numbers[unit_id], 'days': len(measured),
            'date': date_format(read_day(measured[-1]), 'DATE_FORMAT')})
