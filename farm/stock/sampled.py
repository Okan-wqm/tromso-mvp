"""How good the average of a weighed sample is: THE one place that says how many fish it was weighed on and how far it may be off,
for the question of the weighing dialog (farm/stock/unusual.py) and wherever the weight is used (`said`: farm/templatetags/stock.py
`weighed_said`, farm/feeding/read.py `Estimate.said`; `weighing_said`: its `anchor_of`).

The average of n fish drawn from N is off by chance by no more than t·CV/√n·√((N−n)/(N−1)) in 95 of 100 samples: t is Student's t for
n−1 degrees of freedom, CV how far the weights of the unit's fish spread (core.platform.weight_spread_percent), and the last factor
falls to 0 when every fish was weighed (W. G. Cochran, Sampling Techniques, 3rd ed. 1977, sections 2.6 to 2.8). It is the least a
sample is off: fish caught where they crowd to feed, or only the slow ones, are off by more, and no number here tells that."""
from math import pi, sqrt, tan
from statistics import NormalDist

from django.utils.translation import gettext as _

from core import platform

from ..templatetags.stock import number

SHARE = 0.975      # both tails: 95 of 100 samples


def student_t(freedom):
    """The 97.5 % point of Student's t: exact for 1 and 2 degrees of freedom, and above them the expansion from the normal's
    (Abramowitz & Stegun, Handbook of Mathematical Functions, 26.7.5; within 0.005 from 3 on)."""
    if freedom == 1:
        return tan(pi * (SHARE - 0.5))
    if freedom == 2:
        return 0.95 * sqrt(2 / (1 - 0.95 ** 2))
    z = NormalDist().inv_cdf(SHARE)
    return (z + (z ** 3 + z) / (4 * freedom) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * freedom ** 2)
            + (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / (384 * freedom ** 3)
            + (79 * z ** 9 + 776 * z ** 7 + 1482 * z ** 5 - 1920 * z ** 3 - 945 * z) / (92160 * freedom ** 4))


def off_percent(weighed, of):
    """How many percent the average of `weighed` fish out of `of` may be off by chance; 0 when all were weighed, None of one
    fish alone: nothing tells how far it is from the others."""
    if weighed >= of:
        return 0
    if weighed < 2:
        return None
    return student_t(weighed - 1) * platform.weight_spread_percent() / sqrt(weighed) * sqrt((of - weighed) / (of - 1))


def too_few(weighed, of):
    """Whether a sample is smaller than the farm's least one (core.platform.least_weighed_fish), and not every fish there is."""
    return weighed < min(of, platform.least_weighed_fish())


def said(sample):
    """What stands beside a weight of its `sample`, (fish weighed, fish there then): "50 fish weighed"; "only 3 fish weighed, ±62 %"
    of too few; '' without one (the average was typed, or no sample is known)."""
    if not sample:
        return ''
    weighed, of = sample
    words = {'count': number(weighed)}
    if not too_few(weighed, of):
        return _('%(count)s fish weighed') % words
    off = off_percent(weighed, of)
    if off is None:
        return _('only 1 fish weighed')
    return _('only %(count)s fish weighed, ±%(percent)s %%') % {**words, 'percent': number(off)}


def weighing_said(sample, date):
    """A weighing of `sample` (None: not known) as what an estimate runs from: "the weighing of 50 fish on 22.11.2026"."""
    if not sample:
        return _('the weighing on %(date)s') % {'date': date}
    weighed, of = sample
    words = {'count': number(weighed), 'date': date}
    if not too_few(weighed, of):
        return _('the weighing of %(count)s fish on %(date)s') % words
    off = off_percent(weighed, of)
    if off is None:
        return _('the weighing of only 1 fish on %(date)s') % words
    return _('the weighing of only %(count)s fish (±%(percent)s %%) on %(date)s') % {**words, 'percent': number(off)}


def fewest(samples):
    """Of the samples of several batches weighed on one day, the smallest: a unit's average is no better than it. None when none
    is known."""
    return min((sample for sample in samples if sample), default=None)
