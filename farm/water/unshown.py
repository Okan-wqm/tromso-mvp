"""What a page says in the place of a water's values that are not for whoever is looking: those measured at a place while it
was in confidential work hidden from them (core.sealing). The values themselves are left out by the samples' seal
(farm/sealing.py) and, for the probes, by sensors/withheld.py; a stretch without them would look like a probe that died or
a water nobody measured, so every chart, table, file and card of the place says `words` over it.

Nothing of it is asked for a person from whom nothing is hidden, nor for the system (core.sealing.hidden_cells)."""
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from core import sealing
from farm.models import SamplingPoint, System, Tank, WaterMeasurement
from farm.models.site import zone_of
from farm.models.water_point import site_of


def words():
    """What stands where a stretch is withheld, on every page and in every file."""
    return str(_('Not shown: confidential work'))


def joined(stretches):
    """The stretches [(from, until)] in order, those that meet made one."""
    found = []
    for first, last in sorted(stretches):
        if found and first <= found[-1][1]:
            found[-1] = (found[-1][0], max(found[-1][1], last))
        else:
            found.append((first, last))
    return found


def times(place, start, end):
    """[(from, until)] of the times between start and end at which a place was in confidential work hidden from whoever is
    looking: a unit, a system, a sampling point (its unit or its system); none for a piece of equipment."""
    cells = sealing.hidden_times(WaterMeasurement)
    if not cells:
        return []
    ids = ((place.unit_id, place.system_id) if isinstance(place, SamplingPoint)
           else (place.pk,) if isinstance(place, (Tank, System)) else ())
    return joined((max(first, start), min(last, end)) for pk in ids if pk
                  for first, last in cells.get(str(pk), ()) if first < end and last > start)


def spans_said(stretches, zone):
    """The stretches in words on the clock `zone`: "from 01.03.2027 00:00 to 11.03.2027 00:00; …", '' without one."""
    def at(moment):
        return formats.date_format(timezone.localtime(moment, zone), 'DATETIME_FORMAT')
    return '; '.join(_('from %(start)s to %(end)s') % {'start': at(first), 'end': at(last)} for first, last in stretches)


def sentence(stretches, zone):
    """`words` of the stretches, as a sentence; '' without one."""
    return f'{words()}, {spans_said(stretches, zone)}.' if stretches else ''


def said(place, start, end):
    """`sentence` of a place's times between start and end, on its site's clock."""
    stretches = times(place, start, end)
    return sentence(stretches, zone_of(site_of(place))) if stretches else ''


def places(start, end, place=None, site=None):
    """[(place, its times)] with any between start and end: the one place asked, or every unit and system (of the site), for a
    list of several places."""
    cells = sealing.hidden_times(WaterMeasurement)
    if not cells:
        return []
    found = [place] if place is not None else [
        *Tank.objects.filter(pk__in=cells).select_related('production_department__site').order_by('code'),
        *System.objects.filter(pk__in=cells).select_related('site').order_by('code')]
    return [(each, stretches) for each in found if site is None or site_of(each) == site
            for stretches in [times(each, start, end)] if stretches]


def lines(found):
    """[sentence] of `places`, each naming its place where there may be several."""
    return [f'{getattr(place, "code", place)}: {sentence(stretches, zone_of(site_of(place)))}' for place, stretches in found]
