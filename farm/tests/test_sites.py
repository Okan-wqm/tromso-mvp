from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from core.audit import message
from core.models import AuditLog

from ..forms import SiteForm
from ..forms.contact import MAX_CONTACTS
from ..models import Site, SiteContact
from .helpers import SITE_MANAGER, contacts_data, role, site_data
from core.testing import delete_confirmed


class SiteTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('ali', 'ali@example.com', 'eski-sifre-123')
        self.user.groups.add(role('Site manager', *SITE_MANAGER))
        self.client.force_login(self.user)

    def make_site(self, **fields):
        fields.setdefault('name', 'Site A')
        fields.setdefault('code', 'SA')
        return Site.objects.create(**fields)


class SiteRoundTripTests(SiteTestCase):
    """Every field the site form shows is stored, read back, edited and deleted through the pages."""

    def test_site_create_read_edit_delete(self):
        full = site_data(
            name='Bergen Hatchery', code='bh-01', lokalitetsnummer='12345',
            organisation_number='987654325', production_form='settefisk', reports_from='2026-01-01',
            max_biomass_kg='3120000.00',
            description='Smolt production',
            type='hatchery', status='maintenance', area_m2='50000.50', timezone='Europe/Oslo',
            water_capacity_m3='8000.00', established_date='2019-05-01', notes='The key is at the office.',
            country='Norway', region='Vestland', street='Kaien 1', city='Bergen', state='Vestland',
            postal_code='5003', latitude='60.391300', longitude='5.322100', altitude='12.50',
            site_manager='Kari Nordmann', contact_email='kari@example.com', contact_phone='+47 123 45 678',
        )
        # Create
        self.client.post(reverse('farm:site_create'), full)
        site = Site.objects.get()
        stored = {field: str(getattr(site, field)) for field in full}
        expected = dict(full, code='BH-01')
        self.assertEqual(stored, expected)

        # Read: the list shows it and the edit form is filled from the database
        self.assertContains(self.client.get(reverse('farm:site_list')), 'Bergen Hatchery')
        form = self.client.get(reverse('farm:site_edit', args=[site.pk])).context['form']
        self.assertEqual(form['contact_email'].value(), 'kari@example.com')
        self.assertEqual(form['version'].value(), 1)
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:site_detail', args=[site.pk]), {'ui': look})
            for label, value in (('Water capacity (m³)', '8,000 <span class="muted">Information only</span>'),
                                 ('In use since', '01.05.2019 <span class="muted">Information only</span>'),
                                 ('Notes', 'The key is at the office.')):
                with self.subTest(look=look, label=label):
                    self.assertContains(page, f'<div><dt>{label}</dt><dd>{value}</dd></div>', html=True)

        # Edit: change values and clear optional ones
        self.client.post(reverse('farm:site_edit', args=[site.pk]), dict(
            full, name='Bergen Smolt', status='active', latitude='', longitude='', altitude='',
            lokalitetsnummer='', contact_email='', organisation_number='', production_form='', reports_from='',
            max_biomass_kg='', water_capacity_m3='', established_date='', notes='',
            version='1',
        ))
        site.refresh_from_db()
        self.assertEqual((site.name, site.status, site.version), ('Bergen Smolt', 'active', 2))
        self.assertIsNone(site.latitude)
        self.assertIsNone(site.lokalitetsnummer)
        self.assertEqual(site.contact_email, '')
        self.assertEqual((site.organisation_number, site.production_form, site.reports_from, site.max_biomass_kg),
                         ('', '', None, None))
        self.assertEqual((site.water_capacity_m3, site.established_date, site.notes), (None, None, ''))

        # Delete
        delete_confirmed(self.client, reverse('farm:site_delete', args=[site.pk]))
        self.assertFalse(Site.objects.exists())
        self.assertEqual(list(self.client.get(reverse('farm:site_list')).context['objects']), [])
        self.assertTrue(Site.all_objects.get(pk=site.pk).is_deleted)

    def test_the_organisation_number_is_nine_digits_typed_with_or_without_spaces(self):
        self.client.post(reverse('farm:site_create'), site_data(organisation_number='987 654 325'))
        self.assertEqual(Site.objects.get().organisation_number, '987654325')
        for typed in ('98765432', '9876543250', '98765432A', 'NO987654325MVA'):
            response = self.client.post(reverse('farm:site_create'), site_data(name='Other', code='OT',
                                                                               organisation_number=typed))
            self.assertEqual(response.status_code, 200, typed)
            self.assertIn('organisation_number', response.context['form'].errors, typed)
        self.assertEqual(Site.objects.count(), 1)

    def test_an_area_and_a_water_capacity_are_above_zero_or_left_empty(self):
        for name in ('area_m2', 'water_capacity_m3'):
            for typed in ('0', '-5'):
                with self.subTest(field=name, typed=typed):
                    form = self.client.post(reverse('farm:site_create'), site_data(**{name: typed})).context['form']
                    self.assertEqual(form.errors, {name: ['Give a number above 0, or leave it empty.']})

    def test_what_came_with_the_source_and_no_page_shows_is_kept(self):
        kept = {'is_active': True, 'facilities': {'a': 1}, 'settings': {'b': 2}, 'metadata': {'c': 3}}
        site = self.make_site(name='Bergen', code='BH', **kept)
        self.assertFalse(set(SiteForm().fields) & set(kept))
        self.client.post(reverse('farm:site_edit', args=[site.pk]), site_data(name='Bergen 2', code='bh', version='1'))
        site.refresh_from_db()
        self.assertEqual((site.name, {name: getattr(site, name) for name in kept}), ('Bergen 2', kept))

    def test_the_database_holds_the_organisation_number_and_the_production_form(self):
        for fields in ({'organisation_number': '12345'}, {'production_form': 'hatchery'}):
            with self.subTest(fields), self.assertRaises(IntegrityError), transaction.atomic():
                self.make_site(**fields)

    def test_a_site_keeps_as_many_contacts_as_the_list_takes(self):
        """The list had no limit of its own, so a request decided how many rows were built (core.formsets)."""
        site = self.make_site()
        url = reverse('farm:site_contacts', args=[site.pk])
        people = [{'name': f'Person {number}', 'role': 'Shift', 'is_primary': number == 0} for number in range(MAX_CONTACTS + 1)]
        self.assertEqual(self.client.post(url, contacts_data(people[:-1], record=site)).status_code, 302)
        self.assertEqual(site.contacts.count(), MAX_CONTACTS)
        site.refresh_from_db()
        refused = self.client.post(url, contacts_data(people, record=site))
        self.assertContains(refused, f'This list has at most {MAX_CONTACTS} rows.')
        self.assertContains(refused, f'Person {MAX_CONTACTS}')
        self.assertEqual(site.contacts.count(), MAX_CONTACTS)

    def test_contact_create_read_edit_delete(self):
        site = self.make_site()
        url = reverse('farm:site_contacts', args=[site.pk])
        # Create
        self.client.post(url, contacts_data([
            {'name': 'Kari', 'role': 'Manager', 'email': 'kari@example.com', 'phone': '+47 1', 'is_primary': True},
        ], record=site))
        kari = site.contacts.get()
        self.assertEqual((kari.name, kari.role, kari.email, kari.phone, kari.is_primary, kari.created_by),
                         ('Kari', 'Manager', 'kari@example.com', '+47 1', True, self.user))
        # Read: the edit page lists the stored contact
        page = self.client.get(reverse('farm:site_edit', args=[site.pk]))
        self.assertEqual(page.context['contacts'].forms[0]['email'].value(), 'kari@example.com')
        # Edit
        self.client.post(url, contacts_data([
            {'id': str(kari.pk), 'name': 'Kari N.', 'role': 'Vet', 'email': '', 'phone': '', 'is_primary': False},
        ], initial=1, record=site))
        self.assertEqual(list(site.contacts.values_list('name', 'role', 'email', 'is_primary')),
                         [('Kari N.', 'Vet', '', False)])
        # Delete
        edited = site.contacts.get()
        self.client.post(url, contacts_data([{'id': str(edited.pk), 'name': 'Kari N.', 'DELETE': True}], initial=1,
                                            record=site))
        self.assertFalse(site.contacts.exists())


class SiteAuditTests(SiteTestCase):
    def log(self):
        return list(AuditLog.objects.order_by('created_at').values_list('action', 'user_name', 'changes'))

    def test_create_edit_contacts_and_delete_are_logged_with_old_and_new_values(self):
        self.client.post(reverse('farm:site_create'), site_data(name='Bergen', code='bh', area_m2='100'))
        site = Site.objects.get()
        self.client.post(reverse('farm:site_edit', args=[site.pk]),
                         site_data(name='Bergen', code='bh', area_m2='250', status='maintenance', version='1'))
        self.client.post(reverse('farm:site_contacts', args=[site.pk]),
                         contacts_data([{'name': 'Kari', 'role': 'Vet', 'is_primary': True}], record=site))
        delete_confirmed(self.client, reverse('farm:site_delete', args=[site.pk]))

        created, edited, contacts, deleted = self.log()
        self.assertEqual(created[:2], ('create', 'ali'))
        self.assertEqual(created[2]['Site code'], [None, 'BH'])
        self.assertEqual(created[2]['Total area (m²)'], [None, '100.00'])
        self.assertEqual(edited, ('update', 'ali', {
            'Total area (m²)': ['100.00', '250.00'], 'Status': [message('Active'), message('Under maintenance')],
        }))
        self.assertEqual(contacts, ('update', 'ali', {'Contacts': [None, [['Kari (Vet, primary)']]]}))
        self.assertEqual(deleted, ('delete', 'ali', {}))

    def test_saving_without_changes_logs_nothing(self):
        site = self.make_site(name='Same', code='SM', area_m2='100.00', latitude='60.391300', longitude='5.322100',
                              timezone='Europe/Oslo')
        # Same values typed differently (100 vs 100.00) are not a change.
        self.client.post(reverse('farm:site_edit', args=[site.pk]), site_data(
            name='Same', code='SM', country='', region='', area_m2='100', latitude='60.3913', longitude='5.3221',
            version='1',
        ))
        self.assertEqual(self.log(), [])

    def test_history_tab_shows_the_site_changes(self):
        self.client.post(reverse('farm:site_create'), site_data(name='Bergen', code='bh'))
        site = Site.objects.get()
        response = self.client.get(reverse('farm:site_edit', args=[site.pk]))
        self.assertEqual([entry.action for entry in response.context['history']], ['create'])
        self.assertContains(response, 'data-panel="history"')


class SitePermissionTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name='Site A', code='SA')
        self.user = get_user_model().objects.create_user('ola', 'ola@example.com', 'eski-sifre-123')
        self.client.force_login(self.user)

    def test_without_view_permission_the_tab_is_closed_and_not_in_the_menu(self):
        self.assertEqual(self.client.get(reverse('farm:site_list')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('home')), reverse('farm:site_list'))

    def test_read_only_role_sees_the_list_but_cannot_change_anything(self):
        self.user.groups.add(role('Viewer', 'view_site'))
        response = self.client.get(reverse('farm:site_list'))
        self.assertContains(response, 'Site A')
        self.assertNotContains(response, reverse('farm:site_create'))
        self.assertNotContains(response, reverse('farm:site_edit', args=[self.site.pk]) + '"')      # its read page's begins the same
        self.assertNotContains(response, reverse('farm:site_delete', args=[self.site.pk]))
        for url in (reverse('farm:site_create'), reverse('farm:site_edit', args=[self.site.pk]),
                    reverse('farm:site_delete', args=[self.site.pk]),
                    reverse('farm:site_contacts', args=[self.site.pk])):
            self.assertEqual(self.client.post(url, site_data()).status_code, 403, url)
        self.site.refresh_from_db()
        self.assertFalse(self.site.is_deleted)

    def test_each_action_needs_its_own_permission(self):
        self.user.groups.add(role('Editor', 'view_site', 'change_site'))
        self.assertEqual(self.client.get(reverse('farm:site_edit', args=[self.site.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('farm:site_create')).status_code, 403)
        self.assertEqual(delete_confirmed(self.client,
                                          reverse('farm:site_delete', args=[self.site.pk])).status_code, 403)

    def test_platform_admin_can_do_everything(self):
        admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'eski-sifre-123')
        self.client.force_login(admin)
        delete_confirmed(self.client, reverse('farm:site_delete', args=[self.site.pk]))
        self.assertFalse(Site.objects.exists())


class SiteModalTests(SiteTestCase):
    def test_opened_in_the_dialog_the_form_renders_without_the_console(self):
        response = self.client.get(reverse('farm:site_create'), headers={'X-Modal': '1'})
        self.assertContains(response, 'class="modal-head"')
        self.assertNotContains(response, 'id="rail"')

    def test_saving_in_the_dialog_tells_it_where_to_go(self):
        response = self.client.post(reverse('farm:site_create'), site_data(), headers={'X-Modal': '1'})
        site = Site.objects.get()
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response['X-Modal-Load'], reverse('farm:site_edit', args=[site.pk]))
        response = delete_confirmed(self.client, reverse('farm:site_delete', args=[site.pk]), headers={'X-Modal': '1'})
        self.assertEqual(response['X-Modal-Redirect'], reverse('farm:site_list'))

    def test_errors_come_back_into_the_dialog(self):
        response = self.client.post(reverse('farm:site_create'), site_data(name=''), headers={'X-Modal': '1'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="modal-head"')
        self.assertTrue(response.context['form'].errors)


class SiteAccessTests(TestCase):
    def test_site_pages_need_sign_in(self):
        response = self.client.get(reverse('farm:site_list'))
        self.assertRedirects(response, reverse('login') + '?next=' + reverse('farm:site_list'))


class SiteCreateTests(SiteTestCase):
    def test_create_uppercases_code_and_records_author(self):
        response = self.client.post(reverse('farm:site_create'), site_data())
        site = Site.objects.get()
        self.assertRedirects(response, reverse('farm:site_edit', args=[site.pk]))
        self.assertEqual(site.code, 'MPS-001')
        self.assertEqual(site.created_by, self.user)
        self.assertEqual(site.version, 1)
        self.assertEqual(site.timezone, 'Europe/Oslo')

    def test_name_and_code_are_required_and_code_needs_two_characters(self):
        response = self.client.post(reverse('farm:site_create'), site_data(name=' ', code='x'))
        form = response.context['form']
        self.assertIn('name', form.errors)
        self.assertEqual(form.errors['code'], ['Code must be at least 2 characters.'])
        self.assertFalse(Site.objects.exists())

    def test_duplicate_code_and_name_rejected_among_live_sites(self):
        self.make_site(name='Main Production Site', code='MPS-001')
        response = self.client.post(reverse('farm:site_create'), site_data())
        form = response.context['form']
        self.assertEqual(form.errors['code'], ['Another site already uses this code.'])
        self.assertEqual(form.errors['name'], ['Another site already uses this name.'])
        self.assertEqual(Site.objects.count(), 1)

    def test_a_name_in_other_capitals_is_the_same_name(self):
        """FAC-11: "Main production site" was saved beside "Main Production Site"."""
        self.make_site(name='main production SITE', code='OTHER')
        form = self.client.post(reverse('farm:site_create'), site_data()).context['form']
        self.assertEqual(form.errors, {'name': ['Another site already uses this name.']})
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_site(name='Main Production Site', code='MPS-001')

    def test_a_clash_only_the_database_catches_is_told_on_the_form(self):
        # Two people creating the same site at once both pass the form's checks; the second save is refused by
        # the database's constraint and comes back as the form's error, not a server error (OUR-23).
        from unittest import mock

        from core.crud import TabbedForm
        self.make_site(name='Other', code='MPS-001')
        with mock.patch.object(TabbedForm, '_check_conditional_constraints'):
            response = self.client.post(reverse('farm:site_create'), site_data())
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.context['form'].errors['code'], ['Another site already uses this code.'])
        self.assertEqual(Site.objects.count(), 1)

    def test_deleted_site_frees_its_code_and_name(self):
        self.make_site(name='Main Production Site', code='MPS-001').soft_delete(self.user)
        self.client.post(reverse('farm:site_create'), site_data())
        self.assertEqual(Site.objects.count(), 1)
        self.assertEqual(Site.all_objects.count(), 2)

    def test_lokalitetsnummer_must_be_five_digits_and_unique(self):
        response = self.client.post(reverse('farm:site_create'), site_data(lokalitetsnummer='9999'))
        self.assertIn('lokalitetsnummer', response.context['form'].errors)
        self.make_site(lokalitetsnummer=12345)
        response = self.client.post(reverse('farm:site_create'), site_data(lokalitetsnummer='12345'))
        self.assertEqual(response.context['form'].errors['lokalitetsnummer'],
                         ['Another site already uses this lokalitetsnummer.'])

    def test_sea_cage_needs_coordinates(self):
        response = self.client.post(reverse('farm:site_create'), site_data(type='sea_cage'))
        form = response.context['form']
        self.assertEqual(form.errors['latitude'], ['Latitude is required for a sea cage.'])
        self.assertEqual(form.errors['longitude'], ['Longitude is required for a sea cage.'])
        self.client.post(reverse('farm:site_create'), site_data(type='sea_cage', latitude='60.3913', longitude='5.3221'))
        self.assertEqual(Site.objects.get().type, 'sea_cage')

    def test_coordinates_come_in_pairs_and_stay_in_range(self):
        response = self.client.post(reverse('farm:site_create'), site_data(latitude='60.1'))
        self.assertEqual(response.context['form'].errors['longitude'],
                         ['Latitude and longitude must be provided together.'])
        response = self.client.post(reverse('farm:site_create'), site_data(latitude='91', longitude='5'))
        self.assertIn('latitude', response.context['form'].errors)

    def test_the_altitude_is_a_place_where_fish_are_kept(self):
        """F-089: the altitude sets the pressure the oxygen's saturation is worked out with; a slip (a minus sign, two
        zeros too many) would inflate a sensor's mg/L or stop the pages, so it is held to sea level .. 5000 m (owner: no
        site lies below sea level that matters; a minus sign is a slip, and 10 m change the pressure by about 0.1 %)."""
        for typed in ('-1', '-0.5', '-430', '5001', '50000', '-5000'):
            with self.subTest(altitude=typed):
                response = self.client.post(reverse('farm:site_create'), site_data(altitude=typed))
                self.assertEqual(response.context['form'].errors['altitude'],
                                 ['Between 0 and 5000 m: sea level to the highest farms.'])
        self.assertFalse(Site.objects.exists())
        for number, typed in enumerate(('0', '5000', '12.5')):
            self.client.post(reverse('farm:site_create'), site_data(altitude=typed, code=f'S{number}X',
                                                                     name=f'Site {number}'))
        self.assertEqual(sorted(Site.objects.values_list('altitude', flat=True)), [0, Decimal('12.5'), 5000])

    def test_errors_mark_their_tab(self):
        response = self.client.post(reverse('farm:site_create'), site_data(type='sea_cage'))
        tabs = {tab['key']: tab['has_errors'] for tab in response.context['form'].tab_list()}
        self.assertEqual(tabs, {'basic': False, 'location': True, 'contact': False, 'reports': False})


class SiteTimeZoneTests(SiteTestCase):
    """A site's day and clock are read in its time zone (farm.models.zone_of): every site has one, stored and shown, so
    none runs on UTC unseen. A site made without one is given the company's (settings.COMPANY_TIME_ZONE, from the
    environment, Europe/Oslo by default), never the server's UTC."""

    def test_a_site_made_without_a_time_zone_is_given_the_companys_never_the_servers_utc(self):
        self.assertEqual(settings.TIME_ZONE, 'UTC')                        # the server's clock is not the company's
        self.assertEqual(self.make_site().timezone, 'Europe/Oslo')
        with override_settings(COMPANY_TIME_ZONE='Europe/Istanbul'):
            self.assertEqual(self.make_site(name='Site B', code='SB').timezone, 'Europe/Istanbul')

    def test_the_database_refuses_a_site_without_a_time_zone(self):
        site = self.make_site(timezone='Europe/Oslo')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Site.objects.filter(pk=site.pk).update(timezone='')

    def test_the_form_asks_for_a_time_zone_and_offers_the_companys_first(self):
        response = self.client.post(reverse('farm:site_create'), site_data(timezone=''))
        self.assertEqual(response.context['form'].errors['timezone'], ['This field is required.'])
        self.assertFalse(Site.objects.exists())
        with override_settings(COMPANY_TIME_ZONE='Europe/Istanbul'):
            form = self.client.get(reverse('farm:site_create')).context['form']
        self.assertNotIn('', [value for value, _ in form.fields['timezone'].choices])
        self.assertEqual(form['timezone'].value(), 'Europe/Istanbul')


class SiteDatabaseConstraintTests(SiteTestCase):
    def test_database_rejects_sea_cage_without_coordinates(self):
        with self.assertRaises(IntegrityError):
            self.make_site(type='sea_cage')

    def test_database_rejects_two_primary_contacts(self):
        site = self.make_site()
        SiteContact.objects.create(site=site, name='A', is_primary=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            SiteContact.objects.create(site=site, name='B', is_primary=True)


class SiteListTests(SiteTestCase):
    def test_list_searches_name_code_and_region_and_hides_deleted(self):
        self.make_site(name='Bergen Hatchery', code='BH', region='Vestland')
        self.make_site(name='Tromsø Smolt', code='TS', region='Troms')
        self.make_site(name='Old Site', code='OS').soft_delete(self.user)

        names = lambda response: [site.name for site in response.context['objects']]
        self.assertEqual(names(self.client.get(reverse('farm:site_list'))), ['Bergen Hatchery', 'Tromsø Smolt'])
        self.assertEqual(names(self.client.get(reverse('farm:site_list'), {'q': 'troms'})), ['Tromsø Smolt'])
        self.assertEqual(names(self.client.get(reverse('farm:site_list'), {'q': 'bh'})), ['Bergen Hatchery'])

    def test_empty_list_invites_to_add_a_site(self):
        self.assertContains(self.client.get(reverse('farm:site_list')), 'No sites yet')

    def test_rail_marks_sites_as_current(self):
        response = self.client.get(reverse('farm:site_list'))
        self.assertContains(response, f'href="{reverse("farm:site_list")}" title="Sites" aria-current="page"')


class SiteEditTests(SiteTestCase):
    def test_edit_saves_and_bumps_version(self):
        site = self.make_site()
        self.client.post(reverse('farm:site_edit', args=[site.pk]), site_data(name='Renamed', code='sa', version='1'))
        site.refresh_from_db()
        self.assertEqual((site.name, site.code, site.version, site.updated_by), ('Renamed', 'SA', 2, self.user))

    def test_stale_version_is_refused(self):
        site = self.make_site()
        Site.objects.filter(pk=site.pk).update(version=2, name='Changed elsewhere')
        response = self.client.post(reverse('farm:site_edit', args=[site.pk]),
                                    site_data(name='Mine', code='SA', version='1'), follow=True)
        self.assertContains(response, 'Someone else changed this site')
        site.refresh_from_db()
        self.assertEqual(site.name, 'Changed elsewhere')

    def test_what_was_entered_over_someone_elses_change_is_said_not_lost(self):
        """The form comes back as it is stored now; what the person had typed stands in the message, in their words, and of it
        only what is not stored: of the record's form, and of a list of it (a row typed anew, one changed, one removed)."""
        site = self.make_site()
        SiteContact.objects.create(site=site, name='Kari Test', phone='111')
        SiteContact.objects.create(site=site, name='Ola Test', phone='222')
        Site.objects.filter(pk=site.pk).update(version=2, name='Changed elsewhere')
        url = reverse('farm:site_edit', args=[site.pk])
        page = self.client.post(url, site_data(name='Mine', code='SA', version='1', notes='Gate <4> sticks'), follow=True)
        self.assertEqual([str(each) for each in page.context['messages']], [
            'Someone else changed this site while you were editing it. The form now shows their version; make your changes '
            'again. What you had entered is not saved: Site name: Mine; Notes: Gate <4> sticks; Country: Norway; '
            'Region: Vestland'])
        self.assertContains(page, 'Gate &lt;4&gt; sticks')
        kari, ola = SiteContact.objects.order_by('name')
        sent = {'version': '1', 'contacts-TOTAL_FORMS': '3', 'contacts-INITIAL_FORMS': '2',
                'contacts-0-id': str(kari.pk), 'contacts-0-name': 'Kari Test', 'contacts-0-phone': '333',
                'contacts-1-id': str(ola.pk), 'contacts-1-name': 'Ola Test', 'contacts-1-phone': '222', 'contacts-1-DELETE': 'on',
                'contacts-2-name': 'Per Test', 'contacts-2-phone': '444'}
        page = self.client.post(reverse('farm:site_contacts', args=[site.pk]), sent, follow=True)
        [said] = [str(each) for each in page.context['messages']]
        self.assertTrue(said.startswith('Someone else changed this site while you were editing it.'), said)
        self.assertTrue(said.endswith('What you had entered is not saved: Phone: 333; Remove: Ola Test; Name: Per Test; Phone: 444'), said)
        self.assertEqual(sorted(site.contacts.values_list('phone', flat=True)), ['111', '222'])

    def test_a_closing_day_is_never_dropped_without_a_word(self):
        """FAC-2: "Closed from" on an active site was saved as nothing, and one emptied on a closed site stayed, both with
        "saved". Each is refused with what to do; a site reopened posts its old day, and is saved without one."""
        site = self.make_site()
        url = reverse('farm:site_edit', args=[site.pk])

        def edit(**changes):
            site.refresh_from_db()
            answer = self.client.post(url, site_data(name='Site A', code='SA', version=str(site.version), **changes))
            site.refresh_from_db()
            errors = answer.context['form'].errors.get('closed_on') if answer.status_code == 200 else None
            return errors, site.status, site.closed_on and site.closed_on.isoformat()
        self.assertEqual(edit(closed_on='2027-03-31'),
                         (['Set the status to Closed; the site stays open until that day.'], 'active', None))
        self.assertEqual(edit(status='closed', closed_on='2027-03-31'), (None, 'closed', '2027-03-31'))
        self.assertEqual(edit(status='closed', closed_on=''),
                         (['A closed site keeps its day: change it, or reopen the site.'], 'closed', '2027-03-31'))
        self.assertEqual(edit(status='closed', closed_on='2027-04-30'), (None, 'closed', '2027-04-30'))
        self.assertEqual(edit(status='active', closed_on='2027-04-30'), (None, 'active', None))
        self.assertEqual(edit(status='active', closed_on=''), (None, 'active', None))

    def test_deleted_site_cannot_be_opened(self):
        site = self.make_site()
        site.soft_delete(self.user)
        self.assertEqual(self.client.get(reverse('farm:site_edit', args=[site.pk])).status_code, 404)

    def deleted_while_saving(self, site, url, data):
        """Posts `data` to `url` with `site` deleted between the form's check and the save's lock (F-009)."""
        from unittest import mock

        from django.forms import BaseFormSet

        from core.crud import TabbedForm

        def deleted_after(check):
            def checked(form):
                valid = check(form)
                Site.objects.filter(pk=site.pk).update(is_deleted=True)
                return valid
            return checked
        with (mock.patch.object(TabbedForm, 'is_valid', deleted_after(TabbedForm.is_valid)),
              mock.patch.object(BaseFormSet, 'is_valid', deleted_after(BaseFormSet.is_valid))):
            return self.client.post(url, data)

    def test_a_site_deleted_while_it_was_saved_is_not_found(self):
        site = self.make_site()
        response = self.deleted_while_saving(site, reverse('farm:site_edit', args=[site.pk]),
                                             site_data(name='Renamed', code='SA', version='1'))
        self.assertEqual(response.status_code, 404)
        site = self.make_site(name='Site B', code='SB')
        response = self.deleted_while_saving(site, reverse('farm:site_contacts', args=[site.pk]),
                                             contacts_data([{'name': 'Kari', 'is_primary': True}], record=site))
        self.assertEqual(response.status_code, 404)

    def test_a_clash_only_the_database_catches_is_told_on_the_edit_form(self):
        # F-034: two people giving two sites the same code at once both pass the form's checks.
        from unittest import mock

        from core.crud import TabbedForm
        self.make_site(name='Other', code='MPS-001')
        site = self.make_site()
        with mock.patch.object(TabbedForm, '_check_conditional_constraints'):
            response = self.client.post(reverse('farm:site_edit', args=[site.pk]), site_data(version='1'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form'].errors['code'], ['Another site already uses this code.'])
        site.refresh_from_db()
        self.assertEqual(site.code, 'SA')


class SiteContactTests(SiteTestCase):
    def setUp(self):
        super().setUp()
        self.site = self.make_site()
        self.url = reverse('farm:site_contacts', args=[self.site.pk])

    def test_save_contacts_with_one_primary(self):
        self.client.post(self.url, contacts_data([
            {'name': 'Kari', 'role': 'Manager', 'email': 'kari@example.com', 'is_primary': True},
            {'name': 'Ola', 'phone': '+47 123 45 678'},
        ], record=self.site))
        contacts = list(self.site.contacts.values_list('name', 'is_primary'))
        self.assertEqual(contacts, [('Kari', True), ('Ola', False)])

    def test_two_primaries_are_rejected(self):
        response = self.client.post(self.url, contacts_data([
            {'name': 'Kari', 'is_primary': True}, {'name': 'Ola', 'is_primary': True},
        ], record=self.site))
        self.assertContains(response, 'Only one contact can be the primary contact; 2 are marked.')
        self.assertFalse(self.site.contacts.exists())

    def test_primary_moves_and_removed_rows_go(self):
        kari = SiteContact.objects.create(site=self.site, name='Kari', is_primary=True)
        ola = SiteContact.objects.create(site=self.site, name='Ola')
        per = SiteContact.objects.create(site=self.site, name='Per')
        self.client.post(self.url, contacts_data([
            {'id': str(kari.pk), 'name': 'Kari', 'is_primary': False},
            {'id': str(ola.pk), 'name': 'Ola', 'is_primary': True},
            {'id': str(per.pk), 'name': 'Per', 'DELETE': True},
        ], initial=3, record=self.site))
        contacts = list(self.site.contacts.values_list('name', 'is_primary'))
        self.assertEqual(contacts, [('Ola', True), ('Kari', False)])

    def test_blank_name_is_rejected(self):
        response = self.client.post(self.url, contacts_data([{'name': '', 'role': 'Vet'}], record=self.site))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['open_tab'], 'contact')
        self.assertFalse(self.site.contacts.exists())


class SiteDeleteTests(SiteTestCase):
    def test_delete_asks_first_then_soft_deletes(self):
        site = self.make_site()
        self.assertContains(self.client.get(reverse('farm:site_delete', args=[site.pk])), 'Delete “Site A (SA)”?')
        response = delete_confirmed(self.client, reverse('farm:site_delete', args=[site.pk]))
        self.assertRedirects(response, reverse('farm:site_list'))
        site = Site.all_objects.get(pk=site.pk)
        self.assertTrue(site.is_deleted)
        self.assertEqual(site.deleted_by, self.user)
        self.assertIsNotNone(site.deleted_at)


class SiteAltitudeTests(SiteTestCase):
    """F-089: the database holds the altitude's range as the form does, and a calculator takes any site altitude."""

    def test_the_database_refuses_an_altitude_off_the_range(self):
        for number, altitude in enumerate((-1, Decimal('-0.01'), 5001, 50000)):
            with self.subTest(altitude=altitude), self.assertRaisesMessage(IntegrityError, 'chk_sites_altitude_range'), \
                    transaction.atomic():
                self.make_site(altitude=altitude, code=f'A{number}X', name=f'Site {number}')
        self.assertEqual(self.make_site(altitude=0).altitude, 0)

    def test_a_site_at_sea_level_gives_the_calculator_its_altitude(self):
        from ..water import calculation
        from .test_stock import make_unit
        from ..models import ProductionDepartment
        site = self.make_site(altitude=0)
        hall = ProductionDepartment.objects.create(site=site, name='Hall A', code='HA')
        offers = calculation.offers(make_unit('T-01', hall))
        self.assertEqual(offers['altitude_m'].value, 0)

    def test_the_calculators_altitude_has_the_same_range(self):
        from django.core.exceptions import ValidationError
        from ..forms.water import CalculatorForm
        field = CalculatorForm.base_fields['altitude_m']
        for typed in ('-1', '5001'):
            with self.subTest(altitude=typed), self.assertRaises(ValidationError):
                field.clean(typed)
        self.assertEqual(field.clean('0'), 0)
