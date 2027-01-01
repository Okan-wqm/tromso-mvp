"""What is wrong with an experiment's design, in one list: `problems(experiment)` gives the findings the Start dialog, the
overview page and `manage.py check_experiments` show. An error blocks Start; a warning is shown and the person goes on
by acknowledging the warnings they were shown (their fingerprint, as the handling check's). The findings are derived on
read from the stored design: nothing about them is stored.

`CHECKS` is the list of checks, each a function of the loaded `Design` giving findings; the other areas of the plan
(permits, welfare) append theirs, so a permit can block Start without this module knowing it."""
import hashlib
from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import BooleanField, ExpressionWrapper
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from farm.feeding.read import measured_on, tables as protocol_tables
from farm.models import Batch, ProtocolAssignment
from farm.models.feeding_protocol import ProtocolStatus
from farm.stock.dates import site_earliest, too_old
from farm.stock.read import Presence

from . import sealing
from .models import (
    AllocationMethod, Experiment, ExperimentGroup, Factor, FactorKind, GroupLevel, Level, Member, Replicate, ReplicateUnit,
    Status,
)

ERROR, WARNING = 'error', 'warning'


@dataclass(frozen=True)
class Finding:
    """One thing about the design: its level, a code that names the rule, the text in the reader's language, and what
    it is about (a group, a factor) so that two findings of one rule stay two."""
    level: str
    code: str
    text: str
    about: str = ''

    def key(self):
        """What the person saw, as text that does not depend on their language."""
        return f'{self.code}:{self.about}'


@dataclass
class Assessment:
    """The findings of an experiment, as the Start dialog carries them: the warnings' fingerprint is what the
    acknowledgement box holds, so a start whose warnings changed meanwhile is asked again
    (farm.handling.check.require_acknowledged)."""
    findings: list = field(default_factory=list)

    @property
    def errors(self):
        return [finding for finding in self.findings if finding.level == ERROR]

    @property
    def warnings(self):
        return [finding for finding in self.findings if finding.level == WARNING]

    @property
    def fingerprint(self):
        """The warnings as the acknowledgement box carries them; '' when there are none."""
        if not self.warnings:
            return ''
        keys = '|'.join(sorted(finding.key() for finding in self.warnings))
        return hashlib.sha256(keys.encode()).hexdigest()[:20]


@dataclass
class Design:
    """An experiment's stored design, read once for the checks: its live factors with their levels, groups with their
    levels and replicates, and the placements of each replicate."""
    experiment: Experiment
    factors: list
    groups: list
    levels: dict                # group id -> {factor id: Level}
    replicates: dict            # group id -> [Replicate], by number
    placements: dict            # replicate id -> [ReplicateUnit], by first day
    lead: bool                  # one whose place in the team is open now; None: the team names no lead

    def level_of(self, group, factor):
        return self.levels.get(group.pk, {}).get(factor.pk)

    def slots(self):
        """[(group, replicate)] in the order the design shows them."""
        return [(group, replicate) for group in self.groups for replicate in self.replicates.get(group.pk, [])]


def load(experiment):
    """The stored design of an experiment (a handful of queries, however large it is)."""
    factors = list(Factor.objects.filter(experiment=experiment).order_by('position', 'name'))
    groups = list(ExperimentGroup.objects.filter(experiment=experiment).order_by('position', 'name'))
    live_levels = {level.pk: level for level in Level.objects.filter(factor__in=factors).select_related('protocol')}
    levels = {}
    for row in GroupLevel.objects.filter(experiment=experiment, group__in=groups):
        level = live_levels.get(row.level_id)
        if level is not None:
            levels.setdefault(row.group_id, {})[row.factor_id] = level
    replicates = {}
    for replicate in Replicate.objects.filter(group__in=groups).order_by('number'):
        replicates.setdefault(replicate.group_id, []).append(replicate)
    placements = {}
    for placement in (ReplicateUnit.objects.filter(replicate__group__in=groups).order_by('from_on', 'id')
                      .select_related('unit__production_department__site', 'unit__system')):
        placements.setdefault(placement.replicate_id, []).append(placement)
    # The one definition of "now", as services.is_lead: a lead whose window has ended or not begun leads nothing.
    leads = list(Member.objects.filter(experiment=experiment, role=Member.Role.LEAD).annotate(
        now=ExpressionWrapper(sealing.live(), output_field=BooleanField())).values_list('now', flat=True))
    lead = any(leads) if leads else None
    return Design(experiment, factors, groups, levels, replicates, placements, lead)


def given(design):
    """{replicate id: what being in its group means}: the group's role and its level of each factor, as text to compare. What
    a deal keeps of the design it was made for (`services.randomise`, `check_deal`): not the names, which change nothing."""
    def level(factor, group):
        found = design.level_of(group, factor)
        if found is None:
            return ''
        return str(found.protocol_id) if found.protocol_id else f'{found.label.casefold()} {found.value}'
    return {str(replicate.pk): [group.role, *(f'{factor.pk}: {level(factor, group)}' for factor in
                                             sorted(design.factors, key=lambda factor: str(factor.pk)))]
            for group, replicate in design.slots()}


def table(design):
    """The stored design as a table to show: its factors, and for each group its level of each factor (None: none) and
    its replicates."""
    return {'factors': design.factors,
            'rows': [{'group': group, 'levels': [design.level_of(group, factor) for factor in design.factors],
                      'replicates': design.replicates.get(group.pk, [])} for group in design.groups]}


# ---- the checks ----------------------------------------------------------------------------------
def check_experiment(design):
    """What an experiment says of itself: its hypothesis, endpoint, day 0 and lead (the allocation comes with the
    places). The records' correction window is a rule of registering: only a draft is held to it, a started experiment is
    not "too old" for the days that passed since."""
    experiment = design.experiment
    if not experiment.hypothesis:
        yield Finding(ERROR, 'no_hypothesis', _('The hypothesis is not written.'))
    if not experiment.primary_endpoint:
        yield Finding(ERROR, 'no_endpoint', _('The primary endpoint is not chosen.'))
    if experiment.starts_on is None:
        yield Finding(ERROR, 'no_start_day', _('Day 0 is not set.'))
    elif experiment.status == Status.DRAFT and experiment.starts_on < site_earliest(experiment.site):
        yield Finding(ERROR, 'day_0_too_old', too_old(_(
            'Day 0 is further back than records can be dated: an experiment is registered at most %(days)d days after '
            'it begins.')))
    if not design.lead:
        yield Finding(ERROR, 'no_lead', _('The team has no lead.') if design.lead is None else _(
            'The team has no lead now: the lead’s place in it has ended or has not begun.'))


def check_groups(design):
    """The groups: there are some, each has replicates and a level of every factor, and no two are one treatment."""
    if not design.groups:
        yield Finding(ERROR, 'no_group', _('The design has no group.'))
        return
    for group in design.groups:
        if not design.replicates.get(group.pk):
            yield Finding(ERROR, 'no_replicate', _('Group %(group)s has no replicate.') % {'group': group.name},
                          group.name)
        for factor in design.factors:
            if design.level_of(group, factor) is None:
                yield Finding(ERROR, 'missing_level', _('Group %(group)s has no level of %(factor)s.') % {
                    'group': group.name, 'factor': factor.name}, f'{group.name}/{factor.name}')
    seen = {}
    for group in design.groups:
        key = tuple(design.level_of(group, factor).pk if design.level_of(group, factor) else None
                    for factor in design.factors)
        if None in key:
            continue                                      # incomplete: said above
        if key in seen:
            yield Finding(ERROR, 'same_levels', _('Groups %(first)s and %(second)s have the same levels: they are one '
                                                   'group.') % {'first': seen[key].name, 'second': group.name},
                          f'{seen[key].name}/{group.name}')
        seen.setdefault(key, group)


def check_protocols(design):
    """The diet's protocols: active, of the experiment's species, and what can still change under the experiment."""
    experiment = design.experiment
    diet = next((factor for factor in design.factors if factor.kind == FactorKind.DIET), None)
    if diet is None:
        return
    used = {}
    for group in design.groups:
        level = design.level_of(group, diet)
        if level is not None and level.protocol is not None:
            used[level.protocol.pk] = level.protocol
    for protocol in used.values():
        if protocol.status != ProtocolStatus.ACTIVE:
            yield Finding(ERROR, 'protocol_not_active', _('The feeding protocol %(protocol)s is not active.') % {
                'protocol': protocol.name}, protocol.name)
        if protocol.species_id != experiment.species_id:
            yield Finding(ERROR, 'protocol_species', _('The feeding protocol %(protocol)s is for %(species)s, not '
                                                       'for %(trial)s.') % {
                'protocol': protocol.name, 'species': protocol.species, 'trial': experiment.species}, protocol.name)
        elif not protocol.is_assigned():
            yield Finding(WARNING, 'protocol_unassigned', _('The feeding protocol %(protocol)s is not assigned yet: its '
                                                            'table can still change until the experiment starts.') % {
                'protocol': protocol.name}, protocol.name)
    if len(used) > 1:
        found = protocol_tables(list(used))
        shapes = {pk: _shape_without_feed(found[pk]) for pk in used if pk in found}
        if len(set(shapes.values())) > 1:
            yield Finding(WARNING, 'tables_differ', _('The diets’ feeding tables differ in more than the feed (weight '
                                                      'bands, meals, expected FCR, uneaten feed, mortality, feeding rates or how '
                                                      'they are read between the bands): the groups would '
                                                      'differ in more than the diet.'))


def _shape_without_feed(table):
    """A protocol's table as the ration reads it, the feed of each band left out (review 1, M4): each band's weights and
    meals with the expected FCR, uneaten share and expected mortality in force in it (its own, else the protocol's:
    ration.Table), its SFR cells, and the protocol's three between-band rules. Two diets that differ only in a value
    the protocol gives every band, or in how a value is read between the bands, differ here."""
    protocol = table.protocol
    return ((protocol.fcr_between, protocol.uneaten_between, protocol.sfr_between),
            tuple((band.min_weight_g, band.max_weight_g, band.meals, table.fcr_of(band), table.uneaten_of(band),
                   table.mortality_of(band), tuple((cell.temperature_c, cell.sfr_pct) for cell in band.cells))
                  for band in table.bands))


def check_balance(design):
    """The balance of the design: replicates enough to say anything, a control, equal groups."""
    if not design.groups:
        return
    counts = {group.pk: len(design.replicates.get(group.pk, [])) for group in design.groups}
    if len(design.groups) == 1:
        yield Finding(WARNING, 'one_group', _('The design has one group: there is nothing to compare it with.'))
    elif any(count < 2 for count in counts.values()):
        yield Finding(WARNING, 'few_replicates', _('A group has fewer than two replicates: its variation within the '
                                                   'group cannot be told from the difference between groups.'))
    if not any(group.is_control for group in design.groups):
        yield Finding(WARNING, 'no_control', _('The design has no control group.'))
    if len(set(counts.values())) > 1:
        yield Finding(WARNING, 'unequal_replicates', _('The groups have different numbers of replicates.'))


def check_deal(design):
    """A seeded deal is random only for the design it was made for: a diet, a role, a factor or a number of replicates
    changed after the tanks were known is said, and the person goes on by acknowledging it (never refused)."""
    experiment = design.experiment
    if experiment.allocation_method != AllocationMethod.RANDOMISED:
        return
    if experiment.allocation_deal is None:
        yield Finding(WARNING, 'deal_not_kept', _('The tanks were dealt before the design of a deal was kept: whether the '
                                                  'design changed after it is not known (the activity log has both).'))
    elif {row['replicate']: row['given'] for row in experiment.allocation_deal} != given(design):
        yield Finding(WARNING, 'design_after_deal', _('The design changed after the tanks were dealt: whoever changed it '
                                                      'could see which tanks each group had. Deal them again, or go on '
                                                      'knowing it.'))


def check_places(design):
    """The tanks: allocated, a tank in every replicate, on the experiment's site and inside its days; and the water they
    share (a system's water carries one tank's treatment to another)."""
    experiment = design.experiment
    if experiment.allocation_method == AllocationMethod.NONE:
        yield Finding(ERROR, 'no_allocation', _('The tanks are not allocated: randomise them or place them by hand.'))
    window = None if experiment.starts_on is None else (
        experiment.starts_on, experiment.starts_on + timedelta(days=experiment.duration_days))
    systems = {}
    for group, replicate in design.slots():
        label = f'{group.name} R{replicate.number}'
        rows = design.placements.get(replicate.pk, [])
        if not rows:
            yield Finding(ERROR, 'slot_without_tank', _('%(replicate)s has no tank.') % {'replicate': label}, label)
        for row in rows:
            if row.unit.production_department.site_id != experiment.site_id:
                yield Finding(ERROR, 'tank_off_site', _('%(tank)s of %(replicate)s is not on the site of the '
                                                        'experiment.') % {'tank': row.unit.code, 'replicate': label},
                              f'{label}/{row.unit.code}')
            if window is not None and (row.from_on < window[0] or row.until_on > window[1]):
                yield Finding(ERROR, 'window_outside_span', _('%(tank)s of %(replicate)s is booked outside the days '
                                                              'of the experiment.') % {
                    'tank': row.unit.code, 'replicate': label}, f'{label}/{row.unit.code}')
            elif window is not None and (row.from_on, row.until_on) != window:
                yield Finding(WARNING, 'window_inside_span', _(
                    '%(tank)s of %(replicate)s is booked from %(first)s to %(last)s, not for all the days of the experiment: '
                    'its diet begins and ends with those days.') % {
                    'tank': row.unit.code, 'replicate': label, 'first': date_format(row.from_on, 'DATE_FORMAT'),
                    'last': date_format(row.until_on, 'DATE_FORMAT')}, f'{label}/{row.unit.code}')
        in_replicate = {row.unit.system_id for row in rows if row.unit.system_id}
        if len(in_replicate) > 1:
            yield Finding(WARNING, 'replicate_in_systems', _('The tanks of %(replicate)s are in different systems: the '
                                                             'water they share is not the replicate’s own.') % {
                'replicate': label}, label)
        for row in rows:
            if row.unit.system is not None:
                systems.setdefault(row.unit.system, set()).add(group.name)
    for system, names in systems.items():
        if len(names) > 1:
            yield Finding(WARNING, 'system_confounding', _('System %(system)s holds tanks of different groups (%(groups)s): '
                                                           'its water, and a treatment in it, is shared between them.') % {
                'system': system.name, 'groups': ', '.join(sorted(names))}, system.name)


def _period(assignment):
    """The days of an assignment as the person who reads the finding may read them (TargetedAssignment.said)."""
    days = {'first': assignment.said_from, 'last': assignment.said_until}
    if 'valid_from' in assignment.withheld:
        return (_('%(first)s, until %(last)s') if days['last'] else _('%(first)s, with no last day')) % days
    return (_('%(first)s to %(last)s') if days['last'] else _('from %(first)s, with no last day')) % days


def feeding_conflicts(entries):
    """What stands in the way of feeding tanks by an experiment's diet: for each (group name, tank, first day, last day) a
    finding for every assignment of the tank that meets those days and that the farm's own assignments would keep. A unit's own
    assignment is an error that is listed (applying a diet never ends another record silently: the person ends it), and so is
    a protocol assigned to a batch in the tank, which would beat the unit's (farm/feeding/ration.py). Shared by a draft's
    start (`check_feeding`) and a tank that comes in while the experiment runs (services.replace_unit)."""
    entries = list(entries)
    standing = {}
    for assignment in (ProtocolAssignment.objects.filter(unit_id__in={unit.pk for _group, unit, _f, _l in entries})
                       .select_related('protocol', 'batch').order_by('valid_from')):
        standing.setdefault(assignment.unit_id, []).append(assignment)
    for group, unit, first, last in entries:
        for assignment in standing.get(unit.pk, []):
            if assignment.valid_from > last or (assignment.valid_until or first) < first:
                continue
            values = {'tank': unit.code, 'protocol': assignment.protocol.name,
                      'period': _period(assignment), 'group': group}
            if assignment.batch_id:
                values['batch'] = assignment.batch.code
                yield Finding(ERROR, 'batch_assignment', _('%(tank)s feeds batch %(batch)s by %(protocol)s (%(period)s): a '
                                                           'protocol assigned to a batch in a unit beats the unit’s, so '
                                                           'it would override the diet of %(group)s.') % values,
                              f'{unit.code}/{assignment.pk}')
            else:
                yield Finding(ERROR, 'standing_assignment', _('%(tank)s already has the feeding protocol %(protocol)s '
                                                              'assigned (%(period)s): end it first, for starting an '
                                                              'experiment never ends another record.') % values,
                              f'{unit.code}/{assignment.pk}')


def check_feeding(design):
    """The diet is applied through the farm's own assignments when the experiment starts, so a draft asks that nothing stands
    in its way (`feeding_conflicts`) on any tank of a group with a diet level, in the days it is booked."""
    experiment = design.experiment
    diet = next((factor for factor in design.factors if factor.kind == FactorKind.DIET), None)
    if experiment.status != Status.DRAFT or diet is None:
        return
    yield from feeding_conflicts(
        (group.name, row.unit, row.from_on, row.until_on) for group in design.groups
        if design.level_of(group, diet) is not None and design.level_of(group, diet).protocol_id
        for replicate in design.replicates.get(group.pk, []) for row in design.placements.get(replicate.pk, []))


def check_day_zero(design):
    """The baseline: on day 0 each tank holds fish of the species, one batch, with a measured weight that day (the
    window of its FCR starts at that point). Asked once day 0 has come: before it the stock is not yet there to read."""
    experiment = design.experiment
    if (experiment.status != Status.DRAFT or experiment.starts_on is None
            or experiment.starts_on > sealing.today(experiment.site)):
        return
    units = {row.unit.pk: row.unit for rows in design.placements.values() for row in rows}
    if not units:
        return
    day = experiment.starts_on
    presence = Presence.of_units(list(units), day, day, since=day)
    species = dict(Batch.all_objects.filter(pk__in=set().union(*presence.batches.values()) if presence.batches else [])
                   .values_list('pk', 'species_id'))
    measured = measured_on(list(units), day)
    for unit in sorted(units.values(), key=lambda unit: unit.code):
        batches = sorted(batch for batch in presence.batches_in(unit.pk, day) if species.get(batch) == experiment.species_id)
        if not batches:
            yield Finding(WARNING, 'no_fish', _('%(tank)s holds no fish of %(species)s on day 0.') % {
                'tank': unit.code, 'species': experiment.species}, unit.code)
        elif len(batches) > 1:
            yield Finding(WARNING, 'two_batches', _('%(tank)s holds more than one batch of %(species)s on day 0: its '
                                                    'figures are the batches’ together.') % {
                'tank': unit.code, 'species': experiment.species}, unit.code)
        for batch in batches:
            if (unit.pk, batch) not in measured:
                yield Finding(WARNING, 'no_weighing', _('The fish of %(tank)s are not weighed on day 0: the baseline of '
                                                        'their feed conversion is missing.') % {'tank': unit.code},
                              unit.code)


NO_APPROVAL = 'no_approval'


def approval(experiment):
    """[Finding] of the approval to use the fish in research (its reference and last day, the Approval tab): none written, one
    that has ended, one that ends before the experiment's last day, or one whose last day nobody wrote, which cannot be
    judged. Warnings, never errors: not every experiment needs an approval, and only its people know which does. Read for the
    Start dialog (`check_approval`) and, but for the missing one, which was answered there, for the read page of a running
    experiment. An approval that holds to the experiment's last day is not held against it afterwards."""
    reference, until = experiment.approval_ref, experiment.approval_valid_until
    if not reference:
        return [Finding(WARNING, NO_APPROVAL, _('No approval for research on the fish is written. Write it on the Approval tab, '
                                                'or go on when this experiment needs none.'))]
    if until is None:
        return [Finding(WARNING, 'approval_without_end', _('The last day of the approval %(ref)s is not written, so it cannot '
                                                           'be said whether it covers the experiment.') % {'ref': reference},
                        reference)]
    values = {'ref': reference, 'day': date_format(until, 'DATE_FORMAT')}
    last = None if experiment.starts_on is None else experiment.starts_on + timedelta(days=experiment.duration_days)
    if last is not None and until >= last:
        return []
    if until < sealing.today(experiment.site):
        return [Finding(WARNING, 'approval_ended', _('The approval %(ref)s ended on %(day)s.') % values,
                        f'{reference}/{until.isoformat()}')]
    if last is None:
        return []
    return [Finding(WARNING, 'approval_short', _('The approval %(ref)s ends on %(day)s, before the last day of the experiment '
                                                 '(%(last)s).') % {**values, 'last': date_format(last, 'DATE_FORMAT')},
                    f'{reference}/{until.isoformat()}')]


def check_approval(design):
    """The approval of a draft that will be started (`approval`); a template is copied, never started."""
    if design.experiment.status == Status.DRAFT and not design.experiment.is_template:
        yield from approval(design.experiment)


CHECKS = [check_experiment, check_groups, check_protocols, check_balance, check_places, check_deal, check_feeding,
          check_day_zero, check_approval]
# The checks whose errors stay errors once the experiment has started (`integrity`): the others ask about what can
# still change, a protocol that may retire after its assignments ended, the stock of day 0.
HOLDS_AFTER_START = [check_experiment, check_groups, check_places]


def problems(experiment, design=None):
    """The findings of an experiment's stored design, errors first (the order the checks give them within a level)."""
    design = design or load(experiment)
    found = [finding for check in CHECKS for finding in check(design)]
    return sorted(found, key=lambda finding: finding.level != ERROR)


def assess(experiment, design=None):
    return Assessment(problems(experiment, design))

