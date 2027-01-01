# Chapter 12b: tasks, messages and knowledge — the farm's jobs, its conversations and what it knows

Part of the behaviour catalogue (owner, 2026-11-27; the plan's chapter 12 split by the coordinator on 2026-12-12: 12a the
reports, 12b tasks, messages and knowledge, 12c experiments and confidentiality, which has no chapter: README, Research ›
Experiments). Every claim cites the file it was read from; a line number is that of `main` 0b4e4811 (December 2026), so today
the named function is further up or down. The end-to-end walk of this
chapter is `TasksMessagesStory.chapter_12b` in `farm/tests/story_ch12b.py`, run by `farm/tests/test_e2e_ch12b.py` after
chapters 0-12a.

Where the inputs come from:
- the people, their roles and their sign-in are chapters 0 and 1's; the places (sites, units, equipment) chapter 2 and 3's;
- chapter 3's pump service is the recurring maintenance task this chapter's task job plans
  (docs/behaviour/03-equipment-maintenance.md, 3.5);
- the fish a task is about (B-2026-001 in TT-01) are chapter 7's; the BKD suspicion the messages and the entry speak of is
  chapter 12a's.

**Not walked here**: a task at a sealed unit (tasks are sealed with their unit or system and day: chapter 12c); a recurring
task weekly or monthly, its last day, resumed after a pause; a task edited (its due date moved, its place deleted and
restored); the Today, Open and Completed filters (site, location, assignee, priority, category, dates); the overview's task
tiles and a unit card's task counts; the polled fragments of Messages (the list, the badge, a conversation's new messages)
beyond the badge; a channel's owner adding, removing or promoting members; a PDF in the library (its upload, the text read
from it page by page, the search inside it, its download); an entry from another published source or from an expert; a
document's DOI taken twice; a task finished from its row, and one that ends in a record; what a search says of the scans; a
note added to a task (the walk posts none; only the notes a reopening keeps); the 7-day
backfill cap deciding (the walk's rule has no day it drops; tasks/tests/test_series.py:209-223 hold it). Their rules are described below as the code has them.

## 12b.1 Pages and actions

| Page | What it does | Who may (config/access.py) | Code |
|---|---|---|---|
| Tasks (`/operations/tasks/`) | Three views, Today (overdue, due today, done today), Open and Completed, each a query with its count; filters by site, place, assignee, priority, category, days and, on Today and Open, when due (today, overdue); a task's drawer (`?task=`) with its checklist, notes and what the person may do. Create, edit, delete. | Tasks: Read is the page, the drawer and a note; a person a task is for may also start it, tick it and complete it; Edit also cancels and reopens any task | tasks/resources.py:74-200, 203-226; tasks/read.py:66-93; config/access.py:89-91 |
| Start, complete, cancel, reopen, tick, note | One call each of tasks/services.py; completing and cancelling are dialogs (a note, a reason). | as above | tasks/views.py:41-134; tasks/urls.py:12-19 |
| Recurring tasks (`/operations/tasks/recurring/`) | The rules that plan tasks (every N days; every N weeks on weekdays; every N months on a day), each with its next day and whether it is active; create, edit (pause), delete; its checklist. | Recurring tasks: all four | tasks/resources.py:229-329; config/access.py:92-93 |
| The task job (`manage.py generate_tasks`) | Makes the planned tasks of every active recurring task that is behind; hourly on the server. No page plans. | the server | tasks/management/commands/generate_tasks.py; deploy/web/jobs.sh:7, 167-170 |
| Messages (`/messages/`) | The person's conversations, the one open, the compose form; New message (a direct conversation), New channel; a channel's members; rename a channel (its owners); leave; delete one's own message. The open conversation, a channel's name over it, the list and the menu's badge are polled. | Messages: Read uses Messages and starts direct conversations; Create also creates channels | messaging/views.py:1-11, 66-276; messaging/urls.py:9-24; config/access.py:86-88 |
| Library (`/knowledge/library/`) | Documents: their reference, abstract, topics, species and optionally a PDF whose text is read page by page; searched by their words and their pages' text; a document's file and its text. | Library: all four | knowledge/resources/document.py:30-53; knowledge/views.py:24-50; config/access.py:36 |
| Knowledge entries (`/knowledge/entries/`) | A statement with exactly one source (a library document, another published source, an expert or observation), topics and species; a draft until reviewed; searched with its document's words. | Knowledge entries: all four; Edit also reviews | knowledge/resources/entry.py:22-135; knowledge/views.py:53-74; config/access.py:38 |

The menu: Tasks and Recurring tasks under Operations, Messages under Communication (with the unread count beside it), in the
Production workspace; Library and Knowledge entries under Knowledge in the Company workspace (config/navigation.py:39-42,
106-108, 154-157).

## 12b.2 Rules and computed numbers

### A task (tasks/models.py:324-406)
- **One place, exactly**: a whole site, a production department, a system, a unit or a piece of equipment (a database
  check); chosen from one list of every live place, narrowed by the site (tasks/models.py:40-51, 377; tasks/places.py:1-5,
  82-109; tasks/forms.py:52-110).
- **A batch only where it has fish now**: a task about fish names a batch with fish at the chosen place at the moment it is
  chosen ("B-2026-001 has no fish at TT-02 … now."); a task keeps its batch after the fish leave (tasks/forms.py:126-140,
  180-190); a batch never goes with equipment (tasks/models.py:412-420).
- **For whom: who can read Tasks.** The people offered, and the only ones accepted, are the active users who hold Read on
  Tasks (the platform admin among them); someone who loses it stays on the tasks they had, marked "(can no longer be
  chosen)" (tasks/read.py:144-148; tasks/forms.py:38-49, 87-94; core/people.py:13-20).
- **Status by its actions, with who and when**: open → in progress (started by, at) → done (completed by, at, an optional
  note) or cancelled (by, at, a reason, required); a closed one reopened clears them. A database check per status
  (tasks/models.py:381-400). Who may: start, tick and complete, a person it is for or whoever may edit tasks; cancel and
  reopen, whoever may edit tasks; a note, whoever may read them; whoever created a task has no right of their own
  (tasks/services.py:8-11, 82-88, 113-185).
- **Finished from its row** (package 10, C4): Complete stands on an open task's row for whoever may work on it; one press
  finishes it by the same service as its dialog. A task that asks something first (a line of its checklist not ticked, a record
  that is not there) opens the dialog, which says it and still finishes it (tasks/services.py:129-178; tasks/views.py:135-157).
  The filter Nobody: the tasks without people, and the open ones none of whose people can read Tasks any more
  (tasks/read.py:58-63).
- **The record it ends in** (package 10, C3): optionally one kind of the farm's records, at the task's one unit (a database check;
  tasks/models.py:56-64, farm/recording.py). The drawer leads to that form with the unit filled in, for whoever may record, and
  says whether such a record was made on the task's days, as far as the person may see, worked out on read; a task done without
  it says "No record", in the list too. Opening the form finishes nothing; after a record was made the Complete dialog asks
  (tasks/read.py:137-223; tasks/views.py:160-173; tasks/resources.py:234-245).
- **Overdue is read, never stored**: open or in progress and past its due day, or due today with its due time passed, on its
  site's clock; Today lists the overdue first, then today's by time and priority, then the ones done today; its count is the
  overdue plus the due today (tasks/read.py:1-5, 29-43, 66-93).
- **The checklist** (at most 30 lines) is saved as a whole while no line is ticked; while one is, a tick (absolute, with who
  and when, refused on a closed task) is its only change ("The checklist has been started …"); unticking every line lets
  the list be replaced again (tasks/forms.py:223-233;
  tasks/services.py:189-208; tasks/resources.py:30-46).
- **Notes are kept for good**; reopening keeps the completion note and the reason for cancelling as notes of their writers,
  marked as what they were (tasks/models.py:489-518; tasks/services.py:163-185, 211-226).
- **The log keeps the free text of a person's own words as a digest**: the description, the completion note, the reason and
  a note are logged as given, replaced or cleared, never their words; the title and the checklist lines (and their ticks)
  are logged as written (tasks/services.py:38-49, 76-78, 207; docs/erasure.md:288).
- **Deleting its place keeps the task** (DO_NOTHING): it shows the place as deleted, and again once restored
  (tasks/models.py:325-332, 341-351).
- **Sealed with its unit or system and day**, its assignees, checklist and notes with it (tasks/sealing.py:1-14). Not walked
  (chapter 12c).

### A recurring task (tasks/models.py:159-286; tasks/services.py:229-314)
- **A rule from its first day**: every N days; every N weeks (counted from its first day's week) on ticked weekdays; every N
  months on a day (the 31st is a shorter month's last day); never before its first day nor after its last. Nothing drifts
  (tasks/models.py:241-279).
- **Its tasks are real rows**, one per day (a unique key), made by the task job from the day after the last one made up to
  14 days after its site's today (Platform settings › Tasks, 14 until the owner sets another), never more than 7 days back: missed days after a gap are made and are overdue. Each gets
  its title, place, people who can still read tasks, due time and checklist, made by nobody and logged as by the system. A
  day with a task already, live or deleted by a person, is skipped; a task a replan removed is deleted outright, so its day
  can be planned again (tasks/services.py `materialise`; `core.platform.task_ahead_days`; config/settings.py `TASK_BACKFILL_DAYS`).
- **A page's read never plans** (saving a recurring task, or its checklist, plans it at once: `replan`): the pages say how
  many recurring tasks are not planned up to today ("1 recurring task is not planned up
  to today: its tasks for today are missing here until the task job … runs") (tasks/read.py:121-141;
  tasks/resources.py:189, 313-324; tasks/views.py:138-153).
- **Changing, pausing or deleting it** replaces or removes its planned tasks from today on that nobody has touched (open,
  never edited, nothing ticked, no note); every other task stays. A change never plans past days, and a resumed one does not
  plan the days it was paused (tasks/models.py:426-443; tasks/services.py:289-314; tasks/resources.py:68-71, 256-258).

### Messages (messaging/services.py:1-21)
- **Who**: Read on Messages and an active account; Create also creates channels. The people one can write to are those who
  can use Messages; anyone else is refused ("… cannot use Messages.") (messaging/services.py:35, 42-55).
- **Members only**: a conversation the person is not a member of answers 404 everywhere, the platform admin's too; a channel's
  owners manage its members (messaging/services.py:64-86).
- **A direct conversation is one per pair**, found or created, whoever starts it (a unique key decides a race)
  (messaging/models.py:51-56; messaging/services.py:58-61, 90-111).
- **A channel is renamed by its owners**, for everybody in it, under the same rules for the name; the same name again writes
  nothing; a form opened before somebody else renamed it is refused and opens with their name, what was typed said beside it
  (services.rename_channel, views.rename). The conversation says nothing of it, as of members who join or leave; the log does.
- **A channel** has a name (spaces collapsed, unique whatever the case), an owner (its creator) and members; it keeps an owner
  while it has members ("A channel needs an owner: make another member an owner first."); one its last member leaves is
  deleted with that membership (messaging/models.py:62-71; messaging/services.py:125-236).
- **A message is written once**: never edited, at most 4000 characters; its author can delete it (soft: who and when kept;
  everyone sees that a message was deleted, not what it said) (messaging/models.py:21, 126-157;
  messaging/services.py:240-284; messaging/views.py:263-276).
- **Unread** is the messages after the person's read pointer, by others, not deleted; opening a conversation moves the pointer
  to its latest message, never back; a new member starts with the latest as read; the menu shows the count, nothing for 0
  (messaging/read.py:1-6, 23-33; messaging/services.py:150-169, 287-295; messaging/views.py:72-94; core/navigation.py:42-45).
- **The log**: a channel's creation, its name's changes and its members and owners by name, never a word written; direct
  conversations and messages are not logged (it would tell other roles who writes to whom) (messaging/services.py:16-18, 114-147).
- **Polled, not pushed**: the open conversation every 5 s, the list and an open channel's name every 15 s, the badge every
  30 s; a push and the AI assistants are planned listeners of `message_posted`, nothing listens yet (messaging/views.py:8-11, 29-31;
  messaging/events.py:1-14). An assistant is a participant from the first migration on; nothing creates one
  (messaging/models.py:25-40).

### Knowledge (knowledge/models, knowledge/search.py)
- **A document** has a title and optionally authors (one per line, trimmed), a year (1500-2100, not after next year), a DOI
  (kept without its address: `https://doi.org/10.1000/X` is `10.1000/X`; one live per DOI whatever the case), an address, an
  abstract, a language, topics and species (knowledge/models/document.py:26-49, 97-170, 212-219).
- **Its PDF** (checked by its first bytes, at most the configured size) is stored under a name of our own; its text is read at
  once, page by page, and what the reading gave is on the document (text found on N of M pages, no text: a scan, could not be
  read, with the reason: over a limit of pages, text, time or memory the PDF is kept without its text; config/settings.py
  `KNOWLEDGE_READ_*`); the whole server reads only so many at once, and one more is refused with the reason, nothing saved
  and nothing typed lost (knowledge/extraction.py, `KNOWLEDGE_READ_AT_ONCE`); a replaced file is removed once committed; the
  file is sent only to who may read the library (knowledge/models/document.py:52-80, 217-242, 244-255;
  knowledge/views.py:24-39).
- **An entry** is a statement with exactly one kind of source (a database check per kind) and at least one topic; a draft
  until reviewed (who and when kept); an edit of a reviewed entry's statement, topics, species or source takes it back to
  draft and says so ("It was reviewed; after this change it is a draft again, until it is reviewed anew."); a review is
  refused when the entry changed since the person read it (knowledge/models/entry.py:23-58, 91-129, 157-181;
  knowledge/forms/entry.py:87-92; knowledge/services.py:12-33; knowledge/resources/entry.py:154-158).
- **A document cited by a live entry cannot be deleted** ("1 knowledge entry still belongs to it.")
  (knowledge/models/entry.py:69-70; core/softdelete.py:248-255).
- **The search**: each word stemmed in English, Norwegian and Turkish and as written, each a prefix; every word must match the
  record (an entry: itself or the document it cites; a document: itself or one of its pages); ranked by where it matched
  (knowledge/search.py:1-24, 127-163).
- **What the search could not look into is said** (package 10, E6): how many of the documents the filters leave have a PDF no
  text was read from, the first five by name (knowledge/search.py:181-184; knowledge/resources/document.py:85-99).
- **Where the quote stands**: the entry's page names the page of the PDF its quote was found on, or says that it was not found,
  or that there is no text to look for it in; looked for on read (knowledge/checking.py:42-87).
- **How a source reads**: "Test and Test (2027), p. 4, Test 2.1" (two authors joined by "and", in the reference by "&"; more as "et al."; several pages as "pp. 12–13")
  (knowledge/models/entry.py:142-155; knowledge/citation.py:57-62, 76-80).

### How people are named
- Most pages name a person by their full name, else their username (core/people.py:8-10). The History tab of every record
  and the activity log print the username the log row was written with (`user_name`), name or no name, and the knowledge
  pages print the username too (12b-G1, 12b-G2) (core/audit.py:334; core/formprops.py:101;
  templates/core/_audit_entries.html:11, 33). A person's own address is in their own account menu
  (templates/app_base.html:92-101). No page of the walk names anyone else by an e-mail address (asserted).

## 12b.3 What the story walks (TasksMessagesStory.chapter_12b, numbers by hand)

The state chapters 0-12a leave (Wednesday 16.12, 08:00 in Oslo): chapter 3's pump service, every 7 days from 18.11 for the
owner, planned on 18.11 up to 02.12 and never planned since; B-2026-001 in TT-01 (380 fish); the reader (the operator and
store worker) without any right on Tasks, Messages or the library, and without an address. She is given
test.reader@example.com on the Users page first, so a page that named her by it would show it.

- **The task job behind**: the pump's tasks of 18.11, 25.11 and 02.12, never done, are overdue: Today **3**, Open **3**,
  Overdue **3**; the Tasks page says **1 recurring task is not planned up to today**.
- **The task job runs** (`generate_tasks`, the server's): from 03.12, but at most 7 days back (09.12; the cap does not
  decide here, the rule has no day from 03.12 to 08.12), to 14 days after today, 30.12: **09.12, 16.12, 23.12, 30.12**, each made by nobody (the log's user empty). Today **5** (4 overdue, 16.12 due
  today), Open **7**, nothing behind.
- **Who a task can be for**: before a role gives it, the reader is not offered and a task for her is refused; she reaches
  neither Tasks nor Messages (403). A role "Test task worker" (Tasks: Read, Messages: Read) is given to her on the Users page.
- **A task**: "Test oxygen check" at TT-01 (the form starts there from `?place=`), about B-2026-001, high, due today at
  10:00, for the reader. The same at TT-02 is refused: "B-2026-001 has no fish at TT-02 …". Today **6**, Open **8**. Its
  checklist, two lines.
- **The reader's drawer**: start, complete (not cancel, reopen, edit, delete). She starts it, ticks the first line, completes
  it with a note ("Test: 9.1 mg/L at 08:15, probe rinsed"); her cancel is refused (403, a POST). Done today: Today **5**, Open
  **7**.
- **Reopened by the owner**: open, the start and completion cleared; her note kept as her note, kind "completion note". A new
  checklist is refused once a line is ticked.
- **Overdue on read**: at 10:30 in Oslo the task due at 10:00 is overdue: Overdue **5**, Today **6**, Open **8**, with
  nothing written. Cancelled by the owner (a blank reason refused first): Today **5**, Open **7**. Neither the note nor the
  reason is in the log.
- **The pump service paused**: its untouched tasks from today on (16.12, 23.12, 30.12) removed and logged as deleted by the
  owner; 18.11, 25.11, 02.12 and 09.12 stay, overdue: Today **4**, Open **4**, Overdue **4**.
- **A direct conversation**: the owner writes to the reader; her unread count **1**, then nothing once she opens it; the
  deputy, not in it, gets 404. She answers and deletes her answer (the owner may not: 403); the owner's page no longer shows
  its words.
- **A channel**: "  Test   hall " kept as **Test hall**; "test HALL" refused ("A channel with this name already exists.");
  the log's creation: name Test hall, members "Test Reader, test.owner", owners "test.owner". No word of any message is in
  the log; no conversation or message row at all. The owner cannot leave while she remains, and is still its owner after; she leaves ("You left
  Test hall.") and can no longer open it (404).
- **The library**: the reader 403. A document "Test notifiable diseases of salmonids": the year 2028 refused ("The year
  cannot be later than next year (in press)."), 2027 taken; its DOI stored as **10.1000/TEST.BKD**, its authors as "Test,
  A." and "Test, B."; no file.
- **An entry** opened from the document (its source filled in): a draft, its source "**Test and Test (2027), p. 4, Test
  2.1**"; reviewed by the owner; its statement edited: a draft again, and said. The reader, given Knowledge entries: Edit
  (a role, Test librarian), reviews it: the list names its reviewer **test.reader**, her username, not Test Reader as
  Tasks and Messages do (12b-G2). Found by "kidneys"; listed "Added by test.owner"; the document's delete refused ("1
  knowledge entry still belongs to it.").
- **No address**: the task form (before and after the reader is offered), the reader's drawer, inbox and direct conversation,
  New message, New channel, the channel's members, the knowledge entries and the entry's and document's read pages, the
  oxygen check's History tab and the activity log of the tasks and the channels name nobody by an e-mail address but the
  viewer, exactly once, in her own account menu (the reader's address asserted saved first). The History tab and the log
  name the people by username (test.reader, test.owner). The task's log carries its
  completion note and reason as "Private text", never their words; the deleted message's words stay in its row (12b-G3);
  at 10:30 the task's version and log are as they were (overdue is read).
- **Both looks and three languages**: Tasks (Today and Completed), Recurring tasks, the channel, the library and the knowledge
  entries drawn with what the walk left on them and their menu words in English, Norwegian and Turkish, none naming anyone
  else by an address (the looks test of farm/tests/test_e2e_ch12b.py).

**What 12b leaves**: the reader with an address and the roles Test task worker and Test librarian; the pump service paused
with four overdue tasks; the oxygen check cancelled; a direct conversation (one message, one deleted) and the channel Test
hall (the owner alone); the document and its entry, reviewed by the reader.

## 12b.4 What it logs

- **A task**: created, changed (its status with who and when, its checklist ticks as ☐/☑ lines, a note added) and deleted
  on the shared log, its free text as a digest (tasks/services.py:52-78, 97-104, 206-207, 224-225); a planned task made by the
  job is logged as by nobody (tasks/services.py:272-273); one removed by a replan as deleted by who changed the recurring
  task (tasks/services.py:289-297).
- **A recurring task**: as every record, its description private (tasks/services.py:46-49, 68-73).
- **A channel**: created, renamed, its members and owners changed, deleted with its last member; never a message; direct
  conversations not at all (messaging/services.py:16-18, 114-147, 181-197).
- **A document and an entry**: as every record; an entry's review is a change of its status, reviewer and time
  (knowledge/resources/entry.py:145-152; knowledge/services.py:24-32).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 12b-G1 | **medium (privacy); a go-live blocker; closed by core-fixes-6** (the Users form, `createsuperuser` and every save refuse "@" in a new or renamed username, `core.people.username_problem`; core.W007 counts the old ones, never naming them; core/tests_address_usernames.py; any other username is taken, one made of a phone or an identity number too: the help on the field asks for a name) (review 12b, M1) | **A username could be an e-mail address, and it is printed to colleagues for good.** Before, the Users form invited it ("Letters, digits and @ . + - _ only") and asked no name. Every activity-log row keeps `user_name`, the username, and the History tab of every record and the activity log print it, name or no name; the knowledge pages print it too (12b-G2); a person without a name is named by it everywhere else (`person_name`). The log is append-only and no erasure covers `user_name` (docs/erasure.md:253-256): an address written there stays. The walk's owner and deputy (`createsuperuser`, no name) are "test.owner" and "test.deputy" everywhere; its History tab and log pages show usernames. Acted out on red-proof refs: 49069691362 (the earlier check: the reader renamed test.reader@example.com with no name, listed so on New message), 49076417607 (`person_name` returning the address: the channel's log roster failed first) and 49085035673, the current check, `person_name` alone changed: it failed at the first check, the task form, on its own assertion (story_ch12b.py:88, nobody_else:31, "['test.deputy@example.com'] != []"). That the Users page accepts such a username is read from its form, not walked. | core/forms.py:76-108 (:98); core/people.py:8-10; core/audit.py:334; core/formprops.py:101; templates/core/_audit_entries.html:11, 33; messaging/services.py:114-118; docs/erasure.md:253-256 |
| 12b-G2 | low (the walk acts it out; a symptom of 12b-G1's class) | **The knowledge pages name a person by username, not by name.** "Added by", the reviewer on the list, the entry's and the document's read pages and the review panel print `str(user)`, the username, where most pages print the full name: the walk's reader, who reviews an entry, is "test.reader" on the knowledge entries and "Test Reader" on Tasks and Messages. | templates/knowledge/entry_list.html:44, 49; templates/knowledge/entry_detail.html:12; templates/knowledge/document_detail.html:25; templates/knowledge/_review.html:7; knowledge/resources/entry.py:111-113, 133; knowledge/words.py:21-28 |
| 12b-G3 | low-medium (privacy; medium if the data-protection officer reads an author's delete as an erasure) (review 12b, L5) | **No page erases a message's words, deleted or not, and nothing ends their keeping.** On the data-protection officer's written instruction the platform's database administrator replaces them (docs/erasure.md, A person's words in another row). Deleting one hides it for good on the pages ("not what it said"), and the row keeps its words: the walk asserts the deleted message's body still in its row. A person's messages stay when they are deactivated, and in backups. A knowledge entry's statement, quote and "Person" (an expert's name) are logged in plain text, as the owner's 2026-11-10 decision covers only task text. The database viewer masks a message's body. | messaging/services.py:276-284; messaging/models.py:126-142, 151; messaging/views.py:276; docs/erasure.md:1-7; knowledge/models/entry.py:62, 73, 76 |
| 12b-G4 | info (chapter 12c to check) | **Messages and the library are not sealed**: free text may name a sealed experiment's tank (a message, a statement), and the library is read by its own right. Tasks are sealed with their place, day and batch. Whether the planned AI assistants, which will listen to `message_posted` and read the library, honour the seals is to be decided before they land. | tasks/sealing.py:1-14; messaging/services.py:1-21; messaging/events.py:1-14; knowledge/models/entry.py:46-58 |
| 12b-G5 | info (low for operations) | **The task job must run, and days it lost leave no trace.** A page's read never plans; when the job stops, today's planned tasks are missing from every count, and the pages say how many recurring tasks are behind (the walk acts it out). Days lost to the 7-day cap are never made and nothing says so: once the job has been down 23 days, its oldest days are gone, and the notice goes away when it runs again; for a maintenance task a missed service looks like none due. The server schedules it hourly. | tasks/read.py:121-141; tasks/services.py:250-253; deploy/web/jobs.sh:7, 167-170 |
| 12b-G6 | info | **Nothing listens to a posted message yet**: Messages are polled (5, 15 and 30 s); the push and the AI assistants are planned, and an assistant can take part in a conversation in the data only. | messaging/events.py:1-14; messaging/models.py:25-40 |
| 12b-G7 | **low-medium (safety)**; **closed 28.12.2026** (warned and logged when a task or a recurring task is saved, and when a trial is started, given another tank, relieved of one or closed to its readers over it; the Start dialog says it ahead; a draft seals nothing, so booking says nothing: tasks/read.py `reaching`, `out_of_sight_at`, `lying_on`; the list and the drawer name them; experiments/tests/test_tasks_out_of_sight.py) (review 12b, L1) | **A task's people are chosen by their role alone.** No seal is asked when the people are offered or when the job hands out tasks: a person who sees a sealed unit can give a task there, due inside the cell, to someone not granted, for whom it does not exist, and nothing tells the giver. **The recurring variant**: an open-ended routine at a unit later booked to a confidential experiment overlaps the cell for good; once that experiment is started it vanishes for everyone not granted, whoever runs it among them, who can neither see, pause nor edit it, while the job keeps planning it. Not a leak: a job silently undelivered. | tasks/read.py:144-148; tasks/forms.py:87-94; tasks/services.py:259; tasks/sealing.py:1-14; tasks/models.py:153 |
| 12b-G8 | low; **closed 28.12.2026** (the member longest in the channel who can use Messages manages it, and becomes its owner with their first change, logged; a direct conversation says that the other no longer reads it: messaging/services.py `acting_owner`) (review 12b, L4a) | **A channel whose only owner is deactivated, or loses Messages, cannot be managed**: nobody can add, remove or promote members (the platform admin gets 404), and the person stays listed; a direct conversation with a deactivated person still takes posts. | messaging/services.py:44, 64-86, 260-262; messaging/models.py:93-94 |
| 12b-G9 | low; **closed 28.12.2026** (the list says "Nobody" when none of its people can read tasks, and names them: tasks/read.py `reaching`) (review 12b, L4b) | **A recurring task whose people all left plans tasks for nobody**, while its list still names them ("Nobody" only for a series with no people at all): chapter 3's pump service, for a person who left, would keep coming with no assignee and no warning. | tasks/services.py:259; tasks/resources.py:290, 307 |
| 12b-G10 | low; **closed 28.12.2026** (another file, authors, year or DOI takes the reviewed entries back to draft: knowledge/services.py `source_changed`; knowledge/tests/test_source_changes.py) (review 12b, L4d) | **A reviewed entry stays reviewed when its document changes**: replacing the PDF its page and quote point at, or the document's reference, takes no citing entry back to draft; agents will act on reviewed entries only. | knowledge/forms/entry.py:87-92; knowledge/models/entry.py:52-54 |
| 12b-G11 | low; **closed 28.12.2026** for the server error (the taken days are read past the seal: tasks/services.py `materialise`); a task moved into a place the editor cannot see is still kept when the rule changes, as a moved task is touched (review 12b, L4e) | **A replan reads through the editor's seal**: in the request, `withdraw` and `materialise` see the tasks as the person editing the series does, so a series task moved into a cell they cannot see is neither withdrawn nor counted as taken, and the unique key refuses the new row (a server error). | tasks/services.py:257, 294 |
| 12b-G12 | low; **closed 28.12.2026** (review 12b, L4f): the entries of a task that was removed for good are hidden with its removal, which is stamped with the trial (`core/audit.py` `_of_the_gone`; experiments/tests/test_tasks_out_of_sight.py `LogOfAWithdrawnPlanTests`); a removal that no trial stamped hides nothing | **A withdrawn task's creation row can outlive its seal**: a replan deletes a planned task outright; its CREATE row, written before a cell was booked and stamped with no work, then hides by no row that still exists, and stays readable to log readers not granted (title, place, day inside the cell, people). What it shows was public when written: a gap in the seal's rule, not a new disclosure. | tasks/services.py:297; core/audit.py:103-122, 141-154 |

Chapter 3's 3-G1 (no maintenance log of equipment) stands: a recurring task on the equipment plans the work, and its
completion note is the only record of it.

## Bugs (sure of)

None found in what this chapter walks.
