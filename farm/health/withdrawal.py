"""The medicine withdrawal of the fish, worked out on read from stored facts only: the live treatments with
a medicine, the stock ledger and the water samples (health-maturity §4b). Nothing is stored, so voiding a
treatment, correcting a temperature or a backdated transfer changes the answer at once (the source stored a
date that started at the click and survived a resolved disease, HLT-01, HLT-02).

The rules, for a batch b and a treatment T with a medicine:

0. **The withdrawal is per species** (the rows of MedicineWithdrawal, Setup › Reference data › Medicines): the row
   for b's species, else the row for every species, else none, and `resolve` is the one place that says which
   (`row_for`). A row states days, degree-days or both, as the SPC does, and the farm's safety margin on top:
   used = value × (1 + margin ÷ 100), rounded up (`Rule`); with no margin the label value is used as it is. A row
   the vet has set (the product text gives none for these fish) counts for at least the platform's minimum in
   degree-days (`Rule.least`; LAW-4: restkontrollforskriften § 9b, 500).
   **The prescription's own withdrawal** (`Treatment.withdrawal_degree_days`, `withdrawal_days`: what the vet wrote) counts
   where it is the longer, in degree-days and in days each, and is the rule of a medicine without a row (then for at least the
   same minimum); a shorter one shortens nothing. **A course given in a larger dose or for another length than the product text
   says** (farm/health/product_text.py) has the row's values lengthened by the platform's factor, 1.5 ((EU) 2019/6 art. 115
   no. 1 d); where the dose or the length of either is not known, the words say that it could not be compared.
   **No row for b's species, none for every species and none on the prescription: the end is unknown** (`until` None) and the warning says
   "no withdrawal is recorded for <species> of <medicine>: add it in Reference data › Medicines": never silently
   no withdrawal, never silently zero.
1. **It holds the fish that were exposed, not their batch** (flow fault S-03; the owner, 14.11.2026; the lots:
   `Reader.lots`, a lot = the fish of one batch in one unit over one stay, worked out on read, nothing stored):
   A. T reached the fish of b that were in one of T's units on a day from T's first day to its last (today at the
      latest; farm.stock.read.Presence.during: at any moment of the day, so fish that passed through a treated unit
      on a course day are reached), and in a unit the course was said to go on in when fish of it were moved there, from
      the day of the move (farm/health/courses.py). T's withdrawal of b is worked out for b (its species' row, rules 2 to 5).
   B. The hold follows those fish: every move out of a held lot, dated on or after the day the lot became held,
      holds the lot the fish go into, to the same end.
   C. A unit is held as a whole: a batch that is in a unit at any moment of a day a held lot is in it is held there
      from that day, to the same end, and stays held after either moves on (they can no longer be told apart; the
      owner's example: tank C held to 23.11). The unit's line names the batch and says how: "These fish shared T-03
      with B-2026-001 (treated in T-01)."; and when that batch was itself only held by sharing, the treated batch as
      the source: "These fish shared T-03 with B-2026-002, which waits with B-2026-001 (treated in T-01)."
   D. Not held: fish of b that left the treated unit before T's first day, or were never in it, in a unit no held
      fish came into. A lot ends the day its last fish leave the unit (it still holds that day: a harvest of that
      day lies inside); fish of the same batch that come into the unit later are another lot.
   E. An unknown end (rule 0, rule 6) holds the same fish.
   F. Medicine given before the fish came (`Treatment.before_batch`, farm/health/arrival.py) reached the whole batch: its
      lots in the units it was stocked into are held from the day it came, and B and C follow them from there. Not known
      whether any was given: the same lots, with an end unknown for want of a rule (rule 8) from that day.
   The withdrawal is asked of a DAY: the order of the operations within the day is not read (a move has no time), so
   fish that left a unit on the day held fish came into it are held too (over-warned, never under-warned).
   **Cleaner fish** (the owner, 16.11.2026, decision 6; farm.handling.check.held_apart): a held lot of production
   fish holds the unit as a whole, the cleaner fish beside it too, and their hold follows them where they are moved
   (B); a held lot of cleaner fish never makes another lot held: sharing a unit with held cleaner fish carries no
   hold onward, to production fish or to other cleaner fish (the production fish's harvest dialog says it as a note).
   **Degree-days are still the exposed batch's** (rule 3: the lowest daily mean among EVERY unit b is in, also a
   unit that was never treated: the latest end, the safe side), until a vet has said whether they follow the held
   fish alone (RULES F). So for a degree-day medicine an untreated sibling unit's water still moves the end, and
   deleting that unit or its loop stays blocked (`held_reached`).
   Of a course given before the fish came, the degree-days count from the day after they came: the water before is
   unknown and counts nothing, so the end is later, never earlier.
2. **Days**: day 1 is the day after T's last day, so the first day b may be harvested is the last day +
   the row's days (the margin applied) + 1.
3. **Degree-days**: the daily mean water temperature of b is added up from the day after T's last day until
   the sum reaches the row's degree-days (the margin applied); the next day is the first day b may be harvested.
   - The batch's daily water temperature and the sum are farm/water/degree_days.py's (`BatchWater.walk`, the one
     accrual, shared with the purging fast before a harvest): the lowest of the day's closed probe days and water
     samples at the unit's own places, else at its system's; a past day with nothing measured at the species' assumed
     temperature under its cap (0 °C without one, said in the warning); a mean of 0 °C or below adds nothing; a day
     not measured yet, or whose probe day is not closed yet, is projected. With b in several units that day, the
     lowest counts. The text says how many days came from each source.
   - **An end never moves earlier without a question.** A sum that needs a probe day not closed yet is "about" and
     ends tomorrow at the earliest (`waits`). A floor (farm.models.WithdrawalFloor: the end the withdrawal had, kept
     when a write nobody could be asked about, the daily closing of probe days or a landing, would have moved it
     earlier) holds the end at its day: `until` is the later of the days' own end (`worked_out`) and the floor, said
     in the text, until the floor's day passes or a person lifts it through the guard (farm/health/services.py). It
     holds an end in days (rule 2) as it holds one in degree-days, and keeps an end without a rule (rule 8) from giving
     up before its day.
4. Days and degree-days both given: the later end wins. Several treatments: each holds b on its own, and
   the latest end decides what the page shows.
5. Not reached by today, the rest is projected at the mean of the last 7 days with a temperature within
   30 days (`estimated`, shown as "about"). With none measured, at the species' assumed temperature when it has
   one (said so), else the end is unknown (`until` None): "record the water temperature". A running course
   (its last day ahead) is projected from the day after its last day.
6. **Medicated feed** (a feed of the type Medicated) that fed b on a day no live in-feed treatment of its unit
   covers holds b with an unknown end until such a treatment is recorded or the feeding is voided.
7. A voided treatment holds nothing (it is not live).
8. **An end unknown for want of a rule holds for a number of days only** (the owner's decision 10 of 17.11.2026; the
   platform owner's setting "An unknown withdrawal end holds for (days)", 180 until they set another): a withdrawal
   that has no rule to end by (rule 0: no row for the species; rule 6: medicated feed with no treatment) holds, and
   spreads as any other hold, to the day that many days after the course's last day (the medicated feeding's day),
   **and never before the fish have had the platform's minimum in degree-days** (500; LAW-4: 180 days of water below
   2.8 °C are fewer), counted as rule 3 counts them; degree-days that cannot be counted hold on, as rule 5's do.
   From the next day (`gives_up`) the fish are NOT held: no warning, nothing blocked. The course is then listed as an
   unresolved old course on the Treatments page and by `check_withdrawal` (`unresolved`), with what must be entered
   to give it an end. **It never applies to a degree-day withdrawal** (decision 11 of 18.11.2026, following decision
   9): degree-days that are short, or cannot be counted or projected for want of a temperature (rule 5: also a mean
   of 0 °C or below), hold until the farm records the water temperature or sets the species' assumed temperature,
   however old the course is; the unit's line and `describe` say both. A change of the setting is a change of a
   rule: it goes through the guard (`guarded_ceiling`), which asks when a shorter one would free fish held today, and
   when a longer one would hold fish again or bring a recorded harvest inside a withdrawal.

`until` is the first day b may be harvested; a withdrawal holds from the treatment's first day (or the
medicated feeding's day) to the day before `until`: a day before the treatment is not held. The health module
gives the harvest side these blocks through the registry of farm/handling/withdrawal.py (`provider`)."""
import hashlib
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_CEILING, Decimal
from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, prefetch_related_objects
from django.utils import formats
from django.utils.translation import gettext as _, gettext_lazy, gettext_noop, ngettext

from core import audit, sealing, softdelete
from core.dates import company_zone
from core.platform import (correction_window_days, minimum_withdrawal_degree_days, off_text_withdrawal,
                           unknown_withdrawal_days, unknown_withdrawal_rules)
from core.models import AuditLog
from core.text import lower
from farm import withdrawal_gate as gate
from farm.feeding import read as feeding_read
from farm.handling import check
from farm.handling.withdrawal import WithdrawalBlock, harvest_from, leave_from, source_key
from farm.health import courses, product_text
from farm.health.product_text import NOTHING
from farm.models import (Batch, ClosingBaseline, FeedingRecord, HandlingAcknowledgement, MedicineWithdrawal, StockMovement,
                         StockOperation, Tank, Treatment, WithdrawalAcknowledgement, WithdrawalFloor)
from farm.models.feed import FeedType
from farm.models.handling import AcknowledgedWarning, WithdrawalWarning
from farm.models.harvest import NOT_FOR_FOOD
from farm.models.health import PRESCRIBED_WITHDRAWAL, TreatmentMethod, WithdrawalBasis
from farm.models.stock import MovementKind
from farm.stock import read as stock_read
from farm.stock.dates import earliest_today, local_today, one_today, shown_date, today_in
from farm.stock.read import Presence
from farm.templatetags.feeding import exact
from farm.water.degree_days import (DAY, LOOKBACK_DAYS, BatchWater, accrual_text, degree_days_text,
                                    projected_sentence)


def _plain(value):
    """150, or 12.5: a number as the language writes it, a decimal only when it has one."""
    value = Decimal(value)
    return formats.number_format(value, decimal_pos=0 if value == value.to_integral_value() else 1)


def _days(value):
    return ngettext('%(count)d day', '%(count)d days', value) % {'count': value}


@dataclass(frozen=True)
class Rule:
    """What a medicine's withdrawal asks of fish: of a course (`treatment`) the longer of the two that say one, the product's
    (the medicine's withdrawal row for the species) and the prescription's (the course's own, the vet's); without a course the
    row's alone, as the Medicines page says it. THE one place a withdrawal is worked out.

    - **The row's**: used = value × (1 + margin ÷ 100), rounded up; the label value is kept beside it, as the SPC states it.
      With no margin the label value is used as it is.
    - **A course given otherwise than the product text says**, in a larger dose or for another length
      (farm/health/product_text.py), counts the row's values times the platform's factor first, each rounded up, and the margin
      on top; where the text says none at all, at least the platform's degree-days (`zero`): (EU) 2019/6 art. 115.
    - **A row the vet has set** (the product text gives no withdrawal for these fish), and a prescription's withdrawal without
      any row, count for at least the minimum in degree-days of the platform's settings, also when they state days only
      (`least`; LAW-4, restkontrollforskriften § 9b); a row from the product text, and one that does not say, count as they are.
    - **The prescription's** counts where it is longer, in degree-days and in days each; a shorter one shortens nothing.

    `off`, `unknown`: what product_text.compare found. `row_degree_days`, `row_days`: the row's own, without the prescription and
    the minimums."""
    row: MedicineWithdrawal | None
    degree_days: Decimal | None = None      # used
    days: int | None = None                 # used
    least: int = 0                          # the minimum of a withdrawal the vet has set; 0: none applies
    treatment: Treatment | None = field(default=None, compare=False)
    factor: Decimal = Decimal(1)            # of a course off the product text; 1: none
    zero: int = 0                           # the least degree-days of one whose text says none; 0: none applies
    off: tuple = ()
    unknown: tuple = ()
    row_degree_days: Decimal | None = None
    row_days: int | None = None
    could: tuple = (Decimal(1), 0)          # the factor and the least that what could not be compared can bring

    @classmethod
    def of(cls, row, minimum=None, treatment=None, off_text=None):
        """`minimum`, `off_text` (core.platform.off_text_withdrawal): the platform's, when the caller has read them (None: read
        here, and only when they apply)."""
        vets = row is None or row.basis == WithdrawalBasis.VET
        least = (minimum_withdrawal_degree_days() if minimum is None else minimum) if vets else 0
        compared = NOTHING if treatment is None else product_text.compare(row, treatment)
        could = (off_text_withdrawal() if off_text is None else off_text) if compared.off or compared.unknown else (Decimal(1), 0)
        factor, zero = could if compared.off else (Decimal(1), 0)
        margin = 0 if row is None else row.safety_margin_pct

        def used(value):
            for times in (factor, 1 + margin / 100):
                if value is not None and times != 1:
                    value = (Decimal(value) * times).to_integral_value(rounding=ROUND_CEILING)
            return value

        row_degree_days = row_days = None
        if row is not None:
            row_degree_days, row_days = used(row.degree_days), None if row.days is None else int(used(row.days))
        if row_degree_days or row_days:
            zero = 0
        degree_days = max(filter(None, (row_degree_days, Decimal(least), Decimal(zero))), default=row_degree_days)
        prescribed = _counted(row, treatment)
        return cls(row, _longer(degree_days, prescribed[0]), _longer(row_days, prescribed[1]), least, treatment, factor, zero, compared.off,
                   compared.unknown, row_degree_days, row_days, could)

    @property
    def margin(self):
        return 0 if self.row is None else self.row.safety_margin_pct

    @property
    def of_the_vet(self):
        return self.row is None or self.row.basis == WithdrawalBasis.VET

    @property
    def stated(self):
        """The dose and the length the row's product text is stated for (product_text.text_of); '' when neither is recorded."""
        return product_text.text_of(self.row)

    def _parts(self, prescribed=None):
        """[(the row's value, the row's used, the prescription's, how its unit is said)], degree-days first. `prescribed`: what the
        prescription says, in the place of what counts of it (`_counted`)."""
        row, (degree_days, days) = self.row, prescribed or _counted(self.row, self.treatment)
        return [(getattr(row, 'degree_days', None), self.row_degree_days, degree_days, degree_days_text),
                (getattr(row, 'days', None), self.row_days, days, _days)]

    def text(self):
        """150 degree-days + 20 % safety margin = 180 degree-days, 7 days, or both; 150 degree-days × 1.5 = 225 degree-days of a
        course off its product text; 500 degree-days on the prescription, where that is the longer; of a withdrawal the vet has
        set, that it is, and the minimum when it counts for more."""
        parts = []
        for label, used, prescribed, say in self._parts():
            if prescribed is not None and (used is None or prescribed > used):
                parts.append(_('%(withdrawal)s on the prescription') % {'withdrawal': say(prescribed)})
            elif label is not None:
                params = {'label': say(label), 'margin': _plain(self.margin), 'factor': exact(self.factor), 'used': say(used)}
                times = self.factor != 1 and bool(label)                    # none times 1.5 is none: the least says the rest
                parts.append((_('%(label)s × %(factor)s + %(margin)s %% safety margin = %(used)s') if times and self.margin
                              else _('%(label)s × %(factor)s = %(used)s') if times
                              else _('%(label)s + %(margin)s %% safety margin = %(used)s') if self.margin
                              else '%(label)s') % params)
        text = (_('%(degrees)s or %(days)s, whichever ends later') % {'degrees': parts[0], 'days': parts[1]}
                if len(parts) == 2 else parts[0])
        told = max(self.row_degree_days or 0, getattr(self.treatment, 'withdrawal_degree_days', None) or 0)
        if self.zero > told:
            return _('%(rule)s (given otherwise than the product text says: at least %(least)s)') % {
                'rule': text, 'least': degree_days_text(self.zero)}
        if not self.of_the_vet:
            return text
        if self.least > told:
            return _('%(rule)s (set by the vet: at least %(least)s)') % {
                'rule': text, 'least': degree_days_text(self.least)}
        return text if self.row is None else _('%(rule)s (set by the vet)') % {'rule': text}

    def said(self):
        """The sentences after `text`, of a course: why the product's counts more than its text says, the other one of the two
        withdrawals where it is not the same, and what could not be compared, unless the prescription covers what that could
        add."""
        if self.treatment is None:
            return []
        said = []
        if self.off:
            said += [*product_text.off_said(self.row, self.treatment, self.off),
                     _('Its withdrawal then counts %(factor)s times (regulation (EU) 2019/6, art. 115).') % {
                         'factor': exact(self.factor)}]
        written = [getattr(self.treatment, name) for name in PRESCRIBED_WITHDRAWAL]
        if self.row is not None and not any(written) and None not in written:
            written[1] = None                                       # none in both units is said once
        for _label, used, prescribed, say in self._parts(written):
            if prescribed is None or prescribed == used or used is None and (prescribed or self.row is None or any(written)):
                continue
            used = used or 0
            said.append((_('The product’s is %(withdrawal)s.') if not self.of_the_vet
                         else _('The medicine’s own withdrawal, set by the vet, gives %(withdrawal)s.')) % {'withdrawal': say(used)}
                        if prescribed > used
                        else _('The prescription says %(withdrawal)s: the longer counts.') % {'withdrawal': say(prescribed)})
        unknown = self.not_compared()
        return [*said, unknown] if unknown else said

    def not_compared(self):
        """What could not be compared with the product text, and why; '' when nothing of it could make the withdrawal longer: it is
        off the text in something else, the whole factor already, or the prescription's is as long."""
        factor, least = self.could
        if self.row_degree_days or self.row_days:
            least = 0
            covered = all(not used or prescribed is not None and prescribed >= used * factor
                          for _label, used, prescribed, _say in self._parts())
        else:
            covered = (self.treatment.withdrawal_degree_days or 0) >= least
        return '' if self.off or covered else product_text.unknown_said(self.treatment, self.unknown, factor, least)


def _counted(row, treatment):
    """(degree-days, days) of a course's prescription that count beside the row's. None at all (0) is a withdrawal only where nothing
    else gives one: 0 degree-days beside a product's 7 days is no second end of it."""
    values = [getattr(treatment, name, None) for name in PRESCRIBED_WITHDRAWAL]
    if row is not None or any(values):
        return tuple(value or None for value in values)
    return (values[0], None if values[0] is not None else values[1])


def _longer(one, other):
    """The longer of two values of one unit, either of them None: not said."""
    return max((each for each in (one, other) if each is not None), default=None)


def rules_of(treatment, rows, minimum=None, off_text=None):
    """Every Rule a course can have, whatever species it reached, by its medicine's `rows`: what bounds it before its fish are
    read (`Reader._over`)."""
    found = [Rule.of(row, minimum, treatment, off_text) for row in rows]
    if treatment.prescribed_withdrawal and not any(row.species_id is None for row in rows):
        found.append(Rule.of(None, minimum, treatment, off_text))           # a species without a row
    return found


def row_for(rows, species_id):
    """THE resolution of a medicine's withdrawal for a species: its own row, else the row for every species, else
    None. Every reader (the withdrawal, the Medicines pages, the treatment dialog) asks here."""
    found = {row.species_id: row for row in rows}
    return found.get(species_id) or found.get(None)


def in_degree_days(row):
    """Whether a withdrawal row can count degree-days: it states them, or the vet has set it (the minimum is in them)."""
    return row.degree_days is not None or row.basis == WithdrawalBasis.VET


@dataclass(frozen=True)
class Withdrawal:
    """The withdrawal of one batch from one cause: a treatment, or a medicated feeding no in-feed treatment
    covers (`feeding`, with an unknown end). A treatment whose medicine has no withdrawal for the batch's species
    has no `rule` and an unknown end."""
    batch_id: object
    until: object                         # the first day the batch may be harvested; None: unknown
    estimated: bool = False               # projected: degree-days still accruing
    treatment: Treatment = None
    feeding: FeedingRecord = None
    rule: Rule = None                     # the medicine's withdrawal for the batch's species; None: not recorded
    species: object = None                # the batch's species, for the text of a withdrawal that has no rule
    remaining_degree_days: Decimal = None  # what was still to accrue today, when projected or unknown
    gives_up: object = None               # an unknown end: the first day it no longer holds (rule 8); else None
    # Of an unknown end, the minimum in degree-days it holds for (rule 8): how they were added up (an Accrual; None: the
    # platform has no minimum), the minimum, and the days an unknown end holds, which it can outlast.
    least: object = field(default=None, compare=False)
    minimum: int = 0
    ceiling: int = 0
    # How the degree-days were added up (farm.water.degree_days.Accrual: the days of each source, the species' assumed
    # temperature, the projection); None without degree-days. What is said of them is read from it, never kept twice.
    accrual: object = field(default=None, compare=False)
    degrees_decide: bool = False          # the end is the degree-days' (not the row's days')
    # The end the days themselves give (`worked_out`) when `until` is later than it: held by a floor (`floor`, a
    # WithdrawalFloor: a recorded decision that the end does not move earlier unasked) or waiting for a probe day that
    # is not closed yet (`waits`: the sum is "about" and frees nobody today).
    worked_out: object = None
    floor: object = field(default=None, compare=False)
    waits: bool = False
    # A catch-up of probe days is under way for it (a ClosingBaseline of its course and batch): it waits until the
    # catch-up has closed its days, never freed on a half-closed state (the review of the catch-up, R7).
    catching_up: bool = False
    came: object = None                   # of medicine given before the fish came (rule 1 F): the day they came

    @property
    def settled(self):
        """The end without the wait for a closing: the days' own, or the floor's when one holds it. What a floor is
        set at, and what two readings of one withdrawal are compared by (a closing must not look like a move)."""
        if not self.waits:
            return self.until
        return self.floor.not_before if self.floor is not None else self.worked_out

    @property
    def days_without_temperature(self):
        """Past days counted without a measured temperature (at the assumed one, capped or not, or as 0 °C)."""
        return self.accrual.missing if self.accrual is not None else 0

    @property
    def assumed_temperature(self):
        """The batch species' assumed temperature those days were counted at; None: it has none (0 °C)."""
        return self.accrual.assumed if self.accrual is not None else None

    @property
    def projected_at_assumed(self):
        """No temperature was measured lately: the degree-days' end is projected at the species' assumed one."""
        return bool(self.accrual is not None and self.degrees_decide and self.accrual.reached is not None
                    and self.accrual.projected and self.accrual.projected_at_assumed)

    @property
    def unclosed(self):
        """The probe days its sum still waits for: while there are any, its end is "about" and after today."""
        return self.accrual.unclosed if self.accrual is not None else 0

    @property
    def source(self):
        return self.treatment if self.treatment is not None else self.feeding

    @property
    def last_day(self):
        """The last day of the withdrawal: the day before the batch may be harvested."""
        return self.until - DAY if self.until is not None else None

    @property
    def last_treated(self):
        """The last day the medicine was given: the course's, or the medicated feeding's."""
        return self.treatment.end_date if self.treatment is not None else self.feeding.date

    @property
    def start(self):
        """The first day it holds: the treatment's first day, or the day of the medicated feeding."""
        return self.treatment.start_date if self.treatment is not None else self.feeding.date

    @property
    def ends(self):
        """The first day it no longer holds: the first day the batch may be harvested, or for an end unknown for want
        of a rule the day it gives up (rule 8). None: no such day is known, it holds on: degree-days that cannot be
        counted or projected (rule 5), a rule's or the minimum's, which never give up."""
        return self.until if self.until is not None else self.gives_up

    def holds_on(self, day):
        """From its first day (fish under treatment are held too) to the day before it ends."""
        return day >= self.start and (self.ends is None or day < self.ends)

    def holds_between(self, first, last):
        """Whether it holds on some day from `first` to `last`: it has begun by `last` and has not ended on `first`."""
        return last >= self.start and (self.ends is None or first < self.ends)


@dataclass(frozen=True)
class Hold:
    """A lot a withdrawal holds: the fish of one batch (`batch_id`) in one unit over one stay, from the day they became
    held there (`since`) to the day the last of them left the unit (`left`; None: they are there). `via_unit` and
    `via_batch` (codes) say how fish that were not exposed themselves came to be held: the unit they shared with held
    fish, and whose; '' for the exposed fish and the lots they were moved into. `chain`: the fish they shared it with
    were themselves held only by sharing a unit (they were never treated, and need not have been in a treated unit).
    `treated_in`: the codes of the units the withdrawal's batch (`of_batch`: its code) was exposed in (`exposed_in`:
    their ids): the source of the hold. Everything else is the withdrawal's (its end, its cause, its rule)."""
    withdrawal: Withdrawal
    unit_id: object
    batch_id: object
    since: object
    left: object = None
    via_unit: str = ''
    via_batch: str = ''
    treated_in: tuple = ()
    exposed_in: frozenset = frozenset()
    chain: bool = False
    of_batch: str = ''

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return getattr(self.withdrawal, name)

    @property
    def shared(self):
        """Held because these fish shared a unit with held fish, not because they were exposed themselves."""
        return bool(self.via_unit)

    @property
    def own(self):
        """The fish of the batch the withdrawal was worked out for, exposed themselves."""
        return not self.shared and self.batch_id == self.withdrawal.batch_id

    def there(self, day):
        """Whether the lot is in its unit on `day` (the day its fish left counts)."""
        return self.since <= day and (self.left is None or day <= self.left)

    def on(self, day):
        """Whether the lot is held on `day`: it is there, and the withdrawal holds that day."""
        return self.there(day) and self.withdrawal.holds_on(day)


def _rank(hold):
    """What the latest of several holds is told by: an unknown end is the latest of all; of two equal ends the exposed
    fish's own comes first."""
    return hold.until is None, hold.until or date.min, hold.own, not hold.shared


# The courses that can hold fish: those with a medicine, and "not known" of what fish were given before they came.
HOLDS = Q(medicine__isnull=False) | Q(before_batch__isnull=False)
LIFE = object()        # Reader(first=LIFE): from the first day that can matter to the batches asked


@sealing.reads_as_system('the medicine withdrawal')
class Reader:
    """The withdrawals of a set of batches, read on `today`.

    **It reads back from the fish asked** (`asked`), and may read too much, never too little. The argument, in full:
    1. A hold comes to fish in two ways only (`_walk`): a course or a medicated feeding reached them where they were, or they
       were in a unit on a day with fish already held (rule 1 C; never from cleaner fish). Fish that move carry it
       with them and stay the same batch.
    2. So a batch that holds something against the fish asked shared a unit with them, on some day; and what held THAT
       batch came to it by then. Followed back so, unit by unit and never forward in time, every batch a hold can
       have come from is found, each with the last day it could still pass one on (farm.stock.read.Spans.upstream).
    3. The days a batch was in a unit are taken from its first line there to its last (Spans): never shorter than its
       stay, so a batch may be followed that was away that day, and none is missed. A voided operation counts nowhere,
       as in the walk.
    4. A course matters only if it was given in a unit one of those batches was in, on a day it was there, and began before
       the day that batch could last pass a hold on. Every such course is read, whatever its age.
    What the pages, the harvest check and the guards are told of the fish asked is therefore every hold there is on them.
    What the reader says of OTHER fish (a batch it followed back to, one that a hold went on to) may lack holds that
    never concerned the fish asked: a caller asks for the fish it speaks of. Held to a reader of the whole farm in
    farm/tests/test_withdrawal_read_back.py (fish mixed, a unit shared for a day, a course before a split, a void in
    the middle, a floor, a hidden trial).

    **What is read is bounded by what can hold those fish in the window asked** (`first`..`last`, default today), never
    by the farm's history (review of S-03, F-3):
    - the causes: the courses of 4 begun by `last`, a course left out when its medicine's withdrawal
      is in days for every species and has ended before `first` whatever the species (no fish needs reading for
      that); the medicated feedings no in-feed course covers, by the same rule;
    - the batches of 2 those courses can have exposed (by the spans), with the batches asked:
      their lines are read, and their withdrawals worked out; a withdrawal that ended before `first` is dropped;
    - the batches the withdrawals left can have reached while in force (Spans.reach): read too, in one
      more query.
    So a batch that only shared a unit with fish that were never held, or long after a hold ended, is not read. The
    `spans` (the caller's, when it has them) say who was where; the number of queries does not
    grow with the units or the batches. A course with no rule to end by (no withdrawal row, an uncovered medicated
    feeding) is in force for the days of rule 8, and its fish are read for as long; degree-days that cannot be counted
    hold, and are read, until they can (a course with a degree-day row is never left out by its age).
    `onwards`: the fish asked are also every batch theirs can have reached from `first` on, read back from in turn: what a
    write to the fish asked can change the holds of (a guard: `snapshot`). `asked` then names them all.
    `alone`: only what the withdrawals of the batches asked hold, not what holds them, and of those that count degree-days
    what they hold whatever day they end (`held_with`); with
    `only`, a list of treatments: those courses' withdrawals alone (the Treatments list).
    `first=LIFE`: from the first day that can matter to the batches asked (their earliest harvest, the earliest
    course that can have exposed them, the first day of the correction window): a write guard, which compares the
    harvests of their whole life and everything a record dated in the window can reach.
    `back` (with LIFE): a day the write reaches back to that the batches' own records do not tell (a write of
    reference data is not a dated record: a feed made Medicated holds fish from its first feeding, a longer ceiling
    from the oldest course without a rule), so the read starts there at the latest.
    `also`: treatments the caller will ask `of_treatment` of whatever their end.
    `ceiling`, `minimum`, `off_text`: the days an end without a rule holds, the least degree-days, and the factor of a course off
    its product text with its own least, in the place of the settings (what the longest settings could hold:
    `guarded_ceiling`).

    **Whose today** (the owner's decision of 12.11.2026: everything is read on the site's own day). Fish are read on
    today of the site they are on NOW: a unit's own withdrawal line, the harvest check and the Treatments list all make
    their reader with that day (`of_units`, `of_treatments`: one reader per site's day), so they are one answer. The
    company's day plays no part in whether fish are held. A write guard is not a page of one site: its day stays the
    earliest today among every unit the fish were in (`reach`), the caller's to give.

    **What has begun where it was given has begun** (`there`): which fish a course reached is read up to the day it is
    in the units the course was given in, not only up to `today`. For a reader on its own site's day that changes
    nothing where the course was given on that site; it makes a guard, whose day can be an earlier one, see a course
    begun today on the later clock (`holds`), which it did not."""

    def __init__(self, batch_ids, today, spans=None, first=None, last=None, also=(), back=None, ceiling=None,
                 minimum=None, off_text=None, onwards=False, alone=False, only=None):
        self.asked, self.today, self.alone = set(batch_ids), today, alone
        self.spans = stock_read.Spans() if spans is None else spans
        self._withdrawals = self._lots = self._floors = self._catching = None
        self._unknown = None if ceiling is None else (ceiling, minimum or 0)
        self._off_text = off_text
        self._species, self._least = None, {}
        # The day asked when it is still to come (a harvest planned): a course planned to begin before it will have begun (`exposed`).
        self.ahead = max(today, last or today)
        # A day beyond: a course begun today on a later clock has begun (`there`).
        self.last = self.ahead + DAY
        also = [*also, *(only or ())]
        self.spans.batches(self.asked)
        # {batch id: the last day a hold on it can have come to the fish asked}: the batches whose withdrawals are worked out
        self.matters = (dict.fromkeys(self.asked, self.last) if alone or only is not None
                        else self.spans.upstream(self.asked, self.last))
        every = self._courses(only)
        self.first = self._life(every, back) if first is LIFE else (today if first is None else first)
        if onwards:
            reached = self.spans.reach([(unit_id, batch_id, self.first) for batch_id in self.asked
                                        for unit_id in self.spans.of_batch[batch_id]])
            if reached - self.asked:
                self.asked |= reached
                self.matters = self.spans.upstream(self.asked, self.last)
                every = self._courses(only)
        self.rows = {}                                 # medicine id -> its withdrawal rows
        self.load_rows({each.medicine_id for each in [*every, *also] if each.medicine_id})
        self.in_feed = [each for each in every if each.method == TreatmentMethod.IN_FEED and not each.before_batch_id]
        self.listed = {each.pk for each in also}
        self.treatments = [each for each in every if each.pk in self.listed or not self._over(each)]
        self._counted = [each.pk for each in (*self.treatments, *also)]      # the courses a catch-up can be under way for
        self.feedings = [] if only is not None else self._medicated()
        if self.feedings and not self.minimum:         # an unknown end that has given up before the window (rule 8); by
            self.feedings = [record for record in self.feedings    # the calendar only when no degree-days are asked of it
                             if record.date + (self.ceiling + 1) * DAY > self.first]
        exposed = set()
        for treatment in [*self.treatments, *also]:
            exposed |= self._met(treatment)
        for record in self.feedings:
            exposed |= self._there(record.unit_id, record.date)
        self.batch_ids = exposed | self.asked
        self.presence = Presence.of_batches(self.batch_ids, moves=True)
        water = today - LOOKBACK_DAYS * DAY
        for treatment in [*self.treatments, *also]:        # the temperatures a degree-day end is added up from
            if self._in_degree_days(treatment) or (self._lacks_a_row(treatment) and self.minimum):
                water = min(water, self._counts_from(treatment))
        if self.feedings and self.minimum:
            water = min(water, min(record.date for record in self.feedings) + DAY)
        self.water = BatchWater(self.batch_ids, today, water, presence=self.presence)
        self.units, self.batches = self.water.units, self.water.batches

    def _where(self):
        """({unit id}, the first day) the batches that matter were in units, by the day each could last pass a hold on."""
        return _where(self.spans, self.matters)

    def _courses(self, only=None):
        """The live courses that can hold fish, begun by `last`, that can have exposed a batch that matters, in the order of
        their first days; with `only`, those of them."""
        found = Treatment.objects.filter(HOLDS, start_date__lte=self.last)
        if only is None:
            found = found.filter(_could_have_reached(self.matters, *self._where()))
        else:
            found = found.filter(pk__in=[each.pk for each in only])
        found = found.select_related('medicine', 'before_batch').prefetch_related(*courses.PLACES).order_by('start_date', 'pk')
        return [each for each in found if only is not None or self._met(each)]

    def _medicated(self):
        """The live medicated feedings given where a batch that matters was, by the day it could last pass a hold on, that no
        in-feed course covers."""
        unit_ids, first = self._where()
        if not unit_ids:
            return []
        records = FeedingRecord.objects.filter(feed__feed_type=FeedType.MEDICATED, unit__in=unit_ids,
                                               date__range=(first, self.last)).select_related('feed', 'unit')
        return [record for record in records if self._there(record.unit_id, record.date)
                and not any(covers(treatment, record) for treatment in self.in_feed)]

    def _there(self, unit_id, day):
        """The batches that matter with fish in the unit on `day`, a day a hold on them can still have been passed on."""
        return {batch_id for batch_id in self.spans.met([unit_id], day, day) if day <= self.matters.get(batch_id, date.min)}

    def _met(self, treatment):
        """The batches that matter a course can have reached, by the spans: those with fish in one of its units on its days,
        while a hold on them can still have been passed on; of medicine given before the fish came the batch that came with
        it."""
        if treatment.before_batch_id is not None:
            came = self.spans.came(treatment.before_batch_id)
            return {treatment.before_batch_id} & self.matters.keys() if came is not None else set()
        return {batch_id for unit_id, first in courses.places(treatment).items()
                for batch_id in self.spans.met([unit_id], first, treatment.end_date)
                if max(first, self.spans.of_batch[batch_id][unit_id][0]) <= self.matters.get(batch_id, date.min)}

    @property
    def ceiling(self):
        """The days an unknown end holds (rule 8), read once, and only when a course needs it."""
        if self._unknown is None:
            self._unknown = unknown_withdrawal_rules()
        return self._unknown[0]

    @property
    def minimum(self):
        """The least degree-days an unknown end, and a row the vet has set, hold (rules 0 and 8); 0: none."""
        if self._unknown is None:
            self._unknown = unknown_withdrawal_rules()
        return self._unknown[1]

    @property
    def off_text(self):
        """The factor of a course given otherwise than its product text says, and the least of one whose text says none; read
        once, and only when a course needs it."""
        if self._off_text is None:
            self._off_text = off_text_withdrawal()
        return self._off_text

    def rule(self, treatment, species_id):
        """The Rule of a course, its medicine's rows read (`load_rows`), for a species; None: neither its medicine nor its
        prescription has one for it."""
        row = row_for(self.rows[treatment.medicine_id], species_id)
        if row is None and not treatment.prescribed_withdrawal:
            return None
        return Rule.of(row, self.minimum if row is None or row.basis == WithdrawalBasis.VET else 0, treatment, self.off_text)

    def _in_degree_days(self, treatment):
        """Whether a course's withdrawal can count degree-days, whatever species it reached."""
        rows = self.rows.get(treatment.medicine_id, ())
        return any(in_degree_days(row) for row in rows) or (treatment.medicine_id is not None and any(
            rule.degree_days is not None for rule in rules_of(treatment, rows, self.minimum, self.off_text)))

    def _lacks_a_row(self, treatment):
        """Whether a batch a course can have reached is of a species its medicine has no withdrawal row for (the species of
        every batch that matters in one query, read when the first such medicine asks)."""
        rows = self.rows.get(treatment.medicine_id, ())
        if treatment.prescribed_withdrawal or any(row.species_id is None for row in rows):
            return False
        if self._species is None:
            self._species = dict(Batch.all_objects.filter(pk__in=list(self.matters)).values_list('pk', 'species_id'))
        have = {row.species_id for row in rows}
        return any(self._species.get(batch_id) not in have for batch_id in self._met(treatment))

    def _over(self, treatment):
        """Whether a course's withdrawal has ended before the window whatever fish it reached: its medicine has no row
        that can count degree-days, and the longest it can hold has run out: its longest row in days, and, when a
        species it reached is without a row, the days an unknown end holds (rule 8). A degree-day row, and an unknown end
        with a minimum in degree-days, need the fish read to say, and a floor later than that holds the course's fish
        on."""
        if self._in_degree_days(treatment):
            return False
        rows = self.rows.get(treatment.medicine_id, ())
        longest = (0 if treatment.medicine_id is None
                   else max((rule.days for rule in rules_of(treatment, rows, 0, self.off_text)), default=0))
        if treatment.end_date + (longest + 1) * DAY <= self.first and self._lacks_a_row(treatment):
            longest = max(longest, self.ceiling)
            if self.minimum:
                return False
        return (treatment.end_date + (longest + 1) * DAY <= self.first
                and not any(floor.not_before is None or floor.not_before > self.first
                            for floor in self._floors_of(treatment.pk)))

    def _bounded(self, held):
        """A withdrawal whose end is unknown for want of a rule (no withdrawal row for the species, a medicated
        feeding no course covers) with the day it gives up (rule 8); any other as it is. A degree-day withdrawal never
        gives up (the owner's decisions 9 and 11): its end is not reached yet, or cannot be counted until a temperature
        is recorded, and its fish stay held as they always were. The day is the later of the two an unknown end holds
        for: the platform's days, and the day the minimum in degree-days is reached (LAW-4; None: it cannot be counted, so
        it holds on; never today on a sum a probe day not closed yet, or a catch-up under way, still moves). A floor later than that day holds it on (without a day
        of its own: until it is lifted)."""
        if held.until is not None or held.rule is not None:
            return held
        last = held.last_treated
        gives_up, least = last + (self.ceiling + 1) * DAY, None
        if self.minimum:
            start = last + DAY if held.treatment is None else self._counts_from(held.treatment)
            if (held.batch_id, start) not in self._least:
                self._least[held.batch_id, start] = self.degree_days(held.batch_id, start, Decimal(self.minimum))
            reached, _projected, least = self._least[held.batch_id, start]
            gives_up = None if reached is None else max(gives_up, reached)
            if gives_up is not None and gives_up <= self.today and (least.unclosed or (
                    held.treatment is not None and self.catching_up(held.treatment.pk, held.batch_id))):
                gives_up = self.today + DAY
        held = replace(held, gives_up=gives_up, least=least, minimum=self.minimum, ceiling=self.ceiling)
        floor = self.floor_of(held.treatment.pk, held.batch_id) if held.treatment is not None else None
        if floor is not None and gives_up is not None and (floor.not_before is None or floor.not_before > gives_up):
            return replace(held, gives_up=floor.not_before, floor=floor)
        return held

    def _life(self, treatments, back=None):
        """The first day that can matter to the batches asked: their earliest live harvest or live delivery (the lines
        `_harvest_lines` compares), the first day of the
        earliest course that can have exposed them (by the spans), and the first day a record can still be dated on
        (the correction window): a course, a feeding or a move entered now for a day in the window holds fish from
        that day, also fish of other batches and their harvests, and both snapshots of a guard must read from before
        it. The window bounds a DATED record only: a write of reference data changes withdrawals from a day of its
        own (`back`), and a read that began later would hide the harvests it puts inside one (verification V-6)."""
        days = [self.today - correction_window_days() * DAY]
        if back is not None:
            days.append(back)
        harvested = (StockMovement.objects.filter(kind__in=sorted(check.WITHDRAWAL_LINES.values()),
                                                  operation__is_deleted=False, batch_id__in=self.asked)
                     .order_by('operation__date').values_list('operation__date', flat=True).first())
        if harvested is not None:
            days.append(harvested)
        for treatment in treatments:
            if self.asked & self._met(treatment):
                days.append(treatment.start_date)
                break                                  # they are in the order of their first days
        return min(days)

    def load_rows(self, medicine_ids):
        """Reads the withdrawal rows of the medicines not read yet, in one query: a medicine without a row is an empty
        list, never a missing key (no withdrawal recorded is said, not assumed)."""
        new = {pk for pk in medicine_ids if pk not in self.rows}
        self.rows.update({pk: [] for pk in new})
        for row in MedicineWithdrawal.objects.filter(medicine__in=new) if new else ():
            self.rows[row.medicine_id].append(row)

    # ---- what has begun where it was given ------------------------------------------------------
    def there(self, unit_ids):
        """The day it is where a course (or a medicated feeding) was given: the latest today among `unit_ids`, its
        units, never before this reader's `today`. Units none of this reader's batches were in are not asked: no fish
        of these batches were treated there."""
        return max([self.today, *(local_today(self.units[unit_id]) for unit_id in unit_ids if unit_id in self.units)])

    def holds(self, withdrawal):
        """For a reader whose `today` is not one site's own (a write guard, what blocks a deletion: the earliest day
        among several units): whether the withdrawal holds its batch now. It has begun where it was given (`there`)
        and has not ended on `today`: held on some day from the one to the other. A reader on its own site's day asks
        that day itself (`holds_on(today)`)."""
        given_in = (list(courses.places(withdrawal.treatment)) if withdrawal.treatment is not None
                    else [withdrawal.feeding.unit_id])
        return withdrawal.holds_between(self.today, self.there(given_in))

    # ---- which fish a treatment reached ---------------------------------------------------------
    def exposed(self, treatment, unit_ids=None):
        """{batch id: {unit id: [day]}}: the fish a treatment reached (rule 1 A). For each of this reader's batches
        that had fish in one of the treatment's units at any moment of one of its days, up to the day it is in those
        units (`there`: what happens later is not recorded yet, and what has happened there has happened, whatever day
        this reader's `today` is) or, asked about a day still to come, up to that day (`ahead`: the courses planned until then, given to
        the fish that are there now), the units and in each the days its fish became exposed: the course's first day
        when they were there, and every later course day fish of it came in; in a unit the course goes on in since fish of
        it were moved there, from the day of the move (farm.health.courses.places). `unit_ids`: the units of a treatment not
        saved yet."""
        given = courses.places(treatment) if unit_ids is None else dict.fromkeys(unit_ids, treatment.start_date)
        unit_ids = list(given)
        found = defaultdict(dict)
        if treatment.before_batch_id is not None:                   # given before the fish came: all of them (rule 1 F)
            batch_id, came = treatment.before_batch_id, self.came(treatment.before_batch_id)
            for unit_id in unit_ids:
                if came is not None and came in self.presence.arrived.get((unit_id, batch_id), ()):
                    found[batch_id][unit_id] = [came]
            return found
        last = min(treatment.end_date, max(self.there(unit_ids), self.ahead))
        for unit_id, first in given.items():
            for batch_id in self.presence.batches.get(unit_id, ()):
                days = sorted(day for day in self.presence.arrived.get((unit_id, batch_id), ()) if first < day <= last)
                if first <= last and self.presence.during(unit_id, batch_id, first):
                    days.insert(0, first)
                if days:
                    found[batch_id][unit_id] = days
        return found

    def treated(self, treatment, unit_ids=None):
        """The batches of this reader with fish a treatment reached (`exposed`)."""
        return set(self.exposed(treatment, unit_ids))

    def came(self, batch_id):
        """The day a batch came to the farm: its first live line (None: it has none)."""
        return self.spans.came(batch_id)

    def _counts_from(self, treatment):
        """The first day degree-days are added up from: the day after the course's last day, and of one given before the
        fish came the day after they came, the first day wholly in water this farm knows (rule 3)."""
        came = self.came(treatment.before_batch_id) if treatment.before_batch_id is not None else None
        return (treatment.end_date if came is None else max(treatment.end_date, came)) + DAY

    # ---- the batch's water (farm/water/degree_days.py) ------------------------------------------------
    def degree_days(self, batch_id, start, needed):
        """(first day, estimated, Accrual) of a withdrawal of `needed` degree-days counted from the day `start` (rules 3
        and 5): the one walk of farm/water/degree_days.py from it until the sum reaches `needed`. The first day is None
        when it is never reached (nothing to project at, or a projection of 0 °C or below)."""
        if needed <= 0:
            return start, False, None
        accrual = self.water.walk(batch_id, start, needed=needed)
        if accrual.reached is None:
            return None, True, accrual
        return accrual.reached + DAY, bool(accrual.projected), accrual

    # ---- the withdrawals ----------------------------------------------------------------------------
    def of_treatment(self, treatment, batch_id):
        """The withdrawal of one batch from one treatment (rules 2 to 5, and 8 for an unknown end)."""
        held = self._bounded(self._of_treatment(treatment, batch_id))
        return replace(held, came=self.came(batch_id)) if treatment.before_batch_id is not None else held

    def _of_treatment(self, treatment, batch_id):
        end, species = treatment.end_date, self.batches[batch_id].species
        if treatment.medicine_id is None:   # not known whether any was given before the fish came (rule 1 F)
            return Withdrawal(batch_id, None, False, treatment, species=species)
        self.load_rows({treatment.medicine_id})
        rule = self.rule(treatment, species.pk)
        if rule is None:                    # nothing recorded for this species: unknown, never "no withdrawal"
            return Withdrawal(batch_id, None, False, treatment, species=species)
        by_days = end + (rule.days + 1) * DAY if rule.days is not None else None
        worked, estimated, accrual, degrees_decide = by_days, False, None, False
        if rule.degree_days is not None:
            reached, projected, accrual = self.degree_days(batch_id, self._counts_from(treatment), rule.degree_days)
            degrees_decide = reached is None or by_days is None or by_days <= reached
            if degrees_decide:
                worked, estimated = reached, projected
        # A floor holds the end, whatever kind of rule gave it, while its day is later than the days' own (None: unknown
        # until it is lifted); an end that is unknown already is held by nothing more.
        floor = self.floor_of(treatment.pk, batch_id) if worked is not None else None
        if floor is not None and floor.not_before is not None and floor.not_before <= worked:
            floor = None
        until, waits = (worked if floor is None else floor.not_before), False
        # A probe day not closed yet is projected: the sum is "about" and frees nobody today (the day closes first). So
        # is the sum of a withdrawal whose catch-up of probe days is under way: its days are half closed (R7).
        catching = (rule.degree_days is not None and until is not None and until <= self.today
                    and self.catching_up(treatment.pk, batch_id))
        if (accrual is not None and accrual.unclosed or catching) and until is not None and until <= self.today:
            until, estimated, waits = self.today + DAY, True, True
        return Withdrawal(batch_id, until, estimated, treatment, rule=rule, species=species,
                          remaining_degree_days=(rule.degree_days - accrual.counted
                                                 if degrees_decide and accrual is not None and estimated else None),
                          accrual=accrual, degrees_decide=degrees_decide, worked_out=worked, floor=floor,
                          waits=waits, catching_up=bool(catching))

    def catching_up(self, treatment_id, batch_id):
        """Whether a catch-up of probe days is under way for this course and batch (its ClosingBaseline): the
        baselines of every course of the reader in one query, read when the first degree-day withdrawal asks."""
        if self._catching is None:
            self._catching = set(ClosingBaseline.objects.filter(treatment__in=self._counted)
                                 .values_list('treatment_id', 'batch_id'))
        return (treatment_id, batch_id) in self._catching

    def _floors_of(self, treatment_id):
        """The live floors of a course: every live floor (few) in one query, read when the first course asks."""
        if self._floors is None:
            self._floors = defaultdict(list)
            for floor in WithdrawalFloor.objects.filter(lifted_at__isnull=True):
                self._floors[floor.treatment_id].append(floor)
        return self._floors.get(treatment_id, ())

    def floor_of(self, treatment_id, batch_id):
        """The live floor that holds the withdrawal of this batch from this treatment latest (an unknown one before any
        day), or None."""
        return max((floor for floor in self._floors_of(treatment_id) if floor.batch_id == batch_id), default=None,
                   key=lambda floor: (floor.not_before is None, floor.not_before or date.min, floor.pk))

    def uncovered_feedings(self):
        """Withdrawals of unknown end for the medicated feedings of the batches that no live in-feed
        treatment of their unit covers on their day (rule 6)."""
        records = self.feedings
        if not records:
            return []
        found = []
        for record_id, parts in feeding_read.split_of(records).items():
            record = next(item for item in records if item.pk == record_id)
            found += [self.of_feeding(record, batch_id)
                      for batch_id in sorted(parts, key=str) if batch_id in self.batch_ids]
        return found

    def of_feeding(self, record, batch_id):
        """The withdrawal of one batch from a medicated feeding no course covers: an unknown end (rules 6 and 8)."""
        return self._bounded(Withdrawal(batch_id, None, True, feeding=record, species=self.batches[batch_id].species))

    def withdrawals(self):
        """Every withdrawal of the batches, ended ones too: one per cause and batch exposed by it."""
        if self._withdrawals is None:
            self._seeds = []                      # beside each withdrawal: {unit id: [day]} its batch was exposed
            found = []
            for treatment in self.treatments:
                exposed = self.exposed(treatment)
                for batch_id in sorted(exposed, key=str):
                    held = self._open_ended(self.of_treatment(treatment, batch_id))
                    # in force in the window, or after it; or a course the caller lists whatever its end
                    if held.ends is None or held.ends > self.first or treatment.pk in self.listed:
                        found.append(held)
                        self._seeds.append(exposed[batch_id])
            for held in map(self._open_ended, self.uncovered_feedings()):
                if held.ends is None or held.ends > self.first:
                    found.append(held)
                    self._seeds.append({held.feeding.unit_id: [held.feeding.date]})
            self._withdrawals = found
            self._read_reached()
        return self._withdrawals

    def _open_ended(self, held):
        """For a lock (`alone`; why: `held_with`), a withdrawal that counts degree-days without its end: it holds every lot
        its fish ever reached, whether it is over today or not. Any other withdrawal as it is."""
        counts = held.least is not None or held.rule is not None and held.rule.degree_days is not None
        return replace(held, until=None, gives_up=None) if self.alone and counts else held

    def _read_reached(self):
        """Reads the batches the withdrawals in force can have reached (Spans.reach) that are
        not read yet: their lines and moves in one query, the batches and their units in two. The walk then finds
        every batch a held lot met among the batches read."""
        wanted, starts = set(), []
        for held, seeds in zip(self._withdrawals, self._seeds):
            starts.append(([(unit_id, held.batch_id, min(days)) for unit_id, days in seeds.items()], held.ends))
        # the spans of all of them first, together, up to the latest end: then none of the walks asks the database
        ends = [end for _seeds, end in starts]
        self.spans.reach([seed for seeds, _end in starts for seed in seeds],
                         None if None in ends else max(ends, default=None))
        for seeds, end in starts:
            wanted |= self.spans.reach(seeds, end)
        missing = wanted - self.batch_ids
        if not missing:
            return
        self.presence.add(Presence.of_batches(missing, moves=True))
        self.batches.update(Batch.all_objects.select_related('species').in_bulk(missing))
        unit_ids = {unit_id for batch_id in missing for unit_id in self.presence.units.get(batch_id, ())}
        self.units.update(Tank.all_objects.select_related('production_department__site').in_bulk(
            unit_ids - set(self.units)))
        self.batch_ids |= missing

    # ---- the lots a withdrawal holds (rule 1) -------------------------------------------------------
    def _cleaner(self, batch_id):
        return self.batches[batch_id].species.is_cleaner_fish

    def _walk(self, withdrawal, seeds):
        """[(unit id, batch id, since, left, via)] of the lots `withdrawal` holds, its batch exposed on `seeds`
        ({unit id: [day]}). The ledger's days are walked from the first of them while the withdrawal is in force and
        a lot is held or still to be exposed; on each day, to a fixpoint (the order within a day is not read): the
        exposed fish (A), the lots fish of a held lot were moved into (B), every batch in a unit a held lot is in
        (C; never from a cleaner-fish lot: the owner's decision 6). A lot whose last fish left by the end of the day ends
        with that day. `via`: (unit id, batch id, whether that lot was itself held only by sharing) of the held lot a
        shared lot met; None along the exposed fish's own path."""
        presence, batch_id, end = self.presence, withdrawal.batch_id, withdrawal.ends
        exposed_on = defaultdict(list)
        for unit_id, days in seeds.items():
            for day in days:
                exposed_on[day].append(unit_id)
        first, last = min(exposed_on), max(exposed_on)
        held, found = {}, []
        for day in sorted({*exposed_on, *(each for each in presence.days if each > first)}):
            if (end is not None and day >= end) or (day > last and not held):
                break
            for unit_id in exposed_on.get(day, ()):
                held.setdefault((unit_id, batch_id), (day, None))
            grown = True
            while grown:
                grown = False
                for source, target, moved in presence.moves.get(day, ()):
                    if (source, moved) in held and (target, moved) not in held:
                        held[(target, moved)] = (day, held[(source, moved)][1])
                        grown = True
                for unit_id, holder in list(held):
                    if self._cleaner(holder):
                        continue
                    for other in presence.batches.get(unit_id, ()):
                        if (unit_id, other) not in held and presence.during(unit_id, other, day):
                            held[(unit_id, other)] = (day, (unit_id, holder, held[(unit_id, holder)][1] is not None))
                            grown = True
            for lot in [lot for lot in held if presence.count_at_end(*lot, day) <= 0]:
                since, via = held.pop(lot)
                found.append((*lot, since, day, via))
        return found + [(*lot, since, None, via) for lot, (since, via) in held.items()]

    def lots(self):
        """[Hold]: every lot every withdrawal of this reader holds or held, ended ones too."""
        if self._lots is None:
            self._lots, self._by_unit, self._by_lot = [], defaultdict(list), defaultdict(list)
            for index, withdrawal in enumerate(self.withdrawals()):
                seeds = self._seeds[index]
                codes = tuple(sorted(self.units[unit_id].code for unit_id in seeds if unit_id in self.units))
                for unit_id, batch_id, since, left, via in self._walk(withdrawal, seeds):
                    hold = Hold(withdrawal, unit_id, batch_id, since, left,
                                self.units[via[0]].code if via else '', self.batches[via[1]].code if via else '',
                                codes, frozenset(seeds), bool(via and via[2]), self.batches[withdrawal.batch_id].code)
                    self._lots.append(hold)
                    self._by_unit[unit_id].append(hold)
                    self._by_lot[(unit_id, batch_id)].append(hold)
        return self._lots

    def of_lot(self, unit_id, batch_id, day):
        """The Holds of the fish of the batch in the unit on `day`."""
        self.lots()
        return [hold for hold in self._by_lot.get((unit_id, batch_id), ()) if hold.on(day)]

    def of_unit(self, unit_id, day):
        """[Hold]: the unit's own withdrawal line on `day`, what the harvest check reads. The unit is held as a whole
        (rule 1 C), so each cause is said once per batch (its latest end), and not again for the fish that are held only
        because they are beside the exposed fish of that cause while those are in the unit: they are named by the
        exposed batch's line, which holds every fish in the unit. A cleaner-fish line never stands for production fish
        (farm.handling.check.held_apart reads the line's batch)."""
        self.lots()
        latest = {}
        for hold in self._by_unit.get(unit_id, ()):
            if hold.on(day):
                key = (source_key(hold.source), hold.batch_id)
                if key not in latest or _rank(hold) > _rank(latest[key]):
                    latest[key] = hold
        kept = []
        for (cause, _batch), hold in latest.items():
            covering = [own for (theirs, _own), own in latest.items()
                        if theirs == cause and own.own and not self._cleaner(own.batch_id)]
            if hold.own or not any(not _later(hold.until, own.until) for own in covering):
                kept.append(hold)
        order = {id(withdrawal): index for index, withdrawal in enumerate(self.withdrawals())}
        return sorted(kept, key=lambda hold: (str(hold.batch_id), order[id(hold.withdrawal)]))

    def current(self, hold):
        """For a reader whose `today` is not one site's own (a write guard, what blocks a deletion): whether the lot
        is held now. Its fish are there (or left today at the earliest) and the withdrawal holds now (`holds`)."""
        return (hold.left is None or hold.left >= self.today) and self.holds(hold.withdrawal)


def _where(spans, matters):
    """({unit id}, the first day) the batches were in units, by the day each could last pass a hold on (`matters`: {batch id: day})."""
    spans.batches(matters)
    there = [(unit_id, began) for batch_id, until in matters.items()
             for unit_id, (began, _ended) in spans.of_batch[batch_id].items() if began <= until]
    return {unit_id for unit_id, _began in there}, min((began for _unit_id, began in there), default=None)


def _could_have_reached(batch_ids, unit_ids, first):
    """The courses that can have reached the batches: given where they were (`_where`) since they came there, or before they came."""
    given = Q(before_batch__in=list(batch_ids))
    return given | courses.given_in(unit_ids) & Q(end_date__gte=first) if unit_ids else given


def met_by(spans, treatments):
    """{treatment id: the batches the course can have reached}, by the spans (farm.stock.read.Spans): those with fish in
    one of its units on its days, and of medicine given before the fish came the batch that came with it."""
    treatments, days = list(treatments), {}
    for treatment in treatments:
        for unit_id, first in courses.places(treatment).items() if treatment.before_batch_id is None else ():
            days[unit_id] = min(first, days.get(unit_id, first))
    spans.units(days)                                   # the units of all of them at once
    spans.batches({treatment.before_batch_id for treatment in treatments if treatment.before_batch_id is not None})
    return {treatment.pk: {batch_id for unit_id, first in courses.places(treatment).items()
                           for batch_id in spans.met([unit_id], first, treatment.end_date)}
            if treatment.before_batch_id is None else
            {treatment.before_batch_id} if spans.of_batch[treatment.before_batch_id] else set() for treatment in treatments}


def covers(treatment, record):
    """Whether a treatment (live, its units prefetched) is an in-feed course of the feeding's unit on its day, one that goes on
    there since the fish were moved too (one given before the fish came covers no feeding here)."""
    if treatment.method != TreatmentMethod.IN_FEED or treatment.before_batch_id is not None or record.date > treatment.end_date:
        return False
    first = courses.places(treatment).get(record.unit_id)
    return first is not None and first <= record.date


def covered(record):
    """Whether a live in-feed treatment of the feeding's unit covers its day (the feeding dialog's notice)."""
    return any(covers(treatment, record) for treatment in
               Treatment.objects.filter(courses.given_in([record.unit_id])).prefetch_related(*courses.PLACES))


# ---- what the pages and the handling check read --------------------------------------------------------
@sealing.reads_as_system('the medicine withdrawal')
def _reached(unit_ids=(), species=None):
    """(the batches ever in `unit_ids` or of `species`, the farm's earliest today among EVERY unit they were ever in; None
    for no batches).

    The day a WRITE GUARD reads the withdrawals of fish on, as it always was: a withdrawal follows the fish, so the day is
    asked of every unit they were in, the one they are in now among them, and the earliest wins (the guard asks before the
    write stands, and asks rather once too often). The pages do not read this day: they read the site's own (`of_units`,
    `of_treatments`)."""
    batch_ids = set(stock_read.batches_ever_in(unit_ids)) if unit_ids else set()
    if species is not None:
        batch_ids.update(Batch.all_objects.filter(species=species).values_list('pk', flat=True))
    if not batch_ids:
        return batch_ids, None
    units = Tank.all_objects.select_related('production_department__site').in_bulk(stock_read.units_ever_of(batch_ids))
    return batch_ids, earliest_today(units.values())


def _guards_today(unit_ids, species=None):
    """The day of `_reached`, or None when no fish were ever there. On a farm whose sites' clocks all show one day it is
    that day, and where the fish were is not asked; else the database says on which clocks they were ever read."""
    today = softdelete.once('one today', one_today)
    if today is not None:
        return today
    return min((today_in(zone) for zone in stock_read.clocks_ever_of(unit_ids, species)), default=None)


@sealing.reads_as_system('the medicine withdrawal')
def _of_the_fish_now(today):
    """The Reader of every batch with fish on the farm on `today` or since."""
    return Reader({batch_id for _unit_id, batch_id in stock_read.there_since(None, today)}, today)


def held_reached(unit_ids=(), species=None, left=None):
    """Why a unit, a loop (the units in it) or a species is not deleted or restored now: the batches with fish a
    withdrawal holds today that deleting or restoring it would move. A lot is moved by `unit_ids` when
    - it is in one of them (the fish of a deleted unit show no withdrawal at all);
    - its withdrawal's batch was exposed in one of them (the treatment's unit, the medicated feeding's unit): without
      the unit the course reached nobody;
    - its withdrawal is in degree-days (an unknown end's minimum too) and its batch was in one of them since the course's
      last day: the unit's water counts for the end (rule 3: the lowest among every unit the batch is in, also one that was never treated; the
      vet's open question, rule 1), so its samples and its loop's move it;
    and by `species` when the lot's batch or its withdrawal's batch is of it (the species' withdrawal rows, its
    assumed temperature). A unit that was never treated, holds no held fish and whose water counts for no
    degree-days is NOT blocked by a hold elsewhere on a batch that was once in it (flow fault S-03, RULES case 9).
    `left` ({unit id: [(first day, last day)]}): units that were in the loop on those days and are in it no more: its
    water counts for the degree-days of those days still (farm/loops.py), and for nothing else.
    [] when nothing held is moved.

    Asked of the fish on the farm now, not of every batch there ever was in the units (the ten-year speed work): only a
    lot with fish there now, or gone since today began, is held now (`Reader.current`), and the reader follows each back
    to every batch a hold can have come to it from (`Spans.upstream`)."""
    left = left or {}
    today = _guards_today({*unit_ids, *left}, species)
    if today is None:
        return []
    unit_ids, reader = set(unit_ids), softdelete.once(('the withdrawals that hold fish now', today), lambda: _of_the_fish_now(today))

    def of_species(batch_id):
        return species is not None and reader.batches[batch_id].species_id == species.pk

    def water_counts(held):
        if held.accrual is None and held.least is None:
            return False
        after = held.last_treated + DAY
        return (any(reader.presence.during_between(unit_id, held.batch_id, after, date.max) for unit_id in unit_ids)
                or any(reader.presence.during_between(unit_id, held.batch_id, max(after, first), last)
                       for unit_id, days in left.items() for first, last in days))

    moved = {hold.batch_id for hold in reader.lots() if reader.current(hold) and (
        hold.unit_id in unit_ids or unit_ids & hold.exposed_in or water_counts(hold.withdrawal)
        or of_species(hold.batch_id) or of_species(hold.withdrawal.batch_id))}
    codes = sorted(reader.batches[batch_id].code for batch_id in moved)
    if not codes:
        return []
    return [ngettext('A medicine withdrawal holds batch %(batches)s, and this moves it: wait until it ends.',
                     'Medicine withdrawals hold batches %(batches)s, and this moves them: wait until they end.',
                     len(codes)) % {'batches': ', '.join(codes)}]


def weighed(record, write, unit_ids):
    """What a write to the stored `record` would do to the withdrawals of every fish ever in `unit_ids`, worked out as the
    guard works it (before, the write, after) in a savepoint rolled back: the messages of the change, [] when it changes
    none (the withdrawal gate's rule for a unit's loop, written outside the guard). `write`: {attname: value}, written as
    a queryset update, or a callable that writes it."""
    batch_ids, today = _reached(unit_ids)
    if not batch_ids:
        return []
    before = snapshot(batch_ids, today)
    with transaction.atomic(), gate.opened('weighing a write, rolled back'):
        if callable(write):
            write()
        else:
            type(record)._base_manager.filter(pk=record.pk).update(**write)
        after = snapshot(batch_ids | before.scope, today, before.since)
        transaction.set_rollback(True)
    return change(before, after).messages()


def blockers_while_live(record, new):
    """A unit's, a loop's, a species' or a sampling point's withdrawal_blockers() as they stand with it live (the
    withdrawal gate's rule for its deleted flag): the readers read live records, so the fish of a deleted unit show no
    withdrawal at all, and a restore is weighed as the record would stand restored (`new`: under the name it comes back with,
    its own being another's by now), in a savepoint rolled back."""
    if not record.is_deleted:
        return record.withdrawal_blockers()
    stands = {field.attname: getattr(new, field.attname) for field in record._meta.concrete_fields
              if getattr(new, field.attname) != getattr(record, field.attname)}
    with transaction.atomic(), gate.opened('weighing a restore, rolled back'):
        type(record)._base_manager.filter(pk=record.pk).update(**{**stands, 'is_deleted': False})
        record.is_deleted = False
        try:
            reasons = record.withdrawal_blockers()
        finally:
            record.is_deleted = True        # the caller's object as it was, as the row is again after the rollback
            transaction.set_rollback(True)
    return reasons


def site_days(units):
    """{today: [unit]}: the units by today on their own site's clock. THE day fish are read on is the day of the site
    they are on now (the owner's decision of 12.11.2026); every page that reads a withdrawal groups its units here."""
    by_today = defaultdict(list)
    for unit in units:
        by_today[local_today(unit)].append(unit)
    return by_today


def of_units(units, day=None):
    """{unit id: [Hold]} of the lots in each unit on `day` (default each unit's today) that a withdrawal holds then:
    the unit's own withdrawal line (`Reader.of_unit`), and what the harvest check reads. One reader per site's day
    (`site_days`), asked that day itself; the same number of queries for one unit as for fifty."""
    found, spans = {}, stock_read.Spans()
    for today, members in site_days(units).items():
        on = day or today
        batch_ids = spans.between([unit.pk for unit in members], on, on)
        if not batch_ids:
            continue
        reader = Reader(batch_ids, today, spans, first=min(on, today), last=on)
        for unit in members:
            holds = reader.of_unit(unit.pk, on)
            if holds:
                found[unit.pk] = holds
    return found


@dataclass(frozen=True)
class Reached:
    """Fish a treatment reached or holds, as the Treatments list shows them: a batch, read on today of the site its
    held fish are on now."""
    batch: Batch
    withdrawal: object              # the Hold (or the Withdrawal, for fish that are nowhere any more) with the latest
                                    # end; None: the treatment has no medicine, or is voided
    held: bool                      # a lot of the batch is held by the treatment on `today`
    today: object                   # today on the site these fish are on
    units: tuple = ()               # the codes of the units of this part, when the batch is on sites of different days
    shared: bool = False            # not exposed itself: held because it shared a unit with held fish
    where: tuple = ()               # the codes of the units its lots under this treatment's withdrawal are in now
    restricted: bool = False        # the person looking may not see the batch: its code is not said

    @property
    def code(self):
        """The batch as the person looking reads it."""
        return str(_('a restricted batch')) if self.restricted else self.batch.code


def _as_stored(treatments):
    """The treatments with the units they were given in as they are stored: the person looking reads none that lies in a cell of a
    confidential trial today, whenever the course was. No statement for the system and a person from whom nothing is hidden."""
    if sealing.who() is None or not any(sealing.reach().hidden.values()):
        return treatments
    with sealing.system('the medicine withdrawal: the units a course was given in'):
        stored = (Treatment.all_objects.select_related('medicine', 'before_batch').prefetch_related(*courses.PLACES)
                  .in_bulk([treatment.pk for treatment in treatments]))
    return [stored.get(treatment.pk, treatment) for treatment in treatments]


def of_treatments(treatments):
    """{treatment id: [Reached]} for the Treatments list (the treatments' units prefetched): each batch with fish a
    treatment reached, and each batch its withdrawal holds through a shared unit (rule 1 C), with the units those
    lots are in now and the withdrawal on them, read as the unit's own line reads it (`of_units`): on today of the
    site the fish are on now, by the same reader, asked that same day. So the list, "Under withdrawal today", the day
    counts and the unit's line are one answer. A batch whose held fish are on sites of different days is shown once
    per day (`units`: that part's; `where` names the units of every part, always). A batch the treatment reached whose exposed fish are nowhere any more (harvested out) is shown once,
    without a unit, not held, with the withdrawal the course put on it, read on the day of the units the course was
    given in. One reader per site's day.

    **What is said of a course never depends on the others asked with it**, whoever is looking. The fish are found from the units it
    was given in as stored (`_as_stored`): asked by the units the person reads, a course given in a tank that is in a confidential trial
    today reached nobody, unless another course of the page had the farm read (HLT-LATE-1). What is said of them is the person's: a lot
    in a unit they may not see is not there, a batch whose fish are all in such units is said as one whose fish are nowhere any more,
    and a batch they may not see that lies in a unit they do is held there without its code (`Reached.code`).

    A course planned for a day still to come holds nothing today: the fish in its units are shown with the withdrawal it will put on
    them, read on its first day as the check of a harvest planned for then reads it."""
    treatments = list(_as_stored(treatments))
    prefetch_related_objects(treatments, *courses.PLACES)
    found = {treatment.pk: [] for treatment in treatments}
    given = {treatment.pk: set(courses.places(treatment)) for treatment in treatments}
    spans = stock_read.Spans()
    met = met_by(spans, treatments)
    batch_ids = {batch_id for ids in met.values() for batch_id in ids}
    if not batch_ids:
        return found
    # The days of every site: the fish a course holds can be on any of them.
    units = Tank.all_objects.select_related('production_department__site').in_bulk()
    today_of = {pk: local_today(unit) for pk, unit in units.items()}
    readers = {today: Reader(batch_ids, today, spans, only=treatments) for today in sorted(set(today_of.values()))}
    planned = {treatment.pk for treatment in treatments if courses.planned(treatment, units)}
    for day in sorted({treatment.start_date for treatment in treatments if treatment.pk in planned}):
        begins = [treatment for treatment in treatments if treatment.pk in planned and treatment.start_date == day]
        reader = Reader(batch_ids, day, spans, only=begins)
        for treatment in begins:
            found[treatment.pk] = sorted((Reached(
                reader.batches[batch_id], reader.of_treatment(treatment, batch_id) if treatment.medicine_id else None, False, day)
                for batch_id in reader.treated(treatment)), key=lambda each: each.batch.code)
    for treatment in treatments:
        if treatment.pk in planned:
            continue
        live = bool(treatment.medicine_id or treatment.before_batch_id) and not treatment.is_deleted
        gone = earliest_today(units[unit_id] for unit_id in given[treatment.pk] if unit_id in units)
        rows, exposed, listed = [], {}, set()
        for today, reader in readers.items():
            for batch_id in reader.treated(treatment):
                exposed.setdefault(batch_id, reader)
            parts = defaultdict(list)
            for hold in reader.lots() if live else ():
                if (hold.treatment is not None and hold.treatment.pk == treatment.pk
                        and today_of.get(hold.unit_id) == today and hold.there(today)
                        and reader.presence.during(hold.unit_id, hold.batch_id, today)):
                    parts[hold.batch_id].append(hold)
            for batch_id, holds in parts.items():
                listed.add(batch_id)
                rows.append(Reached(reader.batches[batch_id], max(holds, key=_rank),
                                    any(hold.on(today) for hold in holds), today,
                                    shared=all(hold.shared for hold in holds),
                                    where=tuple(sorted({units[hold.unit_id].code for hold in holds}))))
        several = {batch.pk for batch in (row.batch for row in rows)
                   if len({row.today for row in rows if row.batch.pk == batch.pk}) > 1}
        rows = [replace(row, units=row.where) if row.batch.pk in several else row for row in rows]
        for batch_id, reader in exposed.items():
            if batch_id not in listed:
                reader = readers.get(gone, reader)
                rows.append(Reached(reader.batches[batch_id], reader.of_treatment(treatment, batch_id) if live else None,
                                    False, reader.today))
        found[treatment.pk] = sorted(rows, key=lambda each: (each.batch.code, each.units))
    if hidden := hidden_rows(Batch, {row.batch.pk for rows in found.values() for row in rows}):
        found = {pk: [replace(row, restricted=row.batch.pk in hidden) for row in rows] for pk, rows in found.items()}
    return found


# ---- harvests (and live deliveries) already recorded inside a withdrawal (audit F-195) ---------------------
@dataclass(frozen=True)
class HarvestInside:
    """A harvest recorded on a day a withdrawal holds fish of its unit: its own batch, or a batch that shared the unit
    that day (`held`; a net cannot separate the batches of a unit, flow fault S-02): fish that may have gone to food
    medicated, unless the harvest is recorded as destroyed or sent to ensilage (`not_for_food`: said so). It arises
    when the withdrawal is entered or grows after the harvest (a backdated treatment, a longer course, a corrected
    temperature, a medicine's withdrawal changed); a harvest made while the withdrawal was known is warned of then
    (farm/handling/check.py). As a warning of a treatment's dialog it is acknowledged like the handling warnings
    (`warning`, `key`, `message`, and what the acknowledgement keeps: `operation_id`, `until`, `approximate`,
    `reason`, and `batch`: the batch that is held, as the harvest's own acknowledgement names it).

    **A live delivery is a harvest here** (the owner's decision 13 of 19.11.2026): its fish left the farm alive and may
    be eaten, so a delivery a later write puts inside a withdrawal is found, asked, stored and logged exactly as a
    harvest is, by this same class (`line` is then the delivery's line; check.WITHDRAWAL_LINES says which lines are
    such); only its words differ (`delivery`: "Live delivery of … to <destination> lies inside this withdrawal (the fish
    may leave the farm from …)"), and its acknowledgement row is `delivered`, naming the delivery."""
    line: object                          # the harvest's (the delivery's) StockMovement: its operation, unit, batch, fish
    withdrawal: Withdrawal
    held: object = None                   # the Batch the withdrawal is of; None: read as the harvest's own
    hold: Hold = None                     # the lot of the harvested fish the withdrawal holds, with how it came to

    @property
    def delivery(self):
        """Whether the fish left alive (a live delivery), not harvested."""
        return self.line.kind == MovementKind.DELIVERY

    @property
    def warning(self):
        return WithdrawalWarning.DELIVERED if self.delivery else WithdrawalWarning.HARVESTED

    @property
    def operation_id(self):
        return self.line.operation_id

    @property
    def harvest(self):
        """The operation the acknowledgement names (its `harvest`): the harvest, or the live delivery."""
        return self.line.operation_id

    @property
    def until(self):
        return self.withdrawal.until

    @property
    def approximate(self):
        return self.withdrawal.estimated

    @property
    def reason(self):
        return describe(self.withdrawal)

    @property
    def fish(self):
        return -self.line.count_delta

    @property
    def facility(self):
        """The slaughter facility a harvest went to (None for a live delivery: `destination`; and for fish destroyed or sent
        to ensilage that went to none)."""
        record = getattr(self.line.operation, 'harvest_record', None)
        return record.facility if record is not None else None

    @property
    def destination(self):
        """Whom a live delivery went to ('' for a harvest, or a delivery without its record)."""
        record = getattr(self.line.operation, 'delivery_record', None) if self.delivery else None
        return record.destination if record is not None else ''

    @property
    def taken_to(self):
        """Where the fish went, as the messages name it: the facility, or the delivery's receiver."""
        if self.delivery:
            return self.destination or _('an unknown receiver')
        if self.facility is not None:
            return self.facility.name
        # a harvest recorded before the record existed does not say; fish destroyed or ensiled may have gone to none
        return _('no slaughter facility') if hasattr(self.line.operation, 'harvest_record') else _('an unknown facility')

    @property
    def not_for_food(self):
        """Where the fish of a harvest not for food went, in the words of the harvest's own page ("Destroyed, not for food"); ''
        for fish for food, a live delivery, and a harvest recorded before the record existed, which does not say."""
        record = getattr(self.line.operation, 'harvest_record', None)
        return record.get_purpose_display() if record is not None and record.purpose in NOT_FOR_FOOD else ''

    @property
    def batch(self):
        """The batch the withdrawal holds: the harvest's own, or the one that shared its unit that day."""
        return self.held if self.held is not None else self.line.batch

    @property
    def own(self):
        """Whether the withdrawal holds the harvested batch itself (else a batch that shared its unit)."""
        return self.withdrawal.batch_id == self.line.batch_id

    def key(self):
        """What the person saw, as text: a change in it asks them again. The withdrawal is named by what it says, not by
        its record's id: a write asked about and sent again makes a new record."""
        return (f'{self.warning}:{self.line.operation_id}:{self.line.batch_id}:{self.withdrawal.batch_id}:{self.until}:'
                f'{self.approximate}:{self.reason}')

    def identity(self):
        """Which harvest of which batch inside which withdrawal of which batch: what a guard compares before and after
        a write."""
        return (self.line.operation_id, self.line.batch_id, self.withdrawal.batch_id,
                source_key(self.withdrawal.source))

    def message(self):
        """The warning in the person's language (the activity log builds it in English). A harvest (a live delivery) the
        person may not read is said without its day, unit, batch, fish or where they went, nor how another batch's
        withdrawal holds them (core-fixes-6a A1's rule for a message about another record, REVIEW-1 M3), and the same whether
        they went to food or not: the withdrawal's end and the question stand; a unit or a batch they may not see today is not
        named (`_shown`)."""
        if hidden_rows(StockMovement, [self.line.pk]):
            if self.delivery:
                return _('A live delivery in confidential work that is not shared with you lies inside this withdrawal '
                         '(%(end)s): medicated fish sold alive may have been eaten.') % {
                    'end': leave_from(self.until, self.approximate)}
            return _('A harvest in confidential work that is not shared with you lies inside this withdrawal (%(end)s): '
                     'medicated fish may have gone to food.') % {
                'end': harvest_from(self.until, self.approximate)} + ' ' + _(
                'Those who may read that work can see whether they did.')
        sealing.name(StockMovement, [self.line.pk])
        unit, batch = self.line.unit.code, self.line.batch.code
        params = {'date': shown_date(self.line.operation.date), 'unit': _code(Tank, unit),
                  'batch': _code(Batch, batch), 'fish': formats.number_format(self.fish, force_grouping=True),
                  'facility': self.taken_to}
        if self.delivery:                   # a live delivery's end in its own words (F-1): not "harvest from"
            text = _('Live delivery of %(date)s from %(unit)s (%(batch)s, %(fish)s fish to %(facility)s) lies inside '
                     'this withdrawal (%(end)s): medicated fish sold alive may have been eaten.') % {
                **params, 'end': leave_from(self.until, self.approximate)}
        elif self.not_for_food:
            text = _('Harvest of %(date)s from %(unit)s (%(batch)s, %(fish)s fish to %(facility)s) lies inside this '
                     'withdrawal (%(end)s). It is recorded as “%(purpose)s”.') % {
                **params, 'end': harvest_from(self.until, self.approximate), 'purpose': self.not_for_food}
        else:
            text = _('Harvest of %(date)s from %(unit)s (%(batch)s, %(fish)s fish to %(facility)s) lies inside this '
                     'withdrawal (%(end)s): medicated fish may have gone to food.') % {
                **params, 'end': harvest_from(self.until, self.approximate)}   # the one wording of a withdrawal's end
        if not self.own:
            text += ' ' + self.through()
        return text

    @property
    def chained(self):
        """Whether the fish harvested are held through a batch that was itself only held by sharing a unit (not the
        withdrawal's own batch): the withdrawal's batch need never have been in a unit with them."""
        return self.hold is not None and self.hold.chain and self.hold.via_batch != self.batch.code

    @property
    def beside(self):
        """Whether the withdrawal's own batch was in the harvested unit with the fish harvested (else they met it in
        another unit before, or met fish held with it: `chained`)."""
        return self.hold is None or (not self.chained and self.hold.via_unit in ('', self.line.unit.code))

    def through(self):
        """How a withdrawal of another batch came to hold the fish harvested (delivered alive: `delivery`): a unit or a
        batch the person may not see is not named (`_shown`), and of a course they may not read, not the unit the fish
        shared with its held fish (`_held_how`'s rule)."""
        delivered = self.delivery
        held = _code(Batch, self.batch.code)
        if _is_withheld(self.hold if self.hold is not None else self.withdrawal):
            text = (_('The withdrawal is of %(held)s, whose held fish shared a unit with the fish delivered: the fish of '
                      'one unit cannot be told apart.') if delivered else
                    _('The withdrawal is of %(held)s, whose held fish shared a unit with the fish harvested: the fish '
                      'of one unit cannot be told apart.'))
            return text % {'held': held}
        if self.chained:
            text = (_('The withdrawal is of %(held)s: the fish delivered shared %(unit)s with %(with)s, which waits '
                      'with %(held)s, and the fish of one unit cannot be told apart.') if delivered else
                    _('The withdrawal is of %(held)s: the fish harvested shared %(unit)s with %(with)s, which waits '
                      'with %(held)s, and the fish of one unit cannot be told apart.'))
        elif self.beside:
            text = (_('The withdrawal is of %(held)s, which was in %(unit)s with the fish delivered: the fish of '
                      'one unit cannot be told apart.') if delivered else
                    _('The withdrawal is of %(held)s, which was in %(unit)s with the fish harvested: the fish of '
                      'one unit cannot be told apart.'))
            return text % {'held': held, 'unit': _code(Tank, self.line.unit.code)}
        else:
            text = (_('The withdrawal is of %(held)s: the fish delivered shared %(unit)s with %(with)s before, and '
                      'the fish of one unit cannot be told apart.') if delivered else
                    _('The withdrawal is of %(held)s: the fish harvested shared %(unit)s with %(with)s before, and '
                      'the fish of one unit cannot be told apart.'))
        return text % {'held': held, 'unit': _code(Tank, self.hold.via_unit),
                       'with': _code(Batch, self.hold.via_batch)}

    def same_harvest(self):
        """Which harvest of which batch it is, whatever the withdrawal's end."""
        return self.line.operation_id, self.line.batch_id


@sealing.reads_as_system('the medicine withdrawal')
def _harvest_lines(batch_ids=None, since=None, unit_ids=(), operation_ids=None):
    """The live lines of the fish that left the farm and may be eaten: a harvest's and a live delivery's
    (check.WITHDRAWAL_LINES, the owner's decisions 12 and 13), of `batch_ids`, and of any batch out of `unit_ids`; from
    `since`; of `operation_ids` alone; with what a finding names. THE one read of them every after-the-fact check goes through (the guard's
    snapshots, check_withdrawal), so a delivery is never compared otherwise than a harvest."""
    lines = StockMovement.objects.filter(kind__in=sorted(check.WITHDRAWAL_LINES.values()),
                                         operation__is_deleted=False).select_related(
        'operation__harvest_record__facility', 'operation__delivery_record', 'unit__production_department__site',
        'batch')
    if batch_ids is not None:
        lines = lines.filter(Q(batch_id__in=batch_ids) | Q(unit_id__in=unit_ids))
    if since is not None:
        lines = lines.filter(operation__date__gte=since)
    if operation_ids is not None:
        lines = lines.filter(operation_id__in=operation_ids)
    return list(lines.order_by('operation__date', 'unit__code', 'pk'))


def _inside(reader, lines):
    """THE rule: a harvest (a live delivery: the owner's decision 13, `_harvest_lines`) lies inside a withdrawal that
    holds the lot of the harvested fish (their batch in their
    unit) on the harvest's day (Hold.on: the lot is there, the day its last fish left too, and the withdrawal holds:
    from the treatment's first day, or the medicated feeding's, to the day before the fish may be harvested). The lots
    say which fish a withdrawal holds (rule 1): the exposed fish, where they were moved, and every batch that was in a
    unit with held fish (the fish of one unit go to food together, S-02; also fish that came in and left again that
    day, review F-03), also after they moved on. Production fish are never held by a lot of cleaner fish (the
    owner's decision 6), so a harvest is never inside a cleaner fish's withdrawal. `reader` has read the harvested batches."""
    found = []
    for line in lines:
        for hold in reader.of_lot(line.unit_id, line.batch_id, line.operation.date):
            found.append(HarvestInside(line, hold.withdrawal, reader.batches[hold.withdrawal.batch_id], hold))
    best = {}
    for each in found:                    # a withdrawal holds a lot once a day; a lot ended and begun again that day
        best.setdefault((each.line.pk, each.identity()), each)
    return sorted(best.values(), key=lambda each: (each.line.operation.date, each.line.unit.code, each.line.pk,
                                                   each.withdrawal.start, each.batch.code))


def harvests_inside(operation_ids=None):
    """Every live harvest and live delivery (of `operation_ids`, when they are given) that lies inside a withdrawal that holds
    its fish, however it came to (check_withdrawal; `_harvest_lines`):
    one reader per farm-local today of the harvested units (sites in different time zones), over the harvested
    batches (the reader loads the batches they can have met)."""
    every = _harvest_lines(operation_ids=operation_ids)
    spans, by_today = stock_read.Spans(), defaultdict(list)
    for line in every:
        by_today[local_today(line.unit)].append(line)
    found = []
    for today, lines in sorted(by_today.items()):
        found += _inside(Reader({line.batch_id for line in lines}, today, spans,
                                first=min(line.operation.date for line in lines),
                                last=max(line.operation.date for line in lines)), lines)
    return found


def acknowledgements(found):
    """For each of `found` (HarvestInside) the acknowledgements that name its harvest, its batch and its withdrawal, as
    [(when it was given, the end it was given for)]: the handling check's of the harvest itself, the guard's of the write
    that brought it inside, and the one given once it was found inside (services.acknowledge_inside). An acknowledgement counts for what it names and never for another one (cross-review
    2, 8). Its batch is the one that is held: the harvested one, or one that shared its unit (S-02), or the harvested batch
    itself when its fish are held because they shared a unit before (S-03: the harvest's warning named them, the unit's line)."""
    operations = {each.operation_id for each in found}
    delivered = {each.operation_id for each in found if each.delivery}
    given = defaultdict(list)
    for operation, batch, source, until in check.withdrawals_gone_past(operations):
        given[(operation, batch, source)].append(
            ('the delivery was recorded' if operation in delivered else 'the harvest was recorded', until))
    itself = audit.entity_type_of(StockOperation)
    for row in WithdrawalAcknowledgement.objects.filter(harvest_id__in=operations):
        afterwards = (row.record_type, row.record_id) == (itself, str(row.harvest_id))
        given[(row.harvest_id, row.batch_id, row.source)].append(
            ('it was found afterwards' if afterwards else f'the {row.record_type} was recorded', row.until))
    return [[row for batch_id in dict.fromkeys((each.batch.pk, each.line.batch_id))
             for row in given.get((each.operation_id, batch_id, source_key(each.withdrawal.source)), [])] for each in found]


def covering(rows, until):
    """Those of `rows` (acknowledgements) that cover a withdrawal's end `until` (None: unknown): given for an end as late or
    later. One whose end moved later since is not acknowledged."""
    return [(what, given) for what, given in rows if given is None or (until is not None and until <= given)]


def unacknowledged(found=None):
    """The harvests and live deliveries inside a withdrawal (`harvests_inside`) whose fish may have gone to food and that
    nobody has gone on past for the end it has now. Every write a person makes is asked about (`guarded`); these came inside
    without one: a probe's day closed late, a release that counts a withdrawal otherwise, rows brought in. The daily check
    fails on them (check_withdrawal --check) and services.acknowledge_inside answers them."""
    found = harvests_inside() if found is None else found
    return [each for each, rows in zip(found, acknowledgements(found))
            if not each.not_for_food and not covering(rows, each.until)]


# ---- the withdrawal guard: every write that changes a withdrawal (cross-reviews 1 and 2 of F-195, F-196) ----
def _end(withdrawals):
    """The latest end of some withdrawals, None (unknown) being the latest of all; with none, there is no end."""
    dated = [each.until for each in withdrawals]
    return None if any(until is None for until in dated) else max(dated)


def _later(first, second):
    """Whether withdrawal end `first` is after `second` (None: unknown, later than any day)."""
    if first is None:
        return second is not None
    return second is not None and first > second


@dataclass(frozen=True)
class Released:
    """Fish held today by a withdrawal whose end a write moves earlier (`until_after`), or ends today (no withdrawal
    holds them after it: `freed`): a course voided or shortened, a medicine's withdrawal shortened, a medicated feeding
    voided, a temperature corrected, a move of fish voided or dated before the course that reached them. Asked whether
    or not the new end is still ahead (cross-review 2, 4). The fish are a lot: a batch in a unit (`unit`)."""
    batch: object
    withdrawal: Withdrawal                # the one that held the fish longest before the write
    until_after: object = None            # the end after the write
    freed: bool = False                   # no withdrawal holds the fish today after the write
    unit: object = None                   # the unit the fish are in after the write
    over: object = None                   # of an end nobody knew: the day it was over on, as the write lets it be worked out

    warning = WithdrawalWarning.RELEASED
    harvest = None

    @property
    def until(self):
        return self.withdrawal.until

    @property
    def approximate(self):
        return self.withdrawal.estimated

    @property
    def reason(self):
        return describe(self.withdrawal)

    def key(self):
        after = 'free' if self.freed else self.until_after
        return f'released:{self.batch.pk}:{self.unit.pk}:{self.until}:{after}:{self.approximate}:{self.reason}'

    def message(self):
        """A unit or a batch the person may not see today is not named (`_shown`); the withdrawal's words are
        `describe`'s."""
        params = {'batch': _code(Batch, self.batch.code), 'unit': _code(Tank, self.unit.code), 'withdrawal': self.reason,
                  'until': shown_date(self.until) if self.until else _('an unknown end'),
                  'after': shown_date(self.until_after) if self.until_after else _('an unknown end')}
        if self.freed and self.over is not None:
            return _('%(batch)s in %(unit)s is held today (%(withdrawal)s). Its end was not known until now: as this lets it be worked '
                     'out it was over on %(over)s, and the fish could go to food.') % {**params, 'over': shown_date(self.over)}
        if self.freed:
            return _('%(batch)s in %(unit)s is held today (%(withdrawal)s) and would no longer be held by a medicine '
                     'withdrawal after this change: the fish could go to food.') % params
        return _('%(batch)s in %(unit)s is held (%(withdrawal)s): after this change its withdrawal would end earlier, '
                 'the fish may go to food from %(after)s instead of %(until)s.') % params


@dataclass(frozen=True)
class WorkedOut:
    """Fish held by a withdrawal whose end nobody knew, for want of a temperature, and that a measurement lets be worked out: still
    ahead. Nobody is let go and nothing is gone past, so it is said after the save and logged as an ordinary line, never asked
    (the Norwegian reader's finding 1: "fish freed from a withdrawal" stood in the name of whoever read the thermometer)."""
    batch: object
    unit: object
    withdrawal: Hold                      # the one that holds them longest now


@dataclass(frozen=True)
class Combined:
    """Fish that wait longer for the harvest after a stock operation, because it combines them with held fish: fish
    that were not held, and fish held to an earlier end than the hold they now share (the
    owner's decisions 7 and 8 of 16.11.2026: fish moved into a tank that already holds fish are one group with them,
    whoever is combined waits for the others' withdrawal, wherever those fish go; it is SAID at the move, and the move
    is allowed). Asked like every warning of the guard, by a tick; stored as a handling acknowledgement of the
    operation (the batch that now waits, the end, the withdrawal's source and this sentence) and logged critical. It
    is not a withdrawal gone past (no fish goes to food by it), so the second-person setting does not apply."""
    batch: object
    unit: object
    withdrawal: Hold                      # the Hold on the lot after the operation, with how it came to

    warning = 'combined'
    harvest = None

    @property
    def until(self):
        return self.withdrawal.until

    @property
    def approximate(self):
        return self.withdrawal.estimated

    @property
    def reason(self):
        return self.message()

    def key(self):
        # The batch by its code: a batch the operation itself stocks has a new id each time it is sent; so has the
        # medicine that batch came with (HLT-2), named by what it says.
        given = self.withdrawal.treatment
        cause = (f'before:{given.medicine_id}:{given.end_date}' if given is not None and given.before_batch_id
                 else source_key(self.withdrawal.source))
        return (f'combined:{self.batch.code}:{self.unit.pk}:{self.until}:{self.approximate}:'
                f'{cause}:{self.withdrawal.via_unit}:{self.withdrawal.via_batch}')

    def message(self):
        """Who the fish wait with: the held fish they are combined with and where; or, when the operation made them
        exposed themselves (fish moved or stocked into the treated unit dated on a course day, and where those fish
        went since: there is no other batch to name), the fish treated there. Never a sentence with an empty name
        (verification V-3). A unit or a batch the person may not see is not named (`_shown`, as `_held_how`), and the
        withdrawal's words are `describe`'s (a course they may not read is not said: 12c-G2); of such a course, neither
        the units it was given in nor where the held fish are combined with these (`_held_how`'s rule, REVIEW-1 L5)."""
        hold = self.withdrawal
        params = {'batch': _code(Batch, self.batch.code), 'unit': _code(Tank, self.unit.code),
                  'with': _code(Batch, hold.via_batch), 'end': harvest_from(self.until, self.approximate),
                  'withdrawal': describe(hold.withdrawal)}
        if _is_withheld(hold):
            if hold.shared:
                if self.until is None:
                    return _('%(batch)s in %(unit)s will wait for the harvest with %(with)s, the held fish it is '
                             'combined with, and the end of that withdrawal is not known. %(withdrawal)s') % params
                return _('%(batch)s in %(unit)s will wait for the harvest with %(with)s, the held fish it is combined '
                         'with: %(end)s. %(withdrawal)s') % params
            if self.until is None:
                return _('%(batch)s in %(unit)s will wait for the harvest with held fish, and the end of that '
                         'withdrawal is not known. %(withdrawal)s') % params
            return _('%(batch)s in %(unit)s will wait for the harvest with held fish: %(end)s. %(withdrawal)s') % params
        units_shown = _shown(Tank, [*hold.treated_in, hold.via_unit])
        params.update({'where': units_shown.get(hold.via_unit, hold.via_unit),
                       'units': ', '.join(dict.fromkeys(units_shown[code] for code in hold.treated_in if code))})
        if not hold.shared:
            if hold.feeding is not None:
                return _('%(batch)s in %(unit)s will wait for the harvest with the fish given medicated feed in '
                         '%(units)s, and the end of that withdrawal is not known. %(withdrawal)s') % params
            if self.until is None:
                return _('%(batch)s in %(unit)s will wait for the harvest with the fish treated in %(units)s, and the '
                         'end of that withdrawal is not known. %(withdrawal)s') % params
            return _('%(batch)s in %(unit)s will wait for the harvest with the fish treated in %(units)s: %(end)s. '
                     '%(withdrawal)s') % params
        if self.until is None:
            return _('%(batch)s in %(unit)s will wait for the harvest with %(with)s, the held fish it is combined with '
                     'in %(where)s, and the end of that withdrawal is not known. %(withdrawal)s') % params
        return _('%(batch)s in %(unit)s will wait for the harvest with %(with)s, the held fish it is combined with '
                 'in %(where)s: %(end)s. %(withdrawal)s') % params


@dataclass(frozen=True)
class HeldAgain:
    """Fish that are not held today and are held after a change of the rule of how long an end without a rule holds
    (rule 8; a longer ceiling: a course that had given up holds again, verification V-7). Asked like every warning of
    the guard, stored as a withdrawal acknowledgement (`held`) and logged critical. Nobody's fish go to food by it
    (the harvests it puts inside the withdrawal are asked about beside it), so the second-person setting does not
    apply to it alone."""
    batch: object
    unit: object
    withdrawal: Hold                      # the Hold on the lot after the change, with how it came to

    warning = WithdrawalWarning.HELD
    harvest = None

    @property
    def until(self):
        return self.withdrawal.until

    @property
    def approximate(self):
        return self.withdrawal.estimated

    @property
    def reason(self):
        return describe(self.withdrawal)

    def key(self):
        return (f'held:{self.batch.pk}:{self.unit.pk}:{self.until}:{self.approximate}:'
                f'{source_key(self.withdrawal.source)}:{self.reason}')

    def message(self):
        """A unit or a batch the person may not see today is not named (`_shown`)."""
        return _('%(batch)s in %(unit)s is not held today and would be held again by a medicine withdrawal after '
                 'this change, and the end of that withdrawal is not known. %(withdrawal)s') % {
            'batch': _code(Batch, self.batch.code), 'unit': _code(Tank, self.unit.code), 'withdrawal': self.reason}


@dataclass(frozen=True)
class Snapshot:
    """The withdrawals of some fish as the stored facts give them now: the harvests inside one (by identity), the
    withdrawals that hold each lot today (`held`: {(unit id, batch id): [Hold]}), the lots with fish now (`stocked`),
    the moves of fish between units (`transfers`) and the batches all this is said of (`scope`: the batches asked and every
    batch their fish can have reached since: Reader's `onwards`). A write changes nothing for fish outside it: their holds
    come from a course that did not reach the fish written about, by a path that did not go through them."""
    inside: dict
    held: dict
    scope: frozenset = frozenset()
    stocked: frozenset = frozenset()
    transfers: frozenset = frozenset()
    since: object = LIFE
    over: dict = field(default_factory=dict)            # {(unit id, batch id): {its cause: the day it was over on}}


def snapshot(batch_ids, today, since=LIFE, back=None):
    """The Snapshot of the fish `batch_ids` on `today`, read from `since` (default: the first day that can matter to
    them, Reader's LIFE, and `back` when the write reaches further back; the guard reads its second snapshot from the
    first one's day, so the two compare the same days)."""
    if not batch_ids:
        return Snapshot({}, {})
    reader = Reader(batch_ids, today, first=since, back=back, onwards=True)
    held, over = defaultdict(list), defaultdict(dict)
    for hold in reader.lots():
        # held now, by the reader's rule for several clocks: the guards read it too
        if hold.batch_id in reader.asked and reader.current(hold):
            held[(hold.unit_id, hold.batch_id)].append(hold)
        elif hold.batch_id in reader.asked and hold.until is not None:
            over[(hold.unit_id, hold.batch_id)][_cause(hold)] = hold.until
    # The harvests and live deliveries of every one of these batches: a harvest of a batch that was never treated lies
    # inside a withdrawal when its fish shared a unit with held fish (`_inside`).
    lines = _harvest_lines(reader.asked, since=reader.first)
    stocked = frozenset(lot for lot, (_days, counts) in reader.presence.timelines.items()
                        if counts[-1] > 0 and lot[1] in reader.asked)
    return Snapshot({each.identity(): each for each in _inside(reader, lines)}, dict(held), frozenset(reader.asked), stocked,
                    frozenset(move for move in reader.presence.transfers if move[-1] in reader.asked), reader.first, dict(over))


def held_with(batch_ids, first=None, spans=None, **settings):
    """The batches the withdrawals of `batch_ids` hold, from the day `first` on (None: in their whole life), or could hold
    once the write is made: every batch with a lot under a withdrawal worked out for one of them (the exposed fish, where
    they were moved, the fish that shared a unit with them). What a write that can change those withdrawals locks beside
    its own fish (farm.stock.services.lock_fish). Read on the company's day: the ends decide only which withdrawals in days
    are over.

    **A withdrawal that counts degree-days has no end here**, over or not: it is asked before the write, and the write can
    move that end to a later day. A first temperature of a tank counts for the days before it too (they were counted at the
    species' assumed one, and are capped by it from then on), and so do a probe day, a voided sample and a unit's system:
    a course over since November then holds its fish into the next year, and those that shared a tank with them, wherever
    they are by now. They were not locked while the ends of before the write decided, and a harvest of them at the same
    moment neither waited nor was asked about (farm.tests.test_withdrawal_locks, OverAndHeldAgainTests). How long ago it
    ended bounds nothing: a day at 0 °C or below adds nothing (farm/water/degree_days.py), so there is no least a day
    counts for and no sum a course must have reached by any day. `settings`: the `ceiling` and `minimum` of an end without
    a rule and the `off_text` of a course off its product text to read with (Reader), when a change of theirs is the write."""
    if not batch_ids:
        return set()
    batch_ids = set(batch_ids)
    reader = Reader(batch_ids, local_today(), spans, first=LIFE if first is None else first, alone=True, **settings)
    return {hold.batch_id for hold in reader.lots() if hold.withdrawal.batch_id in batch_ids}


def _longest(withdrawals):
    return max(withdrawals, key=lambda each: (each.until is None, each.until or each.start))


@dataclass
class Change:
    """What a write did to the withdrawals of the fish it touched: the harvests and live deliveries it brought inside
    one, or whose withdrawal it made end later than before (`harvested`, HarvestInside: a delivery is asked as a harvest
    is, the owner's decision 13; an acknowledgement covers the end it was given for), and the
    held batches whose withdrawal it made end earlier or ended (`released`). Acknowledged through one box."""
    harvested: list = field(default_factory=list)
    released: list = field(default_factory=list)
    combined: list = field(default_factory=list)
    held_again: list = field(default_factory=list)
    worked_out: list = field(default_factory=list)      # WorkedOut: said, never asked (no warning)

    @property
    def warnings(self):
        return self.harvested + self.released + self.combined + self.held_again

    @property
    def fingerprint(self):
        keys = sorted(warning.key() for warning in self.warnings)
        return hashlib.sha256('|'.join(keys).encode()).hexdigest()[:20] if keys else ''

    def messages(self):
        return [warning.message() for warning in self.warnings]

    @property
    def second_person(self):
        """Why this change cannot be gone past by a tick, or '': a second person must approve (check.needs_second_person,
        flow fault M-27: said with the question, not after the tick)."""
        return check.second_person_text() if check.needs_second_person(self) else ''


def _only_worked_out(prior, now):
    """Whether the withdrawals `prior` of a lot all hold it still (`now`), those with a known end as long as before, and those whose
    end nobody knew for want of a temperature are what has an end now."""
    known = [hold for hold in prior if hold.until is not None]
    return (len(known) < len(prior) and {_cause(hold) for hold in prior} <= {_cause(hold) for hold in now}
            and all(hold.rule is not None for hold in prior if hold.until is None)
            and not (known and _later(_end(known), _end(now))))


def worked_out_said(found):
    """[sentence] of `WorkedOut` rows, one for each batch and end, with the units its fish are in."""
    units = defaultdict(list)
    for each in found:
        units[each.batch.code, each.withdrawal.until, each.withdrawal.estimated].append(each.unit.code)
    return [_('With this temperature the medicine withdrawal of %(batch)s in %(units)s can be worked out: %(end)s.') % {
        'batch': _code(Batch, batch), 'units': ', '.join(sorted(_shown(Tank, codes).values())), 'end': harvest_from(until, about)}
        for (batch, until, about), codes in units.items()]


def change(before, after, exclude_operation=None, combining=False, holding=False, measured=False):
    """The Change between two snapshots, `after` read over `before`'s batches at least (`guarded`). A harvest (a live
    delivery) the write itself records is left out: its own handling check asks about the withdrawal in force on its
    day.

    A harvest that neither is of a batch read before nor lies inside a withdrawal of one is not this write's: the write
    only joined its fish to the fish asked (a move into their unit), and what was true of it before stays true.

    Fish are RELEASED lot by lot (a batch in a unit, rule 1): a lot with fish after the write whose fish were held
    before it and are not held after it, or to an earlier end. "Its fish before the write" are the lot's own and those
    the write itself moved into it: the lot a move the write records took them out of, the lot a move the write voids
    had put them in. So fish taken out of a course's reach by a move dated before it, or put back by a void, are asked
    about where they are now; a move of fish that were never held asks nothing. `measured`: the write is a measurement, and an
    end it makes known is said, not asked (`WorkedOut`)."""
    harvested = [found for key, found in after.inside.items() if found.operation_id != exclude_operation
                 and (not before.scope or found.line.batch_id in before.scope
                      or found.withdrawal.batch_id in before.scope)
                 and (key not in before.inside or _later(found.until, before.inside[key].until))]
    came_from = defaultdict(set)
    for _operation, _pair, source, target, batch_id in after.transfers - before.transfers:
        came_from[(target, batch_id)].add((source, batch_id))
    for _operation, _pair, source, target, batch_id in before.transfers - after.transfers:
        came_from[(source, batch_id)].add((target, batch_id))
    found, worked_out = [], []
    for lot in sorted({*before.held, *came_from}, key=str):
        prior = [hold for each in (lot, *sorted(came_from.get(lot, ()), key=str)) for hold in before.held.get(each, ())]
        if not prior or lot not in after.stocked:
            continue
        if lot not in after.held:
            found.append((lot, _longest(prior), None, True))
        elif _later(_end(prior), _end(after.held[lot])):
            if measured and _only_worked_out(prior, after.held[lot]):
                worked_out.append((lot, max(after.held[lot], key=_rank)))
            else:
                found.append((lot, _longest(prior), _end(after.held[lot]), False))
    batches, units = _lots({lot for lot, *_rest in [*found, *worked_out]})
    released = [Released(batches[batch_id], old, until_after, freed, units[unit_id],
                         after.over.get((unit_id, batch_id), {}).get(_cause(old)) if freed and old.until is None else None)
                for (unit_id, batch_id), old, until_after, freed in found]
    return Change(harvested, released, _combined(before, after, came_from) if combining else [],
                  _held_again(before, after) if holding else [],
                  [WorkedOut(batches[batch_id], units[unit_id], hold) for (unit_id, batch_id), hold in worked_out])


def _held_again(before, after):
    """[HeldAgain]: the lots with fish that no withdrawal held before a change of the ceiling and one holds after it.
    One per lot, with the withdrawal that holds it longest."""
    found = [(lot, max(after.held[lot], key=_rank)) for lot in sorted(after.held, key=str)
             if lot in after.stocked and lot not in before.held]
    batches, units = _lots({lot for lot, _hold in found})
    return [HeldAgain(batches[batch_id], units[unit_id], hold) for (unit_id, batch_id), hold in found]


def _cause(hold):
    """Which withdrawal a Hold is of: its cause (the course, the medicated feeding) and the batch it was worked out
    for."""
    return source_key(hold.source), hold.withdrawal.batch_id


def _brought(hold):
    """Whether these fish came to the farm with this withdrawal (rule 1 F): nothing combined them with it here."""
    return hold.own and hold.treatment is not None and hold.treatment.before_batch_id == hold.batch_id


def _combined(before, after, came_from):
    """[Combined]: the lots with fish after a stock operation that now wait for a withdrawal their fish did not wait
    for before it, and wait LONGER by it. "Their fish before" are the lot's own and those of a lot the operation moved
    fish out of into it. So:
    - fish no withdrawal held (held fish were moved in beside them, they were moved in beside held fish, or they went
      on from a unit that now counts as shared: a move dated in the past);
    - fish that were held already, to an EARLIER end, and are combined with a longer or an unknown hold, in either
      direction (verification V-1: B waited until tomorrow, and after the move for two months, and nothing was said).
    Held fish moved alone, fish combined with a hold that ends no later than their own, and an end that only moved
    (the same withdrawal, other water) are not said. One per lot, with the new withdrawal that holds it longest.

    The fish of a lot after the operation are GROUPS, each asked about on its own, whatever their batch (verification
    of 27e554e, W-1): the lot's own fish (when it had fish before the operation, or when none came into it by a move:
    a stocking, fish that went on from a unit that now counts as shared) and the fish of each lot the operation moved
    fish out of into it. A lot is a batch in a unit, so held fish moved in beside fish of their OWN batch that are not
    held (a split before the course merged back, decision 7's sibling tank moved into its held part) used to hide them
    behind the arriving fish's cause: the same batch is now asked exactly as another batch is (decision 8)."""
    found = []
    for lot in sorted(after.held, key=str):
        if lot not in after.stocked:
            continue
        arrived = sorted(came_from.get(lot, ()), key=str)
        groups = ([lot] if lot in before.stocked or not arrived else []) + arrived
        waiting = []
        for group in groups:
            prior = list(before.held.get(group, ()))
            known = {_cause(hold) for hold in prior}
            new = [hold for hold in after.held[lot] if _cause(hold) not in known and not _brought(hold)]
            if not new:
                continue
            longest = max(new, key=_rank)
            if prior and not _later(longest.until, _end(prior)):
                continue
            waiting.append(longest)
        if waiting:
            found.append((lot, max(waiting, key=_rank)))
    batches, units = _lots({lot for lot, _hold in found})
    return [Combined(batches[batch_id], units[unit_id], hold) for (unit_id, batch_id), hold in found]


class WithdrawalChanged(ValidationError):
    """The guard's refusal (on the field `withdrawal_ack`), with the Change it found for the dialog to show."""

    def __init__(self, found, errors):
        super().__init__(errors)
        self.change = found

    def __reduce__(self):
        # Pickled (the parallel test runner, a worker) as what it was made of: ValidationError's own args are not its
        # constructor's.
        return type(self), (self.change, self.message_dict)


FIELD = 'withdrawal_ack'


def guarded(user, batch_ids, today, write, *, seen=None, record_of=None, exclude_operation=None, combining=False,
            back=None, holding=False, measured=False):
    """THE one function every write that can create, grow, shorten or end a medicine withdrawal goes through (a
    treatment, its last day and its void, a medicated feeding and its void, a medicine's withdrawal rows, a water
    sample and its void, a stock operation and its void, a feed's type, a species' assumed temperature, a sampling
    point's active flag, kind and owner); the data layer refuses those writes anywhere else (farm/withdrawal_gate.py).

    Inside the caller's transaction, after its locks, it works out the withdrawals of `batch_ids` (the fish the write can
    touch, on the farm's `today`) before the write, makes the write ONCE in a savepoint and works them out again from
    what it left. When the write brings a recorded harvest or live delivery inside a withdrawal (or makes one it is
    inside end later), or
    makes the withdrawal of fish held today end earlier, the person must have gone on past exactly this impact: `seen`
    is the fingerprint the write's own form carried (its box `withdrawal_ack`). Otherwise the savepoint is rolled back
    and the write refused (WithdrawalChanged, which carries what was found for the dialog). A `seen` that is not this
    impact's fingerprint (the impact changed since it was shown) is refused the same way. Going on stores a
    WithdrawalAcknowledgement per warning, naming the record `record_of(result)` (default: the result), and a critical
    log entry on it with what was acknowledged; the second-person hook is asked as for every withdrawal warning.
    `exclude_operation(result)`: a harvest the write itself records (its own handling check asks). `combining`: the
    write is a stock operation, which also asks when it combines held fish with fish that are not held, in either
    direction (`Combined`; the owner's decision 8: it is said at the move, and the move is allowed). `back`: the first
    day the write can change a withdrawal from, when it is not a dated record the correction window bounds (reference
    data: `guarded_units`, `guarded_ceiling`); both snapshots read from it. `holding`: the write is a change of the
    ceiling, which also asks when it holds fish again (`HeldAgain`). `measured`: the write is a water sample; the withdrawals it only makes
    known (`WorkedOut`) are logged as an ordinary line of its record and stand on it (`withdrawals_worked_out`) for the page to say.
    Returns what `write()` returned."""
    batch_ids = set(batch_ids)
    seen = seen or ''
    before = snapshot(batch_ids, today, back=back)
    with gate.opened('withdrawal guard'), transaction.atomic():
        result = write()
        excluded = exclude_operation(result) if exclude_operation else None
        # Read again over everything read before (a write that parts fish, a move voided, must not lose them from
        # the comparison) and whatever the write joined to it.
        found = change(before, snapshot(batch_ids | before.scope, today, before.since), excluded,
                       combining=combining, holding=holding, measured=measured)
        if found.warnings or seen:
            if seen != found.fingerprint and not found.warnings:
                raise WithdrawalChanged(found, {FIELD: _('The warnings changed since the form was shown: read them '
                                                         'again, and tick the box to go on.')})
            check.require_acknowledged(found, seen, field=FIELD, user=user,
                                       refused=lambda errors: WithdrawalChanged(found, errors))
        if found.warnings:
            acknowledge(user, record_of(result) if record_of else result, found)
        if found.worked_out:
            record = record_of(result) if record_of else result
            record.withdrawals_worked_out = worked_out_said(found.worked_out)
            audit.record(user, AuditLog.Action.UPDATE, record, {
                gettext_noop('Withdrawal worked out'): [None, audit.sealed(lambda: ' '.join(worked_out_said(found.worked_out)))]})
    return result


def acknowledge(user, record, found, why=''):
    """One WithdrawalAcknowledgement per warning gone past, naming the record, the batch, the withdrawal and the
    harvest, with what was shown; and a critical log entry on the record with the warnings, in English. The entry's
    words are stored with the records they name and said to each reader at read time (core.audit.sealed: X's member's
    words named X's course and tank to everyone the entry was shown to, REVIEW-1 of core-fixes-6a M2); a row keeps the
    words anybody may read (core.audit.said_by_nobody), its withdrawal's source by its key. `why`: what the person said of
    it, when it was asked after the fact (services.acknowledge_inside)."""
    with audit.source_language():
        record_type = audit.english(audit.entity_type_of(type(record)))
        label = audit.bounded(audit.english(record))
    messages = audit.sealed(lambda: ' '.join(found.messages()))
    acknowledged = [*found.harvested, *found.released, *found.held_again]
    reasons = audit.said_by_nobody(lambda: [str(warning.reason) for warning in [*acknowledged, *found.combined]])
    WithdrawalAcknowledgement.objects.bulk_create([
        WithdrawalAcknowledgement(
            created_by=user, record_type=record_type, record_id=str(record.pk), record_label=label,
            warning=warning.warning, batch=warning.batch,
            harvest_id=warning.harvest,                 # the harvest or live delivery inside; None for the others
            source=source_key(warning.withdrawal.source), until=warning.until, approximate=warning.approximate,
            reason=reason)
        for warning, reason in zip(acknowledged, reasons)])
    # Fish a stock operation combined with held fish: the operation's own handling acknowledgement, one per lot.
    HandlingAcknowledgement.objects.bulk_create([
        HandlingAcknowledgement(
            operation=record, warning=AcknowledgedWarning.WITHDRAWAL, batch=warning.batch,
            withdrawal_until=warning.until, withdrawal_approximate=warning.approximate,
            withdrawal_reason=reason, withdrawal_source=source_key(warning.withdrawal.source))
        for warning, reason in zip(found.combined, reasons[len(acknowledged):])])
    audit.record(user, AuditLog.Action.UPDATE, record, {'Withdrawal warnings acknowledged': [None, messages],
                                                        **({'Reason': [None, why]} if why else {})},
                 label=label, severity=AuditLog.Severity.CRITICAL)
    if found.harvested:                                 # gone past, not dealt with: it stands until somebody has (farm/health/cases.py)
        from . import cases
        cases.open_found(found.harvested, user)


def _rows(medicine):
    """A medicine's withdrawal rows, the one for every species first (its `withdrawals`: prefetch them for a list)."""
    return sorted(medicine.withdrawals.all(), key=lambda row: (row.species_id is not None,
                                                                row.species.shown_name if row.species_id else ''))


def rule_lines(medicine):
    """[(who it is for, Rule)] of a medicine's withdrawal rows as the Medicines page says them: "Every species"
    when that is the only row, else "Other species" for the one for every species, and the species' names."""
    rows = _rows(medicine)
    others = len(rows) > 1 and rows[0].species_id is None
    return [(row.species.shown_name if row.species_id else (_('Other species') if others else _('Every species')),
             Rule.of(row)) for row in rows]


def rules_text(medicine):
    """A medicine's withdrawal as one line: "150 degree-days" when it is the same for every species, else
    "Atlantic salmon: 150 degree-days; Other species: 7 days"; "Not recorded" without a row."""
    rows = _rows(medicine)
    if not rows:
        return _('Not recorded')
    if len(rows) == 1 and rows[0].species_id is None:
        return Rule.of(rows[0]).text()
    return '; '.join(f'{who}: {rule.text()}' for who, rule in rule_lines(medicine))


def prescribed_text(treatment):
    """The withdrawal a course's prescription gives, for its record in the Treatments list: withdrawal 500 degree-days, 20 days;
    '' when it is not said."""
    said = [say(value) for value, say in ((treatment.withdrawal_degree_days, degree_days_text), (treatment.withdrawal_days, _days))
            if value is not None]
    return _('withdrawal %(withdrawal)s') % {'withdrawal': ', '.join(said)} if said else ''


# What a person is told in place of the words of a course or a medicated feeding they may not read (`withheld`).
WITHHELD = gettext_lazy('What holds them is in confidential work that is not shared with you.')
# What an activity-log entry written before core-fixes-6a-2 says, to a reader who may not read every record its warnings
# named, in place of them (farm 0066 seals such entries; marked here for the catalogs, the migration keeps the literal).
SEALED_WARNINGS = gettext_noop('These warnings name confidential work that is not shared with you.')


def withheld(withdrawals):
    """THE rule of a withdrawal's words for whoever is looking (12c-G2; 11-G4): {(model, id)} of the sources of
    `withdrawals` (Withdrawals or Holds: a treatment, a medicated feeding) the person may not read, one statement a
    model (core.sealing.hidden_among). A withdrawal is worked out as the system and holds the fish for everyone, its
    batch and its end said to everyone; what holds them (the medicine, the method, the course's days, the feed) is said
    only to whoever may read its source. Empty for the system and for a person from whom nothing is hidden, with no
    statement. What is asked is kept for the request (`sealing.memo`): a page that warms it with all its withdrawals
    (the provider, the Treatments page) pays one statement however many it then says one by one."""
    if sealing.who() is None or not any(sealing.reach().hidden.values()):
        return frozenset()
    asked = defaultdict(set)
    for each in withdrawals:
        source = each.source
        if source is not None and source.pk is not None and sealing.seal_of(type(source)) is not None:
            asked[type(source)].add(source.pk)
    hidden = set()
    for model, ids in asked.items():
        known = sealing.memo(('withdrawal sources hidden', model._meta.label), dict)     # {id: hidden}, this request
        missing = ids - known.keys()
        if missing:
            found = sealing.hidden_among(model, missing)
            known.update({pk: pk in found for pk in missing})
        hidden |= {(model, pk) for pk in ids if known[pk]}
    return frozenset(hidden)


def describe(withdrawal, hidden=None):
    """Why a withdrawal holds the fish and until when, in the active language: THE words of a withdrawal, on every page,
    dialog, warning and stored acknowledgement that says them (the registry's blocks are the provider's, the guard's
    warnings and the Treatments page call it; experiments/tests/test_withdrawal_words_sealed.py holds them to it). Of a
    Hold (the fish of a batch in a unit), first how these fish came to be held when they were not exposed themselves
    ("These fish shared T-03 with B-2026-001 (treated in T-01)."), or where they were treated when that is not the unit
    they are in now, a unit or batch the person may not see unnamed (`_shown`). Of a source the person may not read
    (`withheld`), `WITHHELD` in place of its words. `hidden`: `withheld` of a page's withdrawals, asked once for all (the
    provider); None: asked of this one. Words being stored (core.audit.sealed) name the source, whoever is looking."""
    source = withdrawal.source
    if source is not None and source.pk is not None:
        sealing.name(type(source), [source.pk])
    if hidden is None:
        hidden = withheld([withdrawal])
    if isinstance(withdrawal, Hold):
        return ' '.join(part for part in (_held_how(withdrawal, hidden), describe(withdrawal.withdrawal, hidden))
                        if part)
    if _is_withheld(withdrawal, hidden):
        return str(WITHHELD)
    if withdrawal.feeding is not None:
        record = withdrawal.feeding
        return _unknown(_('Medicated feed %(feed)s was fed in %(unit)s on %(date)s and no in-feed treatment covers that '
                          'day: the withdrawal end is unknown. Record the treatment under Health › Treatments.') % {
            'feed': record.feed, 'unit': _shown(Tank, [record.unit.code])[record.unit.code],
            'date': shown_date(record.date)}, withdrawal)
    treatment = withdrawal.treatment
    params = {'medicine': treatment.medicine, 'method': lower(treatment.get_method_display()),
              'start': shown_date(treatment.start_date), 'end': shown_date(treatment.end_date)}
    before = treatment.before_batch_id is not None
    if before:
        params['came'] = shown_date(withdrawal.came) if withdrawal.came else '–'
    if before and treatment.medicine_id is None:
        return _unknown(_('It is not known whether these fish were given medicine before they were taken in on %(came)s: the '
                          'withdrawal end is unknown. Ask who delivered them, and answer it in the batch’s details '
                          '(Production units).') % params, withdrawal)
    if withdrawal.rule is None:
        text = ((_('%(medicine)s, given before these fish were taken in on %(came)s, last on %(end)s.') if before
                 else _('%(medicine)s, %(method)s from %(start)s to %(end)s.')) % params + ' '
                + _('No withdrawal is recorded for %(species)s of %(medicine)s: add it in Reference data › '
                    'Medicines.') % {'species': withdrawal.species.shown_name, 'medicine': treatment.medicine})
        return _unknown(text, withdrawal)
    text = (_('%(medicine)s, given before these fish were taken in on %(came)s, last on %(end)s: withdrawal '
              '%(rule)s.') if before
            else _('%(medicine)s, %(method)s from %(start)s to %(end)s: withdrawal %(rule)s.')) % {
        **params, 'rule': withdrawal.rule.text()}
    text = ' '.join([text, *withdrawal.rule.said()])
    if before and withdrawal.rule.degree_days is not None:
        text += ' ' + _('Its degree-days count from the day after that: the water before is not known here.')
    if withdrawal.floor is not None:
        text += ' ' + floor_sentence(withdrawal)
    elif withdrawal.until is None:
        text += ' ' + _('The end cannot be worked out: record the water temperature.')
        # The other record that gives it an end (rule 5); with past days uncounted, the sentence about them says it.
        if withdrawal.assumed_temperature is None and not withdrawal.days_without_temperature:
            text += ' ' + _('Or set the assumed water temperature of %(species)s in Reference data › Species: the '
                            'days without a measured temperature then count.') % {
                'species': withdrawal.species.shown_name}
    elif withdrawal.projected_at_assumed:
        text += ' ' + projected_sentence(withdrawal.assumed_temperature)
    elif withdrawal.estimated:
        text += ' ' + _('Projected at the mean water temperature of the last days measured.')
    if withdrawal.catching_up and withdrawal.until is not None:
        text += ' ' + _('Not before tomorrow: the closing of the probe days is catching up after a stop, and the fish '
                        'are held until it has closed every day.')
    elif withdrawal.unclosed and withdrawal.until is not None:
        text += ' ' + ngettext(
            'Not before tomorrow: %(count)d sensor day is not closed yet, and the fish are held until it is.',
            'Not before tomorrow: %(count)d sensor days are not closed yet, and the fish are held until they are.',
            withdrawal.unclosed) % {'count': withdrawal.unclosed}
    counted = accrual_text(withdrawal.accrual)
    return f'{text} {counted}' if counted else text


def _unknown(text, withdrawal):
    """The words of an unknown end (`text`: why it is unknown and what to enter) with what holds the fish past the days
    of rule 8, when something does: the minimum in degree-days (its day, about, and how its days were counted; or that it
    cannot be counted, and what to enter), or a floor."""
    parts, least = [text], withdrawal.least
    if withdrawal.floor is not None:
        parts.append(floor_sentence(withdrawal))
    elif least is not None and (withdrawal.gives_up is None
                                or withdrawal.gives_up > withdrawal.last_treated + (withdrawal.ceiling + 1) * DAY):
        params = {'days': _days(withdrawal.ceiling), 'degrees': degree_days_text(withdrawal.minimum),
                  'species': withdrawal.species.shown_name}
        if withdrawal.gives_up is None:
            parts.append(_('Until it is entered the fish are held for %(days)s and for at least %(degrees)s, and those cannot '
                           'be counted: record the water temperature, or set the assumed water temperature of '
                           '%(species)s in Reference data › Species.') % params)
        else:
            parts.append(_('Until it is entered the fish are held for %(days)s and for at least %(degrees)s, which they reach '
                           'about %(date)s.') % {**params, 'date': shown_date(withdrawal.gives_up)})
        parts.append(accrual_text(least))
    return ' '.join(part for part in parts if part)


def floor_sentence(withdrawal):
    """What a withdrawal held by a floor says: to which day, what the days themselves give, why and when the floor was
    set (its origin, in the reader's language: the stored reason is the log's) and how it goes."""
    floor = withdrawal.floor
    params = {'worked': shown_date(withdrawal.worked_out) if withdrawal.worked_out else '', 'why': floor.get_origin_display(),
              'when': shown_date(floor.created_at.astimezone(company_zone()).date())}
    if withdrawal.worked_out is None:                   # an end without a rule (rule 8) held past the day it gives up
        return _('A floor (%(why)s, %(when)s) holds the fish longer. Whoever may edit treatments can lift it on Treatments, '
                 'where the withdrawal question is asked first.') % params
    if floor.not_before is None:
        return _('Held without an end by a floor (%(why)s, %(when)s), although the days counted give %(worked)s: '
                 'the end it had was unknown and is kept. Whoever may edit treatments can lift the floor on Treatments, '
                 'where the withdrawal question is asked first.') % params
    return _('Held to %(floor)s by a floor (%(why)s, %(when)s), although the days counted give %(worked)s: the end it '
             'had is kept. The floor ends by itself on that day. Whoever may edit treatments can lift it before on '
             'Treatments, where the withdrawal question is asked first.') % {
        **params, 'floor': shown_date(floor.not_before)}


def _shown(model, codes):
    """{code: what to print}: a unit's or a batch's code when whoever is looking may see it, else "a restricted unit"
    or "a restricted batch" (core.sealing: a hold caused through a sealed tank names neither the tank nor its fish). A
    batch no row has is the one being stocked: the question about it is said after its save was taken back."""
    codes = [code for code in codes if code]
    sealing.name(model, codes, field='code')                    # words being stored name what they say
    if sealing.who() is None:                                   # the system: every code is said
        return {code: code for code in codes}
    seen = sealing.memo(('codes seen', model._meta.label),          # once a request, however many holds are said
                        lambda: set(model.all_objects.values_list('code', flat=True)))
    other = _('a restricted unit') if model is Tank else _('a restricted batch')
    said = {code: code if code in seen else other for code in codes}
    if model is Batch and any(code not in seen for code in codes):
        stored = stock_read.stored_codes(codes)
        said.update({code: _('the new batch') for code in codes if code not in stored and code not in seen})
    return said


def _code(model, code):
    """One unit's or batch's code as `_shown` says it to whoever is looking ('' stays '')."""
    return _shown(model, [code]).get(code, code)


def hidden_rows(model, ids):
    """The ids among `ids` of the rows of `model` hidden from whoever is looking (core.sealing.hidden_among), asked once
    a request per row: a message about another record asks it before it names the record's day, unit or fish (core-fixes-6
    A1's rule). Empty for the system and for a person from whom nothing is hidden, with no statement."""
    ids = {pk for pk in ids if pk is not None}
    if not ids or sealing.who() is None or not any(sealing.reach().hidden.values()):
        return set()
    known = sealing.memo(('withdrawal rows hidden', model._meta.label), dict)          # {id: hidden}, this request
    missing = ids - known.keys()
    if missing:
        found = sealing.hidden_among(model, missing)
        known.update({pk: pk in found for pk in missing})
    return {pk for pk in ids if known[pk]}


@sealing.reads_as_system('the withdrawal guard: the lots its warnings are about, as stored')
def _lots(lots):
    """({batch id: Batch}, {unit id: Tank}) of the lots ((unit id, batch id)) a guard's warnings are about, read as stored:
    a lot is worked out as the system, so it may lie in a tank hidden today from the person writing, and a lookup through
    the sealed managers as them raised KeyError, a 500 (REVIEW-1 of core-fixes-6a, M3). What is said of them is `_shown`'s."""
    return (Batch.all_objects.in_bulk({batch_id for _unit, batch_id in lots}),
            Tank.all_objects.in_bulk({unit_id for unit_id, _batch in lots}))


def _is_withheld(withdrawal, hidden=None):
    """Whether the source of `withdrawal` (a Withdrawal or a Hold) is one the person may not read (`withheld`; `hidden`:
    its answer for a page's withdrawals, when the caller has it)."""
    source = withdrawal.source
    if source is None:
        return False
    return (type(source), source.pk) in (withheld([withdrawal]) if hidden is None else hidden)


def _held_how(hold, hidden=None):
    """How the fish of a Hold came to be held, when it is not said by the withdrawal itself: '' for the exposed fish
    in a unit they were exposed in. A unit or a batch the person may not see is not named (`_shown`). Of a source the
    person may not read (`withheld`), neither the units it was given in nor the unit the fish shared with held fish:
    where a course nobody outside its work may read was given is the course's (REVIEW-1 of core-fixes-6a, L5: fish moved
    out of a closed cell were told the cell's tank beside the withheld words); the batch they shared it with is said as
    any batch is."""
    if _is_withheld(hold, hidden):
        if not hold.shared:
            return ''
        batches_shown = _shown(Batch, [hold.via_batch, hold.of_batch])
        params = {'batch': batches_shown.get(hold.via_batch, hold.via_batch),
                  'source': batches_shown.get(hold.of_batch, hold.of_batch)}
        if hold.chain and hold.via_batch != hold.of_batch:
            return _('These fish shared a unit with %(batch)s, which waits with %(source)s.') % params
        return _('These fish shared a unit with %(batch)s.') % params
    units_shown = _shown(Tank, [*hold.treated_in, hold.via_unit])
    batches_shown = _shown(Batch, [hold.via_batch, hold.of_batch])
    units = ', '.join(dict.fromkeys(units_shown[code] for code in hold.treated_in))
    if not hold.shared:
        if hold.unit_id in hold.exposed_in or not units:
            return ''
        if hold.feeding is not None:
            return _('These fish were given the medicated feed in %(units)s.') % {'units': units}
        return _('These fish were treated in %(units)s.') % {'units': units}
    if hold.feeding is not None:
        how = _('given medicated feed in %(units)s') % {'units': units}
    else:
        how = _('treated in %(units)s') % {'units': units}
    if hold.chain and hold.via_batch != hold.of_batch:
        # The batch they shared the unit with was never treated: it waits with the treated batch, the source.
        return _('These fish shared %(unit)s with %(batch)s, which waits with %(source)s (%(how)s).') % {
            'unit': units_shown.get(hold.via_unit, hold.via_unit), 'batch': batches_shown.get(hold.via_batch, hold.via_batch),
            'source': batches_shown.get(hold.of_batch, hold.of_batch), 'how': how}
    return _('These fish shared %(unit)s with %(batch)s (%(how)s).') % {
        'unit': units_shown.get(hold.via_unit, hold.via_unit), 'batch': batches_shown.get(hold.via_batch, hold.via_batch),
        'how': how}


def provider(units, day):
    """The health module's answer to farm.handling.withdrawal.blocks_of: {unit id: [block]}, a block per line of the
    unit's withdrawal on `day` (None: the unit's own today; `of_units`): the batch held there, the end, and why, which
    says by name when the fish are held because they shared a unit; the units without one are left out."""
    withdrawals = of_units(units, day)
    batches = Batch.all_objects.select_related('species').in_bulk(
        {withdrawal.batch_id for held in withdrawals.values() for withdrawal in held})
    hidden = withheld([withdrawal for held in withdrawals.values() for withdrawal in held])     # once for the page
    # `say`: the same words for whoever is looking when they are said again (a warning stored: core.audit.sealed)
    return {unit_id: [WithdrawalBlock(batches[withdrawal.batch_id], withdrawal.until, withdrawal.estimated,
                                      describe(withdrawal, hidden), withdrawal.source,
                                      say=partial(describe, withdrawal)) for withdrawal in held]
            for unit_id, held in withdrawals.items()}


def ends_now():
    """{(treatment id, batch id): Withdrawal} of every withdrawal from a course that holds fish in a unit today (each
    unit on its site's today), the exposed batch's own: what a write nobody can be asked about, and a landing, compare
    before and after (`earlier`)."""
    units = list(Tank.objects.select_related('production_department__site'))
    stock = stock_read.stock_of(units)                   # one fold for every unit (HLT-11)
    stocked = [unit for unit in units if unit.pk in stock]
    found = {}
    for holds in of_units(stocked).values():
        for hold in holds:
            held = hold.withdrawal if isinstance(hold, Hold) else hold
            if held.treatment is not None:
                found[(held.treatment.pk, held.batch_id)] = held
    return found


def end_of(treatment, batch_id):
    """The withdrawal of one batch from one course as it stands now, whether or not it still holds fish (None: the
    course did not reach the batch): read on the earliest today of the course's units."""
    units = list(treatment.units.select_related('production_department__site'))
    reader = Reader({batch_id}, earliest_today(units), also=[treatment])
    return reader.of_treatment(treatment, batch_id) if batch_id in reader.treated(treatment) else None


@dataclass(frozen=True)
class Moved:
    """A withdrawal whose end is earlier than it was, or that is gone: the course, the batch, the end it had (`was`;
    None: unknown) and the withdrawal as it stands now (`now`; None: the course no longer reaches the batch)."""
    treatment: Treatment
    batch_id: object
    was: object
    now: Withdrawal = None
    why: str = ''                        # what moved it (the floor keeps it as its reason)


@dataclass(frozen=True)
class KeptAccrual:
    """What a kept judgement holds of an accrual: what `past_moved` reads of the withdrawal it stood for."""
    values: dict
    projected_at: object


@dataclass(frozen=True)
class Kept:
    """A withdrawal as a judgement kept it (farm.ClosingBaseline): what `earlier` and farm.health.services.past_moved
    read of the one it stood for, and nothing else, so a reader that needs more fails loudly here."""
    settled: object
    accrual: object


def kept_accrual(accrual):
    """An accrual as JSON for a kept judgement: each day by its ordinal, every number as its exact text."""
    if accrual is None:
        return None
    return {'values': {str(day.toordinal()): str(value) for day, value in accrual.values.items()},
            'projected_at': None if accrual.projected_at is None else str(accrual.projected_at)}


def from_kept(settled, accrual):
    """The Kept withdrawal of a kept judgement (`kept_accrual`'s JSON), exactly as it was."""
    if accrual is None:
        return Kept(settled, None)
    projected = accrual['projected_at']
    values = {date.fromordinal(int(day)): Decimal(value) for day, value in accrual['values'].items()}
    return Kept(settled, KeptAccrual(values, None if projected is None else Decimal(projected)))


def settled_ends(ends):
    """{(treatment id, batch id): the end without a wait for a closing (`Withdrawal.settled`; None: unknown)} of
    `ends_now`'s answer: what `earlier` compares, and what a landing keeps in a file."""
    return {key: held.settled for key, held in ends.items()}


def earlier(before, after=None):
    """[Moved] of the withdrawals of `before` (`settled_ends` as it was) whose end is EARLIER now, or that hold nobody
    and have no end to compare any more: by `settled`, so a probe day closing on the end that was shown is not a move.
    `after`: `ends_now` as it is now (read here when not given); a withdrawal that holds nobody any more is read by
    itself (`end_of`). A course voided since is not listed: its void went through the guard."""
    after = ends_now() if after is None else after
    treatments = Treatment.objects.in_bulk({treatment_id for treatment_id, _batch in before})
    found = []
    for (treatment_id, batch_id), was in sorted(before.items(), key=str):
        treatment = treatments.get(treatment_id)
        if treatment is None:
            continue
        now = after.get((treatment_id, batch_id)) or end_of(treatment, batch_id)
        if now is None or _later(was, now.settled):
            found.append(Moved(treatment, batch_id, was, now))
    return found


def floors():
    """The live floors, oldest first, with their course, its medicine and their batch."""
    return list(WithdrawalFloor.objects.filter(lifted_at__isnull=True)
                .select_related('treatment__medicine', 'batch').order_by('pk'))


def holding_floors():
    """The `floors` that still hold somebody: their own day has not come on the clock of the course's units."""
    found = floors()
    prefetch_related_objects(found, 'treatment__units__production_department__site')
    return [floor for floor in found if floor.holds_on(earliest_today(floor.treatment.units.all()))]


def floors_said(treatments):
    """{treatment id: [(WithdrawalFloor, sentence)]} for the Treatments list: every floor its withdrawals ever had, the oldest
    first, the lifted and the passed ones too (a floor is evidence of why an end did not move earlier; the cross check's XCK-7):
    the day, when and why it was set, what moved the end (as stored), and who lifted it, when and why. Those the person may read
    (sealed with the course and the batch), in one query."""
    found = defaultdict(list)
    for floor in WithdrawalFloor.objects.filter(treatment_id__in=[treatment.pk for treatment in treatments]).select_related(
            'batch', 'lifted_by').order_by('pk'):
        params = {'batch': floor.batch.code, 'why': floor.get_origin_display(), 'reason': floor.reason,
                  'when': shown_date(floor.created_at.astimezone(company_zone()).date())}
        text = (_('%(batch)s: no end until it is lifted, a floor set on %(when)s (%(why)s): %(reason)s') % params
                if floor.not_before is None else
                _('%(batch)s: not before %(date)s, a floor set on %(when)s (%(why)s): %(reason)s') % {
                    **params, 'date': shown_date(floor.not_before)})
        if floor.lifted_at is not None:
            text += ' ' + _('Lifted on %(when)s by %(name)s: %(reason)s') % {
                'when': shown_date(floor.lifted_at.astimezone(company_zone()).date()),
                'name': floor.lifted_by.get_username(), 'reason': floor.lift_reason}
        found[floor.treatment_id].append((floor, text))
    return found


def unresolved(today=None, ever=False):
    """[(Batch, Withdrawal)]: the unresolved old courses (rule 8) of the fish there now, or with `ever` of every fish there was
    (a list that only grows, of fish nobody can harvest any more: check_withdrawal's): every live course with a medicine, and every
    medicated feeding no in-feed course covers, whose withdrawal for a batch it reached has no rule to end by and has
    given up by `today` (default the company's). They hold nobody any more; the Treatments page and check_withdrawal
    list them with what gives each an end (`unresolved_text`). A degree-day withdrawal is never one of them: it holds
    until it can be counted (decision 11)."""
    today = today or local_today()
    # A last day before this has given up: last + days + 1 <= today; unless a floor holds it on.
    there = None if ever else {row['batch_id'] for row in stock_read.fish_now('batch_id')}
    return [(batch, held) for batch, held in without_a_rule(today, today - unknown_withdrawal_days() * DAY, there=there)
            if held.gives_up is not None and held.gives_up <= today]


def without_a_rule(today, before=None, rows_too=None, there=None):
    """[(Batch, Withdrawal)]: every live course with a medicine that has no withdrawal row for the species of a batch
    it reached, every batch of which it is not known whether it was given medicine before it came, and every medicated
    feeding no in-feed course covers, with the batch (left out, when the person looking may not see it): the withdrawals whose end is
    unknown for want of a rule, which the ceiling of rule 8 bounds. `before`: only those whose last day is before it
    (None: of any age). A course whose prescription says its withdrawal has a rule. `rows_too(treatment, row)`: with the
    courses that have a rule (the row; None: the prescription's alone) which it says yes of (`moved_by_a_setting`). Only the
    batches of a species without such a row of the medicine are read, and with `there` only those batches."""
    spans = stock_read.Spans()
    unit_ids, first = (None, None) if there is None else _where(spans, dict.fromkeys(there, today))
    old = {} if before is None else {'end_date__lt': before}
    rows = defaultdict(list)
    for row in MedicineWithdrawal.objects.all():
        rows[row.medicine_id].append(row)
    # a course whose medicine has a row for every species, or whose prescription says its withdrawal, is none of these,
    # unless `rows_too` asks for one it can have
    ruled = [medicine_id for medicine_id, its in rows.items() if any(row.species_id is None for row in its)]
    asked = Treatment.objects.filter(HOLDS, **old)
    if there is not None:
        asked = asked.filter(_could_have_reached(there, unit_ids, first))
    if rows_too is None:
        asked = asked.exclude(medicine__in=ruled).filter(**{f'{name}__isnull': True for name in PRESCRIBED_WITHDRAWAL})
    treatments = [each for each in asked.select_related('medicine', 'before_batch').prefetch_related(*courses.PLACES)
                  .order_by('start_date', 'pk')
                  if rows_too is None or each.medicine_id is None or not (each.prescribed_withdrawal or each.medicine_id in ruled)
                  or any(rows_too(each, row) for row in [*rows[each.medicine_id], None])]
    treatments = _as_stored(treatments)
    reached = met_by(spans, treatments)
    batches = Batch.all_objects.select_related('species').in_bulk({pk for ids in reached.values() for pk in ids})

    def asked_for(treatment, batch_id):
        if batch_id not in batches:         # not the person's to read: fish a confidential trial left in a tank
            return False
        row = row_for(rows[treatment.medicine_id], batches[batch_id].species_id)
        if row is None and not treatment.prescribed_withdrawal:
            return True
        return rows_too is not None and rows_too(treatment, row)

    wanted = {each.pk: {pk for pk in reached[each.pk] if (there is None or pk in there) and asked_for(each, pk)} for each in treatments}
    listed = [each for each in treatments if wanted[each.pk]]
    old = {} if before is None else {'date__lt': before}
    medicated = FeedingRecord.objects.filter(feed__feed_type=FeedType.MEDICATED, **old)
    if there is not None:
        medicated = medicated.filter(unit__in=unit_ids, date__gte=first) if unit_ids else medicated.none()
    records = list(medicated.select_related('feed', 'unit'))
    if records:
        in_feed = _as_stored(list(Treatment.objects.filter(medicine__isnull=False, method=TreatmentMethod.IN_FEED)
                                  .prefetch_related(*courses.PLACES)))
        records = [record for record in records if not any(covers(treatment, record) for treatment in in_feed)]
    parts = feeding_read.split_of(records) if records else {}
    if there is not None:
        parts = {pk: {batch_id: part for batch_id, part in its.items() if batch_id in there} for pk, its in parts.items()}
    found, batch_ids = [], {pk for each in listed for pk in wanted[each.pk]} | {pk for each in parts.values() for pk in each}
    if not batch_ids:
        return found
    reader = Reader(batch_ids, today, spans, also=listed)
    for treatment in listed:
        for batch_id in sorted(wanted[treatment.pk] & reader.treated(treatment), key=str):
            found.append((batches[batch_id], reader.of_treatment(treatment, batch_id)))
    for record in sorted(records, key=lambda each: (each.date, each.pk)):
        for batch_id in sorted(parts.get(record.pk, ()), key=str):
            found.append((reader.batches[batch_id], reader.of_feeding(record, batch_id)))
    hidden = hidden_rows(Batch, {batch.pk for batch, _held in found})
    return [(batch, held) for batch, held in found if batch.pk not in hidden]


def unresolved_text(batch, held):
    """An unresolved old course as the Treatments page and check_withdrawal say it: the batch, the course and why its
    end is unknown, which says what to enter (`describe`)."""
    return f'{batch.code}: {describe(held)}'


def moved_by_a_setting(today):
    """[Withdrawal], of any age, over or not, whose end the platform owner's settings can move (core.models
    PlatformSettings): those without a rule (rule 8: its days, its minimum in degree-days), those whose row the vet has set,
    or whose prescription alone says one (the minimum), those given otherwise than the product text says (its factor), and
    those in degree-days that count a day nobody measured, or one to come (the days that cap an
    assumed temperature). One whose degree-days were reached on measured days alone ends where it ended whatever
    the settings: a closed probe day keeps the hours and the hold it was closed with, and nothing of it was capped."""
    def settled(held):
        counted = held.accrual
        return held.rule is not None and not held.rule.of_the_vet and not held.rule.off and (counted is None or (
            counted.reached is not None and not (counted.missing or counted.projected or counted.partly)))

    def can_move(treatment, row):
        if row is None:
            return treatment.prescribed_withdrawal             # the vet's own, at least the minimum
        return (in_degree_days(row) or bool(treatment.withdrawal_degree_days)
                or bool(product_text.compare(row, treatment).off))
    return [held for _batch, held in without_a_rule(today, rows_too=can_move) if not settled(held)]


def guarded_ceiling(user, write, seen=None):
    """A change of the platform owner's settings a withdrawal is worked out from: a change of a rule, through the
    guard. It asks when it frees fish held today (an unknown end made shorter); and when it holds fish again that had been
    let go, or brings the harvests recorded since inside the withdrawal (made longer; an assumed temperature capped
    colder; verification V-7), each stored and logged as critical.

    The fish asked of, and locked first as every write locks them, are every batch that a withdrawal the settings can move
    (`moved_by_a_setting`) ever held a lot of, in its tank or by sharing one: the new values are not known before the
    write, and the longest minimum is in degree-days, so no end bounds them (`held_with`, the same reading). Until
    1.1.2027 the degree-days' rules asked only of the withdrawals in force today, and locked only their own batches: a
    course that was over was held again with nobody asked. Both snapshots are read from the oldest day, not from the
    correction window's (a setting is not a dated record)."""
    from core.models import (MINIMUM_WITHDRAWAL_DEGREE_DAYS, OFF_TEXT_WITHDRAWAL_DEGREE_DAYS, OFF_TEXT_WITHDRAWAL_FACTOR,
                             UNKNOWN_WITHDRAWAL_DAYS)
    from farm.stock.services import locked
    today = local_today()
    with transaction.atomic():
        with sealing.system('the medicine withdrawal'):        # a guard weighs every course, whoever asks
            moved = moved_by_a_setting(today)
        if not moved:
            return guarded(user, set(), today, write, seen=seen)
        back = min(held.start for held in moved)
        batch_ids = held_with({held.batch_id for held in moved}, back, ceiling=UNKNOWN_WITHDRAWAL_DAYS[1],
                              minimum=MINIMUM_WITHDRAWAL_DEGREE_DAYS[1],
                              off_text=(Decimal(OFF_TEXT_WITHDRAWAL_FACTOR[1]), OFF_TEXT_WITHDRAWAL_DEGREE_DAYS[1]))
        locked(Batch, batch_ids)
        return guarded(user, batch_ids, today, write, seen=seen, back=back, holding=True)


def guarded_units(user, unit_ids, first, write, seen=None, record_of=None, also=()):
    """A write about reference data the withdrawals of the fish in `unit_ids` (from the day `first` on; None: every fish they ever held) are worked out
    from (a feed's type, a species' assumed temperature, a sampling point): those fish are locked as a stock operation
    locks them, and the write goes through the guard. Such a record is not dated: the guard reads from the day it
    reaches those fish (`first`; None: the day the first of them came into a unit), however long ago, so that every
    recorded harvest the write puts inside a withdrawal is asked about (verification V-6). `also`: batches it reaches that
    left those units before `first` (farm.water.services.were_there), or a function that says them (`lock_fish`).

    In a transaction of its own (inside the caller's, when there is one): the locks need one, and a caller without
    (`manage.py probe_days backfill`) failed with nothing written and no way to go on (WAT-V1, 27.12.2026)."""
    from farm.stock.services import lock_fish
    with transaction.atomic():
        units, batch_ids = lock_fish(set(unit_ids), first, also=also) if unit_ids else ({}, set())
        today = earliest_today(units.values())
        if first is None and batch_ids:
            spans = stock_read.Spans()
            spans.batches(batch_ids)
            first = min(filter(None, map(spans.came, batch_ids)), default=None)
        return guarded(user, batch_ids, today, write, seen=seen, back=first, record_of=record_of)
