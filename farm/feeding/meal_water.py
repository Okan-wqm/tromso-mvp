"""What a unit's water says to whoever feeds its fish (the science audit of 2027-01-01, finding 4): its status, which stands beside the
amount wherever a meal is recorded (the meal board, the feeding dialog, the feeding round, the page that chooses the unit), and, first,
"Do not feed" while a value is critical: fish use more oxygen for hours after a meal, and what is left of it in the water is less.

One read (`of`) of the pages' own judgement (farm.water.read.unit_water), never a second one. It warns and never refuses: the services
ask for a tick (`MealWater.keys`, services._past_water), stored with the feeding (FeedingRecord.water_ack) and logged as critical.

Oxygen with no fresh value counts as not known, never as good. Where a probe watches it that is a probe that stopped, and it is asked
about; where it is measured by hand it is so for most of a day, so it is said and not asked: a tick at every meal is one nobody reads."""
from dataclasses import dataclass

from django.utils import timezone
from django.utils.translation import gettext as _

from farm.templatetags.water import short_age
from farm.water import messages, parameters, read as water_read, sources
from farm.water.evaluate import Status

VIEW = 'farm.view_watermeasurement'
OXYGEN = (parameters.OXYGEN_MG_L, parameters.OXYGEN_PCT)


def stop_said(reading, name, bound, ago):
    """'Do not feed: O₂ (mg/L) 4.00, critical below 6.00 (12 minutes ago).' (`name`: farm.water.read.crossed's.)"""
    words = {'critical_low': _('Do not feed: %(label)s %(value)s, critical below %(bound)s (%(age)s ago).'),
             'critical_high': _('Do not feed: %(label)s %(value)s, critical above %(bound)s (%(age)s ago).')}
    return words[name] % {'label': reading.parameter.short, 'value': water_read.said_value(reading),
                          'bound': messages.rounded(bound, reading.parameter.decimals), 'age': ago}


def warning_said(reading, name, bound, ago):
    """'O₂ (mg/L) 6.50, warning below 7.00 (12 minutes ago).'"""
    words = {'warning_low': _('%(label)s %(value)s, warning below %(bound)s (%(age)s ago).'),
             'warning_high': _('%(label)s %(value)s, warning above %(bound)s (%(age)s ago).')}
    return words[name] % {'label': reading.parameter.short, 'value': water_read.said_value(reading),
                          'bound': messages.rounded(bound, reading.parameter.decimals), 'age': ago}


@dataclass(frozen=True)
class MealWater:
    """The water of one unit as `of` read it: `water` (farm.water.read.PointWater), whether the person may read its values (`reads`; who
    may not is told not to feed all the same, without one) and whether a probe watches its oxygen (`probed`). Its words are said in the
    language of whoever reads them, the log's too."""
    water: object
    reads: bool
    probed: bool

    def _past(self, status):
        """[(the value's code and the bound's name, its sentence)] of the values of `status`, each crossing once, the oxygen's first."""
        found = {}
        for reading, judged, _old in self.water.alerts:
            if judged == status:
                source, name, bound = water_read.crossed(reading) or (reading, '', None)
                found.setdefault(source.code, (f'{source.code}:{name or status}', self._said(source, name, bound, status)))
        return [found[code] for code in sorted(found, key=lambda code: code not in OXYGEN)]

    def _said(self, reading, name, bound, status):
        stop = status == Status.CRITICAL
        if not name:                                                  # no one bound says it (farm.water.read.crossed)
            said = f'{reading.parameter.label}: {Status(status).label}'
            return _('Do not feed: %(why)s.') % {'why': said} if stop else f'{said}.'
        if reading.capped:                                            # a calculated CO₂ past the critical limit, said as a warning
            return messages.calculated_past(reading)
        return (stop_said if stop else warning_said)(reading, name, bound, self._age(reading))

    def _age(self, reading):
        return short_age(reading.at, self.water.moment)

    @property
    def _silent(self):
        return self.water.silent_oxygen is not None

    @property
    def keys(self):
        """What the tick answers: which values are past which critical bound and that the oxygen is not known, never the figures, which a
        probe changes every second."""
        found = [key for key, _said in self._past(Status.CRITICAL)] + (['oxygen:not_known'] if self._silent and self.probed else [])
        return tuple(found) if self.reads or not found else ('critical',)

    @property
    def key(self):
        return ','.join(self.keys)

    @property
    def stops(self):
        """['Do not feed: O₂ (mg/L) 4.00, critical below 6.00 (12 min ago).', …], the oxygen's first; [] when nothing says so."""
        if not self.reads:
            return [_('Do not feed: the water of this unit is critical or its oxygen is not known. Ask who may read its values.')
                    ] if self.keys else []
        return [*(said for _key, said in self._past(Status.CRITICAL)),
                *(_('Do not feed: the oxygen is not known. %(why)s. Measure it.') % {'why': why}
                  for why in (self.water.why_silent if self.probed else ()))]

    @property
    def notes(self):
        """What is said and not asked about: an oxygen nobody measured lately, and the values past a warning limit."""
        if not self.reads:
            return []
        return [*(_('The oxygen is not known. %(why)s. Measure it before feeding.') % {'why': why}
                  for why in (self.water.why_silent if not self.probed else ())),
                *(said for _key, said in self._past(Status.WARNING))]

    @property
    def status(self):
        return self.water.status

    @property
    def said(self):
        """'Water: OK, 2 values not judged · O₂ (mg/L) 8.90, 12 min ago'; '' for who may not read it."""
        if not self.reads:
            return ''
        oxygen = next((reading for reading in map(self.water.get, OXYGEN) if reading is not None and reading.value is not None), None)
        said = _('Water: %(status)s') % {'status': self.water.said}
        return f'{said} · {oxygen.parameter.short} {water_read.said_value(oxygen)}, {_("%(age)s ago") % {"age": self._age(oxygen)}}' if oxygen else said


def of(units, user, now=None):
    """{unit id: MealWater} of `units` now, one read for all of them."""
    units, now = list(units), now or timezone.now()
    if not units:
        return {}
    waters, reads = water_read.unit_water(units, now), user.has_perm(VIEW)
    silent = {target for water in waters.values() if water.silent_oxygen is not None for target in water.targets}
    watched = set().union(*(sources.bound(silent, code, now, now) for code in OXYGEN)) if silent else set()
    return {unit_id: MealWater(water, reads, bool(watched & set(water.targets))) for unit_id, water in waters.items()}
