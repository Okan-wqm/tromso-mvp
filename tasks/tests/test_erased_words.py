"""docs/erasure.md, step 6: what the platform's database administrator runs on the data-protection officer's instruction
erases a person's words in a task's note, its completion note and its reason for cancelling, exactly as it is written there,
though the database refuses every other change of a note (SEC-6)."""
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, connection, transaction

from core.models import AuditLog
from tasks import services

from ..models import TaskNote
from . import TasksTestCase


class ErasedWordsTests(TasksTestCase):
    def documented(self, *rows):
        """The statement of the document, with each `IN (...)` filled in from `rows` in turn."""
        text = (Path(settings.BASE_DIR) / 'docs' / 'erasure.md').read_text(encoding='utf-8')
        block = text[text.index('BEGIN;', text.index('```sql')) + len('BEGIN;'):text.index('COMMIT;')]
        self.assertEqual(block.count('IN (...)'), len(rows))
        for keys in rows:
            block = block.replace('IN (...)', f'IN ({", ".join(repr(str(key)) for key in keys)})', 1)
        return block

    def test_the_documented_statement_erases_the_words_and_the_note_is_held_again(self):
        noted, done, cancelled = (self.make_task(title=title) for title in ('Noted', 'Done', 'Cancelled'))
        services.add_note(self.ali, noted, 'Kari was ill')
        services.complete(self.ali, done, 'Kari was ill')
        services.cancel(self.boss, cancelled, 'Kari was ill')
        note = TaskNote.objects.get(task=noted)
        with connection.cursor() as cursor:
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')                 # as after the commit the rows were made in
            cursor.execute(self.documented([note.pk], [done.pk], [cancelled.pk], [noted.pk, done.pk, cancelled.pk]))
        for row in (note, done, cancelled):
            row.refresh_from_db()
        self.assertEqual((note.body[:18], done.completion_note, cancelled.cancel_reason[:18]),
                         ('[Erased on request', '', '[Erased on request'))
        self.assertEqual(AuditLog.objects.filter(changes__has_key='Erased on request').count(), 3)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaskNote.objects.filter(pk=note.pk).update(body='Again')
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaskNote.objects.filter(pk=note.pk).delete()
