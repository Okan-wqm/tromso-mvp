"""The activity log keeps what a word means (core.audit.message): a label written with a context (`pgettext_lazy`) is stored
with it and shown with it, so one English word that is two in Norwegian or Turkish reads as the one it was."""
import re
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.utils import translation
from django.utils.translation import gettext_lazy, pgettext_lazy

from core import audit
from core.models import AuditLog
from farm.models import Site, Species
from hr.models.leave import LeaveStatus
from tasks.models import Category


class StoredWithItsContextTests(TestCase):
    def shown(self, language, entity_type='leave request', **changes):
        """What an entry holding `changes` says in `language`, as every page shows it, read back from the table."""
        entry = AuditLog.objects.create(user_name='kari', action='update', entity_type=entity_type, entity_id='1',
                                        entity_label='x', changes=changes)
        self.assertEqual(AuditLog.objects.get(pk=entry.pk).changes, changes)
        with translation.override(language):
            return AuditLog.objects.get(pk=entry.pk).shown_changes()

    def test_an_approved_leave_is_godkjent_not_the_lists_godkjente(self):
        with translation.override('tr'):                        # whatever language the person was using
            value = audit.message(LeaveStatus.APPROVED.label)
        self.assertEqual(value, {'msgid': 'Approved', 'context': 'leave status'})
        self.assertEqual(self.shown('nb', Status=[None, value]), [('Status', None, 'Godkjent')])
        self.assertEqual(self.shown('tr', Status=[None, value]), [('Durum', None, 'Onaylandı')])
        self.assertEqual(self.shown('en', Status=[None, value]), [('Status', None, 'Approved')])

    def test_a_word_only_known_with_its_context_is_translated(self):
        """"Fish health" is in the catalogs as a task's category alone: without its context the log said it in English."""
        self.assertEqual(self.shown('nb', 'task', Category=[None, audit.message(Category.HEALTH.label)]),
                         [('Kategori', None, 'Fiskehelse')])

    def test_an_entry_written_before_reads_as_it_did(self):
        self.assertEqual(self.shown('nb', Status=[{'msgid': 'Pending'}, {'msgid': 'Approved'}]),
                         [('Status', 'Ventende', 'Godkjente')])

    def test_a_plain_label_and_plain_words_keep_none(self):
        self.assertEqual(audit.message(gettext_lazy('Closed')), {'msgid': 'Closed'})
        self.assertEqual(audit.message('Closed'), {'msgid': 'Closed'})
        self.assertEqual(audit.message(pgettext_lazy(context='leave status', message='Pending')),
                         {'msgid': 'Pending', 'context': 'leave status'})

    def test_several_choices_and_a_private_value(self):
        several = [audit.message(LeaveStatus.PENDING.label), audit.message(gettext_lazy('Yes'))]
        self.assertEqual(self.shown('nb', Status=[None, several]), [('Status', None, 'Venter, Ja')])
        self.assertEqual(self.shown('nb', Contacts=[None, audit.private('kari@example.com', 'Email')]),
                         [('Kontaktpersoner', None, 'E-post: Privat tekst')])

    def test_the_name_of_a_column_that_has_a_context(self):
        """A site's "State" is its county ("Fylke"), a sensor's its status; a placement's "Title" is a job ("Stilling"),
        a task's its heading. The entry's keys stay the plain words others search it by."""
        self.assertEqual(self.shown('nb', 'site', State=[None, 'Troms']), [('Fylke', None, 'Troms')])
        self.assertEqual(self.shown('nb', 'device', State=[None, 'x']), [('Status', None, 'x')])
        self.assertEqual(self.shown('nb', 'placement', Title=[None, 'Røkter']), [('Stilling', None, 'Røkter')])
        self.assertEqual(self.shown('nb', 'task', Title=[None, 'Røkt']), [('Tittel', None, 'Røkt')])
        self.assertEqual(self.shown('en', 'site', State=[None, 'Troms']), [('State', None, 'Troms')])

    def test_a_records_field_gives_its_label(self):
        site = Site(status=Site.Status.CLOSED)
        self.assertEqual(audit.choice(site, 'status'), {'msgid': 'Closed'})
        self.assertIsNone(audit.choice(Site(type=''), 'type'))


class NobodyStoresTheWordsAloneTests(SimpleTestCase):
    def test_no_code_logs_the_words_of_a_display_method(self):
        """`message(record.get_status_display())` has lost the label's context: `audit.choice(record, 'status')` keeps it."""
        found = [f'{path.relative_to(settings.BASE_DIR)}: {hit.group(0)}'
                 for app in ('alarms', 'config', 'core', 'experiments', 'farm', 'hr', 'inventory', 'knowledge', 'messaging',
                             'monitoring', 'reports', 'sensors', 'tasks')
                 for path in sorted((Path(settings.BASE_DIR) / app).rglob('*.py')) if 'test' not in path.name
                 for hit in re.finditer(r'\bmessage\([\w.\[\]]*get_\w+_display\(\)\)', path.read_text(encoding='utf-8'))]
        self.assertEqual(found, [])


class OneEnglishWordTwoMeaningsTests(SimpleTestCase):
    """Words one English label shares: each is said as what it is (docs/i18n.md)."""

    def test_closed_done_primary_restored_and_counted(self):
        from alarms.models import ClearCause
        from experiments.models import Status
        from farm.models import EquipmentSystem, SiteContact
        from inventory.models import LineKind
        from sensors.models.binding import Role

        words = {
            'nb': ('Avsluttet', 'Stengt', 'Primær', 'Hovedkontakt', 'Primær', 'Gjenopprettet', 'Telt'),
            'tr': ('Kapatıldı', 'Kapalı', 'Birincil', 'Birincil', 'Birincil', 'Düzeldi', 'Sayıldı'),
            'en': ('Closed', 'Closed', 'Primary', 'Primary', 'Primary', 'Restored', 'Counted'),
        }
        for language, expected in words.items():
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(tuple(str(label) for label in (
                    Status.CLOSED.label, Site.Status.CLOSED.label, Role.PRIMARY.label,
                    SiteContact._meta.get_field('is_primary').verbose_name,
                    EquipmentSystem._meta.get_field('is_primary').verbose_name,
                    ClearCause.RESTORED.label, LineKind.COUNT.label)), expected)

    def test_a_field_for_one_species_says_one(self):
        """Every field that points at one species reads "Art" (Species is one word in English for one and many): a batch's
        form said "Arter". A document's list of species keeps the plural."""
        from farm.forms.stock import BatchInputForm
        one, many = {}, {}
        with translation.override('nb'):
            for model in apps.get_models():
                for field in (*model._meta.fields, *model._meta.many_to_many):
                    if field.related_model is Species and str(field.verbose_name) in ('Art', 'Arter'):
                        (many if field.many_to_many else one)[f'{model.__name__}.{field.name}'] = str(field.verbose_name)
            self.assertIn('Batch.species', one)
            self.assertEqual((set(one.values()), set(many.values())), ({'Art'}, {'Arter'}))
            self.assertEqual(str(BatchInputForm.base_fields['species'].label), 'Art')
