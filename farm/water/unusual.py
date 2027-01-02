"""A water value far from the last one taken at its point, asked about before the sample is written (the owner's suggestions, A2: 8.0
typed as 28.0, which the alarms, the ration and a withdrawal's degree-days would read). Asked, never refused, as the stock's figures are
(farm/stock/unusual.py: the same answer, the fingerprint of the very questions shown): the water may have changed.

A value under what the farm's waters have is asked about too, with nothing before it to compare with: it may be right in another unit (the
fish scientist's finding 14: an alkalinity of 2 mmol/L typed as 2 is stored as 2 mg/L as CaCO₃, a fiftieth of it). Soft water can truly be
so, so it is not asked again where the last value at the point was under it as well.

How far is far, and how low is low, is the farm's, per parameter, in its own unit (farm.WaterFreshness `ask_change`, `ask_below`; empty:
never asked). The last value is
the newest sample of the parameter at the same point before this one, at most as old as the pages read back (read.WINDOW), and is said
with its time, but to whom may not read that sample (one of a confidential trial's days at the tank): to them its value is not said, in
the activity log either. A sensor's value is not compared: what a person typed is, with what a person typed."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.utils.formats import number_format
from django.utils.translation import gettext as _

from core import sealing
from farm.models import WaterMeasurement
from farm.models.water_point import local_time

from . import freshness, parameters, read


@dataclass(frozen=True)
class Far:
    """A value far from the last one at its point; called, it says so in the language of whoever reads it."""
    point: object
    parameter: parameters.Parameter
    value: Decimal
    sample: object          # the id of the last one, when it was taken, and its value
    at: datetime
    last: Decimal
    limit: Decimal

    def __call__(self):
        sealing.name(WaterMeasurement, [self.sample])       # words kept in the log are judged by the sample they name
        if sealing.hidden_among(WaterMeasurement, [self.sample]):
            return _('%(label)s %(value)s at %(point)s is more than %(limit)s from the last one: check the value, its unit and the '
                     'point.') % {'label': self.parameter.short, 'value': number_format(self.value, self.parameter.decimals),
                                  'point': self.point, 'limit': number_format(self.limit.normalize())}
        return _('%(label)s %(value)s at %(point)s: the last one, of %(time)s, was %(last)s. A change of more than %(limit)s is asked '
                 'about: check the value, its unit and the point.') % {
            'label': self.parameter.short, 'value': number_format(self.value, self.parameter.decimals), 'point': self.point,
            'time': local_time(self.at, self.point).strftime('%d.%m.%Y %H:%M'),
            'last': number_format(self.last, self.parameter.decimals), 'limit': number_format(self.limit.normalize())}


# 1 mmol/L of alkalinity (of H⁺, as NS-EN ISO 9963-1 reports it) in mg/L as CaCO₃, as the field's help has it: 50.04.
CACO3_PER_MMOL = 50


@dataclass(frozen=True)
class Low:
    """A value under what the farm asks about (`ask_below`); called, it reads the unit back, and the alkalinity's other one."""
    point: object
    parameter: parameters.Parameter
    value: Decimal
    limit: Decimal

    def __call__(self):
        shown = number_format(self.value, self.parameter.decimals)
        said = _('%(label)s at %(point)s: %(value)s is below %(limit)s, under which a value is asked about: check the value and its unit.') % {
            'label': self.parameter.label, 'value': shown, 'point': self.point, 'limit': number_format(self.limit.normalize())}
        if self.parameter.code != 'alkalinity_mg_l':
            return said
        return '{} {}'.format(said, _('Is it %(value)s mg/L as CaCO₃, or %(value)s mmol/L (meq/L), which is %(converted)s mg/L?') % {
            'value': shown, 'converted': number_format(self.value * CACO3_PER_MMOL, self.parameter.decimals)})


def questions(rows, measured_at):
    """[Far or Low] of the values of a sample or a round about to be written, `rows` [(point, {code: value})] as they will be stored.
    One statement a parameter, however many the points."""
    limits, lows, found = freshness.ask_change(), freshness.ask_below(), []
    codes = [code for code in parameters.COLUMNS if (code in limits or code in lows)
             and any(values.get(code) is not None for _point, values in rows)]
    last = {code: _last([point.pk for point, values in rows if values.get(code) is not None], code, measured_at) for code in codes}
    for point, values in rows:
        for code in codes:
            before, value = last[code].get(point.pk), values.get(code)
            if value is None:
                continue
            if code in limits and before is not None and abs(value - before[-1]) > limits[code]:
                found.append(Far(point, parameters.get(code), value, *before, limits[code]))
            elif code in lows and value < lows[code] and (before is None or before[-1] >= lows[code]):
                found.append(Low(point, parameters.get(code), value, lows[code]))
    return found


def _last(point_ids, code, measured_at):
    """{point id: (its id, when, the value)} of the newest sample of the parameter at each point before `measured_at`."""
    rows = (WaterMeasurement.objects.filter(point__in=point_ids, measured_at__lt=measured_at, measured_at__gte=measured_at - read.WINDOW,
                                            **{f'{code}__isnull': False})
            .order_by('point_id', '-measured_at').distinct('point_id').values_list('point_id', 'pk', 'measured_at', code))
    return {point_id: tuple(last) for point_id, *last in rows}

