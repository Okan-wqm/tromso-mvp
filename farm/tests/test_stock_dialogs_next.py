"""The farm's stock dialogs that were classic in the new look until core/dialogs.py: a weighing (its estimate drawn again
as its fields change), a new batch and an opening balance (their units as rows), a batch's details, and Company ›
Administration › Opening balances as the shared list page. Each opened as a page in the new look, drawn by the island from
the same form, view and address as the classic dialog, on THE test world (world(), clock at MOMENT): it says everything
its classic dialog says in three languages (core.pagesays), opens no classic dialog, and saves, or says why not, through
the new page."""
import re

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.island_props import keep, props_of
from core.pagesays import unsaid
from core.test_world import MOMENT, _batch_of, world
from core.testing import DialogPages, FrozenClock

from ..models import Batch, StockOperation, Tank


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class StockDialogsNextTests(DialogPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        self.tank = Tank.objects.get(code='TT-01')

    def dialogs(self):
        batch = _batch_of(self.tank)
        return {
            'weighing': (reverse('farm:stock_weighing', args=[self.tank.pk]), {}),
            'stock-input': (reverse('farm:stock_input'), {}),
            'opening': (reverse('farm:opening_balance_create'), {}),
            'batch': (reverse('farm:stock_batch', args=[batch.pk]), {'unit': str(self.tank.pk)}),
        }

    def test_each_dialog_says_everything_the_classic_dialog_says(self):
        for key, (url, query) in self.dialogs().items():
            self.assert_dialog_says_all(key, url, query)

    def test_a_new_batch_posts_its_units_as_rows_and_a_refused_one_says_why(self):
        props = self.assert_dialog_says_all('stock-input', reverse('farm:stock_input'), languages=('en',), keep=())
        self.assertEqual((props['grid']['prefix'], props['submit']), ('units', 'Stock the batch'))
        self.assertTrue(any(each['name'] == 'units-TOTAL_FORMS' for each in props['grid']['management']))
        before = Batch.objects.count()
        refused = self.client.post(f"{reverse('farm:stock_input')}?ui=next", {'units-TOTAL_FORMS': '0',
                                                                             'units-INITIAL_FORMS': '0'})
        self.assertEqual(refused.status_code, 422)
        props = props_of(refused.content.decode(), 'record-form')
        self.assertTrue([field for tab in props['form']['tabs'] for fieldset in tab['fieldsets']
                         for field in fieldset['fields'] if field['errors']])
        self.assertEqual(Batch.objects.count(), before)

    def test_an_opening_balance_is_the_same_form_in_its_own_words(self):
        props = props_of(self.dialog_pages(reverse('farm:opening_balance_create'))[1], 'record-form')
        self.assertEqual(props['submit'], 'Register the opening balance')
        self.assertTrue(props['intro'][0]['text'].startswith('Fish the farm already had when it started using the platform'))

    def test_a_weighing_draws_its_estimate_again_from_a_draft_and_saves_nothing(self):
        url = reverse('farm:stock_weighing', args=[self.tank.pk])
        props = props_of(self.dialog_pages(url)[1], 'record-form')
        fields = {field['name']: field for tab in props['form']['tabs'] for fieldset in tab['fieldsets']
                  for field in fieldset['fields']}
        self.assertEqual(fields['avg_weight_g']['widget']['attrs'].get('data-refresh'), '_draft')
        values = {name: field['widget'].get('value') for name, field in fields.items()}
        data = {name: (value[0] if value else '') if isinstance(value, list) else (value or '') for name, value in values.items()}
        data.update({each['name']: '' if each['value'] is None else str(each['value'])   # the token, a lone batch
                     for each in props['form']['hidden']})
        weighings = StockOperation.objects.filter(kind='weighing').count()
        drafted = self.client.post(f'{url}?ui=next', {**data, 'avg_weight_g': '60', '_draft': 'avg_weight_g'})
        self.assertEqual(drafted.status_code, 200)
        intro = ' '.join(block.get('text', '') for block in props_of(drafted.content.decode(), 'record-form')['intro'])
        self.assertIn('you entered 60', intro)
        # the page the person's form becomes keeps the one-time token: a save from it is the same sending (review D5-6)
        hidden = {each['name']: each['value'] for each in props_of(drafted.content.decode(), 'record-form')['form']['hidden']}
        self.assertEqual(str(hidden['token']), data['token'])
        self.assertEqual(props_of(drafted.content.decode(), 'record-form')['focus'], 'avg_weight_g')
        self.assertEqual(props['updating'], 'Updating…')       # said while a draft loads (role status)
        self.assertEqual(props['stopped'], 'The save was stopped; it may already be recorded: check the list before saving '
                                           'again.')                # said when Esc stops a save (role alert)
        # a draft marker that names no field of the form (a button's, as an experiment's Add factor) says no focus
        other = self.client.post(f'{url}?ui=next', {**data, 'avg_weight_g': '60', '_draft': 'add_factor'})
        self.assertNotIn('focus', props_of(other.content.decode(), 'record-form'))
        self.assertEqual(StockOperation.objects.filter(kind='weighing').count(), weighings)
        refused = self.client.post(f'{url}?ui=next', {**data, 'avg_weight_g': ''})
        self.assertEqual(refused.status_code, 422)
        said = props_of(refused.content.decode(), 'record-form')['form']
        self.assertTrue(said['errors'] or [field for tab in said['tabs'] for fieldset in tab['fieldsets']
                                           for field in fieldset['fields'] if field['errors']])
        self.assertNotIn('focus', props_of(refused.content.decode(), 'record-form'))
        saved = self.client.post(f'{url}?ui=next', {**data, 'avg_weight_g': '60'})
        if saved.status_code != 302:       # the reasons, to say why
            self.fail(props_of(saved.content.decode(), 'record-form')['form'])
        self.assertEqual(StockOperation.objects.filter(kind='weighing').count(), weighings + 1)
        self.client.get(saved['Location'])           # its flash read, so that each answer below is said alone

        def said(response):
            texts = [(message.level_tag, str(message)) for message in get_messages(response.wsgi_request)]
            self.client.get(response['Location'])
            return texts
        # the same form sent again (a second press after Esc stopped the first, a retried request): one weighing, by
        # its one-time token (core.already.AlreadyRecorded), the way back as for a save, and said (review D5-1)
        weighing = StockOperation.objects.filter(kind='weighing').latest('created_at')
        record = f'{reverse("core:recorded", args=[data["token"]])}?next='     # the record as recorded (D6-3)
        again = self.client.post(f'{url}?ui=next', {**data, 'avg_weight_g': '60.0'})
        self.assertEqual(again.status_code, 302)
        self.assertEqual(StockOperation.objects.filter(kind='weighing').count(), weighings + 1)
        texts = said(again)
        self.assertEqual([level for level, _text in texts], ['info'], texts)
        self.assertTrue(texts[0][1].startswith(f'Already recorded; nothing more was saved. <a href="{record}'), texts)
        # corrected before it is sent again (65 for 60): nothing more is saved, and the person is told so, with the
        # recorded weight and the way to the record, where it is corrected
        changed = self.client.post(f'{url}?ui=next', {**data, 'avg_weight_g': '65'})
        self.assertEqual(changed.status_code, 302)
        self.assertEqual(StockOperation.objects.filter(kind='weighing').count(), weighings + 1)
        self.assertEqual(weighing.movements.get().avg_weight_g, 60)
        texts = said(changed)
        self.assertEqual([level for level, _text in texts], ['warning'], texts)
        self.assertRegex(texts[0][1], r'^This was already recorded with [^;]*: 60; your change was NOT saved\. Open the record '
                                      r'to correct it\. <a href="' + re.escape(record))

    def test_a_batchs_details_save_through_the_new_page(self):
        batch = _batch_of(self.tank)
        url = reverse('farm:stock_batch', args=[batch.pk])
        saved = self.client.post(f'{url}?ui=next&unit={self.tank.pk}', {
            'version': batch.version, 'year_class': '2025', 'provenance': 'farmed'})
        if saved.status_code != 302:       # the reasons, to say why
            self.fail(props_of(saved.content.decode(), 'record-form')['form'])
        batch.refresh_from_db()
        self.assertEqual((batch.year_class, batch.provenance), (2025, 'farmed'))

    def test_the_opening_balances_list_is_the_shared_list_page(self):
        url = reverse('farm:opening_balances')
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                old, new = self.dialog_pages(url, language=language)
                props = props_of(new, 'list-page')
                self.assertEqual(unsaid(old, props, new_html=new), [])
                self.assertEqual(props['toolbar']['add']['href'], reverse('farm:opening_balance_create'))
                if language in ('en', 'nb'):
                    keep(f'setup-opening-balances-{language}', {'island': 'list-page', 'props': props})

    def test_a_treatment_whose_handling_check_warns_is_drawn(self):
        """A unit fed the day before (the test world's feeding of TT-01): the treatment's handling check warns of the fast,
        and the new look draws the warnings and the box (it raised a server error before: farm.health.services
        TreatmentHandling had no `second_person`, which the handling panel of either look asks)."""
        props = self.assert_dialog_says_all('treatment-fast', reverse('farm:treatment_record'), {'unit': str(self.tank.pk)},
                                            languages=('en',), keep=(), ignore={'Before handling'})
        self.assertTrue(any(block['kind'] == 'notices' for block in props['intro']))


class HandlingContractTests(SimpleTestCase):
    """Every kind of handling check a dialog's form may carry (`form.handling`) answers what the handling panel of either
    look asks of it: the classic template reads a missing one as empty, the new look's builder (farm/dialogs.py _handling)
    raised a server error (TreatmentHandling had no second_person). The kinds are found, not listed: every class of the
    farm's code with a box's fingerprint and the warnings or the notes a check says, so a kind missing a part is found and
    fails (review D3-4). What has that shape and is not a handling check is named, with why."""

    ASKED = ('warnings', 'notes', 'fingerprint', 'second_person', 'messages')
    NOT_HANDLING = {
        # the withdrawal guard's question (form.withdrawal_change), drawn by core.formpanels.question, never the panel
        'farm.health.withdrawal.Change',
    }

    def kinds(self):
        import importlib
        import inspect
        import pkgutil
        from dataclasses import fields, is_dataclass

        import farm
        found = {}
        for module in pkgutil.walk_packages(farm.__path__, 'farm.'):
            if '.tests' in module.name or '.migrations' in module.name or '.management' in module.name:
                continue
            for _name, kind in inspect.getmembers(importlib.import_module(module.name), inspect.isclass):
                answers = ({field.name for field in fields(kind)} if is_dataclass(kind) else set()) | set(dir(kind))
                if kind.__module__.startswith('farm.') and 'fingerprint' in answers and (
                        'warnings' in answers or 'notes' in answers):
                    found[f'{kind.__module__}.{kind.__qualname__}'] = answers
        return found

    def test_every_handling_check_answers_the_panels_questions(self):
        found = self.kinds()
        self.assertEqual(self.NOT_HANDLING - set(found), set(), 'a kind named as not a handling check is gone')
        found = {name: answers for name, answers in found.items() if name not in self.NOT_HANDLING}
        self.assertIn('farm.handling.check.Assessment', found)
        self.assertIn('farm.health.services.TreatmentHandling', found)
        for name, answers in sorted(found.items()):
            with self.subTest(kind=name):
                self.assertEqual([each for each in self.ASKED if each not in answers], [])
