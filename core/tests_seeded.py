"""The texts the product writes into the farm's own rows (core.seeded): every one is named where the rule reads it and has its
Norwegian and Turkish; a page says it in the reader's language while it is the product's and as typed once the farm changed it;
an edit saved in Turkish stores no translation; a search finds the row by the words the page says."""
import html
import re

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import models
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from core import audit, seeded, ui
from core.catalogs import languages, load
from core.island_props import props_of
from core.language import save_account_language
from core.models import AuditLog
from farm.models import HandlingRule, ProductionDepartment, SamplingPoint, Site, Tank, WeightSource
from farm.tests.helpers import make_species, stock_fish
from hr.models import Employee, Holiday
from reports.models import OpenQuestion

LOOKS = ('classic', 'next')
# The texts a new database holds that are said as they stand in every language, and why: {model: {field: why}}.
AS_WRITTEN = {
    'farm.EquipmentType': {'name': 'its own msgids (EquipmentType.__str__)', 'description': 'its own msgids (the equipment form)'},
    'farm.HealthControlRule': {'reference': 'the name of a Norwegian law'},
    'farm.LiceRule': {'reference': 'the name of a Norwegian law'},
    'monitoring.CardTemplate': {'name': 'its own msgids, never edited (CardTemplate.shown_name)'},
    'reports.LossCategory': {'name': 'the authority’s own category', 'words': 'the authority’s own words'},
    'reports.LossPlacement': {'cause': 'a code, said by the code’s own list', 'basis': 'the authority’s own words'},
    'reports.OpenQuestion': {'authority': 'the name of an authority'},
    'sensors.QualityFlag': {'name': 'a code of the ingest'},
}
WORDS = re.compile(r'[^\W\d_]{2}')


class EverySeedTests(TestCase):
    """A new seed with words of its own fails here until it is named in config/seeded.py and has its translations."""

    def written(self):
        """[(model label, field, text)]: what stands in the rows of a new database, codes, choices and the log's own rows apart."""
        for model in apps.get_models():
            if model._meta.app_label in ('auth', 'contenttypes', 'sessions', 'admin') or model._meta.label.startswith('core.'):
                continue
            fields = [field for field in model._meta.concrete_fields if isinstance(field, (models.CharField, models.TextField))
                      and not field.choices and field.name not in ('code', 'layout')]
            for row in model._base_manager.only(*(field.name for field in fields)) if fields else ():
                for field in fields:
                    if WORDS.search(getattr(row, field.attname) or ''):
                        yield model._meta.label, field.name, getattr(row, field.attname)

    def test_every_text_a_new_database_holds_is_the_rules_or_stays_for_a_reason(self):
        found = set(self.written())
        for label, field, text in sorted(found):
            with self.subTest(model=label, field=field, text=text[:60]):
                if field not in AS_WRITTEN.get(label, {}):
                    self.assertIn(text, seeded.seeds().get(label, {}).get(field, ()), 'name this seed in config/seeded.py')
        for label, fields in seeded.seeds().items():
            if label not in ('farm.SamplingPoint', 'hr.Holiday'):      # written with a unit, and when HR asks for them
                for field in fields:
                    self.assertTrue(any(each[:2] == (label, field) for each in found), f'{label}.{field} is no longer seeded')

    def test_every_text_has_its_norwegian_and_turkish_with_the_same_figures_and_fits_its_column(self):
        catalogs = {language: load(language) for language in languages()}
        for label, fields in seeded.seeds().items():
            for name, texts in fields.items():
                room = apps.get_model(label)._meta.get_field(name).max_length
                for text in texts:
                    for language, catalog in catalogs.items():
                        with self.subTest(text=text[:60], language=language):
                            said = catalog.get(text).string if catalog.get(text) else ''
                            self.assertTrue(said, 'translate it in the .po file')
                            self.assertLessEqual(len(said), room, 'the edit form takes no more')
                            self.assertEqual(sorted(re.findall(r'\d+', said)), sorted(re.findall(r'\d+', text)))

    def test_a_new_units_points_and_norways_holidays_are_the_rules(self):
        from farm.water.points import DEFAULTS
        from hr import norway
        names = seeded.seeds()['farm.SamplingPoint']['name']
        self.assertTrue({name for points in DEFAULTS.values() for _kind, name in points} <= set(names))
        for year in range(2026, 2060):
            for _day, name in norway.public_holidays(year):
                self.assertIn(name, seeded.seeds()['hr.Holiday']['name'])


class SeededCase(TestCase):
    """A platform admin who reads in the language asked, in either look."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('kari', password='x')
        self.client.force_login(self.user)

    def read(self, language):
        save_account_language(self.user, language)

    def page(self, url, language, look='classic', **query):
        self.read(language)
        return self.client.get(url, {**query, ui.PARAM: look})

    def assertShows(self, answer, *words, never=()):
        """The page's own HTML and the props of its islands (JSON, where a letter outside ASCII is an escape) hold each of `words`."""
        self.assertEqual(answer.status_code, 200)
        held = re.sub(r'\\u([0-9a-f]{4})', lambda code: chr(int(code[1], 16)), html.unescape(answer.content.decode()))
        for each in words:
            self.assertIn(each, held)
        for each in never:
            self.assertNotIn(each, held)

    def made_unit(self):
        from farm.water.points import create_defaults
        site = Site.objects.create(name='North', code='NO')
        hall = ProductionDepartment.objects.create(site=site, name='Hall', code='HA')
        unit = Tank.objects.create(production_department=hall, code='T-01', name='One', kind='tank', water_type='freshwater',
                                   material='fiberglass', shape='circular', diameter='5', depth='2', max_density_kg_m3='50')
        create_defaults(self.user, unit)
        return unit


class SaidOnThePagesTests(SeededCase):
    def assertSaid(self, url, **said):
        """`said`: {language: the words}: every list in both looks says its own and no other's."""
        for look in LOOKS:
            for language, words in said.items():
                with self.subTest(url=url, look=look, language=language):
                    self.assertShows(self.page(url, language, look), words, never={*said.values()} - {words})

    def test_lists_say_the_products_texts_in_the_readers_language(self):
        self.assertSaid(reverse('farm:weightsource_list'), en='Fish netted and weighed by hand', nb='Fisk håvet og veid for hånd',
                        tr='Kepçeyle alınıp elle tartılan balık')
        self.assertSaid(reverse('farm:handlingrule_list'), en='Starting value: check it with your veterinarian.',
                        nb='Startverdi: kontroller den med veterinæren din.', tr='Başlangıç değeri: veterinerinizle kontrol edin.')
        for url in ('hr:workingtimegroup_list', 'hr:schedulingsettings_list'):
            self.assertSaid(reverse(url), en='Shift, night or weekend work', nb='Skift-, natt- eller helgearbeid',
                            tr='Vardiyalı, gece veya hafta sonu çalışması')
        self.assertSaid(reverse('hr:workingtimegroup_list'), en='Working Environment Act § 10-4 (5)',
                        nb='Arbeidsmiljøloven § 10-4 (5)', tr='Çalışma Ortamı Yasası § 10-4 (5)')
        self.assertSaid(reverse('reports:openquestion_list'), en='Sea-lice duty: which species (R33)',
                        nb='Lakselusplikten: hvilke arter (R33)', tr='Deniz biti yükümlülüğü: hangi türler (R33)')
        self.assertSaid(reverse('reports:openquestion_list'), en='for the lice duty', nb='når det gjelder lakselusplikten',
                        tr='bit yükümlülüğü bakımından')

    def test_a_row_the_farm_changed_is_shown_as_typed_in_every_language(self):
        WeightSource.objects.update(notes='Netted with the big net')
        HandlingRule.objects.update(note='The vet, November 2026')
        OpenQuestion.objects.filter(code='Q11').update(question='Is charr laksefisk?')
        for look in LOOKS:
            for language in ('en', 'nb', 'tr'):
                with self.subTest(look=look, language=language):
                    self.assertShows(self.page(reverse('farm:weightsource_list'), language, look), 'Netted with the big net')
                    self.assertShows(self.page(reverse('farm:handlingrule_list'), language, look), 'The vet, November 2026')
                    self.assertShows(self.page(reverse('reports:openquestion_list'), language, look), 'Is charr laksefisk?')

    def test_a_read_page_and_an_edit_page_say_it_too(self):
        source = WeightSource.manual()
        for look in LOOKS:
            for address in ('farm:weightsource_detail', 'farm:weightsource_edit'):
                with self.subTest(look=look, address=address):
                    self.assertShows(self.page(reverse(address, args=[source.pk]), 'tr', look), 'Elle tartılan örnek',
                                     never=['Manual sample'])

    def test_a_point_is_named_in_the_readers_language_wherever_it_is_named(self):
        unit = self.made_unit()
        with translation.override('nb'):
            self.assertEqual([str(point) for point in SamplingPoint.objects.order_by('name')],
                             ['T-01 › Bunnavløp', 'T-01 › Innløp', 'T-01 › Midten', 'T-01 › Sideutløp'])
        SamplingPoint.objects.filter(kind='side_outlet').update(name='By the door')
        for look in LOOKS:
            for address in (reverse('farm:samplingpoint_list'), reverse('farm:water_round')):
                with self.subTest(look=look, address=address):
                    answer = self.page(address, 'nb', look, **({'site': str(unit.production_department.site_id)} if 'round' in address else {}))
                    self.assertShows(answer, 'Midten', never=['Middle'])
            self.assertShows(self.page(reverse('farm:samplingpoint_list'), 'nb', look), 'By the door')

    def test_a_choice_names_it(self):
        """The weighing's sources, an employee's working time groups, a sensor's places: as the lists do."""
        unit = self.made_unit()
        species = make_species()
        stock_fish(self.user, unit, species=species)
        WeightSource.objects.create(name='Camera', code='camera')
        for look in LOOKS:
            self.assertShows(self.page(reverse('farm:stock_weighing', args=[unit.pk]), 'tr', look), 'Elle tartılan örnek', 'Camera',
                             never=['Manual sample'])
            self.assertShows(self.page(reverse('hr:employee_create'), 'nb', look), 'Skift-, natt- eller helgearbeid (SHIFT38)',
                             never=['night or weekend work'])


class EditedTests(SeededCase):
    """The edit form shows the words the page says and stores the product's text again while nobody changed it."""

    def save(self, language, **changed):
        source = WeightSource.manual()
        self.read(language)
        form = self.client.get(reverse('farm:weightsource_edit', args=[source.pk])).context['form']
        data = {name: form[name].value() for name in ('name', 'code', 'notes', 'version')}
        answer = self.client.post(reverse('farm:weightsource_edit', args=[source.pk]), {**data, **changed})
        self.assertEqual(answer.status_code, 302)
        source.refresh_from_db()
        return source

    def test_a_save_in_turkish_stores_no_translation(self):
        before = WeightSource.manual()
        after = self.save('tr', notes='Kepçe ile')
        self.assertEqual((after.name, after.notes), (before.name, 'Kepçe ile'))
        entry = AuditLog.objects.filter(entity_type='weight source').latest('created_at')
        self.assertEqual(entry.changes, {'Notes': [before.notes, 'Kepçe ile']})
        with translation.override('nb'):
            self.assertEqual((after.shown_name, after.shown_notes), ('Manuell prøve', 'Kepçe ile'))

    def test_a_form_drawn_in_one_language_and_sent_in_another_stores_none_either(self):
        after = self.save('nb', name='Elle tartılan örnek', notes='x')
        self.assertEqual(after.name, 'Manual sample')

    def test_what_the_person_typed_is_stored(self):
        self.assertEqual(self.save('tr', name='Elle tartım').name, 'Elle tartım')
        with translation.override('en'):
            self.assertEqual(WeightSource.manual().shown_name, 'Elle tartım')
        # the farm's words now: the product's translation typed over them is the farm's too
        self.assertEqual(self.save('tr', name='Elle tartılan örnek').name, 'Elle tartılan örnek')

    def test_a_point_saved_in_norwegian_keeps_its_name(self):
        unit = self.made_unit()
        point = unit.sampling_points.get(kind='inlet')
        self.read('nb')
        url = reverse('farm:samplingpoint_edit', args=[point.pk])
        form = self.client.get(url).context['form']
        data = {name: form[name].value() for name in form.fields if form[name].value() not in (None, False)}
        self.assertEqual(data['name'], 'Innløp')
        self.assertEqual(self.client.post(url, {**data, 'flow_m3_h': '12,5'}).status_code, 302)
        point.refresh_from_db()
        self.assertEqual((point.name, str(point.flow_m3_h)), ('Inlet', '12.50'))


class HistoryTests(SeededCase):
    def shown(self, entity_type, language, **changes):
        entry = AuditLog.objects.create(user_name='kari', action='update', entity_type=entity_type, entity_id='1',
                                        entity_label='x', changes=changes)
        with translation.override(language):
            return [(old, new) for _label, old, new in entry.shown_changes()]

    def test_the_log_keeps_the_english_and_says_it_in_the_readers_language(self):
        note = HandlingRule.objects.get(kind='harvest').note
        self.assertEqual(self.shown('handling rule', 'en', **{'Source of the value': [note, 'The vet']}), [(note, 'The vet')])
        (old, new), = self.shown('handling rule', 'nb', **{'Source of the value': [note, 'The vet']})
        self.assertTrue(old.startswith('Startverdi: kontroller den'))
        self.assertEqual(new, 'The vet')
        self.assertEqual(self.shown('weight source', 'tr', Name=['Manual sample', 'Camera']), [('Elle tartılan örnek', 'Camera')])

    def test_a_record_it_points_at_is_named_and_the_same_word_elsewhere_is_not(self):
        label = audit.english(Employee._meta.get_field('working_time_group').verbose_name)
        self.assertEqual(self.shown('employee', 'nb', **{label: ['Shift, night or weekend work (SHIFT38)', 'Rota (R1)']}),
                         [('Skift-, natt- eller helgearbeid (SHIFT38)', 'Rota (R1)')])
        self.assertEqual(self.shown('site', 'nb', Name=['Inlet', 'Manual sample']), [('Inlet', 'Manual sample')])


class SearchTests(SeededCase):
    def found(self, address, language, query):
        """The rows each look's list shows, which are the same."""
        kept = []
        for look in LOOKS:
            kept.append(list(self.page(reverse(address), language, look, q=query).context['objects']))
        self.assertEqual(kept[0], kept[1])
        return kept[0]

    def test_a_search_finds_the_row_by_the_words_the_person_sees(self):
        manual = WeightSource.manual()
        self.assertEqual(self.found('farm:weightsource_list', 'nb', 'håvet'), [manual])
        self.assertEqual(self.found('farm:weightsource_list', 'tr', 'ELLE TARTILAN'), [manual])
        self.assertEqual(self.found('farm:weightsource_list', 'en', 'håvet'), [])
        self.assertEqual([each.code for each in self.found('hr:workingtimegroup_list', 'nb', 'helgearbeid')], ['SHIFT38'])
        self.assertEqual([each.code for each in self.found('reports:openquestion_list', 'tr', 'alp alabalığı')], ['Q11'])
        self.assertEqual({each.kind for each in self.found('farm:handlingrule_list', 'nb', 'ferskvannsbad')}, {'treatment'})
        WeightSource.objects.update(notes='x')
        self.assertEqual(self.found('farm:weightsource_list', 'nb', 'håvet'), [])

    def test_a_point_is_found_through_what_is_bound_to_it_too(self):
        self.made_unit()
        self.assertEqual([each.name for each in self.found('farm:samplingpoint_list', 'nb', 'innløp')], ['Inlet'])
        self.assertEqual(str(seeded.matching(SamplingPoint, 'nothing', ['name'])), '(AND: )')
        from sensors.models import Binding
        with translation.override('nb'):
            self.assertEqual(str(seeded.matching(Binding, 'innløp', ['channel__code', 'point__name'])),
                             "(AND: ('point__name__in', ['Inlet']))")


class WrittenInEnglishTests(SeededCase):
    """What the product writes itself stays English at rest, whoever asks for it."""

    def test_norways_holidays_are_said_in_every_language(self):
        self.read('nb')
        year = self.client.get(reverse('hr:holiday_norway')).context['form'].fields['year'].choices[-1][0]
        self.client.post(reverse('hr:holiday_norway'), {'year': year, 'days': [f'{year}-12-25']})
        self.assertEqual(Holiday.objects.get().name, 'Christmas Day')
        for look in LOOKS:
            self.assertShows(self.page(reverse('hr:holiday_list'), 'nb', look), 'Første juledag')
            self.assertShows(self.page(reverse('hr:holiday_list'), 'en', look), 'Christmas Day')
        self.assertEqual(self.found_in_norwegian(), 1)

    def found_in_norwegian(self):
        return len(self.page(reverse('hr:holiday_list'), 'nb', q='juledag').context['objects'])

    def test_what_is_put_at_a_point_is_logged_in_english(self):
        from types import SimpleNamespace

        from sensors.bindings import _target_label
        from sensors.models import Binding, Role
        unit = self.made_unit()
        binding = Binding(point=unit.sampling_points.get(kind='middle'), role=Role.PRIMARY)
        with translation.override('nb'):
            self.assertEqual(_target_label(binding), 'T-01 › Middle (Primary)')
            self.assertIsNone(_target_label(None))
            self.assertEqual(seeded.words(Site, 'name', SimpleNamespace), SimpleNamespace)

    def test_a_question_is_asked_in_the_filers_language_and_logged_in_english(self):
        question = OpenQuestion.objects.get(code='Q11')
        with translation.override('nb'):
            self.assertTrue(question.asked().startswith('Er røye «laksefisk»'))
            with audit.source_language():
                self.assertEqual(question.asked(), question.question)


class IslandTests(SeededCase):
    def test_the_list_island_is_handed_the_words(self):
        answer = self.page(reverse('farm:weightsource_list'), 'tr', 'next')
        row, = props_of(answer.content.decode(), 'list-page')['table']['rows']
        self.assertIn('Elle tartılan örnek', str(row))
        self.assertNotIn('Manual sample', str(row))
