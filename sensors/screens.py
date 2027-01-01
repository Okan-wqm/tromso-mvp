"""What the data map (core.datamap) cannot read from the code, for the sensors tables. The configuration (connections,
payload formats, devices, channels and their calibrations, credentials) is ordinary tabs and a row list. The other
tables are written by the ingest service (sensors-ingest/, sensors/CONTRACT.md) or seeded by the migrations; Django
reads them."""
from core.datamap import Screen, computed, no, system

from .forms import DeviceMoveForm
from .views import (alarm_events, dead_letter_payload, dead_letter_resolve, dead_letters, device_listen,
                    device_listening_part, device_move, home, kept_loss, kept_loss_ack)

INGEST = 'written by the ingest service (sensors/CONTRACT.md), never by a page'
MIGRATION = 'one row written by migration sensors 0001; the contract is changed by a migration, never by a page'

SCREENS = {
    'Credential': Screen(
        note='The secret is made on the server and shown once, on create and on Replace the secret; only its hash is '
             'stored (masked in the database viewer, never in the activity log).'),
    'Binding': Screen(
        create=(device_move,), edit=(device_move,), forms=(DeviceMoveForm,),
        note='Made by the Move dialog (sensors/bindings.py move), which ends the channel’s open binding at the same '
             'moment, or for every channel of a device by the Move device dialog (move_device, which also takes a '
             'device out of the water); an edit changes only the end and the note.',
        extra_fields={'closed_days_ack': 'the box to go on past closed probe days the change leaves as they are: kept in '
                                         'the activity log, as critical'},
        fills={'BindForm.target': ['point', 'system', 'equipment'],
               'DeviceMoveForm.target': ['point', 'system', 'equipment'], 'DeviceMoveForm.device': ['channel']}),
    'Device': Screen(
        edit=(device_move,),
        note='Its site is where it is placed: a move to a place of another site changes it (Move device), the form '
             'only while it is out of the water.'),
    'Contract': Screen(
        create=no(MIGRATION), edit=no(MIGRATION), delete=no(MIGRATION), read=no('read by the ingest service; shown in '
                                                                              'the database viewer'),
        columns={'*': system('the contract row: its version, the epoch a trigger moves on every configuration change, '
                             'and the time limits')}),
    'QualityFlag': Screen(
        create=no('seeded by migration sensors 0001 from sensors/quality.py'), edit=no('the bits are the contract'),
        delete=no('the bits are the contract'), read=no('read by the ingest service and the tests; shown in the '
                                                         'database viewer'),
        columns={'*': system('sensors/quality.py, the one definition')}),
    'ChannelState': Screen(
        create=no(INGEST), edit=no(INGEST), delete=no(INGEST), read=no('read by the latest values (sensors/read.py)'),
        columns={'*': computed('the ingest service\'s memory of the channel, updated with every batch it writes')}),
    'DeviceState': Screen(
        create=no(INGEST), edit=no(INGEST), delete=no(INGEST), read=(home, 'sensors:device_list'),
        note='`last_seq` is shown in the database viewer only: it helps whoever looks for lost messages, and no rule reads '
             'it.',
        columns={'*': computed('what the ingest service has seen of the device')}),
    'DeviceListening': Screen(
        create=(device_listen,), edit=(device_listen,),
        delete=no('deleted by manage.py sensors_housekeeping a day after the listening ended'),
        read=(device_listening_part, 'sensors:device_edit'),
        note='Listen for ten minutes, on the Last message tab of a device; logged. The ingest keeps the newest message only '
             'while somebody listens.',
        columns={'until': system('ten minutes from the press (sensors.services.LISTEN_FOR)'),
                 'payload_len': computed('the ingest: the whole message\'s size'),
                 'received_at': computed('the ingest: when it came')}),
    'IngestStatus': Screen(
        create=no(INGEST), edit=no(INGEST), delete=no(INGEST), read=(home, kept_loss, 'sensors:connection_list'),
        note='Whether the ingest works is one function\'s answer (sensors/read.py ingest_state), the alarm worker\'s dead '
             'man\'s too; what it holds and lost is the overview\'s.',
        columns={'*': computed('the ingest service\'s heartbeat per connection')}),
    'KeptLossAck': Screen(
        create=(kept_loss_ack,), edit=no('never changed: a later loss is a new acknowledgement'),
        delete=no('never deleted: the heartbeat compares the ingest\'s total with the last one'), read=(kept_loss,),
        note='A person\'s acknowledgement of the messages lost while only the ingest held them, up to a total '
             '(also manage.py ack_kept_loss); logged.',
        columns={'total': computed('the total of the ingest the person saw on the page, or its total now for the command'),
                 'acknowledged_by': system('the person who acknowledged it')}),
    'DeadLetter': Screen(
        create=no(INGEST), edit=(dead_letter_resolve,),
        delete=no('pruned after 90 days by manage.py sensors_housekeeping, but one refused as too old: it holds a '
                  'reading and is kept for ever'),
        read=(dead_letters, dead_letter_payload, home),
        note='The message is evidence: only its resolution is set, by a person (logged).',
        columns={'*': computed('what the ingest service could not store, counted'),
                 'resolved_at': system('set when a person marks it resolved'),
                 'resolved_by': system('the person who marked it resolved')}),
    'AlarmEvent': Screen(
        create=no("written by the sensors' check (check_sensors, run_alarms) when a rule holds"),
        edit=no("never edited by a person: Acknowledge writes the alarms' acknowledgement (alarms.Acknowledgement)"),
        delete=no('history of the alarms: its alarm (alarms.Alarm) keeps it, so it is never deleted'),
        read=(alarm_events, home),
        columns={'*': computed('written by manage.py check_sensors from the channels’ state'),
                 'binding': computed('the binding its channel held when it opened: its place; written by manage.py '
                                     'check_sensors')}),
    'AlarmRuleWatch': Screen(
        create=no("written by the sensors' check (check_sensors, run_alarms) for a rule with a time"),
        edit=no('the check keeps it: since when a value is past its rule'),
        delete=no('goes with its rule or its binding'),
        read=no('a timer of the check, shown nowhere: the event it opens is'),
        columns={'*': computed('written by manage.py check_sensors from the channels’ state')}),
    'Reading': Screen(
        create=no(INGEST), edit=no('a reading is never changed: stored values are calibrated at the device time'),
        delete=no('kept for ever: sensor data is never deleted by age (sensors 0017), nor one by one'),
        read=no('read through the rollups and the reads of sensors/read.py, never through the database viewer'),
        note='A TimescaleDB hypertable; left out of the database viewer (billions of rows).',
        columns={'*': computed('the stored value of a channel at the device\'s time, with the run it closes')}),
}
