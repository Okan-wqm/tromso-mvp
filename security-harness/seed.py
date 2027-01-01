"""The scan target's data (security-harness/scan.sh, step seed): THE test world and the scan's accounts, in the target's
database `security_scan` only (it refuses any other).

Run by scan.sh in the production web image (the `release` service of deploy/compose.yml: the database's owner role),
with this script at /harness/seed.py and scripts/upgrade_rehearsal.py at /harness-lib/; DEBUG is on for this process
alone (the world is built through the pages with Django's test client, as the tests build it), never for the server.

    1. the test world, as the populated upgrade rehearsal builds it (scripts/upgrade_rehearsal.py `fill`:
       core/test_world.py, every person and address a fixture value), then its Sensors part (sensors_world);
    2. the preset roles (manage.py hr_roles, experiments_roles);
    3. the scan's web accounts, one per kind of reach the scan needs, each with a fresh random password;
    4. two broker credentials with fresh secrets, each bound to one of the world's devices;
    5. /out/accounts.json: what the agent signs in with (security-harness/agent/farmscan.py reads it).
Passwords and secrets are made here on each run and written nowhere else."""
import json
import os
import secrets
import sys
from unittest import mock

sys.path.insert(0, '/app')
sys.path.insert(0, '/harness-lib')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import upgrade_rehearsal as rehearsal  # noqa: E402  django.setup(), the process entered as the system

from django.db import connection, transaction  # noqa: E402

DATABASE = 'security_scan'
OUT = '/out/accounts.json'

if connection.settings_dict['NAME'] != DATABASE:
    sys.exit(f'refused: the scan seeds only its own database {DATABASE} (security-harness/scan.sh)')

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.auth.models import Group  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test.utils import setup_test_environment  # noqa: E402

# The world's client is Django's test client (its host, its mail kept in memory); nothing of this reaches the server.
setup_test_environment()
print('== the test world (scripts/upgrade_rehearsal.py fill)')
rehearsal.fill()

from core import test_world  # noqa: E402

User = get_user_model()
ADMIN = rehearsal.ADMIN
with transaction.atomic(), mock.patch('django.utils.timezone.now', return_value=test_world.MOMENT):
    print('== the Sensors part (core.test_world.sensors_world)')
    print(test_world.sensors_world(User.objects.get(username=ADMIN)))

print('== the preset roles')
call_command('hr_roles')
call_command('experiments_roles')


def password():
    return secrets.token_urlsafe(18)


def role(*names):
    found = list(Group.objects.filter(name__in=names))
    missing = set(names) - {group.name for group in found}
    if missing:
        sys.exit(f'the role(s) {", ".join(sorted(missing))} do not exist: the presets changed (hr/roles.py, '
                 f'experiments/roles.py); name the scan\'s accounts after the roles there are now')
    return found


# (username, roles, superuser, active, what the account is for). The world's own two accounts are kept with their
# records (the platform admin leads the world's experiments and wrote its rows; test.person holds "Test role").
KINDS = [
    (ADMIN, None, True, True, 'The platform admin the test world was built by: reaches everything but a private '
                              'experiment its lead keeps from the admin.'),
    ('test.person', None, False, True, 'The test world\'s person with "Test role": Sites read and create, Tanks read.'),
    ('scan.norole', [], False, True, 'Signed in, no role: should reach only the overviews and its own password.'),
    ('scan.manager', ['Production manager'], False, True, 'The Production manager preset (hr/roles.py).'),
    ('scan.worker', ['Production worker'], False, True, 'The Production worker preset (hr/roles.py).'),
    ('scan.researcher', ['Research collaborator'], False, True,
     'The Research collaborator preset (Experiments: read only); a member of no experiment.'),
    ('scan.inactive', ['Production manager'], False, False, 'Deactivated: must not sign in or keep a session.'),
]

made = []
with transaction.atomic():
    for username, roles, superuser, active, purpose in KINDS:
        user = User.objects.filter(username=username).first()
        if user is None:
            user = User.objects.create_user(username, f'{username}@example.com', first_name='Scan',
                                            last_name=username.split('.')[-1].title())
        if roles is not None:
            user.groups.set(role(*roles) if roles else [])
        user.is_active = active
        secret = password()
        user.set_password(secret)
        user.save()
        made.append({'username': username, 'password': secret, 'superuser': user.is_superuser, 'active': active,
                     'roles': sorted(user.groups.values_list('name', flat=True)), 'purpose': purpose})

print('== the broker credentials')
from sensors import credentials as sensor_credentials  # noqa: E402
from sensors.models import Credential, Device  # noqa: E402

broker = []
with transaction.atomic():
    for username, device_code in (('scan-gw-a', 'PROBE-TT01'), ('scan-gw-b', 'SIM-TT02')):
        credential, _ = Credential.objects.get_or_create(username=username, defaults={'is_enabled': True})
        secret = sensor_credentials.give_secret(credential)
        devices = list(Device.objects.filter(code=device_code))
        Device.objects.filter(pk__in=[device.pk for device in devices]).update(credential=credential)
        broker.append({'username': username, 'password': secret, 'devices': [device.code for device in devices]})

with open(OUT, 'w', encoding='utf-8') as handle:
    json.dump({
        'web': {'base_url': settings.PUBLIC_BASE_URL, 'accounts': made},
        'mqtt': {'host': 'mqtt.scan.invalid', 'port': 8883, 'credentials': broker,
                 'client_certificate': '/scan/mqtt/device.crt', 'client_key': '/scan/mqtt/device.key',
                 'ca': '/scan/mqtt/ca.crt',
                 'note': 'The broker asks for BOTH a client certificate signed by the farm\'s MQTT CA and a '
                         'credential\'s user and secret (deploy/mosquitto/clientcert/tls.conf).'},
        'world': {'moment': test_world.MOMENT.isoformat(),
                  'note': 'The test world\'s records are stamped around this moment (core/test_world.py).'},
    }, handle, indent=2)
print(f'== {len(made)} web accounts and {len(broker)} broker credentials written to {OUT}')
