"""Two Sensors pages brought into the new look by COVERAGE.md branch 2, on THE test world (world() and sensors_world(), the
clock at MOMENT): Move device as a dialog drawn by the record-form island (sensors/dialogs.py), with each channel's
landing drawn as a table and drawn again as the device or the place changes (a draft, nothing moved), a refused move
saying why and moving nothing, a move sent moving the device; and the one page a broker credential's secret is shown on,
as a plate, saying everything its classic page says. Each in English, Norwegian and Turkish, opening no classic dialog."""
import re
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.crud import DRAFT
from core.island_props import keep, props_of
from core.pagesays import unsaid
from core.test_world import MOMENT, sensors_world, world
from core.testing import DialogPages, FrozenClock

from ..models import Binding, Credential, Device

LANGUAGES = ('en', 'nb', 'tr')


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class SensorDialogsNextTests(DialogPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        sensors_world(cls.admin)
        # a unit with no probe of its own (TT-01 has PROBE-TT01), with the sampling points a unit starts with (a unit of
        # the test world is made straight in the database, without them): its middle point takes a probe's water values
        from farm.models import Tank
        from farm.tests.helpers import point_of
        cls.unit = Tank.objects.exclude(code='TT-01').order_by('code').first()
        point_of(cls.unit)

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        # the simulated probe, out of the water, into that unit
        self.device = Device.objects.get(code='SIM-TT02')
        self.query = {'device': str(self.device.pk), 'target': f'unit:{self.unit.pk}'}

    def landing(self, props):
        """The landing table: after the fields, as the classic dialog draws it, with its title in sight (review M1)."""
        self.assertEqual([block for block in props['intro'] if block['kind'] == 'table'], [], 'nothing of it before the fields')
        table = next(block for block in props['after'] if block['kind'] == 'table')
        self.assertEqual((table['label'], table.get('caption')), ('Where each channel goes', True))
        return table

    def test_move_device_says_everything_with_each_channels_landing(self):
        props = self.assert_dialog_says_all('device-move', reverse('sensors:device_move'), self.query)
        self.assertEqual((props['submit'], props['cancel']['href']), ('Move device', reverse('sensors:device_list')))
        self.assertEqual([row['cells']['channel']['text'] for row in self.landing(props)['rows']],
                         list(self.device.channels.order_by('code').values_list('code', flat=True)))
        empty = self.assert_dialog_says_all('device-move-empty', reverse('sensors:device_move'), keep=())
        self.assertEqual([block for block in empty['intro'] + empty['after'] if block['kind'] == 'table'], [])

    def test_choosing_the_place_draws_the_landing_again_and_moves_nothing(self):
        drafted = self.client.post(f"{reverse('sensors:device_move')}?ui=next", {**self.query, 'role': 'primary',
                                                                                 DRAFT: 'target'})
        self.assertEqual(drafted.status_code, 200)
        self.assertTrue(self.landing(props_of(drafted.content.decode(), 'record-form'))['rows'])
        self.assertFalse(Binding.objects.filter(channel__device=self.device).exists())

    def test_a_refused_move_says_why_and_a_move_sent_moves_the_device(self):
        address = f"{reverse('sensors:device_move')}?ui=next"
        refused = self.client.post(address, {**self.query, 'role': 'primary', 'valid_from': ''})
        self.assertEqual(refused.status_code, 422, 'a refused move is answered as every refused dialog (review L2)')
        self.assertTrue(self.fields(refused)[1]['valid_from']['errors'])
        self.assertFalse(Binding.objects.filter(channel__device=self.device).exists())
        # the moment the dialog proposes (now on the place's clock), sent as a person sends it
        shown = self.fields(self.client.get(reverse('sensors:device_move'), {**self.query, 'ui': 'next'}))[1]
        sent = self.client.post(address, {**self.query, 'role': 'primary', 'valid_from': shown['valid_from']['widget']['value'],
                                          'note': 'Test move'})
        if sent.status_code != 302:
            form, fields = self.fields(sent)
            self.fail(f"the move was refused: {form['errors']} {[(name, field['errors']) for name, field in fields.items() if field['errors']]}")
        moved = Binding.objects.filter(channel__device=self.device, valid_to=None, note='Test move')
        self.assertEqual(moved.count(), self.device.channels.count())

    def fields(self, answer):
        form = props_of(answer.content.decode(), 'record-form')['form']
        return form, {field['name']: field for tab in form['tabs'] for fieldset in tab['fieldsets'] for field in fieldset['fields']}

    def secret_pages(self, credential, language):
        """The page shown after a credential's secret is replaced, in the classic look and the new one, each secret said as
        the same word (each rotation makes another)."""
        from core.language import save_account_language
        save_account_language(self.admin, language)
        self.client.cookies['django_language'] = language
        pages = []
        for look in ('classic', 'next'):
            credential.refresh_from_db()
            answer = self.client.post(f"{reverse('sensors:credential_rotate', args=[credential.pk])}?ui={look}",
                                      {'version': credential.version})
            self.assertEqual(answer.status_code, 200)
            self.assert_never_kept(answer, look)
            pages.append(answer.content.decode().replace(answer.context['secret'], 'TEST-SECRET'))
        return pages

    def assert_never_kept(self, answer, look):
        """A page that shows a secret is never stored by a browser or a proxy (review M3): Back or a cache never shows it
        again, in either look, whoever made it."""
        self.assertEqual((answer.get('Cache-Control'), answer.get('Pragma')), ('no-store', 'no-cache'), look)

    def test_a_new_credentials_secret_is_never_kept_in_either_look(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                made = self.client.post(f"{reverse('sensors:credential_create')}?ui={look}",
                                        {'username': f'test-{look}-gateway', 'is_enabled': 'on'})
                self.assertEqual(made.status_code, 200)
                self.assertIn(made.context['secret'], made.content.decode())
                self.assert_never_kept(made, look)

    def test_the_secret_is_shown_once_on_a_plate_saying_everything_in_three_languages(self):
        credential = Credential.objects.get(username='test-gateway')
        for language in LANGUAGES:
            with self.subTest(language=language):
                old, new = self.secret_pages(credential, language)
                self.assertRegex(new, r'<html[^>]*\sdata-ui="next"')
                main = new[new.index('<main'):new.index('</main>') + len('</main>')]
                self.assertIn('class="ui-plate"', main)
                self.assertIn('role="status"', main)
                self.assertIsNone(re.search(r'\sdata-modal', main), 'nothing of the classic dialog')
                self.assertNotIn('class="ui-plate"', old[old.index('<main'):old.index('</main>')])
                self.assertEqual(unsaid(old, {}, new_html=new), [])
                keep(f'sensors-credential-secret-{language}', {'html': main, 'base': 'app_base.html'})
