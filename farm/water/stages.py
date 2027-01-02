"""What is known of the life stage of the fish a water value concerns, for the limit rows that are set by stage (evaluate.Limits.judging):
- eggs and alevins: a batch stocked as eggs or as larvae, until the day of its first recorded feeding (`first_fed`), or until its fish
  weigh more than any egg or alevin does (`PAST_THE_YOLK_G`: an opening balance of fish that were stocked as eggs long ago, a farm that
  weighs and records no feed). Whether eggs have hatched is not recorded, so a batch stocked as eggs may be either: both rows count;
- fish that feed: their average weight in the unit at the end of the day, as the stock ledger has it (farm.stock.fold). Between two
  weighings fish only grow, so one measured longer ago than the farm's own "Weigh now" (core.platform.weigh_days) is a least weight: the
  rows of every greater weight count too. The feed-based estimate is not asked: it reads the water's temperature, and a limit must not
  depend on what it judges.
Read only where it decides something: the first feedings where a batch came as eggs or larvae, the weights of the species that have a
row by weight. Nothing is stored."""
from bisect import bisect_right
from collections import defaultdict

from django.db.models import OuterRef, Subquery, Sum

from core import platform, sealing
from farm.models import FeedingRecord
from farm.models.stock import InputStage
from farm.stock.fold import StockError, fold
from farm.stock.read import ledger, live_lines

from .evaluate import ALEVINS, EGGS_ALEVINS

# What a batch stocked before its first feeding may be until then.
YOUNG = {InputStage.EGGS: EGGS_ALEVINS, InputStage.LARVAE: (ALEVINS,)}
# A fact of the fish and no farm's choice: the largest eggs of any fish kept, a salmon's, weigh well under half a gram, and an alevin
# lives on what the egg held. An average of a gram is of fish that feed, whatever was recorded.
PAST_THE_YOLK_G = 1


def first_fed(batch_ids):
    """{batch id: the day of its first feeding}, of the batches that have been fed: the earliest recorded feeding of a unit on a day the
    batch had fish there at the start of. One query, however many batches. Fish of one batch hatch and start feeding together: a feeding
    of any of its units is the batch's. Read as the system, as the ledger is (farm.stock.read._read_lines): which limits count is the same
    whoever looks."""
    fed = FeedingRecord.objects.filter(unit_id=OuterRef('unit_id'), date__gt=OuterRef('operation__date')).order_by('date')
    before = live_lines().filter(unit_id=OuterRef('unit_id'), batch_id=OuterRef('batch_id'), operation__date__lt=OuterRef('fed'))
    came = (live_lines().filter(batch_id__in=batch_ids, count_delta__gt=0).order_by()
            .annotate(fed=Subquery(fed.values('date')[:1]))
            .annotate(there=Subquery(before.order_by().values('batch_id').annotate(fish=Sum('count_delta')).values('fish')))
            .filter(there__gt=0))
    found = {}
    with sealing.system('the first feeding of a batch: which water limits count for it'):
        rows = list(came.values_list('batch_id', 'fed'))
    for batch_id, day in rows:
        found[batch_id] = min(day, found.get(batch_id, day))
    return found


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


class Stages:
    """The stages of the batches of a species book (read.SpeciesBook): `batches` {batch id: (species id, stage at input)}; `by_weight`: the
    species that have a limit row by weight (evaluate.Limits.by_weight)."""

    def __init__(self, batches, by_weight):
        self.batches = batches
        young = [pk for pk, (_species, stage) in batches.items() if stage in YOUNG]
        self.fed = first_fed(young) if young else {}
        weighed = [pk for pk, (species_id, stage) in batches.items()
                   if species_id in by_weight or stage in YOUNG and pk not in self.fed]
        self.weights = weights(weighed)
        self.grown_after = platform.weigh_days()[1] if weighed else None

    def of(self, unit_id, batch_id, day):
        """(young, least, most) of evaluate.Exposure for the batch's fish in the unit on `day`."""
        _species, stage = self.batches[batch_id]
        fed = self.fed.get(batch_id)
        days, averages = self.weights.get((unit_id, batch_id), ((), ()))
        average, measured = averages[max(bisect_right(days, day) - 1, 0)] if days else (None, None)
        if stage in YOUNG and (fed is None or day < fed) and (average is None or average < PAST_THE_YOLK_G):
            return YOUNG[stage], None, None
        if average is None:
            return (), None, None
        known = measured is not None and (day - measured).days <= self.grown_after
        return (), average, average if known else None
