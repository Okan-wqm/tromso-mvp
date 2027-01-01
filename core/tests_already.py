"""A create form sent again after its first sending was recorded is told what happened (core.already, reviews D5-1, D6):
the same values, "already recorded"; other values, a warning naming the recorded ones and that the change was NOT saved;
a record voided since, that it was. Each links to the record as recorded (core:recorded), a page a person who may record
such records opens, which leads to its void only those who may void it. What a form held is kept with its key as typed
only for codes and numbers, people's words as a digest of this module's own, masked in the database viewer and cleared
after ENTRY_KEY_SENT_DAYS; a round keeps each row with its own sample's key. Every create view that answers a second
sending sends its forms inside `sending`, every one it compares. An edit crossed by the person's own earlier save is
recognised by the form itself (review D6-1, D6-2), and someone else's change in between is someone else's."""
import ast
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.test import Client, RequestFactory, SimpleTestCase, TestCase
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from core import already, audit, database
from core.crud import ENTRY_KEY
from core.dates import company_zone
from core.island_props import props_of
from core.models import AuditLog, EntryKey
from core.resources import UserResource
from farm.models import Site
from farm.tests.helpers import site_data


class Weighing(forms.Form):
    token = forms.UUIDField(widget=forms.HiddenInput)
    version = forms.IntegerField(widget=forms.HiddenInput, required=False)
    site = forms.ModelChoiceField(label='Site', queryset=Site.objects.all())
    batch = forms.ModelChoiceField(label='Batch', queryset=Site.objects.all(), widget=forms.HiddenInput, required=False)
    avg_weight_g = forms.DecimalField(label='Average weight (g)', required=False)
    kind = forms.ChoiceField(label='Kind', choices=[('sample', 'Sample'), ('full', 'Whole unit')])
    notes = forms.CharField(label='Notes', widget=forms.Textarea, required=False)
    prescribed_by = forms.CharField(label='Prescribed by', required=False)
    lot_number = forms.CharField(label='Lot number', required=False)
    over_capacity_ack = forms.BooleanField(required=False)


class Line(forms.Form):
    count = forms.IntegerField(label='Count', required=False)


Lines = forms.formset_factory(Line, extra=1)


class ValuesTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name='Test Site North', code='TSN')

    def form(self, **data):
        sent = {'token': str(uuid.uuid4()), 'version': '3', 'site': str(self.site.pk), 'batch': str(self.site.pk),
                'avg_weight_g': '60.0', 'kind': 'sample', 'notes': 'Test: calm fish', 'prescribed_by': 'Test Vet',
                'lot_number': 'LOT-7', **data}
        form = Weighing(sent)
        self.assertTrue(form.is_valid(), form.errors)
        return form

    def test_what_is_kept_is_what_the_person_entered_not_the_forms_bookkeeping_nor_a_tick(self):
        kept = already.values(self.form(over_capacity_ack='on'))
        # a hidden field that says what the record is about (a unit's only batch) is kept: no false "Batch: nothing"
        # once the unit has a second batch (review D6-7); the token, the version and the tick are not
        self.assertEqual(set(kept), {'site', 'batch', 'avg_weight_g', 'kind', 'notes', 'prescribed_by', 'lot_number'})
        self.assertEqual((kept['site'], kept['avg_weight_g'], kept['kind'], kept['lot_number']),
                         (str(self.site.pk), '60', 'sample', 'LOT-7'))
        self.assertEqual(kept, already.values(self.form(avg_weight_g='60')), '60.0 and 60 are the same weight')

    def test_peoples_words_are_kept_as_a_digest_of_this_modules_own_a_code_as_typed(self):
        kept = already.values(self.form())
        self.assertNotIn('Test: calm fish', str(kept))
        self.assertNotIn('Test Vet', str(kept))              # a single-line text too: a name (review D6-4)
        self.assertEqual(set(kept['prescribed_by']), {'digest'})
        # never a digest the activity log keeps of a private value
        self.assertNotIn(audit.digest('Test Vet'), str(kept))
        self.assertNotIn(audit.digest('Test: calm fish'), str(kept))

    def test_a_change_is_named_with_the_recorded_value(self):
        first = already.values(self.form())
        again = self.form(avg_weight_g='65', kind='full', notes='Test: other words', prescribed_by='Test Other Vet',
                          lot_number='LOT-8')
        self.assertEqual(already.changed(first, already.values(again), again),
                         ['Average weight (g): 60', 'Kind: Sample', 'Notes: another text',
                          'Prescribed by: another text', 'Lot number: LOT-7'])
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


def flash(request):
    return [(message.level_tag, str(message)) for message in get_messages(request)]


class AnswerTests(TestCase):
    """The answer itself, on a record of any kind: its key keeps what the first sending held (EntryKey.note inside
    `sending`), found again by the form's token, and the second sending is compared with it."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.site = Site.objects.create(name='Test Site North', code='TSN')
        self.record = Site.objects.create(name='Test Site South', code='TSS')
        self.token = uuid.uuid4()

    def form(self, weight, site=None):
        form = Weighing({'token': str(self.token), 'site': str((site or self.site).pk), 'avg_weight_g': weight,
                         'kind': 'sample'})
        self.assertTrue(form.is_valid(), form.errors)
        return form

    def request(self):
        request = RequestFactory().post('/')
        request.user = self.user
        request.session = SessionStore()
        request._messages = FallbackStorage(request)
        return request

    def answered(self, form):
        request = self.request()
        response = already.answer(request, already.AlreadyRecorded(self.record), form, back='/back/',
                                  shown_at='farm:site_delete')
        return response, flash(request)

    def first(self, weight='60'):
        with already.sending(self.form(weight)):
            EntryKey.note(self.token, self.record)

    def test_the_first_sending_keeps_its_values_with_its_key(self):
        self.first()
        self.assertEqual(EntryKey.objects.get(key=self.token).sent['avg_weight_g'], '60')
        self.assertIsNone(already.sent(), 'only inside sending')

    def test_the_same_values_again_are_already_recorded_with_a_link_to_the_record_as_recorded(self):
        self.first()
        response, said = self.answered(self.form('60.00'))
        self.assertEqual((response.status_code, response['Location']), (302, '/back/'))
        link = already.recorded_page(self.token, '/back/', 'farm:site_delete')
        self.assertTrue(link.startswith(f'/recorded/{self.token}/?next=%2Fback%2F&void='), link)
        self.assertEqual(said, [('info', f'Already recorded; nothing more was saved. <a href="{escape(link)}">Open the record</a>')])

    def test_a_changed_value_is_said_not_saved_with_the_recorded_value(self):
        self.first()
        _response, said = self.answered(self.form('65'))
        self.assertEqual(len(said), 1)
        level, text = said[0]
        self.assertEqual(level, 'warning')
        self.assertTrue(text.startswith('This was already recorded with Average weight (g): 60; your change was NOT saved. '
                                        'Open the record to correct it. <a href="/recorded/'), text)

    def test_a_key_that_kept_nothing_says_check_it(self):
        EntryKey.note(self.token, self.record)                 # outside `sending`: a tab's new-record form
        _response, said = self.answered(self.form('60'))
        self.assertEqual(said[0][0], 'warning')
        self.assertIn('Already recorded; nothing more was saved. Check that it holds what you meant.', said[0][1])

    def test_a_record_voided_since_is_said_voided_and_nothing_else(self):
        self.first()
        Site.all_objects.filter(pk=self.record.pk).update(is_deleted=True)
        self.record.refresh_from_db()
        _response, said = self.answered(self.form('65'))
        self.assertEqual(said, [('warning', 'This was recorded before and has been voided since; nothing was saved. Record '
                                            'it again with a new form.')])

    def test_no_link_where_the_page_would_not_open(self):
        # a person who may not record such records reaches the page by their own sending only within its kept days: after
        # them the flash links nothing (review R10-6)
        self.first()
        self.user = get_user_model().objects.create_user('test.clerk', 'test.clerk@example.com', 'x')
        EntryKey.objects.filter(key=self.token).update(
            created_at=timezone.now() - timedelta(days=settings.ENTRY_KEY_SENT_DAYS + 1))
        _response, said = self.answered(self.form('60'))
        self.assertEqual(said, [('info', 'Already recorded; nothing more was saved.')])

    def test_a_value_is_escaped_in_the_flash(self):
        Site.objects.filter(pk=self.site.pk).update(name='<b>Test</b>')
        other = Site.objects.create(name='Test Site West', code='TSW')
        self.first()
        _response, said = self.answered(self.form('60', site=other))
        self.assertIn('Site: &lt;b&gt;Test&lt;/b&gt;', said[0][1])
        self.assertNotIn('<b>', said[0][1])


class RoundTests(TestCase):
    """A sending that writes several records, each under its own key (a water round: a sample a row): each key keeps its
    own row, the header (small: every key, so a key read without the others has it, D7-6) and the round's token; the
    answer gathers them by the keys (review D6-5)."""

    def test_each_key_keeps_its_own_row_and_the_answer_gathers_them(self):
        site = Site.objects.create(name='Test Site North', code='TSN')
        header = Weighing({'token': str(uuid.uuid4()), 'site': str(site.pk), 'kind': 'sample'})
        rows = [Line({'point-1-count': '10'}, prefix='point-1'), Line({'point-2-count': '20'}, prefix='point-2')]
        self.assertTrue(header.is_valid() and all(row.is_valid() for row in rows))
        records = [Site.objects.create(name=f'Test Sample {index}', code=f'TS{index}') for index in (1, 2)]
        keys = [uuid.uuid4(), uuid.uuid4()]
        with already.sending(header, parts=dict(zip(keys, rows, strict=True)), round_key=header.cleaned_data['token']):
            for key, record in zip(keys, records, strict=True):
                EntryKey.note(key, record)
        first, second = (EntryKey.objects.get(key=key).sent for key in keys)
        round_ = str(header.cleaned_data['token'])
        self.assertEqual(first, {'site': str(site.pk), 'kind': 'sample', 'point-1-count': '10', already.ROUND: round_})
        self.assertEqual(second, {'site': str(site.pk), 'kind': 'sample', 'point-2-count': '20', already.ROUND: round_})
        self.assertEqual(already.kept(keys), {'site': str(site.pk), 'kind': 'sample', 'point-1-count': '10',
                                              'point-2-count': '20'})
        # the round's scope changed since: the first point is no longer in it, and the header is still kept (D7-6)
        self.assertEqual(already.kept(keys[1:]), {'site': str(site.pk), 'kind': 'sample', 'point-2-count': '20'})


class KeptTests(TestCase):
    def test_what_a_form_held_is_cleared_after_its_days_and_the_key_stays(self):
        record = Site.objects.create(name='Test Site North', code='TSN')
        old, new = uuid.uuid4(), uuid.uuid4()
        for key in (old, new):
            EntryKey.objects.create(key=key, entity_type='farm.site', entity_id=str(record.pk), sent={'kind': 'sample'})
        EntryKey.objects.filter(key=old).update(created_at=timezone.now() - timedelta(days=settings.ENTRY_KEY_SENT_DAYS + 1))
        self.assertEqual(already.clear_kept(), 1)
        self.assertEqual(dict(EntryKey.objects.values_list('key', 'sent')), {old: None, new: {'kind': 'sample'}})

    def test_the_database_viewer_masks_it(self):
        self.assertIn('sent', database.viewer().masked['entry_keys'])

    def test_the_daily_clearing_reads_an_index_of_the_keys_that_still_keep_something(self):
        index = next(each for each in EntryKey._meta.indexes if each.name == 'entry_keys_kept_idx')
        self.assertEqual((index.fields, str(index.condition)), (['created_at'], str(Q(sent__isnull=False))))


class ClearTests(SimpleTestCase):
    """What is kept as typed is listed, field by field (review D7-5): a text field nobody listed, a phone number
    tomorrow, is a digest; every name listed is a text field of a sending's form today (none stale)."""

    def test_a_text_field_nobody_listed_is_a_digest(self):
        class Contact(forms.Form):
            phone_number = forms.CharField()
            lot_number = forms.CharField()
        form = Contact({'phone_number': '+47 900 00 000', 'lot_number': 'LOT-7'})
        self.assertTrue(form.is_valid())
        kept = already.values(form)
        self.assertEqual(set(kept['phone_number']), {'digest'})
        self.assertEqual(kept['lot_number'], 'LOT-7')

    def test_every_name_kept_as_typed_is_a_text_field_of_a_sendings_form(self):
        import inspect
        from importlib import import_module
        found = set()
        for module in ('farm.forms.stock', 'farm.forms.feeding', 'farm.forms.health', 'farm.forms.water', 'inventory.forms',
                       'experiments.forms'):
            for _name, form in inspect.getmembers(import_module(module), inspect.isclass):
                if issubclass(form, forms.BaseForm):
                    found |= {name for name, field in form.base_fields.items() if isinstance(field, forms.CharField)}
        self.assertEqual(sorted(already.CLEAR - found), [])

    def test_a_treatments_prescription_reference_is_named_back(self):
        # a code, not a person's words (review R8-4); a medicine's lice-report code is a choice, named back as one, and a
        # lab's reference is a health event's, whose tab form keeps nothing here
        self.assertIn('prescription_ref', already.CLEAR)


class RecordedPageTests(TestCase):
    """The record as a sending recorded it (core:recorded): for whoever may record such records; its void for whoever
    may void it; who to ask for anyone else; said when it was voided since (review D6-3)."""

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.client.force_login(self.admin)
        self.key = uuid.uuid4()
        created = self.client.post(reverse('farm:site_create'), {
            **site_data(name='Test Site North', code='TSN', latitude='69.6489', longitude='18.9551'), ENTRY_KEY: str(self.key)})
        self.assertEqual(created.status_code, 302)
        self.site = Site.objects.get(code='TSN')
        self.url = f"{already.recorded_page(self.key, '/sites/', 'farm:site_delete')}"

    def person(self, *codenames):
        person = get_user_model().objects.create_user(f'test.{len(codenames)}', f'test{len(codenames)}@example.com', 'x')
        group = Group.objects.create(name=f'Test role {len(codenames)}')
        group.permissions.add(*Permission.objects.filter(codename__in=codenames))
        person.groups.add(group)
        return person

    def test_it_shows_what_was_recorded_and_leads_who_may_void_to_its_void(self):
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Test Site North')
        self.assertContains(page, f'href="{reverse("farm:site_delete", args=[self.site.pk])}?next=%2Fsites%2F"')

    def test_it_says_when_on_the_companys_clock_and_the_numbers_as_the_page_does(self):
        """FPG-5: the page said the server's UTC, an hour (in summer two) behind the activity log's time of the same entry;
        FPG-1: and the number as it is stored, with a point."""
        entry = AuditLog.objects.get(entity_type='site', entity_id=str(self.site.pk), action='create')
        stored = entry.changes['Latitude'][1]
        self.assertIn('.', stored)
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'nb'
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(f'{self.url}&ui={look}')
                self.assertContains(page, f'{entry.created_at.astimezone(company_zone()):%d.%m.%Y %H:%M}')
                self.assertNotContains(page, f'{entry.created_at:%d.%m.%Y %H:%M}')
                self.assertContains(page, stored.rstrip('0').replace('.', ','))
                self.assertNotContains(page, stored)

    def test_who_may_record_but_not_void_reads_it_and_is_told_to_ask(self):
        self.client.force_login(self.person('add_site'))
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'To correct it, ask someone who may void records to void it')
        self.assertNotContains(page, reverse('farm:site_delete', args=[self.site.pk]))

    def test_who_may_not_record_it_is_refused(self):
        self.client.force_login(self.person('view_site'))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_who_may_record_other_records_only_is_refused(self):
        # the right asked is the record's own kind's: recording feedings opens no site (review D7-4)
        self.client.force_login(self.person('add_feedingrecord', 'view_feedingrecord'))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_who_recorded_it_reads_it_under_another_right(self):
        # an opening balance is a stock operation recorded under the platform's right, not the stock's: its recorder
        # reads it (review D7-4); here, a site recorded by a person who no longer holds the right to record sites
        recorder = self.person('add_site', 'view_site')
        self.client.force_login(recorder)
        key = uuid.uuid4()
        self.assertEqual(self.client.post(reverse('farm:site_create'), {
            **site_data(name='Test Site South', code='TSS'), ENTRY_KEY: str(key)}).status_code, 302)
        recorder.groups.first().permissions.remove(Permission.objects.get(codename='add_site'))
        recorder = get_user_model().objects.get(pk=recorder.pk)            # its rights read afresh
        self.client.force_login(recorder)
        page = self.client.get(already.recorded_page(key, '/sites/'))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Test Site South')
        # without the right to read such records any more, not even its recorder (review R8-5)
        recorder.groups.first().permissions.remove(Permission.objects.get(codename='view_site'))
        recorder.groups.first().permissions.add(Permission.objects.get(codename='view_feedingrecord'))
        self.client.force_login(get_user_model().objects.get(pk=recorder.pk))
        self.assertEqual(self.client.get(already.recorded_page(key, '/sites/')).status_code, 403)

    def test_the_recorder_reads_it_no_longer_than_a_sendings_values_are_kept(self):
        # the recorder's way in lasts the days a second sending comes in, as what it kept does (review R9-3)
        recorder = self.person('add_site', 'view_site')
        self.client.force_login(recorder)
        key = uuid.uuid4()
        self.assertEqual(self.client.post(reverse('farm:site_create'), {
            **site_data(name='Test Site West', code='TSW'), ENTRY_KEY: str(key)}).status_code, 302)
        recorder.groups.first().permissions.remove(Permission.objects.get(codename='add_site'))
        self.client.force_login(get_user_model().objects.get(pk=recorder.pk))
        self.assertEqual(self.client.get(already.recorded_page(key, '/sites/')).status_code, 200)
        EntryKey.objects.filter(key=key).update(
            created_at=timezone.now() - timedelta(days=settings.ENTRY_KEY_SENT_DAYS + 1))
        self.assertEqual(self.client.get(already.recorded_page(key, '/sites/')).status_code, 403)

    def test_a_record_voided_since_says_so_and_offers_no_void(self):
        Site.all_objects.filter(pk=self.site.pk).update(is_deleted=True)
        page = self.client.get(self.url)
        self.assertContains(page, 'This record has been voided since')
        self.assertNotContains(page, reverse('farm:site_delete', args=[self.site.pk]))


def _calls(function, name):
    """The calls of `name` (an attribute, `already.<name>`) inside a function."""
    return [node for node in ast.walk(function) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and node.func.attr == name
            and isinstance(node.func.value, ast.Name) and node.func.value.id == 'already']


class EveryCreateViewAnswersTests(SimpleTestCase):
    """Found, not listed: every function of the project that catches AlreadyRecorded or answers with core.already
    answers it with `already.answer`, and sends inside `already.sending` every form it compares (each argument of the
    answer after the AlreadyRecorded is one of the sending's): else the first sending keeps less than the second is
    compared with, and a change reads as one (review D6-6)."""

    def test_every_view_that_answers_a_second_sending_sends_what_it_compares(self):
        found, wrong = [], []
        base = Path(settings.BASE_DIR).resolve()
        roots = {Path(config.path).resolve() for config in apps.get_app_configs()}
        paths = sorted({path for root in roots if base in root.parents for path in root.rglob('*.py')})
        for path in paths:
            if 'tests' in path.parts or path.name.startswith('test') or 'migrations' in path.parts \
                    or 'management' in path.parts or path.name == 'already.py':
                continue
            text = path.read_text(encoding='utf-8')
            if 'AlreadyRecorded' not in text and 'already.answer' not in text:
                continue
            for function in ast.walk(ast.parse(text)):
                if not isinstance(function, ast.FunctionDef):
                    continue
                handlers = [node for node in ast.walk(function) if isinstance(node, ast.ExceptHandler)
                            and isinstance(node.type, ast.Name) and node.type.id == 'AlreadyRecorded']
                answers = _calls(function, 'answer')
                if not handlers and not answers:
                    continue
                found.append(f'{path.name}:{function.name}')
                sending = _calls(function, 'sending')
                sent = ({ast.unparse(argument) for call in sending for argument in call.args}
                        | {node.id for call in sending for keyword in call.keywords for node in ast.walk(keyword.value)
                           if isinstance(node, ast.Name)})
                compared = {ast.unparse(argument) for call in answers for argument in call.args[2:]}
                caught = all(_calls(handler, 'answer') for handler in handlers)
                if not caught or not answers or not sent or not compared <= sent:
                    wrong.append(f'{path.name}:{function.name}: sends {sorted(sent)}, compares {sorted(compared)}')
        self.assertGreaterEqual(len(found), 12, found)
        self.assertEqual(wrong, [])


class OwnSaveCrossedTests(TestCase):
    """An edit sent with the version its form was opened at, after the record changed. Changed since by the person
    themselves only (their own earlier save, one they stopped after it reached the server), it is recognised (review
    D5-5): the form itself says whether this sending holds what is stored (D6-2). Changed by anyone else in between,
    it is someone else's change."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.client.force_login(self.user)
        self.site = Site.objects.create(name='Site A', code='SA')
        self.url = reverse('farm:site_edit', args=[self.site.pk])
        saved = self.client.post(self.url, site_data(name='Renamed', code='SA', version='1'))
        self.assertEqual(saved.status_code, 302)
        self.client.get(saved['Location'])          # its flash read, so that each answer below is said alone

    def said(self, response):
        return flash(response.wsgi_request)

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
                                                        'shows what is saved; make your changes again. What you had '
                                                        'entered is not saved: Site name: Renamed again')])
        self.assertEqual(Site.objects.get(pk=self.site.pk).name, 'Renamed')

    def test_someone_elses_save_through_their_own_page_is_someone_elses(self):
        other = Client()
        other.force_login(get_user_model().objects.create_superuser('test.other', 'test.other@example.com', 'x'))
        self.assertEqual(other.post(self.url, site_data(name='Theirs', code='SA', version='2')).status_code, 302)
        again = self.client.post(self.url, site_data(name='Theirs', code='SA', version='1'))
        self.assertEqual(self.said(again)[0][0], 'error')
        self.assertIn('Someone else changed this site', self.said(again)[0][1])

    def test_a_save_of_nothing_over_a_colleagues_older_change_is_no_one_elses(self):
        # a colleague changed the site before; the person's page is drawn after, saved with nothing changed (no
        # version step: nothing to log), and sent again: a save, never "someone else changed it" (reviews D7-1, R8-1)
        other = Client()
        other.force_login(get_user_model().objects.create_superuser('test.other', 'test.other@example.com', 'x'))
        self.assertEqual(other.post(self.url, site_data(name='Theirs', code='SA', version='2')).status_code, 302)
        self.assertEqual(self.client.post(self.url, site_data(name='Theirs', code='SA', version='3')).status_code, 302)
        self.assertEqual(Site.objects.get(pk=self.site.pk).version, 3, 'a save of nothing steps no version')
        self.client.get(self.url)
        again = self.client.post(self.url, site_data(name='Theirs', code='SA', version='3'))
        self.assertEqual((again.status_code, again['Location']), (302, reverse('farm:site_list')))
        self.assertNotIn('error', [level for level, _text in self.said(again)], self.said(again))

    def test_the_persons_own_change_over_a_colleagues_older_one_sent_again_stale_is_already_saved(self):
        # the window through the tab's own write (review R9-4): a colleague changed the site; the person's page is drawn
        # after and saved with a real change, and a save of nothing in another tab steps nothing; that page sent again,
        # stale by the person's own step, is "Already saved", never "someone else changed it"
        other = Client()
        other.force_login(get_user_model().objects.create_superuser('test.other', 'test.other@example.com', 'x'))
        self.assertEqual(other.post(self.url, site_data(name='Theirs', code='SA', version='2')).status_code, 302)
        self.assertEqual(self.client.post(self.url, site_data(name='Mine', code='SA', version='3')).status_code, 302)
        self.assertEqual(self.client.post(self.url, site_data(name='Mine', code='SA', version='4')).status_code, 302)
        self.assertEqual(Site.objects.get(pk=self.site.pk).version, 4)
        self.client.get(self.url)
        again = self.client.post(self.url, site_data(name='Mine', code='SA', version='3'))
        self.assertEqual(self.said(again), [('info', 'Already saved; nothing more was saved.')])

    def test_another_records_entries_and_an_invitation_are_not_this_records_changes(self):
        # an entry on another kind of record with the same id, and an event that steps no version, are not counted
        # (review D7-1)
        other = get_user_model().objects.create_superuser('test.other', 'test.other@example.com', 'x')
        for entity_type, action in (('Role', AuditLog.Action.UPDATE), ('Site', AuditLog.Action.INVITE)):
            AuditLog.objects.create(user=other, user_name=other.username, action=action, entity_type=entity_type,
                                    entity_id=str(self.site.pk), entity_label='Test', changes={})
        again = self.client.post(self.url, site_data(name='Renamed again', code='SA', version='1'))
        self.assertEqual(self.said(again)[-1][0], 'warning', self.said(again))

    def test_someone_elses_save_between_two_of_the_persons_own_is_someone_elses(self):
        # Bob saves after the person's first save; the person saves again from a fresh page; then the person's stale
        # page is sent: the last change is theirs, but Bob's is in between (review D6-2, LOW)
        other = Client()
        other.force_login(get_user_model().objects.create_superuser('test.other', 'test.other@example.com', 'x'))
        self.assertEqual(other.post(self.url, site_data(name='Theirs', code='SA', version='2')).status_code, 302)
        self.assertEqual(self.client.post(self.url, site_data(name='Mine again', code='SA', version='3')).status_code, 302)
        self.client.get(self.url)
        again = self.client.post(self.url, site_data(name='Mine again', code='SA', version='1'))
        self.assertEqual(self.said(again)[-1][0], 'error')
        self.assertIn('Someone else changed this site', self.said(again)[-1][1])

    def test_a_record_page_says_a_stopped_save_too(self):
        # the record-form island's alert when Esc stopped a save of the page or of a form of its panels (review D5-5)
        page = self.client.get(f'{self.url}?ui=next').content.decode()
        self.assertEqual(props_of(page, 'record-form')['stopped'],
                         'The save was stopped; it may already be recorded: check the list before saving again.')


class AccountLanguageTests(TestCase):
    """The form decides, not the log's snapshot: an account's language is the form's own field, saved to the profile,
    which the snapshot reads from the database for the stored record and the sent one alike (review D6-2)."""

    def test_a_language_changed_alone_is_a_change(self):
        from core.crud import resent_unchanged
        admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        kari = get_user_model().objects.create_user('test.kari', 'test.kari@example.com', 'x')
        request = RequestFactory().get('/')
        request.user = admin
        form = UserResource.form(request, instance=kari)
        data = {}
        for name in form.fields:
            value = form[name].value()
            if isinstance(value, (list, tuple)):
                data[name] = [str(each) for each in value]
            elif isinstance(value, bool):
                if value:
                    data[name] = 'on'
            else:
                data[name] = '' if value is None else str(value)
        sent = RequestFactory().post('/', data)
        sent.user = admin
        self.assertTrue(resent_unchanged(UserResource, sent, kari), 'the page as it is holds what is stored')
        changed = RequestFactory().post('/', {**data, 'language': 'nb' if data.get('language') != 'nb' else 'tr'})
        changed.user = admin
        self.assertFalse(resent_unchanged(UserResource, changed, kari))


class DecimalShownTests(SimpleTestCase):
    def test_a_decimal_is_shown_in_the_persons_format(self):
        field = forms.DecimalField()
        self.assertEqual(already._shown(field, format(Decimal('60.50').normalize(), 'f')), '60.5')
