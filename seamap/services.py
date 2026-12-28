"""The one write of the sea chemistry map: what is kept of Copernicus Marine (models.SeaPlace, models.SeaDay)."""
from .models import SeaDay, SeaPlace

CELL = ('dataset', 'level', 'latitude', 'longitude')


def keep_place(site, quantity, today, found):
    """Keeps where `quantity` is read for `site` as it stands (its coordinates, its depth): `found`, the row's other fields."""
    empty = {'dataset': '', 'level': '', 'latitude': None, 'longitude': None, 'begins': None, 'ends': None, 'reason': '',
             'complete_on': None}
    return SeaPlace.objects.update_or_create(site=site, quantity=quantity, defaults={
        **empty, 'site_latitude': site.latitude, 'site_longitude': site.longitude, 'depth_m': site.sea_depth_m,
        'looked_on': today, **found})[0]


def complete(place, today):
    """Every day of the place has been read today. Only while it is still the same place (another process may have moved it)."""
    SeaPlace.objects.filter(pk=place.pk, **{name: getattr(place, name) for name in CELL}).update(complete_on=today)
    place.complete_on = today


def keep_days(place, values, today):
    """Keeps {day: value} of the place's cell, over what was kept of those days before; in the days' order, so two
    processes that read the same days wait for each other and never cross."""
    cell = {name: getattr(place, name) for name in CELL}
    SeaDay.objects.bulk_create([SeaDay(**cell, day=day, value=values[day], read_on=today) for day in sorted(values)],
                               update_conflicts=True, unique_fields=[*CELL, 'day'], update_fields=['value', 'read_on'])
