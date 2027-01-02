from contextlib import ContextDecorator
from decimal import Decimal
from unittest import mock
"""Shared test helpers for the farm tabs."""
from django.contrib.auth.models import Group, Permission

# For a test that holds a page's queries at a few units to those at many: where fish are now is asked as about many both times.
# From `farm.stock.read.MANY` units on one sum answers every question of a page, so the larger farm costs a query or two less.
one_sum_of_the_fish = mock.patch('farm.stock.read.MANY', 2)


def site_data(**overrides):
    data = {
        'name': 'Main Production Site', 'code': 'mps-001', 'type': 'land_based', 'status': 'active',
        'lokalitetsnummer': '', 'organisation_number': '', 'production_form': '', 'reports_from': '',
        'description': '', 'area_m2': '', 'water_capacity_m3': '', 'established_date': '', 'notes': '',
        'timezone': 'Europe/Oslo', 'country': 'Norway', 'region': 'Vestland', 'street': '', 'city': '', 'state': '',
        'postal_code': '', 'latitude': '', 'longitude': '', 'altitude': '', 'site_manager': '',
        'contact_email': '', 'contact_phone': '',
    }
    data.update(overrides)
    return data


def rows_data(prefix, rows, initial=0, record=None):
    """What a row list (core.crud.RowList) posts: its management form, each row's fields under the list's
    prefix (a check box given as True/False), and the version of its `record` as stored now, which the page
    sends with the list (a save based on an outdated record is refused)."""
    data = {
        f'{prefix}-TOTAL_FORMS': str(len(rows)), f'{prefix}-INITIAL_FORMS': str(initial),
        f'{prefix}-MIN_NUM_FORMS': '0', f'{prefix}-MAX_NUM_FORMS': '1000',
    }
    if record is not None:
        data['version'] = str(type(record).all_objects.values_list('version', flat=True).get(pk=record.pk))
    for i, row in enumerate(rows):
        for key, value in row.items():
            if value is True:
                data[f'{prefix}-{i}-{key}'] = 'on'
            elif value is not False:
                data[f'{prefix}-{i}-{key}'] = value
    return data


def contacts_data(rows, initial=0, record=None):
    return rows_data('contacts', rows, initial, record)


def role(name, *codenames):
    group = Group.objects.create(name=name)
    group.permissions.set(Permission.objects.filter(codename__in=codenames))
    return group


class SettingFor(ContextDecorator):
    """A platform setting for a block, a test method or every test of a class, its setUp too. ContextDecorator alone made a
    function of a decorated class: the runner found no test in it, and none of them ever ran."""

    def __call__(self, tested):
        if not isinstance(tested, type):
            return super().__call__(tested)
        set_up = tested.setUp

        def setUp(case):
            case.enterContext(self)
            set_up(case)
        tested.setUp = setUp
        return tested


class correction_window(SettingFor):
    """The platform owner's correction window (core.platform) set to `days`, and put back after it."""

    def __init__(self, days):
        self.days = days

    def __enter__(self):
        from core.models import PlatformSettings
        self.before = PlatformSettings.get().correction_window_days
        PlatformSettings.objects.update(correction_window_days=self.days)
        return self

    def __exit__(self, *exc):
        from core.models import PlatformSettings
        PlatformSettings.objects.update(correction_window_days=self.before)
        return False


class minimum_withdrawal(SettingFor):
    """The platform's minimum withdrawal in degree-days (LAW-4: a row the vet has set, an unknown end) set to
    `degree_days`, and put back after it. 0: none, so that an unknown end is the days of rule 8
    alone, as the tests of those days read it."""

    def __init__(self, degree_days):
        self.degree_days = degree_days

    def _write(self, value):
        from core.models import PlatformSettings
        from farm import withdrawal_gate
        with withdrawal_gate.opened('test fixture: the minimum withdrawal written straight in the database'):
            PlatformSettings.objects.update(minimum_withdrawal_degree_days=value)

    def __enter__(self):
        from core.models import PlatformSettings
        self.before = PlatformSettings.get().minimum_withdrawal_degree_days
        self._write(self.degree_days)
        return self

    def __exit__(self, *exc):
        self._write(self.before)
        return False


def no_round_asked(test):
    """The units nobody looked in today are not asked about in `test` (farm/stock/looked.py): for the tests of the other questions of
    the overviews, whose units nobody walks and whose answers would else change at the hour the round is due."""
    for asked in ('_due', '_still_named'):
        test.enterContext(mock.patch(f'farm.stock.looked.{asked}', return_value=False))


def no_rise_judged():
    """The farm set no mortality limits (farm/stock/raised.py): for the tests of the other questions and words of the dead, whose few
    fish would else all be a rise of their own (farm/tests/test_mortality_raised.py tests that one)."""
    from farm.models import MortalityLimit
    MortalityLimit.objects.all().delete()


# What every refusal by the correction window ends with (core.platform.window_way_out), and what a refused stocking
# says before it (farm.stock.dates.opening_way_out): flow fault B-07.
WINDOW_WAY_OUT = ('The correction window is the platform owner’s setting: it is changed in Company › Administration › '
                  'Platform settings.')
OPENING_WAY_OUT = ('Fish the farm already had before then are registered as an opening balance (Company › '
                   'Administration › Opening balances), by the platform owner.')


SITE_MANAGER = ('view_site', 'add_site', 'change_site', 'delete_site', 'view_auditlog')


def make_species(code='SAL', common_name='Atlantic salmon', scientific_name='Salmo salar', **fields):
    from ..models import Species
    values = {'local_name': 'Laks', 'freshwater': True, 'saltwater': True, **fields}
    return Species.objects.create(code=code, common_name=common_name, scientific_name=scientific_name, **values)


def figures_right(client, url, data, **request):
    """A stock dialog posted, and posted again with "The figures are right" ticked when that alone was asked
    (farm/stock/unusual.py), for a test whose figures are far from its fish on purpose."""
    answer = client.post(url, data, **request)
    form = answer.context and answer.context.get('form')
    if answer.status_code != 422 or list(form.errors) != ['unusual_ack']:
        return answer
    return client.post(url, {**data, 'unusual_ack': form.fields['unusual_ack'].widget.fingerprint}, **request)


def make_facility(name='Fjord Slakteri', approval_number='M123', **fields):
    """An active slaughter facility that takes every species (Harvest and logistics › Slaughter facilities)."""
    from ..models import SlaughterFacility
    return SlaughterFacility.objects.create(name=name, approval_number=approval_number, **fields)


def stock_fish(user, unit, count=1000, weight='50', days_ago=10, species=None, **fields):
    """Stocks a new batch of `count` fish of `weight` g into `unit`, `days_ago` days back; returns the batch."""
    from datetime import timedelta
    from decimal import Decimal

    from ..models import Species
    from ..stock import services
    species = species or Species.objects.first() or make_species()
    values = {'input_stage': 'fry', 'origin': 'own_hatchery', 'medicine_before': 'none', **fields}
    may_record(user, 'add_stockoperation')         # the stock service asks (the data-layering audit, L-6)
    operation = services.record_input(user, species=species, day=services.local_today(unit) - timedelta(days=days_ago),
                                      lines=[(unit, count, Decimal(weight))], **values)
    return operation.movements.get().batch


def point_of(owner, kind='middle'):
    """The owner's sampling point of that kind (its middle one by default), made with the points a new owner starts
    with when it has none yet: a test's units and systems are made straight in the database, not through the tabs that
    make their points (farm/water/points.py), and without a log row. A piece of equipment has none by default, so
    the point asked for is made."""
    from ..models import SamplingPoint
    from ..models.water_point import owner_type_of
    from ..water.points import template_for
    owner_type = owner_type_of(owner)
    wanted = template_for(owner_type, getattr(owner, 'kind', '')) or [(kind, kind.replace('_', ' ').capitalize())]
    for point_kind, name in wanted:
        SamplingPoint.all_objects.get_or_create(**{owner_type: owner}, kind=point_kind, name=name)
    return SamplingPoint.objects.get(**{owner_type: owner}, kind=kind)


LIVE_ON_A_SITE = 'chk_production_departments_live_on_a_site'


def always_in(system, *units):
    """Puts the units in the system as though they had been in it since always (farm/loops.py): a link written straight, or
    a unit's edit page, is a move now, and the days before it keep the water they had."""
    from core import sealing
    from farm import withdrawal_gate
    from farm.models import Tank, UnitSystemPeriod
    ids = [unit.pk for unit in units]
    with withdrawal_gate.opened('test fixture: units in their system since always'), sealing.system('test fixture'):
        UnitSystemPeriod.objects.filter(unit__in=ids, valid_to__isnull=False).delete()
        UnitSystemPeriod.objects.filter(unit__in=ids).update(system=system, valid_from=None)
        Tank.all_objects.filter(pk__in=ids).update(system=system)
    for unit in units:
        unit.system = system


def leave_without_site(department):
    """Makes `department` one of the rows a deleted site left without a site before the database held that a live
    production department is on a site: the check is put back NOT VALID, as on a database that had such rows (farm
    migration 0029), so the row stays as it is until it is changed."""
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1 FROM pg_constraint WHERE conname = %s', [LIVE_ON_A_SITE])
        held = cursor.fetchone() is not None
        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')    # a table with pending deferred checks cannot be altered
        cursor.execute(f'ALTER TABLE production_departments DROP CONSTRAINT IF EXISTS {LIVE_ON_A_SITE}')
        cursor.execute('UPDATE production_departments SET site_id = NULL WHERE id = %s', [department.pk])
        if held:
            cursor.execute(f'ALTER TABLE production_departments ADD CONSTRAINT {LIVE_ON_A_SITE} '
                           'CHECK (site_id IS NOT NULL OR is_deleted) NOT VALID')
    department.refresh_from_db()
    return department


def logged(entry, label):
    """What an activity-log entry says under `label` as its pages say it (AuditLog.shown_changes) to whoever is looking
    (a test reads as the system: every word). A withdrawal's or a fast's warnings gone past are stored with the records
    they name and said to each reader when read (core.audit.sealed), so a test reads them as a page does."""
    return {label_: new for label_, _old, new in entry.shown_changes()}[label]


def going_on(call, *args, **kwargs):
    """A write the withdrawal guard asks about (a harvest brought inside a withdrawal, fish released earlier), gone on
    with as the person does: the box's value, the change's fingerprint, sent with the same write
    (farm/tests/test_withdrawal_guard.py tests the question itself)."""
    from ..health.withdrawal import WithdrawalChanged
    try:
        return call(*args, **kwargs)
    except WithdrawalChanged as asked:
        return call(*args, withdrawal_ack=asked.change.fingerprint, **kwargs)


def brought(supplier=None):
    """The medicine record of a treatment, as most tests give it: brought for the treatment with its supplier said, the
    amount used and the prescription, so its save asks nothing of its paperwork (plan/medicine-stock/SPEC.md 4.1; LAW-6;
    farm/tests/test_treatment_source.py and test_treatment_record.py test the warnings themselves). `supplier`: a supplier of
    medicines; default a test pharmacy, made when missing."""
    from ..models import Supplier
    if supplier is None:
        supplier, _made = Supplier.objects.get_or_create(code='TAP', defaults={'name': 'Test Apotek',
                                                                                'supplies': ['medicines']})
    return {'medicine_source': 'outside', 'outside_supplier': supplier, 'amount_value': Decimal('0.4'),
            'amount_unit': 'KILO', **PRESCRIBED}


# The prescription of a prescription-only medicine, which every medicine is unless it says otherwise.
# Its withdrawal is none (0), so that the product's alone counts, as most tests read it (test_prescribed_withdrawal.py: the two).
NO_WITHDRAWAL_SAID = {'withdrawal_degree_days': Decimal(0)}
PRESCRIBED = {'prescribed_by': 'Dr. Test', 'prescription_ref': 'RX-1', **NO_WITHDRAWAL_SAID}


def not_asked_again():
    """Inside it the same substance given again within the days is asked about nowhere: a question of its own (test_treatment_effect.py),
    and most tests have one medicine."""
    return mock.patch('farm.health.repeated.asked', return_value=[])


def brought_data(supplier=None):
    """`brought` as a treatment dialog posts it."""
    found = brought(supplier)
    return {**found, 'outside_supplier': str(found['outside_supplier'].pk), 'amount_value': str(found['amount_value'])}


def inputs_at(code, at, fresh=None):
    """What a hand-made Reading of `code` records as used (read.Reading.inputs_until): for a worked-out parameter each
    of its inputs as if measured at `at` and fresh for a day (`fresh`), read without the database (a SimpleTestCase
    builds them too); {} for a measured one."""
    from datetime import timedelta

    from farm.water import parameters
    return {each: at + (fresh or timedelta(days=1)) for each in parameters.get(code).inputs}


# The rights a fixture needs to write the farm's records through their services, which ask who may themselves (the
# data-layering audit, L-6): stocking, a sample, a feeding, and voiding each.
RECORDER = ('add_stockoperation', 'delete_stockoperation', 'add_watermeasurement', 'delete_watermeasurement',
            'add_feedingrecord', 'delete_feedingrecord')


def may_record(user, *codenames):
    """`user` given the rights a fixture records with (RECORDER, or `codenames`), as rights of the person (no role, so
    no role name to clash), on this very object: the rights Django keeps once it has read them are dropped, so the
    caller's object and every later check see them. Returns the user."""
    from django.contrib.auth.models import Permission
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames or RECORDER))
    for cached in ('_perm_cache', '_user_perm_cache', '_group_perm_cache'):
        user.__dict__.pop(cached, None)
    return user


def recorded_at(moment):
    """Every row version kept so far (core.versions) as recorded at `moment`: a farm's rows were made when they were,
    not on the test's day, and a TestCase writes them all at once. Each row's last version is its values from `moment`
    on; the versions it had before it within the test are moved there too, empty."""
    from django.db import connection
    with connection.cursor() as cursor:
        # the ended ones first: the database holds each row's spans apart after every row it moves, in an order of its own
        cursor.execute('UPDATE core_row_versions SET valid_from = %s, valid_to = %s WHERE valid_to IS NOT NULL', [moment, moment])
        cursor.execute('UPDATE core_row_versions SET valid_from = %s WHERE valid_to IS NULL', [moment])


class ReadAnew:
    """The rows of Water freshness are held by the process until a request starts (farm/water/freshness.py): read
    anew in every test."""

    def setUp(self):
        from farm.water import freshness
        super().setUp()
        freshness.forget()
        self.addCleanup(freshness.forget)
