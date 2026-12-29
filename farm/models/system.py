from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Count, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_lazy as _

from core.models import AuditedModel, CodedMixin, TreeMixin, in_tree_order

from .production_department import ProductionDepartment
from .site import Site, zone_of


class WaterFlow(models.TextChoices):
    """How the water of a hatchery's, a nursery's or an "other" system's units flows (the owner, 2026-11-30): such a
    system may be a loop (RAS) or flow-through, where the water comes in, may pass the oxygenator, goes through the
    tank and leaves, never coming back. Every other type says it by its name (`water_layout`)."""
    NOT_STATED = '', _('Not stated')
    RECIRCULATING = 'recirculating', _('Recirculating')
    FLOW_THROUGH = 'flow_through', _('Flow-through')


class System(CodedMixin, TreeMixin, AuditedModel):
    """A production system of a site: a RAS, a pond, a cage line, a hatchery. Source table: farm.systems.

    Differences from the source: the production department must be on the system's site and a parent system
    on the same site and not below the system itself (the source checked this on create only, and
    update could break it); the units in it (Tank) must be of its production department when it has
    one, so it cannot be moved to another while units of another are in it; no second status flag
    `isActive`; no hand-typed tank count (it would drift from the real units: the list counts them);
    volumes cannot be negative."""

    class Type(models.TextChoices):
        RAS = 'ras', _('RAS (recirculating)')
        FLOW_THROUGH = 'flow_through', _('Flow-through')
        POND = 'pond', _('Pond')
        CAGE = 'cage', _('Cage')
        RACEWAY = 'raceway', _('Raceway')
        HATCHERY = 'hatchery', _('Hatchery')
        NURSERY = 'nursery', _('Nursery')
        BIOFLOC = 'biofloc', _('Biofloc')
        AQUAPONICS = 'aquaponics', _('Aquaponics')
        OTHER = 'other', _('Other')

    WaterFlow = WaterFlow

    class Layout(models.TextChoices):
        """The water layout of a system's units, what the water's rules read (`water_layout`): recirculating; flow-through,
        one intake water passing each tank once; separate water bodies (cages, ponds, raceways); or not stated."""
        NOT_STATED = '', _('Not stated')
        RECIRCULATING = 'recirculating', _('Recirculating')
        FLOW_THROUGH = 'flow_through', _('Flow-through')
        SEPARATE = 'separate', _('Separate water')

    class Status(models.TextChoices):
        OPERATIONAL = 'operational', _('Operational')
        MAINTENANCE = 'maintenance', _('Maintenance')
        OFFLINE = 'offline', _('Offline')
        CONSTRUCTION = 'construction', _('Construction')

    # What deleting a record does to the records that point at it is read from these links
    # (core.softdelete): a deleted site takes its systems with it, a deleted system the systems
    # nested under it, and a deleted production department leaves its systems in place without one.
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name='systems', verbose_name=_('Site'))
    production_department = models.ForeignKey(
        ProductionDepartment, null=True, blank=True, on_delete=models.SET_NULL, related_name='systems',
        verbose_name=_('Production department'),
    )
    parent = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.CASCADE, related_name='children',
        verbose_name=_('Parent system'),
    )
    name = models.CharField(_('Name'), max_length=100)
    code = models.CharField(_('Code'), max_length=20)
    type = models.CharField(_('Type'), max_length=20, choices=Type.choices, default=Type.OTHER)
    water_flow = models.CharField(
        _('Water flow'), max_length=20, choices=WaterFlow.choices, blank=True, default=WaterFlow.NOT_STATED,
        help_text=_('Whether the water of its units comes back to them (recirculating) or passes each tank once and '
                    'leaves (flow-through). It decides whether a salinity measured in the system counts for its units '
                    'and whether salt added to one unit reaches the others, so their oxygen in its other unit is worked '
                    'out with the right salinity. Not stated: salt counts as reaching every unit, and no salinity of '
                    'the system counts for them.'),
    )
    status = models.CharField(_('Status'), max_length=20, choices=Status.choices, default=Status.OPERATIONAL)
    description = models.CharField(_('Description'), max_length=1000, blank=True)
    total_volume_m3 = models.DecimalField(
        _('Total volume (m³)'), max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )
    max_biomass_kg = models.DecimalField(
        _('Max biomass (kg)'), max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )

    class Meta:
        db_table = 'systems'
        ordering = ['name']
        verbose_name = _('system')
        verbose_name_plural = _('systems')
        constraints = [
            models.UniqueConstraint(
                fields=['site', 'code'], condition=Q(is_deleted=False), name='uq_systems_site_code_live',
                violation_error_message=_('This site already has a system with this code.'),
            ),
            models.CheckConstraint(
                condition=Q(total_volume_m3__isnull=True) | Q(total_volume_m3__gte=0),
                name='chk_systems_total_volume', violation_error_message=_('The volume cannot be negative.'),
            ),
            models.CheckConstraint(
                condition=Q(max_biomass_kg__isnull=True) | Q(max_biomass_kg__gte=0),
                name='chk_systems_max_biomass', violation_error_message=_('The biomass cannot be negative.'),
            ),
            models.CheckConstraint(
                condition=Q(water_flow__in=WaterFlow.values), name='chk_systems_water_flow',
                violation_error_message=_('Choose how the water flows.'),
            ),
            models.CheckConstraint(
                condition=Q(parent__isnull=True) | ~Q(parent=F('id')),
                name='chk_systems_not_its_own_parent',
                violation_error_message=_('A system cannot be its own parent.'),
            ),
        ]
        indexes = [models.Index(fields=['type']), models.Index(fields=['status'])]

    # The water layout of a system's units, THE one place the water's rules learn it (review 3 of water-owner-keys, R3-3;
    # the owner's answers of 2026-11-30): the type says it where it means it, recirculating (RAS, biofloc, aquaponics),
    # flow-through (one intake water passing each tank once and leaving) or separate water bodies (cages, ponds,
    # raceways); a hatchery, a nursery or "other" is recirculating or flow-through, so its `water_flow` says it, or it is
    # not stated. Nothing else switches on the type for the water (farm/tests/test_system_salinity.py, the guard).
    RECIRCULATING_TYPES = (Type.RAS, Type.BIOFLOC, Type.AQUAPONICS)
    FLOW_THROUGH_TYPES = (Type.FLOW_THROUGH,)
    SEPARATE_BODY_TYPES = (Type.CAGE, Type.POND, Type.RACEWAY)
    SEPARATE_WATER_TYPES = (*FLOW_THROUGH_TYPES, *SEPARATE_BODY_TYPES)
    FLOW_STATED_TYPES = (Type.HATCHERY, Type.NURSERY, Type.OTHER)
    FLOW_LAYOUT = {WaterFlow.RECIRCULATING: Layout.RECIRCULATING, WaterFlow.FLOW_THROUGH: Layout.FLOW_THROUGH}

    @property
    def water_layout(self):
        """Recirculating, flow-through, separate water bodies, or not stated (`Layout`): by the type, else by
        `water_flow`."""
        if self.type in self.RECIRCULATING_TYPES:
            return self.Layout.RECIRCULATING
        if self.type in self.FLOW_THROUGH_TYPES:
            return self.Layout.FLOW_THROUGH
        if self.type in self.SEPARATE_BODY_TYPES:
            return self.Layout.SEPARATE
        return self.FLOW_LAYOUT.get(self.water_flow, self.Layout.NOT_STATED)

    @classmethod
    def separate_water(cls, prefix=''):
        """The Q of the systems whose units each have their own water for salt (`salt_reaches_all` False: flow-through or
        separate water bodies), through `prefix` (e.g. 'system__'): the database's form of the same rule."""
        return (Q(**{f'{prefix}type__in': cls.SEPARATE_WATER_TYPES})
                | Q(**{f'{prefix}type__in': cls.FLOW_STATED_TYPES, f'{prefix}water_flow': cls.WaterFlow.FLOW_THROUGH}))

    @classmethod
    def asks_water_flow(cls, system_type):
        """Whether a system of `system_type` states its water flow (`water_flow`): its type leaves it open (the form)."""
        return system_type in cls.FLOW_STATED_TYPES

    @classmethod
    def flow_unstated(cls):
        """The Q of the systems whose type leaves the water flow open and none is stated (`water_flow_unstated`)."""
        return Q(type__in=cls.FLOW_STATED_TYPES, water_flow=WaterFlow.NOT_STATED)

    @property
    def water_flow_unstated(self):
        """Whether its type leaves the water flow open and none is stated: the system list asks to state it."""
        return self.asks_water_flow(self.type) and not self.water_flow

    @property
    def salt_reaches_all(self):
        """Whether salt added to one of its units counts as in all of them: but where each tank has its own water,
        flow-through or separate water bodies (not stated: yes, the safe side, no salinity of 0 is assumed beside salt;
        farm/water/read.py `one_water`)."""
        return self.water_layout not in (self.Layout.FLOW_THROUGH, self.Layout.SEPARATE)

    @property
    def salinity_serves_all(self):
        """Whether a salinity measured in its water (its loop point, its probes) is the water of a unit salt was added
        to: in recirculating water only, where the salt reaches the loop (and then only where every counted unit is
        salted: `Context.salinity_serves`); not stated: no, the safe side."""
        return self.water_layout == self.Layout.RECIRCULATING

    @property
    def salinity_serves_unsalted(self):
        """Whether a salinity measured in its water (its loop point, its probes) is the water of a unit with no salt
        added (the owner, 2026-11-30: "in normal flow-through systems or in RAS there is one salinity sensor, it is the
        system's salinity"): recirculating or flow-through water; never separate water bodies (a cage's, a pond's, a
        raceway's salinity is its own, typed or measured there); not stated: no, the safe side."""
        return self.water_layout in (self.Layout.RECIRCULATING, self.Layout.FLOW_THROUGH)

    def clean(self):
        super().clean()
        if not self.asks_water_flow(self.type):
            self.water_flow = self.WaterFlow.NOT_STATED          # its type says it (`water_layout`)
        errors = {}
        if self.production_department_id and self.site_id and self.production_department.site_id != self.site_id:
            errors['production_department'] = _('The production department belongs to another site.')
        if self.parent_id:
            if self.parent_id == self.pk:
                errors['parent'] = _('A system cannot be its own parent.')
            elif self.site_id and self.parent.site_id != self.site_id:
                errors['parent'] = _('The parent system belongs to another site.')
            elif self.nested_under_itself():
                errors['parent'] = _('The parent system is nested under this system.')
        was = None if self._state.adding else (type(self).all_objects.filter(pk=self.pk)
                                               .values_list('parent_id', flat=True).first())
        if not self._state.adding and 'parent' not in errors and self.parent_id != was:
            from .. import placements
            # the database's own rule (experiments 0004): nothing booked is moved, nor put under what is booked
            day = max(filter(None, (placements.booked_until([self.pk], below=True),
                                    placements.booked_until([was, self.parent_id]))), default=None)
            if day is not None:
                errors['parent'] = ValidationError(
                    _('This system, one above it or one below it is booked to an experiment until %(day)s: its place among '
                      'the systems changes after that day.'), params={'day': date_format(day, 'DATE_FORMAT')})
        if self.production_department_id and not self._state.adding:
            elsewhere = self.tanks.exclude(production_department_id=self.production_department_id)
            if elsewhere and 'production_department' not in errors:
                errors['production_department'] = ValidationError(
                    _('Units of another production department are in it: %(units)s. Take them out of the system '
                      'first.'), params={'units': ', '.join(str(unit) for unit in elsewhere)})
        if errors:
            raise ValidationError(errors)

    # How a changed parent was entered (farm.loops.Move, from the form), as a unit's system is (Tank). None: moved now.
    loop_move = None

    def save(self, *args, **kwargs):
        """With what it was nested in over time (farm/loops.py): another parent is a move now, which the database writes,
        unless the form said otherwise."""
        stored = None if self._state.adding else type(self).all_objects.filter(pk=self.pk).values('parent_id').first()
        if stored is None or stored['parent_id'] == self.parent_id:
            super().save(*args, **kwargs)
            return
        from .. import loops
        with transaction.atomic():
            loops.write(self, zone_of(self.site))
            super().save(*args, **kwargs)

    def left(self):
        """{unit id: [(first day, last day)]}: the units that were in it and are in it no more, on the days they were, by its
        site's clock (farm/loops.py): their water of those days is read from it still."""
        from .. import loops
        zone, now = zone_of(self.site), set(self.tanks(manager='all_objects').values_list('pk', flat=True))
        return {unit_id: [(stay.since.astimezone(zone).date() if stay.since else date.min,
                           stay.until.astimezone(zone).date() if stay.until else date.max) for stay in stays]
                for unit_id, stays in loops.stays_in([self.pk]).items() if unit_id not in now}

    def withdrawal_blockers(self):
        """Why the system is not deleted or restored now: its loop's samples count for the units in it without their own,
        and for those that were in it on the days they were (`left`), so a withdrawal that holds fish ever in them waits
        (farm.health.withdrawal.held_reached; the withdrawal gate's rule, farm/apps.py)."""
        from ..health.withdrawal import held_reached
        return held_reached(self.tanks(manager='all_objects').values_list('pk', flat=True), left=self.left())

    def _lived_in(self):
        """Whether fish on the farm now lived in a unit while it was in the system (`left`)."""
        from ..stock.read import Presence, present
        left = self.left()
        if not left:
            return False
        presence = Presence.of_units(left)
        batches = {batch_id for unit_id, days in left.items() for first, last in days
                   for batch_id in presence.batches.get(unit_id, ())
                   if presence.during_between(unit_id, batch_id, max(first, date.min + timedelta(days=1)), last)}
        return present('batch_id', batch_id__in=batches).exists()

    def delete_blockers(self):
        """Fish in its units, fish that lived in units it had before, and a withdrawal (`withdrawal_blockers`). A delete
        takes its units out of it (their link is SET_NULL: core.softdelete), and its loop point and probes, whose water a
        unit without a sample of its own reads, on the days it was in it, out of sight: never under live fish (behaviour
        catalogue 2-G9), nor out of the days behind them (FAC-1). A loop nested in it is asked the same, as the delete
        takes it along. The units are neither named nor counted: the plan is read as the system, and a unit of a
        confidential experiment is not told about (core.softdelete._hide)."""
        from ..stock.read import present
        reasons = []
        if present('unit_id', unit_id__in=self.tanks.values('pk')).exists():
            reasons.append(gettext('Units in it hold fish: move or harvest them first, or take those units out of the '
                                   'system.'))
        elif self._lived_in():
            reasons.append(gettext('Fish on the farm lived in units of this system before those were moved out of it: the '
                                   'water of that time is read from it. Set its status to Offline instead.'))
        return [*reasons, *self.withdrawal_blockers()]

    @classmethod
    def in_tree_order(cls, wanted=None):
        """The live systems, site by site, each followed by the systems nested under it, with the number
        of live units in each (`units`)."""
        Tank = cls._meta.get_field('tanks').related_model
        records = (cls.objects.select_related('site', 'production_department', 'parent')
                   # the units the person may see (core.sealing), never a count through a join
                   .annotate(units=Coalesce(Subquery(Tank.objects.filter(system=OuterRef('pk')).order_by()
                                                     .values('system').annotate(n=Count('pk')).values('n')), 0))
                   .order_by('site__name', 'name'))
        return in_tree_order(records, wanted)
