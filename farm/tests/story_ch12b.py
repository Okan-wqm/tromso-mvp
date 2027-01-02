"""Chapter 12b of the behaviour catalogue's story (docs/behaviour/12b-tasks-messages-knowledge.md), on top of chapters 0 to
12a (farm.tests.story_ch11_12.HarvestReportStory): the farm's jobs (the task job that plans chapter 3's pump service, a
task given by role, its checklist, start, completion, reopening, overdue and cancelling, a recurring task paused), its
messages (who may use them, a direct conversation and a channel, unread, deleted, left) and its knowledge (a document of
the library, an entry citing it, its review, the search). Every step goes through the real pages, except the task job,
which is the server's own (`manage.py generate_tasks`); every number is worked out by hand beside it."""
import json
import re
from datetime import date, datetime, timezone as dt_timezone

from django.core.management import call_command
from django.urls import reverse

from core.testing import delete_confirmed
from core.tests_e2e_story import _saved, flashed, form_on, perm_ids

from .helpers import rows_data
from .story_ch11_12 import HarvestReportStory

UTC = dt_timezone.utc
# What no page of this chapter may print of anyone else: the story's people's e-mail addresses are all at example.com. A
# person's own address is in their account menu (templates/app_base.html:100), once, for them.
ADDRESS = '@example.com'
ADDRESSES = re.compile(r'[\w.+-]+@example\.com')


def nobody_else(test, said, viewer):
    """Asserts the page (a response, or its text) names nobody by an e-mail address but the viewer, once, in their own
    account menu."""
    found = ADDRESSES.findall(said if isinstance(said, str) else said.content.decode())
    test.assertEqual([each for each in found if each != viewer.email], [])
    test.assertEqual(found.count(viewer.email), 1 if viewer.email else 0)


class TasksMessagesStory(HarvestReportStory):
    """The story through chapter 12b: chapters 0 to 12a (HarvestReportStory), then tasks, messages and knowledge."""

    def chapter_12b(self):
        t, f = self.test, self.facts
        admin, reader, tank, batch, north = f['admin'], f['reader'], f['tank'], f['batch'], f['north']
        browser = f['operator_browser']          # the reader's: the operator of chapter 7, the store worker of chapter 5
        from django.contrib.auth.models import Group
        from core.models import AuditLog
        from knowledge.models import Document, KnowledgeEntry
        from messaging.models import Conversation, Message
        from tasks.models import Task, TaskNote, TaskSeries

        # Still Wednesday 16.12, after chapter 12a (everyone signed in again there, past the 8 hours of 7-G9).
        # The reader is given her address on the Users page (chapter 0 made her without one), so a page that named her
        # by it would show it.
        edit_reader = reverse('core:user_edit', args=[reader.pk])
        _saved(t, admin.post(edit_reader, {**form_on(admin.get(edit_reader), 'username'),
                                           'email': 'test.reader@example.com'}))
        reader.refresh_from_db()
        t.assertEqual(reader.email, 'test.reader@example.com')
        tasks = reverse('tasks:task_list')
        service = f['service']

        def counts():
            listed = admin.get(tasks).context
            views = {view['key']: view['count'] for view in listed['views']}
            behind = [notice for notice in listed['notices_over'] if notice['key'] == 'unplanned']
            return views['today'], views['open'], listed['overdue_count'], len(behind)

        # 12b.1 The task job is behind. Chapter 3's pump service (every 7 days from 18.11, for the owner) was planned on
        # 18.11 up to 14 days ahead, 02.12; pages only read, and the job (`manage.py generate_tasks`, hourly on the
        # server) has not run in the story. So its tasks of 18.11, 25.11 and 02.12, never done, are overdue, and the
        # pages say one recurring task is not planned up to today: Today 3 (all overdue), Open 3.
        t.assertEqual(counts(), (3, 3, 3, 1))
        t.assertContains(admin.get(tasks), '1 recurring task is not planned up to today')
        # 12b.2 The task job runs: from the day after the last one made, 03.12, but at most 7 days back (09.12), to 14
        # days after the site's today (30.12): 09.12, 16.12, 23.12 and 30.12, each for the owner. Overdue 4 (09.12 is
        # past), due today 1 (no time: overdue only tomorrow): Today 5, Open 7; nothing behind.
        call_command('generate_tasks', verbosity=0)
        t.assertEqual(sorted(Task.objects.filter(series=service).values_list('due_date', flat=True))[3:],
                      [date(2026, 12, 9), date(2026, 12, 16), date(2026, 12, 23), date(2026, 12, 30)])
        t.assertEqual(counts(), (5, 7, 4, 0))
        made = self.entries('task', AuditLog.Action.CREATE).filter(entity_id__in=[
            str(pk) for pk in Task.objects.filter(series=service, due_date__gte=date(2026, 12, 9)).values_list('pk',
                                                                                                             flat=True)])
        t.assertEqual({entry.user_id for entry in made}, {None})       # made by the recurring task, nobody
        t.assertEqual(made.count(), 4)

        # 12b.3 Who a task can be for follows the roles: active people who can read Tasks. Before a role gives it, the
        # reader is not offered, and a task for her is refused; nor does she reach the Tasks or Messages pages.
        create = f"{reverse('tasks:task_create')}?place=unit:{tank.pk}"
        page = admin.get(create)
        t.assertNotIn(reader, page.context['form'].fields['assignees'].queryset)
        nobody_else(t, page, f['owner'])                       # people by name; a person without one by username
        task_data = {**form_on(page, 'title'), 'title': 'Test oxygen check', 'category': 'water_quality',
                     'priority': 'high', 'batch': str(batch.pk), 'due_date': '2026-12-16', 'due_time': '10:00',
                     'assignees': [str(reader.pk)]}
        t.assertEqual((task_data['site'], task_data['location']), (str(north.pk), f'unit:{tank.pk}'))
        t.assertIn('assignees', admin.post(create, task_data).context['form'].errors)
        t.assertEqual((browser.get(tasks).status_code, browser.get(reverse('messaging:inbox')).status_code), (403, 403))
        # A role, Test task worker (Tasks: Read; Messages: Read), on the Roles page, given to the reader on the Users page.
        _saved(t, admin.post(reverse('core:group_create'), {'name': 'Test task worker', 'permissions': perm_ids(
            'tasks.view_task', 'messaging.view_conversation')}))
        data = form_on(admin.get(edit_reader), 'username')
        held = data.get('groups', [])
        held = held if isinstance(held, list) else [held]
        _saved(t, admin.post(edit_reader, {**data, 'groups': [*held, Group.objects.get(name='Test task worker').pk]}))
        # Now she is offered, by name (the deputy beside her, by username: he has no name).
        page = admin.get(create)
        t.assertIn(reader, page.context['form'].fields['assignees'].queryset)
        nobody_else(t, page, f['owner'])
        # A batch goes with a place it has fish at now: TT-02, emptied in chapter 11, is refused for B-2026-001.
        tt02 = f['tt02']
        refused = admin.post(create, {**task_data, 'location': f'unit:{tt02.pk}'})
        t.assertTrue(refused.context['form'].errors['batch'][0].startswith('B-2026-001 has no fish at TT-02'))
        # At TT-01, for the reader, due today at 10:00 on the site's clock, high: taken. Today 6, Open 8.
        _saved(t, admin.post(create, task_data))
        task = Task.objects.get(title='Test oxygen check')
        t.assertEqual((task.unit, task.batch, list(task.assignees.all()), task.due_time.isoformat(), task.status),
                      (tank, batch, [reader], '10:00:00', 'open'))
        t.assertEqual(counts(), (6, 8, 4, 0))
        # Its checklist, two lines, on its Checklist tab.
        _saved(t, admin.post(reverse('tasks:task_checklist', args=[task.pk]), rows_data(
            'checklist', [{'text': 'Test: read the oxygen probe'}, {'text': 'Test: write the value on the board'}],
            record=task)))
        first, second = task.checklist.order_by('id')

        # 12b.4 The reader's drawer: the task is for her, so she may start, tick and complete it, not cancel, reopen,
        # edit or delete it. She starts it, ticks the first line and completes it with a note. The note is on the task;
        # the activity log says a completion note was given, never its words.
        drawer = browser.get(f'{tasks}?task={task.pk}').context
        t.assertEqual({name: bool(url) for name, url in drawer['actions'].items()},
                      {'start': True, 'complete': True, 'cancel': False, 'reopen': False, 'edit': False, 'delete': False})
        nobody_else(t, browser.get(f'{tasks}?task={task.pk}'), reader)
        _saved(t, browser.post(drawer['actions']['start']))
        _saved(t, browser.post(reverse('tasks:task_tick', args=[task.pk, first.pk]), {'done': '1'}))
        note = 'Test: 9.1 mg/L at 08:15, probe rinsed'
        _saved(t, browser.post(reverse('tasks:task_complete', args=[task.pk]), {'note': note}))
        task.refresh_from_db()
        first.refresh_from_db()
        t.assertEqual((task.status, task.started_by, task.completed_by, task.completion_note, first.done_by,
                       second.done_at), ('done', reader, reader, note, reader, None))
        t.assertEqual(browser.post(reverse('tasks:task_cancel', args=[task.pk]), {'reason': 'Test: not mine'}).status_code,
                      403)
        # Done today: it leaves Today's count and Open (Today 5, Open 7).
        t.assertEqual(counts(), (5, 7, 4, 0))

        # 12b.5 The owner reopens it (Edit): open again, the start and the completion cleared; the reader's completion note
        # is kept on the task as her note, marked as what it was. A line ticked locks the checklist: a new list is refused.
        _saved(t, admin.post(reverse('tasks:task_reopen', args=[task.pk])))
        task.refresh_from_db()
        t.assertEqual((task.status, task.started_by, task.completed_by, task.completion_note), ('open', None, None, ''))
        t.assertEqual(list(task.notes.values_list('author', 'kind', 'body')),
                      [(reader.pk, TaskNote.Kind.COMPLETION_NOTE, note)])
        locked = admin.post(reverse('tasks:task_checklist', args=[task.pk]), rows_data(
            'checklist', [{'text': 'Test: another line'}], record=task))
        t.assertNotEqual(locked.status_code, 302)
        t.assertContains(locked, 'The checklist has been started: its lines can no longer be changed.',
                         status_code=locked.status_code)
        t.assertEqual(task.checklist.count(), 2)

        # 12b.6 Overdue is read, never stored: at 10:30 in Oslo (09:30 UTC) the task due at 10:00 is overdue (Overdue 5,
        # Today 6); its row says nothing new was written. The owner cancels it with a reason (asked first): Today 5, Open 7.
        task.refresh_from_db()
        before = (task.version, self.entries('task', entity_id=str(task.pk)).count())
        self.travel(datetime(2026, 12, 16, 9, 30, tzinfo=UTC))
        t.assertEqual(counts(), (6, 8, 5, 0))
        task.refresh_from_db()
        t.assertEqual((task.version, self.entries('task', entity_id=str(task.pk)).count()), before)   # nothing written
        cancel = reverse('tasks:task_cancel', args=[task.pk])
        t.assertIn('reason', admin.post(cancel, {'reason': '  '}).context['form'].errors)
        _saved(t, admin.post(cancel, {'reason': 'Test: measured by hand, written on the board'}))
        task.refresh_from_db()
        t.assertEqual((task.status, task.cancelled_by, task.cancel_reason),
                      ('cancelled', f['owner'], 'Test: measured by hand, written on the board'))
        t.assertEqual(counts(), (5, 7, 4, 0))
        # The log holds what was done, by whom, and of the free text only that it was given.
        logged = json.dumps([entry.changes for entry in self.entries('task', entity_id=str(task.pk))], ensure_ascii=False)
        t.assertNotIn(note, logged)
        t.assertNotIn('measured by hand', logged)
        given = {key for entry in self.entries('task', entity_id=str(task.pk)) for key, pair in entry.changes.items()
                 if key in ('Completion note', 'Reason for cancelling') and isinstance(pair, list) and len(pair) == 2
                 and isinstance(pair[1], dict) and pair[1].get('msgid') == 'Private text'}
        t.assertEqual(given, {'Completion note', 'Reason for cancelling'})

        # 12b.7 The pump service paused (unticked Active): its tasks from today on that nobody has touched (16.12, 23.12,
        # 30.12) are removed and logged as deleted by the owner; the ones before today stay, overdue. Open 4, Overdue 4.
        edit = reverse('tasks:taskseries_edit', args=[service.pk])
        paused = form_on(admin.get(edit), 'title')
        paused.pop('is_active', None)
        _saved(t, admin.post(edit, paused))
        t.assertEqual(sorted(Task.objects.filter(series=service).values_list('due_date', flat=True)),
                      [date(2026, 11, 18), date(2026, 11, 25), date(2026, 12, 2), date(2026, 12, 9)])
        t.assertEqual(self.entries('task', AuditLog.Action.DELETE).filter(user=f['owner']).count(), 3)
        t.assertEqual(counts(), (4, 4, 4, 0))
        t.assertFalse(TaskSeries.objects.get(pk=service.pk).is_active)

        # 12b.8 Messages. The owner writes to the reader (Messages: Read is enough for a direct conversation): the people
        # offered are named, never by address. Her unread count says 1; opening the conversation reads it (0). The deputy,
        # not in it, is told it does not exist (404).
        start = reverse('messaging:start')
        nobody_else(t, admin.get(start), f['owner'])
        _saved(t, admin.post(start, {'person': str(reader.pk)}))
        direct = Conversation.objects.get(kind='direct')
        here = reverse('messaging:conversation', args=[direct.pk])
        hello = 'Test: TT-01 is cancelled for today, the oxygen is on the board'
        _saved(t, admin.post(reverse('messaging:post', args=[direct.pk]), {'body': hello}))
        unread = reverse('messaging:unread')
        t.assertEqual(browser.get(unread).content.decode(), '1')
        t.assertContains(browser.get(here), hello)
        t.assertEqual(browser.get(unread).content.decode(), '')       # nothing unread: no number
        t.assertEqual(f['deputy'].get(here).status_code, 404)
        # She answers, and deletes her answer: everyone sees that a message was deleted, not what it said. The owner may
        # not delete hers (403).
        answer = 'Test: thanks, wrong tank in my note'
        _saved(t, browser.post(reverse('messaging:post', args=[direct.pk]), {'body': answer}))
        mine = Message.objects.get(body=answer)
        t.assertEqual(admin.post(reverse('messaging:delete_message', args=[direct.pk, mine.pk])).status_code, 403)
        _saved(t, browser.post(reverse('messaging:delete_message', args=[direct.pk, mine.pk])))
        mine.refresh_from_db()
        t.assertEqual((mine.is_deleted, mine.deleted_by), (True, reader))
        t.assertEqual(mine.body, answer)              # its words stay in the database (12b-G3)
        t.assertNotContains(admin.get(here), answer)

        # 12b.9 A channel (Messages: Create, the owner's): "  Test   hall " is kept as "Test hall", owned by the owner, with
        # the reader; the name again in another case is refused. The log names the channel, its members and owners, and
        # never a word written; a direct conversation and the messages are not in the log at all.
        channels = reverse('messaging:create_channel')
        nobody_else(t, admin.get(channels), f['owner'])
        _saved(t, admin.post(channels, {'name': '  Test   hall ', 'members': [str(reader.pk)]}))
        hall = Conversation.objects.get(kind='channel')
        t.assertEqual(hall.name, 'Test hall')
        again = admin.post(channels, {'name': 'test HALL', 'members': []})
        t.assertEqual(again.context['form'].errors['name'], ['A channel with this name already exists.'])
        _saved(t, admin.post(reverse('messaging:post', args=[hall.pk]), {'body': 'Test: hall meeting at 14:00'}))
        (opened,) = self.entries('channel', AuditLog.Action.CREATE)
        t.assertEqual(opened.changes, {'Channel name': [None, 'Test hall'], 'Members': [None, 'Test Reader, test.owner'],
                                       'Owners': [None, 'test.owner']})   # the owner has no name: her username (12b-G1)
        written = json.dumps([entry.changes for entry in AuditLog.objects.all()], ensure_ascii=False)
        for words in (hello, answer, 'hall meeting'):
            t.assertNotIn(words, written)
        t.assertFalse(AuditLog.objects.filter(entity_type__in=['conversation', 'message']).exists())
        nobody_else(t, admin.get(reverse('messaging:members', args=[hall.pk])), f['owner'])
        # The owner cannot leave while the reader remains (a channel keeps an owner); the reader leaves.
        leave = reverse('messaging:leave', args=[hall.pk])
        t.assertContains(admin.post(leave), 'A channel needs an owner: make another member an owner first.',
                         status_code=422)
        t.assertEqual(list(hall.participants.filter(user=f['owner']).values_list('role', flat=True)), ['owner'])
        t.assertIn('You left Test hall.', flashed(browser.post(leave, follow=True)))
        t.assertEqual(browser.get(reverse('messaging:conversation', args=[hall.pk])).status_code, 404)
        # Her own inbox and the direct conversation name nobody by an address either.
        nobody_else(t, browser.get(reverse('messaging:inbox')), reader)
        nobody_else(t, browser.get(here), reader)

        # 12b.10 Knowledge. The reader has no right to the library (403). The owner adds a document without a file: the
        # DOI is kept without its address, the authors one per line, trimmed; a year after next year is refused.
        library = reverse('knowledge:document_create')
        t.assertEqual(browser.get(reverse('knowledge:document_list')).status_code, 403)
        document = {**form_on(admin.get(library), 'title'), 'title': 'Test notifiable diseases of salmonids',
                    'authors': '  Test,  A.\n\n Test, B. ', 'year': '2028', 'venue': 'Test Journal',
                    'doi': 'https://doi.org/10.1000/TEST.BKD', 'language': 'en', 'topics': ['health', 'regulation']}
        t.assertEqual(admin.post(library, document).context['form'].errors['year'],
                      ['The year cannot be later than next year (in press).'])
        _saved(t, admin.post(library, {**document, 'year': '2027'}))
        paper = Document.objects.get(title='Test notifiable diseases of salmonids')
        t.assertEqual((paper.doi, paper.authors, paper.text_status), ('10.1000/TEST.BKD', 'Test, A.\nTest, B.', 'no_file'))
        # An entry citing it, opened from it: a draft until reviewed.
        entry_new = f"{reverse('knowledge:knowledgeentry_create')}?document={paper.pk}"
        statement = 'Test: bacterial kidney disease is notified to Mattilsynet at once, on suspicion'
        entry_data = {**form_on(admin.get(entry_new), 'statement'), 'statement': statement, 'topics': ['health'],
                      'species': [str(f['salmon'].pk)], 'pages': '4', 'section': 'Test 2.1',
                      'quote': 'Test: notified at once'}
        t.assertEqual((entry_data['source_kind'], entry_data['document']), ('document', str(paper.pk)))
        _saved(t, admin.post(entry_new, entry_data))
        entry = KnowledgeEntry.objects.get(statement=statement)
        t.assertEqual((entry.status, entry.source_label()), ('draft', 'Test and Test (2027), p. 4, Test 2.1'))
        # Reviewed by the owner; then an edit of its statement takes it back to draft, and says so.
        _saved(t, admin.post(reverse('knowledge:entry_review', args=[entry.pk]),
                             {'status': 'reviewed', 'version': str(entry.version)}))
        entry.refresh_from_db()
        t.assertEqual((entry.status, entry.reviewed_by), ('reviewed', f['owner']))
        entry_edit = reverse('knowledge:knowledgeentry_edit', args=[entry.pk])
        changed = admin.post(entry_edit, {**form_on(admin.get(entry_edit), 'statement'),
                                          'statement': statement + ', confirmed or not'}, follow=True)
        t.assertIn('It was reviewed; after this change it is a draft again, until it is reviewed anew.', flashed(changed))
        entry.refresh_from_db()
        t.assertEqual((entry.status, entry.reviewed_by), ('draft', None))
        # The reader, given Knowledge entries: Edit (a role, Test librarian), reviews it. The list names her as its
        # reviewer by her username, test.reader, where Tasks and Messages say Test Reader (12b-G2); it is found by a word of
        # it in another form ("kidneys" stems to "kidney"); the document cannot be deleted while the entry cites it.
        _saved(t, admin.post(reverse('core:group_create'), {'name': 'Test librarian', 'permissions': perm_ids(
            'knowledge.view_knowledgeentry', 'knowledge.change_knowledgeentry')}))
        data = form_on(admin.get(edit_reader), 'username')
        held = data.get('groups', [])
        held = held if isinstance(held, list) else [held]
        _saved(t, admin.post(edit_reader, {**data, 'groups': [*held, Group.objects.get(name='Test librarian').pk]}))
        _saved(t, browser.post(reverse('knowledge:entry_review', args=[entry.pk]),
                               {'status': 'reviewed', 'version': str(entry.version)}))
        entry.refresh_from_db()
        t.assertEqual((entry.status, entry.reviewed_by), ('reviewed', reader))
        found = admin.get(reverse('knowledge:knowledgeentry_list'), {'q': 'kidneys'})
        t.assertEqual([each.pk for each in found.context['objects']], [entry.pk])
        t.assertContains(found, 'Added by test.owner')
        t.assertContains(found, 'test.reader')             # the reviewer by username (12b-G2) ...
        t.assertNotContains(found, 'Test Reader')          # ... not by her name
        nobody_else(t, found, f['owner'])
        # The entry's and the document's read pages: the reviewer by username there too (12b-G2), and no address.
        shown = admin.get(reverse('knowledge:knowledgeentry_detail', args=[entry.pk]))
        t.assertContains(shown, 'test.reader')
        nobody_else(t, shown, f['owner'])
        nobody_else(t, admin.get(reverse('knowledge:document_detail', args=[paper.pk])), f['owner'])
        paper_delete = reverse('knowledge:document_delete', args=[paper.pk])
        t.assertContains(admin.get(paper_delete), '1 knowledge entry still belongs to it.')
        delete_confirmed(admin, paper_delete)
        t.assertFalse(Document.all_objects.get(pk=paper.pk).is_deleted)

        # 12b.11 Where the log's name of a person shows (12b-G1): the oxygen check's History tab (on its edit page) and the
        # activity log of the tasks and of the channels print the user's username, here test.reader and test.owner,
        # never an address.
        history = admin.get(reverse('tasks:task_edit', args=[task.pk]))
        t.assertContains(history, 'test.reader')
        nobody_else(t, history, f['owner'])
        for kind in ('task', 'channel'):
            logged = admin.get(reverse('core:activity_log'), {'type': kind})
            t.assertContains(logged, 'test.owner')
            nobody_else(t, logged, f['owner'])

        f.update(oxygen_check=task, direct=direct, hall_channel=hall, paper=paper, entry=entry)
