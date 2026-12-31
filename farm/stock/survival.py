"""Fish taken as samples in a survival: THE rule, read by the stock (a stay's survival, a unit's, a batch's:
farm/stock/fold.py, farm/stock/read.py) and by an experiment (experiments/read.py `_survive`).

Fish culled as samples (CullReason.SAMPLING) are killed to be looked at, not lost: a farm that samples much would read as
one whose fish die. They leave alive, as fish moved out of a trial do, on the day they are taken: until its end they are
among the fish there, and from the day after a death is one among the fish left. 100 fish, 10 taken on day 5 and 9 dead
on day 10: 9 of the 90 left died, 90 %.

A trial works its survival out day by day, so there they only leave. The stock's is one share, deaths ÷ fish in (owner
decision Q2: deaths only), so `Samples` leaves out of both what the fish taken stand for: themselves and, of the deaths
before them, their part. Taking fish moves the survival by nothing; of one batch in one tank from which fish went only by
dying or as samples, the stock and the trial say the same figure.

Every other figure counts them where it did: the losses (dead and culled), the authority's report ("avliving"), the feed
conversion."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction

from farm.models.stock import CullReason, MovementKind

HUNDRED = Decimal(100)


def as_sample(kind, reason):
    """Whether fish that left by a stock line of this kind and reason were taken as samples."""
    return kind == MovementKind.CULL and reason == CullReason.SAMPLING


@dataclass
class Samples:
    """The fish of a stay, or of a batch's life, taken as samples so far, walked in the order of the days: `until` before
    anything of a day is counted, `take` for the fish taken on it."""
    count: int = 0
    fish_in: Fraction = Fraction(0)     # what they stand for of the fish that came in, and of the deaths before them
    deaths: Fraction = Fraction(0)
    day: date = None                    # the last day fish were taken, and how many of its are still among the fish there
    waiting: int = 0

    def take(self, day, count):
        self.day, self.waiting, self.count = day, self.waiting + count, self.count + count

    def until(self, day, fish_in, deaths):
        """The day before `day` is over: the fish taken on it are left out from here on. `fish_in`, `deaths`: all so far."""
        if not self.waiting or day == self.day:
            return
        of, dead = fish_in - self.fish_in, deaths - self.deaths
        lived = of - dead
        if self.waiting < lived or self.waiting == lived and not dead:   # else all that lived were taken: the share stands
            part = Fraction(self.waiting) / lived
            self.fish_in, self.deaths = self.fish_in + of * part, self.deaths + dead * part
        self.waiting = 0


def survival(fish_in, deaths, samples=None):
    """% of the fish that came in that did not die, fish taken as samples left out; None without fish."""
    if not fish_in:
        return None
    if samples is None:
        return HUNDRED * (1 - Decimal(deaths) / fish_in)
    of, dead = fish_in - samples.fish_in, deaths - samples.deaths
    if not of:                                  # every fish was taken as a sample, and none had died
        return HUNDRED
    lived = 100 * (of - dead) / of
    return Decimal(lived.numerator) / lived.denominator


def together(shares):
    """The survival of the fish of several batches (`shares`: fish_in, deaths, samples of each): each batch's by its fish
    in; None without fish."""
    fish_in = sum(share.fish_in for share in shares)
    if not fish_in or all(share.samples is None for share in shares):
        return survival(fish_in, sum(share.deaths for share in shares))
    return sum(share.fish_in * survival(share.fish_in, share.deaths, share.samples)
               for share in shares if share.fish_in) / fish_in
