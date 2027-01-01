"""The history of Water chemistry as a file (the owner's suggestions, D7): the samples its filters choose, voided ones too, a row each,
through the one CSV answer (core/csvfile.py: a program's file and a spreadsheet's, a formula made harmless). English column names that
carry the unit, as the database keeps each value; the time on the site's own clock with its offset from UTC, and in UTC. What was
measured alone: nothing worked out and no status, which are judged on read by limits that change. A sample the person may not see is in
neither the page nor the file."""
from datetime import UTC

from core import csvfile
from farm.models.site import zone_of
from farm.models.water_point import local_time, owner_type_of, site_of

from . import unshown
from .parameters import MEASURED

FILES = ('csv', 'excel')
VALUES = tuple(parameter.code for parameter in MEASURED)
# ph is on the NBS scale and phosphate_p_mg_l is phosphorus, whatever was typed: what was, where it was another, is beside them.
AS_ENTERED = ('ph_scale', 'ph_as_measured', 'phosphate_unit', 'phosphate_as_measured')
COLUMNS = ('sample', 'measured_at', 'measured_at_utc', 'site', 'place', 'place_code', 'point', 'point_kind', 'source', *VALUES, *AS_ENTERED,
           'notes', 'recorded_by', 'recorded_at_utc', 'voided_by', 'voided_at_utc', 'void_reason', 'replaces')


def answer(samples, first, last, excel=False, hidden=()):
    """The file of the samples of the days `first` to `last`, which its name says. `hidden`: the places' times hidden from
    the person (unshown.places), a row each without a sample: when it began, and the words with both ends in the notes."""
    return csvfile.answer([COLUMNS, *(_unshown(place, each) for place, stretches in hidden for each in stretches),
                           *(_row(sample) for sample in samples)], f'water-samples-{first.isoformat()}-{last.isoformat()}', excel)


def _utc(value):
    return value.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ') if value else ''


def _name(user):
    return csvfile.Name(user.get_username() if user else 'system')


def _unshown(place, stretch):
    site, owner = site_of(place), getattr(place, 'owner', place)
    said = {'measured_at': local_time(stretch[0], place).isoformat(timespec='seconds'), 'measured_at_utc': _utc(stretch[0]),
            'site': csvfile.Name(site.name if site else ''), 'place': owner_type_of(owner), 'place_code': csvfile.Name(owner.code),
            'notes': unshown.sentence([stretch], zone_of(site))}
    return tuple(said.get(column, '') for column in COLUMNS)


def _row(sample):
    names, point, owner = csvfile.Name, sample.point, sample.point.owner
    site = site_of(point)
    return (str(sample.pk), local_time(sample.measured_at, point).isoformat(timespec='seconds'), _utc(sample.measured_at),
            names(site.name if site else ''), owner_type_of(owner), names(owner.code), names(point.name), point.kind, sample.source,
            *('' if value is None else value for value in (getattr(sample, code) for code in (*VALUES, *AS_ENTERED))),
            names(sample.notes), _name(sample.created_by), _utc(sample.created_at),
            *((_name(sample.deleted_by), _utc(sample.deleted_at)) if sample.is_deleted else ('', '')), names(sample.void_reason),
            str(sample.replaces or ''))
