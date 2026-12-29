"""The one write of the sea chemistry map: what is kept of Copernicus Marine (models.SeaPlace, models.SeaDay)."""
from django.db import transaction
from django.utils.translation import gettext_noop

from core import audit
from core.models import AuditLog

from .models import SeaDay, SeaPlace

CELL = ('dataset', 'level', 'latitude', 'longitude')
READ_FROM = gettext_noop('Sea data read from')


def asked(site):
    """What a place is looked for with, as its row keeps it: another of these is another place."""
    return {'site_latitude': site.latitude, 'site_longitude': site.longitude, 'depth_m': site.sea_depth_m,
            'reach_km': site.sea_reach_km}


def keep_place(site, quantity, today, found, coming=False):
    """Keeps where `quantity` is read for `site` as it stands (its coordinates, its depth): `found`, the row's other fields.
    `coming`: beside the place the site has, to take over once it is read (`take_over`); else in its stead, and what was
    coming for it is dropped."""
    empty = {'dataset': '', 'level': '', 'latitude': None, 'longitude': None, 'begins': None, 'ends': None, 'reason': '',
             'complete_on': None}
    with transaction.atomic():
        if not coming:
            SeaPlace.objects.filter(site=site, quantity=quantity, coming=True).delete()
        return SeaPlace.objects.update_or_create(site=site, quantity=quantity, coming=coming, defaults={
            **empty, **asked(site), 'looked_on': today, **found})[0]


def look_again(place, today, **changed):
    """The place stands: it was looked at today (`changed`: its days, as published now)."""
    SeaPlace.objects.filter(pk=place.pk, **{name: getattr(place, name) for name in CELL}).update(looked_on=today, **changed)
    for name, value in {'looked_on': today, **changed}.items():
        setattr(place, name, value)


def take_over(place, coming):
    """`coming` becomes the place the site's sea is read from, in `place`'s stead, and the activity log says so: the
    temperatures behind the site's rations may differ from then on."""
    with transaction.atomic():
        held = SeaPlace.objects.select_for_update().filter(pk=place.pk, coming=False).first()
        if held is None:                                    # another process did it
            return
        held.delete()
        SeaPlace.objects.filter(pk=coming.pk).update(coming=False)
        audit.record(None, AuditLog.Action.UPDATE, place.site, {READ_FROM: [_named(held), _named(coming)]})
    coming.coming = False


def _named(place):
    return f'{place.quantity}: {place.dataset} ({place.latitude}, {place.longitude}; {place.level} m)'


def complete(place, today):
    """Every day of the place has been read today. Only while it is still the same place (another process may have moved it)."""
    SeaPlace.objects.filter(pk=place.pk, **{name: getattr(place, name) for name in CELL}).update(complete_on=today)
    place.complete_on = today


def keep_days(place, values, today):
    """Keeps {day: value} of the place's cell, over what was kept of those days before; in the days' order, so two
    processes that read the same days wait for each other and never cross. An empty answer never takes a figure away: a day
    Copernicus gave a figure for and no longer has keeps it, with the day it was read."""
    cell = {name: getattr(place, name) for name in CELL}
    empty = [day for day, value in values.items() if value is None]
    known = set(SeaDay.objects.filter(**cell, day__in=empty, value__isnull=False).values_list('day', flat=True)) if empty else set()
    SeaDay.objects.bulk_create([SeaDay(**cell, day=day, value=values[day], read_on=today)
                                for day in sorted(values) if day not in known],
                               update_conflicts=True, unique_fields=[*CELL, 'day'], update_fields=['value', 'read_on'])
