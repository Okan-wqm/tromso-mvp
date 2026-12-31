"""The tables the ingest service writes (sensors/CONTRACT.md): plain rows, no version and no soft delete, one writer per
row. Django makes them (migrations) and reads them; a person changes only a dead letter's resolution. Defaults the
writer relies on are database defaults (`db_default`), so a row it inserts without them gets them."""
from django.conf import settings
from django.db import models
from django.db.models import F, Func, IntegerField, Q
from django.db.models.lookups import GreaterThanOrEqual, LessThanOrEqual
from django.utils.translation import gettext_lazy as _

from core.dates import moment_name


MAX_PAYLOAD = 4096                 # the bytes of a message kept: a dead one (but one refused as too old), one listened for
# The largest message the ingest takes (sensors-ingest decode::MAX_PAYLOAD): a dead letter refused as too old holds
# readings and keeps its whole message (the owner's rule: no reading is ever lost).
MAX_MESSAGE = 65536
# The window the rollups' refresh policies look back over (days; sensors 0003, 0019): a reading that arrives late within
# it is taken into both rollups by the next run.
REFRESH_WINDOW_DAYS = 75
# The late limit (days): a message whose device time is older is refused as too old (owner decision of 2026-11-29, the
# sensor-tiers consensus D.1).
LATE_LIMIT_DAYS = 60
# The longest late limit: every reading the ingest takes must arrive inside the refresh window, a day to spare (L + 1 < W).
LATE_LIMIT_MAX = REFRESH_WINDOW_DAYS - 2


def _octets():
    return Func(F('payload'), function='octet_length', output_field=IntegerField())


class Contract(models.Model):
    """The one row both sides of the contract read: its version, the configuration's epoch (a trigger moves it and
    notifies channel `sensors_config` on every change of a table the ingest reads), how far in the future a device's
    time may be before it is replaced by the receive time, and how old a message may be before it is refused as too
    old (the late limit, 60 days: sensors 0020; a CHECK keeps it inside the rollups' refresh window, so every reading
    the ingest takes reaches them). Nothing deletes readings by age (the owner's rule of 2026-11-29, sensors 0017), so
    the contract holds no retention."""

    id = models.SmallIntegerField(primary_key=True, db_default=1)
    schema_version = models.IntegerField(_('Contract version'))
    config_epoch = models.BigIntegerField(_('Configuration epoch'), db_default=0)
    future_skew_s = models.IntegerField(_('Allowed future skew (seconds)'), db_default=60)
    late_limit_days = models.IntegerField(_('Late limit (days)'), db_default=LATE_LIMIT_DAYS)

    class Meta:
        db_table = 'sensors_contract'
        verbose_name = _('ingest contract')
        verbose_name_plural = _('ingest contract')
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name='chk_sensors_contract_singleton'),
            models.CheckConstraint(condition=Q(future_skew_s__gte=0, future_skew_s__lte=3600),
                                   name='chk_sensors_contract_skew'),
            # L + 1 day < the refresh window: a reading the ingest takes is always inside the window the rollups' refresh
            # policies look back over (the sensor-tiers consensus, the hard CHECK L < W).
            models.CheckConstraint(condition=Q(late_limit_days__gte=1, late_limit_days__lte=LATE_LIMIT_MAX),
                                   name='chk_sensors_contract_late_limit'),
        ]

    def __str__(self):
        return f'v{self.schema_version} epoch {self.config_epoch}'


class QualityFlag(models.Model):
    """One bit of a reading's quality (sensors/quality.py, the one definition; seeded by migration 0001)."""

    bit = models.SmallIntegerField(_('Bit'), primary_key=True)
    name = models.CharField(_('Name'), max_length=30, unique=True)
    is_bad = models.BooleanField(_('Bad'))

    class Meta:
        db_table = 'sensors_quality_flag'
        ordering = ['bit']
        verbose_name = _('quality flag')
        verbose_name_plural = _('quality flags')
        constraints = [models.CheckConstraint(condition=Q(bit__in=[1, 2, 4, 8, 16, 32, 64, 128]),
                                              name='chk_sensors_quality_flag_bit')]

    def __str__(self):
        return self.name


class ChannelState(models.Model):
    """The ingest's memory of a channel, one row per channel number, updated in the same transaction as the readings it
    writes: the last value seen and the last good one (what `latest` reads, never the readings), the anchor the
    deadband is measured from (the last STORED value), the run of values not stored since it, and the newest stored
    time (an older value takes the late path)."""

    channel_no = models.IntegerField(_('Channel number'), primary_key=True)
    last_seen_at = models.DateTimeField(_('Last seen at'), null=True)
    last_good_at = models.DateTimeField(_('Last good value at'), null=True)
    last_value = models.FloatField(_('Last good value'), null=True)
    last_value_ts = models.DateTimeField(_('Time of the last good value'), null=True)
    last_quality = models.SmallIntegerField(_('Quality of the last value'), null=True)
    anchor_ts = models.DateTimeField(_('Anchor time'), null=True)
    anchor_value = models.FloatField(_('Anchor value'), null=True)
    anchor_quality = models.SmallIntegerField(_('Anchor quality'), null=True)
    run_n = models.IntegerField(_('Values in the open run'), db_default=0)
    run_sum = models.FloatField(_('Sum of the open run'), null=True)
    run_min = models.FloatField(_('Lowest of the open run'), null=True)
    run_max = models.FloatField(_('Highest of the open run'), null=True)
    # The newest time processed, stored or not: a sample at an older or equal time is late or a duplicate.
    high_ts = models.DateTimeField(_('Newest time processed'), null=True)

    class Meta:
        db_table = 'sensors_channel_state'
        verbose_name = _('channel state')
        verbose_name_plural = _('channel states')
        constraints = [models.CheckConstraint(condition=Q(run_n__gte=0), name='chk_sensors_channel_state_run_n')]

    def __str__(self):
        return f'#{self.channel_no}'


class DeviceState(models.Model):
    """What the ingest has seen of a device: when its last message came, its last sequence number (for monitoring only,
    never a key or a reason to refuse) and how many messages it accepted, took late, dead-lettered or ignored."""

    device_id = models.UUIDField(_('Device'), primary_key=True)
    last_message_at = models.DateTimeField(_('Last message at'), null=True)
    last_seq = models.BigIntegerField(_('Last sequence number'), null=True)
    accepted_total = models.BigIntegerField(_('Accepted'), db_default=0)
    late_total = models.BigIntegerField(_('Late'), db_default=0)
    dead_total = models.BigIntegerField(_('Dead-lettered'), db_default=0)
    ignored_total = models.BigIntegerField(_('Ignored'), db_default=0)

    class Meta:
        db_table = 'sensors_device_state'
        verbose_name = _('device state')
        verbose_name_plural = _('device states')

    def __str__(self):
        return str(self.device_id)


class DeviceListening(models.Model):
    """Until when somebody listens to a device ("Listen for ten minutes" on its form, sensors.services.listen) and the
    newest message that came before then: its first 4096 bytes, its whole size and when it came. Django writes `until`, the
    ingest the message and only while the listening lasts: a message kept for every device at every moment would be
    gigabytes of log a day. A row of its own, so that the device's state, written with every batch, does not carry the
    message with it. Deleted a day after the listening ended (`manage.py sensors_housekeeping`)."""

    device_id = models.UUIDField(_('Device'), primary_key=True)
    until = models.DateTimeField(_('Listened to until'))
    payload = models.BinaryField(_('Payload'), null=True)
    payload_len = models.IntegerField(_('Payload size (bytes)'), null=True)
    received_at = models.DateTimeField(_('Received at'), null=True)

    class Meta:
        db_table = 'sensors_device_listening'
        verbose_name = _('listening to a device')
        verbose_name_plural = _('listening to devices')
        default_permissions = ()             # written by its service only, under Devices: Edit
        constraints = [
            models.CheckConstraint(
                condition=Q(payload__isnull=True, payload_len__isnull=True, received_at__isnull=True)
                | Q(payload__isnull=False, payload_len__isnull=False, received_at__isnull=False,
                    received_at__lt=F('until')), name='chk_sensors_device_listening_message'),
            models.CheckConstraint(condition=LessThanOrEqual(_octets(), MAX_PAYLOAD),
                                   name='chk_sensors_device_listening_payload'),
            models.CheckConstraint(condition=GreaterThanOrEqual(F('payload_len'), _octets()),
                                   name='chk_sensors_device_listening_len'),
        ]

    def __str__(self):
        return str(self.device_id)


class IngestStatus(models.Model):
    """The ingest service's heartbeat per connection: whether it is connected to the broker, how many messages wait,
    when it last committed, what it could not keep. The Sensors overview says from it whether the ingest is alive."""

    connection_id = models.UUIDField(_('Connection'), primary_key=True)
    heartbeat_at = models.DateTimeField(_('Heartbeat at'))
    version = models.CharField(_('Service version'), max_length=50, blank=True, db_default='')
    connected = models.BooleanField(_('Connected'), db_default=False)
    queue_depth = models.IntegerField(_('Messages waiting'), db_default=0)
    last_commit_at = models.DateTimeField(_('Last commit at'), null=True)
    qos0_dropped = models.BigIntegerField(_('QoS 0 messages dropped on a full queue'), db_default=0)
    poison_total = models.BigIntegerField(_('Messages the database refused'), db_default=0)
    # Messages kept from a broker session the broker discarded (the ingest's only copy; sensors-ingest `service::Kept`),
    # each the ingest-wide figure, the same on every connection's row (read with max, as qos0_dropped and poison_total):
    # how many wait to be written now, how many were lost before they were written since the installation (carried over
    # the ingest's restarts, an unclean end's waiting ones counted lost at the next start) and when that count last grew
    # (REVIEW-followups-1 F1-1; contract version 3).
    kept_unwritten = models.BigIntegerField(_('Kept messages not written yet'), db_default=0)
    kept_lost = models.BigIntegerField(_('Messages lost while only the ingest held them'), db_default=0)
    kept_lost_at = models.DateTimeField(_('Last such message lost at'), null=True)

    class Meta:
        db_table = 'sensors_ingest_status'
        verbose_name = _('ingest status')
        verbose_name_plural = _('ingest statuses')
        constraints = [models.CheckConstraint(condition=Q(queue_depth__gte=0), name='chk_sensors_ingest_status_queue'),
                       models.CheckConstraint(condition=Q(kept_unwritten__gte=0, kept_lost__gte=0),
                                              name='chk_sensors_ingest_status_kept')]

    def __str__(self):
        return str(self.connection_id)


class KeptLossAck(models.Model):
    """A person's acknowledgement of the messages lost while only the ingest held them (`IngestStatus.kept_lost`, the
    ingest-wide total since the installation): the total they looked at, who and when. The farm server's heartbeat fails,
    and the Sensors overview's tile is critical, while the ingest's total is above the last acknowledged one
    (deploy/scripts/heartbeat.sh; REVIEW-followups-2 F2-1): a loss is cleared by a person, never by the clock or a
    restart. Written by sensors.services.ack_kept_loss (the page the tile leads to, manage.py ack_kept_loss), logged;
    never changed, never deleted. Django's own: the ingest never reads it."""

    id = models.BigAutoField(primary_key=True)
    total = models.BigIntegerField(_('Messages lost, acknowledged up to'))
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                                        related_name='+', verbose_name=_('Acknowledged by'))
    acknowledged_at = models.DateTimeField(_('Acknowledged at'), auto_now_add=True)

    class Meta:
        db_table = 'sensors_kept_loss_acks'
        ordering = ['-id']
        verbose_name = _('acknowledged loss of kept messages')
        verbose_name_plural = _('acknowledged losses of kept messages')
        default_permissions = ()             # written by its service only, under Connections: Edit
        constraints = [models.CheckConstraint(condition=Q(total__gte=1), name='chk_sensors_kept_loss_acks_total')]

    def __str__(self):
        return f'{self.total} · {moment_name(self.acknowledged_at)}'


class DeadReason(models.TextChoices):
    NOT_JSON = 'not_json', _('Not JSON')
    NO_ROUTE = 'no_route', _('No device publishes on this topic')
    NO_CHANNEL_MATCH = 'no_channel_match', _('No channel of the device matches')
    MISSING_TIME = 'missing_time', _('The time is missing')
    BAD_TIME = 'bad_time', _('The time cannot be read')
    TOO_OLD = 'too_old', _('Older than the late limit')
    MISSING_VALUE = 'missing_value', _('The value is missing')
    BAD_VALUE = 'bad_value', _('The value is not a number')
    OVERSIZE = 'oversize', _('The message is too large')


OVERFLOW = 'overflow'


class DeadLetter(models.Model):
    """A message the ingest could not store, kept as evidence: its topic, why, its first 4096 bytes and how often the
    same message came (one row per connection, topic, reason and payload hash, counted). Beyond 1000 new rows per
    connection and hour the rest are counted on one row whose hash is 'overflow'. Readings are never capped. A person
    marks one resolved; pruned after 90 days (`manage.py sensors_housekeeping`). One refused as too old holds readings
    (no reading is ever lost, the owner's rule): its whole message is kept (up to MAX_MESSAGE), it never folds into the
    overflow row, and it is never pruned."""

    id = models.BigAutoField(primary_key=True)
    connection_id = models.UUIDField(_('Connection'))
    device_id = models.UUIDField(_('Device'), null=True)
    topic = models.CharField(_('Topic'), max_length=255)
    reason = models.CharField(_('Reason'), max_length=20, choices=DeadReason.choices)
    payload_sha256 = models.CharField(_('Payload hash (SHA-256)'), max_length=64)
    payload = models.BinaryField(_('Payload'))
    payload_len = models.IntegerField(_('Payload size (bytes)'))
    count = models.IntegerField(_('Times'), db_default=1)
    first_at = models.DateTimeField(_('First at'))
    last_at = models.DateTimeField(_('Last at'))
    resolved_at = models.DateTimeField(_('Resolved at'), null=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                    verbose_name=_('Resolved by'))

    class Meta:
        db_table = 'sensors_dead_letter'
        ordering = ['-last_at']
        verbose_name = _('dead letter')
        verbose_name_plural = _('dead letters')
        constraints = [
            models.UniqueConstraint(fields=['connection_id', 'topic', 'reason', 'payload_sha256'],
                                    name='uq_sensors_dead_letter_message'),
            models.CheckConstraint(condition=Q(reason__in=DeadReason.values), name='chk_sensors_dead_letter_reason'),
            models.CheckConstraint(condition=Q(payload_sha256__regex=r'^[0-9a-f]{64}$') | Q(payload_sha256=OVERFLOW),
                                   name='chk_sensors_dead_letter_hash'),
            # The first 4096 bytes are kept, the whole message of one refused as too old (it holds readings); the size is
            # the whole message's.
            models.CheckConstraint(condition=Q(LessThanOrEqual(_octets(), MAX_PAYLOAD))
                                   | Q(Q(reason='too_old'), LessThanOrEqual(_octets(), MAX_MESSAGE)),
                                   name='chk_sensors_dead_letter_payload'),
            models.CheckConstraint(condition=GreaterThanOrEqual(F('payload_len'), _octets()), name='chk_sensors_dead_letter_len'),
            models.CheckConstraint(condition=Q(count__gte=1), name='chk_sensors_dead_letter_count'),
            models.CheckConstraint(condition=Q(last_at__gte=F('first_at')), name='chk_sensors_dead_letter_times'),
            models.CheckConstraint(condition=Q(resolved_at__isnull=True) | Q(resolved_at__gte=F('first_at')),
                                   name='chk_sensors_dead_letter_resolved'),
        ]
        indexes = [models.Index(fields=['-last_at'], name='sensors_dead_letter_last_idx')]

    def __str__(self):
        return f'{self.topic}: {self.reason}'

