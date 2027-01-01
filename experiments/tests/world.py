"""World A and world B for the confidentiality tests (experiments/tests/test_confidential.py).

World B is an ordinary farm: a site, a hall, an open tank with fish, its feeding, water, health, lice and a task, an
open system, a sensor channel. World A is world B plus a sealed experiment X: a running trial whose replicates hold a
whole system (two tanks, booked whole: experiments.ReplicateSystem) and one more tank, with everything on them. Every
text of X and of what lies on its cells carries the canary `XQZ`: its name, hypothesis and notes, its factor, level and
group, the tanks' and the system's names and codes, the batch stocked into them, the notes of their mortality, feeding,
water sample, health event, treatment and lice count, a task's title, a channel's name. Whoever may not see X must never
meet the canary anywhere: in a page, a header, a redirect, an export, a chart's data, a choice of a form or the activity
log.

`build_open(cls)` makes world B and `build_sealed(cls)` adds X; a test that compares the two worlds renders between the
two calls. The rows are made straight in the database (the pages and services have their own tests), except the stock,
which the stock service books."""
import re
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.utils import timezone

from core import sealing
from core.access import areas
from core.codes import next_code
from farm import withdrawal_gate
from farm.handling import check
from farm.stock import services as stock_services
from farm.models import (
    Feed, FeedingRecord, HealthEvent, LiceCount, Medicine, ProductionDepartment, Site, Species, Supplier, System, Tank,
    Treatment, WaterMeasurement,
)
from farm.stock.dates import site_today
from farm.tests.helpers import make_facility, make_species, point_of, recorded_at, stock_fish
from farm.tests.test_stock import make_unit
from sensors.tests import make_channel, make_connection, make_device, make_format
from tasks.models import Task

from ..models import (
    Experiment, ExperimentGroup, Factor, GroupLevel, Level, Member, Replicate, ReplicateSystem, ReplicateUnit,
)

CANARY = 'XQZ'
# The science of X (its name, design, notes): a person holding Oversee reads X's farm facts but never meets this.
SCIENCE = 'SQZ'
# The design of X (its hypothesis, notes, factor, level, group): a grantee of its water alone never meets this.
DESIGN = 'DQZ'
# The trial began this many days ago and runs this many days.
BEGAN, DURATION = 5, 56


def _role(name, codenames):
    group, _ = Group.objects.get_or_create(name=name)
    group.permissions.set(Permission.objects.filter(
        content_type__app_label__in={app for app, _code in codenames},
        codename__in={code for _app, code in codenames}))
    return group


def _perms(*names):
    return [tuple(name.split('.')) for name in names]


def area_perms(actions=('view',), exclude_apps=()):
    """Every right of the role matrix for these actions, but those of the apps left out."""
    found = []
    for area in areas():
        for action in actions:
            if action in area.actions:
                perm = area.perm(action)
                if perm.split('.')[0] not in exclude_apps:
                    found.append(perm)
    return found


def sent(form, **changes):
    """What a browser sends of `form` as it was shown, with `changes`: a select whose stored choice is not among its
    options (a record not shown to the person) sends the empty one."""
    data = {}
    for name, field in form.fields.items():
        value = form[name].value()
        value = getattr(value, 'pk', value)
        offered = getattr(field, 'queryset', None)
        if value and offered is not None and not isinstance(value, (list, tuple)) and not offered.filter(pk=value).exists():
            value = None
        data[name] = '' if value is None else value
    return {**data, **changes}


@contextmanager
def as_person(user):
    """Reads as `user` reads in a request of theirs (core.sealing.as_viewer): THE way a sealing test calls a service, so
    it runs in its person's reading context, never as the system the test runner reads as (config/test_runner.py). A
    guard whose inputs were read through a sealed manager as the person passed every test that called the service as
    the system, and failed open in a request (REVIEW-1 of core-fixes-6a, M1 and M4). A sealing test calls a service
    inside this, or goes through the test client."""
    with sealing.as_viewer(user):
        yield


def person(username, *perms, **fields):
    user = get_user_model().objects.create_user(username, f'{username}@example.com', 'x', **fields)
    if perms:
        user.groups.add(_role(f'{username} role', _perms(*perms)))
    return user


EXPERIMENT_RIGHTS = ('experiments.view_experiment', 'experiments.add_experiment', 'experiments.change_experiment',
                     'experiments.delete_experiment')


@withdrawal_gate.opened('test fixture: the worlds’ feedings and treatments written straight in the database')
def build_open(cls):
    """World B: the farm without X, and the people who look at it."""
    cls.site = Site.objects.create(name='Bergen', code='BG')
    cls.hall = ProductionDepartment.objects.create(site=cls.site, name='Hall A', code='HA')
    cls.salmon = Species.objects.filter(code='SAL').first() or make_species()
    cls.open_system = System.objects.create(site=cls.site, production_department=cls.hall, name='Open loop', code='OL')
    cls.open_tank = make_unit('T-01', cls.hall, system=cls.open_system)
    cls.today = site_today(cls.site)
    cls.boss = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
    cls.feed = Feed.objects.create(name='Grower 4', code='GR-4', feed_type='grower', pellet_size_mm=Decimal(4))
    cls.facility = make_facility()                # reference data, the same in both worlds
    cls.medicine = Medicine.objects.create(name='Salmosan vet.', kind='lice', administration='bath',
                                           active_substance='azamethiphos', lice_report_code='AZAMETHIPHOS')
    cls.open_batch = stock_fish(cls.boss, cls.open_tank, 1000, '50', days_ago=20, species=cls.salmon)
    FeedingRecord.objects.create(unit=cls.open_tank, date=cls.today - timedelta(days=1), feed=cls.feed,
                                 amount_kg=Decimal('2.5'), notes='open feeding')
    WaterMeasurement.objects.create(point=point_of(cls.open_tank), measured_at=timezone.now() - timedelta(hours=2),
                                    source='manual', ph=Decimal('7.1'), notes='open water')
    LiceCount.objects.create(unit=cls.open_tank, date=cls.today - timedelta(days=1), fish_counted=20, adult_females=1,
                             mobile=1, attached=0, notes='open lice')
    task = Task(title='Clean the open drum filter', due_date=cls.today)
    task.set_place(cls.open_tank)
    task.save()
    cls.connection = make_connection()
    cls.format = make_format()
    cls.device = make_device(cls.connection, cls.format, cls.site)
    cls.open_channel = make_channel(cls.device, name='Open temperature')

    # The people. None of them is in X's team or holds a share of it.
    cls.hr = person('hr', 'hr.view_employee', 'hr.add_employee', 'hr.change_employee', 'hr.view_officedepartment',
                    'hr.view_attendancerecord', 'hr.view_leaverequest', 'hr.view_shiftassignment')
    everything = area_perms(exclude_apps=('reports',))
    cls.staff = person('staff', *everything)
    cls.researcher = person('researcher', *everything, *EXPERIMENT_RIGHTS, 'core.view_auditlog')
    cls.student = person('student', 'experiments.view_experiment', 'experiments.add_experiment',
                         'farm.view_tank', 'farm.view_system', 'farm.view_stockoperation', 'farm.view_feedingrecord',
                         'farm.view_watermeasurement', 'tasks.view_task')
    cls.lead = person('lead', *everything, *EXPERIMENT_RIGHTS)


@withdrawal_gate.opened('test fixture: the worlds’ feedings and treatments written straight in the database')
def build_sealed(cls, mixed=True):
    """Adds X to world B: a running trial with a whole system (two tanks) and a tank, and everything on them; with
    `mixed`, a mixed batch too (the open batch partly moved into X's third tank). The mixed batch's line out of the open
    tank is the open tank's own history, shown to everyone by design, so a comparison of the two worlds leaves it out
    (test_confidential.NonInterferenceTests); the walk and every other test have it."""
    began = cls.today - timedelta(days=BEGAN)
    cls.sealed_system = System.objects.create(site=cls.site, production_department=cls.hall, name='XQZ loop',
                                              code='XQZ-S')
    cls.sealed_tanks = [make_unit(f'XQZ-{number}', cls.hall, system=cls.sealed_system if number < 3 else None)
                        for number in (1, 2, 3)]
    for tank in cls.sealed_tanks:
        Tank.objects.filter(pk=tank.pk).update(name=f'XQZ tank {tank.code}')
    cls.experiment = Experiment.objects.create(
        code=next_code(Experiment, f'E-{cls.today.year}-'), name='XQZ diet trial SQZ', site=cls.site, species=cls.salmon,
        duration_days=DURATION, starts_on=began, hypothesis='XQZ more protein SQZ DQZ', primary_endpoint='bfcr',
        notes='XQZ notes SQZ DQZ')
    factor = Factor.objects.create(experiment=cls.experiment, name='XQZ temperature SQZ DQZ', kind='other', unit='C')
    level = Level.objects.create(factor=factor, label='XQZ warm SQZ DQZ')
    group = ExperimentGroup.objects.create(experiment=cls.experiment, name='XQZ group SQZ DQZ')
    GroupLevel.objects.create(experiment=cls.experiment, group=group, factor=factor, level=level)
    cls.replicates = [Replicate.objects.create(group=group, number=number) for number in (1, 2)]
    last = began + timedelta(days=DURATION)
    # The whole system booked for the first replicate, its two tanks placed and tagged with the booking.
    cls.booking = ReplicateSystem.objects.create(replicate=cls.replicates[0], system=cls.sealed_system, from_on=began,
                                                 until_on=last)
    cls.placements = [
        ReplicateUnit.objects.create(replicate=cls.replicates[0], unit=cls.sealed_tanks[0], from_on=began, until_on=last,
                                     booking=cls.booking),
        ReplicateUnit.objects.create(replicate=cls.replicates[0], unit=cls.sealed_tanks[1], from_on=began, until_on=last,
                                     booking=cls.booking),
        ReplicateUnit.objects.create(replicate=cls.replicates[1], unit=cls.sealed_tanks[2], from_on=began, until_on=last),
    ]
    # Started past the service, as the experiments' own tests do (a draft is built, then it runs).
    Experiment.objects.filter(pk=cls.experiment.pk).update(status='running', allocation_method='manual',
                                                           allocation_note='XQZ by hand SQZ')
    cls.experiment.refresh_from_db()
    Member.objects.create(experiment=cls.experiment, user=cls.lead, role='lead')
    cls.factor, cls.level, cls.group = factor, level, group

    tank = cls.sealed_tanks[0]
    cls.sealed_batch = stock_fish(cls.boss, tank, 500, '40', days_ago=BEGAN - 1, species=cls.salmon,
                                  name='XQZ batch', notes='XQZ stocked')
    cls.feeding = FeedingRecord.objects.create(unit=tank, date=cls.today - timedelta(days=1), feed=cls.feed,
                                               amount_kg=Decimal('1.5'), notes='XQZ feeding')
    cls.sealed_point = point_of(tank)
    cls.sample = WaterMeasurement.objects.create(point=cls.sealed_point, measured_at=timezone.now() - timedelta(hours=3),
                                                 source='manual', ph=Decimal('7.3'), notes='XQZ water')
    cls.lice = LiceCount.objects.create(unit=tank, date=cls.today - timedelta(days=1), fish_counted=20, adult_females=2,
                                        mobile=0, attached=0, notes='XQZ lice')
    cls.event = HealthEvent.objects.create(site=cls.site, date=cls.today - timedelta(days=1), kind='observation',
                                           findings='XQZ findings')
    cls.event.units.set([tank])
    cls.treatment = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice',
                                             start_date=cls.today - timedelta(days=2),
                                             end_date=cls.today - timedelta(days=1), notes='XQZ treatment')
    cls.treatment.units.set([tank])
    cls.task = Task(title='XQZ weigh the trial tank', due_date=cls.today)
    cls.task.set_place(tank)
    cls.task.save()
    cls.system_task = Task(title='XQZ backwash the trial loop', due_date=cls.today)
    cls.system_task.set_place(cls.sealed_system)
    cls.system_task.save()
    # A second batch in the system's other tank, with an escape and a harvest (their records hang on the operation:
    # sealed with it, `via`), each with the canary in what the record keeps.
    second = cls.sealed_tanks[1]
    cls.second_batch = stock_fish(cls.boss, second, 400, '45', days_ago=BEGAN - 1, species=cls.salmon,
                                  name='XQZ second batch')
    cls.escape = stock_services.record_escape(cls.boss, unit=second, batch=cls.second_batch,
                                              day=cls.today - timedelta(days=2), count=3, cause='XQZ net torn')
    cls.harvest = stock_services.record_harvest(
        cls.boss, unit=second, batch=cls.second_batch, day=cls.today - timedelta(days=1), count=20,
        measured_weight_kg=Decimal('1.1'), facility=cls.facility, vessel='XQZ wellboat',
        handling_ack=check.assess('harvest', second, cls.today - timedelta(days=1), cls.second_batch).fingerprint)
    # A mixed batch: the open batch, part of it moved into X's third tank inside the trial. The batch and the operation
    # stay visible with the open tank's line (any_of); the line into the sealed tank is X's.
    day = cls.today - timedelta(days=2)
    cls.mixed_transfer = stock_services.record_transfer(
        cls.boss, source=cls.open_tank, batch=cls.open_batch, day=day, legs=[(cls.sealed_tanks[2], 100)],
        reason='density', handling_ack=check.assess('transport', cls.open_tank, day, cls.open_batch).fingerprint,
    ) if mixed else None
    cls.sealed_channel = make_channel(cls.device, 'oxygen_mg_l', name='XQZ oxygen')
    from sensors.models import Binding
    cls.binding = Binding.objects.create(channel=cls.sealed_channel, point=cls.sealed_point,
                                         valid_from=timezone.now() - timedelta(days=BEGAN - 1))
    # The rows that hang on X's records: a task's note, checklist and assignee; an alarm at its point and who was told.
    from alarms.models import Alarm, Notification
    from tasks.models import TaskAssignee, TaskChecklistItem, TaskNote
    # Numbered high, as a page is compared with an unknown number's: the walk takes ids out only when they are long.
    cls.task_note = TaskNote.objects.create(id=987600003, task=cls.task, author=cls.lead, body='XQZ note on the weighing')
    cls.checklist = TaskChecklistItem.objects.create(id=987600004, task=cls.task, text='XQZ weigh twenty fish')
    TaskAssignee.objects.create(task=cls.task, user=cls.lead)
    cls.alarm = Alarm.objects.create(id=987600001, source='water_limit', point=cls.sealed_point, parameter='oxygen_mg_l',
                                     severity='critical', site=cls.site, production_department=cls.hall,
                                     opened_at=timezone.now() - timedelta(hours=1), summary='XQZ-1 oxygen 4.0 below 6.0')
    cls.notification = Notification.objects.create(id=987600002, alarm=cls.alarm, recipient=cls.lead, channel='push', level=0,
                                                   queued_at=timezone.now())


@withdrawal_gate.opened('test fixture: a weighing, a pump and a diet of X written straight in the database')
def build_sealed_visit(cls):
    """A vet's visit to X's first tank today: a health control of the site (farm/health/controls.py), X's alone."""
    cls.sealed_visit = HealthEvent.objects.create(site=cls.site, date=cls.today, kind='vet_visit', findings='XQZ visit',
                                                  created_by=cls.boss)
    cls.sealed_visit.units.set([cls.sealed_tanks[0]])


def build_sealed_extras(cls):
    """Adds to X (build_sealed) what a join into its sealed records would count (feed-plan REVIEW-4, §4): a weighing in
    X's first tank named by the hand-weighing source, a pump that serves only X's loop, and a diet protocol assigned
    only to X's first tank, on X's days. Kept out of build_sealed, which many classes share."""
    from farm.models import (
        Equipment, EquipmentSystem, EquipmentType, FeedingProtocol, ProtocolAssignment, ProtocolBand, ProtocolRate,
        WeightSource,
    )
    cls.manual = WeightSource.manual()
    cls.sealed_weighing = stock_services.record_weighing(
        cls.boss, unit=cls.sealed_tanks[0], batch=cls.sealed_batch, day=cls.today - timedelta(days=1),
        avg_weight_g=Decimal('61'), source=cls.manual)
    pump_type = EquipmentType.objects.filter(category='pump').order_by('pk').first()
    cls.sealed_pump = Equipment.objects.create(production_department=cls.hall, equipment_type=pump_type,
                                               name='XQZ pump', code='XQZ-P')
    EquipmentSystem.objects.create(equipment=cls.sealed_pump, system=cls.sealed_system, is_primary=True)
    cls.sealed_diet = FeedingProtocol.objects.create(name='XQZ diet', species=cls.salmon, expected_fcr=Decimal('1.00'),
                                                     status='active')
    band = ProtocolBand.objects.create(protocol=cls.sealed_diet, min_weight_g=0, max_weight_g=None, feed=cls.feed,
                                       meals_per_day=4)
    ProtocolRate.objects.create(band=band, temperature_c=Decimal(12), sfr_pct=Decimal('1.10'))
    began = cls.today - timedelta(days=BEGAN)
    cls.sealed_diet_row = ProtocolAssignment.objects.create(protocol=cls.sealed_diet, unit=cls.sealed_tanks[0],
                                                            valid_from=began, valid_until=began + timedelta(DURATION))


def build_feed(cls):
    """The feed plan's rows in world B, for the non-interference guard (test_confidential.NonInterferenceTests; review
    REVIEW-3: without them it saw no figure of the plan). A protocol of one band on the open tank, its feed in Bergen's
    store far above any need, and a second feed in the store that nothing eats; every batch counted over 5 days without a
    target, today the first, and an order to cover the 2 days from its arrival, which are among them. So the plan has two
    rows, Bergen · Plan feed 3 (the open batch eats it) and Bergen · Spare feed 2 (needed by nobody), both OK, and the
    kilos X adds move no date, day, row or status: only kilos. The plan's feeds are not the feed the worlds record
    feedings of (`cls.feed`, a sealed tank's among them), which the store has never received: X's feeding moves no stock
    here (the store's book is the Storage page's, review F5)."""
    from core.models import PlatformSettings
    from farm.models import FeedingProtocol, ProtocolAssignment, ProtocolBand, ProtocolRate, Supplier
    from inventory import services as store
    from inventory.models import StorageLocation
    PlatformSettings.objects.update(feed_plan_margin_days=2, feed_plan_default_days=5, feed_plan_warning_days=7,
                                    feed_plan_order_margin_days=2, feed_plan_cover_days=2)
    mill = Supplier.objects.create(name='Feed mill AS', code='FM', supplies=['feed'], lead_time_days=2)
    cls.plan_feed = Feed.objects.create(name='Plan feed 3', code='PF-3', feed_type='grower', manufacturer=mill)
    cls.spare_feed = Feed.objects.create(name='Spare feed 2', code='SF-2', feed_type='starter', manufacturer=mill)
    cls.protocol = FeedingProtocol.objects.create(
        name='Open salmon table', species=cls.salmon, expected_fcr=Decimal('1.00'), status='active',
        fcr_between='step', uneaten_between='step', sfr_between='step')
    band = ProtocolBand.objects.create(protocol=cls.protocol, min_weight_g=Decimal(0), max_weight_g=None,
                                       feed=cls.plan_feed, meals_per_day=4)
    for column in ('0', '30'):            # 1 % a day at any temperature: the stand-in one included
        ProtocolRate.objects.create(band=band, temperature_c=Decimal(column), sfr_pct=Decimal(1))
    ProtocolAssignment.objects.create(protocol=cls.protocol, unit=cls.open_tank,
                                      valid_from=cls.today - timedelta(days=30))
    room = StorageLocation.objects.create(site=cls.site, name='Feed store', code='WH-1', kind='warehouse')
    store.receive(cls.boss, supplier=mill, day=cls.today - timedelta(days=1),
                  lines=[(cls.plan_feed, '', None, room, Decimal(5000), None, ''),
                         (cls.spare_feed, '', None, room, Decimal(800), None, '')])


def build_sealed_feed(cls):
    """X's first tank fed by the open protocol from the trial's first day: its batch eats the plan feed, kilos the
    outsider meets only in the plan's totals and its one anonymous line (the owner, 2026-12-03). X's second tank keeps
    no protocol: its batch's plan stops today, a batch not counted to its horizon, eating nothing (review REVIEW-3
    F3-1). The eating one is planned at a stand-in temperature (nothing measured), said to the team only (F3-3); the
    stopped one has no ration to read one for."""
    from farm.models import ProtocolAssignment
    cls.sealed_assignment = ProtocolAssignment.objects.create(
        protocol=cls.protocol, unit=cls.sealed_tanks[0], valid_from=cls.today - timedelta(days=BEGAN),
        notes='XQZ diet')


# The work booked ahead (Y, build_booked_ahead) begins this many days after today, inside the feed plan's 5 days.
AHEAD = 2


def build_ahead_tanks(cls):
    """Two tanks in Bergen's hall that a trial will book from day 0 (build_booked_ahead), in the world compared with and
    without it (review REVIEW-5 F5-3: the same farm, the trial alone added): T-09 with 300 salmon of 60 g, T-08 with 200
    of 150 g, both stocked three days back and fed by the open protocol until the day before day 0. Without the trial no
    protocol is theirs from day 0, so their plans stop there, for everyone; they are any tanks today, on every page."""
    from farm.models import ProtocolAssignment
    cls.ahead_day0 = cls.today + timedelta(days=AHEAD)
    cls.ahead_tanks = [make_unit(code, cls.hall) for code in ('T-09', 'T-08')]
    cls.ahead_batches = [stock_fish(cls.boss, tank, fish, weight, days_ago=3, species=cls.salmon)
                         for tank, fish, weight in zip(cls.ahead_tanks, (300, 200), ('60', '150'))]
    for tank in cls.ahead_tanks:
        ProtocolAssignment.objects.create(protocol=cls.protocol, unit=tank, valid_from=cls.today - timedelta(days=5),
                                          valid_until=cls.ahead_day0 - timedelta(days=1))


def build_booked_ahead(cls):
    """A confidential trial Y started before its day 0, as an experiment may be (reviews REVIEW-4 F4-1, REVIEW-5 F5-1):
    it books build_ahead_tanks' two tanks from day 0, with a diet of its own from day 0 (the plan feed at 2 % a day, for
    fish up to 100 g). Its diet feeds T-09 (about 62 g on day 0) and stops T-08 there (its fish outside the diet's band:
    the projection, read as the system, gives the stop's reason with the diet's name). Today the tanks are no cell, so
    the farm's pages show them as any tanks; the days from day 0 are Y's. Y's texts carry the canary, its diet's name
    with them."""
    from farm.models import FeedingProtocol, ProtocolAssignment, ProtocolBand, ProtocolRate
    diet = FeedingProtocol.objects.create(
        name='XQZ diet ahead', species=cls.salmon, expected_fcr=Decimal('1.00'), status='active', fcr_between='step',
        uneaten_between='step', sfr_between='step')
    band = ProtocolBand.objects.create(protocol=diet, min_weight_g=Decimal(0), max_weight_g=Decimal(100),
                                       feed=cls.plan_feed, meals_per_day=4)
    for column in ('0', '30'):
        ProtocolRate.objects.create(band=band, temperature_c=Decimal(column), sfr_pct=Decimal(2))
    last = cls.ahead_day0 + timedelta(days=28)
    experiment = Experiment.objects.create(
        code=next_code(Experiment, f'E-{cls.today.year}-'), name='XQZ trial ahead SQZ', site=cls.site,
        species=cls.salmon, duration_days=28, starts_on=cls.ahead_day0, hypothesis='XQZ ahead SQZ DQZ',
        primary_endpoint='bfcr', notes='XQZ ahead')
    group = ExperimentGroup.objects.create(experiment=experiment, name='XQZ ahead group SQZ DQZ')
    replicate = Replicate.objects.create(group=group, number=1)
    for tank in cls.ahead_tanks:
        ReplicateUnit.objects.create(replicate=replicate, unit=tank, from_on=cls.ahead_day0, until_on=last)
    # started past the service, as build_sealed: started before its day 0, its cells begin on day 0
    Experiment.objects.filter(pk=experiment.pk).update(status='running', allocation_method='manual',
                                                       allocation_note='XQZ by hand SQZ')
    Member.objects.create(experiment=experiment, user=cls.lead, role='lead')
    for tank in cls.ahead_tanks:
        ProtocolAssignment.objects.create(protocol=diet, unit=tank, valid_from=cls.ahead_day0, valid_until=last,
                                          notes='XQZ diet ahead')
    cls.ahead_experiment = experiment


def build_standing(cls):
    """A tank in Bergen's hall, T-07, as any farm tank is fed (EXP-LATE-1): 400 salmon stocked 30 days back, the open
    protocol assigned to it from then on with no last day, a temperature profile likewise, fed yesterday. The same farm
    is then read with and without a trial without a diet of its own on it (build_standing_trial)."""
    from farm.models import (
        ProtocolAssignment, TemperatureProfile, TemperatureProfileAssignment, TemperatureProfilePoint,
    )
    cls.standing_tank = make_unit('T-07', cls.hall)
    cls.standing_batch = stock_fish(cls.boss, cls.standing_tank, 400, '60', days_ago=30, species=cls.salmon)
    cls.profile = TemperatureProfile.objects.create(name='Hall profile', species=cls.salmon, status='active')
    for weight, temperature in ((0, '11'), (5000, '11')):
        TemperatureProfilePoint.objects.create(profile=cls.profile, weight_g=Decimal(weight), temperature_c=Decimal(temperature))
    began = cls.today - timedelta(days=45)
    cls.standing_row = ProtocolAssignment.objects.create(protocol=cls.protocol, unit=cls.standing_tank, valid_from=began)
    cls.standing_profile_row = TemperatureProfileAssignment.objects.create(profile=cls.profile, unit=cls.standing_tank,
                                                                           valid_from=began)
    with withdrawal_gate.opened('test fixture: a feeding written straight in the database'):
        FeedingRecord.objects.create(unit=cls.standing_tank, date=cls.today - timedelta(days=1), feed=cls.plan_feed,
                                     amount_kg=Decimal('0.2'))
    # a plan from a past day reads the rows as they were recorded by then
    recorded_at(timezone.now() - timedelta(days=45))


def build_standing_trial(cls, first, last, tank=None, status='running'):
    """A confidential trial without a diet of its own (Z: its factor is not the feed) that holds `tank` (build_standing's)
    from `first` to `last`: its fish eat by the farm's own table, whose row no one touches. Its texts carry the canary."""
    experiment = Experiment.objects.create(
        code=next_code(Experiment, f'E-{cls.today.year}-'), name='XQZ density trial SQZ', site=cls.site, species=cls.salmon,
        duration_days=(last - first).days, starts_on=first, hypothesis='XQZ density SQZ DQZ', primary_endpoint='bfcr',
        notes='XQZ density')
    group = ExperimentGroup.objects.create(experiment=experiment, name='XQZ dense group SQZ DQZ')
    ReplicateUnit.objects.create(replicate=Replicate.objects.create(group=group, number=1), unit=tank or cls.standing_tank,
                                 from_on=first, until_on=last)
    # started past the service, as build_sealed
    Experiment.objects.filter(pk=experiment.pk).update(status=status, allocation_method='manual',
                                                       allocation_note='XQZ by hand SQZ')
    Member.objects.create(experiment=experiment, user=cls.lead, role='lead')
    return experiment


def sealed_ids(cls):
    """{model label: [pk]} of every record of X and on its cells: what a route is tried with in place of its argument."""
    rows = [cls.experiment, cls.factor, cls.level, cls.group, *cls.replicates, *cls.placements, cls.booking,
            *cls.sealed_tanks,
            cls.sealed_system, cls.sealed_batch, cls.feeding, cls.sealed_point, cls.sample, cls.lice, cls.event,
            cls.treatment, cls.task, cls.system_task, cls.sealed_channel, cls.binding, cls.task_note, cls.checklist,
            cls.alarm, cls.notification, cls.second_batch, cls.escape.escape_record, cls.harvest.harvest_record,
            *cls.sealed_batch.movements.values_list('operation', flat=True).distinct(),
            *cls.second_batch.movements.values_list('operation', flat=True).distinct(),
            *(getattr(cls, name) for name in ('taking', 'sealed_day', 'sealed_floor') if getattr(cls, name, None) is not None)]
    # (The mixed batch's line into X's tank is not tried as a route's argument: a stock line's id is a short number,
    # which the walk cannot take out of a page; no route names a stock line. Its log entry is in the walk's lists. The
    # same for the taking's line and its draw (build_sealed_medicine): its operation is tried, the store's void's.)
    found = {}
    from farm.models import StockOperation
    for row in rows:
        if not hasattr(row, '_meta'):
            row = StockOperation.all_objects.get(pk=row)
        found.setdefault(row._meta.label, []).append(row.pk)
    return found


def touched_ids(cls):
    """{model label: [pk]} of the farm's records X's records lie on, which everyone reads: the store's item and lot X's
    taking is drawn from (build_sealed_medicine). Their pages show the taking as one anonymous amount: the walk looks
    into them for the canary (test_confidential.OPEN_RECORDS)."""
    if getattr(cls, 'taking', None) is None:
        return {}
    return {'inventory.InventoryItem': [cls.medicine_item.pk], 'inventory.InventoryLot': [cls.medicine_lot.pk]}


# The random tokens of an answer, new on every one: the CSRF token (form field, cookie, the page's JSON) and the
# Content-Security-Policy's nonce (the page's script tags and the header). THE patterns: the walk
# (test_confidential.normal) and every search of a page for a sealed name (`page_text`) take them out.
CSRF = re.compile(rb'(csrfmiddlewaretoken" value="|csrftoken=|"csrfToken": ")[^"; ]+')
NONCE = re.compile(rb'''(nonce="|'nonce-)[A-Za-z0-9+/=_-]+''')


def without_tokens(data):
    """`data` (bytes) with the random tokens' values taken out."""
    return NONCE.sub(rb'\1-', CSRF.sub(rb'\1-', data))


def page_text(response):
    """A page's text without its random tokens: a sealed name looked for in it is never "found" in a token that happens
    to spell it (runs 45787013960 and 45794140443: a nonce and a CSRF token held "XQZ")."""
    return without_tokens(response.content).decode()


def build_medicine_store(cls):
    """The farm's medicine cabinet (plan/medicine-stock/SPEC.md v2, 7): Salmosan in the medicine cabinet on Bergen,
    2 kg of lot S-2611 delivered by a pharmacy five days back. The farm's own, in world B: whoever reads the store sees
    the cabinet, the delivery and the lot, with or without X (test_confidential.NonInterferenceTests reads them before
    X)."""
    from inventory import services as store
    from inventory.models import InventoryItem, InventoryLot, StorageLocation
    cls.pharmacy = Supplier.objects.create(name='Test Apotek', code='TAP', supplies=['medicines'])
    cls.cabinet = StorageLocation.objects.create(site=cls.site, name='Medicine cabinet', code='MC-1',
                                                 kind='medicine_cabinet')
    store.receive(cls.boss, supplier=cls.pharmacy, day=cls.today - timedelta(days=BEGAN),
                  lines=[(cls.medicine, 'S-2611', cls.today + timedelta(days=200), cls.cabinet, Decimal('2'), None, '')],
                  units={cls.medicine: 'kg'})
    cls.medicine_lot = InventoryLot.objects.get(number='S-2611')
    cls.medicine_item = InventoryItem.objects.get(medicine=cls.medicine)


def take_for(cls, treatment, day, quantity=Decimal('0.4')):
    """`treatment` (a course of the world's Salmosan) made a store treatment, its prescription carrying the canary, and
    `quantity` of lot S-2611 taken from the cabinet for it on `day` (build_medicine_store): the taking's operation."""
    from inventory import services as store
    with withdrawal_gate.opened("test fixture: a course from the store, its prescription the canary's"):
        Treatment.objects.filter(pk=treatment.pk).update(medicine_source='store', prescribed_by='XQZ prescriber',
                                                         prescription_ref='XQZ-RX')
    treatment.refresh_from_db()
    return store.draw_for_treatment(cls.boss, treatment=treatment, location=cls.cabinet, lot=cls.medicine_lot, day=day,
                                    quantity=quantity)


@withdrawal_gate.opened('test fixture: a closed temperature day and a floor of X written straight in the database')
def build_sealed_withdrawal(cls):
    """What X's withdrawal is counted from: a closed temperature day at its first tank and a floor under its course, each with
    the dialog that works the one out again and lifts the other. Numbered high, as the alarm of X is."""
    from farm.models import ProbeDay, WithdrawalFloor
    cls.sealed_day = ProbeDay.objects.create(
        id=987600005, point=cls.sealed_point, day=cls.today - timedelta(days=1), channel_no=987601, mean_c=Decimal('9.5'),
        covered_seconds=86400, hours=24, readings=24, ranged=True, hours_needed=20, hold_seconds=3600, counts=True, how='closed')
    cls.sealed_floor = WithdrawalFloor.objects.create(id=987600006, treatment=cls.treatment, batch=cls.sealed_batch,
                                                      not_before=cls.today + timedelta(days=40), origin='landing',
                                                      reason='XQZ the vet asked for it')


def build_sealed_medicine(cls):
    """X's treatment takes its medicine from the farm's store (plan/medicine-stock/SPEC.md v2, 7): the farm's cabinet
    (build_medicine_store) and X's taking from it (build_sealed_taking). The cabinet, the medicine and the lot are the
    farm's: an outsider sees the lot's book with the taking counted, never the taking."""
    build_medicine_store(cls)
    build_sealed_taking(cls)


def build_sealed_taking(cls):
    """X's course is from the store, its prescription carrying the canary, and 0.4 kg of the lot of
    build_medicine_store (made before) is taken for it on its first day (cls.taking)."""
    cls.taking = take_for(cls, cls.treatment, cls.treatment.start_date)
