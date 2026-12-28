"""A Norwegian organisation number is asked with its check digit (LAW-24), in one place (farm/organisation.py) for a site and
for a supplier: every report of a site carries its number, a planned slaughter the operator's. 971203420 and 985399077 are the
two authorities' own; the others are invented."""
from django.test import SimpleTestCase
from django.urls import reverse

from farm import organisation
from farm.models import Site, Supplier

from .test_sites import SiteTestCase, site_data
from .test_suppliers import SupplierTestCase

WRONG = ('923609017', '987654321', '000000000', '912345678', '723456785')


class RuleTests(SimpleTestCase):
    def test_the_check_digit_and_the_first_digit(self):
        for number in ('971203420', '985399077', '810034882', organisation.EXAMPLE):
            self.assertTrue(organisation.fits(number), number)
        for number in WRONG:
            self.assertFalse(organisation.fits(number), number)
        # one wrong digit is always found, whichever it is
        for place in range(9):
            for digit in '0123456789':
                other = organisation.EXAMPLE[:place] + digit + organisation.EXAMPLE[place + 1:]
                self.assertEqual(organisation.fits(other), other == organisation.EXAMPLE, other)

    def test_the_number_in_what_is_typed(self):
        for text, number in (('987654325', '987654325'), ('NO987654325MVA', '987654325'), ('NO987654325', '987654325'),
                             ('987654325MVA', '987654325'), ('98765432', None), ('DE987654325', None), ('', None), (None, None)):
            self.assertEqual(organisation.nine_digits(text), number, text)

    def test_every_example_a_form_shows_is_a_number_that_fits(self):
        import re

        from farm.forms.site import SiteForm
        from farm.forms.supplier import SupplierForm
        from farm.models.supplier import ORGANISATION_NUMBER_MESSAGE
        shown = [ORGANISATION_NUMBER_MESSAGE]
        for form in (SiteForm, SupplierForm):
            shown += [form._meta.help_texts['organisation_number'],
                      form._meta.widgets['organisation_number'].attrs['placeholder']]
        found = [number.replace(' ', '') for text in shown for number in re.findall(r'\d{3} ?\d{3} ?\d{3}', str(text))]
        self.assertGreaterEqual(len(found), 5)
        self.assertEqual([number for number in found if not organisation.fits(number)], [])


class SiteTests(SiteTestCase):
    def test_a_number_nobody_has_is_refused_on_its_field_with_what_to_do(self):
        for typed in WRONG:
            refused = self.client.post(reverse('farm:site_create'), site_data(organisation_number=typed))
            said, = refused.context['form'].errors['organisation_number']
            self.assertIn(f'{typed} is not a Norwegian organisation number', said)
            self.assertIn('brreg.no', said)
        self.assertFalse(Site.objects.exists())

    def test_one_stored_before_is_kept_shown_and_asked_at_the_next_edit(self):
        site = self.make_site(organisation_number='923609017')
        edit = reverse('farm:site_edit', args=[site.pk])
        self.assertEqual(self.client.get(edit).context['form']['organisation_number'].value(), '923609017')
        fields = {'name': site.name, 'code': site.code, 'version': '1'}
        refused = self.client.post(edit, site_data(**fields, organisation_number='923609017'))
        self.assertIn('organisation_number', refused.context['form'].errors)
        site.refresh_from_db()
        self.assertEqual(site.organisation_number, '923609017')
        self.client.post(edit, site_data(**fields, organisation_number='923 609 016'))
        site.refresh_from_db()
        self.assertEqual(site.organisation_number, '923609016')


class SupplierTests(SupplierTestCase):
    def test_a_norwegian_companys_number_is_asked_and_a_foreign_ones_is_not(self):
        for typed, country in (('923609017', ''), ('923609017', 'Norge'), ('NO923609017MVA', 'Sweden')):
            errors = self.errors(self.create(organisation_number=typed, country=country))
            self.assertIn('923609017 is not a Norwegian organisation number', errors['organisation_number'][0])
        self.assertIn('another country', self.errors(self.create(organisation_number='923609017'))['organisation_number'][1])
        self.create(organisation_number='923609017', country='Portugal')
        self.assertEqual(Supplier.objects.get().organisation_number, '923609017')
