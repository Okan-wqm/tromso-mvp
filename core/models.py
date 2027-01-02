import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import ArrayField, RangeOperators
from django.core.validators import MaxValueValidator, MinValueValidator
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import models
from django.db.models.functions import Now
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy as _

from . import seeded
from .dates import moment_name
from .ranges import InstantRange
from .sealing import SealedMixin
from .text import lower


def now():
    """The moment now, as the code reads it: `django.utils.timezone.now`, looked up each time. A field's default names
    this, never `timezone.now` itself: the field keeps the function it was given, so a default of `timezone.now` read the
    real clock while the code that reads the row read the clock the code reads (a held or moved clock in a test: the
    account mail's lease was then lapsed or alive by the test's hour, the midnight check of run 46418507969). The same
    moment in production; core.tests_company_clock refuses a default of `timezone.now`."""
    return timezone.now()


class SealedManager(SealedMixin, models.Manager):
    """Every record, as far as the viewer of the moment may see it (core.sealing: a model with no filtering seal is
    not narrowed)."""


class ActiveManager(SealedMixin, models.Manager):
    """Hides soft-deleted records, and the records the viewer of the moment may not see (core.sealing)."""

    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class AuditedModel(models.Model):
    """Base of every farm record: author and time of creation and last change, an optimistic-lock
    version, and soft delete. `objects` shows live records only; `all_objects` shows everything; both leave out what
    the viewer of the moment may not see (core.sealing).

    How deleting one of these affects the records that point at it is not written per model: it
    follows each link's `on_delete` (see core.softdelete)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(_('Created at'), auto_now_add=True)
    updated_at = models.DateTimeField(_('Updated at'), auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
        verbose_name=_('Created by'),
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
        verbose_name=_('Updated by'),
    )
    version = models.PositiveIntegerField(_('Version'), default=1)
    is_deleted = models.BooleanField(_('Deleted'), default=False, db_index=True)
    deleted_at = models.DateTimeField(_('Deleted at'), null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
        verbose_name=_('Deleted by'),
    )

    objects = ActiveManager()
    all_objects = SealedManager()

    # One writer per record (core/tests_data_access.py, rule S): True on a model its area's services.py writes and
    # nothing else does. Every tab of it hands its writes to the service (core.crud.Resource.service_writes), no other
    # module builds or writes it by name, and the admin offers no restore of it (core.admin; core.softdelete.restore
    # refuses one a parent's restore would bring along). A check at run time is to come with the one write gate in core
    # (the follow-up listed in the plan, F:/dev/balik-notes/NEXT.md).
    service_written = False

    # The links a record of this model is named by (its __str__): the delete plan reads them with the records (core.softdelete).
    # Only to a model without a seal: the plan reads as the system, and what a person may not see is judged where it is read.
    named_by = ()

    # What a delete's confirmation says of the records of this model that keep pointing at the deleted one
    # (their link is DO_NOTHING, core.softdelete): where they are while it is deleted.
    kept_note = _('They stay as they are, out of sight while this is deleted, and come back when it is restored.')

    class Meta:
        abstract = True

    def soft_delete(self, user):
        """Deletes the record its caller has locked (and maybe changed: a void's reason), writing it whole."""
        self.is_deleted = True
        self.deleted_at = timezone.now()
        self.deleted_by = user
        self.updated_by = user
        self.version += 1
        self.save()

    def mark_deleted(self, user, at):
        """Deletes a record a delete takes along (core.softdelete), stamped with the delete's moment `at`, which is
        how a restore finds what that delete took with it. Only the deletion's columns are written, the version
        counted up in the database: the record was read for the plan, not locked, and an edit saved meanwhile is
        neither overwritten nor taken for current (its editor's stale version is refused)."""
        self._write(user, is_deleted=True, deleted_at=at, deleted_by=user)

    def detach(self, link, user):
        """Clears the link to a deleted record; the change counts as an edit by `user` (written like
        mark_deleted, only the link's columns)."""
        self._write(user, **{link: None})

    def relink(self, link, target, user):
        """Points the link a delete cleared at `target` again, which a restore brings back (core.softdelete.restore);
        written like detach."""
        self._write(user, **{link: target})

    def _write(self, user, **values):
        from .audit import before_an_update
        before_an_update(type(self), [self.pk], values)
        values.update(updated_by=user, updated_at=timezone.now())
        type(self).all_objects.filter(pk=self.pk).update(version=models.F('version') + 1, **values)
        for name, value in values.items():
            setattr(self, name, value)
        self.version = type(self).all_objects.values_list('version', flat=True).get(pk=self.pk)

    def delete_blockers(self):
        """Reasons this record cannot be deleted now (e.g. fish still in a tank); none by default."""
        return []

    def relink_refusals(self, link, target):
        """Why `link`, which a delete cleared, cannot point at `target` again when a restore brings `target` back, beyond
        the model's own rules (clean): none by default (a unit's loop asks the medicine withdrawals)."""
        return []

    def restore_refusals(self):
        """Why this record cannot come back among the live ones, in words, beyond its fields' rules, its constraints and
        `clean`: none by default. For a rule across tables that a trigger of the database holds (a sensor's place taken by
        another one meanwhile, sensors.models.Binding): asked before the record is written."""
        return []

    def taken_values(self):
        """What of this record, deleted, a live one has by now, by a rule of the model that no constraint holds, as {field name:
        the rule in words}: none by default. What comes back is asked of it as of its constraints (core.softdelete.taken), so
        the person is asked for another value before, not refused after (a unit's number, unique on the whole site)."""
        return {}

    def as_entered(self, field, text):
        """`text`, typed for `field` (its name) outside the record's form, as the form would take it, refused as it would refuse
        it: as it is by default (a code: CodedMixin)."""
        return text

    def withheld_on_restore(self, user):
        """The links of this record that do not come back with it when `user` restores it, as {field name: why, a
        sentence}: none by default. For a link that gives a person a right its editor's form would not let `user` give (the
        manager of a department, hr.scope.withheld_from). The restore clears each, logs it and says it."""
        return {}

    @classmethod
    def deleted_with(cls, link, target):
        """Records of this model that point at `target` through `link`, a DO_NOTHING link, and are deleted
        with it all the same because they are only a plan, not history (a recurring task's planned tasks
        nobody has touched). None by default: what points at a record through DO_NOTHING is kept."""
        return cls.objects.none()


def violated_constraint(model, error):
    """The constraint of `model` a database refusal (`error`, an IntegrityError) names; None when it names none of its
    constraints (a fault, not a clash). A form shows its message on the field (core.crud), a restore as its reason."""
    name = getattr(getattr(error.__cause__, 'diag', None), 'constraint_name', None)
    return next((item for item in model._meta.constraints if item.name == name), None)


def refusal_text(error):
    """What the database said when it refused a write (an IntegrityError): its own message."""
    return str(getattr(getattr(error.__cause__, 'diag', None), 'message_primary', '') or error)


def trigger_said(error):
    """What a constraint trigger said when it refused a write (a check violation whose constraint is a trigger, `trg_...`: a
    rule across tables, e.g. a unit not moved to another site while a sensor is placed in it), the database's own message;
    '' for any other error. A form shows it above its fields (core.crud), a restore as its reason."""
    diag = getattr(error.__cause__, 'diag', None)
    held = getattr(diag, 'sqlstate', '') == '23514' and (getattr(diag, 'constraint_name', '') or '').startswith('trg_')
    return refusal_text(error) if held else ''


# A code as lists and reports show it: capital letters, digits, hyphens and underscores. A model that checks
# it uses both, in a RegexValidator and a database check (a species, a supplier).
CODE = r'^[A-Z0-9_-]+$'
CODE_MESSAGE = _('Use capital letters, digits, hyphens and underscores only.')


SHORTEST = 2        # the letters of the shortest name and code (the source's rule)


def code_of(text):
    """A code as it is kept, capitals; one letter is refused: the one rule of every form and of a restore."""
    code = text.strip().upper()
    if len(code) < SHORTEST:
        raise ValidationError(gettext('Code must be at least 2 characters.'))
    return code


def name_of(text):
    """The name of a record with a code as it is kept; one letter is refused."""
    name = text.strip()
    if len(name) < SHORTEST:
        raise ValidationError(gettext('Name must be at least 2 characters.'))
    return name


class CodedMixin:
    """Records known by a name and a short code: codes are stored upper-case, shown as "Name (CODE)".
    `name_field` is the field that holds the name: `name` for most records, `common_name` for a species."""

    name_field = 'name'

    def __str__(self):
        return f'{seeded.said(self, self.name_field)} ({self.code})'

    def as_entered(self, field, text):
        return code_of(text) if field == 'code' else name_of(text) if field == 'name' else text

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)


class TreeMixin:
    """Records nested under another record of the same kind through a `parent` link (a system inside
    a system, a pump mounted on a skid). A record cannot be nested under itself or anything below it."""

    def self_and_ancestors(self):
        """This record, its parent, that one's parent, and so on up to the top."""
        seen, node = set(), self
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            yield node
            node = node.parent

    def nested_under_itself(self):
        """Whether the chosen parent is this record or sits somewhere below it."""
        return self.parent is not None and self.pk in {node.pk for node in self.parent.self_and_ancestors()}

    def descendants(self):
        """Every live record nested below this one, at any depth."""
        found, frontier = [], [self]
        while frontier:
            frontier = list(type(self).objects.filter(parent__in=frontier))
            found.extend(frontier)
        return found


def in_tree_order(records, wanted=None):
    """Nested records (TreeMixin) as a list shows them: `records` (every live record, in the order
    siblings are listed) with each one followed by the records nested under it, and `depth` set on
    each. `wanted` (a queryset) keeps only its records, in the same order and at their real depth."""
    children = {}
    for record in records:
        children.setdefault(record.parent_id, []).append(record)
    keep = None if wanted is None else {record.pk for record in wanted}
    ordered = []

    def walk(record, depth):
        record.depth = depth
        if keep is None or record.pk in keep:
            ordered.append(record)
        for child in children.get(record.pk, []):
            walk(child, depth + 1)

    for record in children.get(None, []):
        walk(record, 0)
    return ordered


class AuditSeverity(models.TextChoices):
    """How much an activity-log entry matters. Critical: someone went on past a warning that protects fish
    or food (a harvest during a medicine withdrawal, a handling after too short a fast; farm/handling). The
    alarms that come later read these entries."""
    NORMAL = 'normal', _('Normal')
    CRITICAL = 'critical', _('Critical')


class AuditLogManager(SealedMixin, models.Manager):
    """The log as the person looking may read it: every read through it leaves out the entries about a record they may
    not see (core.sealing's ABOUT rule, core.audit.sealed_out: the seals at read time and the entries' stamps), so no
    page, tab or later reader shows one by reading the log plainly (landing review L5). The few readers that must read
    every entry (the change token reads the stamps itself) take the base manager, by name (core/tests_sealing.py)."""

    def bulk_create(self, objs, *args, **kwargs):
        """The entries stamped with their works first (core.audit.stamp), as `save` does for one."""
        from .audit import stamp
        objs = list(objs)
        stamp(objs)
        return super().bulk_create(objs, *args, **kwargs)


class AuditLog(models.Model):
    """Who did what to which record, with old and new values. Rows are append-only: a database
    trigger (migration 0003) refuses UPDATE and DELETE, so history cannot be edited, not even by
    the platform admin."""

    class Action(models.TextChoices):
        CREATE = 'create', _('Created')
        UPDATE = 'update', _('Changed')
        DELETE = 'delete', _('Deleted')
        RESTORE = 'restore', _('Restored')
        # An operation that stops counting, with its reason (farm stock operations): history keeps it.
        VOID = 'void', _('Voided')
        # A person sent their invitation, at first and each time again (core.resources.UserResource.invite): an
        # event with what became of it, not a change of a value.
        INVITE = 'invite', _('Invited')
        # A person set their password through the link of an invitation or a reset mail (core.views.SetPasswordView):
        # by them, with the address the link went to.
        PASSWORD = 'password', _('Password set')

    # Defined outside the class so that its Meta can name their values in the constraint.
    Severity = AuditSeverity

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    # No database-level foreign key: deleting a user would otherwise have to update these rows.
    # user_name keeps the name as it was when the action happened.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.DO_NOTHING,
        db_constraint=False, related_name='+',
    )
    user_name = models.CharField(max_length=150)
    action = models.CharField(max_length=10, choices=Action.choices)
    entity_type = models.CharField(max_length=50, db_index=True)
    entity_id = models.CharField(max_length=64)
    entity_label = models.CharField(max_length=255)
    # {field label: [old, new]}; on create old is None, on delete new is None. Labels are msgids; a value
    # is None, a person's text as written, {'msgid': ..., 'context': the label's, when it has one} for an
    # enumeration, or a list of those for several choices, a private value ({'msgid': 'Private text', 'rev': digest,
    # 'of': what it is}) or a list of lists (a contact list: the parts of each contact) (see core.audit).
    changes = models.JSONField(default=dict, blank=True)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.NORMAL)
    # The confidential works the record lay in when the entry was written (core.sealing.works_of; '*' when that could
    # not be read): stamped by `save` and the log's bulk_create (core.audit.stamp). The change token leaves out an entry
    # stamped with a work hidden from the person looking (core.audit.revision), and so does the log's reading
    # (core.audit.sealed_out), beside the seals read at read time: the entry's text may name what the record reached.
    works = ArrayField(models.CharField(max_length=64), default=list, blank=True, editable=False)

    objects = AuditLogManager()

    class Meta:
        db_table = 'audit_log'
        # Newest first, and one order for entries of the same moment (one transaction): never left to the plan, so a
        # list does not tell by its order what else a statement read (a narrowed read and a plain one alike).
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['entity_type', 'entity_id']),
            # A person's entries, newest first, and who has written any (core.audit.values_told), without reading the whole log.
            models.Index(fields=['user_name', '-created_at'], name='audit_log_person_idx'),
            # The few critical entries, newest first, without reading the whole log.
            models.Index(fields=['-created_at'], condition=models.Q(severity=AuditSeverity.CRITICAL),
                         name='audit_log_critical_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(severity__in=AuditSeverity.values),
                                   name='chk_audit_log_severity'),
        ]
        # Not about audit rows: the one permission of the platform's own screens that no model owns
        # (core.database). It is not in the access matrix, so only the platform admin has it.
        permissions = [('browse_database', 'Can browse the database')]

    @property
    def recorder(self):
        """Who did it, as a page names them: the name as it was then; the system's own work in the reader's language (the row
        keeps 'system' for it, core.audit)."""
        return gettext('system') if self.user_id is None and self.user_name == 'system' else self.user_name

    def __str__(self):
        return f'{self.user_name} {lower(self.get_action_display())} {self.entity_type} {self.entity_label}'

    def save(self, *args, **kwargs):
        if self._state.adding:
            from .audit import stamp
            stamp([self])
        super().save(*args, **kwargs)

    def shown_type(self):
        """The record type in the active language."""
        return gettext(self.entity_type)

    def shown_label(self):
        """The record's name as a page shows it: a sentence the entry itself keeps in parts (an alarm's opening: core.sentences)
        in the active language; of a kind of record the product names, its date dd.mm.yyyy and its amount in the language's own
        writing (the stored row keeps them ISO and with a point); a name a person gave, as they gave it (core.logwords)."""
        from .audit import bounded, english
        from .logwords import name
        from .sentences import again
        for value in self.changes.values():
            new = value[1] if isinstance(value, list) and len(value) == 2 else None
            if isinstance(new, dict) and 'with' in new and bounded(english(again(new))) == self.entity_label:
                return str(again(new))
        return name(self.entity_type, self.entity_label)

    def shown_changes(self):
        """[(label, old, new)] in the active language. The stored rows stay in English. A private value is shown as
        its words ("Private text", "Email: Private text" when it says what it is), never with its digest: this is the
        one place a stored value becomes text on a page (the activity log and a record's History tab), so no page
        prints a digest. A list of lists (a contact list: the parts of each contact) is joined by "; ". A text the product itself
        wrote into the row (core.seeded) is said in the active language, as the record's page says it. A value that names
        records some readers may not see (core.audit.sealed: a withdrawal's warnings gone past) is said for whoever is
        reading (core.audit.said). A number is said as its field's pages say it, never as it is stored, and a person's own
        words as they typed them (core.audit.spoken)."""
        from .audit import SEALED, field_of, in_words, label_in_words, said, spoken

        def shown(label, value):
            if isinstance(value, list):
                nested = bool(value) and all(isinstance(item, list) for item in value)
                return ('; ' if nested else ', ').join(shown(label, item) for item in value)
            if isinstance(value, dict) and SEALED in value:
                return shown(label, said(value))
            if isinstance(value, dict):
                return in_words(value)
            return spoken(self.entity_type, label, seeded.logged(field_of(self.entity_type, label), value))
        return [(label_in_words(self.entity_type, label), shown(label, old), shown(label, new))
                for label, (old, new) in self.changes.items()]


class Profile(models.Model):
    """What the platform keeps about a person beyond Django's account. Today that is their language;
    it lives here because the user model is Django's own."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile')
    # One of settings.LANGUAGES; empty until the person (or the admin who invited them) chooses one.
    language = models.CharField(max_length=10, blank=True)

    class Meta:
        db_table = 'profiles'

    def __str__(self):
        return str(self.user)


class AccountMail(models.Model):
    """The account e-mails the platform sends: the invitation a new person gets, each time the admin sends it again,
    and every password reset. One row per mail, and the outbox core.accountmail works from: what causes a mail writes
    its row as waiting, in its own transaction; the mail is sent after that has committed, and the row then says when
    it went out (`sent_at`) or why it did not (`error`). A row with neither is waiting, or never finished. Who it is
    for, the address, who asked for it; never the link or its token. The users tab shows what became of a person's
    last invitation, and the reset form counts an account's mails of the last hour."""

    class Kind(models.TextChoices):
        INVITATION = 'invitation', _('Invitation')
        RESET = 'reset', _('Password reset')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='account_mails')
    kind = models.CharField(max_length=10, choices=Kind.choices)
    # The account's address when the mail was written: the link holds it, so a later change of address ends the link.
    address = models.EmailField()
    # The admin who invited the person; empty for a reset, which the person asks for themselves (signed out).
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    # The server process that queued the mail (core.accountmail.WORKER): its queue is in that process's memory, so
    # only it can send the mail. While the mail waits, the owner keeps saying that it still has it (`alive_at`); a
    # waiting mail whose owner has stopped saying so is closed as interrupted (accountmail.sweep).
    owner = models.CharField(max_length=64, blank=True)
    alive_at = models.DateTimeField(default=now)
    # When the mail server took it; empty while the mail waits to be sent, and for one that did not go out.
    sent_at = models.DateTimeField(null=True, blank=True)
    # Why the mail did not go out (the mail server's words, or the platform's own); empty otherwise.
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = 'account_mails'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['user', 'kind', '-created_at'], name='account_mails_recent_idx'),
            # the few that wait, by when their owner last had them (accountmail.sweep, on every look at the users tab)
            models.Index(fields=['alive_at'], condition=models.Q(sent_at__isnull=True, error=''),
                         name='account_mails_waiting_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(kind__in=['invitation', 'reset']), name='chk_account_mails_kind'),
        ]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.address}'


class SignIn(models.Model):
    """One sign-in, refused try, held try or sign-out (core.signin, its one writer): when, whose account, what. It is
    what the wait after wrong passwords counts, and what the person's page shows the platform admin. A try at a name no
    account has holds no person and never what was typed. Cleared by the daily job (PlatformSettings.signin_log_days)."""

    class Kind(models.TextChoices):
        IN = 'in', _('Signed in')
        REFUSED = 'refused', _('Wrong password')
        HELD = 'held', _('Held back after wrong passwords')
        OUT = 'out', _('Signed out')
        ENDED = 'ended', _('Signed out: the session’s time was up')

    id = models.BigAutoField(primary_key=True)
    at = models.DateTimeField(_('When'), default=now)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE, related_name='sign_ins')
    kind = models.CharField(_('Kind'), max_length=8, choices=Kind.choices)
    # What the wait counts by: a few signs of a keyed hash of the name, and the id of a browser the person has signed in on
    # (empty: any other). Empty on a sign-out.
    name_key = models.CharField(max_length=8, blank=True)
    browser = models.CharField(max_length=16, blank=True)

    class Meta:
        db_table = 'core_sign_ins'
        ordering = ['-at', '-id']
        verbose_name = _('sign-in')
        verbose_name_plural = _('sign-ins')
        indexes = [models.Index(fields=['name_key', 'browser', 'at'], name='idx_sign_ins_count'),
                   models.Index(fields=['user', '-at'], name='idx_sign_ins_user')]
        constraints = [models.CheckConstraint(condition=models.Q(kind__in=['in', 'refused', 'held', 'out', 'ended']),
                                              name='chk_sign_ins_kind')]

    def __str__(self):
        return f'{self.get_kind_display()} {moment_name(self.at)}'


# The bounds of the platform owner's settings: the database holds them (PlatformSettings' checks) and the form says them.
WINDOW_DAYS = (1, 3650)           # a day back at least; ten years at most, which keeps every date's arithmetic sane
CLOCK_TOLERANCE = (0, 3600)          # seconds: at most the sensors' ingest contract's hour
UNKNOWN_WITHDRAWAL_DAYS = (1, 3650)  # a day at least; ten years at most, as the correction window
MINIMUM_WITHDRAWAL_DEGREE_DAYS = (0, 5000)  # 0: none; ten times the regulation's 500 at most
OFF_TEXT_WITHDRAWAL_FACTOR = (Decimal('1.5'), 5)     # never below the regulation's own: (EU) 2019/6 art. 115 no. 1 d
OFF_TEXT_WITHDRAWAL_DEGREE_DAYS = (25, 500)
SAME_SUBSTANCE_DAYS, TREATMENT_EFFECT_DAYS = (1, 730), (1, 90)
PLAN_HORIZON_DAYS = (7, 3650)        # a week at least; ten years at most (the longest grow-outs are under four)
# The degree-days' rules (farm/water/degree_days.py), food-safety parameters: changed only through the withdrawal guard.
SENSOR_DAY_HOURS = (12, 24)          # the hours of a day with a good reading before a probe's day counts
SENSOR_HOLD_SECONDS = (60, 3600)     # how long one reading stands for the water without a next one: an hour at most
ASSUMPTION_CAP_DAYS = (1, 30)        # the measured days before a gap that cap an assumed temperature
PROBE_SAMPLE_TOLERANCE = (0, 10)     # °C a probe's day and the day's samples may differ before it is said
RATION_TEMPERATURE = (0, 40)         # °C a ration may be read at without a measured one: any water a farm holds fish in
RATION_TEMPERATURE_AGE = (1, 8760)   # hours a measured temperature gives a ration for: an hour at least, a year at most
PLAN_BATCH_CELLS = (1, 5000)         # days of the shift schedule planned in one go: one at least; a bound on one request
# The feed plan (inventory/feed_plan.py): the days a batch is fed on after its target is reached, the days a batch without
# a target is counted over, how soon an order-by day is a warning, how many days before the stock runs out a delivery
# should arrive, and how many days from the day it arrives an order is to cover (a day at least; a year at most).
FEED_PLAN_MARGIN_DAYS = (0, 365)
FEED_PLAN_DEFAULT_DAYS = (1, 3650)
FEED_PLAN_WARNING_DAYS = (0, 365)
FEED_PLAN_ORDER_MARGIN_DAYS = (0, 365)
FEED_PLAN_COVER_DAYS = (1, 365)
# Feeding: above which share (%) of the fish's estimated biomass a day's feed is asked again (farm/feeding/services.py), and
# after how many days since the last measured weight the pages say "weigh soon" and "weigh now" (farm/feeding/read.py).
FEEDING_ACK_PERCENT = (1, 100)
RATION_ACK_FACTOR = (Decimal('1.1'), Decimal('20.0'))    # ... and above how many times the day's ration, of fish with a feeding table
# A unit's capacity bar on a card: from which share (%) of its greatest biomass it is marked (farm/stock/read.py nearly_full).
CAPACITY_HIGH_PERCENT = (1, 100)
WEIGH_DAYS = (1, 365)
# The store (inventory/read.py): how many days before a lot's expiry the overview lists it as expiring; a year at most.
EXPIRY_WARNING_DAYS = (1, 366)
# Signing in (core/signin.py): the wrong passwords before the first wait, that wait, the longest one, and how long the
# record of sign-ins is kept: a month at least (a break-in is looked back on), three years at most (it is about people).
SIGNIN_TRIES = (1, 20)
SIGNIN_WAIT_SECONDS = (5, 900)
SIGNIN_WAIT_MAX_MINUTES = (1, 60)
SIGNIN_LOG_DAYS = (30, 1095)
UNUSUAL_LOSS_PERCENT = (1, 100)
UNUSUAL_WEIGHT_PERCENT = (5, 1000)
# How good a weighed sample is (farm/stock/sampled.py): the fewest fish not asked about, how far the weights of a unit's fish
# spread (their coefficient of variation), and the least feed (kg) that can give a kilo of growth (farm/stock/unusual.py).
LEAST_WEIGHED_FISH = (2, 1000)
WEIGHT_SPREAD_PERCENT = (5, 100)
LEAST_FEED_PER_GROWTH = (Decimal('0.20'), Decimal('2.00'))
UNUSUAL_DOSE_PERCENT = (10, 1000)    # the biomass a dose is worked out on is an estimate: never asked under a tenth
UNUSUAL_BATH_PERCENT = (2, 100)      # ... a bath's water is measured
# Limits the code held until 2026-12 (the cross check, XCK-10): a weighing counts for the monthly report (reports/compute/
# biomass.py), a yearly duty is due soon (reports/duties.py), a repeating task's tasks are made ahead (tasks/services.py),
# the oxygen's two units may differ (farm/water/read.py), a unit marked fresh water looks salted (alarms/sources.py), a
# device is offline (sensors/read.py). And how long before it ends the lead hears of a share's end (experiments/read.py).
REPORT_WEIGHING_DAYS = (1, 366)
DUTY_SOON_DAYS = (1, 366)
TASK_AHEAD_DAYS = (1, 366)
SHARE_ENDING_DAYS = (1, 90)
OXYGEN_TOLERANCE_PCT = (1, 100)
SALTED_WINDOW_DAYS = (2, 31)         # today and the days before it
SALTED_SPREAD_HOURS = (1, 720)       # and less than the window holds
DEVICE_OFFLINE_INTERVALS = (1, 100)
CALIBRATION_SOON_DAYS = (0, 90)      # 0: from the day itself
ROUND_BY_HOUR = (0, 23)               # an hour of the day on the site's clock
ROUND_NAMED_UNTIL_HOUR = (0, 24)      # of the day after; 0: not named on it, 24: all of it
SERVER_SILENT_MINUTES = (10, 1440)   # two runs of the server's heartbeat at least (it comes every five minutes), a day at most
SEA_UNIT_MAX_FISH = (1, 10_000_000)
CAGE_MAX_DENSITY = (1, 300)
FALLOW_MONTHS = (1, 24)
CHITIN_MONTHS = (6, 36)


class PlatformSettings(AuditedModel):
    """The rules the platform owner (the customer the platform is given to) sets for their whole company, one row (a
    database check keeps it one), changed on Company › Administration › Platform settings by who holds Platform settings:
    Edit, every change in the activity log. Nothing reads these columns but core.platform.

    - The correction window: how many days back a daily record (a stock operation, a feeding, a water sample, a movement
      of the store, a plan, a treatment) may be dated, and how old a record may be voided (owner decisions Q3 and Q-F4,
      31 days until the owner sets another). A record older than that stays as it is.
    - Whether a second person must approve the acknowledgement of a medicine-withdrawal warning before what it was given
      for counts (F-164); other critical acknowledgements may join it.
    - How long a medicine withdrawal whose END IS UNKNOWN for want of a rule (no withdrawal row, medicated feed with no
      treatment; never a degree-day withdrawal) holds fish (the owner's decision of 17.11.2026): the days
      after the course's last day (or the medicated feeding's day), 180 until the owner sets another. After them the
      fish are not held and the course is listed as unresolved (farm/health/withdrawal.py, rule 8). A change of it
      goes through the withdrawal guard, which asks when it would free fish held today.
    - How many days ahead a production plan looks (farm/harvest/forecast.py): a target not reached within them is said
      as not reached, 730 until the owner sets another.
    - The default temperature for rations (the owner, 2026-12-01; farm/feeding/ration.py StandIn): what a ration is read
      at where no temperature is measured, no temperature profile is in force and the species has no optimum of its own;
      10.0 °C until the owner sets another. Feed above a ration read at it still counts as growth.
    - How long a measured temperature gives the ration (REVIEW-06-08 L8; owner amendment A11 narrowed): past it, a
      temperature profile in force for the fish gives the ration instead, and the pages say the measured one is too old;
      without a profile the measured one stays, however old. 48 hours until the owner sets another: a farm that measures
      by hand once a day misses a day before its profile takes over, a dead probe is read past within two days.
    - The degree-days' rules (farm/water/degree_days.py; the coordinator's decisions of 26.11.2026, food-safety
      parameters, each changed only through the withdrawal guard): how many hours of a day must hold a good reading
      before a probe's day counts (20), how long one reading stands for the water without a next one (3600 s, never
      more), and how many measured days before a gap cap the species' assumed temperature (7). A closed probe day
      keeps the hours and the hold it was closed with. And how far a probe's day and the day's water samples may
      differ before the withdrawal's text says so (1.0 °C; said only, the lower always counts).
    - How many days of the shift schedule one paint may plan (hr.services.plan_shifts): 500 until the owner sets
      another, which is a full page of fifty people for a week and some more. It bounds what one request may ask.
    - The feed plan (inventory/feed_plan.py, the owner's decisions of 30.11.2026): how many days a batch is fed on after
      the day its target weight is reached (a safety margin, 10), over how many days a batch without a target is
      counted (90), how many days before an order-by day the plan warns (7), and how many days before the stock runs out a
      delivery should arrive (2; the owner's answer of 30.11.2026: order by = runs out − delivery time − these days), and
      how many days from the day it arrives an order is to cover (30: an order a month, and well inside the 90 days a
      batch without a target is counted over, past which no amount can be said).
    - The store (inventory/read.py): how many days before a lot's expiry, a medicine's or a feed's, the Storage overview
      lists it as expiring (30, the value the code held; plan/medicine-stock/SPEC.md 2.3).
    - Signing in (core/signin.py): how many wrong passwords before the next try waits (5), how long it waits first (30 s,
      doubled by each wrong one after it) and at most (15 min), and for how many days the record of sign-ins is kept
      (365). NIST SP 800-63B's shape: a wait that grows and a success that clears it, never a lock.
    - The reports: how many days before a month's end a weighing still counts as the month's biomass (30, D-7), and how many
      days before its deadline a yearly duty is said to be due soon (60).
    - Tasks: how many days ahead a repeating task's tasks are made (14, owner decision 3).
    - Water: by how much an oxygen typed in mg/L and in % may disagree before both are said to be unsure (10 %); whether a CO₂
      nobody measured, worked out past the critical limit, is critical by itself (off: a warning; the owner decides); and when a
      unit marked fresh water looks salted (the owner's decision of 2026-12-02): conductivities that prove salt within the
      last days (7), the first and the last more than some hours apart (24).
    - Sensors: how many of its expected intervals a device may miss before it is offline (3); and how many days before a
      probe's calibration day it is said (7: a week, so that somebody can be planned and the buffers bought).
    - The daily round (farm/stock/looked.py): the hour of a site's day by which somebody has looked for dead fish in every unit
      with fish (12: § 12 and § 16 of akvakulturdriftsforskriften ask it of every day and name no hour; by noon there is half a day
      left to do it in); and the hour of the next day until which a round nobody recorded is still named (12: the same noon, when
      the new day's own round is due; 0: not at all).
    - The server (core/server.py): how many minutes after its heartbeat's last word the Server page says that it is silent and
      no longer how it is (20: four runs missed in a row).
    The alarms' rules (delays, escalation, deadbands) are the alarms app's own reference data, per severity and per
    parameter (alarms.SeverityPolicy, alarms.ParameterDeadband)."""

    singleton = models.BooleanField(default=True, editable=False)
    correction_window_days = models.PositiveSmallIntegerField(
        _('Correction window (days)'), default=31,
        validators=[MinValueValidator(WINDOW_DAYS[0]), MaxValueValidator(WINDOW_DAYS[1])])
    second_approval_withdrawal = models.BooleanField(
        _('A second person approves a withdrawal warning acknowledgement'), default=False)
    unknown_withdrawal_days = models.PositiveSmallIntegerField(
        _('An unknown withdrawal end holds for (days)'), default=180,
        validators=[MinValueValidator(UNKNOWN_WITHDRAWAL_DAYS[0]), MaxValueValidator(UNKNOWN_WITHDRAWAL_DAYS[1])])
    # The least a medicine without a Norwegian withdrawal for the fish holds them (LAW-4): "Ved bruk av legemidler uten
    # annen norsk slaktefrist for fisk, gjelder slaktefrist på minimum 500 døgngrader" (restkontrollforskriften § 9b).
    # The farm's vet confirms it before go-live (docs/ops/GO-LIVE-CHECKLIST.md).
    minimum_withdrawal_degree_days = models.PositiveSmallIntegerField(
        _('Minimum withdrawal without one in the product text (degree-days)'), default=500,
        validators=[MinValueValidator(MINIMUM_WITHDRAWAL_DEGREE_DAYS[0]),
                    MaxValueValidator(MINIMUM_WITHDRAWAL_DEGREE_DAYS[1])])
    # A medicine given in a larger dose or for another length than its product text says: the withdrawal of the text times this,
    # a fraction of days rounded up ((EU) 2019/6 art. 115 no. 1 d and no. 2; Mattilsynet, "Tilbakeholdelsestider (artikkel 115)":
    # "oppgitt tilbakeholdelsestid x 1,5 ved større dose eller annen behandlingslengde enn oppgitt i preparatomtalen"), and where
    # the text says none at all, at least these degree-days ("25 døgngrader hvis den lengste tilbakeholdelsestiden … er null").
    off_text_withdrawal_factor = models.DecimalField(
        _('Withdrawal of a larger dose or another length (times)'), max_digits=3, decimal_places=2, default=Decimal('1.5'),
        validators=[MinValueValidator(OFF_TEXT_WITHDRAWAL_FACTOR[0]), MaxValueValidator(OFF_TEXT_WITHDRAWAL_FACTOR[1])])
    off_text_withdrawal_degree_days = models.PositiveSmallIntegerField(
        _('The same where the product text says none (degree-days)'), default=25,
        validators=[MinValueValidator(OFF_TEXT_WITHDRAWAL_DEGREE_DAYS[0]),
                    MaxValueValidator(OFF_TEXT_WITHDRAWAL_DEGREE_DAYS[1])])
    # How far back (and, of a treatment recorded late, ahead) the same substance given to the same fish is asked about
    # (farm/health/repeated.py), and how long after its last day the effect of a treatment nobody has evaluated is a thing to do
    # (farm/health/effect.py; luseforskriften § 9 asks the evaluation and gives no days). No rule gives either number: 90 is more than one
    # generation of sea lice, 14 is two weekly counts.
    same_substance_days = models.PositiveSmallIntegerField(
        _('The same substance again is asked about within (days)'), default=90,
        validators=[MinValueValidator(SAME_SUBSTANCE_DAYS[0]), MaxValueValidator(SAME_SUBSTANCE_DAYS[1])])
    treatment_effect_days = models.PositiveSmallIntegerField(
        _('The effect of a treatment is to be evaluated within (days)'), default=14,
        validators=[MinValueValidator(TREATMENT_EFFECT_DAYS[0]), MaxValueValidator(TREATMENT_EFFECT_DAYS[1])])
    # How far ahead of the server's clock a value may be stamped and still count as fresh (farm/water/freshness.py): at
    # most the sensors' ingest contract's hour (evaluate.MAX_AHEAD). 300 s is the value the code held (cross review F10).
    clock_tolerance_seconds = models.PositiveIntegerField(
        _('Clock tolerance (seconds)'), default=300,
        validators=[MinValueValidator(CLOCK_TOLERANCE[0]), MaxValueValidator(CLOCK_TOLERANCE[1])])
    sensor_day_hours = models.PositiveSmallIntegerField(
        _('A probe day needs readings in (hours)'), default=20,
        validators=[MinValueValidator(SENSOR_DAY_HOURS[0]), MaxValueValidator(SENSOR_DAY_HOURS[1])])
    sensor_hold_seconds = models.PositiveIntegerField(
        _('A probe reading stands for (seconds)'), default=3600,
        validators=[MinValueValidator(SENSOR_HOLD_SECONDS[0]), MaxValueValidator(SENSOR_HOLD_SECONDS[1])])
    assumption_cap_days = models.PositiveSmallIntegerField(
        _('Days before a gap that cap an assumed temperature'), default=7,
        validators=[MinValueValidator(ASSUMPTION_CAP_DAYS[0]), MaxValueValidator(ASSUMPTION_CAP_DAYS[1])])
    probe_sample_tolerance_c = models.DecimalField(
        _('Probe and samples may differ by (°C)'), max_digits=3, decimal_places=1, default=Decimal('1.0'),
        validators=[MinValueValidator(PROBE_SAMPLE_TOLERANCE[0]), MaxValueValidator(PROBE_SAMPLE_TOLERANCE[1])])

    plan_horizon_days = models.PositiveSmallIntegerField(
        _('A production plan looks ahead (days)'), default=730,
        validators=[MinValueValidator(PLAN_HORIZON_DAYS[0]), MaxValueValidator(PLAN_HORIZON_DAYS[1])])
    ration_default_temperature_c = models.DecimalField(
        _('Default temperature for rations (°C)'), max_digits=3, decimal_places=1, default=Decimal('10.0'),
        validators=[MinValueValidator(RATION_TEMPERATURE[0]), MaxValueValidator(RATION_TEMPERATURE[1])])
    ration_temperature_max_age_hours = models.PositiveSmallIntegerField(
        _('A measured temperature gives the ration for (hours)'), default=48,
        validators=[MinValueValidator(RATION_TEMPERATURE_AGE[0]), MaxValueValidator(RATION_TEMPERATURE_AGE[1])])
    plan_batch_cells = models.PositiveSmallIntegerField(
        _('Days planned in one go on the shift schedule'), default=500,
        validators=[MinValueValidator(PLAN_BATCH_CELLS[0]), MaxValueValidator(PLAN_BATCH_CELLS[1])])
    feed_plan_margin_days = models.PositiveSmallIntegerField(
        _('Feed plan: fed on after the target (days)'), default=10,
        validators=[MinValueValidator(FEED_PLAN_MARGIN_DAYS[0]), MaxValueValidator(FEED_PLAN_MARGIN_DAYS[1])])
    feed_plan_default_days = models.PositiveSmallIntegerField(
        _('Feed plan: a batch without a target counts (days)'), default=90,
        validators=[MinValueValidator(FEED_PLAN_DEFAULT_DAYS[0]), MaxValueValidator(FEED_PLAN_DEFAULT_DAYS[1])])
    feed_plan_warning_days = models.PositiveSmallIntegerField(
        _('Feed plan: warn this many days before the order-by day'), default=7,
        validators=[MinValueValidator(FEED_PLAN_WARNING_DAYS[0]), MaxValueValidator(FEED_PLAN_WARNING_DAYS[1])])
    feed_plan_order_margin_days = models.PositiveSmallIntegerField(
        _('Feed plan: a delivery arrives this many days before the stock runs out'), default=2,
        validators=[MinValueValidator(FEED_PLAN_ORDER_MARGIN_DAYS[0]), MaxValueValidator(FEED_PLAN_ORDER_MARGIN_DAYS[1])])
    feed_plan_cover_days = models.PositiveSmallIntegerField(
        _('Feed plan: an order covers this many days from the day it arrives'), default=30,
        validators=[MinValueValidator(FEED_PLAN_COVER_DAYS[0]), MaxValueValidator(FEED_PLAN_COVER_DAYS[1])])
    feeding_ack_percent = models.PositiveSmallIntegerField(
        _('Feeding: a day’s feed above this much of the biomass is asked again (%)'), default=10,
        validators=[MinValueValidator(FEEDING_ACK_PERCENT[0]), MaxValueValidator(FEEDING_ACK_PERCENT[1])])
    ration_ack_factor = models.DecimalField(
        _('Feeding: a day’s feed above this many times the ration is asked again'), max_digits=3, decimal_places=1,
        default=Decimal('2.0'),
        validators=[MinValueValidator(RATION_ACK_FACTOR[0]), MaxValueValidator(RATION_ACK_FACTOR[1])])
    capacity_high_percent = models.PositiveSmallIntegerField(
        _('A unit is nearly full above this much of its capacity (%)'), default=80,
        validators=[MinValueValidator(CAPACITY_HIGH_PERCENT[0]), MaxValueValidator(CAPACITY_HIGH_PERCENT[1])])
    weigh_soon_days = models.PositiveSmallIntegerField(
        _('Feeding: “Weigh soon” after this many days without a measured weight'), default=14,
        validators=[MinValueValidator(WEIGH_DAYS[0]), MaxValueValidator(WEIGH_DAYS[1])])
    weigh_now_days = models.PositiveSmallIntegerField(
        _('Feeding: “Weigh now” after this many days without a measured weight'), default=28,
        validators=[MinValueValidator(WEIGH_DAYS[0]), MaxValueValidator(WEIGH_DAYS[1])])
    expiry_warning_days = models.PositiveSmallIntegerField(
        _('Store: a lot is expiring this many days before its expiry date'), default=30,
        validators=[MinValueValidator(EXPIRY_WARNING_DAYS[0]), MaxValueValidator(EXPIRY_WARNING_DAYS[1])])
    signin_tries = models.PositiveSmallIntegerField(
        _('Wrong passwords before a wait'), default=5,
        validators=[MinValueValidator(SIGNIN_TRIES[0]), MaxValueValidator(SIGNIN_TRIES[1])])
    signin_wait_seconds = models.PositiveSmallIntegerField(
        _('The first wait (seconds)'), default=30,
        validators=[MinValueValidator(SIGNIN_WAIT_SECONDS[0]), MaxValueValidator(SIGNIN_WAIT_SECONDS[1])])
    signin_wait_max_minutes = models.PositiveSmallIntegerField(
        _('The longest wait (minutes)'), default=15,
        validators=[MinValueValidator(SIGNIN_WAIT_MAX_MINUTES[0]), MaxValueValidator(SIGNIN_WAIT_MAX_MINUTES[1])])
    signin_log_days = models.PositiveSmallIntegerField(
        _('Sign-ins are kept for (days)'), default=365,
        validators=[MinValueValidator(SIGNIN_LOG_DAYS[0]), MaxValueValidator(SIGNIN_LOG_DAYS[1])])
    unusual_loss_percent = models.PositiveSmallIntegerField(
        _('Ask about a loss or a recount above (% of the fish)'), default=10,
        validators=[MinValueValidator(UNUSUAL_LOSS_PERCENT[0]), MaxValueValidator(UNUSUAL_LOSS_PERCENT[1])])
    unusual_weight_percent = models.PositiveSmallIntegerField(
        _('Ask about a weight this far from the estimate (%)'), default=50,
        validators=[MinValueValidator(UNUSUAL_WEIGHT_PERCENT[0]), MaxValueValidator(UNUSUAL_WEIGHT_PERCENT[1])])
    least_weighed_fish = models.PositiveSmallIntegerField(
        _('Ask about a weighing of fewer fish than'), default=30,
        validators=[MinValueValidator(LEAST_WEIGHED_FISH[0]), MaxValueValidator(LEAST_WEIGHED_FISH[1])])
    weight_spread_percent = models.PositiveSmallIntegerField(
        _('The weights of a unit’s fish spread by (%)'), default=25,
        validators=[MinValueValidator(WEIGHT_SPREAD_PERCENT[0]), MaxValueValidator(WEIGHT_SPREAD_PERCENT[1])])
    least_feed_per_growth = models.DecimalField(
        _('The least feed that can give a kilo of growth (kg)'), max_digits=3, decimal_places=2, default=Decimal('0.50'),
        validators=[MinValueValidator(LEAST_FEED_PER_GROWTH[0]), MaxValueValidator(LEAST_FEED_PER_GROWTH[1])])
    unusual_dose_percent = models.PositiveSmallIntegerField(
        _('Ask about an amount of medicine this far from its dose (%)'), default=50,
        validators=[MinValueValidator(UNUSUAL_DOSE_PERCENT[0]), MaxValueValidator(UNUSUAL_DOSE_PERCENT[1])])
    unusual_bath_percent = models.PositiveSmallIntegerField(
        _('Ask about the medicine of a bath this far above its dose (%)'), default=10,
        validators=[MinValueValidator(UNUSUAL_BATH_PERCENT[0]), MaxValueValidator(UNUSUAL_BATH_PERCENT[1])])
    report_weighing_days = models.PositiveSmallIntegerField(
        _('Monthly report: a weighing counts for (days)'), default=30,
        validators=[MinValueValidator(REPORT_WEIGHING_DAYS[0]), MaxValueValidator(REPORT_WEIGHING_DAYS[1])])
    duty_soon_days = models.PositiveSmallIntegerField(
        _('Yearly duties: due soon this many days before'), default=60,
        validators=[MinValueValidator(DUTY_SOON_DAYS[0]), MaxValueValidator(DUTY_SOON_DAYS[1])])
    task_ahead_days = models.PositiveSmallIntegerField(
        _('Recurring tasks are planned ahead (days)'), default=14,
        validators=[MinValueValidator(TASK_AHEAD_DAYS[0]), MaxValueValidator(TASK_AHEAD_DAYS[1])])
    share_ending_days = models.PositiveSmallIntegerField(
        _('The lead is told before a share ends (days)'), default=7,
        validators=[MinValueValidator(SHARE_ENDING_DAYS[0]), MaxValueValidator(SHARE_ENDING_DAYS[1])])
    oxygen_tolerance_pct = models.PositiveSmallIntegerField(
        _('Oxygen in mg/L and in % may differ by (%)'), default=10,
        validators=[MinValueValidator(OXYGEN_TOLERANCE_PCT[0]), MaxValueValidator(OXYGEN_TOLERANCE_PCT[1])])
    calculated_co2_counts = models.BooleanField(
        _('A calculated CO₂ past the critical limit is critical'), default=False)
    salted_window_days = models.PositiveSmallIntegerField(
        _('Looks salted: proofs of salt within the last (days)'), default=7,
        validators=[MinValueValidator(SALTED_WINDOW_DAYS[0]), MaxValueValidator(SALTED_WINDOW_DAYS[1])])
    salted_spread_hours = models.PositiveSmallIntegerField(
        _('Looks salted: the first and last proof more than (hours) apart'), default=24,
        validators=[MinValueValidator(SALTED_SPREAD_HOURS[0]), MaxValueValidator(SALTED_SPREAD_HOURS[1])])
    device_offline_intervals = models.PositiveSmallIntegerField(
        _('A device is offline after (missed intervals)'), default=3,
        validators=[MinValueValidator(DEVICE_OFFLINE_INTERVALS[0]), MaxValueValidator(DEVICE_OFFLINE_INTERVALS[1])])
    calibration_soon_days = models.PositiveSmallIntegerField(
        _('A probe’s calibration is said ahead (days)'), default=7,
        validators=[MinValueValidator(CALIBRATION_SOON_DAYS[0]), MaxValueValidator(CALIBRATION_SOON_DAYS[1])])
    round_by_hour = models.PositiveSmallIntegerField(
        _('The daily round is done by (hour of the day)'), default=12,
        validators=[MinValueValidator(ROUND_BY_HOUR[0]), MaxValueValidator(ROUND_BY_HOUR[1])])
    round_named_until_hour = models.PositiveSmallIntegerField(
        _('Yesterday’s forgotten round is named until (hour of the day)'), default=12,
        validators=[MinValueValidator(ROUND_NAMED_UNTIL_HOUR[0]), MaxValueValidator(ROUND_NAMED_UNTIL_HOUR[1])])
    server_silent_minutes = models.PositiveSmallIntegerField(
        _('The server is silent after (minutes)'), default=20,
        validators=[MinValueValidator(SERVER_SILENT_MINUTES[0]), MaxValueValidator(SERVER_SILENT_MINUTES[1])])
    # akvakulturdriftsforskriften § 47a and § 40 fifth paragraph (LAW-9, LAW-10; farm/stock/at_sea.py)
    sea_unit_max_fish = models.PositiveIntegerField(
        _('Fish in one production unit at sea, at most'), default=200_000,
        validators=[MinValueValidator(SEA_UNIT_MAX_FISH[0]), MaxValueValidator(SEA_UNIT_MAX_FISH[1])])
    # § 25 second paragraph (LAW-7)
    cage_max_density = models.DecimalField(
        _('Salmon and rainbow trout in an open cage, at most (kg/m³)'), max_digits=5, decimal_places=2, default=25,
        validators=[MinValueValidator(CAGE_MAX_DENSITY[0]), MaxValueValidator(CAGE_MAX_DENSITY[1])])
    fallow_months = models.PositiveSmallIntegerField(
        _('A site at sea stands fallow after a production cycle for (months)'), default=2,
        validators=[MinValueValidator(FALLOW_MONTHS[0]), MaxValueValidator(FALLOW_MONTHS[1])])
    # akvakulturdriftsforskriften § 15a (LAW-11; farm/health/chitin.py)
    chitin_months = models.PositiveSmallIntegerField(
        _('Between two courses of a chitin synthesis inhibitor in the feed on a site (months)'), default=6,
        validators=[MinValueValidator(CHITIN_MONTHS[0]), MaxValueValidator(CHITIN_MONTHS[1])])

    class Meta:
        db_table = 'platform_settings'
        verbose_name = _('platform settings')
        verbose_name_plural = _('platform settings')
        constraints = [
            models.UniqueConstraint(fields=['singleton'], name='uq_platform_settings_singleton'),
            models.CheckConstraint(condition=models.Q(singleton=True), name='chk_platform_settings_singleton'),
            models.CheckConstraint(
                condition=models.Q(correction_window_days__gte=WINDOW_DAYS[0], correction_window_days__lte=WINDOW_DAYS[1]),
                name='chk_platform_settings_window'),
            models.CheckConstraint(
                condition=models.Q(clock_tolerance_seconds__gte=CLOCK_TOLERANCE[0],
                                   clock_tolerance_seconds__lte=CLOCK_TOLERANCE[1]),
                name='chk_platform_settings_clock_tolerance'),
            models.CheckConstraint(
                condition=models.Q(unknown_withdrawal_days__gte=UNKNOWN_WITHDRAWAL_DAYS[0],
                                   unknown_withdrawal_days__lte=UNKNOWN_WITHDRAWAL_DAYS[1]),
                name='chk_platform_settings_unknown_withdrawal'),
            models.CheckConstraint(
                condition=models.Q(minimum_withdrawal_degree_days__gte=MINIMUM_WITHDRAWAL_DEGREE_DAYS[0],
                                   minimum_withdrawal_degree_days__lte=MINIMUM_WITHDRAWAL_DEGREE_DAYS[1]),
                name='chk_platform_settings_minimum_withdrawal'),
            models.CheckConstraint(
                condition=models.Q(off_text_withdrawal_factor__gte=OFF_TEXT_WITHDRAWAL_FACTOR[0],
                                   off_text_withdrawal_factor__lte=OFF_TEXT_WITHDRAWAL_FACTOR[1],
                                   off_text_withdrawal_degree_days__gte=OFF_TEXT_WITHDRAWAL_DEGREE_DAYS[0],
                                   off_text_withdrawal_degree_days__lte=OFF_TEXT_WITHDRAWAL_DEGREE_DAYS[1]),
                name='chk_platform_settings_off_text_withdrawal'),
            *(models.CheckConstraint(condition=models.Q(**{f'{field}__gte': bounds[0], f'{field}__lte': bounds[1]}),
                                     name=f'chk_platform_settings_{field}')
              for field, bounds in (('same_substance_days', SAME_SUBSTANCE_DAYS),
                                    ('treatment_effect_days', TREATMENT_EFFECT_DAYS))),
            models.CheckConstraint(
                condition=models.Q(plan_horizon_days__gte=PLAN_HORIZON_DAYS[0],
                                   plan_horizon_days__lte=PLAN_HORIZON_DAYS[1]),
                name='chk_platform_settings_plan_horizon'),
            models.CheckConstraint(
                condition=models.Q(ration_default_temperature_c__gte=RATION_TEMPERATURE[0],
                                   ration_default_temperature_c__lte=RATION_TEMPERATURE[1]),
                name='chk_platform_settings_ration_temperature'),
            models.CheckConstraint(
                condition=models.Q(ration_temperature_max_age_hours__gte=RATION_TEMPERATURE_AGE[0],
                                   ration_temperature_max_age_hours__lte=RATION_TEMPERATURE_AGE[1]),
                name='chk_platform_settings_ration_temperature_age'),
            models.CheckConstraint(
                condition=models.Q(sensor_day_hours__gte=SENSOR_DAY_HOURS[0], sensor_day_hours__lte=SENSOR_DAY_HOURS[1]),
                name='chk_platform_settings_sensor_day_hours'),
            models.CheckConstraint(
                condition=models.Q(sensor_hold_seconds__gte=SENSOR_HOLD_SECONDS[0],
                                   sensor_hold_seconds__lte=SENSOR_HOLD_SECONDS[1]),
                name='chk_platform_settings_sensor_hold'),
            models.CheckConstraint(
                condition=models.Q(assumption_cap_days__gte=ASSUMPTION_CAP_DAYS[0],
                                   assumption_cap_days__lte=ASSUMPTION_CAP_DAYS[1]),
                name='chk_platform_settings_cap_days'),
            models.CheckConstraint(
                condition=models.Q(probe_sample_tolerance_c__gte=PROBE_SAMPLE_TOLERANCE[0],
                                   probe_sample_tolerance_c__lte=PROBE_SAMPLE_TOLERANCE[1]),
                name='chk_platform_settings_probe_tolerance'),
            models.CheckConstraint(
                condition=models.Q(plan_batch_cells__gte=PLAN_BATCH_CELLS[0], plan_batch_cells__lte=PLAN_BATCH_CELLS[1]),
                name='chk_platform_settings_plan_batch'),
            *[models.CheckConstraint(
                condition=models.Q(**{f'{name}__gte': low, f'{name}__lte': high}), name=f'chk_platform_settings_{name}')
              for name, (low, high) in (('feed_plan_margin_days', FEED_PLAN_MARGIN_DAYS),
                                        ('feed_plan_default_days', FEED_PLAN_DEFAULT_DAYS),
                                        ('feed_plan_warning_days', FEED_PLAN_WARNING_DAYS),
                                        ('feed_plan_order_margin_days', FEED_PLAN_ORDER_MARGIN_DAYS),
                                        ('feed_plan_cover_days', FEED_PLAN_COVER_DAYS),
                                        ('feeding_ack_percent', FEEDING_ACK_PERCENT), ('weigh_soon_days', WEIGH_DAYS),
                                        ('ration_ack_factor', RATION_ACK_FACTOR),
                                        ('capacity_high_percent', CAPACITY_HIGH_PERCENT),
                                        ('weigh_now_days', WEIGH_DAYS),
                                        ('expiry_warning_days', EXPIRY_WARNING_DAYS), ('signin_tries', SIGNIN_TRIES),
                                        ('signin_wait_seconds', SIGNIN_WAIT_SECONDS),
                                        ('signin_wait_max_minutes', SIGNIN_WAIT_MAX_MINUTES),
                                        ('signin_log_days', SIGNIN_LOG_DAYS),
                                        ('unusual_loss_percent', UNUSUAL_LOSS_PERCENT),
                                        ('unusual_weight_percent', UNUSUAL_WEIGHT_PERCENT),
                                        ('unusual_dose_percent', UNUSUAL_DOSE_PERCENT),
                                        ('unusual_bath_percent', UNUSUAL_BATH_PERCENT),
                                        ('least_weighed_fish', LEAST_WEIGHED_FISH),
                                        ('weight_spread_percent', WEIGHT_SPREAD_PERCENT),
                                        ('least_feed_per_growth', LEAST_FEED_PER_GROWTH),
                                        ('report_weighing_days', REPORT_WEIGHING_DAYS),
                                        ('duty_soon_days', DUTY_SOON_DAYS), ('task_ahead_days', TASK_AHEAD_DAYS),
                                        ('share_ending_days', SHARE_ENDING_DAYS),
                                        ('oxygen_tolerance_pct', OXYGEN_TOLERANCE_PCT),
                                        ('salted_window_days', SALTED_WINDOW_DAYS),
                                        ('salted_spread_hours', SALTED_SPREAD_HOURS),
                                        ('device_offline_intervals', DEVICE_OFFLINE_INTERVALS),
                                        ('calibration_soon_days', CALIBRATION_SOON_DAYS),
                                        ('round_by_hour', ROUND_BY_HOUR), ('round_named_until_hour', ROUND_NAMED_UNTIL_HOUR),
                                        ('server_silent_minutes', SERVER_SILENT_MINUTES),
                                        ('sea_unit_max_fish', SEA_UNIT_MAX_FISH), ('fallow_months', FALLOW_MONTHS),
                                        ('cage_max_density', CAGE_MAX_DENSITY), ('chitin_months', CHITIN_MONTHS))],
            models.CheckConstraint(
                condition=models.Q(weigh_soon_days__lt=models.F('weigh_now_days')),
                name='chk_platform_settings_weigh_order',
                violation_error_message=_('“Weigh soon” comes before “Weigh now”.')),
            # proofs further apart than the window are never found: the warning would be off without a word
            models.CheckConstraint(
                condition=models.Q(salted_spread_hours__lt=models.F('salted_window_days') * 24),
                name='chk_platform_settings_salted',
                violation_error_message=_('The first and last proof of salt must fit in the window: fewer hours apart '
                                          'than its days hold.')),
            # Changed, never deleted: a DELETE is refused by the database too (core 0015, KeepRows).
            models.CheckConstraint(condition=models.Q(is_deleted=False), name='chk_platform_settings_kept'),
        ]

    def __str__(self):
        return str(_('Platform settings'))

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from . import platform
        platform.forget()                 # the request that saved it reads the new row from now on

    @classmethod
    def get(cls):
        """The one row, made by the migration (core 0009) and kept by the database (core 0015: never deleted). A read
        only: a database without it is broken, and says so here (DoesNotExist) rather than run on defaults."""
        return cls.objects.get()


class EntryKey(models.Model):
    """The key a new-record form carries (core.crud.ENTRY_KEY) and the record its first sending created, for every
    kind of record (F-232): the same form sent twice, by a double click, a retried request or two sendings at once,
    creates one record, and the second sending opens it. The key is the primary key, so of two sendings at once the
    second one's insert waits for the first one's transaction and is then refused. Written in the transaction that
    creates the record. Read by the form path, to find the record a key created, and by the page of the record as
    recorded (core.already.page, core:recorded), whose address carries the key: the link only the sender of the form is
    shown (review D7-4)."""

    key = models.UUIDField(primary_key=True)
    entity_type = models.CharField(max_length=100)    # the record's model, as app_label.model_name
    entity_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    # What the form held when it was sent (core.already.values), so that a second sending is told whether it changed
    # anything (review D5-1); None: a form sent outside core.already.sending (a tab's new-record form).
    sent = models.JSONField(null=True, blank=True)

    class Meta:
        db_table = 'entry_keys'
        # the keys that still keep what their form held, by age: what the daily clear_kept_sendings reads (review D7-6)
        indexes = [models.Index(fields=['created_at'], name='entry_keys_kept_idx', condition=models.Q(sent__isnull=False))]

    @classmethod
    def note(cls, key, record):
        """Stores `key` with `record`. A key that already stands for a record of another kind (a form's key sent with
        another form: tampering or a broken client) is refused with a reason (cross review F7c); one of the same kind
        is the same form sent twice at once, and its insert waits for the other and is refused by the primary key,
        which the caller answers by opening the other's record."""
        label = record._meta.label_lower
        if cls.objects.filter(key=key).exclude(entity_type=label).exists():
            raise ValidationError({NON_FIELD_ERRORS: gettext(
                'This form was sent before for another record: open it again and send it anew.')})
        from .already import sent
        cls.objects.create(key=key, entity_type=label, entity_id=str(record.pk), sent=sent(key))

    @classmethod
    def record_of(cls, key, model):
        """The record of `model` the form with `key` created; None when none did."""
        entity_id = (cls.objects.filter(key=key, entity_type=model._meta.label_lower)
                     .values_list('entity_id', flat=True).first())
        return None if entity_id is None else model._base_manager.filter(pk=entity_id).first()

    @staticmethod
    def posted(data):
        """The key a posted form carries ({% entry_key %}), or None: a form without one, or a text that is none."""
        from .crud import ENTRY_KEY
        try:
            return uuid.UUID(data.get(ENTRY_KEY, ''))
        except ValueError:
            return None


class DetachedLink(models.Model):
    """A link a delete cleared on a record that stays (SET_NULL, core.softdelete.execute), kept so that the restore of
    that delete puts it back (core.softdelete.restore; behaviour catalogue 2-G9: a system's units had to be put back into
    it by hand, one by one): the record (its model, as app_label.model_name, and its id), the link, what it pointed at,
    and the delete's moment, by which the restore finds it. Written by the delete and removed by the restore that reads it, each in its own
    transaction; a row about a confidential record is hidden with it (core.sealing ABOUT)."""

    entity_type = models.CharField(max_length=100)          # the record whose link was cleared
    entity_id = models.CharField(max_length=64)
    link = models.CharField(max_length=100)                 # the link's field name
    target_type = models.CharField(max_length=100)          # what it pointed at, as app_label.model_name
    target_id = models.CharField(max_length=64)
    deleted_at = models.DateTimeField()                     # the delete's moment: the target's deleted_at

    class Meta:
        db_table = 'core_detached_links'
        default_permissions = ()        # nobody is given it: the delete and its restore alone write and read it
        indexes = [models.Index(fields=['target_type', 'target_id', 'deleted_at'], name='detached_links_target_idx')]


class Rev(models.Model):
    """The revision of one (scope, key): moved by the database whenever a tracked row changes (core.rev), read by a
    stored figure to prove it is still valid. Derived, written by the system, safe to rebuild (`manage.py
    core_rev_rebuild`)."""

    pk = models.CompositePrimaryKey('scope', 'key')
    scope = models.CharField(max_length=40)
    key = models.CharField(max_length=64, db_default='0')
    rev = models.BigIntegerField(db_default=0)
    dirty_epoch = models.BigIntegerField(db_default=0)
    dirty_from = models.DateField(null=True)

    class Meta:
        db_table = 'core_rev'
        constraints = [models.CheckConstraint(condition=models.Q(rev__gte=0), name='chk_core_rev_rev')]

    def __str__(self):
        return f'{self.scope}:{self.key}:{self.rev}'


class RowVersionManager(SealedMixin, models.Manager):
    """The versions as the person looking may read them (the database viewer): none of a row whose past or present is
    hidden from them (core.sealing's ABOUT rule, core.versions.sealed_out)."""


class RowVersion(models.Model):
    """One version of a kept row (core.versions): the row's values, whole, and the moments between which they were the
    row's. Written by the database only, by the triggers of each kept table (core.operations.version_triggers, each
    function a DefinerTrigger run as its owner): the app's role may read these rows, never write them
    (deploy/db/sql/grants.sql). Read by identity, through core.versions.as_of."""

    id = models.BigAutoField(primary_key=True)
    table_name = models.CharField(_('Table'), max_length=63)
    row_id = models.CharField(_('Row'), max_length=64)
    valid_from = models.DateTimeField(_('Valid from'))
    valid_to = models.DateTimeField(_('Valid to'), null=True, blank=True)
    data = models.JSONField(_('Values'))

    objects = RowVersionManager()

    class Meta:
        db_table = 'core_row_versions'
        verbose_name = _('row version')
        verbose_name_plural = _('row versions')
        constraints = [
            models.CheckConstraint(condition=models.Q(valid_to__isnull=True)
                                   | models.Q(valid_to__gte=models.F('valid_from')),
                                   name='chk_core_row_versions_span'),
            # No two versions of a row overlap (an open one runs to infinity, so a row has one open at most); its
            # index is the one core.versions.as_of reads a moment's versions of a table by.
            ExclusionConstraint(name='excl_core_row_versions_span', expressions=[
                (models.F('table_name'), RangeOperators.EQUAL), (models.F('row_id'), RangeOperators.EQUAL),
                (InstantRange(models.F('valid_from'), models.F('valid_to'), models.Value('[)')),
                 RangeOperators.OVERLAPS)]),
        ]

    def __str__(self):
        return f'{self.table_name}:{self.row_id}@{moment_name(self.valid_from, seconds=True)}'


class KeptTable(models.Model):
    """Since when a kept table's versions are kept (core.versions): the moment of the migration that made its triggers
    (core.operations.version_triggers) and gave its rows their first versions (core.operations.KeepVersions). A row's
    values before it are those it had at that moment (its first version runs from when it was made; an assignment's days
    from the activity log), so a plan from a start before it says where the history starts."""

    table_name = models.CharField(_('Table'), max_length=63, primary_key=True)
    kept_since = models.DateTimeField(_('Kept since'))

    class Meta:
        db_table = 'core_kept_tables'
        verbose_name = _('kept table')
        verbose_name_plural = _('kept tables')

    def __str__(self):
        return self.table_name


class AccessKind(models.TextChoices):
    """Why a confidential record was read (core.sealing.log_access)."""
    VIEW = 'view', _('Viewed')
    EXPORT = 'export', _('Exported')
    DENIED = 'denied', _('Refused')
    OVERSEE = 'oversee', _('Oversaw')
    SUPPORT = 'support', _('Support read')


class AccessEvent(models.Model):
    """Who read which confidential record, when and how: the one read log (the activity log is for changes). Rows are
    append-only, as the activity log's: a database trigger (migration 0015) refuses UPDATE and DELETE. The person is
    kept by id and by the name they had, with no database link, so the row outlives an account."""

    Kind = AccessKind

    id = models.BigAutoField(primary_key=True)
    at = models.DateTimeField(_('When'), default=now)
    user_id = models.IntegerField(_('Person id'), null=True, blank=True)
    user_name = models.CharField(_('Person'), max_length=150)
    kind = models.CharField(_('Kind'), max_length=8, choices=AccessKind.choices)
    entity_type = models.CharField(_('Record type'), max_length=64)
    entity_id = models.CharField(_('Record'), max_length=64)
    part = models.CharField(_('Part'), max_length=8, blank=True)
    route = models.CharField(_('Page'), max_length=120, blank=True)
    # Why, where the person had to say it (an export of the database viewer).
    reason = models.CharField(_('Reason'), max_length=300, blank=True)

    class Meta:
        db_table = 'core_access_events'
        ordering = ['-at', '-id']
        verbose_name = _('read of a confidential record')
        verbose_name_plural = _('reads of confidential records')
        indexes = [models.Index(fields=['entity_type', 'entity_id', 'at'], name='idx_access_events_entity'),
                   models.Index(fields=['user_name', 'at'], name='idx_access_events_user')]
        constraints = [models.CheckConstraint(condition=models.Q(kind__in=AccessKind.values),
                                              name='chk_access_events_kind')]

    def __str__(self):
        return f'{self.user_name} {lower(self.get_kind_display())} {self.entity_type} {self.entity_id}'


class ServerLineState(models.TextChoices):
    """A check of the farm server's heartbeat at its last run."""
    OK = 'ok', _('In order')
    NONE = 'none', _('Not yet')
    WARNING = 'warning', _('Warning')
    FAILING = 'failing', _('Not in order')


class ServerLine(models.Model):
    """What the farm server's heartbeat found at its last run (deploy/scripts/heartbeat.sh, every five minutes): each check by
    its name with its state, never the words of its line, which may name the server's folders and addresses; and the facts
    no check judges, without a state: a moment (the last backup) or an amount (how full the disk is, in %). Written whole at
    every run by the database's backup role, which may write this table and no other; the app reads it and may not write it
    (deploy/db/sql/grants.sql). `said_at` is the database's own: the writer may not give it. Read by core.server."""

    State = ServerLineState

    name = models.CharField(_('Name'), max_length=80, primary_key=True)
    state = models.CharField(_('State'), max_length=8, blank=True, choices=ServerLineState.choices)
    moment = models.DateTimeField(_('Moment'), null=True, blank=True)
    amount = models.PositiveSmallIntegerField(_('Amount'), null=True, blank=True)
    said_at = models.DateTimeField(_('Said'), db_default=Now(), editable=False)

    class Meta:
        db_table = 'core_server_lines'
        verbose_name = _('line of the server')
        verbose_name_plural = _('lines of the server')
        default_permissions = ('view',)
        constraints = [
            models.CheckConstraint(condition=models.Q(state__in=ServerLineState.values, moment=None, amount=None)
                                   | models.Q(state='', moment__isnull=False, amount=None)
                                   | models.Q(state='', moment=None, amount__isnull=False),
                                   name='chk_core_server_lines_one_thing'),
            models.CheckConstraint(condition=models.Q(name__regex=r'^[A-Za-z0-9 ._?/-]+$'), name='chk_core_server_lines_name'),
        ]

    def __str__(self):
        return self.name
