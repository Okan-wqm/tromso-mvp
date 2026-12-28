"""How the alarms are sealed (core.sealing): an alarm at a sealed cell's sampling point, opened inside the cell, or the
mirror of a sensor alarm event on a sealed channel, does not exist for someone the cell's owner has not granted; its
clearance, its row among the open ones, notifications, their delivery attempts and outbox entries, escalations,
acknowledgements (and their notes) and snoozes (and their ends) go with it, and so does the subject whose open alarm it
is. An alarm of the alarm system itself (a device's clock) lies on no cell. A sensor event still to mirror goes with its
event."""
from core.sealing import declare


def declare_all():
    from . import models as m
    # By its own place and day only (the coordinator's decision of 2026-11-26 on landing review 2, N3): the place is
    # kept on it when it opens (alarms/place.py: a unit subject's, a point's, a sensor channel's binding then), and a
    # row written without one is still sealed by its point. Never through its sensor channel's history: a probe that
    # once served a sealed tank and now serves an open one raises alarms about the open one, which everyone keeping
    # its fish must get.
    declare(m.Alarm, part='water', unit=('unit', 'point__unit'), system=('system', 'point__system'), day='opened_at')
    for model in (m.AlarmClearance, m.OpenAlarm, m.Escalation, m.Acknowledgement, m.Notification, m.AlarmShelve):
        declare(model, part='water', via=('alarm',))
    for model in (m.DeliveryAttempt, m.OutboxEntry):
        declare(model, part='water', via=('notification',))
    declare(m.AlarmShelveEnd, part='water', via=('shelve',))
    declare(m.AcknowledgementNote, part='water', via=('acknowledgement',))
    declare(m.AlarmSubjectState, part='water', via=('open_alarm',))
    # A sensor event still to mirror is its event's (sensors/sealing.py: by its place and day).
    declare(m.UnmirroredEvent, part='water', via=('event',))
