"""Fish that went to food, or left alive, and turned out to be inside a medicine withdrawal: a case that stands until somebody has
written who was told and what became of the fish. THE one place that says so; the harvest's row (Harvested, Stock records, a unit's
drawer), their files, the batch's details, both overviews and the Control centre read it here.

A case is opened by whatever finds the fish inside (`open_found`): the withdrawal guard, when a person goes on past its question (a
bath forgotten and entered after the harvest), and the daily check (`manage.py check_withdrawal --check --open-cases`), for what came
inside without a person's write. Fish destroyed or sent to ensilage make no case (HarvestInside.not_for_food), nor does a live
delivery that was ticked as inside this very withdrawal when it was recorded: that was known, and no finding.

It is open while one of the three who are told (the slaughterhouse or the receiver, the vet, Mattilsynet) is neither told nor said
why not, or what became of the fish is not said. What was written before the last finding does not answer it: a second withdrawal
found later is told of again. A case whose fish are no longer inside any withdrawal as recorded now (the course was voided, its end
moved) is not open and says so; it never leaves the harvest.

Matloven § 6 (lovdata.no, read on 2027-01-02): with reason to suspect food that may harm, the business tells the authority at once,
stops the sale and calls it back from the market. That is what a case asks for."""
from collections import defaultdict
from dataclasses import dataclass, field

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import formats
from django.utils.functional import cached_property
from django.utils.http import urlencode
from django.utils.translation import gettext as _, gettext_lazy, gettext_noop

from core import access, audit, sealing
from core.models import AuditLog
from core.templatetags.dates import site_clock
from core.text import capfirst
from farm.models import WithdrawalCase, WithdrawalCaseStep
from farm.models.stock import OperationKind
from farm.models.withdrawal_case import TOLD

RECORD = 'farm.change_treatment'        # as the acknowledgement of a harvest found inside a withdrawal (services.acknowledge_inside)
FIELDS = tuple(name for told in TOLD for name in (told, f'{told}_at')) + ('not_told', 'outcome', 'note')
PARTIES = {'receiver_told': gettext_lazy('the slaughterhouse or the receiver'), 'vet_told': gettext_lazy('the vet'),
           'authority_told': gettext_lazy('Mattilsynet')}
FOUND_INSIDE = gettext_noop('Found inside a medicine withdrawal')


@dataclass
class Case:
    """One harvest's or live delivery's case: what was found (`rows`), what was done (`steps`), and what withdrawals it is inside as
    recorded now (`inside`: [HarvestInside]; None: not asked, a case that is answered)."""
    operation: object
    rows: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    inside: list = None

    @property
    def counted(self):
        """The steps written since the last finding: what was told before it was told of something else."""
        last = max(row.opened_at for row in self.rows)
        return [step for step in self.steps if step.created_at >= last]

    def latest(self, name):
        """The step that says `name` last, or None."""
        return next((step for step in reversed(self.counted) if getattr(step, name)), None)

    @property
    def missing(self):
        """What nobody has written yet, in words."""
        untold = [] if self.latest('not_told') else [str(said) for name, said in PARTIES.items() if self.latest(name) is None]
        return ([_('that %(who)s was told') % {'who': who} for who in untold]
                + ([] if self.latest('outcome') else [_('what became of the fish')]))

    @property
    def answered(self):
        return not self.missing

    @property
    def over(self):
        """Whether the fish are inside no withdrawal as recorded now."""
        return self.inside is not None and not self.inside

    @property
    def open(self):
        return not self.answered and not self.over

    @property
    def delivery(self):
        return self.operation.kind == OperationKind.DELIVERY

    @property
    def chip(self):
        """(its status, its words) as the mark beside the harvest."""
        return ('critical' if self.open else 'neutral',
                str(_('Inside a withdrawal: not dealt with') if self.open else _('No longer inside a withdrawal') if self.over
                    and not self.answered else _('Was inside a withdrawal')))

    def site(self):
        unit = next((line.unit for line in self.operation.movements.all()), None)
        return unit.production_department.site if unit is not None else None

    @cached_property
    def said(self):
        """The case in sentences: what was found, who was told and when, what became of the fish, and what is missing."""
        from farm.handling import passed
        now = {(each.batch.pk, each.source): each for each in self.inside or ()}
        for row in self.rows:                       # the end as it is now, of a withdrawal that still holds
            each = now.get((row.batch_id, row.source))
            if each is not None:
                row.until, row.approximate = each.until, each.approximate
        said = passed.facts(self.rows)
        if self.over:
            said.append(_('As recorded now it is inside no withdrawal: the treatment was voided, or its end moved.'))
        site = self.site()
        for step in self.steps:
            parts = [_('%(who)s told on %(when)s (%(name)s)') % {
                'who': capfirst(str(who)), 'name': getattr(step, name),
                'when': formats.date_format(site_clock(getattr(step, f'{name}_at'), site), 'DATETIME_FORMAT')}
                for name, who in PARTIES.items() if getattr(step, name)]
            if step.not_told:
                parts.append(_('Not told: %(why)s') % {'why': step.not_told})
            if step.outcome:
                parts.append(_('The fish: %(outcome)s') % {'outcome': step.get_outcome_display()})
            said.append(' · '.join([*parts, *([step.note] if step.note else [])]))
        if self.open:
            said.append(_('Not recorded yet: %(missing)s.') % {'missing': ', '.join(self.missing)})
        return said


def _verified(cases):
    """`cases` with the withdrawals each that is not answered lies inside as recorded now: one read of those harvests only."""
    from . import withdrawal
    waiting = [case for case in cases if not case.answered]
    if waiting:
        found = defaultdict(list)
        for each in withdrawal.harvests_inside([case.operation.pk for case in waiting]):
            each_source = withdrawal.source_key(each.withdrawal.source)
            found[each.operation_id].append(_Now(each.batch, each_source, each.until, each.approximate))
        for case in waiting:
            case.inside = found[case.operation.pk]
    return cases


@dataclass(frozen=True)
class _Now:
    batch: object
    source: str
    until: object
    approximate: bool


def _cases(rows):
    """[Case] of the WithdrawalCase rows given (read as whoever is looking may), the newest harvest first."""
    found = {}
    for row in rows.select_related('operation').prefetch_related('operation__movements__unit__production_department__site',
                                                                 'operation__movements__batch').order_by('id'):
        found.setdefault(row.operation_id, Case(row.operation)).rows.append(row)
    for step in WithdrawalCaseStep.objects.filter(operation_id__in=list(found)).select_related('created_by').order_by('id'):
        found[step.operation_id].steps.append(step)
    return _verified(sorted(found.values(), key=lambda case: (case.operation.date, case.operation.created_at), reverse=True))


def of(operation_ids):
    """{operation id: Case} of those of `operation_ids` that have one; a voided harvest's stays readable."""
    operation_ids = list(operation_ids)
    return {case.operation.pk: case for case in _cases(WithdrawalCase.objects.filter(operation_id__in=operation_ids))} \
        if operation_ids else {}


def waiting():
    """The open cases of the live harvests and deliveries that whoever is looking may read, the newest first."""
    return [case for case in _cases(WithdrawalCase.objects.filter(operation__is_deleted=False)) if case.open]


def url(user, case, back):
    """The dialog that writes what was done about a case, coming back to `back`; '' for a person who may not, or with nothing left to
    write."""
    if case is None or not case.open or not user.has_perm(RECORD):
        return ''
    return f"{reverse('farm:withdrawal_case', args=[case.operation.pk])}?{urlencode({'next': back})}"


def of_batch(batch):
    """The cases of the harvests and deliveries of a batch's own fish, the open ones first."""
    cases = _cases(WithdrawalCase.objects.filter(operation__is_deleted=False, operation__movements__batch=batch).distinct())
    return sorted(cases, key=lambda case: not case.open)


def found():
    """The ids of the operations that have a case (a filter of Stock records)."""
    return WithdrawalCase.objects.values('operation')


def file_words():
    """{operation id: its case in plain words} for the files: every case there is, in the file's English."""
    with audit.source_language():
        return {case.operation.pk: ' | '.join([case.chip[1], *case.said]) for case in _cases(WithdrawalCase.objects.all())}


def _known(found):
    """{(operation, batch, source)} of the live deliveries of `found` that were ticked as inside that withdrawal when they were
    recorded: nothing that turned out afterwards."""
    from farm.handling import check
    delivered = {each.operation_id for each in found if each.delivery}
    return {(operation, batch, source) for operation, batch, source, _until in check.withdrawals_gone_past(delivered)} if delivered else set()


def open_found(found, user=None):
    """A case for each of `found` (withdrawal.HarvestInside) that has none yet, by the person whose write brought it inside, or by the
    daily check (no user), which logs each on its harvest as critical; a person's write is logged with what they went on past.
    Returns how many were new."""
    from .withdrawal import source_key
    with sealing.system('the medicine withdrawal'):
        known = _known(found)
        wanted = {}
        for each in found:
            key = (each.operation_id, each.batch.pk, source_key(each.withdrawal.source))
            if not each.not_for_food and key not in known and (each.operation_id, each.line.batch_id, key[2]) not in known:
                wanted.setdefault(key, each)
        held = set(WithdrawalCase.objects.filter(operation_id__in={key[0] for key in wanted}).values_list(
            'operation_id', 'batch_id', 'source'))
        new = {key: each for key, each in wanted.items() if key not in held}
        WithdrawalCase.objects.bulk_create([WithdrawalCase(
            opened_by=user, operation_id=operation, batch_id=batch, source=source, until=each.until, approximate=each.approximate)
            for (operation, batch, source), each in new.items()], ignore_conflicts=True)
    if user is None:
        for each in new.values():
            said = audit.sealed(each.message)
            audit.record(None, AuditLog.Action.UPDATE, each.line.operation, {FOUND_INSIDE: [None, said]},
                         severity=AuditLog.Severity.CRITICAL)
    return len(new)


def record(user, operation, **given):
    """Writes what was done about a case (FIELDS): who was told and when, what became of the fish. Added to what is written already,
    never in its place. Logged on the harvest as critical."""
    access.require(user, RECORD)
    values = {name: given.get(name) or (None if name.endswith('_at') else '') for name in FIELDS}
    values = {name: value.strip() if isinstance(value, str) else value for name, value in values.items()}
    with transaction.atomic():
        case = of([operation.pk]).get(operation.pk)
        if case is None:
            raise ValidationError({NON_FIELD_ERRORS: _('No withdrawal case is recorded for this harvest.')})
        last = case.steps[-1] if case.steps else None
        if last is not None and last.created_by_id == user.pk and all(getattr(last, name) == value for name, value in values.items()):
            return last                             # the same form sent twice
        step = WithdrawalCaseStep(operation=operation, created_by=user, **values)
        step.full_clean()
        step.save()
        with audit.source_language():
            said = audit.snapshot(step, FIELDS)
            audit.record(user, AuditLog.Action.UPDATE, operation, {label: [None, value] for label, value in said.items() if value},
                         severity=AuditLog.Severity.CRITICAL)
    return step
