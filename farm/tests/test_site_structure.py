"""Every live unit is on a site (F-212, F-020, F-191, F-114): a site's fish are in its reports and its feed in the
site's stock only through its production departments, so a site is not deleted from under live units, a live production
department is always on a site (the database holds it for every new or changed row), and the few departments a deleted
site left without one before (legacy rows) take no fish until they are put on a site again."""
import json
import uuid
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import translation

from core.softdelete import plan_delete

from ..forms.stock import stockable_units
from ..models import ProductionDepartment, Site, Supplier, Tank
from ..models.stock import takes_fish
from ..stock import integrity, services
from .helpers import leave_without_site, make_species, stock_fish
from .test_production_departments import production_department_data
from .test_stock import make_unit
from core.testing import delete_confirmed


class SiteStructureTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(self.user)
        self.bergen = Site.objects.create(name='Bergen', code='BG')
        self.hall = ProductionDepartment.objects.create(site=self.bergen, name='Hall A', code='HA')
        self.salmon = make_species()


class SiteDeleteTests(SiteStructureTestCase):
    def test_a_site_with_a_live_unit_cannot_be_deleted(self):
        make_unit('T-01', self.hall)
        self.assertEqual(plan_delete(self.bergen).blockers, ['1 unit still belongs to it.'])
        delete_confirmed(self.client, reverse('farm:site_delete', args=[self.bergen.pk]))
        self.assertTrue(Site.objects.filter(pk=self.bergen.pk).exists())
        self.assertEqual(ProductionDepartment.objects.get().site, self.bergen)

    def test_a_deleted_unit_does_not_hold_the_site(self):
        make_unit('T-01', self.hall).soft_delete(self.user)
        self.assertTrue(plan_delete(self.bergen).can_delete)

    def test_its_production_departments_are_deleted_with_it_none_is_left_without_a_site(self):
        delete_confirmed(self.client, reverse('farm:site_delete', args=[self.bergen.pk]))
        self.assertFalse(Site.objects.exists())
        self.assertFalse(ProductionDepartment.objects.exists())
        self.assertTrue(ProductionDepartment.all_objects.get().is_deleted)


class DepartmentOnASiteTests(SiteStructureTestCase):
    def test_the_database_refuses_a_live_production_department_without_a_site(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductionDepartment.objects.create(name='Hall B', code='HB')
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductionDepartment.objects.filter(pk=self.hall.pk).update(site=None)
        ProductionDepartment.objects.create(name='Old hall', code='OH', is_deleted=True)   # a deleted one may lack it

    def test_a_department_left_without_a_site_is_put_on_one_when_edited(self):
        leave_without_site(self.hall)
        url = reverse('farm:productiondepartment_edit', args=[self.hall.pk])
        form = self.client.get(url).context['form']
        self.assertFalse(form.fields['site'].disabled)
        self.assertTrue(form.fields['site'].required)
        response = self.client.post(url, production_department_data(None, name='Hall A', code='HA', version='1'))
        self.assertIn('site', response.context['form'].errors)
        self.client.post(url, production_department_data(self.bergen, name='Hall A', code='HA', version='1'))
        self.hall.refresh_from_db()
        self.assertEqual(self.hall.site, self.bergen)

    def test_a_department_on_a_site_stays_on_it(self):
        form = self.client.get(reverse('farm:productiondepartment_edit', args=[self.hall.pk])).context['form']
        self.assertTrue(form.fields['site'].disabled)


class UnitWithoutASiteTests(SiteStructureTestCase):
    def setUp(self):
        super().setUp()
        self.unit = make_unit('T-01', self.hall)
        self.other = make_unit('T-02', self.hall)

    def test_a_unit_without_a_site_takes_no_fish(self):
        leave_without_site(self.hall)
        with self.assertRaisesMessage(ValidationError, 'T-01 is not on any site'):
            stock_fish(self.user, self.unit, species=self.salmon)
        self.assertNotIn(self.unit, stockable_units())

    def test_fish_already_in_it_are_not_moved_into_another_unit_without_a_site(self):
        batch = stock_fish(self.user, self.unit, species=self.salmon)
        leave_without_site(self.hall)
        with self.assertRaisesMessage(ValidationError, 'T-02 is not on any site'):
            services.record_transfer(self.user, source=self.unit, batch=batch, day=services.local_today(self.unit),
                                     legs=[(self.other, 10)], reason='density')

    def test_a_new_unit_goes_only_into_a_department_on_a_site(self):
        leave_without_site(self.hall)
        unit = Tank(name='Unit T-03', code='T-03', kind='tank', production_department=self.hall, water_type='freshwater',
                    shape='rectangular', material='fiberglass', length=10, width=5, depth=2)
        with self.assertRaises(ValidationError) as caught:
            unit.full_clean()
        self.assertEqual(caught.exception.message_dict['production_department'],
                         ['This production department is not on any site; choose one that is.'])

    def test_check_stock_names_fish_in_a_unit_without_a_site_and_a_department_without_one(self):
        stock_fish(self.user, self.unit, species=self.salmon, days_ago=3)
        leave_without_site(self.hall)
        found = integrity.problems()
        self.assertIn('Unit T-01 holds 1000 fish but is not on any site.', found)
        self.assertIn('Production department HA is not on any site.', found)
        with self.assertRaises(CommandError):
            call_command('check_stock', stdout=StringIO())


class ClosedSiteTests(SiteStructureTestCase):
    """A Closed site takes no fish (behaviour catalogue 2-G11): its delete refusal tells the farm to set it Closed
    instead, so Closed is how a farm says the locality is done. Fish already there may still leave it, die, be weighed
    or harvested; none come in, by a stocking or a move."""

    def setUp(self):
        super().setUp()
        self.unit = make_unit('T-01', self.hall)
        self.other = make_unit('T-02', self.hall)
        tromso = Site.objects.create(name='Tromso', code='TR')
        self.away = make_unit('T-03', ProductionDepartment.objects.create(site=tromso, name='Sea', code='SE'))

    def close(self):
        Site.objects.filter(pk=self.bergen.pk).update(status=Site.Status.CLOSED)

    def test_a_unit_on_a_closed_site_takes_no_fish(self):
        self.close()
        unit = Tank.objects.get(pk=self.unit.pk)
        self.assertFalse(takes_fish(unit))
        self.assertNotIn(unit, stockable_units())
        self.assertIn(self.away, stockable_units())
        refusals = {
            'en': 'T-01 is on Bergen, which is closed, so it cannot take fish: set the site’s status to Active first.',
            'nb': 'T-01 er på Bergen, som er stengt, så den kan ikke ta imot fisk: sett lokalitetens status til Aktiv '
                  'først.',
            'tr': 'T-01 kapalı olan Bergen sahasında, bu yüzden balık alamaz: önce sahanın durumunu Aktif yapın.',
        }
        for language, refusal in refusals.items():
            with self.subTest(language=language), translation.override(language):
                with self.assertRaisesMessage(ValidationError, refusal):
                    stock_fish(self.user, unit, species=self.salmon)
        self.assertFalse(unit.has_stock())
        # open again, it takes fish
        Site.objects.filter(pk=self.bergen.pk).update(status=Site.Status.ACTIVE)
        stock_fish(self.user, Tank.objects.get(pk=self.unit.pk), species=self.salmon)
        self.assertTrue(self.unit.has_stock())

    def test_fish_on_a_closed_site_may_move_within_it_or_leave_but_none_come_from_elsewhere(self):
        # The coordinator's decision on review 1 of core-fixes-1 (L5): a Closed site winds down, so the fish already on it
        # may be handled, graded and moved between its units; fish from another site never come onto it.
        from ..forms.stock import destinations
        batch = stock_fish(self.user, self.unit, species=self.salmon, days_ago=3)
        elsewhere = stock_fish(self.user, self.away, species=self.salmon, days_ago=3)
        self.close()
        day = services.local_today(self.unit)
        unit, other = Tank.objects.get(pk=self.unit.pk), Tank.objects.get(pk=self.other.pk)
        away = Tank.objects.get(pk=self.away.pk)
        # the move dialog offers the closed site's own units to its fish, and no unit of it to another site's
        self.assertEqual(sorted(each.code for each in destinations(unit)), ['T-02', 'T-03'])
        self.assertEqual(sorted(each.code for each in destinations(away)), [])
        services.record_transfer(self.user, source=unit, batch=batch, day=day, legs=[(other, 10)], reason='density')
        services.record_grading(self.user, source=unit, batch=batch, day=day,
                                outputs=[(other, 10, Decimal('60'), '')], remainder_avg_weight_g=Decimal('50'))
        self.assertTrue(other.has_stock())
        with self.assertRaisesMessage(ValidationError, 'T-02 is on Bergen, which is closed, so it cannot take fish'):
            services.record_transfer(self.user, source=away, batch=elsewhere, day=day, legs=[(other, 10)],
                                     reason='density')
        with self.assertRaisesMessage(ValidationError, 'T-01 is on Bergen, which is closed, so it cannot take fish'):
            services.record_grading(self.user, source=away, batch=elsewhere, day=day,
                                    outputs=[(unit, 10, Decimal('60'), '')], remainder_avg_weight_g=Decimal('50'))
        # out of the closed site, and a loss on it, still go
        services.record_transfer(self.user, source=unit, batch=batch, day=day, legs=[(away, 10)], reason='density')
        services.record_mortality(self.user, unit=unit, batch=batch, day=day, count=5, cause='unknown')

    def test_a_planned_transport_offers_no_unit_on_a_closed_site(self):
        # Review 1 of core-fixes-1 (L5): the plan offered every unit; its recording was refused only on the day.
        from ..forms.harvest import HandlingPlanItemForm
        from ..models import HandlingPlanItem
        self.close()
        offered = HandlingPlanItemForm(instance=HandlingPlanItem(kind='transport')).fields['destination_unit'].queryset
        self.assertEqual(sorted(each.code for each in offered), ['T-03'])

    def test_an_arrival_is_judged_on_the_sites_status_on_its_day(self):
        # Review 1 of core-fixes-1 (L5): the site's status now decided a back-dated arrival too, so fish that came while
        # the site was open could not be recorded once it was closed. The day it was closed is kept (Site.closed_on, on
        # its clock); an arrival dated before it is taken, one on it or after refused.
        site = Site.objects.get(pk=self.bergen.pk)
        site.status = Site.Status.CLOSED
        site.save()
        stock_fish(self.user, Tank.objects.get(pk=self.unit.pk), species=self.salmon, days_ago=3)
        with self.assertRaisesMessage(ValidationError, 'T-02 is on Bergen, which is closed, so it cannot take fish'):
            stock_fish(self.user, Tank.objects.get(pk=self.other.pk), species=self.salmon, days_ago=0)
        self.assertEqual((self.unit.has_stock(), self.other.has_stock()), (True, False))
        self.assertEqual(Site.objects.get(pk=site.pk).closed_on, services.local_today(self.unit))
        site.status = Site.Status.ACTIVE
        site.save()
        self.assertIsNone(Site.objects.get(pk=site.pk).closed_on)
        # a site made Closed has no day: closed on every day (nothing is known of it being open)
        made = Site.objects.create(name='Alta', code='AL', status=Site.Status.CLOSED)
        self.assertEqual((made.closed_on, made.is_closed_on(services.local_today(self.unit) - timedelta(days=30))),
                         (None, True))

    def test_the_stocking_dialog_takes_fish_dated_before_the_close(self):
        # The same from the page: a unit of a site closed within the correction window is offered, so fish that came
        # before the close can be recorded there; the day decides, and today's are refused with the reason.
        site = Site.objects.get(pk=self.bergen.pk)
        site.status = Site.Status.CLOSED
        site.save()
        supplier = Supplier.objects.create(name='Smolt AS', code='SMA', supplies=['live_fish', 'transport'])
        today = services.local_today(self.unit)

        def stocking(day):
            return {'token': str(uuid.uuid4()), 'species': str(self.salmon.pk), 'input_stage': 'fry',
                    'input_date': day.isoformat(), 'count': '500', 'avg_weight_g': '2.5', 'origin': 'purchased',
                    'medicine_before': 'none',
                    'supplier': str(supplier.pk), 'supplier_batch_ref': 'S-9', 'strain': '', 'name': '',
                    'expected_harvest_date': '', 'notes': '', 'provenance': '', 'year_class': '',
                    'units-TOTAL_FORMS': '1', 'units-INITIAL_FORMS': '0', 'units-MIN_NUM_FORMS': '1',
                    'units-MAX_NUM_FORMS': '20', 'units-0-unit': str(self.unit.pk), 'units-0-count': '500'}

        url = reverse('farm:stock_input')
        refused = self.client.post(url, stocking(today), headers={'X-Modal': '1'})
        self.assertContains(refused, 'T-01 is on Bergen, which is closed, so it cannot take fish', status_code=422)
        self.assertEqual(self.client.post(url, stocking(today - timedelta(days=3)), headers={'X-Modal': '1'}).status_code,
                         204)
        self.assertTrue(Tank.objects.get(pk=self.unit.pk).has_stock())
        # a site closed longer ago than the correction window is not offered: no day of it can be recorded any more
        Site.objects.filter(pk=site.pk).update(closed_on=today - timedelta(days=400))
        self.assertNotIn(self.other, stockable_units())

    def test_the_site_form_and_list_say_the_first_day_it_is_closed_in_both_looks_and_three_languages(self):
        # L7 (the coordinator's call on REVIEW-1 of core-fixes-3): the day is the first day the site takes no fish; it
        # is open on the days before, so fish stocked on the morning of the day it closes need it closed from the next
        # day. The form says so where the day is entered, and the list where it is shown.
        from core.models import Profile
        from django.utils import formats
        site = Site.objects.get(pk=self.bergen.pk)
        site.status, site.closed_on = Site.Status.CLOSED, services.local_today(self.unit) + timedelta(days=1)
        site.save()
        words = {'en': ('Closed from', 'the first day the site takes no fish'),
                 'nb': ('Stengt fra', 'den første dagen lokaliteten ikke tar imot fisk'),
                 'tr': ('Kapalı olduğu ilk gün', 'sahanın balık almadığı ilk gün')}
        day = formats.date_format(site.closed_on, 'DATE_FORMAT')
        for language, (label, help_text) in words.items():
            Profile.objects.update_or_create(user=self.user, defaults={'language': language})
            for look in ('classic', 'next'):
                with self.subTest(language=language, look=look):
                    form = self.client.get(reverse('farm:site_edit', args=[site.pk]), {'ui': look})
                    listed = self.client.get(reverse('farm:site_list'), {'ui': look})
                    for page, text in ((form, label), (form, help_text), (listed, f'{label} {day}')):
                        # the new look carries its words in the island's JSON, its letters past ASCII escaped
                        content = page.content.decode()
                        self.assertTrue(text in content or json.dumps(text)[1:-1] in content, text)

    def test_a_site_closed_from_tomorrow_takes_todays_fish_and_one_closed_with_no_day_is_closed_from_today(self):
        today = services.local_today(self.unit)
        site = Site.objects.get(pk=self.bergen.pk)
        site.status, site.closed_on = Site.Status.CLOSED, today + timedelta(days=1)
        site.save()
        stock_fish(self.user, Tank.objects.get(pk=self.unit.pk), species=self.salmon, days_ago=0)
        site.status, site.closed_on = Site.Status.ACTIVE, None
        site.save()
        site.status = Site.Status.CLOSED
        site.save()
        self.assertEqual(Site.objects.get(pk=site.pk).closed_on, today)
        # an edit that leaves the day out keeps it
        site = Site.objects.get(pk=site.pk)
        site.closed_on, site.description = None, 'Wound down'
        site.save()
        self.assertEqual(Site.objects.get(pk=site.pk).closed_on, today)

    def test_a_site_closed_from_a_later_day_takes_fish_and_is_offered_until_then_and_refuses_them_from_it(self):
        # H2-11 (REVIEW-2 of core-fixes-3): one rule for "Closed from": every reader asks Site.is_closed_on for the day in
        # question (the drawer's "ready to stock" and the lists today, a planned transport its date), never the status
        from datetime import datetime, time
        from unittest import mock

        from ..forms.harvest import HandlingPlanItemForm
        from ..models import HandlingPlanItem
        from ..models.site import zone_of
        today = services.local_today(self.unit)
        closes = today + timedelta(days=2)
        Site.objects.filter(pk=self.bergen.pk).update(status=Site.Status.CLOSED, closed_on=closes)
        unit = Tank.objects.get(pk=self.unit.pk)
        self.assertTrue(takes_fish(unit))
        self.assertIn(unit, stockable_units())

        def offered(day):
            form = HandlingPlanItemForm(instance=HandlingPlanItem(kind='transport', date=day))
            return sorted(each.code for each in form.fields['destination_unit'].queryset)
        self.assertEqual((offered(closes - timedelta(days=1)), offered(closes)), (['T-01', 'T-02', 'T-03'], ['T-03']))
        stock_fish(self.user, unit, species=self.salmon, days_ago=0)
        self.assertTrue(unit.has_stock())
        # on the day it closes
        with mock.patch('django.utils.timezone.now',
                        return_value=datetime.combine(closes, time(12), tzinfo=zone_of(self.bergen))):
            other = Tank.objects.get(pk=self.other.pk)
            self.assertFalse(takes_fish(other))
            with self.assertRaisesMessage(ValidationError, 'T-02 is on Bergen, which is closed, so it cannot take fish'):
                stock_fish(self.user, other, species=self.salmon, days_ago=0)
        self.assertFalse(Tank.objects.get(pk=self.other.pk).has_stock())

    def test_a_removal_from_a_closed_site_may_be_voided(self):
        # The decision on review 1 of core-fixes-1 (L5), read from the coordinator's call (a Closed site's own fish may
        # still be handled; none come from elsewhere): a void corrects the record, the fish never left, so voiding a
        # loss on the closed site, or a move out of it, puts its own fish back on it and is taken.
        batch = stock_fish(self.user, self.unit, species=self.salmon, days_ago=3)
        day = services.local_today(self.unit)
        died = services.record_mortality(self.user, unit=self.unit, batch=batch, day=day, count=5, cause='unknown')
        moved = services.record_transfer(self.user, source=self.unit, batch=batch, day=day, legs=[(self.away, 10)],
                                         reason='density')
        self.close()
        services.void(self.user, died, 'Typed twice')
        services.void(self.user, moved, 'Wrong unit')
        counts = services.read.unit_counts([self.unit.pk, self.away.pk])
        self.assertEqual((counts.get(self.unit.pk), counts.get(self.away.pk, 0)), (1000, 0))


class ClosedSiteRaceTests(TransactionTestCase):
    """An arrival and the site's close at once (review 1 of core-fixes-1, L5): the arrival locks the sites of the units
    fish come into, after the units (the lock order), so a close waits for it and the two never cross: no fish come onto
    a site closed while they were being recorded."""
    serialized_rollback = True      # the rows migrations write (the platform's settings) are there, and come back

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.bergen = Site.objects.create(name='Bergen', code='BG')
        hall = ProductionDepartment.objects.create(site=self.bergen, name='Hall A', code='HA')
        self.unit = make_unit('T-01', hall)
        self.salmon = make_species()

    def test_a_close_waits_for_an_arrival_being_recorded(self):
        import threading
        from django.db import DatabaseError, connection
        from unittest import mock
        paused, go, results = threading.Event(), threading.Event(), []
        original = services._handling

        def held(*args, **kwargs):
            paused.set()
            go.wait(10)
            return original(*args, **kwargs)

        def stock():
            try:
                stock_fish(self.user, Tank.objects.get(pk=self.unit.pk), species=self.salmon, days_ago=1)
                results.append('stocked')
            finally:
                connection.close()

        with mock.patch.object(services, '_handling', side_effect=held):
            thread = threading.Thread(target=stock)
            thread.start()
            self.assertTrue(paused.wait(10))
            try:
                with transaction.atomic():
                    list(Site.objects.select_for_update(nowait=True).filter(pk=self.bergen.pk))
                closed_meanwhile = True
            except DatabaseError:
                closed_meanwhile = False
            finally:
                go.set()
                thread.join(20)
        self.assertEqual((closed_meanwhile, results), (False, ['stocked']))


class SiteLockStrengthTests(TransactionTestCase):
    """H2-6 (REVIEW-2 of core-fixes-3): a stock write locks its sites and departments FOR NO KEY UPDATE, the weakest lock
    that still makes a site's close, edit or delete (an UPDATE of its columns) wait for it: a row that only names the
    site (an alarm the worker writes, with its 5 s lock_timeout; a health event, a device) is written meanwhile, where
    FOR UPDATE held its foreign-key check until the stock write ended."""
    serialized_rollback = True

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.bergen = Site.objects.create(name='Bergen', code='BG')
        hall = ProductionDepartment.objects.create(site=self.bergen, name='Hall A', code='HA')
        self.unit = make_unit('T-01', hall)
        self.salmon = make_species()

    def test_an_alarm_on_the_site_is_written_while_a_stock_write_holds_it_and_an_edit_waits(self):
        import threading
        from unittest import mock

        from django.db import DatabaseError, connection
        from django.utils import timezone

        from alarms.models import Alarm
        paused, go, results = threading.Event(), threading.Event(), []
        original = services._handling

        def held(*args, **kwargs):
            paused.set()
            go.wait(15)
            return original(*args, **kwargs)

        def stock():
            try:
                stock_fish(self.user, Tank.objects.get(pk=self.unit.pk), species=self.salmon, days_ago=1)
                results.append('stocked')
            finally:
                connection.close()

        def tried(write):
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '2s'")
                    write()
                    with connection.cursor() as cursor:
                        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')       # the foreign keys checked here
                return 'written'
            except DatabaseError:
                return 'waited'

        with mock.patch.object(services, '_handling', side_effect=held):
            thread = threading.Thread(target=stock)
            thread.start()
            self.assertTrue(paused.wait(15))
            try:
                alarm = tried(lambda: Alarm.objects.create(
                    source='system', parameter='oxygen', severity='warning', site_id=self.bergen.pk,
                    opened_at=timezone.now(), summary='T-01: oxygen'))
                edit = tried(lambda: Site.all_objects.filter(pk=self.bergen.pk).update(notes='Edited meanwhile'))
            finally:
                go.set()
                thread.join(30)
        self.assertEqual((alarm, edit, results), ('written', 'waited', ['stocked']))

def immediately():
    """Runs the deferred checks now (they otherwise run at commit, which a test's transaction never reaches)."""
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')


class LiveSiteTests(SiteStructureTestCase):
    """"On a site" means a live unit in a live department on a live site (cross review F1): a deleted department or site
    still holds its link, so a unit left live under one would be in no report as surely as one on no site."""

    def setUp(self):
        super().setUp()
        self.unit = make_unit('T-01', self.hall)

    def strand(self, department=True, site=True):
        """A live unit under a deleted department and/or site, as a race between a site's delete and a unit's create
        could leave it before the database refused it (farm 0030): written with the database's own triggers off."""
        from django.db import connection
        triggers = (('production_departments', 'trg_departments_on_a_live_site'),
                    ('sites', 'trg_sites_without_live_departments'))
        with connection.cursor() as cursor:
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')    # a table with pending deferred checks cannot be altered
            for table, trigger in triggers:
                cursor.execute(f'ALTER TABLE {table} DISABLE TRIGGER {trigger}')
            if department:
                ProductionDepartment.objects.filter(pk=self.hall.pk).update(is_deleted=True)
            if site:
                Site.objects.filter(pk=self.bergen.pk).update(is_deleted=True)
            for table, trigger in triggers:
                cursor.execute(f'ALTER TABLE {table} ENABLE TRIGGER {trigger}')
        self.unit = Tank.all_objects.get(pk=self.unit.pk)

    def test_a_live_unit_under_a_deleted_department_or_site_takes_no_fish(self):
        for department, site in ((True, False), (False, True)):
            with self.subTest(department=department, site=site), transaction.atomic():
                self.strand(department, site)
                self.assertFalse(takes_fish(self.unit))
                self.assertNotIn(self.unit, stockable_units())
                with self.assertRaisesMessage(ValidationError, 'T-01 is not on any site'):
                    stock_fish(self.user, self.unit, species=self.salmon)
                transaction.set_rollback(True)

    def test_check_stock_names_live_units_and_departments_under_deleted_records(self):
        with transaction.atomic():
            self.strand(department=False, site=True)
            self.assertIn('Production department HA is on the deleted site BG.', integrity.problems())
            transaction.set_rollback(True)
        self.strand(department=True, site=False)
        self.assertIn('Unit T-01 is live in the deleted production department HA.', integrity.problems())

    def test_a_new_unit_goes_only_into_a_live_department_on_a_live_site(self):
        self.strand(department=False, site=True)
        unit = Tank(name='Unit T-03', code='T-03', kind='tank', production_department_id=self.hall.pk,
                    water_type='freshwater',
                    shape='rectangular', material='fiberglass', length=10, width=5, depth=2, max_density_kg_m3=50)
        with self.assertRaises(ValidationError) as caught:
            unit.full_clean()
        self.assertEqual(caught.exception.message_dict,
                         {'production_department': ['This production department is not on any site; choose one that is.']})

    def test_the_database_refuses_a_live_unit_under_a_deleted_department_or_site(self):
        for statement in (lambda: ProductionDepartment.objects.filter(pk=self.hall.pk).update(is_deleted=True),
                          lambda: Site.objects.filter(pk=self.bergen.pk).update(is_deleted=True),
                          lambda: make_unit('T-02', ProductionDepartment.objects.create(
                              site=self.bergen, name='Old', code='OL', is_deleted=True))):
            with self.subTest(statement=statement), self.assertRaises(IntegrityError), transaction.atomic():
                statement()
                immediately()

    def test_a_unit_saved_locks_its_department_and_site(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as queries, transaction.atomic():
            make_unit('T-04', self.hall)
        locks = [query['sql'] for query in queries.captured_queries if 'FOR' in query['sql'] and 'UPDATE' in query['sql']]
        self.assertTrue(any('"production_departments"' in sql for sql in locks), locks)
        self.assertTrue(any('"sites"' in sql for sql in locks), locks)


class ResitingTests(SiteStructureTestCase):
    """A department a deleted site left without a site goes back on a site by a clear rule (owner, cross review F4): its
    units' past figures belong to the site they were recorded on, so with stock records it goes back only to that site
    (restored first); without any it may go to any live site."""

    def setUp(self):
        super().setUp()
        self.tromso = Site.objects.create(name='Tromso', code='TR')
        self.unit = make_unit('T-01', self.hall)

    def leave(self):
        """As the source's site delete left it: the department detached (logged so) and the site deleted."""
        from core import audit
        from core.models import AuditLog
        with audit.source_language():
            audit.record(self.user, AuditLog.Action.UPDATE, self.hall, {'Site': [str(self.bergen), None]})
        leave_without_site(self.hall)
        Site.objects.filter(pk=self.bergen.pk).update(is_deleted=True)

    def errors(self, site):
        self.hall.refresh_from_db()
        self.hall.site = site
        try:
            self.hall.full_clean()
        except ValidationError as error:
            return error.message_dict.get('site')
        return None

    def test_without_stock_records_it_may_go_to_any_live_site(self):
        self.leave()
        self.assertIsNone(self.errors(self.tromso))

    def test_with_stock_records_it_goes_back_only_to_the_site_they_were_recorded_on(self):
        stock_fish(self.user, self.unit, species=self.salmon, days_ago=3)
        self.leave()
        self.assertEqual(self.errors(self.tromso),
                         ['Its units have stock or water records on Bergen (BG): restore that site and choose it.'])
        Site.all_objects.filter(pk=self.bergen.pk).update(is_deleted=False)
        self.assertIsNone(self.errors(Site.objects.get(pk=self.bergen.pk)))

    def test_with_stock_records_and_no_known_site_it_is_refused_with_the_reason(self):
        stock_fish(self.user, self.unit, species=self.salmon, days_ago=3)
        leave_without_site(self.hall)
        self.assertEqual(self.errors(self.tromso),
                         ['Its units have stock or water records, and the site they were recorded on is not known: it cannot be '
                          'put on another one.'])


class ClosedSiteMoveTests(SiteStructureTestCase):
    """A move from another site onto a site closed today (Site.save stamps the day), dated before the close: the move
    dialog offers the closed site's units (closed_lately) and the write path takes it; dated today it is refused
    (REVIEW-1 of core-fixes-3, L6: the dialog's branch had no test)."""

    def test_fish_from_another_site_dated_before_the_close_are_moved_in(self):
        from ..forms.stock import destinations
        unit = make_unit('T-01', self.hall)
        tromso = Site.objects.create(name='Tromso', code='TR')
        away = make_unit('T-03', ProductionDepartment.objects.create(site=tromso, name='Sea', code='SE'))
        batch = stock_fish(self.user, away, species=self.salmon, days_ago=5)
        site = Site.objects.get(pk=self.bergen.pk)
        site.status = Site.Status.CLOSED
        site.save()
        away = Tank.objects.get(pk=away.pk)
        self.assertIn('T-01', [each.code for each in destinations(away)])
        today = services.local_today(away)
        with self.assertRaisesMessage(ValidationError, 'T-01 is on Bergen, which is closed, so it cannot take fish'):
            services.record_transfer(self.user, source=away, batch=batch, day=today, legs=[(unit, 10)],
                                     reason='density')
        services.record_transfer(self.user, source=away, batch=batch, day=today - timedelta(days=1),
                                 legs=[(Tank.objects.get(pk=unit.pk), 10)], reason='density')
        self.assertTrue(Tank.objects.get(pk=unit.pk).has_stock())


class LockOrderTests(SiteStructureTestCase):
    """A stock operation locks its fish, then the places of every unit it touches going up (core.softdelete's LOCK ORDER:
    batches, units, production departments, sites), before a unit's status is saved (Tank._lock_place locks its place
    again): a move that emptied its source on another site locked that source's department after the destination's
    site, and two opposite moves could cross (REVIEW-1 of core-fixes-3, L2)."""

    def test_a_move_that_empties_its_source_holds_its_places_before_its_status_is_saved(self):
        from unittest import mock
        source = make_unit('T-01', self.hall)
        tromso = Site.objects.create(name='Tromso', code='TR')
        destination = make_unit('T-03', ProductionDepartment.objects.create(site=tromso, name='Sea', code='SE'))
        batch = stock_fish(self.user, source, count=1000, species=self.salmon, days_ago=3)
        held, saved = set(), []
        lock, lock_place = services.locked, Tank._lock_place

        def locking(model, pks, **how):
            held.update((model, pk) for pk in pks)
            return lock(model, pks, **how)

        def saving(unit):
            # when a unit's status is saved, its department and its site are held already (none locked above another)
            department = ProductionDepartment.all_objects.get(pk=unit.production_department_id)
            saved.append((unit.code, (ProductionDepartment, department.pk) in held, (Site, department.site_id) in held))
            return lock_place(unit)

        with mock.patch.object(services, 'locked', locking), mock.patch.object(Tank, '_lock_place', saving):
            services.record_transfer(self.user, source=Tank.objects.get(pk=source.pk), batch=batch,
                                     day=services.local_today(source), legs=[(destination, 1000)], reason='density')
        self.assertEqual(Tank.objects.get(pk=source.pk).status, Tank.Status.FALLOW)
        self.assertEqual(sorted(saved), [('T-01', True, True), ('T-03', True, True)])
