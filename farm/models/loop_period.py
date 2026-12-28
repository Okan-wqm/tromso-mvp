"""Which system a unit was in, and which system a system was nested in, over time (FAC-1, FAC-V1).

`Tank.system` and `System.parent` say what holds NOW; a unit without water of its own reads its system's, so what held on a
past day must be known for that day: read through the link of today, moving a unit moved the water, the medicine
withdrawals, the rations and the growth of every day before the move. A row says "from `valid_from` (empty: always) up
to but not including `valid_to` (empty: still) the unit was in `system` (empty: in none)". The rows of one unit never
overlap and have no gap: one open row, whose system is the unit's own.

A move now is written by the database, whatever changed the link (migration 0079's triggers); a move on an earlier moment
and a correction by farm/loops.py, before the link is. Read through farm/loops.py alone. The rows are no part of a delete
plan (core/softdelete.py): a deleted unit's or system's stay with it, and a system one still names is not hard-deleted.
Every write of a unit's is a write of a withdrawal input (farm/withdrawal_gate.py)."""
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeBoundary, RangeOperators
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from core.models import SealedManager
from core.ranges import InstantRange

from .system import System
from .tank import Tank


def _constraints(name, owner):
    return [
        models.CheckConstraint(condition=Q(valid_from__isnull=True) | Q(valid_to__isnull=True)
                               | Q(valid_to__gt=F('valid_from')), name=f'chk_{name}_period'),
        ExclusionConstraint(name=f'ex_{name}_period',
                            expressions=[(F(owner), RangeOperators.EQUAL),
                                         (InstantRange('valid_from', 'valid_to', RangeBoundary()),
                                          RangeOperators.OVERLAPS)]),
    ]


class Period(models.Model):
    """From when until when a row of either table holds."""

    id = models.BigAutoField(primary_key=True)
    valid_from = models.DateTimeField(_('From'), null=True, blank=True)      # empty: always
    valid_to = models.DateTimeField(_('Until'), null=True, blank=True)       # empty: still

    objects = SealedManager()

    class Meta:
        abstract = True
        default_permissions = ()        # nobody is given it: it is written with the unit or the system


class UnitSystemPeriod(Period):
    """The system a unit was in over a time (the module's rules)."""

    # The columns that say whose row it is and what it was in, by the names both tables are read by (farm/loops.py).
    OWNER, WITHIN = 'unit', 'system'

    unit = models.ForeignKey(Tank, on_delete=models.CASCADE, related_name='system_periods', verbose_name=_('Unit'))
    system = models.ForeignKey(System, null=True, blank=True, on_delete=models.RESTRICT, related_name='unit_periods',
                               verbose_name=_('System'))

    class Meta(Period.Meta):
        db_table = 'unit_system_periods'
        verbose_name = _('system of a unit over time')
        verbose_name_plural = _('systems of units over time')
        constraints = _constraints('unit_system_periods', 'unit')


class SystemParentPeriod(Period):
    """The system a system was nested in over a time (the module's rules)."""

    OWNER, WITHIN = 'system', 'parent'

    system = models.ForeignKey(System, on_delete=models.CASCADE, related_name='parent_periods', verbose_name=_('System'))
    parent = models.ForeignKey(System, null=True, blank=True, on_delete=models.RESTRICT, related_name='child_periods',
                               verbose_name=_('Parent system'))

    class Meta(Period.Meta):
        db_table = 'system_parent_periods'
        verbose_name = _('parent of a system over time')
        verbose_name_plural = _('parents of systems over time')
        constraints = _constraints('system_parent_periods', 'system')
