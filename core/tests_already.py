"""A create form sent again after its first sending was recorded is told what happened (core.already, review D5-1): the
same values, "already recorded"; other values, a warning naming the recorded ones and that the change was NOT saved; both
with a link to the record. Every create view whose service raises AlreadyRecorded answers it so, and sends its forms inside
`sending` so that the first sending's values are kept with its key. An edit crossed by the person's own earlier save is
recognised (review D5-5)."""
import ast
import uuid
from decimal import Decimal
from pathlib import Path

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from core import already
from core.island_props import props_of
from core.models import EntryKey
from farm.models import Site
from farm.tests.helpers import site_data


class Weighing(forms.Form):
    token = forms.UUIDField(widget=forms.HiddenInput)
    site = forms.ModelChoiceField(label='Site', queryset=Site.objects.all())
    avg_weight_g = forms.DecimalField(label='Average weight (g)', required=False)
    kind = forms.ChoiceField(label='Kind', choices=[('sample', 'Sample'), ('full', 'Whole unit')])
    notes = forms.CharField(label='Notes', widget=forms.Textarea, required=False)
    over_capacity_ack = forms.BooleanField(required=False)


class Line(forms.Form):
    count = forms.IntegerField(label='Count', required=False)


Lines = forms.formset_factory(Line, extra=1)


class ValuesTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name='Test Site North', code='TSN')

    def form(self, **data):
        sent = {'token': str(uuid.uuid4()), 'site': str(self.site.pk), 'avg_weight_g': '60.0', 'kind': 'sample',
                'notes': 'Test: calm fish', **data}
        form = Weighing(sent)
        self.assertTrue(form.is_valid(), form.errors)
        return form

    def test_what_is_kept_is_what_the_person_entered_not_the_token_nor_a_tick(self):
        kept = already.values(self.form(over_capacity_ack='on'))
        self.assertEqual(set(kept), {'site', 'avg_weight_g', 'kind', 'notes'})
        self.assertEqual((kept['site'], kept['avg_weight_g'], kept['kind']), (str(self.site.pk), '60', 'sample'))
        self.assertNotIn('Test: calm fish', str(kept))           # free text kept as its digest, never as the text
        self.assertEqual(kept, already.values(self.form(avg_weight_g='60')), '60.0 and 60 are the same weight')

    def test_a_change_is_named_with_the_recorded_value(self):
        first = already.values(self.form())
        again = self.form(avg_weight_g='65', kind='full', notes='Test: other words')
        self.assertEqual(already.changed(first, already.values(again), again),
                         ['Average weight (g): 60', 'Kind: Sample', 'Notes: another text'])
        cleared = self.form(avg_weight_g='')
        self.assertEqual(already.changed(first, already.values(cleared), cleared), ['Average weight (g): 60'])
        added = self.form()
        self.assertEqual(already.changed(already.values(cleared), already.values(added), added),
                         ['Average weight (g): nothing'])

    def test_rows_are_compared_row_by_row_and_a_blank_row_holds_nothing(self):
        def rows(*counts):
            data = {'form-TOTAL_FORMS': str(len(counts)), 'form-INITIAL_FORMS': '0'}
            data.update({f'form-{index}-count': count for index, count in enumerate(counts)})
            formset = Lines(data)
            self.assertTrue(formset.is_valid())
            return formset
        first = rows('10', '20', '')
        self.assertEqual(already.values(first), {'form-0-count': '10', 'form-1-count': '20'})
        changed = rows('10', '25')
        self.assertEqual(already.changed(already.values(first), already.values(changed), changed), ['Row 2, Count: 20'])


class AnswerTests(TestCase):
    """The answer itself, on a record of any kind: its key keeps what the first sending held (EntryKey.note inside
    `sending`), and the second sending is compared with it."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.site = Site.objects.create(name='Test Site North', code='TSN')
        self.record = Site.objects.create(name='Test Site South', code='TSS')
        self.token = uuid.uuid4()

    def form(self, weight):
        form = Weighing({'token': str(self.token), 'site': str(self.site.pk), 'avg_weight_g': weight, 'kind': 'sample'})
        self.assertTrue(form.is_valid(), form.errors)
        return form

    def request(self):
        request = RequestFactory().post('/')
        request.user = self.user
        request.session = SessionStore()
        request._messages = FallbackStorage(request)
        return request

    def answered(self, weight):
        request = self.request()
        response = already.answer(request, already.AlreadyRecorded(self.record), self.form(weight), back='/back/',
                                  shown_at='farm:site_edit')
        return response, [(message.level_tag, str(message)) for message in get_messages(request)]

    def test_the_first_sending_keeps_its_values_with_its_key(self):
        with already.sending(self.form('60')):
            EntryKey.note(self.token, self.record)
        self.assertEqual(EntryKey.objects.get(key=self.token).sent['avg_weight_g'], '60')
        self.assertIsNone(already.sent(), 'only inside sending')

    def test_the_same_values_again_are_already_recorded_with_a_link_to_the_record(self):
        with already.sending(self.form('60')):
            EntryKey.note(self.token, self.record)
        response, said = self.answered('60.00')
        self.assertEqual((response.status_code, response['Location']), (302, '/back/'))
        link = f'<a href="{reverse("farm:site_edit", args=[self.record.pk])}?next=%2Fback%2F">Open the record</a>'
        self.assertEqual(said, [('info', f'Already recorded; nothing more was saved. {link}')])

    def test_a_changed_value_is_said_not_saved_with_the_recorded_value(self):
        with already.sending(self.form('60')):
            EntryKey.note(self.token, self.record)
        _response, said = self.answered('65')
        self.assertEqual(len(said), 1)
        level, text = said[0]
        self.assertEqual(level, 'warning')
        self.assertTrue(text.startswith('This was already recorded with Average weight (g): 60; your change was NOT saved. '
                                        'Open the record to correct it. <a href='), text)

    def test_a_key_that_kept_nothing_says_check_it(self):
        EntryKey.note(self.token, self.record)                 # outside `sending`: a tab's new-record form
        _response, said = self.answered('60')
        self.assertEqual(said[0][0], 'warning')
        self.assertIn('Already recorded; nothing more was saved. Check that it holds what you meant.', said[0][1])

    def test_a_value_is_escaped_in_the_flash(self):
        Site.objects.filter(pk=self.site.pk).update(name='<b>Test</b>')
        other = Site.objects.create(name='Test Site West', code='TSW')
        with already.sending(self.form('60')):
            EntryKey.note(self.token, self.record)
        form = Weighing({'token': str(self.token), 'site': str(other.pk), 'avg_weight_g': '60', 'kind': 'sample'})
        self.assertTrue(form.is_valid())
        request = self.request()
        already.answer(request, already.AlreadyRecorded(self.record), form, back='/back/', shown_at='farm:site_edit')
        text = str(next(iter(get_messages(request))))
        self.assertIn('Site: &lt;b&gt;Test&lt;/b&gt;', text)
        self.assertNotIn('<b>', text)


class EveryCreateViewAnswersTests(SimpleTestCase):
    """Found, not listed: every function of the project's views that catches AlreadyRecorded answers it with
    core.already.answer, and sends its forms inside core.already.sending (else the first sending keeps nothing to
    compare with, and every second sending would only be told to check)."""

    def test_every_view_that_catches_already_recorded_answers_it(self):
        found, wrong = [], []
        base = Path(settings.BASE_DIR).resolve()
        roots = {Path(config.path).resolve() for config in apps.get_app_configs()}
        paths = sorted({path for root in roots if base in root.parents for path in root.rglob('*.py')})
        for path in paths:
            if 'tests' in path.parts or path.name.startswith('test') or 'migrations' in path.parts \
                    or 'management' in path.parts:
                continue
            text = path.read_text(encoding='utf-8')
            if 'except AlreadyRecorded' not in text:
                continue
            for function in ast.walk(ast.parse(text)):
                if not isinstance(function, ast.FunctionDef):
                    continue
                handlers = [node for node in ast.walk(function) if isinstance(node, ast.ExceptHandler)
                            and isinstance(node.type, ast.Name) and node.type.id == 'AlreadyRecorded']
                if not handlers:
                    continue
                found.append(f'{path.name}:{function.name}')
                source = ast.unparse(function)
                answers = all('already.answer(' in ast.unparse(handler) for handler in handlers)
                if not answers or 'already.sending(' not in source:
                    wrong.append(f'{path.name}:{function.name}')
        self.assertGreaterEqual(len(found), 11, found)
        self.assertEqual(wrong, [])


class OwnSaveCrossedTests(TestCase):
    """An edit sent with the version its form was opened at, after the record changed. Changed last by the person
    themselves (their own earlier save, one they stopped after it reached the server), it is recognised (review D5-5)."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.client.force_login(self.user)
        self.site = Site.objects.create(name='Site A', code='SA')
        self.url = reverse('farm:site_edit', args=[self.site.pk])
        saved = self.client.post(self.url, site_data(name='Renamed', code='SA', version='1'))
        self.assertEqual(saved.status_code, 302)
        self.client.get(saved['Location'])          # its flash read, so that each answer below is said alone

    def said(self, response):
        return [(message.level_tag, str(message)) for message in get_messages(response.wsgi_request)]

    def test_the_same_values_again_are_already_saved(self):
        again = self.client.post(self.url, site_data(name='Renamed', code='SA', version='1'))
        self.assertEqual((again.status_code, again['Location']), (302, reverse('farm:site_list')))
        self.assertEqual(self.said(again), [('info', 'Already saved; nothing more was saved.')])
        self.assertEqual(Site.objects.get(pk=self.site.pk).version, 2)

    def test_other_values_say_the_own_earlier_save_was_recorded_and_this_one_was_not(self):
        again = self.client.post(self.url, site_data(name='Renamed again', code='SA', version='1'))
        self.assertEqual((again.status_code, again['Location']), (302, self.url))
        self.assertEqual(self.said(again), [('warning', 'Your earlier save of this site was recorded (a save you stopped may '
                                                        'still have reached the server), so this one was not. The form now '
                                                        'shows what is saved; make your changes again.')])
        self.assertEqual(Site.objects.get(pk=self.site.pk).name, 'Renamed')

    def test_a_record_page_says_a_stopped_save_too(self):
        # the record-form island's alert when Esc stopped a save of the page or of a form of its panels (review D5-5)
        page = self.client.get(f'{self.url}?ui=next').content.decode()
        self.assertEqual(props_of(page, 'record-form')['stopped'],
                         'The save was stopped; it may already be recorded: check the list before saving again.')

    def test_a_change_by_someone_else_is_said_as_before(self):
        other = get_user_model().objects.create_user('test.other', 'test.other@example.com', 'x')
        Site.objects.filter(pk=self.site.pk).update(updated_by=other, version=3, name='Theirs')
        again = self.client.post(self.url, site_data(name='Theirs', code='SA', version='1'))
        self.assertEqual(self.said(again)[0][0], 'error')
        self.assertIn('Someone else changed this site', self.said(again)[0][1])


class DecimalShownTests(SimpleTestCase):
    def test_a_decimal_is_shown_in_the_persons_format(self):
        field = forms.DecimalField()
        self.assertEqual(already._shown(field, format(Decimal('60.50').normalize(), 'f')), '60.5')
