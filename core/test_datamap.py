"""The data map (core.datamap): every table has a screen that fills, changes, deletes and shows it, every user column is
on a form or says why not, and docs/data-map.md and .json are what the code says now. A table, a column or a form field
added without its declaration fails here, naming the model and where to declare it."""
import sys
from contextlib import ExitStack
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from unittest import mock

from django import forms
from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import models
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import isolate_apps

from . import datamap, readers
from .crud import INFORMATION, Resource
from .datamap import Screen, computed, gap, no


def messages(screens=None, **patched):
    """The problems of a map built with `screens` declared instead of the project's (None: the project's), and with
    the functions named in `patched` replaced."""
    with ExitStack() as stack:
        if screens is not None:
            stack.enter_context(mock.patch.object(datamap, 'declarations', return_value=screens))
        for name, replacement in patched.items():
            stack.enter_context(mock.patch.object(datamap, name, replacement))
        return datamap.build()[0].problems


# What a form is told before it draws every box it has.
TOLD = {'farm.Tank': [{'kind': 'tank'}, {'kind': 'pond', 'pond_type': 'lined'}, {'kind': 'cage'}],
        'farm.SamplingPoint': [{'kind': 'outlet'}, {'kind': 'depth'}]}


def boxes_of(tab, name):
    """The boxes of the column `name` on a tab's form, told what draws them (a unit's kind, a point's)."""
    forms = [tab.form_class(initial=told) for told in TOLD.get(tab.model._meta.label, [{}])]
    return [form.fields[name] for form in forms if name in form.fields]


class InformationTests(TestCase):
    """Forms ask the database for their choices, so these need one."""

    def test_a_column_marked_as_information_says_so_beside_its_box(self):
        marked = 0
        for label, screen in datamap.declarations().items():
            model = {model._meta.label: model for model in datamap.project_models()}[label]
            for name, reason in screen.unread.items():
                if reason.kind != 'information':
                    continue
                for tab in datamap.tabs_of(model):
                    with self.subTest(column=f'{label}.{name}'):
                        boxes = boxes_of(tab, name)
                        self.assertTrue(boxes, 'no form draws its box')
                        for box in boxes:
                            self.assertIn(str(INFORMATION), str(box.help_text))
                        marked += 1
        self.assertGreater(marked, 5)

    def test_a_box_no_rule_follows_says_so_too(self):
        """A column a list shows or a check reads (a system's status, a sensor's address) has a reader, so the map cannot
        name it: its form does (TabbedForm.words_only)."""
        named = {f'{tab.model._meta.label}.{name}': ' '.join(str(box.help_text) for box in boxes_of(tab, name))
                 for tab in Resource.registry for name in getattr(tab.form_class, 'words_only', ())}
        self.assertLessEqual({'farm.System.status', 'farm.Equipment.status', 'farm.SamplingPoint.flow_share_pct',
                              'sensors.Channel.address_protocol', 'sensors.Channel.address'}, set(named))
        for name, text in named.items():
            with self.subTest(box=name):
                self.assertIn('Information only', text)


class DataMapTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import_module(settings.ROOT_URLCONF)    # declares every tab
        cls.screens = datamap.declarations()

    def test_the_projects_apps_are_found_from_where_their_code_lives(self):
        found = {config.label for config in datamap.project_apps()}
        self.assertTrue({'core', 'farm', 'inventory', 'knowledge', 'messaging', 'reports', 'tasks'} <= found, found)
        self.assertFalse(found & {'auth', 'admin', 'contenttypes', 'sessions'}, found)

    def test_a_python_environment_kept_inside_the_project_does_not_make_djangos_apps_the_projects(self):
        # On a developer's machine the virtual environment sits in the project directory: Django's own apps
        # (admin, auth, sessions) then live "under" it. Pretend the project root is the environment's parent.
        datamap.project_apps.cache_clear()
        try:
            with override_settings(BASE_DIR=Path(sys.prefix).resolve().parent):
                found = {config.label for config in datamap.project_apps()}
        finally:
            datamap.project_apps.cache_clear()
        self.assertFalse(found & {'auth', 'admin', 'contenttypes', 'sessions'}, found)

    def test_every_table_has_a_screen_path_and_every_column_a_reason(self):
        found = datamap.problems()
        self.assertEqual(found, [], 'The data map is incomplete (README, "Data map"):\n- ' + '\n- '.join(found))

    def test_every_column_is_read_and_seen_or_says_why(self):
        """A question answered for nothing, and a limit nothing follows, are found the day they are written (the cross check
        of 2026-12: a system's largest biomass was typed and compared with nothing)."""
        found = datamap.reading_problems()
        self.assertEqual(found, [], 'A column has no reader or no page (README, "Data map"):\n- ' + '\n- '.join(found))

    def test_a_column_nothing_reads_fails_and_an_entry_whose_reader_is_there_goes(self):
        def said(**screens):
            with mock.patch.object(datamap, 'declarations', return_value={**self.screens, **{
                    label.replace('_', '.', 1): screen for label, screen in screens.items()}}):
                return datamap.reading_problems()

        found = said(farm_Feed=Screen())
        self.assertTrue(any(line.startswith('farm.Feed.ash_pct is read by nothing') and 'farm/screens.py' in line
                            for line in found), found)
        # `vessel` is a column of a planned harvest too: what reads the plan's proves nothing for the harvest's
        found = said(farm_HarvestRecord=replace(self.screens['farm.HarvestRecord'], unread={}, unseen={}))
        self.assertEqual({line.split(' is ')[0] for line in found}, {'farm.HarvestRecord.vessel'})
        self.assertEqual(len(found), 2)                 # it has no reader, and no page
        found = said(farm_Site=replace(self.screens['farm.Site'], unread={
            **self.screens['farm.Site'].unread, 'timezone': datamap.given('XCK-0: a reader is being built')}))
        self.assertTrue(any('farm.Site.timezone has a reader now' in line and 'remove it' in line for line in found), found)

    def test_an_entry_goes_only_when_the_reader_names_the_table(self):
        """A name one table has counts wherever it stands, so nobody is asked for a reader that is there; an entry is taken
        away on more: a page that draws a voided stock movement's `voided_by` reads no probe day's."""
        from farm.models import ProbeDay
        column = ProbeDay._meta.get_field('voided_by')
        for road, sure in (('row', []), ('probe_day', ['farm/page.py'])):
            reading = readers.Reading()
            reading.names['voided_by'].add(road)
            with self.subTest(road=road), mock.patch.object(readers, '_by_name', return_value={
                    'voided_by': [('farm/page.py', reading)]}):
                self.assertEqual(readers.of(ProbeDay, column), ['farm/page.py'])
                self.assertEqual(readers.of(ProbeDay, column, sure=True), sure)

    def test_a_part_a_tabs_page_draws_reads_its_table(self):
        """How a report was filed is drawn by a part its page and its paper share, and the map said nobody sees it. The parts of
        the pages every tab starts with are no table's own: they would answer for every `note` there is."""
        from reports.models import Report
        channel = readers.of(Report, Report._meta.get_field('channel'))
        self.assertIn('templates/reports/_standing.html', readers.pages(channel))
        said = readers.readings()['templates/crud/_read_parts.html'].said
        self.assertEqual({word for word in said if word.endswith('.html')}, {'crud/_read_parts.html'})

    def test_a_last_word_two_tables_share_leads_to_the_one_of_the_files_own_app(self):
        """A task's note and the note on an alarm's acknowledgement both end in `note`: each is seen on its own app's page."""
        from alarms.models import AcknowledgementNote
        from tasks.models import TaskNote
        task_note = readers.pages(readers.of(TaskNote, TaskNote._meta.get_field('body')))
        self.assertIn('templates/tasks/_task_drawer.html', task_note)
        self.assertEqual([path for path in task_note if path.startswith(('alarms/', 'templates/alarms/'))], [])
        self.assertIn('templates/alarms/alarm_detail.html',
                      readers.pages(readers.of(AcknowledgementNote, AcknowledgementNote._meta.get_field('note'))))

    def test_a_reader_is_a_file_that_takes_the_value(self):
        def names(text, path='farm/stock/read.py'):
            reading = readers.Reading()
            readers._Python(reading, models_file='models' in path).visit(readers._module(text, Path(path)))
            return set(reading.names) | reading.quoted

        for text, read in (
                ('x = batch.strain', True), ("rows.values('strain')", True), ("rows.filter(strain__in=['a'])", True),
                ("getattr(batch, 'strain')", True), ('batch.strain = typed', False), ("Batch(strain='a')", False),
                ("LOGGED = ['strain']", False), ("audit.snapshot(batch, ['strain'])", False),
                ("strain = form.cleaned_data['strain']", False), ("rows.create(strain='a')", False)):
            with self.subTest(text=text):
                self.assertEqual('strain' in names(text), read)
        model = ('class Batch(AuditedModel):\n    strain = models.CharField()\n    class Meta:\n'
                 '        constraints = [check(Q(strain=""))]\n    def clean(self):\n        return self.strain\n')
        self.assertNotIn('strain', names(model, 'farm/models/stock.py'))
        self.assertIn('strain', names(model + '    def label(self):\n        return self.strain\n', 'farm/models/stock.py'))

    def test_every_table_of_the_project_is_on_the_map(self):
        built = datamap.build()[0]
        self.assertEqual({model._meta.label for model in datamap.project_models()}, set(built.tables))

    def test_the_committed_files_are_what_the_code_says_now(self):
        try:
            call_command('data_map', '--check', stdout=mock.MagicMock())
        except CommandError as error:
            self.fail(f'{error}')

    def test_a_stale_file_fails_the_check(self):
        with mock.patch.object(datamap.MARKDOWN.__class__, 'read_bytes', return_value=b'old'):
            with self.assertRaisesMessage(CommandError, 'out of date'):
                call_command('data_map', '--check', stdout=mock.MagicMock())

    def test_the_map_is_reproducible(self):
        first, second = datamap.build(), datamap.build()
        self.assertEqual(first[1:], second[1:])

    # -- the rules fail when they should -------------------------------------------------------------------------
    def test_a_table_without_a_declaration_names_the_model_and_where_to_declare_it(self):
        declared = {label: screen for label, screen in self.screens.items() if label != 'farm.Batch'}
        found = ' '.join(messages(declared))
        self.assertIn('farm.Batch has no create path', found)
        self.assertIn('farm/screens.py', found)
        self.assertIn("SCREENS['Batch']", found)

    def test_a_declaration_of_a_table_that_is_not_there_fails(self):
        found = messages({**self.screens, 'farm.Nothing': Screen()})
        self.assertTrue(any('farm.Nothing' in line and 'not a table' in line for line in found), found)

    def test_a_declared_view_that_no_route_answers_to_fails(self):
        def orphan(request):
            pass
        found = messages({**self.screens, 'farm.Batch': Screen(create=(orphan,), edit=no('x'), delete=no('x'),
                                                               read=no('x'))})
        self.assertTrue(any('farm.Batch' in line and 'no route' in line for line in found), found)

    def test_a_column_on_a_form_must_not_be_declared_away(self):
        found = messages({**self.screens, 'farm.Site': Screen(columns={'name': gap('no field')})})
        self.assertTrue(any('farm.Site.name' in line and 'stale' in line for line in found), found)

    def test_a_column_on_no_form_must_say_why(self):
        found = messages({**self.screens, 'farm.Site': Screen()})
        self.assertTrue(any(line.startswith('farm.Site:') and 'is_active' in line and 'nothing says why' in line
                            for line in found), found)

    def test_a_declared_reason_for_a_column_that_does_not_exist_fails(self):
        found = messages({**self.screens, 'farm.Site': Screen(columns={
            **self.screens['farm.Site'].columns, 'nothing': computed('x')})})
        self.assertTrue(any("'nothing'" in line and 'not a column' in line for line in found), found)

    @isolate_apps('core')
    def test_a_new_model_fails_until_it_is_declared(self):
        class Experiment(models.Model):
            name = models.CharField(max_length=20)

            class Meta:
                app_label = 'core'

        found = messages(project_models=lambda: [Experiment])
        text = ' '.join(found)
        self.assertIn('core.Experiment has no create path', text)
        self.assertIn('core.Experiment has no read path', text)
        self.assertIn('core/screens.py', text)
        self.assertIn("SCREENS['Experiment']", text)
        self.assertIn('core.Experiment: name is on no form', text)
        self.assertIn('database viewer does not show', text)    # its app must be in config/database.py

    @isolate_apps('core')
    def test_a_form_field_that_is_not_a_column_fails(self):
        class Experiment(models.Model):
            name = models.CharField(max_length=20)

            class Meta:
                app_label = 'core'

        class ExperimentForm(forms.ModelForm):
            extra = forms.CharField()

            class Meta:
                model = Experiment
                fields = ['name']

        found = messages(project_models=lambda: [Experiment])
        self.assertTrue(any("the field 'extra' of ExperimentForm is not a column" in line for line in found), found)
        declared = messages({'core.Experiment': Screen(extra_fields={'extra': 'only narrows another field'})},
                            project_models=lambda: [Experiment])
        self.assertFalse(any("'extra'" in line for line in declared), declared)

    @isolate_apps('core')
    def test_a_declared_table_passes_and_its_gaps_are_listed(self):
        class Experiment(models.Model):
            name = models.CharField(max_length=20)
            note = models.TextField()

            class Meta:
                app_label = 'core'

        class ExperimentForm(forms.ModelForm):
            class Meta:
                model = Experiment
                fields = ['name']

        screen = Screen(create=no('seeded'), edit=no('seeded'), delete=gap('nobody can remove one'),
                        read=gap('no page shows it'), columns={'note': gap('no field for it')})
        with mock.patch.object(datamap, 'declarations', return_value={'core.Experiment': screen}), \
                mock.patch.object(datamap, 'project_models', return_value=[Experiment]):
            built = datamap.build()[0]
        found = [problem for problem in built.problems if 'database viewer' not in problem]
        self.assertEqual(found, [])
        gaps = built.gaps()
        self.assertEqual([(g['what'], g['weight']) for g in gaps],
                         [('read', datamap.WEIGHT['read']), ('delete', datamap.WEIGHT['delete']),
                          ('column note', datamap.WEIGHT['column'])], 'heaviest first')

    def test_every_gap_names_its_table_and_says_why(self):
        # The gaps are declared in screens.py (gap(...)), never guessed: each names a table of the map and says why.
        built = datamap.build()[0]
        for item in built.gaps():
            self.assertIn(item['table'], built.tables, item)
            self.assertTrue(item['why'], item)

    def test_the_models_of_every_installed_project_app_are_covered_by_the_rule(self):
        # An app added to INSTALLED_APPS is picked up with no list to extend here.
        counted = {model._meta.app_label for model in datamap.project_models()}
        self.assertEqual(counted, {config.label for config in datamap.project_apps() if config.get_models()})


class LeftOutOfTheViewerTests(SimpleTestCase):
    """A table config/database.py leaves out of the database viewer on purpose (the sensor readings: billions of rows the
    grid's pager would count) is no problem of the map, and the map says it is left out, not that it is missing."""

    def test_a_table_left_out_on_purpose_is_said_so(self):
        import_module(settings.ROOT_URLCONF)
        built = datamap.build()[0]
        self.assertFalse([problem for problem in built.problems if 'sensors_reading' in problem])
        reading = built.tables['sensors.Reading']
        self.assertEqual(reading['viewer'], {'section': None, 'masked': [], 'left_out': True})
        self.assertIn('left out on purpose (config/database.py)', ' '.join(datamap.table_block(reading)))
