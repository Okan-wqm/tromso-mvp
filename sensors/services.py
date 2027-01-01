"""The Sensors panel's writes besides its tabs (core.crud) and its named write paths (sensors/bindings.py,
sensors/credentials.py, sensors/alarms.py): resolving a dead letter, acknowledging the messages lost while only the ingest
held them, listening to a device. Rules live here, never in a view (the data-layering audit, L-1)."""
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import Max
from django.utils import timezone

from core import access, audit, sealing
from core.models import AuditLog

from .models import Channel, DeadLetter, DeviceListening, IngestStatus, KeptLossAck

RESOLVE = 'sensors.change_deadletter'


def resolve_dead_letter(user, pk):
    """Marks a dead letter resolved by `user`, now (the cause is dealt with), logged; the message itself stays as it came.
    A letter resolved already is left as it is. The ingest opens it again when the same message comes back
    (sensors-ingest/src/db.rs, dead letters: a recurrence clears `resolved_at`). Returns the letter."""
    access.require(user, RESOLVE)
    with transaction.atomic():
        letter = DeadLetter.objects.select_for_update().get(pk=pk)
        if letter.resolved_at is None:
            letter.resolved_at, letter.resolved_by = timezone.now(), user
            letter.save(update_fields=['resolved_at', 'resolved_by'])
            with audit.source_language():
                audit.record(user, AuditLog.Action.UPDATE, letter, {'Resolved': [None, 'yes']})
    return letter


ACK_KEPT_LOSS = 'sensors.change_connection'
# The advisory lock one acknowledgement holds (a constant of this one use: "keptak" in ASCII).
ACK_LOCK = 0x6B657074616B


class NothingToAcknowledge(Exception):
    """The total asked is not one to acknowledge: none lost since the last acknowledgement, or not the ingest's."""


def kept_loss():
    """(the ingest's total of messages lost while only it held them, the last acknowledged total, the last KeptLossAck or
    None): every status row carries the one ingest-wide total."""
    lost = IngestStatus.objects.aggregate(lost=Max('kept_lost'))['lost'] or 0
    last = KeptLossAck.objects.order_by('-total', '-id').first()
    return lost, (last.total if last else 0), last


def ack_kept_loss(user, total, through='the Sensors page'):
    """`user` acknowledges the messages lost while only the ingest held them, up to `total`, the total they saw
    (REVIEW-followups-2 F2-1): the heartbeat and the overview's tile are quiet until the ingest loses more. Refused
    (NothingToAcknowledge) for a total above the ingest's (not seen), or not above the last acknowledged one. Needs
    Connections: Edit. Logged, with `through`: the page, or the command that names its person (REVIEW-followups-3 F3-6).
    Returns the KeptLossAck."""
    access.require(user, ACK_KEPT_LOSS)
    with transaction.atomic():
        # one acknowledgement at a time: two people acknowledging the same total make one row
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [ACK_LOCK])
        lost, acknowledged, _last = kept_loss()
        if not acknowledged < total <= lost:
            raise NothingToAcknowledge(
                f'{total} is not a total to acknowledge: the ingest lost {lost} since the installation, '
                f'{acknowledged} of them acknowledged already')
        ack = KeptLossAck.objects.create(total=total, acknowledged_by=user)
        with audit.source_language():
            audit.record_create(user, ack, {'Messages lost, acknowledged up to': total,
                                            'Acknowledged before': acknowledged,
                                            # the page or the command: a command names anyone (REVIEW-followups-3 F3-6)
                                            'Through': through},
                                label=f'Messages lost while only the ingest held them: {total}')
    return ack


LISTEN = ('sensors.change_device', 'sensors.view_reading')
# How long one listening lasts: time to walk to the probe, mend a path and see the next messages of a device that sends every
# few minutes, and an end nobody has to remember. Nothing is decided by it, so it is no setting: who needs longer listens
# again.
LISTEN_FOR = timedelta(minutes=10)


def may_listen(user, device):
    """Whether `user` may see the messages of `device` as they come: who may edit it, may read sensor values and may see
    every channel of it. A message holds them all at once, those deleted here and still sent too."""
    return user.has_perms(LISTEN) and (sealing.unsealed(Channel).filter(device=device).count()
                                       == Channel.all_objects.filter(device=device).count())


def listen(user, device):
    """`user` listens to `device` from now on for LISTEN_FOR: the ingest keeps its newest message meanwhile, and only then
    (sensors/CONTRACT.md, `sensors_device_listening`). What was kept of an earlier listening goes; one still on is everybody's
    and stays as it is, so pressing again asks nothing of the ingest. Logged. Returns the DeviceListening."""
    if not may_listen(user, device):
        raise PermissionDenied
    now = timezone.now()
    with transaction.atomic():
        row, made = DeviceListening.objects.select_for_update().get_or_create(
            device_id=device.pk, defaults={'until': now + LISTEN_FOR})
        if not made:
            if row.until > now:
                return row
            row.until, row.payload, row.payload_len, row.received_at = now + LISTEN_FOR, None, None, None
            row.save()
        with audit.source_language():
            audit.record(user, AuditLog.Action.UPDATE, device, {'Listened to until': [None, f'{row.until:%Y-%m-%d %H:%M} UTC']})
    return row
