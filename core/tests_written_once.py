"""What a model says of its rows, the database holds (SEC-6): a table whose model calls them never edited, never changed or
append-only refuses the change itself, whoever sends it. The tables are found by the models' own words, so that a new one
whose author wrote the words and forgot the trigger fails here; what the triggers let through is tried on a table."""
import re

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, models, transaction
from django.test import SimpleTestCase, TestCase

from core.operations import WrittenOnce

from .modules import is_test_module

SAID = re.compile(r'append-only|(?:never|not)\s+(?:be\s+)?(?:deleted\s+or\s+)?(?:edited|updated|changed|changes|rewritten|altered)', re.I)
HELD = re.compile(r'^trg_\w+_(append_only|written_once)$')
# Models whose words mean something else, each with the trigger that holds what they mean, or why nothing has to.
OTHERWISE = {
    'farm.EquipmentType': (None, 'the catalogue: no screen edits it, the migrations do'),
    'monitoring.CardTemplate': ('trg_monitor_card_templates_builtin', 'the four built-in templates only'),
    'reports.Report': ('trg_regulatory_reports_frozen', 'the row never changes again once it is filed'),
}


def said():
    """{model: the words its docstring says it with}."""
    found = {}
    for model in apps.get_models():
        words = SAID.search(' '.join((model.__doc__ or '').split()))
        if words and not is_test_module(model.__module__.replace('.', '/') + '.py'):
            found[model] = words.group()
    return found


def triggers():
    """{table: {trigger: enabled}} of the database."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT c.relname, t.tgname, t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                       "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE NOT t.tgisinternal AND n.nspname = 'public'")
        found = {}
        for table, trigger, enabled in cursor.fetchall():
            found.setdefault(table, {})[trigger] = enabled
    return found


class SaidAndHeldTests(TestCase):
    def test_every_model_that_says_never_edited_is_held_by_the_database(self):
        there, bare = triggers(), []
        models = said()
        self.assertGreaterEqual(len(models), 25)
        for model, words in models.items():
            of_table = {trigger for trigger, enabled in there.get(model._meta.db_table, {}).items() if enabled != 'D'}
            wanted, _why = OTHERWISE.get(model._meta.label, ('', ''))
            if wanted is None or (wanted in of_table if wanted else any(HELD.match(trigger) for trigger in of_table)):
                continue
            bare.append(f'{model._meta.label} says "{words}", and {model._meta.db_table} has no trigger for it')
        self.assertEqual(bare, [], 'Give the table core.operations.WrittenOnce in a migration, or say otherwise.')

    def test_an_account_removed_leaves_every_held_row_with_no_name(self):
        """Django sets the link to NULL itself (SET_NULL) before the account goes: a trigger that refused it would keep the
        account of a person who is to be removed."""
        user, there, refusing = get_user_model(), triggers(), []
        for model in apps.get_models():
            table = model._meta.db_table
            links = [field.column for field in model._meta.concrete_fields
                     if field.is_relation and field.related_model is user and field.remote_field.on_delete is models.SET_NULL]
            if not links or not any(HELD.match(trigger) for trigger in there.get(table, {})):
                continue
            with connection.cursor() as cursor:
                cursor.execute("SELECT prosrc FROM pg_proc WHERE proname = %s", [f'{table}_written_once'])
                source = ' '.join(row[0] for row in cursor.fetchall())
            def named(before):
                return {name for names in re.findall(before + r'ARRAY\[([^\]]*)\]', source) for name in re.findall(r"'(\w+)'", names)}
            # A column written once lets a name in, not out again: it is named among the people as well.
            let = (named('') - named(r'SELECT 1 FROM unnest\(')) | named(r'INTO will FROM unnest\(')
            refusing += [f'{table}.{column}' for column in links if column not in let]
        self.assertEqual(refusing, [], 'Name the column in WrittenOnce(people=...).')

    def test_a_model_named_otherwise_still_says_it(self):
        self.assertEqual(set(OTHERWISE) - {model._meta.label for model in said()}, set())

    def test_the_words_are_found_however_they_are_written(self):
        for text in ('Rows are never\nedited: void them.'.replace('\n', ' '), 'Append-only: a trigger', 'It is never changed.',
                     'A row is never deleted or edited', 'Not edited afterwards'):
            self.assertRegex(text, SAID)
        for text in ('Edited on its page', 'never deleted', 'changed every day'):
            self.assertNotRegex(text, SAID)


class OperationTests(TestCase):
    """The operation itself, on a table of its own."""

    def setUp(self):
        self.held = WrittenOnce('kept_sheets', once=('voided', 'voided_at', 'reason'), may_change=('version',))
        with connection.cursor() as cursor:
            cursor.execute('CREATE TABLE kept_sheets (id int, figure numeric(6,2), note text, voided boolean, voided_at timestamptz,'
                           " reason text NOT NULL DEFAULT '', version int NOT NULL DEFAULT 1)")
            for statement in self.held.sql_forwards():
                cursor.execute(statement)
            cursor.execute("INSERT INTO kept_sheets (id, figure, voided) VALUES (1, 4.50, false)")

    def write(self, sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            return cursor.rowcount

    def refused(self, sql, words):
        with self.assertRaisesMessage(IntegrityError, words), transaction.atomic():
            self.write(sql)

    def test_what_is_written_stays_and_what_may_change_does(self):
        self.refused('UPDATE kept_sheets SET figure = 9', 'never edited')
        self.refused("UPDATE kept_sheets SET note = 'x', version = 2", 'never edited')
        self.refused('DELETE FROM kept_sheets', 'never deleted')
        self.assertEqual(self.write('UPDATE kept_sheets SET version = 2, figure = 4.5'), 1)          # the same figure

    def test_a_row_is_closed_once(self):
        close = "UPDATE kept_sheets SET voided = true, voided_at = '2026-11-01', reason = 'typed twice'"
        self.assertEqual(self.write(close), 1)
        self.assertEqual(self.write(f'{close}, version = 3'), 1)                                # the same words again
        for change in ("reason = 'another'", "voided = false, voided_at = NULL, reason = ''", "voided_at = '2026-11-02'"):
            self.refused(f'UPDATE kept_sheets SET {change}', 'closed once')

    def test_a_removed_account_leaves_the_row_without_its_name_and_no_other_account_takes_its_place(self):
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE kept_sheets ADD COLUMN made_by int, ADD COLUMN voided_by int')
            cursor.execute('ALTER TABLE kept_sheets DISABLE TRIGGER trg_kept_sheets_written_once')
            cursor.execute("UPDATE kept_sheets SET made_by = 7, voided_by = 8, voided = true, voided_at = '2026-11-01'")
            for statement in [*self.held.sql_backwards(), *WrittenOnce(
                    'kept_sheets', once=('voided', 'voided_at', 'reason', 'voided_by'),
                    people=('made_by', 'voided_by')).sql_forwards()]:
                cursor.execute(statement)
        self.refused('UPDATE kept_sheets SET made_by = 9', 'never edited')
        self.refused('UPDATE kept_sheets SET voided_by = 9', 'closed once')
        self.refused('UPDATE kept_sheets SET made_by = NULL, figure = 9', 'never edited')
        self.refused("UPDATE kept_sheets SET voided_by = NULL, reason = 'x'", 'closed once')
        self.assertEqual(self.write('UPDATE kept_sheets SET made_by = NULL'), 1)
        self.assertEqual(self.write('UPDATE kept_sheets SET voided_by = NULL'), 1)
        self.refused('UPDATE kept_sheets SET made_by = 9', 'never edited')

    def test_a_table_whose_rows_go_with_something_else_refuses_the_change_alone(self):
        with connection.cursor() as cursor:
            for statement in [*self.held.sql_backwards(), *WrittenOnce('kept_sheets', removable=True).sql_forwards()]:
                cursor.execute(statement)
        self.refused('UPDATE kept_sheets SET version = 2', 'never edited')
        self.assertEqual(self.write('DELETE FROM kept_sheets'), 1)

    def test_the_name_says_whether_anything_may_change(self):
        self.assertEqual(WrittenOnce('kept_sheets').trigger, 'trg_kept_sheets_append_only')
        for given in ({'once': ('a',)}, {'may_change': ('a',)}, {'people': ('a',)}, {'removable': True}):
            self.assertEqual(WrittenOnce('kept_sheets', **given).trigger, 'trg_kept_sheets_written_once')
        with self.assertRaises(ValueError):
            WrittenOnce('kept-sheets')


class HeldNamesTests(SimpleTestCase):
    def test_the_operation_reads_back_from_a_migration_as_it_was_written(self):
        held = WrittenOnce('kept_sheets', once=('voided_at',), removable=True)
        name, args, kwargs = held.deconstruct()
        self.assertEqual((name, args, kwargs), ('WrittenOnce', ['kept_sheets'], {'once': ('voided_at',), 'removable': True}))
