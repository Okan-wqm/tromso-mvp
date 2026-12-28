from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from core.management.stackproof import StackProofCommand
from farm import withdrawal_gate as gate
from farm.health import services as health
from farm.models import Medicine, MedicineWithdrawal, ProductionDepartment, Site, Species, System, Tank
from farm.stock import services as stock
from farm.stock.dates import local_today
from hr import demo_company
from sensors import bindings
from sensors.models import Binding, Channel, Connection, Device, PayloadFormat
from sensors.quantities import defaults

# The stack's temperature probe: bound to a loop of the demonstration site from this many days back, so that the 60 days
# of readings the stack writes for it (deploy/ci/stack.sh, step data) are probe days to close (step catchup).
PROBE_DAYS = 61
PROBE = 'STACK-TEMP'
# A course of a degree-day medicine given this many days back to the fish of a unit on that loop: a withdrawal in force
# while the stack closes those days, so its catch-up judges one as a farm's does.
COURSE_DAYS = 20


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
        channel, system = self.probe(by)
        unit = self.course(by, system)
        self.stdout.write(f'Stack data ready: {len(people)} people of the HR demonstration company, written by '
                          f'{by.username}; no sign-in made; the probe {PROBE} is channel {channel.channel_no}; '
                          f'{unit.code} holds treated fish.')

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
                'value_path': '/temperature_c', 'range_min': -2.0, 'range_max': 40.0})
            if not Binding.objects.filter(channel=channel, valid_to__isnull=True).exists():
                bindings.move(by, channel, at=timezone.now() - timedelta(days=PROBE_DAYS), system=system)
        return channel, system

    def course(self, by, system):
        """The unit DEMO-T1 on the loop, stocked with salmon before the course, and a bath of a medicine of 400
        degree-days given COURSE_DAYS back: through the stock and health services."""
        with transaction.atomic():                     # all of it or none: a unit made is a unit seeded
            species, _ = Species.objects.get_or_create(code='STACK-SAL', defaults={
                'common_name': 'Stack salmon', 'scientific_name': 'Salmo salar', 'freshwater': True})
            unit, made = Tank.objects.get_or_create(code='DEMO-T1', defaults={
                'name': 'Demo tank 1', 'kind': 'tank', 'production_department': system.production_department,
                'system': system, 'water_type': 'freshwater', 'shape': 'rectangular', 'material': 'fiberglass',
                'length': 10, 'width': 5, 'depth': 2, 'max_density_kg_m3': 50})
            if not made:
                return unit
            today = local_today(unit)
            stock.record_input(by, species=species, input_stage='fry', origin='own_hatchery',
                               day=today - timedelta(days=COURSE_DAYS + 5), lines=[(unit, 1000, Decimal('80'))],
                               medicine_before='none')
            medicine, _ = Medicine.objects.get_or_create(name='Stack bath', defaults={
                'kind': 'lice', 'administration': 'bath', 'active_substance': 'azamethiphos',
                'lice_report_code': 'AZAMETHIPHOS'})
            with gate.opened('the go-live stack\'s synthetic data: a medicine\'s withdrawal row'):
                MedicineWithdrawal.objects.get_or_create(medicine=medicine, species=None,
                                                         defaults={'degree_days': 400})
            day = today - timedelta(days=COURSE_DAYS)
            # from the farm's store and prescribed, so its save asks nothing of its paperwork (plan/medicine-stock/SPEC.md 4.1)
            health.record_treatment(by, units=[unit], method='bath', reason='sea_lice', start_date=day, end_date=day,
                                    medicine=medicine, medicine_source='store', prescribed_by='Stack vet',
                                    prescription_ref='RX-STACK')
        return unit
