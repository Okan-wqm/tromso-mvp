"""The product's own words in the log's names and lines are said in the reader's language (core.logsaid): what an entry's name says
in a language is what the record itself says in it, for every kind of record the product names; and a search of the log finds
an entry by the words its page shows."""
import inspect
import re
from unittest import mock

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from core import audit, logsaid, logwords
from core.models import AuditLog

LANGUAGES = ('en', 'nb', 'tr')
# Kinds of record whose own name holds a word of the product's and that the log keeps as it is, with why.
UNSAID = {
    'AuditLog': 'an entry, never the record of one', 'AccessEvent': 'its own page', 'AccountMail': 'a queue, not logged by name',
    'SignIn': 'its own page', 'Level': 'a row of an experiment', 'Member': 'a row of an experiment: its Team line says it',
    'ExperimentShare': 'a row of an experiment: its Shares line says it', 'FeedSuitability': 'a row of a feed: its line says it',
    'MedicineWithdrawal': 'a row of a medicine: its Withdrawal line says it', 'InventoryLot': 'named by the store: its item and number',
    'MonitorBoardUnit': 'a row of a board', 'LossPlacement': 'the table of causes of loss: its two words are fields of the entry',
    'ResistanceSuspicion': 'a row of a report', 'SensitivityTest': 'a row of a report', 'UnitAnswer': 'a row of a report',
    'HandlingAcknowledgement': 'never the record of an entry', 'WithdrawalAcknowledgement': 'never the record of an entry',
    'PrescriptionCopy': 'never the record of an entry',
    'TreatmentEffect': 'never the record of an entry', 'TreatmentMove': 'never the record of an entry',
    'WithdrawalCase': 'never the record of an entry', 'WithdrawalCaseStep': 'never the record of an entry',
    'EquipmentType': 'the catalogue, made by the product', 'InventoryItem': 'a product’s name; "(retired)" only when it is taken away',
    'ShiftAssignment': 'a person, a day and a shift', 'Shift': 'a shift’s own name',
}


def shown(language, kind, name):
    with translation.override(language):
        return logwords.name(kind, name)


class TheRecordsOwnNameTests(TestCase):
    """Every record of the test world (core/test_world.py) whose name holds the product's words."""
    @classmethod
    def setUpTestData(cls):
        from core.test_world import MOMENT, feeding_ops_world, harvest_ops_world, health_ops_world, world
        with mock.patch('django.utils.timezone.now', return_value=MOMENT):
            cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
            world(cls.admin, cls.client_class())
            feeding_ops_world(cls.admin)
            health_ops_world(cls.admin)
            harvest_ops_world(cls.admin)

    def setUp(self):
        from core.test_world import MOMENT
        clock = mock.patch('django.utils.timezone.now', return_value=MOMENT)
        clock.start()
        self.addCleanup(clock.stop)

    def test_a_record_named_by_itself(self):
        kinds = set()
        for model in apps.get_models():
            kind = audit.english(audit.entity_type_of(model))
            if kind not in logsaid.NAMES or model._meta.proxy:
                continue
            for record in model._base_manager.all()[:60]:
                kept = audit.english(record)
                for language in ('nb', 'tr'):
                    with self.subTest(kind=kind, name=kept, language=language), translation.override(language):
                        own = str(record)
                        if species := getattr(record, 'species', None):         # the log keeps a species' English name
                            own = own.replace(species.shown_name, species.common_name)
                        self.assertEqual(logwords.name(kind, kept), logwords._turned(logwords.NAMES.get(kind, ()), own))
                kinds.add(kind)
        self.assertGreater(len(kinds), 12, kinds)

    def test_a_record_named_by_its_writer(self):
        """The writers' own functions (`audit.in_english`), asked in the reader's language for once."""
        from farm.feeding import services as feeding
        from farm.health import services as health
        from farm.models import FeedingRecord, HealthEvent, LiceCount, StockOperation, Treatment, WaterMeasurement
        from farm.stock import services as stock
        from farm.water import services as water
        from inventory import services as store
        from inventory.models import InventoryOperation
        for kind, model, made_by in (('feeding record', FeedingRecord, feeding.label), ('treatment', Treatment, health.treatment_label),
                                     ('health event', HealthEvent, health.event_label), ('sea-lice count', LiceCount, health.count_label),
                                     ('water sample', WaterMeasurement, water.label), ('stock operation', StockOperation, stock.label),
                                     ('inventory operation', InventoryOperation, store.label)):
            records = list(model._base_manager.all()[:20])
            self.assertTrue(records, kind)
            for record in records:
                kept = made_by(record)
                for language in ('nb', 'tr'):
                    with self.subTest(name=kept, language=language), translation.override(language):
                        own = inspect.unwrap(made_by)(record)
                        self.assertNotEqual(own.partition(' · ')[0], kept.partition(' · ')[0])
                        self.assertEqual(logwords.name(kind, kept), logwords._turned(logwords.NAMES[kind], own))

    def test_a_search_finds_what_the_page_shows(self):
        self.client.force_login(self.admin)
        for language, asked, expected in (('tr', 'sayım', 'Count · '), ('tr', 'SAYIM · TS-01', 'Count · TS-01'), ('nb', 'telling', 'Count · '),
                                          ('nb', 'Behandling · TM-01', 'Treatment · TM-01'), ('en', 'count · ts', 'Count · TS-01'),
                                          ('tr', 'Yemleme · TT-02', 'Feeding · TT-02'), ('tr', 'Count · TS-01', 'Count · TS-01')):
            with self.subTest(language=language, asked=asked):
                self.client.cookies['django_language'] = language
                page = self.client.get(reverse('core:activity_log'), {'q': asked}).context['page']
                self.assertTrue([entry for entry in page if entry.entity_label.startswith(expected)], [e.entity_label for e in page])
                self.assertEqual([entry.entity_label for entry in page if not audit_finds(language, asked, entry)], [])


    def test_the_log_of_one_record_says_which(self):
        from farm.models import StockOperation
        found = AuditLog.objects.filter(entity_type='stock operation', entity_label__startswith='Harvest · ').first()
        self.assertTrue(StockOperation._base_manager.filter(pk=found.entity_id).exists())
        self.client.force_login(self.admin)
        self.client.cookies['django_language'] = 'tr'
        page = self.client.get(reverse('core:activity_log'), {'record': f'stock operation:{found.entity_id}'})
        self.assertRegex(page.context['record'], r'^Hasat · .* · \d\d\.\d\d\.\d{4}$')


def audit_finds(language, asked, entry):
    """Whether the entry's name holds what was asked, as it is stored or as the page shows it."""
    from core.find import matches
    return matches(asked, entry.entity_label) or matches(asked, shown(language, entry.entity_type, entry.entity_label))


class TheListsTests(SimpleTestCase):
    def test_every_kind_is_a_kind_of_record(self):
        kinds = {audit.english(audit.entity_type_of(model)) for model in apps.get_models()}
        self.assertEqual(set(logsaid.NAMES) - kinds, set())

    def test_every_word_is_said(self):
        for kind, made in logsaid.NAMES.items():
            for place, sources in made.places.items():
                for source in sources:
                    if callable(source) and not hasattr(source, '_proxy____cast'):
                        continue
                    for english, label in logsaid._words(source).items():
                        with self.subTest(kind=kind, word=english), translation.override('tr'):
                            self.assertEqual(logsaid._shown(source, english).casefold(), str(label).casefold())

    def test_every_record_whose_name_holds_a_word_of_the_products_is_decided(self):
        """A `__str__` that says a choice or a translated word: its kind is in logsaid.NAMES, or in UNSAID with why."""
        open_, seen = [], 0
        for model in apps.get_models():
            if model.__module__.startswith('django.') or '__str__' not in vars(model):
                continue
            if re.search(r'_display\(|\bgettext\(|\b_\(', inspect.getsource(model.__str__)):
                seen += 1
                if audit.english(audit.entity_type_of(model)) not in logsaid.NAMES and model.__name__ not in UNSAID:
                    open_.append(model.__name__)
        self.assertGreater(seen, 25)
        self.assertEqual(open_, [])


class LinesTests(SimpleTestCase):
    def test_the_lines_are_said_and_a_persons_words_are_not(self):
        for label, stored, nb, tr in (
                ('Stock lines', 'T-01 · B-1: -1100 fish at 12.5 g, Disease, weighed 13.75 kg; T-02 · B-1: +3 fish',
                 'T-01 · B-1: -1100 fisk på 12,5 g, Sykdom, veid til 13,75 kg; T-02 · B-1: +3 fisk',
                 'T-01 · B-1: -1100 balık, tanesi 12,5 g, Hastalık, tartılan 13,75 kg; T-02 · B-1: +3 balık'),
                ('Stock lines', 'T-01 · B-1: +100 fish at 12.5 g, weighed fish at 2 g',
                 'T-01 · B-1: +100 fisk på 12,5 g, weighed fish at 2 g', 'T-01 · B-1: +100 balık, tanesi 12,5 g, weighed fish at 2 g'),
                ('Stock lines', 'T-01 · B-1: weighed, average 12.5 g (30 fish, 0.375 kg), by Scale 2; T-02 · B-1: weighed, average 9 g',
                 'T-01 · B-1: veid, snitt 12,5 g (30 fisk, 0,375 kg), med Scale 2; T-02 · B-1: veid, snitt 9 g',
                 'T-01 · B-1: tartıldı, ortalama 12,5 g (30 balık, 0,375 kg), tartım: Scale 2; T-02 · B-1: tartıldı, ortalama 9 g'),
                ('Lines', 'TS-01 · Starter (F-1) · lot TL-1 (expires 2026-12-13): delivered +500 units at 12.5 NOK, prescription 77, '
                          'ordered for Site, north; TS-02 · Starter (F-1) · lot -: counted 7.25 kg',
                 'TS-01 · Starter (F-1) · parti TL-1 (utløper 13.12.2026): mottatt +500 enheter à 12,5 NOK, resept 77, bestilt til Site, '
                 'north; TS-02 · Starter (F-1) · parti -: telt 7,25 kg',
                 'TS-01 · Starter (F-1) · lot TL-1 (son kullanma 13.12.2026): teslim alındı +500 birim (birimi 12,5 NOK), reçete 77, '
                 'Site, north için sipariş edildi; TS-02 · Starter (F-1) · lot -: sayıldı 7,25 kg'),
                ('Feeding table', '0.5–2.5 g: 3 meals, 3 meals, FCR 1.05, uneaten 2.5 %, mortality 0.5 % a month; 8.5 °C 1.1 %, -0.5 °C 1.3 %',
                 '0,5–2,5 g: 3 meals, 3 måltider, FCR 1,05, uspist 2,5 %, dødelighet 0,5 % per måned; 8,5 °C 1,1 %, -0,5 °C 1,3 %',
                 '0,5–2,5 g: 3 meals, 3 öğün, FCR 1,05, yenmeyen %2,5, ayda %0,5 ölüm; 8,5 °C %1,1, -0,5 °C %1,3'),
                ('Withdrawal', 'Every species: 12.5 degree-days + 2.5 % safety margin = 13 degree-days or 1 day, whichever ends later, '
                               'from the product text (from the product text)',
                 'Alle arter: 12,5 døgngrader + 2,5 % sikkerhetsmargin = 13 døgngrader eller 1 dag, det som slutter sist, fra preparatomtalen '
                 '(from the product text)',
                 'Her balık türü: 12,5 gün-derece + %2,5 güvenlik payı = 13 gün-derece veya 1 gün, hangisi daha geç biterse, KÜB’den '
                 '(from the product text)'),
                ('Reorder levels', 'Net units: 4 units; Feed (F-1): 600.5 kg', 'Net units: 4 enheter; Feed (F-1): 600,5 kg',
                 'Net units: 4 birim; Feed (F-1): 600,5 kg'),
                ('Team', 'Ola Berg (Lead, 2026-12-01 09:00+00:00 to 2027-03-31 22:00+00:00); Kari (Lead)',
                 None, None)):
            for language, expected in (('nb', nb), ('tr', tr)):
                with self.subTest(label=label, language=language), translation.override(language):
                    said = logwords.value('record', label, stored)
                    if expected is None:
                        self.assertNotIn('Lead', said)
                        self.assertNotIn(' to ', said)
                    else:
                        self.assertEqual(said, expected)
            with self.subTest(label=label, language='en'), translation.override('en'):
                self.assertEqual(logwords.value('record', label, stored),
                                 logwords._turned(logwords.LINES[label], stored, as_written=True))

    def test_an_entry_says_its_name(self):
        entry = AuditLog(entity_type='stock operation', entity_label='Harvest · T-01 · Harvest · 2026-10-26')
        with translation.override('nb'):
            self.assertEqual(entry.shown_label(), 'Høsting · T-01 · Harvest · 26.10.2026')
