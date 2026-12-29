from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.timezone import localdate
from django.utils.translation import gettext, gettext_lazy as _

from core.dates import company_zone as company_zone_info
from core.models import AuditedModel, CodedMixin
from core.softdelete import held, protected

from ..health import lice
from .contact import ONE_PRIMARY, Contact

# The altitude a site may have (m above sea level): sea level to the highest farms (Lake Titicaca's trout cages, about
# 3,800 m), with room. Owner decision 2026-11-06: no site of ours lies below sea level; a minus sign is far more likely a
# slip, and the few places below it (polders, the Dead Sea) change the pressure by about 0.1 % per 10 m. It sets the
# barometric pressure the oxygen's saturation is worked out with (farm/water/read.py, the calculator): a slip outside it
# would inflate a sensor's mg/L or stop the pages (F-089). The form, the model and the database hold it
# (chk_sites_altitude_range), and the calculator's field takes the same range.
ALTITUDE_LOW, ALTITUDE_HIGH = 0, 5000
ALTITUDE_MESSAGE = _('Between 0 and 5000 m: sea level to the highest farms.')
SEA_DEPTH_MOST = 200            # metres: below any net pen
SEA_REACH_MOST = 100            # km: farther water says nothing of a site


def company_zone():
    """The company's time zone (settings.COMPANY_TIME_ZONE, Europe/Oslo unless the environment names another): a new
    site's, never the server's UTC."""
    return settings.COMPANY_TIME_ZONE


class Site(CodedMixin, AuditedModel):
    """A physical facility (locality). Source table: farm.sites."""

    class Type(models.TextChoices):
        LAND_BASED = 'land_based', _('Land-based facility')
        SEA_CAGE = 'sea_cage', _('Sea cage')
        POND = 'pond', _('Pond')
        RACEWAY = 'raceway', _('Raceway')
        RECIRCULATING = 'recirculating', _('Recirculating aquaculture system')
        HATCHERY = 'hatchery', _('Hatchery')

    class Status(models.TextChoices):
        ACTIVE = 'active', _('Active')
        MAINTENANCE = 'maintenance', _('Under maintenance')
        INACTIVE = 'inactive', _('Inactive')
        CLOSED = 'closed', _('Closed')

    class LiceArea(models.TextChoices):
        """The two areas of lakselusforskriften § 8, whose lower spring limit runs in different weeks
        (farm/health/lice.py)."""
        SOUTH = lice.SOUTH, _('Nord-Trøndelag and southwards')
        NORTH = lice.NORTH, _('Nordland, Troms and Finnmark')

    class ProductionForm(models.TextChoices):
        """What the site produces, which decides the reports it owes (akvakulturdriftsforskriften § 3 a, b and § 4
        nr. 27; docs/regulatory-reports.md 5.2): settefisk is fish produced to go to other sites or another kind of
        production (chapter 5, § 58), matfisk fish grown for food and stamfisk broodstock (chapter 4: § 44 at sea,
        § 44a on land or in fresh water)."""
        SETTEFISK = 'settefisk', _('Juveniles (settefisk)')
        MATFISK = 'matfisk', _('Food fish (matfisk)')
        STAMFISK = 'stamfisk', _('Broodstock (stamfisk)')
        # "annen produksjon" (§ 3 l, § 4 nr. 20): research and other production fall under chapters 1, 2, 3 and 7 of the
        # regulation only, so no juvenile, biomass or § 44a report follows from it; what else does is unverified (Q10).
        OTHER = 'other', _('Research or other production')

    class TemperatureSource(models.TextChoices):
        """Where the rations of the site's units read the water temperature (farm/feeding/sea.py): what is measured in
        them, or the open sea's at the site as Copernicus Marine's models have it, its days ahead included."""
        MEASURED = 'measured', _('Own sensors and water samples')
        COPERNICUS = 'copernicus', _('Copernicus Marine (sea model)')

    TIMEZONES = [
        ('UTC', 'UTC'),
        ('Europe/Oslo', 'Europe/Oslo (CET)'),
        ('Europe/Istanbul', 'Europe/Istanbul (TRT)'),
        ('Europe/London', 'Europe/London (GMT)'),
        ('America/New_York', 'America/New York (EST)'),
        ('Asia/Tokyo', 'Asia/Tokyo (JST)'),
    ]

    # Field names are the labels forms, the admin and the activity log show: sentence case, one msgid each.
    name = models.CharField(_('Site name'), max_length=150)
    code = models.CharField(_('Site code'), max_length=20)
    lokalitetsnummer = models.PositiveIntegerField(
        _('Lokalitetsnummer'), null=True, blank=True,
        validators=[MinValueValidator(10000), MaxValueValidator(99999)],
        help_text=_('Akvakulturregisteret locality number (5 digits).'),
    )
    # The organisation number the authorities know the site's fish by: the permit holder's, which owns the fish
    # (Mattilsynet's reports: "selskapet som eier fisken"; OUR-12). Nine digits.
    organisation_number = models.CharField(_('Organisation number'), max_length=9, blank=True)
    production_form = models.CharField(_('Production form'), max_length=10, blank=True,
                                       choices=ProductionForm.choices)
    # From this day on the site's reports are listed as due; the periods before were filed elsewhere (D-6).
    reports_from = models.DateField(_('Reports from'), null=True, blank=True)
    type = models.CharField(_('Site type'), max_length=20, choices=Type.choices, default=Type.LAND_BASED)
    status = models.CharField(_('Status'), max_length=20, choices=Status.choices, default=Status.ACTIVE)
    # The day its status was set to Closed, on its clock (`save`): an arrival is judged on the site's status on its own
    # day (`is_closed_on`). None while it is not Closed, and for a site closed before the day was kept (farm 0062):
    # closed on every day.
    closed_on = models.DateField(
        _('Closed from'), null=True, blank=True,
        help_text=_('The first day the site takes no fish; it is open on the days before. If fish came in on the day '
                    'it closes, close it from the next day. Left empty, it is closed from today.'))
    is_active = models.BooleanField(_('Active'), default=True, db_index=True)
    description = models.TextField(_('Description'), blank=True)

    latitude = models.DecimalField(
        _('Latitude'), max_digits=9, decimal_places=6, null=True, blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        _('Longitude'), max_digits=9, decimal_places=6, null=True, blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    altitude = models.DecimalField(
        _('Altitude (m)'), max_digits=8, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(ALTITUDE_LOW, ALTITUDE_MESSAGE),
                    MaxValueValidator(ALTITUDE_HIGH, ALTITUDE_MESSAGE)],
    )
    street = models.CharField(_('Street address'), max_length=255, blank=True)
    city = models.CharField(_('City'), max_length=100, blank=True)
    state = models.CharField(_('State'), max_length=100, blank=True)
    postal_code = models.CharField(_('Postal code'), max_length=20, blank=True)
    country = models.CharField(_('Country'), max_length=100, blank=True)
    region = models.CharField(_('Region'), max_length=100, blank=True, db_index=True)
    # Which statutory sea-lice limits apply (Operations › Sea-lice counts); empty for a site that has none to
    # meet or has not been set, which is judged by the stricter area.
    lice_area = models.CharField(_('Sea-lice limit area'), max_length=10, blank=True, choices=LiceArea.choices)
    # What the feeding reads at sea, and the depth the sea's history is kept at (seamap/history.py). A database default
    # too: the ingest's tests write sites without Django.
    temperature_source = models.CharField(
        _('Temperature for feeding'), max_length=10, choices=TemperatureSource.choices,
        default=TemperatureSource.MEASURED, db_default=TemperatureSource.MEASURED)
    sea_depth_m = models.PositiveSmallIntegerField(
        _('Depth of the sea data (m)'), default=5, db_default=5, validators=[MaxValueValidator(SEA_DEPTH_MOST)])
    sea_reach_km = models.PositiveSmallIntegerField(
        _('Farthest sea to read (km)'), default=30, db_default=30,
        validators=[MinValueValidator(1), MaxValueValidator(SEA_REACH_MOST)])
    # Every site has its zone, stored and shown (an empty one ran on the company's zone unseen, UTC on a server set so);
    # a site made without one is given the company's (settings.COMPANY_TIME_ZONE), the database refuses an empty one.
    timezone = models.CharField(_('Timezone'), max_length=50, choices=TIMEZONES, default=company_zone)

    area_m2 = models.DecimalField(_('Total area (m²)'), max_digits=12, decimal_places=2, null=True, blank=True)
    water_capacity_m3 = models.DecimalField(
        _('Water capacity (m³)'), max_digits=12, decimal_places=2, null=True, blank=True)
    max_biomass_kg = models.DecimalField(
        _('Max biomass (kg)'), max_digits=12, decimal_places=2, null=True, blank=True)
    established_date = models.DateField(_('Established'), null=True, blank=True)

    site_manager = models.CharField(_('Site manager'), max_length=255, blank=True)
    contact_email = models.EmailField(_('Contact email'), max_length=150, blank=True)
    contact_phone = models.CharField(_('Contact phone'), max_length=50, blank=True)

    facilities = models.JSONField(_('Facilities'), null=True, blank=True)
    settings = models.JSONField(_('Settings'), null=True, blank=True)
    notes = models.TextField(_('Notes'), blank=True)
    metadata = models.JSONField(_('Metadata'), null=True, blank=True)

    def save(self, *args, **kwargs):
        """Keeps the first day it is closed (`closed_on`, "Closed from"): the day given, else today on its clock when its
        status becomes Closed; none once it is not. A site that was Closed already keeps its day when an edit leaves it
        out, and one made Closed with no day has none (nothing is known of it being open: closed on every day)."""
        if self.status != self.Status.CLOSED:
            self.closed_on = None
        elif not self._state.adding and self.closed_on is None:
            stored = type(self).all_objects.filter(pk=self.pk).values_list('status', 'closed_on').first()
            if stored is None or stored[0] != self.Status.CLOSED:
                self.closed_on = localdate(timezone=zone_of(self))
            else:
                self.closed_on = stored[1]
        if kwargs.get('update_fields') is not None and 'status' in kwargs['update_fields']:
            kwargs['update_fields'] = {*kwargs['update_fields'], 'closed_on'}
        super().save(*args, **kwargs)

    def is_closed_on(self, day):
        """Whether the site is closed on `day`: Closed, and closed on or before it (review 1 of core-fixes-1, L5: the
        status now judged a back-dated arrival, so fish that came while the site was open could not be recorded once it
        was closed)."""
        return self.status == self.Status.CLOSED and (self.closed_on is None or day >= self.closed_on)

    def delete_blockers(self):
        """A site whose units have stock records is closed, not deleted: its past figures would lose their locality.
        Its live units hold it too (F-212): their fish and feed are counted for a site only through it, so it goes
        only once they are deleted or moved (its production departments, then empty, are deleted with it)."""
        from .stock import StockMovement
        from .tank import Tank
        if StockMovement.objects.filter(unit__production_department__site=self, operation__is_deleted=False).exists():
            return [gettext('Its units have stock records: set its status to Closed instead.')]
        blocker = held(Tank.objects.filter(production_department__site=self), lambda count: protected(Tank, count))
        return [blocker] if blocker else []

    class Meta:
        db_table = 'sites'
        ordering = ['name']
        verbose_name = _('site')
        verbose_name_plural = _('sites')
        constraints = [
            models.UniqueConstraint(
                fields=['code'], condition=Q(is_deleted=False), name='uq_sites_code_live',
                violation_error_message=_('Another site already uses this code.'),
            ),
            models.UniqueConstraint(
                fields=['name'], condition=Q(is_deleted=False), name='uq_sites_name_live',
                violation_error_message=_('Another site already uses this name.'),
            ),
            models.UniqueConstraint(
                fields=['lokalitetsnummer'],
                condition=Q(is_deleted=False, lokalitetsnummer__isnull=False),
                name='uq_sites_lokalitetsnummer_live',
                violation_error_message=_('Another site already uses this lokalitetsnummer.'),
            ),
            models.CheckConstraint(
                condition=Q(lokalitetsnummer__isnull=True) | Q(lokalitetsnummer__gte=10000, lokalitetsnummer__lte=99999),
                name='chk_sites_lokalitetsnummer_range',
            ),
            models.CheckConstraint(
                condition=Q(organisation_number='') | Q(organisation_number__regex=r'^[0-9]{9}$'),
                name='chk_sites_organisation_number',
                violation_error_message=_('An organisation number is 9 digits.'),
            ),
            models.CheckConstraint(
                condition=Q(production_form='') | Q(production_form__in=['settefisk', 'matfisk', 'stamfisk', 'other']),
                name='chk_sites_production_form',
            ),
            models.CheckConstraint(
                condition=Q(latitude__isnull=True) | Q(latitude__gte=-90, latitude__lte=90),
                name='chk_sites_latitude_range',
            ),
            models.CheckConstraint(
                condition=Q(longitude__isnull=True) | Q(longitude__gte=-180, longitude__lte=180),
                name='chk_sites_longitude_range',
            ),
            models.CheckConstraint(
                condition=Q(altitude__isnull=True) | Q(altitude__gte=ALTITUDE_LOW, altitude__lte=ALTITUDE_HIGH),
                name='chk_sites_altitude_range',
                violation_error_message=ALTITUDE_MESSAGE,
            ),
            models.CheckConstraint(
                condition=Q(latitude__isnull=True, longitude__isnull=True)
                | Q(latitude__isnull=False, longitude__isnull=False),
                name='chk_sites_coordinates_paired',
                violation_error_message=_('Latitude and longitude must be provided together.'),
            ),
            models.CheckConstraint(
                condition=~Q(type='sea_cage') | Q(latitude__isnull=False, longitude__isnull=False),
                name='chk_sites_sea_cage_location',
                violation_error_message=_('A sea cage site needs latitude and longitude.'),
            ),
            models.CheckConstraint(
                condition=Q(temperature_source='measured') | Q(temperature_source='copernicus', type='sea_cage'),
                name='chk_sites_temperature_source',
                violation_error_message=_('Only a sea cage site can be fed by the open sea’s temperature.'),
            ),
            models.CheckConstraint(condition=Q(sea_depth_m__lte=SEA_DEPTH_MOST), name='chk_sites_sea_depth'),
            models.CheckConstraint(condition=Q(sea_reach_km__gte=1, sea_reach_km__lte=SEA_REACH_MOST), name='chk_sites_sea_reach'),
            models.CheckConstraint(condition=~Q(timezone=''), name='chk_sites_timezone_given'),
            models.CheckConstraint(condition=Q(lice_area='') | Q(lice_area__in=lice.AREAS),
                                   name='chk_sites_lice_area'),
        ]
        indexes = [
            models.Index(fields=['type']),
            models.Index(fields=['status']),
        ]


def zone_of(site):
    """The time zone a farm's day and clock are read in: the site's (every site has one), and for a place without a
    site the company's (settings.COMPANY_TIME_ZONE, core.dates.company_zone), never the server's UTC. Never a browser's
    (the source's dialogs were a day behind east of UTC)."""
    return ZoneInfo(site.timezone) if site is not None else company_zone_info()


class SiteContact(Contact):
    """An operational contact of a site. Source table: farm.site_contacts.

    The source saves the contact list as a full replace (delete all, insert all), so rows have no
    update or soft-delete columns (farm.models.contact.Contact).
    """

    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name='contacts', verbose_name=_('Site'))

    class Meta(Contact.Meta):
        db_table = 'site_contacts'
        verbose_name = _('site contact')
        verbose_name_plural = _('site contacts')
        constraints = [
            models.UniqueConstraint(
                fields=['site'], condition=Q(is_primary=True), name='uq_site_contacts_one_primary',
                violation_error_message=ONE_PRIMARY,
            ),
        ]
