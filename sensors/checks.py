"""The sensors' checks of the database (`manage.py check --database default`, as core.W003 and core.W004): channels a
probe's silence raises no alarm for (sensors.W001), the sensor data's storage (sensors.W002), devices of two gateways whose
topics can name the same message (sensors.W003), and connections whose password file is not a broker's (sensors.W004)."""
from django.core.checks import Tags, Warning, register

from core.management.owner import OWNER

# How many channels the warning names; the rest are counted.
NAMED = 10


@register(Tags.database)
def uncovered_channels(app_configs, **kwargs):
    """The channels of a quantity the water limits judge that no active "No fresh value" rule covers (sensors/alarms.py
    `uncovered`: its default rule switched off, with its reason, and no rule of the channel's own; never the dissolved
    oxygen's, which the alarm system says for a unit with fish all the same wherever no critical rule at the freshness
    covers its probe: alarms.sources._silence_said): a probe of theirs that stops sending
    raises no alarm of its own. Listed for the alarm admin to review; nothing is changed."""
    from django.db import DatabaseError

    from .alarms import uncovered
    try:
        found = uncovered()
    except DatabaseError:
        return []
    if not found:
        return []
    named = ', '.join(f'{channel} ({channel.get_quantity_display()})' for channel in found[:NAMED])
    more = f' and {len(found) - NAMED} more' if len(found) > NAMED else ''
    return [Warning(
        f'{len(found)} channel(s) of a water quantity the limits judge have no active "No fresh value" rule: {named}'
        f'{more}. A probe of theirs that stops sending raises no alarm of its own (the dissolved oxygen is not listed: '
        f'a unit with fish whose oxygen has no fresh value is a critical alarm all the same, whatever weaker rule covers '
        f'its probe).',
        hint='Switch the quantity\'s default rule on again in Sensors › Sensor alarm rules, or give the channel a "No fresh '
             'value" rule of its own.', id='sensors.W001')]


@register(Tags.database)
def storage(app_configs, **kwargs):
    """The sensor data's storage as it must be (sensors/storage.py): nothing deletes it by age, every rollup compressed
    per channel. A warning, not an error: `migrate` runs the database checks before it migrates, and an error would stop
    the very migrations that put it right (sensors 0017 to 0019). The heartbeat and the go-live stack fail on it
    (`manage.py sensors_storage --check`)."""
    from django.db import DatabaseError

    from .storage import problems
    try:
        found = problems()
    except DatabaseError:
        return []
    return [Warning(f"The sensor data's storage: {problem}.", hint=f'{OWNER}: the statement it names, or what is missing '
                    'made again as its migration makes it (README, Sensors, Storage).',
                    id='sensors.W002') for problem in found]


@register(Tags.database)
def gateways_apart(app_configs, **kwargs):
    """Devices of one broker whose topics can name the same message while they publish with different credentials: a
    gateway may then send the other's values. Refused since sensors 0027; a pair from before is kept and named here."""
    from django.db import DatabaseError

    from .models.device import gateways_that_meet
    try:
        found = gateways_that_meet()
    except DatabaseError:
        return []
    if not found:
        return []
    named = '; '.join(f'{one} ({topic}) and {other} ({second})' for one, topic, other, second in found[:NAMED])
    more = f' and {len(found) - NAMED} more' if len(found) > NAMED else ''
    return [Warning(
        f'{len(found)} pair(s) of devices publish with different credentials on topics that can name the same message: '
        f'{named}{more}. A gateway of one may send values of the other.',
        hint='In Sensors › Sensor devices, change one of the two topics, or give both devices the same credential; then run '
             '`manage.py sensor_broker_sync`.', id='sensors.W003')]


@register(Tags.database)
def broker_secrets(app_configs, **kwargs):
    """Connections whose secret file is not named as a broker's password file (mqtt_...): refused since sensors 0029, and by the
    ingest, which does not read them. One from before is kept as it is and named here."""
    from django.db import DatabaseError
    from django.db.models import Q

    from .models.connection import SECRET_FILE, Connection
    try:
        found = list(Connection.objects.exclude(Q(secret_file='') | Q(secret_file__regex=SECRET_FILE)).order_by('name')
                     .values_list('name', flat=True))
    except DatabaseError:
        return []
    if not found:
        return []
    more = f' and {len(found) - NAMED} more' if len(found) > NAMED else ''
    return [Warning(
        f'{len(found)} connection(s) name a secret file that does not begin with mqtt_: {", ".join(found[:NAMED])}{more}. '
        f'The ingest does not read it, so their devices send nothing.',
        hint='Give the ingest that password as a Docker secret named mqtt_... (the compose file) and write that name in '
             'Sensors › Sensor connections.', id='sensors.W004')]
