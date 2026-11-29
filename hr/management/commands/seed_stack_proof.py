from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from core.management.stackproof import StackProofCommand
from farm.models import ProductionDepartment, Site, System
from hr import demo_company
from sensors import bindings
from sensors.models import Binding, Channel, Connection, Device, PayloadFormat
from sensors.quantities import defaults

# The stack's temperature probe: bound to a loop of the demonstration site from this many days back, so that the 60 days
# of readings the stack writes for it (deploy/ci/stack.sh, step data) are probe days to close (step catchup).
PROBE_DAYS = 61
PROBE = 'STACK-TEMP'


class Command(StackProofCommand):
    help = ('The go-live stack\'s synthetic data (deploy/ci/stack.sh, step data): the HR demonstration company without '
            'any sign-in, every record written through the services by the account named with --by (the stack\'s first '
            'admin), and a temperature probe bound to a loop of its site, its readings the stack\'s to write. '
            'Idempotent. It runs only on a database that carries the stack\'s mark (core/management/stackproof.py), '
            'never on a farm\'s or a developer\'s.')

    def add_arguments(self, parser):
        parser.add_argument('--by', required=True, help='The username of the active account that writes the records.')

    def handle(self, *args, **options):
        by = get_user_model().objects.filter(username=options['by'], is_active=True).first()
        if by is None:
            raise CommandError(f'No active account is named {options["by"]!r}.')
        people = demo_company.build(by)
        channel = self.probe(by)
        self.stdout.write(f'Stack data ready: {len(people)} people of the HR demonstration company, written by '
                          f'{by.username}; no sign-in made; the probe {PROBE} is channel {channel.channel_no}.')

    def probe(self, by):
        """The loop DEMO-RAS of the demonstration site and a temperature channel bound to it PROBE_DAYS back. Its
        connection is switched off: the stack writes the probe's readings itself, and the ingest is not to connect."""
        with transaction.atomic():
            site = Site.objects.get(code='DEMO-FJORD')
            system, _ = System.objects.get_or_create(site=site, code='DEMO-RAS', defaults={
                'name': 'Demo loop', 'production_department': ProductionDepartment.objects.get(code='DEMO-HAT')})
            connection, _ = Connection.objects.get_or_create(client_id='ingest-stack', defaults={
                'name': 'Stack broker', 'host': 'mosquitto', 'port': 1883, 'username': 'ingest',
                'secret_file': 'mqtt_ingest', 'is_active': False})
            payload, _ = PayloadFormat.objects.get_or_create(name='Stack probe JSON', defaults={
                'shape': 'object', 'time_path': '/ts', 'time_unit': 'epoch_ms', 'seq_path': '/seq'})
            device, _ = Device.objects.get_or_create(code='STACK-PROBE', defaults={
                'connection': connection, 'payload_format': payload, 'site': site, 'name': 'Stack probe',
                'topic': 'farm/stack/probe', 'expected_interval_s': 600})
            channel, _ = Channel.objects.get_or_create(device=device, code=PROBE, defaults={
                **defaults('temperature_c'), 'quantity': 'temperature_c', 'name': 'Loop temperature',
                'value_path': '/temperature_c'})
            if not Binding.objects.filter(channel=channel, valid_to__isnull=True).exists():
                bindings.move(by, channel, at=timezone.now() - timedelta(days=PROBE_DAYS), system=system)
        return channel
