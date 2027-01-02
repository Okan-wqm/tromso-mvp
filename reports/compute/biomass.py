"""The monthly biomass report to Fiskeridirektoratet (akvakulturdriftsforskriften § 44; docs/regulatory-reports.md 1.5,
2.5): for each production unit in operation, the fish stocked, the stock at the month's end with its biomass, the
harvest for food, the live fish moved to another site, the losses by cause and the feed; and the day the site was left
fallow. Cleaner fish are not in it (§ 3 h applies to them neither § 44 c nor d; they have their own report, D-2).
Fiskeridirektoratet's form is to be confirmed (D-12); the cause names are its statistics' (D-15, unverified).

From January 2027 the losses are reported per day, unit and cohort in new categories, with the fish of every day
(DAILY_LOSSES_FROM, reports/compute/daily.py); a period before it keeps the form it had, and a filed one stays as filed.

The biomass at the month's end (D-7): the book (the last measured average) when the unit was weighed in the
last days before the month's end the platform owner sets (core.platform.report_weighing_days); else the feeding projection when it has no blind day since its
last measured point; else the book, marked stale. Each batch's basis is filed with its figure. The regulation's biomass is what
lives there at any time (§ 4 no. 8), and it does not say which of the two is to be filed (question T6): where the book is filed and
the fish were fed since, the report says both, and what the site held is judged against its permits at the estimate, as
everywhere else (farm/stock/permitted.py)."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.db.models import Q
from django.utils import formats
from django.utils.translation import gettext as _

from core import platform
from farm.feeding import read as feeding_read
from farm.harvest.read import not_for_food
from farm.models import (
    Batch, DeliveryRecord, Feed, FeedingRecord, ProtocolAssignment, Site, Tank, TemperatureProfile,
    TemperatureProfileAssignment, TemperatureProfilePoint,
)
from farm.models.stock import AdjustmentReason, MovementKind
from farm.stock import permitted, read
from farm.stock.dates import shown_date, site_today
from farm.templatetags.stock import number

from ..kinds import DAILY_LOSSES_FROM
from ..models import HarvestCondition
from . import daily, stock
from .common import OutsideWarning, Result, identity, species_code, taken_over, text, unit_number, year_class

ZERO = Decimal(0)

# Fiskeridirektoratet's loss causes (its biomass statistics, D-15): what each line of ours goes to. Fish harvested but
# destroyed or sent to ensilage are its "utkast": its form's own words are "Antall kasserte fisk" (FisketapPrMerd.utkast,
# OpenAPI read 26.12.2026); that they belong there and not elsewhere is open question T3.
DEAD, ESCAPE, COUNTING, OTHER, DISCARDED = 'dead', 'escape', 'counting_error', 'other', 'discarded'
ADJUSTMENT_CAUSE = {
    AdjustmentReason.ESCAPE: ESCAPE,
    AdjustmentReason.COUNT_CORRECTION: COUNTING,
    AdjustmentReason.UNACCOUNTED_LOSS: OTHER,
    AdjustmentReason.OTHER: OTHER,
}
BOOK, PROJECTED, STALE = 'book', 'projected', 'book_stale'
ESTIMATE = 'T6'             # the open question: may the estimate be filed between two weighings (reports.OpenQuestion, migration 0015)
# The condition of the harvest kilos (slaktetilstand): those the farm holds, weighed round at harvest (the harvest line's
# measured kilos). It is the weights' fact, never a person's answer: a "gutted" answer once put round kilos under a gutted
# label in a filing (audit F-086). Gutted kilos come with the slaughter result (OUR-18), and with them their condition.
HARVEST_CONDITION = HarvestCondition.ROUND.value


def is_production(batch):
    return not batch.species.is_cleaner_fish


def loss_cause(line):
    if line.kind in (MovementKind.MORTALITY, MovementKind.CULL):
        return DEAD
    if line.kind == MovementKind.HARVEST:               # not for food: only those reach here
        return DISCARDED
    return ADJUSTMENT_CAUSE.get(line.reason, OTHER)


def compute(site, period, report=None):
    problems, warnings = [], []
    units = stock.site_units(site)
    opening, closing, lines = read.in_period(units, period.start, period.end)
    batches = Batch.all_objects.select_related('species').in_bulk(
        {line.batch_id for line in lines} | {share.batch.pk for found in (opening, closing) for unit_stock in
                                             found.values() for share in unit_stock.shares})
    lines = [line for line in lines if is_production(batches[line.batch_id])]
    taken_over(lines, {unit.pk: unit for unit in units}, batches, warnings)
    stock.uncounted_escapes(units, period.start, period.end, warnings)
    others = {unit.pk: unit for unit in Tank.all_objects.filter(
        pk__in={line.other_unit_id for line in lines if line.other_unit_id})
        .select_related('production_department__site')}
    fed = {key: kilos for key, kilos in feeding_read.fed(units, period.start, period.end).items()
           if is_production(batches[key[1]])}
    feeds = Feed.all_objects.in_bulk({feed_id for _unit, _batch, feed_id in fed})
    deliveries = DeliveryRecord.all_objects.in_bulk({line.operation_id for line in lines
                                                     if line.kind == MovementKind.DELIVERY})
    wasted = not_for_food(line.operation_id for line in lines if line.kind == MovementKind.HARVEST)
    reduced = set(report.unit_answers.filter(reduced_capacity=True).values_list('unit_id', flat=True)
                  ) if report else set()

    def production(found, unit_id):
        return [share for share in found[unit_id].shares if is_production(share.batch)] if unit_id in found else []

    in_operation = [unit for unit in units if production(opening, unit.pk) or production(closing, unit.pk)
                    or any(line.unit_id == unit.pk for line in lines)]
    counted = {}                    # {(unit id, batch id): the feedings a count of days outside the table counts}
    biomass = _biomass(in_operation, closing, period, warnings, counted)
    rows, outside = {}, {}
    for unit in in_operation:
        unit_lines = [line for line in lines if line.unit_id == unit.pk]
        row = {'number': unit_number(unit), 'volume_m3': text(unit.water_volume_m3 or unit.volume_m3, 1),
               'reduced_capacity': unit.pk in reduced, 'stocked': [], 'stock': [], 'harvested': [],
               'moved_out': [], 'losses': [], 'feed': [], 'lines': sorted(line.line_id for line in unit_lines)}
        for line in unit_lines:
            batch = batches[line.batch_id]
            code, batch_year = species_code(batch.species, problems), year_class(batch, problems)
            other = others.get(line.other_unit_id)
            other_site = other.production_department.site if other else None
            if line.opening:
                continue                            # stock the farm already had: in the month's stock, never stocked
            if line.kind == MovementKind.INPUT or (line.kind == MovementKind.TRANSFER_IN and other_site != site):
                row['stocked'].append({'species': code, 'year_class': batch_year, 'fish': line.count,
                                       'from_lokalitetsnummer': other_site.lokalitetsnummer if other_site else None})
            elif line.kind == MovementKind.HARVEST and line.operation_id not in wasted:
                row['harvested'].append({'species': code, 'fish': -line.count, 'slaughter_weight_kg': text(
                    line.kilos, 1), 'condition': HARVEST_CONDITION})
            elif line.kind == MovementKind.DELIVERY:
                row['moved_out'].append({'species': code, 'fish': -line.count, 'kg': text(line.kilos, 1),
                                         'to_lokalitetsnummer': deliveries[line.operation_id].destination_site_number})
            elif line.kind == MovementKind.TRANSFER_OUT and other_site != site:
                row['moved_out'].append({'species': code, 'fish': -line.count, 'kg': text(line.kilos, 1),
                                         'to_lokalitetsnummer': other_site.lokalitetsnummer if other_site else None})
            elif line.kind in (MovementKind.MORTALITY, MovementKind.CULL, MovementKind.ADJUSTMENT, MovementKind.HARVEST):
                row['losses'].append({'species': code, 'cause': loss_cause(line), 'fish': -line.count,
                                      'kg': text(line.kilos if line.count < 0 else -(line.kilos or ZERO), 1)})
        for share in production(closing, unit.pk):
            figure = biomass[(unit.pk, share.batch.pk)]
            if (unit.pk, share.batch.pk) in counted:                # judged per reader (said_to)
                outside[(str(unit.pk), len(row['stock']))] = counted[(unit.pk, share.batch.pk)]
            row['stock'].append({'species': species_code(share.batch.species, problems),
                                 'year_class': year_class(share.batch, problems), 'fish': share.count,
                                 'biomass_kg': text(figure['grams'] / 1000, 1), 'basis': figure['basis']})
        per_feed = {}
        for (unit_id, _batch_id, feed_id), kilos in fed.items():
            if unit_id == unit.pk:
                per_feed[feed_id] = per_feed.get(feed_id, ZERO) + kilos
        for feed_id, kilos in sorted(per_feed.items(), key=lambda item: feeds[item[0]].name):
            feed = feeds[feed_id]
            row['feed'].append({'feed': feed.name, 'feed_type': feed.feed_type, 'kg': text(kilos, 1)})
        rows[str(unit.pk)] = row
    content = {
        'kind': 'biomass', 'period': period.key, 'identity': identity(site, problems), 'units': rows,
        'fallow_since': _fallow_since(units, closing, period),
    }
    questions = []
    _since_weighed(biomass.values(), questions, warnings)
    totals = {period.end: sum((figure['held'] for figure in biomass.values()), ZERO)}
    if period.start >= DAILY_LOSSES_FROM:
        totals = _add_days(content, site, period, in_operation, lines, batches, wasted, questions, problems, warnings)
    _against_the_permits(site, totals, warnings)
    if wasted:
        questions.append(daily.NOT_FOOD)
        warnings.append(_('Harvested in the month and then destroyed or sent to ensilage: %(fish)d fish. They are reported as '
                          'lost, not as harvested (question T3).') % {
            'fish': -sum(line.count for line in lines if line.operation_id in wasted and line.kind == MovementKind.HARVEST)})
    warnings.append(_('Fiskeridirektoratet’s current form is to be confirmed with Fiskeridirektoratet before relying '
                      'on this layout (D-12).'))
    if site.production_form == Site.ProductionForm.STAMFISK:
        warnings.append(_('Broodstock of salmon, trout and rainbow trout at sea state whether they were put out in spring '
                          'or autumn, and a site shared with a food-fish permit says which permit the report is for '
                          '(akvakulturdriftsforskriften § 44 second paragraph): this report has no field for it yet.'))
    return Result(content, problems, warnings, scope(site, period, units), questions=questions, outside=outside)


def _add_days(content, site, period, units, lines, batches, wasted, questions, problems, warnings):
    """From January 2027 (LAW-1): the fish and the losses of every day (reports.compute.daily), in place of the month's
    losses by the earlier form's causes. A month that is not over has the days up to the site's today and is not ready: the
    authority takes a figure for every day. Returns {day: the grams the site held, at the estimate}."""
    last = min(period.end, site_today(site))
    if last < period.end:
        problems.append(_('The month is not over: the days after %(day)s are not in the report yet.') % {
            'day': formats.date_format(last, 'DATE_FORMAT')})
    held = {day: {unit_id: production for unit_id, shares in found.items()
                  if (production := [share for share in shares if is_production(share.batch)])}
            for day, found in stock.each_day(units, period.start - timedelta(days=1), last).items()}
    for unit in content['units'].values():
        del unit['losses']
    figures = _each_day(units, held)
    daily.add(content, units=units, lines=lines, batches=batches, not_food=wasted, held=held,
              figures=figures, questions=questions, problems=problems, warnings=warnings)
    totals = {day: ZERO for day in held if day >= period.start}
    for (day, _unit_id, _batch_id), figure in figures.items():
        if day in totals:
            totals[day] += figure['held']
    return totals


def _since_weighed(figures, questions, warnings):
    """Says what the fish filed at their last weighing (BOOK) weigh at the estimate, when they were fed since: up to a month's growth is not
    in what is filed."""
    booked = [figure for figure in figures if figure['basis']['method'] == BOOK]
    filed, now = (round(sum((figure[key] for figure in booked), ZERO) / 1000, 1) for key in ('grams', 'held'))
    if now > filed:
        warnings.append(_('Fish weighed in the %(days)d days before the month’s end are reported at that weighing: %(filed)s kg. With what they '
                          'have eaten since they weigh about %(now)s kg, which is what density and the permitted biomass read. The regulation asks '
                          'for the living fish at any time (akvakulturdriftsforskriften § 4 no. 8 and § 44) and does not say which figure '
                          'to file (question %(question)s): ask Fiskeridirektoratet, or weigh the fish near the month’s end.') % {
            'days': platform.report_weighing_days(), 'filed': number(filed, 1), 'now': number(now, 1), 'question': ESTIMATE})
        questions.append(ESTIMATE)


def _against_the_permits(site, totals, warnings):
    """The day the site held most (`totals`: {day: grams}; the month's end alone before the daily figures of 2027) against what
    its permits allow at any time (LAW-8): said to who files, no part of what is filed."""
    if not site.max_biomass_kg:
        warnings.append(_('The site’s permitted biomass (MTB) is not entered, so the report cannot say whether it was kept: enter '
                          'it on the site (Facility › Sites, its Reports tab).'))
    elif totals:
        day = max(totals, key=lambda day: (totals[day], day))
        held = permitted.Held(totals[day] / 1000, site.max_biomass_kg)
        if held.over:
            warnings.append(held.warning(day))


def _each_day(units, held):
    """{(day, unit id, batch id): figure} by the D-7 rule of each day of `held` (stock.each_day), the feeding projection
    walked once for all of them. The last day of the month's is the month-end stock's own figure."""
    pairs = [(unit_id, day) for day, found in held.items() for unit_id in found]
    if not pairs:
        return {}
    projection = feeding_read.estimated({unit_id for unit_id, _day in pairs}, pairs)
    return {(day, *key): figure for day, found in held.items() for key, figure in _biomass(
        units, {unit_id: SimpleNamespace(shares=shares) for unit_id, shares in found.items()}, SimpleNamespace(end=day),
        [], projection=projection).items()}


# The version of the rows scope() reads (reports.compute.SCOPE_VERSIONS): 2 adds the temperature profiles, which cap the
# estimate's growth where no temperature is measured (the owner, 2026-12-01; REVIEW-4 P4-4).
SCOPE_VERSION = 2


def scope(site, period, units=None, version=SCOPE_VERSION):
    """The rows the month's figures are read from (for the fingerprint), without computing them: the ledger, and for the
    biomass the feeding projection is read from, every feeding up to the month's end, their feeds, the protocol
    assignments of the units and their batches and (version 2) the temperature profiles assigned to them with their
    points (the measured temperatures it also reads are the water module's, and a past sample voided later is shown by
    the page's own comparison, not by this fingerprint; the species' optimum is reference data, read as it is now; the
    settings, how long a weighing counts among them, are those of the filing: ReportSnapshot.rules). Of
    `version` 1 for a report filed before version 2."""
    units = units if units is not None else stock.site_units(site)
    unit_ids = [unit.pk for unit in units]
    batch_ids = units.batch_ids if isinstance(units, stock.Units) else read.batches_ever_in(unit_ids)
    assignments = ProtocolAssignment.all_objects.filter(Q(unit__in=unit_ids) | Q(batch__in=batch_ids))
    rows = stock.scope_rows(units, period.end) + [
        ('feeding_records', FeedingRecord.all_objects.filter(unit__in=units, date__lte=period.end)),
        ('feeds', Feed.all_objects.filter(feedings__unit__in=units, feedings__date__lte=period.end).distinct()),
        ('protocol_assignments', assignments),
    ]
    if version == 1:
        return rows
    profiles = TemperatureProfileAssignment.all_objects.filter(Q(unit__in=unit_ids) | Q(batch__in=batch_ids))
    return rows + [
        ('temperature_profile_assignments', profiles),
        # the profile's version moves when its points are saved; the points, by id, when one is added or removed
        ('temperature_profiles', TemperatureProfile.all_objects.filter(pk__in=profiles.values('profile_id'))),
        ('temperature_profile_points', TemperatureProfilePoint.objects.filter(
            profile__in=profiles.values('profile_id')).order_by('profile_id', 'weight_g')),
    ]


def _biomass(units, closing, period, warnings, counted=None, projection=None):
    """{(unit id, batch id): {'grams', 'basis', 'held'}} at the month's end by the D-7 rule (or, with a day as `period.end` and the
    `projection` of many days, at that day's); 'held' the grams at the estimate every figure of the stock reads."""
    recent = platform.report_weighing_days()
    shares = [(unit.pk, share) for unit in units for share in (closing[unit.pk].shares if unit.pk in closing else [])
              if is_production(share.batch)]
    if not shares:
        return {}
    # The projection carries each share's last measured point, wherever the fish were measured (fish moved keep
    # the day of their last weighing or stocking), and counts its feeding days without an expected FCR. The figure is
    # the estimate every figure of the stock reads (REVIEW-1 of core-fixes-5, L8: projection.ShareDay.capped_factor, whose
    # growth never goes above the day's ration at any temperature), so the report's biomass and a unit's density agree.
    unit_ids = {unit_id for unit_id, _share in shares}
    if projection is None:
        projection = feeding_read.estimated(unit_ids, [(unit_id, period.end) for unit_id in unit_ids])
    found = {}
    for unit_id, share in shares:
        day = projection.days.get((unit_id, period.end))
        estimate = next((item for item in day.shares if item.batch_id == share.batch.pk), None) if day else None
        measured = estimate.measured_on if estimate is not None and estimate.measured_on else (
            share.last_weighed or share.since)
        if (period.end - measured).days <= recent:
            figure = {'grams': share.grams, 'basis': {'method': BOOK, 'measured_on': measured.isoformat()}}
        elif estimate is not None and not estimate.blind_days and estimate.capped_factor is not None:
            basis = {'method': PROJECTED, 'measured_on': measured.isoformat(),
                     'measured_avg_g': text(estimate.measured_g, 2)}
            if estimate.outside_days:
                # feed given in water outside the feeding table counts up to its nearest column (8-G1): said in what is
                # filed and in the warnings, not only in the docs (REVIEW-1 of core-fixes-4, L4)
                basis['outside_days'] = estimate.outside_days
                warnings.append(OutsideWarning(estimate.outside_days, estimate.counted_feedings))
                if counted is not None:
                    counted[(unit_id, share.batch.pk)] = frozenset(estimate.counted_feedings)
            figure = {'grams': share.grams * estimate.capped_factor, 'basis': basis}
        else:
            figure = {'grams': share.grams, 'basis': {'method': STALE, 'measured_on': measured.isoformat()}}
            if estimate is not None and not estimate.blind_days:
                warnings.append(_('A batch’s biomass is its last measured average from %(date)s: no weighing in the '
                                  '%(days)d days before the month’s end, and no feeding with a feeding table was '
                                  'recorded since to project it from.') % {'date': shown_date(measured), 'days': recent})
            else:
                warnings.append(_('A batch’s biomass is its last measured average from %(date)s: no weighing in the '
                                  '%(days)d days before the month’s end, and the projection has feeding days without a '
                                  'feeding table.') % {'date': shown_date(measured), 'days': recent})
        grown = estimate.capped_factor if estimate is not None else None
        found[(unit_id, share.batch.pk)] = {**figure, 'held': share.grams * grown if grown is not None else share.grams}
    return found


def _fallow_since(units, closing, period):
    """The day the site's last production fish left, when it holds none at the month's end; None otherwise."""
    if any(is_production(share.batch) for unit_stock in closing.values() for share in unit_stock.shares):
        return None
    unit_ids = {unit.pk for unit in units}
    production = {pk for pk, batch in Batch.all_objects.select_related('species').in_bulk(
        read.batches_ever_in(unit_ids)).items() if is_production(batch)}
    days = [line.op.date for line in read.ledger(production) if line.op.date <= period.end and line.unit_id in unit_ids]
    return max(days).isoformat() if days else None
