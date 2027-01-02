"""The one handling check: before fish are harvested, is a medicine withdrawal in force, and before fish are
harvested, transported, graded or treated, have they fasted long enough?

    check(kind, unit, day, batch=None) -> [HandlingWarning]      the warnings, for the save and the pages
    assess(kind, unit, day, batch=None) -> Assessment            the warnings and what the dialog says besides

`kind` is a HandlingKind: harvest, transport (a transfer), grading, treatment (the health tab's dialog).
The fish of a unit are one group (the batch named only says which fish an operation books, and whether they are the cleaner
fish beside the production fish, a group of their own). Pure reads of stored facts, inside the caller's
transaction: the stock service runs it after its locks (a feeding of the unit takes turns with it).

- Withdrawal (a harvest and a live delivery: the fish leave the farm and may be eaten, slaughtered at the facility
  the harvest names or sold alive (the owner's decision 12 of 19.11.2026: a live delivery of held fish is warned,
  ticked, kept and logged exactly as a harvest is, never blocked; `WITHDRAWAL_OPERATIONS`). A medicine withdrawal is
  a meat withdrawal, so it means nothing when live fish are moved or graded on the farm, and a treatment during a
  withdrawal harms nobody): every block the registry gives (farm/handling/withdrawal.py) for the UNIT whose
  `until` is after the day, or unknown. **The withdrawal is the unit's, never the chosen batch's** (flow fault S-02;
  the owner, 14.11.2026: fish of two batches in one unit are one group): a net cannot separate the batches of a unit,
  so the withdrawal of any fish in it holds a harvest of it, whichever batch the dialog names; `in_force` takes no
  batch, so no caller can ask it of one. The warning names the batch that is held, and says so when the unit holds
  other fish beside it. With no provider the harvest dialog says "Medicine withdrawal not checked" and nothing is
  warned. A transfer or a grading is checked for the fast and the live-transfer facts alone.
  **Cleaner fish beside the production fish are kept apart** (`held_apart`, review F-05): the owner's decision is about
  two groups of production fish; cleaner fish are another species, sorted out at a harvest and never harvested
  themselves (they are culled). Whether their withdrawal holds the salmon beside them is the owner's and the vet's to
  decide; until then it is no warning on the production fish's harvest and no acknowledgement of theirs, it does not
  decide their earliest date, and a harvest of theirs is not "inside" it: the dialog says it as a note ("Cleaner
  fish in C-01 are in a medicine withdrawal (…): keep them out of the harvest."; a live delivery's dialog in its own
  words, "… (B-2026-006, the fish may leave the farm from …): keep them out of the live delivery."), and the unit's own
  line (`in_force_of`) still shows it.
- Fasting: **the fast is of the fish in the unit handled** (flow fault S-01; the owner, 14.11.2026: fish of two
  batches in one unit are one group): one fast for the unit, whichever batch the handling names, from the latest
  feeding of the fish in it along their own path (farm.feeding.read.last_fed_of: this unit since they came in, the
  unit they came from up to the day of the move, and so on back; never a sibling unit fed after a split). The hours
  since that feeding against the rule (farm/handling/fasting.py) and, for a harvest
  whose rule asks for purging in degree-days, the degree-days of the full days since it; each that the rule asks for
  must be reached, the later decides. No rule, or no feeding found in the 31 days before, is said, not warned.

- Earliest suitable harvest date (`earliest`, a harvest's dialog, the drawer and the plan pages): the later of the end
  of the batch's medicine withdrawal and the first day its purge (the fast of the rule, from the last feeding) can be
  complete, and which of the two decides. Built from the two parts above, nothing stored; a planned date before it is
  a warning on the same terms as the parts', never a block.

Nothing is blocked (owner decision), but a harvest for food inside a medicine withdrawal, or with the withdrawal not
checked (11-G4; farm.stock.services.refuse_food). The dialogs offer one box for every warning shown; it carries the
warnings' fingerprint, so a save whose warnings changed meanwhile (a feeding recorded, a treatment entered,
another date) is asked again. Going on writes one HandlingAcknowledgement per warning (`acknowledge`) and the
operation's activity-log entry is critical."""
import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import formats
from django.utils.translation import gettext as _

from farm.feeding.read import handled, handled_of, last_fed_of
from farm.health import controls
from farm.models import Batch, FeedingRecord, HandlingAcknowledgement, Treatment
from farm.models.handling import AcknowledgedWarning, HandlingKind, HandlingRule, WithdrawalWarning
from farm.models.stock import MovementKind, OperationKind
from core import audit, elapsed, sealing
from core.platform import unknown_withdrawal_days
from core.text import lower
from farm.stock.dates import local_today, start_of
from farm.stock import read as stock_read
from farm.stock.read import Presence
from farm.water.degree_days import BatchWater, accrual_text, degree_days_text

from . import fasting, withdrawal
from .fasting import DAY, LOOKBACK_DAYS, asks_text, both_text, hours_text, shown_moment

# The handling a medicine withdrawal matters for: the fish go to food (a harvest names the slaughter facility).
# Live fish that are moved or graded on the farm are not eaten: their medicine is no concern of the handling check.
WITHDRAWAL_KIND = HandlingKind.HARVEST
# The stock operations whose fish leave the farm and may be eaten, so the withdrawal is asked of them: a harvest, and a
# live delivery (fish sold alive; the owner's decision 12 of 19.11.2026). A delivery's fast is a transport's
# (KIND_OF_OPERATION); its withdrawal is a harvest's, through the same check, box, rows and critical log line.
# The line of each such operation that takes its fish out (a harvest's other line, a count adjustment, is fish the book
# held beyond the count: lost, not gone to food). What a later write compares with a withdrawal (the owner's decision
# 13 of 19.11.2026: a live delivery is a harvest also after the fact; farm.health.withdrawal._inside).
WITHDRAWAL_LINES = {OperationKind.HARVEST: MovementKind.HARVEST, OperationKind.DELIVERY: MovementKind.DELIVERY}
WITHDRAWAL_OPERATIONS = frozenset(WITHDRAWAL_LINES)


def asks_withdrawal(kind, operation=None):
    """Whether a handling of `kind` is asked about a medicine withdrawal: of the stock operation `operation` when it is
    known (a harvest, a live delivery: `WITHDRAWAL_OPERATIONS`), else of the handling kind (a harvest)."""
    return operation in WITHDRAWAL_OPERATIONS if operation is not None else kind == WITHDRAWAL_KIND


def _date(day):
    return formats.date_format(day, 'DATE_FORMAT')


def end_text(until, approximate, kind=WITHDRAWAL_KIND):
    """A withdrawal's end in the words of the handling it is asked of: a harvest's in the one wording of every page
    (withdrawal.harvest_from: "harvest from 25.11.2026"), a live delivery's (any other handling the withdrawal is asked
    of, `WITHDRAWAL_OPERATIONS`) in its own (withdrawal.leave_from: "the fish may leave the farm from 25.11.2026";
    review of S-03 at 6776780, F-1)."""
    words = withdrawal.harvest_from if kind == WITHDRAWAL_KIND else withdrawal.leave_from
    return words(until, approximate)


def withdrawal_text(block, kind=WITHDRAWAL_KIND):
    """The withdrawal of a block as a sentence (`unsuitable_text`)."""
    return unsuitable_text(block.batch.code, block.until, block.approximate, kind)


def unsuitable_text(batch, until, approximate, kind=WITHDRAWAL_KIND):
    """The withdrawal of a batch (its code) and its end as a sentence, starting "Not suitable for harvest" (owner's words) for
    a harvest, and "Not suitable for a live delivery" for the other handling it is asked of (`WITHDRAWAL_OPERATIONS`: fish
    sold alive): of today's withdrawal, and of the one a person was shown (farm.handling.passed); each with its end in its own
    words (`end_text`): "… medicine withdrawal of B-2026-001: harvest from 25.11.2026."; "… of B-2026-001: the fish may leave
    the farm from 25.11.2026. Fish sold alive may be eaten."."""
    params = {'batch': batch, 'end': end_text(until, approximate, kind)}
    if kind != WITHDRAWAL_KIND:
        return _('Not suitable for a live delivery — medicine withdrawal of %(batch)s: %(end)s. Fish sold alive may '
                 'be eaten.') % params
    return _('Not suitable for harvest — medicine withdrawal of %(batch)s: %(end)s.') % params


def dated_before_text(batch, until, approximate, day, kind=WITHDRAWAL_KIND):
    """What the record of a harvest (a live delivery) says afterwards of a withdrawal that held the fish when it was recorded and began
    after the day it is dated (`HandlingWarning.held_today` asked about it): never that the fish were unfit that day (the law review's
    L2 of 02.01.2027)."""
    params = {'batch': batch, 'end': end_text(until, approximate, kind), 'day': _date(day)}
    if kind != WITHDRAWAL_KIND:
        return _('Held by a medicine withdrawal of %(batch)s on the day it was recorded (%(end)s): this live delivery is dated %(day)s, '
                 'before it.') % params
    return _('Held by a medicine withdrawal of %(batch)s on the day it was recorded (%(end)s): this harvest is dated %(day)s, before '
             'it.') % params


def fed_when(fed, unit):
    """When and where fish were last fed (a LastFed), as it is true: the feeding's moment on the clock of the unit it
    was given in, when it has a time; else its day, and that no time was recorded. A feeding without a time COUNTS
    from the end of its day (farm.feeding.read.fed_moment), but that is not a moment anybody fed at, so it is never
    printed as one (flow fault M-05: "Last fed 22.10.2026 00:00" for a feeding of 21.10). The unit of the feeding is
    named (S-01: the fish may have been fed in the unit they came from), and when that unit is on another clock than
    `unit`, the one handled, the moment is said on both: nobody fed at the converted time."""
    there = fed.record.unit
    if fed.timed:
        when = shown_moment(fed.moment, there)
    else:
        when = _('%(date)s (no time recorded: counted from the end of the day)') % {'date': _date(fed.record.date)}
    when = _('%(when)s in %(unit)s') % {'when': when, 'unit': there.code}
    here = shown_moment(fed.moment, unit)
    if fed.timed and there.pk != unit.pk and here != shown_moment(fed.moment, there):
        when = _('%(when)s (%(here)s on the clock of %(unit)s)') % {'when': when, 'here': here, 'unit': unit.code}
    return when


def fed_at(fed, unit):
    """The time of a feeding given on the handling's own day, as recorded: 09:00, or that none was; and the unit it was
    given in when that is not `unit`, the one handled (the fish came out of it that day, RULES case 5: "09:00 in
    T-01"), as `fed_when` names it for a feeding of a day before."""
    at = formats.time_format(fed.record.time, 'TIME_FORMAT') if fed.timed else _('no time recorded')
    if fed.record.unit_id != unit.pk:
        at = _('%(when)s in %(unit)s') % {'when': at, 'unit': fed.record.unit.code}
    return at


def last_fed_said(fed, unit, today):
    """When the fish in `unit` were last fed (`fed`: a LastFed or None), in a few words beside a figure: the meal board (A4)
    and the sentence on the unit after a save (A9): the day, the hour as recorded or that none was, and the unit when it was
    another one (`fed_at`). What a feeding without an hour counts from is a fast's matter, said there (`fed_when`)."""
    if fed is None:
        return _('no feeding recorded')
    if fed.hidden:                     # (FED-LATE-2) in a cell the person may not read: neither its day nor its unit
        return _('last fed in confidential work')
    if fed.record.date == today:
        return _('last fed today (%(at)s)') % {'at': fed_at(fed, unit)}
    return _('last fed %(date)s (%(at)s)') % {'date': _date(fed.record.date), 'at': fed_at(fed, unit)}


def _fed_hidden(record):
    """Whether the feeding a fast counts from is hidden from whoever is looking (core.sealing.hidden_among, once a
    request): its words name it (core.sealing.naming), whoever is looking, so words stored with it are judged by it."""
    sealing.name(FeedingRecord, [record.pk])
    if sealing.who() is None or not any(sealing.reach().hidden.values()):
        return False
    known = sealing.memo(('fast feedings hidden',), dict)
    if record.pk not in known:
        known[record.pk] = bool(sealing.hidden_among(FeedingRecord, [record.pk]))
    return known[record.pk]


@dataclass(frozen=True)
class HandlingWarning:
    """One warning of the check (the contract's Warning; named so as not to hide Python's own Warning)."""
    warning: str                         # AcknowledgedWarning: withdrawal | fasting
    kind: str                            # HandlingKind
    unit: object
    day: date
    block: withdrawal.WithdrawalBlock = None
    last_fed_at: datetime = None
    fasted_hours: Decimal = None
    rule: HandlingRule = None
    fasted_degree_days: Decimal = None   # a harvest's purging: the degree-days since the last feeding
    accrual: object = None               # how they were found (farm.water.degree_days.Accrual)
    shared: bool = False                 # a withdrawal: the unit holds fish of other batches beside the held one
    fed: object = None                   # a fast: the feeding it counts from (farm.feeding.read.LastFed), for the words
    # A withdrawal that holds the unit's fish TODAY, asked of a harvest (a live delivery) dated before it, on a day no
    # block held them (core-fixes-6a-2 B6): asked and logged as critical, never refused (`held_today`).
    held_today: bool = False

    @property
    def required_hours(self):
        return self.rule.min_fasting_hours if self.rule is not None else None

    @property
    def required_degree_days(self):
        return self.rule.min_fasting_degree_days if self.rule is not None else None

    def key(self):
        """What the person saw, as text: a change in it asks them again."""
        if self.warning == AcknowledgedWarning.WITHDRAWAL:
            block = self.block
            shared = ':shared' if self.shared else ''
            today = ':today' if self.held_today else ''
            return f'withdrawal:{block.batch.pk}:{block.until}:{block.approximate}:{block.reason}{shared}{today}'
        return (f'fasting:{self.rule.pk}:{self.required_hours}:{self.required_degree_days}:{self.fasted_degree_days}:'
                f'{self.last_fed_at.isoformat()}')

    def message(self):
        """The warning in the person's language (the activity log builds it in English)."""
        if self.warning == AcknowledgedWarning.WITHDRAWAL and self.held_today:
            params = {'batch': self.block.batch.code, 'end': end_text(self.block.until, self.block.approximate, self.kind),
                      'day': _date(self.day)}
            text = (_('Held today by a medicine withdrawal of %(batch)s (%(end)s): this harvest is dated %(day)s, before '
                      'it, and is asked about and logged as critical.') if self.kind == WITHDRAWAL_KIND else
                    _('Held today by a medicine withdrawal of %(batch)s (%(end)s): this live delivery is dated %(day)s, '
                      'before it, and is asked about and logged as critical.')) % params
            reason = self.block.said()
            return f'{text} {reason}' if reason else text
        if self.warning == AcknowledgedWarning.WITHDRAWAL:
            text = withdrawal_text(self.block, self.kind)
            if self.shared and self.kind != WITHDRAWAL_KIND:          # a live delivery: no harvest to speak of
                text += ' ' + _('It holds every fish in %(unit)s: the fish of different batches in one unit cannot be '
                                'told apart when they are caught.') % {'unit': self.unit.code}
            elif self.shared:
                text += ' ' + _('It holds every fish in %(unit)s: the fish of different batches in one unit cannot be '
                                'told apart at a harvest.') % {'unit': self.unit.code}
            reason = self.block.said()             # for whoever is looking now: its words are stored too (B1)
            return f'{text} {reason}' if reason else text
        text = fast_text(self.kind, self.unit, self.day, self.fed, self.last_fed_at,
                         (self.fasted_hours, self.required_hours), (self.fasted_degree_days, self.required_degree_days))
        counted = accrual_text(self.accrual) if self.fed is None or not _fed_hidden(self.fed.record) else ''
        return f'{text} {counted}' if counted else text


def fast_text(kind, unit, day, fed, last_fed_at, hours, degree_days):
    """A fast too short as a sentence: when the fish were last fed (`fed`: the feeding, a LastFed; None: only its moment
    `last_fed_at` is known), how long before `day` that was and what the rule of the `kind` asks for (`hours` and
    `degree_days`: what was fasted and what is asked, None where the rule asks for none). THE words of it: the warning's
    (HandlingWarning.message) and those of what was gone past (farm.handling.passed), from the figures stored then."""
    (fasted_hours, required_hours), (fasted_degree_days, required_degree_days) = hours, degree_days
    params = {'day': _date(day), 'kind': lower(HandlingKind(kind).label),
              'asked': asks_text(required_hours, required_degree_days)}
    if fed is not None and _fed_hidden(fed.record):
        # A feeding the person may not read (in a cell): when and where it was given is the cell's. The words of a
        # fast are stored with the operation (core.audit.sealed) and read later by people who may not read it.
        return _('The fish were last fed inside confidential work that is not shared with you: the %(kind)s rule '
                 'asks for %(asked)s.') % params
    if fed is not None and fed.record.date >= day:
        # Fed on the handling's own day: the handling has no time, so no fast is counted, and the sentence does not
        # say "0.0 h before" a day the feeding is on, nor name a moment after it (M-05).
        return _('Fed on the day of the handling itself (%(at)s): no fast before %(day)s; the %(kind)s rule asks '
                 'for %(asked)s.') % {**params, 'at': fed_at(fed, unit)}
    return _('Last fed %(moment)s, %(fasted)s before %(day)s: the %(kind)s rule asks for %(asked)s.') % {
        **params,
        'moment': fed_when(fed, unit) if fed is not None else shown_moment(last_fed_at, unit),
        'fasted': both_text(None if required_hours is None else hours_text(fasted_hours),
                            None if required_degree_days is None else degree_days_text(fasted_degree_days))}


@dataclass
class Assessment:
    """The check's result for a dialog: the warnings, and the plain lines it says besides (when the fish were
    last fed, the rule, a withdrawal not checked, for a harvest the earliest suitable date)."""
    kind: str
    unit: object
    day: date
    batch: object = None
    warnings: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    earliest: object = None              # a harvest's Earliest (the latest of its batches)
    # Whether a medicine withdrawal was asked of the fish (a harvest, a live delivery) and could be: False when no provider
    # is registered (the health records not in), which refuses a harvest for food (core-fixes-6a-2 B5: it failed open).
    withdrawal_checked: bool = True

    @property
    def fingerprint(self):
        """The warnings as the acknowledgement box carries them; '' when there are none."""
        if not self.warnings:
            return ''
        keys = '|'.join(sorted(warning.key() for warning in self.warnings))
        return hashlib.sha256(keys.encode()).hexdigest()[:20]

    def messages(self):
        return [warning.message() for warning in self.warnings]

    @property
    def second_person(self):
        """Why these warnings cannot be gone past by a tick, or '': a second person must approve (M-27)."""
        return second_person_text() if needs_second_person(self) else ''


def _batches_in(unit, day, batch=None):
    """(the batches a harvest, a transport or a grading of the unit handles, as one group, and whose feedings are theirs):
    those in the unit at the start of the day or at its end (farm.feeding.read.handled). They are its production fish; the
    cleaner fish when the handling names a batch of them, or when they are alone in the unit (FED-3, FED-V1: a transport of
    lumpfish was checked with the salmon's feedings, and of lumpfish alone with none)."""
    fish = handled(unit, day, batch)
    return (list(Batch.all_objects.filter(pk__in=fish.batch_ids).select_related('species').order_by('code')), fish)


def assess(kind, unit, day, batch=None, with_earliest=True, operation=None, at=None):
    """The warnings and notes of handling the fish of `batch` (or every batch) in `unit` on `day`; for a harvest and a
    live delivery, with the earliest suitable date among the notes, of a delivery the site's last health control too
    (`with_earliest`: the save, which needs only the warnings, leaves them). `operation`: the stock operation the handling is, when known (a live delivery is a transport
    whose withdrawal is asked: `asks_withdrawal`). `at`: the moment the fast is counted to when the handling fulfils a
    plan of that day with a time (farm.handling.fasting.at_of, REVIEW-06-08 L9); None: the start of the day."""
    result = Assessment(kind, unit, day, batch)
    # The fish of the unit are one group (S-01, S-02): the fast and the withdrawal are the unit's, whichever batch the
    # handling names; `batch` only says which fish the operation books.
    batches, fish = _batches_in(unit, day, batch)
    asked = asks_withdrawal(kind, operation)
    if asked:
        _withdrawal(result, batches)
    _fasting(result, batches, fish, at)
    if asked and with_earliest:
        _earliest(result, batches)
    if operation == OperationKind.DELIVERY and with_earliest:
        result.notes.extend(controls.before_delivery(unit, day))        # how old the last health control is (LAW-16)
    return result


def check(kind, unit, day, batch=None):
    """The warnings of handling the fish of `batch` (or every batch) in `unit` on `day` (assess)."""
    return assess(kind, unit, day, batch).warnings


def in_force_of(units, day=None):
    """{unit id: [block]} of every unit given: the withdrawal blocks in force for its fish on `day` (None: the unit's
    own today), those whose `until` is after the day, or unknown. None when no provider is registered: not checked."""
    found = withdrawal.blocks_of(units, day)
    if found is None:
        return None
    days = {unit.pk: day or local_today(unit) for unit in units}
    return {unit_id: [block for block in blocks if block.until is None or block.until > days[unit_id]]
            for unit_id, blocks in found.items()}


def in_force_now(units):
    """{unit id: [block]} of the units with a medicine withdrawal in force today, the units without one left out; empty
    when no provider is registered. The one read of it for the pages and the readers (the production units' row badge,
    the monitoring cards); it lived in a views module (the data-layering audit, L-10)."""
    found = in_force_of(units)
    return {unit_id: blocks for unit_id, blocks in (found or {}).items() if blocks}


def held_apart(batch, named=None):
    """Whether a withdrawal of `batch` is kept apart from a harvest of the production fish beside it: its fish are
    cleaner fish (and it is not the batch the handling itself names). THE one place that says it (review F-05; the
    module's docstring), for the check, the earliest date, the plan rows and the harvests inside a withdrawal."""
    return batch.species.is_cleaner_fish and (named is None or batch.pk != named.pk)


def _apart(blocks, named=None):
    """(the blocks that hold a harvest, those of cleaner fish beside the production fish: `held_apart`)."""
    holding, beside = [], []
    for block in blocks:
        (beside if held_apart(block.batch, named) else holding).append(block)
    return holding, beside


def _in_force(unit, day, named=None):
    """(the blocks in force that hold a harvest of `unit` on `day`, those of cleaner fish beside the production fish:
    `held_apart`); None when no provider is registered."""
    found = in_force_of([unit], day)
    return None if found is None else _apart(found[unit.pk], named)


def in_force(unit, day):
    """The withdrawal blocks in force that hold a harvest of the fish in `unit` on `day`: of EVERY production batch
    with fish in it (the registry says which; cleaner fish beside them are kept apart, `held_apart`): their `until` is
    after the day, or unknown. None when no provider is registered: not checked.
    It takes no batch on purpose (S-02): the fish of a unit are handled together, so a withdrawal is never asked of
    one of its batches alone."""
    found = holding_of([unit], day)
    return None if found is None else found[unit.pk]


def holding_of(units, day=None):
    """{unit id: `in_force` of the unit} of every unit given, in one read of the registry (`in_force_of`: one reader
    per site's day, the same number of queries for fifty units as for one); `day` None: each unit's own today. None
    when no provider is registered: not checked."""
    found = in_force_of(units, day)
    return None if found is None else {unit_id: _apart(blocks)[0] for unit_id, blocks in found.items()}


def plan_text(unit, day):
    """What the medicine withdrawal says to a harvest planned for `day` (11-G5), '' when nothing holds the fish then: the
    batches held and from when they may be harvested, or that it is not checked. A plan is warned, never refused."""
    found = in_force(unit, day)
    if found is None:
        return _('The medicine withdrawal is not checked.')
    if not found:
        return ''
    return _('The fish are still in a medicine withdrawal on %(date)s (%(ends)s): a harvest for food is refused then.') % {
        'date': _date(day), 'ends': '; '.join(f'{block.batch.code}: {end_text(block.until, block.approximate)}'
                                              for block in found)}


def cleaner_text(unit, block, kind=WITHDRAWAL_KIND):
    """The note of a harvest dialog about cleaner fish under a withdrawal beside the fish harvested; of a live delivery's
    dialog (any other handling the withdrawal is asked of) in a delivery's words, its end as `end_text` says it (the
    verification of the S-03 follow-up, can-follow 2: the delivery dialog spoke of a harvest)."""
    params = {'unit': unit.code, 'batch': block.batch.code, 'end': end_text(block.until, block.approximate, kind)}
    if kind != WITHDRAWAL_KIND:
        return _('Cleaner fish in %(unit)s are in a medicine withdrawal (%(batch)s, %(end)s): keep them out of the '
                 'live delivery.') % params
    return _('Cleaner fish in %(unit)s are in a medicine withdrawal (%(batch)s, %(end)s): keep them out of the '
             'harvest.') % params


def _not_asked(batches, day):
    """The codes of the batches nobody was asked of whether they were given medicine before they came
    (Batch.medicine_before blank: taken in before it was asked, HLT-2), while a withdrawal of unknown end from then could
    still hold them (the platform's days of an unknown end, from the day they came)."""
    blank = [batch for batch in batches if not batch.medicine_before]
    if not blank:
        return []
    came = stock_read.arrivals(batch.pk for batch in blank)
    since = day - unknown_withdrawal_days() * DAY
    return sorted(batch.code for batch in blank if batch.pk in came and came[batch.pk][0] >= since)


def _withdrawal(result, batches=()):
    """The withdrawal warnings of a handling of the unit: one per block in force for any production fish in it,
    whichever batch the handling names. A block is `shared` when the unit holds fish of another batch that day too (the
    stock's presence, as the registry's provider reads it), which the warning then says. A block of cleaner fish beside
    them is a note, not a warning (`held_apart`)."""
    unit, day = result.unit, result.day
    found = _in_force(unit, day, result.batch)
    if found is None:
        result.withdrawal_checked = False
        result.notes.append(_('Medicine withdrawal not checked: the health records are not in yet.'))
        return
    blocks, beside = found
    present = Presence.of_units([unit.pk], since=day).batches_during(unit.pk, day) if blocks else set()
    for block in blocks:
        result.warnings.append(HandlingWarning(AcknowledgedWarning.WITHDRAWAL, result.kind, unit, day, block=block,
                                               shared=bool(present - {block.batch.pk})))
    # One note per cleaner-fish batch, with its latest end (review V-03: a batch held by two causes gave two notes
    # with different ends); an unknown end is the latest of all.
    latest = {}
    for block in beside:
        known = latest.get(block.batch.pk)
        if known is None or (known.until is not None and (block.until is None or block.until > known.until)):
            latest[block.batch.pk] = block
    result.notes.extend(cleaner_text(unit, block, result.kind) for block in latest.values())
    if not blocks and not beside:
        blank = _not_asked(batches, day)
        result.notes.append(_('No medicine withdrawal in force.') if not blank else _(
            'No medicine withdrawal is recorded, and it was not asked whether these fish were given medicine before they '
            'were taken in (%(batches)s): ask who delivered them, and answer it in the batch’s details (Production '
            'units).') % {'batches': ', '.join(blank)})
    today = local_today(unit)
    if not blocks and day < today:
        # Dated before a withdrawal that holds the unit's fish today (a harvest for food refused today, entered again
        # dated the day before the course, or a late entry that looks the same): asked, and logged as critical when gone
        # on with; never refused (core-fixes-6a-2 B6, REVIEW-1 of core-fixes-6a L7).
        held, _beside = _in_force(unit, today, result.batch)
        result.warnings.extend(HandlingWarning(AcknowledgedWarning.WITHDRAWAL, result.kind, unit, day, block=block,
                                               held_today=True) for block in held)


def unfed_text(day, since):
    """What is said of fish no feeding of which is recorded before `day`, as far back as the rule looks (`since`, a day;
    None: any day): never that they have fasted."""
    if since is None:
        return _('No feeding of these fish is recorded before %(day)s: the fast is not checked.') % {'day': _date(day)}
    return _('No feeding of these fish is recorded in the %(days)d days before %(day)s: the fast is not checked.') % {
        'days': LOOKBACK_DAYS, 'day': _date(day)}


def _fasting(result, batches, fish, at=None):
    unit, day = result.unit, result.day
    if not batches:
        return
    # one species per unit among the production fish (the stock service's rule); cleaner fish may be of several, and the one
    # the handling names says its own
    named = result.batch is not None and result.batch.pk in fish.batch_ids
    species = (result.batch if named else batches[0]).species
    requirement = fasting.requirement_of(result.kind, species)
    label = lower(HandlingKind(result.kind).label)
    if requirement is None:
        result.notes.append(_('No handling rule for %(kind)s: the fast is not checked (Reference data › Handling '
                              'rules).') % {'kind': label})
    since = fasting.fed_since(requirement, day)     # as far back as the rule needs: any day for degree-days
    fed = last_fed_of([(unit, day, fish.batch_ids, since)], target=fish.target)[unit.pk]
    if fed is None:
        result.notes.append(unfed_text(day, since))
        return
    batch_ids = [each.pk for each in batches]
    water = None
    if requirement is not None and requirement.degree_days is not None:
        water = BatchWater(batch_ids, local_today(unit), fed.record.date + DAY)
    done = fasting.fasted(unit, day, fed, requirement, water, batch_ids, at=at)
    # The fish's actual fast against the longest the rule allows (REVIEW-1 of core-fixes-5, M3): said, never a block, as a
    # fast stopped early or a plan handled late in its day may run longer than the sources allow. Before the
    # question of a fast too short: a purge in degree-days is short and past its hours at once in cold water (HLT-4).
    maximum = requirement.rule.max_fasting_hours if requirement is not None and requirement.rule is not None else None
    if maximum is not None and done.hours > maximum and fed.hidden:
        result.notes.append(_('The fish have fasted longer than the %(kind)s rule’s maximum of %(maximum)s.')
                            % {'kind': label, 'maximum': hours_text(maximum)})
    elif maximum is not None and done.hours > maximum:
        result.notes.append(_('The fish have fasted %(fasted)s, longer than the %(kind)s rule’s maximum of %(maximum)s.')
                            % {'fasted': hours_text(done.hours), 'kind': label, 'maximum': hours_text(maximum)})
    if requirement is not None and not done.ok:
        # ONE line (flow fault M-05): the warning says when the fish were fed, how long before the day and what the
        # rule asks; the notes do not say the same feeding a second time. What is stored is unchanged: the moment the
        # feeding counts from (`last_fed_at`) and the hours.
        result.warnings.append(HandlingWarning(
            AcknowledgedWarning.FASTING, result.kind, unit, day, last_fed_at=fed.moment, fasted_hours=done.hours,
            rule=requirement.rule, fasted_degree_days=done.degree_days, accrual=done.accrual, fed=fed))
        return
    if fed.hidden:                     # (FED-LATE-2) when, where and how long before is the cell's; that the rule is met is not
        result.notes.append(
            _('The fish were last fed inside confidential work that is not shared with you.') if requirement is None else
            _('The fish were last fed inside confidential work that is not shared with you: their fast is as long as the '
              '%(kind)s rule asks, %(asked)s.') % {'kind': label, 'asked': requirement.text()})
        return
    if fed.record.date >= day:
        result.notes.append(_('Fed on the day of the handling itself (%(at)s).') % {'at': fed_at(fed, unit)})
    else:
        result.notes.append(_('Last fed %(when)s: %(fasted)s before %(day)s.') % {
            'when': fed_when(fed, unit), 'fasted': done.text(requirement), 'day': _date(day)})
    if requirement is None:
        return
    result.notes.append(_('The %(kind)s rule for %(species)s asks for %(asked)s.') % {
        'kind': label, 'species': species.shown_name, 'asked': requirement.text()})
    counted = accrual_text(done.accrual)
    if counted:
        result.notes.append(counted)


# ---- the earliest suitable harvest date ---------------------------------------------------------------
WITHDRAWAL, PURGING = 'withdrawal', 'purging'


@dataclass(frozen=True)
class Earliest:
    """When fish may first be harvested: the later of the end of their medicine withdrawal and the first day their purge
    can be complete, and which of the two decides (`decides`; '' when nothing holds them). `day` is None when it cannot
    be known: the withdrawal's end is unknown. With no feeding of the fish on record nothing is known of their fast, which
    is no fast: `unfed`, and `text` says it. Read from the stored facts, nothing is stored."""
    batch: object
    day: date | None
    decides: str
    until: date | None = None             # the end of the withdrawal (the latest of the batch's blocks)
    approximate: bool = False             # ... projected
    unknown: bool = False                 # a block of unknown end holds the fish
    stop_by: date | None = None           # the last day they may be fed for the purge to be complete on `day`
    stop_at: datetime | None = None       # ... or the moment feeding must stop, when the fast starts inside a day
    degrees_unknown: bool = False         # the purge's degree-days cannot be worked out: no temperature
    kind: str = WITHDRAWAL_KIND           # the handling it is of: a harvest, or a transport (a live delivery)
    unfed: date | None = None             # no feeding of them is recorded before this day, the one asked: no fast is known
    unfed_since: date | None = None       # ... as far back as the rule looks (None: any day)

    def holds(self, day):
        """Whether a harvest (a live delivery) on `day` is earlier than the earliest suitable one."""
        return bool(self.decides) and (self.day is None or day < self.day)

    def text(self, unfed=True):
        """Earliest suitable harvest date: 17.11.2026. Medicine withdrawal decides: harvest from 17.11.2026.
        A live delivery's in its own words (review of S-03 at 6776780, F-1): Earliest suitable live delivery date:
        17.11.2026. Medicine withdrawal decides: the fish may leave the farm from 17.11.2026; and the fast of a
        transport where a harvest has its purge. With no feeding on record, that the fast is not checked, also where
        nothing holds the fish; `unfed` False: the page says that itself."""
        never = unfed_text(self.unfed, self.unfed_since) if unfed and self.unfed is not None else ''
        if not self.decides:
            return never
        harvest = self.kind == WITHDRAWAL_KIND
        if self.day is None:
            text = (_('Earliest suitable harvest date: not known.') if harvest
                    else _('Earliest suitable live delivery date: not known.'))
        elif harvest:
            text = _('Earliest suitable harvest date: %(date)s.') % {'date': _date(self.day)}
        else:
            text = _('Earliest suitable live delivery date: %(date)s.') % {'date': _date(self.day)}
        if self.decides == WITHDRAWAL:
            text += ' ' + _('Medicine withdrawal decides: %(end)s.') % {
                'end': end_text(None if self.unknown else self.until, self.approximate, self.kind)}
        elif self.stop_by is not None or self.stop_at is not None:
            when = (formats.date_format(self.stop_at, 'DATETIME_FORMAT') if self.stop_at is not None
                    else _date(self.stop_by))
            text += ' ' + (_('Purging decides: feeding must stop by %(date)s.') if harvest
                           else _('The fast decides: feeding must stop by %(date)s.')) % {'date': when}
        else:
            text += ' ' + (_('Purging decides.') if harvest else _('The fast decides.'))
        if self.degrees_unknown:
            text += ' ' + _('Degree-days unknown: no temperature.')
        return f'{text} {never}' if never else text


def earliest(unit, batch, today=None, kind=WITHDRAWAL_KIND):
    """The Earliest suitable harvest date of `batch` in `unit` on the farm's `today`: the end of the medicine withdrawal
    of the fish in the unit (`in_force`: the registry's blocks of every production batch in it, S-02; of a cleaner fish
    `batch` its own too, `held_apart`; unknown when a block's end is) and the first day its purge can be complete if it is not
    fed again, which is `fasted` asked of each day from today on, from the last feeding. Nothing holds the fish when
    there is no withdrawal in force, no rule, no feeding recorded in the 31 days before (said: `Earliest.unfed`), or the
    fast is complete.
    `kind`: the handling it is asked for, a harvest (its purge), or a transport for a live delivery (the transport's
    fast, the rule a delivery's fast is checked by: KIND_OF_OPERATION), so a delivery's dialog says the earliest
    suitable date as a harvest's does (review of S-03 at 6776780, F-1)."""
    return earliest_of([(unit, batch)], today, kind)[(unit.pk, batch.pk)]


NOT_READ = object()         # `earliest_of(holding=...)` not given: it reads the withdrawals itself


def earliest_of(pairs, today=None, kind=WITHDRAWAL_KIND, holding=NOT_READ):
    """{(unit id, batch id): Earliest} of every (unit, batch) pair given: `earliest` of each, with what it reads read
    once for all of them (a page of fifty rows costs about what one row does): the withdrawals in force (`holding_of`,
    or `holding`, its answer on the same `today`, from a caller that has it already: it must hold every unit of the
    pairs, a unit missing from it is an error, never a unit without a withdrawal; None, no provider, holds nothing as
    `earliest` alone), the rule of each species, the last feedings of the units (`last_fed_of`) and the water of the
    batches (`BatchWater.of_each`: each batch's water is the one it has read alone)."""
    pairs = list({(unit.pk, batch.pk): (unit, batch) for unit, batch in pairs}.values())
    units = list({unit.pk: unit for unit, _batch in pairs}.values())
    days = {unit.pk: local_today(unit) if today is None else today for unit in units}
    if holding is NOT_READ:
        holding = holding_of(units, today)
    if holding is None:                         # no provider registered: not checked, nothing holds (`in_force`)
        holding = {unit.pk: [] for unit in units}
    # A cleaner fish's own withdrawal, kept apart from a harvest of the fish beside it, holds its own handling: the date said
    # is the one the check's warning gives (`_in_force`, `named`).
    beside = {unit.pk: unit for unit, batch in pairs if held_apart(batch)}
    apart = in_force_of(list(beside.values()), today) or {} if beside else {}

    def held(unit, batch):
        return _apart(apart[unit.pk], batch)[0] if held_apart(batch) and unit.pk in apart else holding[unit.pk]

    requirements = {}
    for _unit, batch in pairs:
        if batch.species_id not in requirements:
            requirements[batch.species_id] = fasting.requirement_of(kind, batch.species)

    def asks(batch):
        requirement = requirements[batch.species_id]
        return requirement is not None and requirement.asks

    # The unit's last feeding, not the batch's (S-01): of its production fish, or of its cleaner fish when the batch is one
    # of them (farm.feeding.read.handled).
    # Looked for as far back as the rule needs (`fasting.fed_since`: any day when a batch's rule asks degree-days).
    asking = [(unit, days[unit.pk], batch) for unit, batch in pairs if asks(batch)]
    fish = {(unit_id, batch_id): each for (unit_id, _day, batch_id), each in handled_of(asking).items()}
    bounds, groups = defaultdict(list), defaultdict(dict)
    for unit, day, batch in asking:
        group = fish[(unit.pk, batch.pk)]
        groups[group.target][unit.pk] = (unit, day, group.batch_ids)
        bounds[(group.target, unit.pk)].append(fasting.fed_since(requirements[batch.species_id], day))
    since = {key: None if None in found else min(found) for key, found in bounds.items()}
    last = {target: last_fed_of([(*group, since[(target, unit_id)]) for unit_id, group in units.items()], target=target)
            for target, units in groups.items()}
    fed = {pair: last[group.target][pair[0]] for pair, group in fish.items()}
    # The water `earliest` reads for a purge in degree-days: the batch's, from the day after the unit's last feeding (the
    # fast is counted forward from it, and its start backward to it at most): the batches fed on one day are read
    # together, whatever day each came (REVIEW-2, N-3).
    watered = {(unit.pk, batch.pk): (batch.pk, days[unit.pk], fed[(unit.pk, batch.pk)].record.date + DAY)
               for unit, batch in pairs
               if fed.get((unit.pk, batch.pk)) is not None and requirements[batch.species_id].degree_days}
    waters = BatchWater.of_each(watered.values())
    return {(unit.pk, batch.pk): _earliest_from(
        unit, batch, days[unit.pk], kind, held(unit, batch), requirements[batch.species_id],
        fed.get((unit.pk, batch.pk)), waters[watered[(unit.pk, batch.pk)]] if (unit.pk, batch.pk) in watered else None)
        for unit, batch in pairs}


def _earliest_from(unit, batch, today, kind, blocks, requirement, fed, water):
    """`earliest` of one pair from what `earliest_of` read: the blocks in force that hold the unit's fish, the rule,
    the unit's last feeding as far back as its rule looks (None: none, or not read because the rule asks
    nothing) and the batches' water (when the rule asks for degree-days)."""
    dated = [block for block in blocks if block.until is not None]
    unknown = len(dated) < len(blocks)
    latest = max(dated, key=lambda block: block.until, default=None)
    purge_day, degrees_unknown, unfed = None, False, {}
    if requirement is not None and requirement.asks:
        since = fasting.fed_since(requirement, today)
        if fed is None or (since is not None and fed.record.date < since):      # older: another batch's rule looked further
            unfed = {'unfed': today, 'unfed_since': since}
        else:
            # The one search for the day the fast is complete (`fasting.complete_on`: the walk's own).
            complete = fasting.complete_on(unit, fed, requirement, water, [batch.pk])
            if complete is None:
                degrees_unknown = True              # never reached at these temperatures: said as unknown
            elif complete > today:
                purge_day = complete
    if unknown:
        return Earliest(batch, None, WITHDRAWAL, latest.until if latest else None, unknown=True,
                        degrees_unknown=degrees_unknown, kind=kind, **unfed)
    if latest is not None and (purge_day is None or latest.until >= purge_day):
        return Earliest(batch, latest.until, WITHDRAWAL, latest.until, latest.approximate,
                        degrees_unknown=degrees_unknown, kind=kind, **unfed)
    if purge_day is not None:
        start = fasting.start_of_fast(unit, purge_day, requirement, water, batch.pk, since=fed.record.date + DAY)
        # of a last feeding in a cell the person may not read the day feeding stopped is its day: the date alone is said
        stop_by, stop_at = (None, None) if fed.hidden else stop_of(unit, start, fed)
        return Earliest(batch, purge_day, PURGING, latest.until if latest else None,
                        latest.approximate if latest else False, stop_by=stop_by, stop_at=stop_at,
                        degrees_unknown=degrees_unknown, kind=kind)
    if degrees_unknown:                         # the purge cannot be worked out: not known, and said
        return Earliest(batch, None, PURGING, degrees_unknown=True, kind=kind)
    return Earliest(batch, today, '', kind=kind, **unfed)


def stop_of(unit, start, fed):
    """(the last day the fish may be fed, the moment feeding must stop) of the fast `start` (fasting.start_of_fast) for
    fish last fed as `fed`; one of the two, or neither when the start cannot be worked out. A fast that starts at the
    start of a day after the last feeding's day: the day before (fed that day, it is complete). A fast that starts inside
    a day (real hours on the night the clocks go forward: 23:00; a rule that is not whole days: 12:00), or on the day of
    the last feeding: the moment itself, so the sentence never names a day before the feeding the earliest date was worked
    out from (review 2 of core-fixes-2, M1: "feeding must stop by 24.03" for fish fed on the 25th, first ready on the
    29th)."""
    starts = start.starts_at
    if starts is None:
        return None, None
    if elapsed.between(start_of(starts.date(), unit), starts) == timedelta(0) and fed.record.date < starts.date():
        return starts.date() - DAY, None
    return None, starts


def _earliest(result, batches):
    """A harvest's (a live delivery's) earliest suitable date among the notes: of its batches, the latest."""
    found = earliest_of([(result.unit, batch) for batch in batches], kind=result.kind).values()
    held = [each for each in found if each.decides]
    if not held:
        return
    result.earliest = max(held, key=lambda each: (each.day is None, each.day or date.min))
    result.notes.append(result.earliest.text(unfed=False))          # `_fasting` has said it


def require_acknowledged(assessment, seen, field='handling_ack', user=None, refused=None):
    """Refuses a save with warnings the person has not gone on past exactly as they are now (`seen`: the
    fingerprint the form's box carried); they are asked, or asked again. `assessment` has `warnings` and a
    `fingerprint` (an Assessment, or the treatment's over its units, or an experiment's start). The error is
    reported on `field`, the name of the form's box. `user` is the person going
    on (for the second-person hook); `refused(errors)` makes the error raised (a ValidationError by default; the withdrawal
    guard raises its WithdrawalChanged, which carries what it found)."""
    refused = refused or ValidationError
    # The setting first (flow fault M-27): where a second person must approve, a tick cannot go on, so the person is
    # told that before they are asked to tick, not after; the dialog shows the same sentence in the place of its box
    # (`needs_second_person`).
    if needs_second_person(assessment, user):
        raise refused({field: second_person_text()})
    if assessment.warnings and seen != assessment.fingerprint:
        if not seen:
            message = _('Tick the box to go on despite these warnings.')
        else:
            message = _('The warnings changed since the form was shown: read them again, and tick the box to go on.')
        raise refused({field: message})


def second_person_text():
    return _('A second person must approve going on past a medicine withdrawal (the platform owner’s setting), and '
             'that approval cannot be given here yet.')


def needs_second_person(assessment, user=None):
    """Whether going on past these warnings waits for a second person: a withdrawal warning is among them and the
    platform owner asks for the second approval (`second_person_must_approve`, the one place the setting is read). The
    save refuses then whatever is ticked, and a dialog says so where its box would be."""
    kinds = sorted({str(getattr(warning, 'warning', '')) for warning in assessment.warnings}
                   & {str(kind) for kind in WITHDRAWAL_WARNINGS})
    return bool(kinds) and bool(second_person_must_approve(user, kinds, assessment))


# The warnings about fish that may go, or have gone, to food medicated: a withdrawal in force before a harvest or a live
# delivery, and the withdrawal guard's (farm.health.withdrawal.guarded) harvest or live delivery inside a withdrawal and
# fish freed from one.
WITHDRAWAL_WARNINGS = (AcknowledgedWarning.WITHDRAWAL, WithdrawalWarning.HARVESTED, WithdrawalWarning.DELIVERED,
                       WithdrawalWarning.RELEASED)


def second_person_must_approve(user, kinds, record):
    """THE hook of the platform owner's setting "a second person approves a withdrawal acknowledgement" (owner answer
    2026-11-06, audit F-164): `user` is the person about to go on, `kinds` the withdrawal warnings (WITHDRAWAL_WARNINGS)
    they go on past, `record` what they acknowledge (the assessment or the withdrawal change: its warnings, messages and
    fingerprint), so the approval flow can name both people and what was approved.
    It is the one place that setting is consulted (require_acknowledged, every dialog's save): the platform owner's
    setting (core.platform.second_approval_required). The second person's approval flow does not exist yet, so the
    setting FAILS CLOSED (cross review F4): ticked, going on past a withdrawal is refused, saying a second person must
    approve and that the approval cannot be given here yet; nobody goes on alone. Unticked (the default), one person's
    acknowledgement goes on, stored and logged as critical."""
    from core import platform
    return platform.second_approval_required('withdrawal')


def acknowledge(record, assessment):
    """Stores the warnings a person went on past, one row each, with what they were shown, on the stock
    operation or the treatment (`record`) they were given for. A withdrawal's row keeps its source by its key and what
    holds the fish in the words anybody may read (core.audit.said_by_nobody): the words the person was shown are the
    record's log entry's, sealed with what they name (core.audit.sealed; REVIEW-1 of core-fixes-6a, M2)."""
    link = {'treatment': record} if isinstance(record, Treatment) else {'operation': record}
    rows = []
    for warning in assessment.warnings:
        if warning.warning == AcknowledgedWarning.WITHDRAWAL:
            block = warning.block
            rows.append(HandlingAcknowledgement(
                **link, warning=warning.warning, withdrawal_until=block.until,
                withdrawal_approximate=block.approximate,
                withdrawal_reason=audit.said_by_nobody(block.said)[:500], batch=block.batch,
                withdrawal_source=withdrawal.source_key(block.source), dated_before=warning.held_today))
        else:
            rows.append(HandlingAcknowledgement(
                **link, warning=warning.warning, last_fed_at=warning.last_fed_at,
                feeding=warning.fed.record if warning.fed is not None else None,
                fasted_hours=warning.fasted_hours, required_hours=warning.required_hours,
                fasted_degree_days=warning.fasted_degree_days, required_degree_days=warning.required_degree_days,
                rule=warning.rule))
    HandlingAcknowledgement.objects.bulk_create(rows)
    return rows


def withdrawals_gone_past(operations):
    """What the operations of `operations` (ids) went on past, of the withdrawals their own check asked about: [(operation,
    the batch held, the withdrawal's source, the end it was given for)] by ids."""
    return HandlingAcknowledgement.objects.filter(
        operation_id__in=operations, warning=AcknowledgedWarning.WITHDRAWAL, batch__isnull=False).values_list(
        'operation_id', 'batch_id', 'withdrawal_source', 'withdrawal_until')
