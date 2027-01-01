"""A water value far from the last one taken at its point, asked about before the sample is written (the owner's suggestions, A2: 8.0
typed as 28.0, which the alarms, the ration and a withdrawal's degree-days would read). Asked, never refused, as the stock's figures are
(farm/stock/unusual.py: the same answer, the fingerprint of the very questions shown): the water may have changed.

How far is far is the farm's, per parameter, in its own unit (farm.WaterFreshness `ask_change`; empty: never asked). The last value is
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


def questions(rows, measured_at):
    """[Far] of the values of a sample or a round about to be written, `rows` [(point, {code: value})] as they will be stored.
    One statement a parameter, however many the points."""
    limits, found = freshness.ask_change(), []
    codes = [code for code in parameters.COLUMNS if code in limits and any(values.get(code) is not None for _point, values in rows)]
    last = {code: _last([point.pk for point, values in rows if values.get(code) is not None], code, measured_at) for code in codes}
    for point, values in rows:
        for code in codes:
            before = last[code].get(point.pk)
            if values.get(code) is not None and before is not None and abs(values[code] - before[-1]) > limits[code]:
                found.append(Far(point, parameters.get(code), values[code], *before, limits[code]))
    return found


def _last(point_ids, code, measured_at):
    """{point id: (its id, when, the value)} of the newest sample of the parameter at each point before `measured_at`."""
    rows = (WaterMeasurement.objects.filter(point__in=point_ids, measured_at__lt=measured_at, measured_at__gte=measured_at - read.WINDOW,
                                            **{f'{code}__isnull': False})
            .order_by('point_id', '-measured_at').distinct('point_id').values_list('point_id', 'pk', 'measured_at', code))
    return {point_id: tuple(last) for point_id, *last in rows}

