"""What the monitoring cards store: named, shared wall boards (the units on them and how each card is drawn), and the card
templates with the rules that say which unit's card gets which. A figure, a state, a token or a chart is never stored: a
card is worked out from the other apps' records every time it is asked for (monitoring/read.py). Window places are kept
per device in the browser, not here.

Rules the database can hold are constraints (a board's name unique among live boards, case-insensitively, and not blank;
the modes and the refresh seconds in their ranges; one card per unit per board; a template's layout shape, size and
version; one scope per rule and one live rule per scope; the built-ins unchangeable, by a trigger); the form mirrors them
for friendly messages. That a board holds only live units is not a row fact (liveness is soft-delete state), so it is the
form's choices and the read's live join."""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Case, F, Q, Value, When
from django.db.models.fields.json import KeyTransform
from django.db.models.functions import Cast, Coalesce, Lower
from django.db.models.lookups import Exact, LessThanOrEqual
from django.utils.formats import number_format
from django.utils.translation import gettext, gettext_lazy as _, pgettext_lazy

from core.models import AuditedModel, SealedManager
from farm.models import Species, System, Tank
from farm.models.tank import WaterType

from .cards import builtin, catalogue, slots

BUILTIN_IDS = tuple(builtin.BUILTINS)

SIMPLE, DETAILED = 'simple', 'detailed'
REFRESH_MIN, REFRESH_MAX = 10, 600
# A board's screen and how far it is read from (frontend-redesign CONSENSUS §9): a typed diagonal and distance in these
# ranges (a phone is no wall; a wall is not read from farther than across a hall).
SCREEN_INCHES = (Decimal('10'), Decimal('150'))
DISTANCE_M = (Decimal('0.5'), Decimal('20'))


class WallScreen(models.TextChoices):
    """The standard screens a wall board is shown on (owner, 2026-11-21 and 22: chosen from presets): the value is the
    diagonal in inches. The resolution in the name only names the model: the wall reads the screen's own size."""
    IN24 = '24', _('24″ monitor, 1920 × 1080')
    IN27 = '27', _('27″ monitor, 2560 × 1440')
    IN32 = '32', _('32″ monitor, 3840 × 2160')
    IN34 = '34', _('34″ ultrawide monitor, 3440 × 1440')
    IN49 = '49', _('49″ ultrawide monitor, 5120 × 1440')
    TV55 = '55', _('55″ TV, 3840 × 2160')
    TV65 = '65', _('65″ TV, 3840 × 2160')
    OTHER = 'other', _('Another screen: type its diagonal')


# The size in px of each standard screen, for the board's form (monitoring/cards/slots.py reach: whether its distance can
# be met at all); the wall itself reads the screen's own size. Another screen's resolution is not known: it is taken as
# 16:9 Full HD, the commonest, and the answer depends on its shape far more than on its px (the legible unit and the
# room grow together with the px). A screen of another shape still gets the most legible wall it can (slots.py).
SCREEN_PX = {WallScreen.IN24: (1920, 1080), WallScreen.IN27: (2560, 1440), WallScreen.IN32: (3840, 2160),
             WallScreen.IN34: (3440, 1440), WallScreen.IN49: (5120, 1440), WallScreen.TV55: (3840, 2160),
             WallScreen.TV65: (3840, 2160), WallScreen.OTHER: (1920, 1080)}


class CardWidth(models.IntegerChoices):
    """How wide a board's cards are at the least (the CSS --card-min of the wall): a board arranges a wall, so its width
    is the board's, never a template's."""
    COMPACT = 1, _('Compact')
    AUTO = 2, _('Automatic')
    COMFORTABLE = 3, _('Comfortable')


class CardMode(models.TextChoices):
    SIMPLE = SIMPLE, _('Simple')
    DETAILED = DETAILED, _('Detailed')


class MonitorBoard(AuditedModel):
    """A named wall screen shared by everyone who may read the Monitoring page: which units it shows and how each card is
    drawn. Deleting one is an ordinary soft delete (nothing depends on it); restoring brings its units back."""

    name = models.CharField(_('Name'), max_length=100)
    description = models.CharField(_('Description'), max_length=300, blank=True, default='')
    default_mode = models.CharField(_('Cards are'), max_length=10, choices=CardMode.choices, default=SIMPLE)
    # Empty: the system's own interval (settings.MONITOR_POLL_SECONDS).
    refresh_seconds = models.PositiveSmallIntegerField(
        _('Refresh every (seconds)'), null=True, blank=True,
        validators=[MinValueValidator(REFRESH_MIN), MaxValueValidator(REFRESH_MAX)])
    # The template of a card no rule names (below the rules: as default_mode was); empty: the global rule's.
    default_template = models.ForeignKey('CardTemplate', null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name='default_for_boards', verbose_name=_('Cards are drawn with'))
    card_width = models.PositiveSmallIntegerField(_('Card width'), choices=CardWidth.choices, default=CardWidth.AUTO)
    # Where the wall is shown and from how far it is read: with both, a wall of fitted cards never sets its type smaller
    # than can be read from there (monitoring/cards/slots.py legible_unit; frontend/wall.ts) and turns pages instead.
    screen = models.CharField(_('Screen'), max_length=8, choices=WallScreen.choices, blank=True, default='')
    screen_inches = models.DecimalField(_('Screen diagonal (inches)'), max_digits=4, decimal_places=1, null=True,
                                        blank=True, validators=[MinValueValidator(SCREEN_INCHES[0]),
                                                                MaxValueValidator(SCREEN_INCHES[1])])
    distance_m = models.DecimalField(_('Read from (m)'), max_digits=4, decimal_places=1, null=True, blank=True,
                                     validators=[MinValueValidator(DISTANCE_M[0]), MaxValueValidator(DISTANCE_M[1])])

    class Meta:
        db_table = 'monitor_boards'
        ordering = ['name']
        verbose_name = _('monitoring board')
        verbose_name_plural = _('monitoring boards')
        constraints = [
            models.UniqueConstraint(Lower('name'), condition=Q(is_deleted=False), name='uq_monitor_boards_name_live',
                                    violation_error_message=_('Another monitoring board already has this name.')),
            models.CheckConstraint(condition=~Q(name=''), name='chk_monitor_boards_name',
                                   violation_error_message=_('Give the board a name.')),
            models.CheckConstraint(condition=Q(default_mode__in=CardMode.values), name='chk_monitor_boards_mode'),
            models.CheckConstraint(
                condition=Q(refresh_seconds__isnull=True) | Q(refresh_seconds__gte=REFRESH_MIN, refresh_seconds__lte=REFRESH_MAX),
                name='chk_monitor_boards_refresh',
                violation_error_message=_('Refresh between 10 and 600 seconds, or leave it empty.')),
            models.CheckConstraint(condition=Q(card_width__in=CardWidth.values), name='chk_monitor_boards_card_width'),
            # no screen and no diagonal; a preset and its own diagonal; another screen and a diagonal in range
            models.CheckConstraint(
                condition=Q(screen='', screen_inches__isnull=True)
                | Q(screen=WallScreen.OTHER, screen_inches__isnull=False, screen_inches__gte=SCREEN_INCHES[0],
                    screen_inches__lte=SCREEN_INCHES[1])
                | Q(*[Q(screen=preset, screen_inches__isnull=False, screen_inches=Decimal(preset)) for preset in WallScreen.values
                      if preset != WallScreen.OTHER], _connector=Q.OR),
                name='chk_monitor_boards_screen',
                violation_error_message=_('Choose a screen, or another screen with its diagonal between 10 and 150 inches.')),
            models.CheckConstraint(
                condition=Q(distance_m__isnull=True) | Q(distance_m__gte=DISTANCE_M[0], distance_m__lte=DISTANCE_M[1]),
                name='chk_monitor_boards_distance',
                violation_error_message=_('Read from between 0.5 and 20 m, or leave it empty.')),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        """A preset is its own diagonal; another screen needs one; no screen has none. A screen and a distance at which
        not even one card a page can be read are refused, with the farthest distance that works (review round 2, B3)."""
        super().clean()
        if self.screen and self.screen != WallScreen.OTHER:
            self.screen_inches = Decimal(self.screen)
        elif not self.screen:
            self.screen_inches = None
        elif self.screen_inches is None:
            raise ValidationError({'screen_inches': _('Type the diagonal of the screen, in inches.')})
        found = self.reach()
        if found is not None and found.per_page == 0:
            raise ValidationError({'distance_m': _('Not one card a page can be read from %(distance)s m on this screen: '
                                                   'read it from %(farthest)s m or nearer, or choose a larger screen.') % {
                'distance': number_format(self.distance_m, 1), 'farthest': number_format(found.farthest, 1)}})

    def reach(self):
        """What its wall can be on its screen at its distance (monitoring/cards/slots.py Reach), for the cards its own
        template draws (a fitted one's measure; the Small card's otherwise, the densest wall); None unless it says both."""
        if not self.legible or self.screen not in SCREEN_PX:
            return None
        template = self.default_template if self.default_template_id else None
        measure = (template.measure if template is not None else None) or builtin.SMALL_MEASURE
        return slots.reach(float(self.screen_inches), float(self.distance_m), *SCREEN_PX[self.screen], *measure)

    @property
    def legible(self):
        """Whether its walls size their type for their distance: a screen and a distance are both set."""
        return self.screen_inches is not None and self.distance_m is not None

    @property
    def seconds(self):
        """The interval of its screens: its own, else the system's."""
        return self.refresh_seconds or settings.MONITOR_POLL_SECONDS


class MonitorBoardUnit(models.Model):
    """One card of a board: a unit and how that card is drawn ('' inherits the board's). A row of the board's Units list,
    saved as a whole list (core.crud.RowList), so it has no update or soft-delete columns. There is no position: cards go
    in the farm's one order (site, department, code). A soft-deleted unit keeps its row (a configuration, not history): its
    card is hidden while it is deleted and back when it is restored; saving the board's list drops the row."""

    board = models.ForeignKey(MonitorBoard, on_delete=models.CASCADE, related_name='rows', verbose_name=_('Board'))
    unit = models.ForeignKey(Tank, on_delete=models.CASCADE, related_name='monitor_rows', verbose_name=_('Unit'))
    mode = models.CharField(_('Card'), max_length=10, choices=CardMode.choices, blank=True, default='')
    # This card's template, above every rule (the person arranging this wall); empty: the rules decide. A plain row: it
    # keeps its pointer when the template is deleted (the resolver reads live templates only).
    template = models.ForeignKey('CardTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='board_rows',
                                 verbose_name=_('Template'))
    created_at = models.DateTimeField(_('Created at'), auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+', verbose_name=_('Created by'))

    objects = SealedManager()

    class Meta:
        db_table = 'monitor_board_units'
        ordering = ['unit__code']
        verbose_name = _('card of a monitoring board')
        verbose_name_plural = _('cards of a monitoring board')
        constraints = [
            models.UniqueConstraint(fields=['board', 'unit'], name='uq_monitor_board_units_unit',
                                    violation_error_message=_('One card per unit.')),
            models.CheckConstraint(condition=Q(mode__in=['', *CardMode.values]), name='chk_monitor_board_units_mode'),
        ]

    def __str__(self):
        return f'{self.unit.code}: {self.get_mode_display() or "-"}'


# ---- card templates ------------------------------------------------------------------------------------------------
def _json_type(expression):
    return models.Func(expression, function='jsonb_typeof', output_field=models.CharField())


_WIDGETS = KeyTransform('widgets', 'layout')
_IS_ARRAY = Exact(Coalesce(_json_type(_WIDGETS), Value('')), Value('array'))


class CardTemplate(AuditedModel):
    """A named layout of widgets for a monitoring card (monitoring/cards/: the catalogue, the validator). The frame of a
    card (unit, state, reasons, withdrawal, basis, flip link) is not here: a template cannot hide it. Four are built in
    (monitoring/cards/builtin.py): never changed or deleted by any writer (a trigger, migration 0002), copied to make
    one's own. A template with a measure is FITTED: its card is drawn at the size of its cell (catalogue.MEASURE_W).

    What the database holds (a hand edit cannot pass it): a live name, unique in any case; the layout's version one the
    code knows and stamped in the layout too; the layout an object whose widgets are a list of at most 40, in at most 32
    KB; a template not flipping to itself; a measure whole or absent and in its range; only the four built-ins built
    in, never deleted. Everything that needs the
    catalogue (places, sizes, overlaps, bindings, options) is the validator's, once."""

    name = models.CharField(_('Name'), max_length=100)
    description = models.CharField(_('Description'), max_length=300, blank=True, default='')
    is_builtin = models.BooleanField(_('Built in'), default=False, editable=False)
    schema_version = models.PositiveSmallIntegerField(_('Layout version'), default=catalogue.SCHEMA_VERSION,
                                                      editable=False)
    layout = models.JSONField(_('Layout'))
    # The template the card's flip link shows (Simple flips to Detailed and back); empty: no flip link.
    expanded = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='expanded_by',
                                 verbose_name=_('Flip link shows'))
    # A FITTED template's measure: its card's width and height in the card's own unit (monitoring/cards/catalogue.py
    # MEASURE_W, MEASURE_H). Both empty: the card flows down the page as cards always did.
    measure_w = models.PositiveSmallIntegerField(
        _('Card width (units)'), null=True, blank=True,
        validators=[MinValueValidator(catalogue.MEASURE_W[0]), MaxValueValidator(catalogue.MEASURE_W[1])])
    measure_h = models.PositiveSmallIntegerField(
        _('Card height (units)'), null=True, blank=True,
        validators=[MinValueValidator(catalogue.MEASURE_H[0]), MaxValueValidator(catalogue.MEASURE_H[1])])

    class Meta:
        db_table = 'monitor_card_templates'
        ordering = ['name']
        verbose_name = _('card template')
        verbose_name_plural = _('card templates')
        constraints = [
            models.UniqueConstraint(Lower('name'), condition=Q(is_deleted=False),
                                    name='uq_monitor_card_templates_name_live',
                                    violation_error_message=_('Another card template already has this name.')),
            models.CheckConstraint(condition=~Q(name=''), name='chk_monitor_card_templates_name',
                                   violation_error_message=_('Give the template a name.')),
            models.CheckConstraint(condition=Q(schema_version__gte=1, schema_version__lte=catalogue.SCHEMA_VERSION),
                                   name='chk_monitor_card_templates_schema'),
            models.CheckConstraint(condition=Exact(_json_type(F('layout')), Value('object')),
                                   name='chk_monitor_card_templates_object'),
            models.CheckConstraint(condition=_IS_ARRAY, name='chk_monitor_card_templates_widgets'),
            models.CheckConstraint(
                condition=LessThanOrEqual(Case(When(_IS_ARRAY, then=models.Func(
                    _WIDGETS, function='jsonb_array_length', output_field=models.IntegerField())),
                    default=Value(0)), Value(catalogue.MAX_WIDGETS)),
                name='chk_monitor_card_templates_count'),
            models.CheckConstraint(
                condition=LessThanOrEqual(models.Func(Cast('layout', models.TextField()), function='octet_length',
                                                      output_field=models.IntegerField()), Value(catalogue.MAX_BYTES)),
                name='chk_monitor_card_templates_bytes'),
            models.CheckConstraint(
                condition=Exact(Coalesce(KeyTransform('schema', 'layout'),
                                         models.Func(Value(-1), function='to_jsonb', output_field=models.JSONField())),
                                models.Func(F('schema_version'), function='to_jsonb', output_field=models.JSONField())),
                name='chk_monitor_card_templates_stamp'),
            models.CheckConstraint(condition=~Q(expanded=F('id')), name='chk_monitor_card_templates_expanded',
                                   violation_error_message=_('A template cannot flip to itself.')),
            models.CheckConstraint(condition=Q(is_builtin=False) | Q(id__in=BUILTIN_IDS, is_deleted=False),
                                   name='chk_monitor_card_templates_builtin'),
            models.CheckConstraint(
                # (said with IS NOT NULL: a range test of a NULL is unknown, and a CHECK lets the unknown pass)
                condition=Q(measure_w__isnull=True, measure_h__isnull=True)
                | Q(measure_w__isnull=False, measure_h__isnull=False, measure_w__range=catalogue.MEASURE_W,
                    measure_h__range=catalogue.MEASURE_H),
                name='chk_monitor_card_templates_measure',
                violation_error_message=_('A fitted card needs both its width (12 to 64 units) and its height (6 to 64 '
                                          'units); leave both empty for a card that flows.')),
        ]

    @property
    def measure(self):
        """(width, height) of a fitted template's card in card units, else None."""
        return (self.measure_w, self.measure_h) if self.measure_w and self.measure_h else None

    def __str__(self):
        return self.shown_name

    @property
    def shown_name(self):
        """A built-in's name in the person's language (it is a msgid); one's own as it was typed."""
        return gettext(self.name) if self.is_builtin else self.name

    def delete_blockers(self):
        if self.is_builtin:
            return [gettext('A built-in template is never deleted; copy it to make one of your own.')]
        if self.assignments.filter(**GLOBAL_SCOPE).exists():
            return [gettext('Every unit no other rule names gets this template: give the global rule another '
                            'template first.')]
        return []


SCOPES = ('unit', 'system', 'system_type', 'species', 'kind')
GLOBAL_SCOPE = {f'{scope}__isnull': True for scope in SCOPES}


class CardTemplateAssignment(AuditedModel):
    """Which template a unit's card gets: a rule for one scope (a unit, a system, a system type, a species or a unit
    kind) or, with none, every unit (the one global rule). Resolution (monitoring/cards/resolve.py): the board's row,
    then unit, system, system type, species, kind, then the board's default, then the global rule.

    The database holds one scope per rule, one live rule per scope (the global one too: NULLs count as equal), and the
    system type and kind among the farm's. A rule of a deleted unit, system or species stays (DO_NOTHING, as a feeding
    protocol's assignment) and counts again when it is restored; deleting its template deletes it."""

    template = models.ForeignKey(CardTemplate, on_delete=models.CASCADE, related_name='assignments',
                                 verbose_name=_('Template'))
    unit = models.ForeignKey(Tank, null=True, blank=True, on_delete=models.DO_NOTHING, related_name='card_assignments',
                             verbose_name=_('Unit'))
    system = models.ForeignKey(System, null=True, blank=True, on_delete=models.DO_NOTHING,
                               related_name='card_assignments', verbose_name=_('System'))
    system_type = models.CharField(_('System type'), max_length=20, null=True, blank=True, choices=System.Type.choices)
    species = models.ForeignKey(Species, null=True, blank=True, on_delete=models.DO_NOTHING,
                                related_name='card_assignments', verbose_name=pgettext_lazy('singular', 'Species'))
    kind = models.CharField(_('Unit kind'), max_length=10, null=True, blank=True, choices=Tank.Kind.choices)

    class Meta:
        db_table = 'monitor_card_assignments'
        ordering = ['created_at']
        verbose_name = _('card template rule')
        verbose_name_plural = _('card template rules')
        constraints = [
            models.CheckConstraint(
                condition=LessThanOrEqual(models.Func(*(F(scope) for scope in SCOPES), function='num_nonnulls',
                                                      output_field=models.IntegerField()), Value(1)),
                name='chk_monitor_card_assignments_one_scope',
                violation_error_message=_('A rule is for one unit, system, system type, species or kind, or for '
                                          'every unit.')),
            models.UniqueConstraint(fields=list(SCOPES), condition=Q(is_deleted=False), nulls_distinct=False,
                                    name='uq_monitor_card_assignments_scope',
                                    violation_error_message=_('There is already a rule for this.')),
            models.CheckConstraint(condition=Q(system_type__isnull=True) | Q(system_type__in=System.Type.values),
                                   name='chk_monitor_card_assignments_system_type'),
            models.CheckConstraint(condition=Q(kind__isnull=True) | Q(kind__in=Tank.Kind.values),
                                   name='chk_monitor_card_assignments_kind'),
        ]

    def __str__(self):
        return f'{self.scope_label}: {self.template}'

    @property
    def is_global(self):
        return (self.unit_id, self.system_id, self.system_type, self.species_id, self.kind) == (None,) * 5

    @property
    def scope_label(self):
        """What the rule is for, in the person's language."""
        if self.unit_id:
            return self.unit.code
        if self.system_id:
            return str(self.system)
        if self.system_type:
            return str(self.get_system_type_display())
        if self.species_id:
            return str(self.species)
        if self.kind:
            return str(self.get_kind_display())
        return gettext('Every unit')

    def delete_blockers(self):
        if self.is_global:
            return [gettext('The global rule is never deleted: every unit must get a template. Change its template '
                            'instead.')]
        return []


# How narrow a pH window's scale may be and where it may lie: the refusal of nonsense, never a value in force.
PH_SCALE_BOUNDS = (0, 14)
PH_SCALE_SPAN = Decimal('0.5')


class PhWindowScale(AuditedModel):
    """The scale of the pH window on a monitoring card (monitoring/cards/render.py ph_window), one row per water type
    (farm.models.tank.WaterType, the class a unit's water has: a fresh-water loop run near pH 6.3 and a sea cage at 8.1
    do not read well on one scale). The farm's reference data (owner decision 15, 2026-11-16), seeded by migration 0007
    with the 6.4 to 8.6 the code held; changed, never added or deleted. A pH beyond the scale is marked as off it,
    never drawn on its end. Read once for a wall (monitoring/read.py ph_scales)."""

    water_type = models.CharField(_('Water type'), max_length=20, choices=WaterType.choices, editable=False)
    ph_low = models.DecimalField(_('From pH'), max_digits=3, decimal_places=1)
    ph_high = models.DecimalField(_('To pH'), max_digits=3, decimal_places=1)

    class Meta:
        db_table = 'monitor_ph_window_scales'
        ordering = ['water_type']
        verbose_name = _('pH window scale')
        verbose_name_plural = _('pH window scales')
        constraints = [
            models.UniqueConstraint(fields=['water_type'], name='uq_monitor_ph_window_scales_water'),
            models.CheckConstraint(condition=Q(water_type__in=WaterType.values),
                                   name='chk_monitor_ph_window_scales_water'),
            models.CheckConstraint(condition=Q(ph_low__gte=PH_SCALE_BOUNDS[0], ph_high__lte=PH_SCALE_BOUNDS[1]),
                                   name='chk_monitor_ph_window_scales_range',
                                   violation_error_message=_('A pH lies between 0 and 14.')),
            models.CheckConstraint(condition=Q(ph_high__gte=F('ph_low') + Value(PH_SCALE_SPAN)),
                                   name='chk_monitor_ph_window_scales_span',
                                   violation_error_message=_('The scale must span at least half a pH unit, from the '
                                                             'lower end to the higher.')),
            models.CheckConstraint(condition=Q(is_deleted=False), name='chk_monitor_ph_window_scales_kept'),
        ]

    def __str__(self):
        return str(self.get_water_type_display())
