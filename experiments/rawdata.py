"""An experiment's raw data, one CSV for its team (owner 2026-11-24): the platform keeps the fish's welfare, collects
clean data and keeps it confidential; the analysis is the experiment owner's, on their own computer.

One row per value recorded on a tank of the experiment on its days (each placement, read.cells): the feeding records
fed to the experiment's fish (read.feed_target), the stock lines (counts and weights: stocked, died, weighed,
moved; the source says the operation, the line and the batch: `cull sampling` for fish taken as samples, which are no
loss in the survival, `cull cull` for every other cull), the sea-lice counts and the water measured at the tank's own
sampling points or its system's; and a row for a tank that left before its last booked day, with the reason typed. Beside what was recorded, each tank has two rows `daily` for
every day that is over (read.daily): `count`, its fish at the end of the day, and `biomass_kg_estimated`, their biomass at
the weight the pages estimate, named so on every day (on a weighing's own it is the weight measured): the source says the
day of the weighing it runs from and what it lacks, and the value is empty on a day without an estimate, the source saying
why. Long format, so
every kind of record fits the same columns: date (dd.mm.yyyy), time (HH:MM on the site's clock, or empty), group,
replicate, tank, record, source (the feed, the operation, the sampling point), variable (the column's code, its unit in
its name), value (a dot for decimals, as analysis tools read it) and date_iso (the date again, yyyy-mm-dd: last, so a script
that reads the columns by their place reads what it did). Voided records are not there.

The rows are read and sorted before the first line is sent (an error is an error page, never half a file; the seal's rules
hold while they are read), and the lines are written as they are sent: two years of 24 tanks are 35,000 daily rows.

Who may download it: whoever reads the experiment's data (its team, a grantee of the data or the results;
experiments.sealing.parts_of); every download goes to the read log (core.sealing.log_access, EXPORT), the team's too."""
from datetime import datetime, time

from django.utils import timezone

from core import csvfile, sealing
from core.dates import company_zone
from farm import loops
from farm.models import Tank
from farm.models.site import zone_of
from farm.feeding import read as feeding_read
from farm.health import read as health_read
from farm.stock import read as stock_read
from farm.stock.survival import as_sample
from farm.water import read as water_read
from farm.water.parameters import COLUMNS as WATER_COLUMNS

from . import read

HEADER = ('date', 'time', 'group', 'replicate', 'tank', 'record', 'source', 'variable', 'value', 'date_iso')
STOCK_VALUES = ('count_delta', 'avg_weight_g', 'measured_weight_kg', 'sample_count', 'sample_weight_kg')
LICE_VALUES = ('fish_counted', 'adult_females', 'mobile', 'attached')


def _day(value):
    return value.strftime('%d.%m.%Y')


def _clock(value):
    return '' if value is None else value.strftime('%H:%M')


def _number(value):
    return '' if value is None else format(value, 'f') if not isinstance(value, int) else str(value)


def _estimate(tank_day):
    """The source of a day's estimated biomass, in the file's English: what it runs from and what it lacks."""
    if not tank_day.fish:
        return 'no fish'
    if tank_day.measured_on is None:
        return 'no estimate: never weighed'
    blind, outside = ('' if not count else f'{count} feeding day{"s"[:count != 1]} {what}' for count, what in (
        (tank_day.blind_days, 'without an expected FCR'), (tank_day.outside_days, 'outside the feeding table')))
    if tank_day.biomass_kg is None and not blind:
        return 'no estimate: cleaner fish beside other fish are not modelled'
    weighed = f'the weight of {tank_day.measured_on:%Y-%m-%d}'
    if tank_day.biomass_kg is None:
        return f'no estimate: {blind} since {weighed}'
    return '; '.join(filter(None, [f'estimated from {weighed}', blind and f'incomplete: {blind}', outside]))


def rows(experiment):
    """The CSV's rows (HEADER's columns), ordered by day, time, tank, record and variable."""
    found = []
    cells = read.cells(experiment)
    if not cells:
        return found
    zone = zone_of(experiment.site)       # the site's clock: its days, as the seal reads them (review 3, S4)
    target = read.feed_target(experiment)
    # Why a tank left before its last booked day, on its last day: its values stop there (XCK-8; whoever reads the data reads
    # the experiment's log, which says it too).
    for cell in cells:
        if cell.left:
            found.append((cell.last, '', cell.group.name, f'R{cell.replicate.number}', cell.unit.code, 'left', '', 'reason',
                          cell.left))
    units = {cell.unit.pk for cell in cells}
    first, last = min(cell.first for cell in cells), max(cell.last for cell in cells)

    def places(unit_id, day):
        return [cell for cell in cells if cell.unit.pk == unit_id and cell.first <= day <= cell.last]

    def add(cell, day, clock, record, source, values):
        for variable, value in values:
            if value is not None:
                found.append((day, clock, cell.group.name, f'R{cell.replicate.number}', cell.unit.code, record, source,
                              variable, _number(value)))

    for row in feeding_read.records(units, first, last, target):
        for cell in places(row.unit_id, row.date):
            add(cell, row.date, _clock(row.time), 'feeding', row.feed.code or row.feed.name,
                [('amount_kg', row.amount_kg), ('meals', row.meals)])
    for tank_day in read.daily(experiment):
        cell, kilos = tank_day.cell, tank_day.biomass_kg
        add(cell, tank_day.day, '', 'daily', '', [('count', tank_day.fish)])
        found.append((tank_day.day, '', cell.group.name, f'R{cell.replicate.number}', cell.unit.code, 'daily',
                      _estimate(tank_day), 'biomass_kg_estimated', '' if kilos is None else _number(round(kilos, 3))))
    for line in stock_read.lines_of(units, first, last):
        for cell in places(line.unit_id, line.operation.date):
            kind = line.reason if as_sample(line.kind, line.reason) else line.kind
            add(cell, line.operation.date, '', 'stock', f'{line.operation.kind} {kind} {line.batch.code}',
                [(name, getattr(line, name)) for name in STOCK_VALUES])
    for count in health_read.lice_counts(units, first, last):
        for cell in places(count.unit_id, count.date):
            add(cell, count.date, '', 'lice', '', [(name, getattr(count, name)) for name in LICE_VALUES])
    # the systems the tanks were in on the days: a loop's sample is a tank's while the tank was in it (farm/loops.py)
    since = datetime.combine(first, time.min, tzinfo=zone)
    stays = loops.stays_of(Tank, units, since)
    systems = {stay.within for found_in in stays.values() for stay in found_in if stay.within}
    for sample in water_read.live_samples_at(units, systems):
        moment = timezone.localtime(sample.measured_at, zone)
        day = sealing.day_on(sample.measured_at, zone)
        if not first <= day <= last:
            continue
        reached = ([sample.point.unit_id] if sample.point.unit_id else
                   [cell.unit.pk for cell in cells if any(
                       stay.within == sample.point.system_id and stay.holds(sample.measured_at) for stay in stays[cell.unit.pk])])
        for unit_id in dict.fromkeys(reached):
            for cell in places(unit_id, day):
                add(cell, day, _clock(moment), 'water', sample.point.name,
                    [(code, getattr(sample, code)) for code in WATER_COLUMNS])
    found.sort(key=lambda row: (row[0], row[1], row[4], row[5], row[6], row[7]))
    return [(_day(row[0]), *row[1:], row[0].isoformat()) for row in found]


def lines(experiment):
    """The CSV's lines, with its header (UTF-8 with a byte-order mark, so a spreadsheet reads its letters right), a name that
    starts as a formula marked (core.csvfile.guarded). Every row is read by the time this returns; the text of a line is
    made when it is sent."""
    found = rows(experiment)
    return csvfile.csv_lines(([csvfile.guarded(cell) for cell in row] for row in (HEADER, *found)), end='\n')


def filename(experiment, now=None):
    """`<code>-raw-data-<yyyy-mm-dd>.csv` (the day on the company's clock, sortable in a folder)."""
    day = timezone.localtime(now or timezone.now(), company_zone()).date()
    return f'{experiment.code}-raw-data-{day:%Y-%m-%d}.csv'
