"""What is known of the life stage of the fish a water value concerns, for the limit rows that are set by stage (evaluate.Limits.judging):
- eggs and alevins: the fish of a batch stocked as eggs or as larvae, in each unit until the day of their first recorded feeding there
  (`lots_of`: fish fed in one tank say nothing of those still in the trays, and fish that are moved take with them whether they were fed),
  or until they weigh more than any egg or alevin does (`PAST_THE_YOLK_G`: an opening balance of fish that were stocked as eggs long ago, a farm that
  weighs and records no feed). Whether eggs have hatched is not recorded, so a batch stocked as eggs may be either: both rows count;
- fish that feed: their average weight in the unit at the end of the day, as the stock ledger has it (farm.stock.fold). Between two
  weighings fish only grow, so one so old that the pages say "Weigh soon" (core.platform.weigh_days) is a least weight: the rows of every
  greater weight count too. The feed-based estimate is not asked: it reads the water's temperature, and a limit must not
  depend on what it judges.
Read only where it decides something: the first feedings where a batch came as eggs or larvae, the weights of the species that have a
row by weight. Nothing is stored."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field

from core import platform
from farm.models.stock import InputStage
from farm.stock.fold import StockError, fold
from farm.stock.read import came_in, ledger

from .evaluate import ALEVINS, EGGS_ALEVINS

# What a batch stocked before its first feeding may be until then.
YOUNG = {InputStage.EGGS: EGGS_ALEVINS, InputStage.LARVAE: (ALEVINS,)}
# A fact of the fish and no farm's choice: the largest eggs of any fish kept, a salmon's, weigh well under half a gram, and an alevin
# lives on what the egg held. An average of a gram is of fish that feed, whatever was recorded.
PAST_THE_YOLK_G = 1


def weights(batch_ids):
    """{(unit id, batch id): ([day], [(average g, the day it was last measured)])}: the average weight of a batch's fish in a unit at the end
    of each day that changed it, from one fold of their whole ledger. A ledger that cannot be folded says nothing (every row counts)."""
    found = {}

    def note(line, share, _grams):
        if not share.count:
            return
        days, averages = found.setdefault((line.unit_id, line.batch_id), ([], []))
        if not days or days[-1] != line.op.date:
            days.append(line.op.date)
            averages.append(None)
        averages[-1] = (share.avg_weight_g, share.last_weighed)

    lines = defaultdict(list)
    for line in ledger(batch_ids) if batch_ids else ():
        lines[line.batch_id].append(line)
    for batch_id, of_batch in lines.items():
        try:
            fold(of_batch, on_line=note)
        except StockError:
            for lot in [lot for lot in found if lot[1] == batch_id]:
                del found[lot]
    return found


@dataclass
class Lot:
    """The fish of a batch stocked before its first feeding, in one unit. `unfed`: [(the day some of them came that had never been fed,
    the day of the first feeding there after it, None while there is none)]; `fed`: the first day from which fish that have been fed may
    be among them, None while there are none."""
    unfed: list = field(default_factory=list)
    fed: object = None

    def waits(self, day):
        """Whether some of them have never been fed on `day`."""
        return any(came <= day and (first is None or day < first) for came, first in self.unfed)

    def may_wait(self, day):
        """`waits`, the day of the first feeding itself too: fish moved on that day may have left before it."""
        return any(came <= day and (first is None or day <= first) for came, first in self.unfed)

    def has_fed(self, day):
        return self.fed is not None and self.fed <= day


def lots_of(batch_ids):
    """{(unit id, batch id): Lot}. A feeding is of the fish in the unit it was given in, and goes with those that leave it afterwards;
    what stays in another unit has not been fed by it. Two queries, however many batches."""
    from farm.feeding.read import first_fed_after         # which reads the water's temperature for a ration, and so imports this package
    fed_after, lots = first_fed_after(batch_ids), {}
    for came in came_in(batch_ids):
        lot = lots.setdefault((came.unit_id, came.batch_id), Lot())
        source = lots.get((came.source, came.batch_id))
        if source is None or source.may_wait(came.day):
            first = fed_after.get((came.unit_id, came.day))
            lot.unfed.append((came.day, first))
            lot.fed = min(filter(None, (lot.fed, first)), default=None)
        if source is not None and source.has_fed(came.day):
            lot.fed = min(filter(None, (lot.fed, came.day)))
    return lots


class Stages:
    """The stages of the batches of a species book (read.SpeciesBook): `batches` {batch id: (species id, stage at input)}; `by_weight`: the
    species that have a limit row by weight (evaluate.Limits.by_weight); `held`: the (unit id, batch id) it is asked about."""

    def __init__(self, batches, by_weight, held):
        self.batches = batches
        young = [pk for pk, (_species, stage) in batches.items() if stage in YOUNG]
        self.lots = lots_of(young) if young else {}
        waiting = {lot[1] for lot, fish in self.lots.items() if lot in held and any(first is None for _came, first in fish.unfed)}
        weighed = [pk for pk, (species_id, _stage) in batches.items() if species_id in by_weight or pk in waiting]
        self.weights = weights(weighed)
        self.grown_after = platform.weigh_days()[0] if weighed else None

    def of(self, unit_id, batch_id, day):
        """[(young, least, most)] of evaluate.Exposure for the batch's fish in the unit on `day`: two where some of them have been fed
        and some have not."""
        _species, stage = self.batches[batch_id]
        days, averages = self.weights.get((unit_id, batch_id), ((), ()))
        average, measured = averages[max(bisect_right(days, day) - 1, 0)] if days else (None, None)
        lot = self.lots.get((unit_id, batch_id))
        young = (stage in YOUNG and (lot is None or lot.waits(day) or not lot.has_fed(day))
                 and (average is None or average < PAST_THE_YOLK_G))
        found = [(YOUNG[stage], None, None)] if young else []
        if not young or lot is not None and lot.has_fed(day):
            # (beside fish that were never fed the average of them all says less than the others weigh)
            known = average is not None and not young and measured is not None and (day - measured).days <= self.grown_after
            found.append(((), average, average if known else None))
        return found
