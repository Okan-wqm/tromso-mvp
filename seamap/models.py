"""What is kept of Copernicus Marine: where a site's temperature and oxygen are read, and the days of the sea already read
there (seamap/history.py). Copies of public figures: written by the server only, read over, never typed or deleted."""
from django.db import models
from django.utils.translation import gettext_lazy as _

from farm.models import Site


class SeaPlace(models.Model):
    """Where a quantity of a site's sea is read: the product's cell found for the site's coordinates and depth, or why there
    is none. A site given other coordinates or another depth is looked for again; the row then says the new place. When
    Copernicus replaces the dataset of a found place, the new one is read whole beside it first (`coming`) and only then
    takes its place, so the site's history never goes empty or joins two datasets (history.py)."""

    site = models.ForeignKey(Site, on_delete=models.DO_NOTHING, related_name='+', verbose_name=_('Site'))
    quantity = models.CharField(_('Quantity'), max_length=20)
    coming = models.BooleanField(_('Being read to replace the present one'), default=False)
    # what it was looked for
    site_latitude = models.DecimalField(_('Latitude of the site'), max_digits=9, decimal_places=6)
    site_longitude = models.DecimalField(_('Longitude of the site'), max_digits=9, decimal_places=6)
    depth_m = models.PositiveSmallIntegerField(_('Depth of the sea data (m)'))
    reach_km = models.PositiveSmallIntegerField(_('Farthest sea to read (km)'))
    looked_on = models.DateField(_('Looked for on'))
    # what was found: the dataset with its version and variable, and its cell; or the reason (seamap.read)
    dataset = models.CharField(_('Dataset'), max_length=200, blank=True)
    level = models.CharField(_('Depth level'), max_length=40, blank=True)
    latitude = models.DecimalField(_('Latitude'), max_digits=7, decimal_places=4, null=True)
    longitude = models.DecimalField(_('Longitude'), max_digits=7, decimal_places=4, null=True)
    begins = models.DateField(_('First day of the dataset'), null=True)
    ends = models.DateField(_('Last day of the dataset'), null=True)
    reason = models.CharField(_('Why there is none'), max_length=20, blank=True)
    complete_on = models.DateField(_('Complete on'), null=True)        # the company's day every day of it had been read

    class Meta:
        db_table = 'sea_places'
        ordering = ['site', 'quantity', 'coming']
        verbose_name = _('place of the sea')
        verbose_name_plural = _('places of the sea')
        constraints = [
            models.UniqueConstraint(fields=['site', 'quantity', 'coming'], name='uq_sea_places_site_quantity'),
            models.CheckConstraint(
                condition=models.Q(dataset='', latitude__isnull=True, longitude__isnull=True) & ~models.Q(reason='')
                | ~models.Q(dataset='') & models.Q(latitude__isnull=False, longitude__isnull=False, begins__isnull=False,
                                                   ends__isnull=False, reason=''),
                name='chk_sea_places_found_or_why')]

    def __str__(self):
        return f'{self.site}: {self.quantity}'


class SeaDay(models.Model):
    """One day of one cell of a Copernicus Marine dataset at one depth: the value, or none where the dataset has none. It holds
    the cell, not the site: two sites in one cell share its days."""

    dataset = models.CharField(_('Dataset'), max_length=200)
    level = models.CharField(_('Depth level'), max_length=40, blank=True)      # as the service writes it
    latitude = models.DecimalField(_('Latitude'), max_digits=7, decimal_places=4)
    longitude = models.DecimalField(_('Longitude'), max_digits=7, decimal_places=4)
    day = models.DateField(_('Day'))
    value = models.FloatField(_('Value'), null=True)                   # in the unit the page shows (mg/L, °C)
    read_on = models.DateField(_('Read on'))                           # the company's day it was read

    class Meta:
        db_table = 'sea_days'
        ordering = ['dataset', 'level', 'latitude', 'longitude', 'day']
        verbose_name = _('day of the sea')
        verbose_name_plural = _('days of the sea')
        constraints = [models.UniqueConstraint(fields=['dataset', 'level', 'latitude', 'longitude', 'day'],
                                               name='uq_sea_days_cell_day')]

    def __str__(self):
        return f'{self.dataset} {self.day.isoformat()}'
