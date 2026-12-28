"""What a batch says of itself (its supplier, the supplier's batch number, its strain, name, year class, …), read by who may
read the stock and put right after the stocking by who may record it (farm/stock/services.py `correct_batch`, the dialog
of the Production units drawer): who may, what is refused, the activity log, and the batch's
version a filed report is compared by, each checked against the stored rows."""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse

from core.audit import message
from core.models import AuditLog

from ..models import Batch, Supplier
from ..stock import services
from .helpers import make_species, role
from .test_stock import StockTestCase


def setUpModule():
    call_command('compile_catalogs', verbosity=0)


class BatchDetailsTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.supplier = Supplier.objects.create(name='Smolt Sales AS', code='SMS', supplies=['live_fish'])
        self.bought = self.stock(origin='purchased', supplier=self.supplier)     # no year class, no provenance
        self.own = self.stock(self.t2)                                           # the own hatchery's: farmed
        self.url = reverse('farm:stock_batch', args=[self.bought.pk]) + f'?unit={self.t1.pk}'

    def test_a_bought_batch_gets_its_year_class_and_provenance_and_it_is_logged_with_a_new_version(self):
        self.assertEqual((self.bought.year_class, self.bought.provenance), (None, ''))
        form = self.client.get(self.url, headers={'X-Modal': '1'})
        self.assertContains(form, 'Batch details: ' + self.bought.code)
        response = self.client.post(self.url, {'version': form.context['form']['version'].value(),
                                               'year_class': '2025', 'provenance': 'wild_caught'},
                                    headers={'X-Modal': '1'})
        self.assertEqual(response.status_code, 204)
        stored = Batch.objects.get(pk=self.bought.pk)
        self.assertEqual((stored.year_class, stored.provenance, stored.version, stored.updated_by),
                         (2025, 'wild_caught', self.bought.version + 1, self.user))
        entry = AuditLog.objects.get(entity_type='batch', action='update')
        self.assertEqual(entry.changes, {'Year class': [None, '2025'],
                                         'Farmed or wild-caught': [None, message('Wild-caught')]})
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(page, 'Year class 2025')

    def test_nothing_changed_writes_nothing(self):
        services.correct_batch(self.user, batch=self.bought, year_class=2025, provenance='farmed')
        version = Batch.objects.get(pk=self.bought.pk).version
        services.correct_batch(self.user, batch=self.bought, year_class=2025, provenance='farmed')
        self.assertEqual(Batch.objects.get(pk=self.bought.pk).version, version)
        self.assertEqual(AuditLog.objects.filter(entity_type='batch', action='update').count(), 1)

    def test_the_own_hatcherys_fish_are_farmed_whatever_is_given_and_the_year_can_be_cleared(self):
        errors = self.refused(services.correct_batch, self.user, batch=self.own, year_class=2025,
                              provenance='wild_caught')
        self.assertEqual(errors['provenance'], ['Fish of the own hatchery are farmed, fish caught in the wild '
                                                'wild-caught.'])
        services.correct_batch(self.user, batch=self.own, year_class=2025, provenance='')
        self.assertEqual(Batch.objects.get(pk=self.own.pk).provenance, 'farmed')
        services.correct_batch(self.user, batch=self.own, year_class=None, provenance='')
        self.assertIsNone(Batch.objects.get(pk=self.own.pk).year_class)

    def test_a_bought_cleaner_fish_must_say_farmed_or_wild_caught(self):
        lump = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', local_name='Rognkjeks', freshwater=False,
                            cleaner_fish_type='lumpfish')
        Batch.objects.filter(pk=self.bought.pk).update(species=lump)
        errors = self.refused(services.correct_batch, self.user, batch=Batch.objects.get(pk=self.bought.pk),
                              year_class=2025, provenance='')
        self.assertEqual(errors['provenance'], ['Farmed or wild-caught? The cleaner-fish report asks it of every '
                                                'cleaner fish.'])

    def test_the_dialog_refuses_a_year_out_of_range_and_a_voided_batch_has_none(self):
        response = self.client.post(self.url, {'year_class': '1900', 'provenance': 'farmed'},
                                    headers={'X-Modal': '1'})
        self.assertEqual(response.status_code, 422)
        self.assertTrue(response.context['form'].errors['year_class'])
        self.assertIsNone(Batch.objects.get(pk=self.bought.pk).year_class)
        services.void(self.user, self.bought.movements.get().operation, 'Entered by mistake')
        with self.assertRaises(ValidationError):
            services.correct_batch(self.user, batch=self.bought, year_class=2025, provenance='farmed')
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_a_correction_made_by_someone_else_since_is_not_written_over(self):
        """Audit STK-8: two dialogs opened at once, 2026 with farmed and then 2024 without: the second write took the
        provenance away and nobody was told."""
        def post(version, **values):
            return self.client.post(self.url, {'version': version, **values}, headers={'X-Modal': '1'})
        opened = self.client.get(self.url, headers={'X-Modal': '1'}).context['form']['version'].value()
        saved = f"{reverse('farm:production_units')}?unit={self.t1.pk}"
        self.assertEqual(post(opened, year_class='2026', provenance='farmed')['X-Modal-Redirect'], saved)
        crossed = post(opened, year_class='2024', provenance='')
        self.assertEqual(crossed['X-Modal-Redirect'], self.url)
        batch = Batch.objects.get(pk=self.bought.pk)
        self.assertEqual((batch.year_class, batch.provenance), (2026, 'farmed'))
        page = self.client.get(self.url)                     # their version, and why
        self.assertContains(page, 'Someone else changed this batch while you were editing it.')
        self.assertEqual((page.context['form']['year_class'].value(), page.context['form']['version'].value()),
                         (2026, batch.version))
        # the same values sent again (a cut network) are what is stored; an address without a version saves nothing
        self.assertEqual(post(opened, year_class='2026', provenance='farmed')['X-Modal-Redirect'], saved)
        self.assertEqual(post('', year_class='2024', provenance='')['X-Modal-Redirect'], self.url)
        self.assertEqual(Batch.objects.get(pk=self.bought.pk).year_class, 2026)
        self.assertEqual(post(batch.version, year_class='2024', provenance='farmed').status_code, 204)

    def test_who_may_only_read_the_stock_reads_the_batch_and_changes_nothing(self):
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(page, reverse('farm:stock_batch', args=[self.bought.pk]))
        reader = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        reader.groups.add(role('Stock reader', 'view_stockoperation'))
        self.client.force_login(reader)
        for look in ('classic', 'next'):
            shown = self.client.get(self.url, {'unit': self.t1.pk, 'ui': look})
            self.assertContains(shown, 'Smolt Sales AS')
            self.assertNotContains(shown, 'name="supplier"')
            self.assertNotContains(shown, 'void the stocking')
        self.assertEqual(self.client.post(self.url, {'year_class': '2025'}).status_code, 403)
        self.assertIsNone(Batch.objects.get(pk=self.bought.pk).year_class)
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk})
        self.assertContains(page, reverse('farm:stock_batch', args=[self.bought.pk]))
        self.assertContains(page, 'No year class')
        self.client.force_login(get_user_model().objects.create_user('nn', 'nn@example.com', 'x'))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def sent(self, batch, **values):
        """The dialog as the page sends it: every field it drew, with `values` typed over."""
        form = self.client.get(self.address(batch), headers={'X-Modal': '1'}).context['form']
        data = {name: form[name].value() for name in form.fields}
        return self.client.post(self.address(batch), {name: '' if value is None else value
                                                      for name, value in {**data, **values}.items()},
                                headers={'X-Modal': '1'})

    def address(self, batch):
        return reverse('farm:stock_batch', args=[batch.pk]) + f'?unit={self.t1.pk}'

    def test_a_wrong_supplier_number_strain_name_and_date_are_put_right_and_logged(self):
        """XCK-6: a wrong supplier's batch number stayed for good, or cost a void of every record of the batch."""
        other = Supplier.objects.create(name='Settefisk Nord', code='SFN', supplies=['live_fish'])
        answer = self.sent(self.bought, supplier=str(other.pk), supplier_batch_ref=' 2026-118 ', strain='Strain A',
                           name='Spring smolt', expected_harvest_date=self.day(-300).isoformat(), notes='From well boat',
                           provenance='farmed')
        self.assertEqual(answer.status_code, 204)
        stored = Batch.objects.get(pk=self.bought.pk)
        self.assertEqual((stored.supplier, stored.supplier_batch_ref, stored.strain, stored.name, stored.notes,
                          stored.expected_harvest_date, stored.version),
                         (other, '2026-118', 'Strain A', 'Spring smolt', 'From well boat', self.day(-300),
                          self.bought.version + 1))
        self.assertEqual((stored.species, stored.origin, stored.input_date, stored.input_stage),
                         (self.bought.species, self.bought.origin, self.bought.input_date, self.bought.input_stage))
        changes = AuditLog.objects.get(entity_type='batch', action='update').changes
        self.assertEqual(changes['Supplier’s batch number'], [None, '2026-118'])
        self.assertEqual([str(value) for value in changes['Supplier']], ['Smolt Sales AS (SMS)', 'Settefisk Nord (SFN)'])

    def test_what_the_page_does_not_send_stays(self):
        """A dialog opened before these fields were on it, saved after: it empties nothing."""
        services.correct_batch(self.user, batch=self.bought, provenance='farmed', strain='Strain A', name='Spring smolt')
        version = Batch.objects.get(pk=self.bought.pk).version
        self.client.post(self.url, {'version': version, 'year_class': '2025', 'provenance': 'farmed'},
                         headers={'X-Modal': '1'})
        stored = Batch.objects.get(pk=self.bought.pk)
        self.assertEqual((stored.year_class, stored.strain, stored.name, stored.supplier),
                         (2025, 'Strain A', 'Spring smolt', self.supplier))

    def test_a_supplier_is_asked_of_bought_fish_only_and_the_harvest_follows_the_stocking(self):
        self.assertEqual(self.sent(self.bought, supplier='', provenance='farmed').status_code, 422)
        self.assertEqual(self.sent(self.bought, expected_harvest_date=self.day(200).isoformat()).status_code, 422)
        self.assertNotIn('supplier', self.client.get(self.address(self.own), headers={'X-Modal': '1'}).context['form'].fields)
        errors = self.refused(services.correct_batch, self.user, batch=self.own, supplier=self.supplier)
        self.assertIn('Bought fish have a supplier', str(errors))
        with self.assertRaises(TypeError):
            services.correct_batch(self.user, batch=self.own, input_date=self.day(3))
        self.assertEqual(Batch.objects.get(pk=self.bought.pk).version, self.bought.version)
