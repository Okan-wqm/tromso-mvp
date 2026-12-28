"""What the data map (core.datamap) cannot read from the code, for the alarms' tables."""
from core.datamap import Screen, machine, no, system

from .views import (alarm_acknowledge, alarm_detail, alarm_list, alarm_note, alarm_snooze, alarm_snooze_end, alarm_snoozes,
                    alarm_watch_notice)

LOOP = 'written by the alarm pass (alarms/engine.py: the worker, manage.py run_alarm_worker, or run_alarms once)'
APPEND_ONLY = 'append-only: a database trigger refuses UPDATE and DELETE, even for the platform admin'

SCREENS = {
    'AlarmSubjectState': Screen(
        create=no(LOOP), edit=no("only the loop moves a subject's timers and its open alarm"),
        delete=no("a subject's row is kept: its timers survive a restart"),
        read=no("the loop's own memory; the alarms it opened are on the Alarms page"),
        columns={'*': system('the timers and the open alarm the loop keeps per subject (alarms/sources.py advance)')}),
    'AlarmWorkerStatus': Screen(
        unread={'host': machine('which machine runs the worker: for whoever runs the server, in the database viewer'),
                'pid': machine('which process holds the lock: for whoever runs the server, in the database viewer'),
                'heartbeat_at': machine('the worker’s own sign of life between two passes: the pages judge by the last '
                                        'pass')},
        create=no('the alarm worker writes its own row when it takes the lock (alarms/worker.py)'),
        edit=no('only the worker moves its row: each pass, each look, and when it stops'),
        delete=no("the worker's row is kept: the time of its last pass is what says the alarms went unchecked"),
        read=(alarm_list, alarm_detail, alarm_snoozes, alarm_watch_notice, 'farm:water', 'monitoring:monitor',
              'sensors:home', 'alarms:recipientrule_list', 'alarms:severitypolicy_list',
              'alarms:parameterdeadband_list', 'sensors:alarmrule_list', 'sensors:alarm_events'),
        columns={'*': system('the alarm worker, on the database clock')},
        note='Read through alarms/watch.py: {% alarm_watch %} on these pages, and manage.py alarm_worker_health. `pid` is '
             'shown in the database viewer only: it helps whoever is on the server.'),
    'OutboxEntry': Screen(
        create=no('written with each notification (alarms/services.py queue_many)'),
        edit=no('a row is the notification itself, never changed'),
        delete=no("removed by the outbox once the notification is sent, covered by a flood message or given up"),
        read=no("the outbox's own queue (alarms/outbox.py); the notifications are on their alarm's page")),
    'OpenAlarm': Screen(
        create=no('made by a database trigger when its alarm is written (alarms 0025)'),
        edit=no('a row is the alarm itself, never changed'),
        delete=no("removed by a database trigger when its alarm's clearance is written"),
        read=no("the open alarms' own queue (alarms.models OPEN); the alarms are on the Alarms page")),
    'UnmirroredEvent': Screen(
        create=no('made by a database trigger when a sensor event is written that no alarm mirrors (alarms 0026)'),
        edit=no('a row is the event itself, never changed'),
        delete=no('removed by a database trigger when the alarm mirroring its event is written'),
        read=no("the mirror's own queue (alarms/sources.py sensor_events); the events are on the Alarm events page")),
    'AlarmQueueRepair': Screen(
        create=no("written by the alarm worker's scheduled check of the queues when one is out of step "
                  '(alarms/services.py repair_queues); its trigger repairs them (alarms 0027)'),
        edit=no(APPEND_ONLY), delete=no(APPEND_ONLY),
        read=no("the activity log has each repair, and the alarm system's own critical alarm says it"),
        columns={'*': system("the alarm worker's check of the queues")}),
    'SeverityPolicy': Screen(create=no('migration 0002 makes one row per severity'),
                             delete=no('there is always one row per severity')),
    'Alarm': Screen(create=no(LOOP), edit=no(APPEND_ONLY), delete=no(APPEND_ONLY), read=(alarm_list, alarm_detail),
                    columns={'*': system(LOOP)}),
    'AlarmClearance': Screen(create=no(LOOP), edit=no(APPEND_ONLY), delete=no(APPEND_ONLY),
                             read=(alarm_list, alarm_detail), columns={'*': system(LOOP)}),
    'Notification': Screen(create=no(LOOP), edit=no(APPEND_ONLY), delete=no(APPEND_ONLY), read=(alarm_detail,),
                           columns={'*': system(LOOP)}),
    'DeliveryAttempt': Screen(create=no('written by run_alarms when a transport took or refused a notification'),
                              edit=no(APPEND_ONLY), delete=no(APPEND_ONLY), read=(alarm_detail,),
                              columns={'*': system('written by run_alarms from what the transport answered')}),
    'Escalation': Screen(create=no(LOOP), edit=no(APPEND_ONLY), delete=no(APPEND_ONLY), read=(alarm_list, alarm_detail),
                         columns={'*': system(LOOP)}),
    'AlarmShelve': Screen(create=(alarm_snooze,), edit=no(APPEND_ONLY), delete=no(APPEND_ONLY),
                          read=(alarm_snoozes, alarm_detail),
                          columns={'*': system('the person, the moment, until when and why, as they snoozed it')}),
    'AlarmShelveEnd': Screen(create=(alarm_snooze_end,), edit=no(APPEND_ONLY), delete=no(APPEND_ONLY),
                             read=(alarm_snoozes, alarm_detail),
                             columns={'*': system('the person and the moment they ended a snooze early')}),
    'Acknowledgement': Screen(create=(alarm_acknowledge, 'sensors:alarm_event_acknowledge'), edit=no(APPEND_ONLY),
                              delete=no(APPEND_ONLY), read=(alarm_list, alarm_detail),
                              columns={'*': system('the person, the moment and the app or device that said it')},
                              note='The mobile app will acknowledge through the same service (alarms.services.acknowledge).'),
    'AcknowledgementNote': Screen(create=(alarm_acknowledge, alarm_note), edit=no(APPEND_ONLY), delete=no(APPEND_ONLY),
                                  read=(alarm_detail,),
                                  columns={'*': system('the words of the person who acknowledged, and the moment')},
                                  note='A correction is a new row that replaces the last one and says why.'),
}
