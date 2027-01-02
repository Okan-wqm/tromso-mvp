"""A farm run at random for years, through the program's own services (farm/tests/test_random_farms.py): what they refuse is
refused, what they ask is asked and gone past, and the clock moves on between the steps, so a record is dated in the correction
window of ITS day, as on a farm. The same seed is the same farm: the ids too (`RandomFarm.running` seeds uuid4), so an order that
falls to an id falls the same way."""
import random
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q

from core import softdelete
from core.models import AuditLog, PlatformSettings
from core.testing import CLOCK
from experiments.models import Experiment, ExperimentGroup, Member, Replicate, ReplicateUnit
from experiments.tests.world import area_perms, person
from farm import loops, withdrawal_gate as gate
from farm.feeding import assignments, services as feeding_services
from farm.handling import check
from farm.health import read as health_read, services as health_services, withdrawal
from farm.health.courses import Answer
from farm.models import (Batch, Feed, FeedingProtocol, FeedingRecord, Medicine, MedicineWithdrawal, ProductionDepartment,
                         ProtocolAssignment, ProtocolBand, ProtocolRate, SamplingPoint, Site, StockMovement, StockOperation, System, Tank,
                         TemperatureProfile, TemperatureProfileAssignment, TemperatureProfilePoint, Treatment, UnitSystemPeriod, WaterMeasurement,
                         WithdrawalFloor)
from farm.models.handling import KIND_OF_OPERATION, WithdrawalAcknowledgement
from farm.resources.feed import FeedResource
from farm.resources.medicine import MedicineWithdrawalList
from farm.resources.species import SpeciesResource
from farm.stock import services, unusual
from farm.water import services as water_services

from .helpers import make_facility, make_species, point_of
from .plain_farm import Books, Line, Operation, Rows, midnight
from .plain_holds import Courses, Holds
from .test_stock import make_unit

D, DAY = Decimal, timedelta(days=1)
WINDOW = 31                      # the correction window's default
# The questions a write asks, and the argument that goes past each
TICKS = {'over_capacity_ack': 'ack', 'high_rate_ack': 'ack', 'size_mix_ack': 'size_mix_ack', 'large_count_ack': 'large_count_ack',
         'water_type_ack': 'water_type_ack', 'fallow_ack': 'fallow_ack', 'listed_disease_ack': 'listed_disease_ack'}


@dataclass
class Step:
    """What was tried, what it was to be (`refusal`: why the rules refuse it, None: they do not), and what came of it."""
    said: str
    refusal: object = None
    done: object = None
    error: object = None
    asked: dict = field(default_factory=dict)
    changed: list = field(default_factory=list)      # what the withdrawal guard asked (farm.health.withdrawal.Change)
    stock: bool = False                              # a stock operation, or its void
    own: object = None                               # the harvest or delivery it recorded
    into: tuple = ()                                 # the units production fish came into (a void: came back to)
    day: object = None
    order: tuple = None                              # its place among the operations of its day
    units: tuple = ()                                # where it was done
    record: object = None                            # the feeding, or the operation voided
    before: object = None                            # the withdrawals read plainly before it (Holds), when it can change one
    locked: frozenset = frozenset()                  # the batches the write that stood took the locks of
    alone: dict = None                               # a round: what its rows leave and ask, recorded one by one
    together: dict = None                            # and what the round left and asked
    records: tuple = ()                              # the feedings of a feeding round
    floors: object = None                            # a treatment entered again: the floors of the one before, {(batch, day)}


class RandomFarm:
    """`steps` of a farm that begins on `begins` and goes on for about `days` days."""
    # what a step does, and how often of a hundred
    DOES = {'stocking': 7, 'operation': 15, 'tour': 9, 'void': 9, 'again': 5, 'feedings': 18, 'water': 10, 'assignment': 4,
            'treatment': 9, 'corrected': 3, 'floor': 2, 'reference': 2.5, 'rule': 3.5, 'gone_or_back': 3, 'first_cold': 4,
            'round': 4, 'other_loop': 5, 'moved_twice': 4, 'feeding_round': 6}
    MEDICATED = .07                                   # the share of the runs of feedings that are of medicated feed

    def __init__(self, seed, steps=60, days=700, begins=date(2024, 9, 16)):
        self.rng, self.seed, self.steps, self.days = random.Random(seed), seed, steps, days
        self.vets = random.Random(f'vets {seed}')     # what prescriptions and product texts say: drawn apart from the farm's steps
        self.now = datetime.combine(begins, time(9, 30), tzinfo=UTC)
        self.tally = Counter()
        self.trial = None                             # (the unit, the first day) of a running confidential trial
        self.number = 0
        self.busy = []                               # (unit, day) of what was done
        self.locks = set()                            # the batches locked since the last call began
        self.out = {}                                 # the units deleted now: {id: the unit}
        self.gone, self.ended = [], []                # voided and not entered again yet: (what enters it again, its record)

    @contextmanager
    def running(self):
        """The farm's clock, its ids, and what its writes lock. The clock goes on by a microsecond each time it is read, so no two records
        of one write are entered at the same moment, as on a real one. The ids are drawn where `uuid4` takes its chance from: a model's
        default holds the function itself."""
        ids, real = random.Random(f'ids {self.seed}'), services.locked

        def clock():
            self.now += timedelta(microseconds=1)
            return self.now

        def locked(model, pks, **given):
            pks = set(pks)
            if model is Batch:
                self.locks |= pks
            return real(model, pks, **given)
        with mock.patch(CLOCK, side_effect=clock), mock.patch.object(
                uuid, 'os', SimpleNamespace(urandom=ids.randbytes)), mock.patch.object(
                services, 'locked', locked):
            yield self

    # ---- the farm --------------------------------------------------------------------------------------------------------
    def build(self):
        rng = self.rng
        self.user, self.mate = (get_user_model().objects.create_superuser(name, f'{name}@example.com', 'x') for name in ('farm', 'mate'))
        self.land = Site.objects.create(name='Hall site', code='HS', timezone='Europe/Oslo')
        self.sea = Site.objects.create(name='Sea site', code='SS', timezone='America/Santiago', type='sea_cage', latitude=D(69),
                                       longitude=D(17))
        hall = ProductionDepartment.objects.create(site=self.land, name='Hall', code='HA')
        cages = ProductionDepartment.objects.create(site=self.sea, name='Cages', code='CA')
        self.loops = [System.objects.create(site=self.land, production_department=hall, name=f'Loop {n}', code=f'LO-{n}')
                      for n in (1, 2)]
        for loop in self.loops:
            point_of(loop)                            # every loop has its point, as one made on its tab has
        some = {'max_density_kg_m3': D(12)}
        self.halls = [make_unit('H-1', hall, system=self.loops[0], **some), make_unit('H-2', hall, system=self.loops[0], **some),
                      make_unit('H-3', hall, system=self.loops[1], **some), *(make_unit(f'H-{n}', hall, **some) for n in (4, 5))]
        self.cages = [make_unit(f'C-{n}', cages, **some) for n in (1, 2, 3, 4)]
        self.units = [*self.halls, *self.cages]
        self.at_sea = {unit.pk for unit in self.cages}
        self.dry = {each.pk for each in [*self.units, *self.loops] if rng.random() < .25}      # nobody ever takes a sample there
        self.zone = {unit.pk: ZoneInfo((self.sea if unit.pk in self.at_sea else self.land).timezone) for unit in self.units}
        self.salmon = make_species(optimum_temperature_c=D('13.0'), withdrawal_temperature_c=rng.choice([None, D('3.0'), D('6.0')]),
                                   max_weight_ratio=None)
        self.lump = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', cleaner_fish_type='lumpfish', max_weight_ratio=None,
                                 withdrawal_temperature_c=D('4.0'))
        self.outsider = person('outsider', *area_perms(exclude_apps=('experiments',)))      # reads the farm, never the trial
        self.facility = make_facility()
        self.feeds = [Feed.objects.create(name=f'Pellet {n}', code=f'P-{n}', feed_type='grower', pellet_size_mm=D(n + 1))
                      for n in (1, 2)]
        self.medicated = Feed.objects.create(name='Medicated', code='P-M', feed_type='medicated', pellet_size_mm=D(3))
        self.medicines = [self._medicine('Days', days=9), self._medicine('Long', days=70, margin='15.0'),
                          self._medicine('Degrees', degree_days=D(150), margin='20.0'), self._medicine('Few degrees', degree_days=D(40)),
                          self._medicine('Both', days=20, degree_days=D(90), administration='in_feed'), self._medicine('Vet', days=5, basis='vet'),
                          self._medicine('Unknown'), self._medicine('Salmon only', days=25, species=self.salmon),
                          self._medicine('One of its own', days=6, more=[{'species': self.lump, 'degree_days': D(120)}])]
        self.protocols = [self._protocol('Smooth', 'smooth', 1), self._protocol('Steps', 'step', 0)]
        self.wrasse = self._protocol('Cleaner', 'step', 0, species=self.lump)
        self.profile = TemperatureProfile.objects.create(name='Budget', species=self.salmon, status='active')
        for weight, degrees in ((10, '14.0'), (200, '12.0'), (1500, '9.5')):
            TemperatureProfilePoint.objects.create(profile=self.profile, weight_g=weight, temperature_c=D(degrees))
        return self

    def _medicine(self, name, days=None, degree_days=None, margin='0', basis='', administration='bath', species=None, more=()):
        medicine = Medicine.objects.create(name=name, kind='lice', administration=administration, active_substance='azamethiphos',
                                           lice_report_code='AZAMETHIPHOS')
        if days is not None or degree_days is not None:
            with gate.opened('test fixture: a medicine’s withdrawal'):
                MedicineWithdrawal.objects.create(medicine=medicine, days=days, degree_days=degree_days, safety_margin_pct=D(margin),
                                                  basis=basis, species=species, **self._text(basis))
                for row in more:
                    MedicineWithdrawal.objects.create(medicine=medicine, basis=basis, **row, **self._text(basis))
        return medicine

    def _text(self, basis):
        """The dose and the length a product text states a withdrawal for, of half the rows that have one."""
        vets = self.vets
        if basis == 'vet' or vets.random() < .5:
            return {'dose_value': None, 'dose_unit': '', 'length_min': None, 'length_max': None}
        least = vets.choice([None, 1, 2, 30])
        return {'dose_value': D(vets.choice([5, 10])), 'dose_unit': vets.choice(['mg_l', 'mg_kg_day', 'mg_kg_day']), 'length_min': least,
                'length_max': vets.choice([None, (least or 1) + vets.choice([0, 1, 4, 30])])}

    def _prescribed(self, method):
        """How a course was given, and the withdrawal on its prescription, of half the courses."""
        vets = self.vets
        said = {} if vets.random() < .5 else {'dose_value': D(vets.choice([4, 10, 20])), 'dose_unit': vets.choice(['mg_l', 'mg_kg_day']),
                                              'bath_minutes': vets.choice([None, 20, 45, 90]) if method == 'bath' else None}
        if vets.random() < .5:
            said.update({'withdrawal_degree_days': vets.choice([None, D(0), D(60), D(300)]), 'withdrawal_days': vets.choice([None, 0, 12, 50])})
        asked = {{'withdrawal_degree_days': 'prescribed_degree_days', 'withdrawal_days': 'prescribed_days'}.get(name, name): value
                 for name, value in said.items()}
        return said, asked

    def _protocol(self, name, between, uneaten, species=None):
        rng = self.rng
        protocol = FeedingProtocol.objects.create(name=name, species=species or self.salmon, expected_fcr=D('1.07'),
                                                  uneaten_pct=D(uneaten) * 3, status='active', fcr_between=between,
                                                  uneaten_between=between, sfr_between=between)
        for low, high in ((0, 60), (60, 350), (350, None)):
            band = ProtocolBand.objects.create(
                protocol=protocol, min_weight_g=D(low), max_weight_g=None if high is None else D(high), feed=self.feeds[0],
                meals_per_day=rng.randint(1, 5), expected_fcr=rng.choice([None, D('0.93'), D('1.21')]))
            top = D(rng.randint(90, 260)) / 100
            for degrees, share in ((4, '0.41'), (9, '0.77'), (15, '1')):
                ProtocolRate.objects.create(band=band, temperature_c=D(degrees), sfr_pct=(top * D(share)).quantize(D('0.01')))
        return protocol

    # ---- what stands -----------------------------------------------------------------------------------------------------
    def today(self, unit):
        return self.now.astimezone(self.zone[unit.pk]).date()

    def near(self, unit):
        """The other units of its place."""
        return [each for each in (self.cages if unit.pk in self.at_sea else self.halls) if each != unit and each.pk not in self.out]

    def books(self, asked=(), growth=True, **changed):
        return Books(Rows(**changed), self.now, asked, growth=growth)

    def holds(self, books, today=None):
        return Holds(books, Courses(), today or min(self.today(unit) for unit in self.units))

    def refusal(self, without=(), also=None, meal=None, course=None):
        """Why the rules refuse the farm as it would be (None: they do not): a ledger that cannot be, two species in a unit on
        land, a feeding or a treatment without fish. `also`: an operation more, `meal`: a feeding, `course`: (the units, the
        first day) of a treatment; `without`: the ids left out."""
        rows = Rows(without, [also] if also is not None else ())
        rows.meals = [each for each in rows.meals if each.id not in without] + ([meal] if meal is not None else [])
        books = Books(rows, self.now, growth=False)
        if books.wrong:
            return books.wrong[0]
        for op, state in books.states:
            for unit in {line.unit for line in op.lines if line.fish > 0} - self.at_sea:
                if len({batch in rows.cleaner for where, batch in state if where == unit}) > 1:
                    return 'two species in a unit on land'
        if books.orphans:
            return 'a feeding without fish'
        for treatment, units in Courses().treatments:
            if treatment.pk not in without and treatment.before_batch_id is None:
                course_of = [(units, treatment.start_date)]
                if any(not self._fish_on(books, unit, day) for units, day in course_of for unit in units):
                    return 'a treatment without fish'
        if course is not None and any(not self._fish_on(books, unit, course[1]) for unit in course[0]):
            return 'a treatment without fish'
        return None

    @staticmethod
    def _fish_on(books, unit, day):
        return any(where == unit for state in (books.at_end(day - DAY), books.at_end(day)) for where, _batch in state)

    # ---- a step -----------------------------------------------------------------------------------------------------------
    def step(self):
        """Lets some days go by, then does something; gives its Steps, each before the next is taken (a run of feedings is several)."""
        rng, self.number = self.rng, self.number + 1
        if self.number == self.steps // 3:
            self.begin_trial()
        hours = rng.choice([rng.uniform(0.2, 20), rng.uniform(0, 48 * self.days / self.steps), rng.uniform(0, 48 * self.days / self.steps)])
        self.now += timedelta(hours=hours)
        if rng.random() < .1:                         # near a midnight of one of the sites
            zone = rng.choice([ZoneInfo(self.land.timezone), ZoneInfo(self.sea.timezone)])
            local = self.now.astimezone(zone)
            self.now = midnight(local.date() + DAY, zone).astimezone(UTC) + timedelta(minutes=rng.randint(-50, 50))
        self.stocked = [(key, fish) for key, (fish, _grams, _stay) in sorted(
            self.books(growth=False).at_end(date.max - DAY).items(), key=lambda item: self._name(item[0]))]
        what = rng.choices(list(self.DOES), list(self.DOES.values()))[0]
        done = getattr(self, 'stocking' if len(self.stocked) < 3 else what)()
        return (each for each in ([done] if done is None or isinstance(done, Step) else done) if each is not None)

    def begin_trial(self):
        """A confidential trial in one of the tanks on land, whatever swims in it, for longer than the farm goes on."""
        unit = self.rng.choice(self.halls)
        self.trial = unit.pk, first = unit.pk, self.today(unit) + DAY
        experiment = Experiment.objects.create(code='E-2025-001', name='Diet trial', site=self.land, species=self.salmon, duration_days=900,
                                               starts_on=first, hypothesis='x', primary_endpoint='bfcr')
        group = ExperimentGroup.objects.create(experiment=experiment, name='Group')
        replicate = Replicate.objects.create(group=group, number=1)
        ReplicateUnit.objects.create(replicate=replicate, unit=unit, from_on=first, until_on=first + DAY * 900)
        Experiment.objects.filter(pk=experiment.pk).update(status='running', allocation_method='manual', allocation_note='x')
        for user, role in ((self.user, 'lead'), (self.mate, 'researcher')):
            Member.objects.create(experiment=experiment, user=user, role=role)

    def _name(self, key):
        return next(unit.code for unit in self.units if unit.pk == key[0]), Batch.all_objects.get(pk=key[1]).code

    def back(self, unit):
        """A day a record of `unit` is dated on: often today, often a day something else was done there or the day after it, at
        most the window back."""
        rng, today = self.rng, self.today(unit)
        busy = [day for where, day in self.busy[-60:] if where == unit.pk and today - day < DAY * WINDOW]
        if busy and rng.random() < .4:
            return min(today, rng.choice(busy) + DAY * rng.choice([0, 0, 0, 1]))
        return self.today(unit) - DAY * rng.choice([0, 0, 1, rng.randint(0, 6), rng.randint(0, WINDOW), rng.randint(0, WINDOW)])

    def go(self, step, call, handling=None, **given):
        """Calls the service, going past what it asks, until it answers; what it asked is kept in `step`."""
        if any(unit.pk in self.out for unit in step.units):
            step.refusal = 'maybe'                              # a unit deleted meanwhile: what is refused then is not ruled here
        step.before = self.holds(self.books(growth=False), min(self.today(unit) for unit in step.units)) if step.units else None
        for _round in range(12):
            self.locks.clear()
            try:
                with transaction.atomic():
                    step.done = call(**given) or True
                break
            except withdrawal.WithdrawalChanged as refused:
                given['withdrawal_ack'] = refused.change.fingerprint
                step.changed.append(refused.change)
            except (ValidationError, IntegrityError) as refused:
                step.error = found = refused.message_dict if isinstance(refused, ValidationError) and hasattr(
                    refused, 'error_dict') else {'': [str(refused)]}
                more = {TICKS[key]: True for key in found if key in TICKS and not given.get(TICKS[key])}
                if 'handling_ack' in found and handling is not None:
                    more['handling_ack'] = handling()
                if 'purpose' in found and 'purpose' not in given:
                    more['purpose'] = 'destruction'
                step.asked.update({key: found[key] for key in found if key in TICKS or key in ('handling_ack', 'purpose')})
                if not more or all(given.get(name) == value for name, value in more.items()):
                    break
                given.update(more)
        else:
            raise AssertionError(f'{step.said}: asked without end: {step.error}')
        if step.done is not None:
            step.error, step.locked = None, frozenset(self.locks)
            self.busy += [(unit.pk, step.day) for unit in step.units if step.day is not None]
        self.now += timedelta(milliseconds=1)                   # no two records are entered at the same moment
        self.tally[f'{step.said.split(" ")[0]} {"done" if step.done is not None else "refused"}'] += 1
        return step

    def _operation(self, said, kind, day, lines, call, handling=None, replaces=None, **about):
        """An operation told to the rules first (`refusal`), then done. `lines`: [(unit, batch, kind, fish, weight, pair,
        reason)]."""
        first = 10 ** 12
        place = (replaces.place or replaces.movements.order_by('pk').first().pk) if replaces is not None and replaces.date == day else first
        told = Operation('told', kind, day, (place, first), about.get('stocked_on'), about.get('emptied', False), False, tuple(
            Line(first + index, unit.pk, batch.pk if batch is not None else 'new', what, fish, weight, pair, None, reason)
            for index, (unit, batch, what, fish, weight, pair, reason) in enumerate(lines)))
        step = Step(f'{said} {day:%d.%m.%Y}', self.refusal(also=told), stock=True, day=day,
                    units=tuple({unit.pk: unit for unit, *_rest in lines}.values()))
        if any((self.today(unit) - day).days > WINDOW for unit in step.units):
            step.refusal = 'too old'
        elif kind == 'harvest' and lines[0][1].species.is_cleaner_fish:
            step.refusal = 'cleaner fish are not harvested'
        self.go(step, lambda **given: call(**given, **({'replaces': replaces} if replaces is not None else {})), handling)
        if step.done is not None:
            step.own = step.done.pk if kind in ('harvest', 'delivery') else None
            step.order = (step.done.place or step.done.movements.order_by('pk').first().pk, step.done.movements.order_by('pk').first().pk)
            step.into = tuple(sorted({unit.pk for unit, batch, _what, fish, *_rest in lines if fish > 0
                                      and not (batch.species if batch is not None else about['species']).is_cleaner_fish}, key=str))
        return step

    # ---- the stock ----------------------------------------------------------------------------------------------------
    def stocking(self, replaces=None):
        rng, user = self.rng, self.user
        lump = rng.random() < .22
        chosen = rng.sample([unit for unit in (self.cages if lump else self.units) if unit.pk not in self.out], rng.choice([1, 1, 2]))
        day, species = min(self.back(unit) for unit in chosen), self.lump if lump else self.salmon
        lines = [(unit, rng.randint(150, 9000), D(rng.randint(20000, 4000000)) / 10000) for unit in chosen]
        told = [(unit, None, 'input', fish, weight, None, '') for unit, fish, weight in lines]
        given = {'species': species, 'input_stage': 'fry', 'origin': 'own_hatchery', 'day': day, 'lines': lines,
                 'medicine_before': rng.choice(['none', 'none', 'unknown', 'given'])}
        if given['medicine_before'] == 'given':
            given.update(medicine_given=rng.choice(self.medicines), medicine_last_day=day - DAY * rng.randint(0, 20))
        if lump:
            given['provenance'] = 'farmed'
        if rng.random() < .35:
            stocked_on = day - DAY * rng.randint(0, 500)
            return self._operation('opening', 'input', day, told, lambda **more: services.record_opening_balance(
                user, stocked_on=stocked_on, year_class=2024, document='book', **given, **more), stocked_on=stocked_on, species=species)
        return self._operation('stocking', 'input', day, told, lambda **more: services.record_input(user, **given, **more), species=species)

    def operation(self, replaces=None):
        """Something done to a batch in a unit; again in the place of a voided one (`replaces`), of its kind."""
        rng, user = self.rng, self.user
        (unit_id, batch_id), have = rng.choice(self.stocked)
        unit, batch = next(unit for unit in self.units if unit.pk == unit_id), Batch.all_objects.select_related('species').get(pk=batch_id)
        day = self.back(unit)
        if replaces is not None:
            line = replaces.movements.select_related('batch__species').order_by('pk').first()
            unit, batch = next(each for each in self.units if each.pk == line.unit_id), line.batch
            day = replaces.date if rng.random() < .8 else self.back(unit)
        that_day = self.books(growth=False).at_end(day).get((unit.pk, batch.pk), (0,))[0]
        kinds = {'mortality': 2, 'cull': 2, 'escape': 1, 'delivery': 1, 'harvest': 2, 'count': 2, 'weighing': 5, 'transfer': 6, 'grading': 3}
        if batch.species.is_cleaner_fish:
            kinds.update(harvest=.2, cull=3)
        kind = rng.choices(list(kinds), list(kinds.values()))[0]
        if replaces is not None:
            kind = 'escape' if replaces.escape is not None else 'count' if replaces.kind == 'adjustment' else replaces.kind
        few = kind in ('mortality', 'cull', 'escape') and rng.random() < .85
        some = that_day if rng.random() < .2 and that_day else rng.randint(1, max(1, have // 12 if few else have + 3))
        place = {'unit': unit, 'batch': batch, 'day': day}
        said, lines, about = f'{kind} {unit.code} {batch.code} {some}', [(unit, batch, kind, -some, None, None, '')], {}

        def handling():
            return check.assess(KIND_OF_OPERATION[kind], unit, day, batch, with_earliest=False, operation=kind).fingerprint

        def weight():
            return D(rng.randint(30000, 25000000)) / 10000
        if kind == 'mortality':
            weighed = rng.choice([None, D(rng.randint(1, 900)) / 100])
            call = lambda **more: services.record_mortality(user, count=some, cause='disease', measured_weight_kg=weighed, **place, **more)
        elif kind == 'cull':
            reason = 'sampling' if rng.random() < .6 and 'sampling' in services.cull_reasons(batch) else 'sick'
            call = lambda **more: services.record_cull(user, count=some, reason=reason, notes='x', **place, **more)
        elif kind == 'escape':
            lines = [(unit, batch, 'adjustment', -some, None, None, 'escape')]
            call = lambda **more: services.record_escape(user, count=some, cause='hole', **place, **more)
        elif kind == 'delivery':
            call = lambda **more: services.record_delivery(user, count=some, destination='Buyer', **place, **more)
        elif kind == 'harvest':
            everything = rng.random() < .3
            if everything:
                about['emptied'] = True
                if that_day > some:
                    lines.insert(0, (unit, batch, 'adjustment', some - that_day, None, None, 'unaccounted_loss'))
            call = lambda **more: services.record_harvest(user, count=some, measured_weight_kg=D(rng.randint(100, 9000)) / 10,
                                                          facility=self.facility, everything=everything, **place, **more)
        elif kind == 'count':
            delta = rng.choice([-1, 1]) * rng.randint(1, max(1, have // 9))
            said, lines = f'count {unit.code} {batch.code} {delta}', [(unit, batch, 'adjustment', delta, None, None, 'count_correction')]
            call = lambda **more: services.record_count_correction(user, count_delta=delta, reason='recount', **place, **more)
        elif kind == 'weighing':
            average, sampled = weight(), rng.random() < .4
            if sampled:                                   # a sample of fish weighed together
                fish, kilos = rng.randint(20, 90), D(rng.randint(100, 90000)) / 1000
                average = (kilos * 1000 / fish).quantize(D('0.0001'))
                call = lambda **more: services.record_weighing(user, sample_count=fish, sample_weight_kg=kilos, **place, **more)
            else:
                call = lambda **more: services.record_weighing(user, avg_weight_g=average, **place, **more)
            lines = [(unit, batch, 'weighing', 0, average, None, '')]
        else:
            others = self.near(unit) if rng.random() < .85 else [each for each in self.units if each != unit and each.pk not in self.out]
            targets, rest, legs = rng.sample(others, rng.choice([1, 1, 2])), some, []
            for index, target in enumerate(targets):
                part = rest if index == len(targets) - 1 else rng.randint(0, rest)
                rest -= part
                if part:
                    legs.append((target, part))
            said = f'{kind} {unit.code} {batch.code} {[(target.code, fish) for target, fish in legs]}'
            if kind == 'transfer':
                return self.transfer(unit, batch, day, legs, handling, replaces)
            else:
                outputs = [(target, fish, weight(), '') for target, fish in legs]
                left = weight() if that_day > some or rng.random() < .05 else None
                lines = [line for pair, (target, fish, average, _size) in enumerate(outputs, 1) for line in (
                    (unit, batch, 'transfer_out', -fish, average, pair, ''), (target, batch, 'transfer_in', fish, average, pair, ''))]
                if left is not None and that_day > some:                # with none left, what they weigh is not recorded
                    lines.append((unit, batch, 'weighing', 0, left, None, ''))
                call = lambda **more: services.record_grading(user, source=unit, batch=batch, day=day, outputs=outputs,
                                                              remainder_avg_weight_g=left, course=self._goes_on(legs), **more)
        of = lines[0][2] if kind == 'escape' else 'adjustment' if kind == 'count' else kind
        return self._operation(said, of, day, lines, call, handling, replaces, **about)

    def _joined(self):
        """Fish treated in a unit, and a batch stocked beside them some days later: [(unit, batch, a day between, the fish there)]."""
        rng, books = self.rng, self.books(growth=False)
        for (unit_id, batch_id), _have in rng.sample(self.stocked, len(self.stocked)):
            unit, batch = next(unit for unit in self.units if unit.pk == unit_id), Batch.all_objects.select_related('species').get(pk=batch_id)
            start = self.today(unit) - DAY * rng.randint(8, 20)
            if unit.pk in self.out or batch.species_id != self.salmon.pk or (unit_id, batch_id) not in books.at_end(start - DAY):
                continue
            yield self._course([unit], next(each for each in self.medicines if each.name == 'Long'), start, start)
            came = start + DAY * rng.randint(2, 7)
            lines = [(unit, rng.randint(150, 900), D(rng.randint(20000, 4000000)) / 10000)]
            yield self._operation('stocking', 'input', came, [(unit, None, 'input', fish, weight, None, '') for unit, fish, weight in lines],
                                  lambda **more: services.record_input(self.user, species=self.salmon, input_stage='fry', origin='own_hatchery',
                                                                       day=came, lines=lines, medicine_before='none', **more), species=self.salmon)
            day = came - DAY * rng.randint(1, (came - start).days - 1)
            fish = self.books(growth=False).at_end(day).get((unit_id, batch_id), (0,))[0]
            return [(unit, batch, day, fish)] if fish else []
        return []

    def round(self):
        """The dead of a day in several units in one write. The same records are made one by one before it and undone: what each
        leaves and asks is kept beside what the round leaves and asks. Often a batch under a withdrawal is said to have died out before
        others were stocked beside it: it never held them, and the round is asked about that."""
        rng, rows, met = self.rng, [], []
        if rng.random() < .5:
            met = yield from self._joined()
        there = [(next(unit for unit in self.units if unit.pk == key[0]), key[1], fish) for key, fish in self.stocked if key[0] not in self.out]
        for unit, batch_id, have in rng.sample(there, min(len(there), rng.randint(2, 7))):
            some = have if rng.random() < .25 else rng.randint(1, max(1, have // 12))
            rows.append((unit, Batch.all_objects.get(pk=batch_id), some, rng.choice(['disease', 'oxygen', 'other'])))
        if not rows:
            return
        day = min(self.back(unit) for unit, *_rest in rows)
        if met:
            (unit, batch, day, some), = met
            rows = [(unit, batch, some, 'disease'), *(row for row in rows if (row[0].pk, row[1].pk) != (unit.pk, batch.pk))]
        rows = [services.DeadRow(*row, notes='x' if row[3] == 'other' else '') for row in rows]
        left = self._left_by(StockMovement, 'unit', 'batch', 'operation', of=lambda line: (
            line.unit.code, line.batch.code, line.count_delta, line.avg_weight_g, line.measured_weight_kg, line.reason, line.operation.notes,
            line.operation.kind))

        def one_by_one():
            asked, refused = {}, {}
            for index, row in enumerate(rows):
                for ack in (None, 'asked'):
                    try:
                        with transaction.atomic():
                            services.record_mortality(self.user, unit=row.unit, batch=row.batch, day=day, count=row.count, cause=row.cause,
                                                      notes=row.notes, withdrawal_ack=ack and asked[index][0])
                        break
                    except withdrawal.WithdrawalChanged as error:
                        asked[index] = error.change.fingerprint, error.change.messages()
                    except ValidationError as error:
                        refused[index] = error.messages
                        break
            return left({index: messages for index, (_ack, messages) in asked.items()}, refused)

        def together():
            """The round, its questions ticked as they come."""
            acks, changes, given = {}, {}, rows
            while True:
                self.locks.clear()
                try:
                    done = services.record_mortality_round(self.user, day=day, rows=given)
                    break
                except services.RowsRefused as error:
                    found = {index: each.change for index, each in error.rows.items() if isinstance(each, withdrawal.WithdrawalChanged)}
                    refused = {index: each.messages for index, each in error.rows.items() if index not in found}
                    if refused or all(acks.get(index) == change.fingerprint for index, change in found.items()):
                        step.together = {'refused': refused}
                        raise
                    changes.update(found)
                    acks.update({index: change.fingerprint for index, change in found.items()})
                    given = [replace(row, withdrawal_ack=acks.get(index)) for index, row in enumerate(rows)]
            self.tally['round asked'] += bool(changes)
            step.changed += self._as_one(changes)
            step.together = left({index: change.messages() for index, change in changes.items()}, {})
            return done[0]
        step = Step(f'round {day:%d.%m.%Y} {[(row.unit.code, row.batch.code, row.count) for row in rows]}', 'maybe', stock=True, day=day,
                    units=tuple({row.unit.pk: row.unit for row in rows}.values()))
        with transaction.atomic():
            step.alone = one_by_one()
            transaction.set_rollback(True)
        self.go(step, together)
        yield self._beside(step, rows)

    def _left_by(self, model, *related, of):
        """What tells what a round leaves from what the same records leave: a function of what was asked and refused, called after either.
        `of`: what a row of `model`, the records, says; nothing in it tells one try from another."""
        entries = {each: set(each.objects.values_list('pk', flat=True)) for each in (WithdrawalAcknowledgement, AuditLog, model)}

        def left(asked, refused):
            new = {each: each.objects.exclude(pk__in=entries[each]) for each in entries}
            return {
                'asked': asked, 'refused': refused, 'records': sorted(map(of, new[model].select_related(*related)), key=str),
                'fish': {self._name(key): found[:2] for key, found in sorted(self.books(growth=False).at_end(date.max - DAY).items(), key=str)},
                'acknowledged': sorted((str(each.batch_id), each.warning, str(each.until), each.record_label) for each in
                                       new[WithdrawalAcknowledgement]),
                'log': sorted((each.action, each.severity, str(each.entity_type), each.entity_label, str(sorted(
                    (name, str(value)) for name, value in each.changes.items()))) for each in new[AuditLog]),
                'units': dict(Tank.objects.values_list('code', 'status'))}
        return left

    @staticmethod
    def _as_one(changes):
        """[the one Change] of what the rows of a round were asked ({the row: its Change}); [] of nothing."""
        asked = [changes[index] for index in sorted(changes)]
        return [withdrawal.Change(*([each for change in asked for each in getattr(change, name)]
                                    for name in ('harvested', 'released', 'combined', 'held_again')))] if asked else []

    @staticmethod
    def _beside(step, rows):
        """A round that was refused: nothing of it stands, so only what each row is refused for is left to compare."""
        if step.alone['refused'] and step.together:
            step.alone = {'refused': step.alone['refused']}
        elif step.done is None and step.together is None:         # refused whole: each row is refused
            step.alone, step.together = {'refused': len(rows)}, {'refused': len(step.alone['refused'])}
        return step

    def _some_harvested(self, unit, batch, day):
        """Some of a batch's fish in a unit sent to slaughter, not all of them."""
        rng, have = self.rng, self.books(growth=False).at_end(day).get((unit.pk, batch.pk), (0,))[0]
        if have > 1:
            some = rng.randint(1, have - 1)
            yield self._operation(
                f'harvest {unit.code} {batch.code} {some}', 'harvest', day, [(unit, batch, 'harvest', -some, None, None, '')],
                lambda **more: services.record_harvest(self.user, count=some, measured_weight_kg=D(rng.randint(100, 9000)) / 10,
                                                       facility=self.facility, unit=unit, batch=batch, day=day, **more),
                lambda: check.assess(KIND_OF_OPERATION['harvest'], unit, day, batch, with_earliest=False, operation='harvest').fingerprint)

    def transfer(self, unit, batch, day, legs, handling, replaces=None):
        lines = [line for pair, (target, fish) in enumerate(legs, 1) for line in (
            (unit, batch, 'transfer_out', -fish, None, pair, ''), (target, batch, 'transfer_in', fish, None, pair, ''))]
        return self._operation(
            f'transfer {unit.code} {batch.code} {[(target.code, fish) for target, fish in legs]}', 'transfer', day, lines,
            lambda **more: services.record_transfer(self.user, source=unit, batch=batch, day=day, legs=legs, reason='density',
                                                    course=self._goes_on(legs), **more),
            handling, replaces)

    @staticmethod
    def _goes_on(legs):
        """What is said of a course the move crosses: it goes on, or stops, told by the fish moved (no draw of its own, so that a
        seed plays as it did)."""
        return Answer(legs[0][1] % 2 == 0, 'The next shift')

    def tour(self):
        """Fish of a batch sent on from unit to unit, all or some, within a day or over several: among the fish there, back
        to where they came from, into a unit just emptied; now and then entered in another order than they went."""
        rng = self.rng
        key, _have = rng.choice(self.stocked)
        batch = Batch.all_objects.select_related('species').get(pk=key[1])
        path = [next(unit for unit in self.units if unit.pk == key[0])]
        day, every, hops = self.back(path[0]), rng.random() < .5, []
        for _hop in range(rng.choice([2, 2, 3, 4, 6, 8])):
            near = self.near(path[-1])
            if len(path) > 1 and rng.random() < .35 and path[-2].pk not in self.out:
                near = [path[-2]]
            if not near:
                break
            path.append(rng.choice(near))
            hops.append((path[-2], path[-1], day))
            day = min(self.today(path[0]), day + DAY * rng.choice([0, 0, 0, 1, 1, 3]))
        if rng.random() < .25:
            rng.shuffle(hops)
        for source, target, day in hops:
            have = self.books(growth=False).at_end(day).get((source.pk, batch.pk), (0,))[0]
            if have:
                yield self.transfer(source, batch, day, [(target, have if every else rng.randint(1, have))], lambda source=source, day=day: check.assess(
                    KIND_OF_OPERATION['transfer'], source, day, batch, with_earliest=False, operation='transfer').fingerprint)

    def gone_or_back(self):
        """An empty unit deleted, or one restored."""
        rng, held = self.rng, {unit for (unit, _batch), _have in self.stocked}
        if self.out and rng.random() < .6:
            unit = self.out[pk := rng.choice(sorted(self.out, key=str))]
            step = self.go(Step(f'restored {unit.code}', 'maybe'), lambda: softdelete.restore(type(unit).all_objects.get(pk=pk), self.user) or True)
            if step.done is not None:
                del self.out[pk]
            return [step]
        empty = [unit for unit in self.units if unit.pk not in held and unit.pk not in self.out and unit.pk != (self.trial or [None])[0]]
        if not empty:
            return []
        plan = softdelete.plan_delete(unit := rng.choice(empty))
        if plan.blockers:
            self.tally['unit kept'] += 1
            return []
        step = self.go(Step(f'deleted {unit.code}', 'maybe'), lambda: softdelete.execute(plan, self.user) or True)
        if step.done is not None:
            self.out[unit.pk] = unit
        return [step]

    # ---- the feed, the water, the tables ------------------------------------------------------------------------------
    def feedings(self):
        """A run of days fed in one unit, about their ration; now and then in a unit without fish, or medicated."""
        rng = self.rng
        key, _have = rng.choice(self.stocked)
        unit = next(unit for unit in self.units if unit.pk == key[0]) if rng.random() < .95 else rng.choice(self.units)
        last, state = self.back(unit), self.books(growth=False)
        target = 'cleaner_fish' if key[1] in state.rows.cleaner and rng.random() < .9 else 'production'
        medicated, rate = rng.random() < self.MEDICATED, D(rng.randint(2, 60)) / 1000
        for back in reversed(range(rng.randint(1, 5))):
            day = last - DAY * back
            grams = sum((held[1] for where, held in state.at_end(day).items()
                         if where[0] == unit.pk and (where[1] in state.rows.cleaner) == (target == 'cleaner_fish')), D(0))
            for _meal in range(rng.choice([1, 1, 1, 2])):
                kilos = max(D('0.001'), (grams / 1000 * rate * D(rng.randint(60, 140)) / 100).quantize(D('0.001')))
                at = rng.choice([None, None, time(rng.randint(0, 23), rng.choice([0, 30]))])
                yield self.feeding(unit, day, kilos, at, rng.choice([None, None, 1, 2, 4]), target,
                                   self.medicated if medicated else rng.choice(self.feeds))

    def _fed_before_a_harvest(self):
        """Some fish harvested, some days ago or today: [(the unit, a day they were there to be fed on before it)]."""
        rng, books = self.rng, self.books(growth=False)
        for (unit_id, batch_id), _have in rng.sample(self.stocked, len(self.stocked)):
            unit, batch = next(unit for unit in self.units if unit.pk == unit_id), Batch.all_objects.select_related('species').get(pk=batch_id)
            day = self.today(unit) - DAY * rng.randint(0, 6)
            fed = day - DAY * rng.randint(0, 5)
            if unit.pk not in self.out and not batch.species.is_cleaner_fish and (unit_id, batch_id) in books.at_end(fed - DAY):
                yield from self._some_harvested(unit, batch, day)
                return [(unit, fed)]
        return []

    def feeding_round(self):
        """What was fed on a day in several units of a site, in one write, from a page that showed what was recorded of the day when it was opened.
        The same feedings are recorded one by one before it and undone: what each leaves and asks is kept beside what the round leaves and
        asks. Often one is of medicated feed, before a harvest recorded already; often somebody else records or voids a feeding of one of
        its rows while it is filled in, and that row, no other, is asked about it: not the one of the cleaner fish beside them either."""
        rng, met = self.rng, []
        if rng.random() < .4:
            met = yield from self._fed_before_a_harvest()
        cleaner = self.books(growth=False).rows.cleaner
        there = list(dict.fromkeys((key[0], 'cleaner_fish' if key[1] in cleaner else 'production') for key, _fish in self.stocked
                                   if key[0] not in self.out))
        if there:
            at_sea = (met[0][0].pk if met else rng.choice(there)[0]) in self.at_sea
            there = [each for each in there if (each[0] in self.at_sea) == at_sea]
        chosen = rng.sample(there, min(len(there), rng.randint(2, 7)))
        places = {unit.pk: unit for unit in self.units}
        if not chosen:
            return
        day = min(self.back(places[unit_id]) for unit_id, _target in chosen)
        if rng.random() < .5:                                       # both fish of a unit, when one has both
            chosen += [each for each in there if each not in chosen and any(each[0] == unit_id for unit_id, _target in chosen)]
        for unit, day in met:
            chosen = [(unit.pk, 'production'), *(each for each in chosen if each != (unit.pk, 'production'))]
        held, limit = self.books(growth=False).at_end(day), D(str(PlatformSettings.get().feeding_ack_percent))
        rows, several = [], rng.random() < .15                      # with medicated feed in several
        for unit_id, target in chosen:
            grams = sum((found[1] for (unit, batch), found in held.items() if unit == unit_id and (batch in cleaner) == (target != 'production')), D(0))
            rate = D(rng.randint(2, 40)) / 1000 if rng.random() < .6 else limit * rng.randint(50, 150) / 10000        # or about what is asked of
            medicine = bool(met) and not rows or several and rng.random() < .5
            rows.append(feeding_services.FedRow(
                unit=places[unit_id], target=target, feed=self.medicated if medicine else rng.choice(self.feeds), notes=rng.choice(['', 'x']),
                amount_kg=max(D('0.001'), (grams / 1000 * rate).quantize(D('0.001')))))

        def recorded():
            """{(unit, target): the ids of the day's feedings of its fish}."""
            found = {(row.unit.pk, row.target): set() for row in rows}
            for pk, *of in FeedingRecord.objects.filter(date=day).values_list('pk', 'unit_id', 'target'):
                found.get(tuple(of), set()).add(str(pk))
            return found
        shown = recorded()
        if rng.random() < .5:
            both = [row for row in rows if sum(row.unit.pk == other.unit.pk for other in rows) > 1]
            row = rng.choice(both or rows)
            theirs = sorted(shown[row.unit.pk, row.target])
            if theirs and rng.random() < .4:
                yield from self.void(FeedingRecord.objects.get(pk=rng.choice(theirs)))
            else:
                yield self.feeding(row.unit, day, row.amount_kg, None, None, row.target, rng.choice(self.feeds), by=self.mate)
        since = recorded()
        at, meals = rng.choice([None, None, time(rng.randint(0, 23), rng.choice([0, 30]))]), rng.choice([None, 1, 3])
        today = min(self.today(row.unit) for row in rows)
        opened = rng.choice([None, day, day, today])
        rows = [replace(row, answer=unusual.Answer(shown=frozenset(shown[row.unit.pk, row.target]))) for row in rows]
        once = [say() for say in unusual.left_open(day, opened, today)]        # asked once for a round, and of each record made alone
        left = self._left_by(FeedingRecord, 'unit', 'feed', of=lambda meal: (
            meal.unit.code, meal.date, meal.time, meal.target, meal.feed.code, meal.amount_kg, meal.meals, meal.feeder_id, meal.notes,
            meal.high_rate_ack, meal.created_by_id, meal.replaces_id, meal.placed_by, meal.legacy))

        def ticked(row, error, asked):
            """The row with the question it was refused with answered, the question kept in `asked`; None: it is refused."""
            if isinstance(error, withdrawal.WithdrawalChanged):
                kind, said, answered = 'withdrawal', error.change.messages(), replace(row, withdrawal_ack=error.change.fingerprint)
            elif hasattr(error, 'unusual'):
                kind, said, answered = 'somebody else', error.messages, replace(row, answer=replace(row.answer, ack=error.unusual))
            elif hasattr(error, 'error_dict') and 'high_rate_ack' in error.message_dict:
                kind, said, answered = 'high rate', error.messages, replace(row, ack=True)
            else:
                return None
            asked[kind] = [each for each in said if each not in once]
            return answered if answered != row else None

        def questions(asked):
            """{the row: {what it was asked of: the words}}."""
            return {index: kept for index, said in asked.items() if (kept := {kind: words for kind, words in said.items() if words})}

        def one_by_one():
            asked, refused = defaultdict(dict), {}
            for index, row in enumerate(rows):
                while row is not None:
                    try:
                        with transaction.atomic():
                            feeding_services.record_feeding(
                                self.user, unit=row.unit, day=day, feed=row.feed, amount_kg=row.amount_kg, time=at, meals=meals, notes=row.notes,
                                ack=row.ack, target=row.target, withdrawal_ack=row.withdrawal_ack, answer=replace(row.answer, opened=opened))
                        break
                    except ValidationError as error:
                        row = ticked(row, error, asked[index])
                        if row is None:
                            refused[index] = error.messages
            return {**left(questions(asked), refused), 'left open': opened == day < today,
                    'of somebody else': [index for index, row in enumerate(rows) if shown[row.unit.pk, row.target] != since[row.unit.pk, row.target]]}

        def together():
            """The round, its questions ticked as they come."""
            given, asked, changes, ack = list(rows), defaultdict(dict), {}, ''
            while True:
                self.locks.clear()
                try:
                    done = feeding_services.record_feeding_round(self.user, day=day, rows=given, time=at, meals=meals, opened=opened, ack=ack)
                    break
                except services.RowsRefused as error:
                    answers = {index: ticked(given[index], each, asked[index]) for index, each in error.rows.items()}
                    changes.update({index: each.change for index, each in error.rows.items() if isinstance(each, withdrawal.WithdrawalChanged)})
                    if not any(answers.values()):
                        step.together = {'refused': {index: each.messages for index, each in error.rows.items()}}
                        raise
                    given = [answers.get(index) or row for index, row in enumerate(given)]
                except ValidationError as error:
                    if getattr(error, 'unusual', ack) == ack:
                        raise
                    ack = error.unusual
            self.tally['feedings asked of a withdrawal'] += bool(changes)
            self.tally['feedings left open'] += bool(ack)
            self.tally['feedings asked of a high rate'] += any('high rate' in said for said in asked.values())
            self.tally['feedings asked of somebody else'] += any('somebody else' in said for said in asked.values())
            step.changed += self._as_one(changes)
            step.together = {**left(questions(asked), {}), 'left open': bool(ack),
                             'of somebody else': sorted(index for index, said in asked.items() if 'somebody else' in said)}
            step.records = tuple(done)
            return done[0]
        step = Step(f'feedings {day:%d.%m.%Y} {at} {[(row.unit.code, row.target, row.feed.code, str(row.amount_kg)) for row in rows]}', 'maybe',
                    day=day, units=tuple({row.unit.pk: row.unit for row in rows}.values()))
        with transaction.atomic():
            step.alone = one_by_one()
            transaction.set_rollback(True)
        self.go(step, together)
        yield self._beside(step, rows)

    def feeding(self, unit, day, kilos, at, meals, target, feed, replaces=None, by=None):
        refusal = None
        if at is not None and datetime.combine(day, at, tzinfo=self.zone[unit.pk]) > self.now:
            refusal = 'a time to come'
        elif (self.today(unit) - day).days > WINDOW:
            refusal = 'too old'
        else:
            books = self.books(growth=False)
            if not any(where == unit.pk and (batch in books.rows.cleaner) == (target == 'cleaner_fish')
                       for state in (books.at_end(day - DAY), books.at_end(day)) for where, batch in state):
                refusal = 'no fish of its target'
        if unit.pk in self.out:
            refusal = 'maybe'
        step = Step(f'feeding {unit.code} {day:%d.%m.%Y} {at} {kilos} kg {target} {feed.code}', refusal, day=day,
                    units=(unit,) if type(feed).objects.get(pk=feed.pk).feed_type == 'medicated' else ())
        return self.go(step, lambda **more: feeding_services.record_feeding(
            by or self.user, unit=unit, day=day, feed=feed, amount_kg=kilos, time=at, meals=meals, target=target,
            **({'replaces': replaces} if replaces is not None else {}), **more))

    def water(self):
        """Samples at a unit or a loop: some now, some entered long after."""
        rng = self.rng
        where = rng.choice([each for each in [*self.units, *self.loops, *self.loops] if each.pk not in self.dry and each.pk not in self.out] or self.loops)
        for _sample in range(rng.choice([1, 1, 2, 5])):
            at = self.now - timedelta(hours=rng.choice([rng.uniform(0, 30), rng.uniform(0, 24 * 30)]))
            season = 8 + 6 * (abs((at.timetuple().tm_yday + 160) % 365 - 182) / 91 - 1)       # coldest in winter
            degrees = (D(season) + D(rng.randint(-35, 35)) / 10).quantize(D('0.1'))
            yield self._sample(where, at, degrees)

    def _sample(self, where, at, degrees, another=False, said=''):
        """A temperature of a unit or a loop: of a unit at one of its points, or, `another`, at one it had not until now."""
        units = tuple(unit for unit in self.units if where.pk in (unit.pk, unit.system_id)) or tuple(self.halls[:1])   # all have left the loop
        point = self._new_point(where) if another else self.rng.choice(list(self._points(where))) if where in self.units else point_of(where)
        return self.go(Step(f'water {where.code} {point.name} {at:%d.%m.%Y %H:%M} {degrees}{said}', day=at.date(), units=units),
                       lambda **more: water_services.record(self.user, point=point, measured_at=at, source='manual',
                                                            values={'temperature_c': degrees}, **more))

    def _points(self, unit):
        """The points of a unit its water is measured at now: the middle one, and those put there since."""
        if not SamplingPoint.all_objects.filter(unit=unit).exists():
            point_of(unit)
        return SamplingPoint.objects.filter(unit=unit, is_active=True, kind__in=['middle', 'depth']).order_by('name')

    def _new_point(self, unit):
        """A point a unit had not before: one more, deeper, or a middle one in the place of the one it had."""
        old, number = self._points(unit).filter(kind='middle').first(), SamplingPoint.all_objects.filter(unit=unit).count() + 1
        self.tally['point new'] += 1
        if self.rng.random() < .5:
            return SamplingPoint.objects.create(unit=unit, kind='depth', name=f'Depth {number}', depth_m=D(number) / 10)

        def retire():
            old.is_active = False
            old.save()
            return old
        withdrawal.guarded_units(self.user, {unit.pk}, None, retire)          # it asks nothing: the days it stood for keep its water
        return SamplingPoint.objects.create(unit=unit, kind='middle', name=f'Middle {number}')

    def assignment(self):
        """A feeding table or a temperature profile given to a unit, a batch or a batch in a unit; one ended, deleted, restored."""
        rng, chance = self.rng, self.rng.random()
        rows = [*ProtocolAssignment.objects.order_by('created_at', 'pk'), *TemperatureProfileAssignment.objects.order_by('created_at', 'pk')]
        if chance < .15 and rows:
            row = rng.choice(rows)
            return [self.go(Step(f'unassigned {row.valid_from:%d.%m.%Y}'), lambda: self._delete(row))]
        if chance < .3 and self.ended:
            row = self.ended.pop(rng.randrange(len(self.ended)))
            return [self.go(Step(f'restored {row.valid_from:%d.%m.%Y}', 'maybe'), lambda: softdelete.restore(row, self.user))]
        key, _have = rng.choice(self.stocked)
        unit, batch = next(unit for unit in self.units if unit.pk == key[0]), Batch.all_objects.select_related('species').get(pk=key[1])
        subject = self.wrasse if batch.species == self.lump else self.profile if rng.random() < .3 else rng.choice(self.protocols)
        units, whose = rng.choice([([unit], None), ([unit], batch), (None, batch)])
        first = self.today(unit) - DAY * rng.randint(0, 45)
        last = None if rng.random() < .6 else first + DAY * rng.randint(5, 200)
        made, errors = assignments.rows(subject, units, whose, first, last)
        self.tally['assigned refused'] += bool(errors)
        return [self.go(Step(f'assigned {subject} {unit.code} {whose} {first:%d.%m.%Y}', 'maybe'),
                        lambda: assignments.save(self.user, made))] if made and not errors else []

    def _delete(self, row):
        softdelete.execute(softdelete.plan_delete(row), self.user)
        self.ended.append(row)

    # ---- the health ---------------------------------------------------------------------------------------------------
    def treatment(self):
        rng = self.rng
        key, _have = rng.choice(self.stocked)
        unit = next(unit for unit in self.units if unit.pk == key[0]) if rng.random() < .8 else rng.choice(self.units)
        if unit.pk in self.out:
            return []
        chosen = [unit, *rng.sample(near := self.near(unit), min(len(near), rng.choice([0, 0, 1])))]
        medicine, start = rng.choice(self.medicines), min(self.back(each) for each in chosen)
        if rng.random() < .3 and (left := self.left()):          # on the very day a batch left, the fish that went among those treated
            chosen, start = rng.choice(left)
        end = start + DAY * rng.choice([0, 0, rng.randint(1, 8)])
        if end > min(self.today(each) for each in chosen):
            end = max(start, min(self.today(each) for each in chosen))
        return [self._course(chosen, medicine, start, end)]

    def _course(self, chosen, medicine, start, end):
        """A treatment of these units, told to the rules first."""
        method, refusal = medicine.administration, self.refusal(course=([each.pk for each in chosen], start))
        if any((self.today(each) - start).days > WINDOW for each in chosen):
            refusal = 'too old'
        step = Step(f'treatment {[each.code for each in chosen]} {medicine.name} {method} {start:%d.%m.%Y}-{end:%d.%m.%Y}',
                    refusal, day=start, units=tuple(chosen))
        said, asked = self._prescribed(method)
        return self.go(step, lambda **more: health_services.record_treatment(
            self.user, units=chosen, method=method, reason='sea_lice', medicine=medicine, start_date=start, end_date=end, **said, **more),
            lambda: health_services.handling(chosen, start, method, medicine, 'sea_lice', last_day=end, **asked).fingerprint)

    def first_cold(self):
        """A course in degree-days in a unit nobody has measured since; days later some of its fish are harvested and some or all go to
        another unit; then the first sample there, cold: fish that left before it counted their days there as warm as was assumed. Often
        the unit was measured before the course, and the cold one is taken at another point than that."""
        rng, books, short = self.rng, self.books(growth=False), next(each for each in self.medicines if each.name == 'Few degrees')
        for (unit_id, batch_id), _have in rng.sample(self.stocked, len(self.stocked)):
            unit = next(unit for unit in self.units if unit.pk == unit_id)
            today = self.today(unit)
            start = today - DAY * rng.randint(14, WINDOW - 6)
            sampled = WaterMeasurement.objects.filter(Q(point__unit=unit) | Q(point__system=unit.system_id, point__unit=None), is_deleted=False,
                                                      temperature_c__isnull=False, measured_at__gte=midnight(start, self.zone[unit.pk]))
            if unit.pk in self.out or (unit_id, batch_id) not in books.at_end(start - DAY) or sampled.exists():
                continue
            batch = Batch.all_objects.select_related('species').get(pk=batch_id)
            if another := rng.random() < .6:
                yield self._sample(unit, datetime.combine(start - DAY * rng.randint(1, 4), time(8, 15), tzinfo=self.zone[unit.pk]), D(rng.randint(40, 140)) / 10)
            yield self._course([unit], short, start, start)
            day = start + DAY * rng.randint(8, 12)
            if not batch.species.is_cleaner_fish:
                yield from self._some_harvested(unit, batch, day)
            day = min(today - DAY, day + DAY * rng.randint(0, 3))
            have = self.books(growth=False).at_end(day).get((unit_id, batch_id), (0,))[0]
            if have and self.near(unit):
                target = rng.choice(self.near(unit))
                yield self.transfer(unit, batch, day, [(target, have if rng.random() < .75 else rng.randint(1, have))], lambda: check.assess(
                    KIND_OF_OPERATION['transfer'], unit, day, batch, with_earliest=False, operation='transfer').fingerprint)
            at, degrees = datetime.combine(day + DAY * rng.randint(1, (today - day).days), time(0, 5), tzinfo=self.zone[unit.pk]), D(rng.randint(2, 25)) / 10
            yield self._sample(unit, at, degrees, another=another, said=', the first')
            return

    def other_loop(self):
        """A unit put into another loop or taken out of its own: now, on a moment gone by, or because it was entered wrongly. Often its
        fish had a course in degree-days some days before the move, and some of them left it, before or after; then the loop it left, the
        one it came into or both are measured, cold, for the first time since. Or the loop it left is measured once the fish are gone, which
        says nothing of the unit any more, and the unit itself after that, cold."""
        rng, short = self.rng, next(each for each in self.medicines if each.name == 'Few degrees')
        here = [unit for unit in self.halls if unit.pk not in self.out]
        if not here:
            return
        for (unit_id, batch_id), _have in rng.sample(self.stocked, len(self.stocked)):
            unit, batch = next(unit for unit in self.units if unit.pk == unit_id), Batch.all_objects.select_related('species').get(pk=batch_id)
            if unit not in here or batch.species.is_cleaner_fish:
                continue
            today = self.today(unit)
            start = today - DAY * rng.randint(14, WINDOW - 6)
            since, own = UnitSystemPeriod.objects.get(unit=unit, valid_to=None).valid_from, WaterMeasurement.objects.filter(
                point__unit=unit, temperature_c__isnull=False, measured_at__gte=midnight(start, self.zone[unit_id]))
            moved = datetime.combine(start + DAY * rng.randint(1, 11), time(rng.randint(0, 23), 30), tzinfo=self.zone[unit_id])
            if own.exists() or (since is not None and since >= moved) or (unit_id, batch_id) not in self.books(growth=False).at_end(start - DAY):
                continue
            was = next((loop for loop in self.loops if loop.pk == unit.system_id), None)
            to = rng.choice([loop for loop in [None, *self.loops] if loop is not was])
            if was is not None and rng.random() < .5:
                yield self._sample(was, datetime.combine(start - DAY * rng.randint(1, 4), time(8, 15), tzinfo=self.zone[unit_id]), D(rng.randint(40, 140)) / 10)
            yield self._course([unit], short, start, start)
            first = rng.random() < .6
            if first:
                yield self._into(unit, to, at=moved)
            day = start + DAY * rng.randint(8, 11)
            yield from self._some_harvested(unit, batch, day)
            have = self.books(growth=False).at_end(day).get((unit_id, batch_id), (0,))[0]
            if have and self.near(unit) and rng.random() < .6:
                yield self.transfer(unit, batch, day, [(rng.choice(self.near(unit)), have)], lambda: check.assess(
                    KIND_OF_OPERATION['transfer'], unit, day, batch, with_earliest=False, operation='transfer').fingerprint)
            if not first:
                yield self._into(unit, to, at=moved)
            if was is not None and first and rng.random() < .6:
                since_gone = (today - day).days - 2                            # the days between the fish's leaving and yesterday
                between = rng.randint(1, max(1, since_gone))
                for where, later, degrees in ((was, between, rng.randint(40, 140)), (unit, rng.randint(between + 1, since_gone + 1), rng.randint(2, 25))):
                    yield self._sample(where, datetime.combine(day + DAY * later, time(0, 5), tzinfo=self.zone[unit_id]), D(degrees) / 10)
                return
            for loop in rng.sample(both := [loop for loop in (was, to) if loop is not None], rng.randint(1, len(both))):
                at = datetime.combine(start + DAY * rng.randint(1, (today - start).days - 1), time(0, 5), tzinfo=self.zone[unit_id])
                yield self._sample(loop, at, D(rng.randint(2, 25)) / 10, said=', the first')
            return
        unit = rng.choice(here)
        at = rng.choice([None, self.now - timedelta(minutes=rng.randint(60, 60 * 24 * 40)), 'wrong'])
        yield self._into(unit, rng.choice([loop for loop in [None, *self.loops] if (loop.pk if loop is not None else None) != unit.system_id]),
                         at=at if at != 'wrong' else None, wrong=at == 'wrong')

    def moved_twice(self):
        """A unit put into another loop twice while fish come and go: those of a course in degree-days come to it between its moves, before
        or after them, or leave it and come back; then the loop it is in is measured, cold, for the first time since. Only a move with
        the fish in the unit ends the days they were not measured in (farm/water/degree_days.py)."""
        rng, short = self.rng, next(each for each in self.medicines if each.name == 'Few degrees')
        here = [unit for unit in self.halls if unit.pk not in self.out]
        for (unit_id, batch_id), _have in rng.sample(self.stocked, len(self.stocked)):
            unit, batch = next(unit for unit in self.units if unit.pk == unit_id), Batch.all_objects.select_related('species').get(pk=batch_id)
            if unit not in here or len(here) < 2 or batch.species.is_cleaner_fish:
                continue
            tank = unit if rng.random() < .35 else rng.choice([each for each in here if each is not unit])
            today, zone = self.today(unit), self.zone[unit_id]
            # from after the last time anything of their water was measured, or the tank was moved
            since = [UnitSystemPeriod.objects.get(unit=tank, valid_to=None).valid_from, *WaterMeasurement.objects.filter(
                Q(point__unit__in=[unit, tank]) | Q(point__system__in=[each.system_id for each in (unit, tank) if each.system_id]),
                temperature_c__isnull=False).order_by('-measured_at').values_list('measured_at', flat=True)[:1]]
            first = max([today - DAY * (WINDOW - 4), *(each.astimezone(zone).date() + DAY for each in since if each is not None)])
            if (today - first).days < 12:
                continue
            start = today - DAY * rng.randint(12, (today - first).days)
            if (unit_id, batch_id) not in self.books(growth=False).at_end(start - DAY):
                continue
            yield self._course([unit], short, start, start)
            days = sorted(rng.sample(range(1, (today - start).days - 1), rng.randint(3, 5)))
            moves, where = set(rng.sample(range(len(days)), 2)), unit
            for index, day in enumerate(start + DAY * each for each in days):
                if index in moves:
                    within = Tank.objects.values_list('system_id', flat=True).get(pk=tank.pk)
                    last = [loop for loop in self.loops if loop.pk != within]
                    yield self._into(tank, rng.choice(last if index == max(moves) else [*last, *([None] if within is not None else [])]),
                                     at=datetime.combine(day, time(rng.randint(0, 23), 30), tzinfo=zone))
                    continue
                have = self.books(growth=False).at_end(day).get((where.pk, batch_id), (0,))[0]
                to = tank if where is not tank else rng.choice(self.near(tank))
                if have:
                    gone = self.transfer(where, batch, day, [(to, have)], lambda where=where, day=day: check.assess(
                        KIND_OF_OPERATION['transfer'], where, day, batch, with_earliest=False, operation='transfer').fingerprint)
                    yield gone
                    where = to if gone.done is not None else where
            loop = next((loop for loop in self.loops if loop.pk == tank.system_id), None)
            if loop is not None:
                at = datetime.combine(start + DAY * rng.randint(days[-1] + 1, (today - start).days - 1), time(0, 5), tzinfo=zone)
                yield self._sample(loop, at, D(rng.randint(2, 25)) / 10, said=', the first')
            return

    def _into(self, unit, system, at=None, wrong=False):
        """The unit put into a system (None: out of its own) as its form does it: now, `at` a moment gone by, or for having been entered
        `wrong`."""
        within = system.pk if system is not None else None
        since = UnitSystemPeriod.objects.get(unit=unit, valid_to=None).valid_from

        def save():
            row = Tank.all_objects.get(pk=unit.pk)
            row.system_id, row.loop_move = within, loops.Move(within, at, wrong) if at is not None or wrong else None
            row.save()
            return row
        when = 'wrongly entered' if wrong else 'now' if at is None else f'{at.astimezone(self.zone[unit.pk]):%d.%m.%Y %H:%M}'
        step = self.go(Step(f'loop {unit.code} into {system.code if system is not None else "none"} {when}',
                            'before it came where it is' if at is not None and since is not None and at <= since else None, units=(unit,)),
                       lambda withdrawal_ack=None: withdrawal.guarded_units(self.user, {unit.pk}, None, save, withdrawal_ack))
        unit.system_id = Tank.all_objects.values_list('system_id', flat=True).get(pk=unit.pk)
        self.tally[f'loop {"wrong" if wrong else "now" if at is None else "gone by"}'] += step.done is not None
        return step

    def left(self):
        """[([unit], day)]: the days of the correction window the last fish of a batch left a unit on."""
        books, found = self.books(growth=False), []
        for unit in self.units:
            for day in (self.today(unit) - DAY * back for back in range(WINDOW)):
                there, still = ({batch for where, batch in books.at_end(each) if where == unit.pk} for each in (day - DAY, day))
                found += [([unit], day)] if there - still and unit.pk not in self.out else []
        return found

    def corrected(self):
        """A treatment entered again in its place: the same one with another medicine, other units or other days, in one write."""
        rng, begins = self.rng, min(self.today(unit) for unit in self.units) - DAY * (WINDOW - 4)
        courses = [each for each in Treatment.objects.filter(before_batch=None, start_date__gte=begins).select_related('medicine')
                   .order_by('created_at', 'pk') if not health_read.entered_again([each.pk]).exists()]
        if not courses:
            return []
        course = rng.choice(courses)
        chosen = [unit for unit in self._units(course) if unit.pk not in self.out]
        if not chosen or rng.random() < .3:
            there = rng.choice(self.stocked)[0][0]
            chosen = [unit for unit in self.units if unit.pk == there and unit.pk not in self.out]
        if not chosen:
            return []
        today = min(self.today(each) for each in chosen)
        medicine = course.medicine if rng.random() < .5 else rng.choice(self.medicines)
        start = min(today, course.start_date + DAY * rng.choice([0, 0, 0, -2, -1, 1, 2, 4]))
        end, method = min(today, max(start, course.end_date + DAY * rng.choice([0, 0, -2, 1, 5]))), medicine.administration
        refusal = self.refusal(course=([each.pk for each in chosen], start), without=[course.pk])
        if any((self.today(each) - start).days > WINDOW for each in chosen):
            refusal = 'too old'
        floors = {(floor.batch_id, floor.not_before) for floor in WithdrawalFloor.objects.filter(treatment=course, lifted_at__isnull=True)
                  if floor.not_before is None or floor.not_before > today}
        step = Step(f'corrected {[each.code for each in chosen]} {medicine.name} {method} {start:%d.%m.%Y}-{end:%d.%m.%Y}', refusal,
                    day=start, units=tuple({unit.pk: unit for unit in [*chosen, *self._units(course)]}.values()), floors=floors)
        said, asked = self._prescribed(method)
        return [self.go(step, lambda **more: health_services.record_treatment(
            self.user, units=chosen, method=method, reason='sea_lice', medicine=medicine, start_date=start, end_date=end, replaces=course,
            void_reason='x', **said, **more), lambda: health_services.handling(chosen, start, method, medicine, 'sea_lice', last_day=end,
                                                                               without=course.pk, **asked).fingerprint)]

    def floor(self):
        """A day a withdrawal does not end before, or one lifted."""
        rng = self.rng
        floors = list(WithdrawalFloor.objects.filter(lifted_at__isnull=True).order_by('pk'))
        if floors and rng.random() < .5:
            floor = rng.choice(floors)
            step = Step('lifted', units=self._units(floor.treatment))
            return [self.go(step, lambda **more: health_services.lift_floor(self.user, floor, 'x', **more))]
        holds = self.holds(self.books(growth=False))
        held = sorted({(lot.cause.source, str(lot.cause.batch), lot.cause.batch) for lot in holds.lots
                       if lot.cause.source.startswith('treatment') and lot.left is None and lot.cause.holds(holds.today)})
        if not held:
            return []
        source, _name, batch = rng.choice(held)
        until = rng.choice([None, holds.today + DAY * rng.randint(1, 90)])
        with gate.opened('test: a floor'):
            WithdrawalFloor.objects.create(treatment_id=source.split(':')[1], batch_id=batch, not_before=until,
                                           origin='landing', reason='x')
        self.tally['floor done'] += 1
        return []

    def reference(self):
        """A course that ended on another day, or went on longer."""
        rng = self.rng
        courses = [each for each in Treatment.objects.filter(before_batch=None).prefetch_related('units').order_by('created_at', 'pk')
                   if (self.today(self.units[0]) - each.end_date).days < WINDOW - 2]
        if not courses:
            return []
        course = rng.choice(courses)
        end = course.start_date + DAY * rng.randint(0, 12)
        if end > min(self.today(unit) for unit in course.units.all()) or end == course.end_date:
            return []
        return [self.go(Step(f'last day {end:%d.%m.%Y}', 'maybe', day=end, units=self._units(course)),
                        lambda **more: health_services.change_last_day(self.user, course, end, **more))]

    def rule(self):
        """A rule the withdrawals are worked out from, changed: a medicine's rows, how long an end not known holds, a feed that is
        medicated, the temperature a species is assumed to have swum in."""
        rng, user, what = self.rng, self.user, self.rng.choice(['rows', 'rows', 'ceiling', 'ceiling', 'feed', 'species'])
        if what == 'rows':
            medicine = rng.choice(self.medicines)
            rows = [{'species': species, 'days': days, 'degree_days': degrees, 'safety_margin_pct': D(rng.choice(['0', '20.0'])),
                     'basis': rng.choice(['vet', 'label']), 'note': ''}
                    for species in rng.choice([(), (None,), (None,), (self.salmon,), (None, self.lump), (self.salmon, self.lump)])
                    for days, degrees in [rng.choice([(rng.randint(1, 90), None), (None, D(rng.randint(20, 400))), (rng.randint(1, 40), D(rng.randint(20, 300)))])]]

            rows = [{**row, **self._text(row['basis'])} for row in rows]

            def call(**more):
                MedicineWithdrawalList.save(user, medicine, rows, 'Medicine', seen=more.get('withdrawal_ack'))
                return medicine
            return [self.go(Step(f'rows of {medicine.name} {[(str(row["species"]), row["days"], row["degree_days"]) for row in rows]}', 'maybe'), call)]
        if what == 'ceiling':
            days, degrees = rng.choice([1, 20, 60, 180, 180, 300]), rng.choice([0, 0, 100, 500, 500, 900])
            factor, least = self.vets.choice([D('1.5'), D('1.5'), D(2), D(4)]), self.vets.choice([25, 25, 200])

            def write():
                row = PlatformSettings.get()
                row.unknown_withdrawal_days, row.minimum_withdrawal_degree_days = days, degrees
                row.off_text_withdrawal_factor, row.off_text_withdrawal_degree_days = factor, least
                row.save()
                return row
            return [self.go(Step(f'ceiling {days} days {degrees} degree-days', 'maybe'),
                            lambda withdrawal_ack=None: withdrawal.guarded_ceiling(user, write, withdrawal_ack))]
        if what == 'feed':
            record, resource, field = rng.choice([self.feeds[0], self.medicated]), FeedResource, 'feed_type'
            value = 'grower' if type(record).objects.get(pk=record.pk).feed_type == 'medicated' else 'medicated'
        else:
            record, resource, field = rng.choice([self.salmon, self.lump]), SpeciesResource, 'withdrawal_temperature_c'
            value = rng.choice([None, D('2.0'), D('5.0'), D('9.0')])

        def save():
            row = type(record).objects.get(pk=record.pk)
            setattr(row, field, value)
            row.save()
            return row
        unit_ids, first = resource.reached(None, record)
        return [self.go(Step(f'{field} of {record} {value}', 'maybe'),
                        lambda withdrawal_ack=None: withdrawal.guarded_units(user, unit_ids, first, save, withdrawal_ack))]

    def _units(self, treatment):
        given = set(treatment.units.values_list('pk', flat=True))
        return tuple(unit for unit in self.units if unit.pk in given)

    # ---- taken back, and entered again ------------------------------------------------------------------------------------
    def void(self, record=None):
        """A record voided: this one, or any of the correction window."""
        rng, user = self.rng, self.user
        begins = min(self.today(unit) for unit in self.units) - DAY * WINDOW
        records = [*StockOperation.objects.filter(date__gte=begins).order_by('created_at', 'pk'),
                   *rng.sample(found := list(FeedingRecord.objects.filter(date__gte=begins).order_by('created_at', 'pk')), min(4, len(found))),
                   *Treatment.objects.filter(before_batch=None, start_date__gte=begins).order_by('created_at', 'pk'),
                   *rng.sample(found := list(WaterMeasurement.objects.filter(measured_at__gte=self.now - DAY * (WINDOW - 1))
                                             .order_by('created_at', 'pk')), min(2, len(found)))]
        if not records:
            return []
        record = record or rng.choice(records)
        what = type(record).__name__
        writes = {'StockOperation': services.void, 'FeedingRecord': feeding_services.void_feeding,
                  'Treatment': health_services.void_treatment, 'WaterMeasurement': water_services.void}
        step = Step(f'void {what}', self.refusal(without=[record.pk]) if what != 'WaterMeasurement' else None)
        if what == 'Treatment':
            step.units = self._units(record)
        elif what == 'FeedingRecord' and Feed.objects.get(pk=record.feed_id).feed_type == 'medicated':
            step.units = (next(unit for unit in self.units if unit.pk == record.unit_id),)
        elif what == 'WaterMeasurement':
            owner = record.point.unit_id or record.point.system_id
            step.units = tuple(unit for unit in self.units if owner in (unit.pk, unit.system_id)) or tuple(self.halls[:1])
        if isinstance(record, StockOperation):
            lines = list(record.movements.select_related('batch__species').order_by('pk'))
            step.stock, step.day, step.order = True, record.date, (record.place or lines[0].pk, lines[0].pk)
            step.into = tuple(sorted({line.unit_id for line in lines
                                      if line.count_delta < 0 and not line.batch.species.is_cleaner_fish}, key=str))
            step.said = f'void {record.kind} {record.date:%d.%m.%Y}'
            there = {line.unit_id for line in lines}
            step.units, step.record = tuple(unit for unit in self.units if unit.pk in there), record.pk
        self.go(step, lambda **more: writes[what](user, record, 'x', **more))
        if step.done is not None and what in ('StockOperation', 'FeedingRecord') and getattr(record, 'kind', '') != 'input':
            self.gone.append(record.pk)
        return [step]

    def again(self):
        """A voided operation or feeding entered again in its place, with other figures."""
        if not self.gone:
            return []
        rng, pk = self.rng, self.gone.pop(self.rng.randrange(len(self.gone)))
        meal = FeedingRecord.all_objects.select_related('unit', 'feed').filter(pk=pk).first()
        if meal is not None:
            unit = next(unit for unit in self.units if unit.pk == meal.unit_id)
            return [self.feeding(unit, meal.date, max(D('0.001'), (meal.amount_kg * rng.randint(3, 20) / 10).quantize(D('0.001'))),
                                 meal.time, meal.meals, meal.target, meal.feed, replaces=meal)]
        return [self.operation(replaces=StockOperation.all_objects.get(pk=pk))]
