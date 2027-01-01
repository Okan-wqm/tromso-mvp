# Chapter 1: the company, roles and rights, departments, people (HR)

Part of the behaviour catalogue (owner, 2026-11-27). Read from the code at `main` a63f0574 (2026-12-03); every claim
cites the file and line it was read from, as the lines stand at `main` f3794bf8 (2026-12-04: the citations moved with
newlook-dialogs-4 and newlook-reads-admin). The end-to-end walk of this chapter is `Story.chapter_01` in
`core/tests_e2e_story.py`, run by `core/tests_e2e_ch00_01.py` after chapter 0 (it stands on the platform admin, the
team lead's role and account that chapter 0 made).

## 1.1 Pages and actions

Company panel (config/navigation.py:28-90). "HR" is a section of it (config/navigation.py:69-88); the production people
are the same pages again under Production > Team (config/navigation.py:166-178, hr/urls.py:11, 36-37: one set of
views served under two mounts, the rows split by where a person is placed, hr/scope.py:11-14).

| Page (address) | Actions | Right (role matrix area, config/access.py) | Code |
|---|---|---|---|
| Platform settings (`/administration/platform-settings/`) | read, edit (one row, never added or deleted) | Platform settings: Read, Edit (config/access.py:176-179) | core/resources.py:220-239, core/forms.py:151-240, core/models.py:413-510 |
| Roles, Users | chapter 0 | platform admin only | core/resources.py:19-217 |
| Activity log (`/activity/`) | read, filter by text, person, record type, action, severity, dates; 50 a page | Activity log: Read (config/access.py:183) | core/views.py:67-108 |
| Departments (`/hr/departments/`) | list (tree order, head count today), search, status filter, create, edit, delete; brought back on Deleted records | Departments: Read, Create, Edit, Delete (config/access.py:99) | hr/resources/department.py:13-72, hr/forms/office_department.py, hr/models/office_department.py |
| Organization chart (`/hr/organization/`) | read | Departments: Read (config/navigation.py:76) | hr/views.py:312-326, hr/read.py:658 |
| Team list (`/hr/team/`) and a person's page | list (50 a page), search, filters (department, type, status), read page, create, edit; **no delete** (a last day) | Employees: Read, Create, Edit, All production, Everyone (config/access.py:98) | hr/resources/employee.py:17-141, hr/forms/employee.py, hr/services.py:194-376 |
| Scheduling settings (`/hr/settings/scheduling/`) | read, edit (one row) | Scheduling settings: Read, Edit (config/access.py:116) | hr/resources/scheduling.py:67-83, hr/models/scheduling.py:134-190 |
| Shifts (`/hr/settings/shifts/`, no menu line) | list, create, edit, delete; brought back on Deleted records | Shifts (config/access.py:102) | hr/resources/scheduling.py:11-37, hr/models/scheduling.py:32-90 |
| Holidays (`/hr/settings/holidays/`, no menu line) | list, create, edit, delete; brought back on Deleted records | Holidays (config/access.py:115) | hr/resources/scheduling.py:39-65, hr/models/scheduling.py:93-116 |
| Leave types (`/hr/settings/leave-types/`, no menu line) | list, create, edit, delete; brought back on Deleted records | Leave types (config/access.py:114) | hr/resources/leave.py:22-45, hr/models/leave.py:15-45 |
| Extra leave (`/hr/settings/extra-leave/`, no menu line) | list, create, edit, delete: days on top of a type's yearly allowance for one person and year; brought back on Deleted records | Extra leave, and Everyone on Employees | hr/resources/leave.py, hr/leave.py `allowed` |
| Working time groups (`/hr/settings/working-time/`, no menu line) | list, create, edit, delete; brought back on Deleted records; chosen on the person form | Working time groups | hr/resources/scheduling.py, hr/rules.py `limits_of` |
| Leave requests (`/hr/leave/`) | tabs Pending / Approved / Rejected / All (50 a page), search, file, change a pending one, approve, reject (with a note), cancel, shorten; **no delete** | Leave requests: Read, Create, Edit (= also approve, reject, cancel) (config/access.py:110-113) | hr/resources/leave.py:47-213, hr/views.py:104-197, hr/services.py:552-802 |
| Shift schedule (`/hr/schedule/`) | the week grid, plan a cell (dialog), plan a batch (`/hr/schedule/plan/`, POST), copy a week (`/hr/schedule/copy/`), change, clear | Shift schedule: Read, Create, Edit, Delete, Crew (config/access.py:103-106) | hr/resources/roster.py, hr/views.py:58-102, hr/services.py:380-550 |
| Team overview (`/hr/overview/`) | read a week in numbers | Shift schedule: Read; under Production > Team only for someone who leads production people (`LEADERS`, config/navigation.py:172); under Company > HR anyone with that Read whose HR is not all in Production (`OFFICE`, config/navigation.py:80), who sees their own row at least. The view asks only for the Read (hr/views.py:285-288) | hr/views.py:285-301, hr/read.py:598-623 |
| Today & attendance (`/hr/`) | the board (polled every 30 s), the muster count, the person's own Clock in / Clock out | Attendance: Read (config/access.py:107-109) | hr/views.py:200-281, hr/read.py:482-561, hr/services.py:853-895 |
| People on site (`/hr/today/on-site/`, a button on Today) | read: who is clocked in now, by name for an evacuation, and who is planned now and not clocked in; every opening is logged | Attendance: Read or Shift schedule: Read; every name only with Names on site (Attendance) or Everyone (Employees), else the names of the people one leads and the others as a number | hr/views.py `on_site`, hr/read.py `on_site` |
| Attendance (`/hr/time/attendance/`) | the team's stretches of the last fortnight, Mark present (create, with a reason), correct, void | Attendance: Read, Create, Edit, Delete | hr/resources/attendance.py, hr/services.py:897-994 |
| Hours worked (`/hr/hours/`, linked above Attendance) | per person and week the time of the closed stretches, what is open or forgotten said; CSV and for Excel | Attendance: Read | hr/views.py `hours_worked`, hr/read.py `hours_worked` |
| Admin (`/admin/hr/...`) | read-only lists of every HR record, deleted ones too; Restore for departments, shifts, holidays, leave types only | staff | hr/admin.py:1-6, core/admin.py:26-72 |

Exports: Hours worked (above), and Administration > Database's CSV of a table (core/urls.py:16,
platform admin only: `core.browse_database` is in no area, config/navigation.py:60) (GAPS 1-G9).

## 1.2 The company

- **The company's name and time zone are not on any page**: `COMPANY_NAME` and `COMPANY_TIME_ZONE` come from the
  server's environment (config/settings.py:237-239, 427-430) "until the platform owner's settings hold it"
  (GAPS 1-G1). The rail's foot and the mails say the name.
- **Platform settings** (one row, a database check keeps it one, core/models.py:413-510): correction window (days,
  1-3650, 31), a second person approves a withdrawal acknowledgement (fails closed: the approval is not built,
  core/forms.py:181-184), an unknown withdrawal end holds for (days, 1-3650, 180), the minimum withdrawal without one in the product text
  (degree-days, 0-5000, 500; LAW-4), clock tolerance (s, 0-3600, 300), a probe's four (a day needs readings in 12-24 hours,
  20; a reading stands for 60-3600 s, 3600; the days before a gap that cap an assumed temperature 1-30, 7; probe and samples may
  differ by 0-10 °C, 1.0),
  plan horizon (days, 7-3650, 730), the default temperature a ration is read at (0-40 °C, 10.0; core/forms.py:202-206), the
  hours a measured temperature gives the ration for (1-8760, 48), days planned in one go on the shift schedule (1-5000, 500),
  the sign-in's four (wrong passwords before a wait 1-20, 5; first wait 5-900 s, 30; longest 1-60 min, 15; the record kept 30-1095 days, 365), the
  seven limits the code held until 2026-12 (a weighing counts for the monthly report 1-366 days, 30; a yearly duty is due
  soon 1-366 days before, 60; recurring tasks planned ahead 1-366 days, 14; oxygen in mg/L and in % may differ by 1-100 %,
  10; looks salted: proofs within 2-31 days, 7, more than 1-720 hours apart, 24; a device offline after 1-100 missed
  intervals, 3), four degree-day
  rules, feeding's three (the share of the biomass a day's feed is asked again above, 1-100 %, 10; "Weigh soon" and "Weigh now"
  after so many days without a measured weight, 14 and 28), and the feed plan's four (chapter 11): days fed on past a target (0-365, 10), days counted for a batch without
  a target (1-3650, 90), warn this many days before an order-by day (0-365, 7), a delivery arrives this many days before
  the stock runs out (0-365, 2). Read once per request through `core.platform` (core/middleware.py:222-234, core/platform.py:29-126). A change goes
  through the withdrawal guard, which asks before it frees fish held today (core/resources.py:232-239).
  Walked: 31 → 45 (logged `[31, 45]`), then a stale form refused (step 1.1).
- In HR, the correction window also bounds how long after its last day an approved leave may still be shortened or
  cancelled (hr/services.py:697-706).

## 1.3 Roles and rights

The matrix itself is chapter 0 (0.3). What chapter 1 adds:

- **The role gives the verb; the relationship gives the rows** (hr/scope.py:1-13). A person's team is themselves, the
  people placed on the day asked in a production department they manage or in an office department they manage or any
  department below it; a holder of **Everyone** (`hr.all_employee`) has every employee (hr/scope.py:164-174).
  **All production** reaches every person placed in a production department, never the office's nor a leave reason
  (config/access.py:94-98, hr/scope.py:24). `Resource.scoped` applies it to the list, every record lookup and every
  lock (core/crud.py:597-606): a person outside it is a 404 (walked: the lead opens the page of the board member, placed outside her department tree: 404).
- **One's own record**: a lead does not write their own placement, title, last day, plan or attendance without
  Everyone (hr/services.py:561-564), and nobody decides their own leave (hr/services.py:652-659, by a database trigger
  too). Walked: the lead's own plan refused, her own leave's approval 403.
- **A hidden menu line is no access**: Today, Team list, Organization chart, Shift schedule, Team overview, Attendance
  and Leave requests under Company > HR are hidden for a person whose HR is all in Production, and refused at their
  address too (config/navigation.py:4-10, core/middleware.py:237-251).
- **The log of people is for Everyone**: what the activity log says about employees, placements, plans, leave
  requests and attendance is shown only to holders of Everyone (hr/apps.py:11-14, core/audit.py:31-34).

## 1.4 Departments

- An office department: name, code (capitals, digits, hyphens, underscores; stored upper case), parent, site,
  manager, status (active / inactive), description (hr/models/office_department.py:11-35, hr/forms/office_department.py:12).
- A **new** department needs a site (it gives its people their clock) (hr/forms/office_department.py:44-47).
- Database rules (hr/models/office_department.py:37-59): code unique among live rows ("Another office department
  already uses this code."), name unique under one parent and among the top-level ones, not its own parent, code and
  status checks; a trigger refuses a cycle however it is written (migration 0001), and the form says it on the field
  ("A department cannot be nested under itself or under one of its own departments.", hr/forms/office_department.py:52-60).
- **A department with a department under it is not deleted** (`parent` is PROTECT, hr/models/office_department.py:24-27),
  and one with people placed in it is made inactive, not deleted (`Posting` links are PROTECT, hr/models/posting.py:30-41).
- Deleted: hidden, kept, logged; brought back by the platform admin on Deleted records, checked like a new one
  (core/admin.py:26-55, core/softdelete.py:355-432); what its delete took that does not come back is said
  (core/admin.py:51-52). Walked: delete Test Accounts, restore it (version: created 1, deleted 2, restored 3).
- The list: tree order, the head count the viewer may see today (hr/read.py:78-86), "No manager" / "No site" chips in the
  new look (hr/resources/department.py:55-72). The production departments are the farm's (chapter 2).
- The organisation chart counts the same people per box, placed in it today (`direct`) and with the boxes below it
  (`total`), as far as the viewer reaches (hr/read.py:637-649). Walked: the admin sees Test Office 1 / 2, Test Accounts
  1 / 1, Test Board 1 / 1; the lead the same for her two boxes and 0 / 0 for Test Board.

## 1.5 People

- **A person** (hr/models/employee.py:23-91): number (letters, digits, `. / - _`, unique among live rows), an account or
  none, a first and last name only without an account (a database check: one with an account is named by it), an
  employment type (staff, student, researcher, technician, advisor, contractor, volunteer), first day, last day.
  **No pay, bank, identity number, address or contact column** (hr/models/employee.py:29-31; hr/tests/test_boundary.py).
- The account is chosen only by a holder of Everyone (it decides who reads the person's private words)
  (hr/forms/employee.py:78-83); only accounts that are active and not someone else's are offered (hr/forms/employee.py:75-77).
- **A person is never deleted**: a last day closes the record (hr/resources/employee.py:29, hr/screens.py:12-14); a last
  day that would leave plans, held leave or punches outside is refused, naming them (hr/services.py:125-148, 327-349);
  later pending leave is cancelled and later plans removed with the last day (hr/services.py:351-378).
- **Where a person works is a dated placement** (hr/models/posting.py): exactly one department of either kind (a check),
  one placement on any day (an exclusion constraint). A move closes the open placement the day before and opens the next
  (hr/services.py:283-325). Walked: the clerk moved to Test Accounts from 01.11.2026, the office placement ends 31.10.2026.
- A new person is placed in a department of the panel the form is opened in (hr/forms/employee.py:37-45, 84-86).
- **Within the employment**: no shift, presence, punch or leave before the first or after the last day
  (hr/services.py:77-90).

## 1.6 Time: shifts, holidays, the schedule

- **A shift** (hr/models/scheduling.py:32-90): name, code, start, end (an end at or before the start is the next day),
  break 0-240, grace 0-120, tone 1-8, status. Span = end − start modulo 24 h; **paid minutes = span − break**
  (hr/models/scheduling.py:24-29, 76-83). The break must be shorter than the shift (hr/models/scheduling.py:85-90).
  Worked: 07:00-15:00 with 30 min break = 480 − 30 = 450; 22:00-06:00 = 480 − 30 = 450 (step 1.5).
- **Real instants**: a shift on a day becomes two UTC instants through the site's time zone, so a night shift over a
  clock change is 7 or 9 hours (hr/clock.py:8-30).
- **A holiday**: a day, a name, a site or every site; one per day per site (hr/models/scheduling.py:93-116). Never seeded.
- **Scheduling settings** (one row, hr/models/scheduling.py:134-190): standard week 2400 min, minimum rest 660 min, most
  days in a row 6, rest rule warn/block (warn), working weekdays Monday-Friday, punch window 120 min, absent after 30
  min, a clock-in forgotten after 16 h (1-168). Labelled defaults, **not the law** (README "Scheduling settings").
- **The schedule** (hr/models/roster.py): one plan per person and day (a unique constraint among live rows, "This
  person already has a plan for this day."), a shift or planned off, a private note. Rules on every save
  (hr/rules.py:72-106): overlapping shifts and a shift on approved leave block; a short rest warns or blocks by the
  setting; more than the standard week, too many days in a row and work on a holiday always only warn, whatever the
  setting says (hr/rules.py:99-116; the setting's label promised more: GAPS 1-G12). A batch plans at most the
  platform setting's cells (hr/services.py:455-461).
- **Team overview** (hr/read.py:598-623): per person the days working, off and on leave in the ISO week, the planned
  minutes and planned − standard. Worked: two day shifts and one day off in the week of 16.11.2026 = 2 × 450 = 900
  minutes, 900 − 2400 = −1500 (step 1.9).
- **The other limits** of Scheduling settings: the longest working day (540 min), the shortest weekly rest (2100 min), a
  break in a shift longer than 330 min, the longer break (30 min) from 480 min of work, and the hour from which the evening
  before a holiday counts as one (18:00, or none). Each only warns; a working time group (1.1) may have its own figures, and
  a value looser than the default is saved with a warning (hr/rules.py `limits_of`, hr/models/scheduling.py `looser`).

## 1.7 Leave

- **A leave type**: name, code, days a year (empty: no limit), needs approval, status (hr/models/leave.py:15-45).
- **A request** (hr/models/leave.py:65-116): person, type, first and last day, status (pending, approved, rejected,
  cancelled), reason (private), decision note (private), decider, time. No overlap for one person while pending or
  approved (an exclusion constraint).
- **The days charged are read, never stored** (hr/leave.py:38-52): the days whose weekday is a working weekday and
  that are no holiday of every site or of the site the person is placed on that day; split by year across New Year.
  Worked: Thursday 26.11 to Wednesday 02.12.2026 = 7 days − Saturday and Sunday − the holiday of Monday 30.11 = 4
  (step 1.8).
- **The balance** = the yearly allowance − the days charged by the pending and approved requests of the year
  (hr/leave.py:55-74). A request over it is refused on the type's field (hr/services.py:588-597), the days said as the Leave types list says an allowance (`floatformat` -2, in the reader's language). Worked: 25 − 4 = 21;
  3 working days of a type with 2.5 a year refused ("… and 2.50 are left.", in Norwegian "2,50").
- **One approval step**: the decider holds Edit, has the person in their team on the first day and is not the person
  (hr/services.py:645-681, hr/scope.py:145-156). A type that needs no approval is granted when filed
  (hr/services.py:612-613). Cancel: the person or a decider while pending; an approved one, before its first day, by the person or a
  decider (hr/services.py:725-736); a decider shortens or cancels a started one within the correction window (hr/services.py:697-802).
- **Privacy**: the type only for the person, a decider and Everyone; the reason only for the person and Everyone; both
  private texts masked in the log (hr/resources/leave.py:64, 89-104; hr/scope.py:158-161).

## 1.8 Attendance

- **A stretch, not a day** (hr/models/attendance.py:23-66): clock-in, clock-out (none while in), `via` self or entered,
  a private note; an entered stretch needs a reason, no two of a person overlap and at most one is open (exclusion
  constraint).
- **Clock in / out** at the server's time, never the browser's; needs Read on Attendance and an employee row of one's
  own; refused while a stretch is open (or none is), and refused for a forgotten clock-out with the way forward
  (hr/services.py:837-895). Walked: in, in again refused, out.
- **Mark present / correct / void** (hr/services.py:897-994): times typed on the clock that governs them, never ahead of
  now (hr/services.py:897-909). Worked: 07:00-15:30 on 17.11.2026 in Oslo (UTC+1) is stored 06:00-14:30 UTC, 510 minutes.
- **The board** (hr/read.py:482-545, hr/rules.py:152): upcoming, not in yet, absent, present / late, done, on leave,
  clock-out forgotten, and "here, not planned"; **On site now** counts every open clock-in, whoever looks
  (hr/read.py:546-561). Hours worked adds up the closed stretches by week (GAPS 1-G4).

## 1.9 What it logs

| Record (log name) | Create | Change | Delete | Restore | Who reads the entries |
|---|---|---|---|---|---|
| platform settings | — | every field, old → new | — | — | Activity log: Read |
| role, user | chapter 0 | | | | |
| office department, shift, holiday, leave type, scheduling settings | form fields | changed fields | yes (soft) | on Deleted records, logged | Activity log: Read |
| employee, placement | `add_employee` (hr/services.py:207) | `change_employee`, `move`, `leave_company` | — (a last day) | — | Everyone only (hr/apps.py:13-14) |
| plan | `plan_day` / `plan_shifts` with any rule warnings (hr/services.py:518-550) | yes | clear (soft, logged) | — | Everyone only |
| leave request | `file_leave` (reason masked) | change, approve, reject, cancel, shorten | — | — | Everyone only |
| attendance record | punch / entered (note masked) | correction | void | — | Everyone only |

**Versions and conflicts**: every HR record is an `AuditedModel` with a `version` (core/models.py:38-57); an edit from a
form opened at an older version is refused ("Someone else changed this … while you were editing it. The form now shows
their version; make your changes again. What you had entered is not saved: …", core/confirmed.py, core/crud.py), and so is a delete of a
record changed since its confirmation (core/crud.py:1199-1268). Walked: the platform settings and Test Office.
The HR services' records (people, placements, plans, leave, attendance) are restored nowhere: entered again on their page
(hr/screens.py:8-9, core/softdelete.py:386-392; core/admin.py:58-67: no Restore action for them).

## 1.10 Both looks and three languages

- New look (`?ui=next`, kept in a cookie, core/ui.py:1-66): the Departments, Team, Leave, Shifts, Holidays, Leave types
  and Attendance lists are the shared list island (each tab's `list_rows`), Scheduling settings, Today, the Team overview
  and the Organization chart have their own `_next` templates (hr/views.py:253-255, 298-300, 324-325). Since newlook-reads-admin (main
  92250002) a person's read page, a leave request's read page, the activity log and the platform settings are drawn in
  the new look too (none of them is in core/tests_newlook_coverage.py's `GAPS` any more). Walked: the department list in both looks, the same rows and counts, and the menu words; the rest of the walk is in
  the classic look (the other lists' new look is held by their own tests, e.g. hr/tests/test_list_next.py).
- Three languages: every word above in en, nb and tr; the activity log is stored in English and shown in the reader's
  language (core/audit.py:178-185). Walked: Departments / Avdelinger / Departmanlar, the log's actions in Turkish; a
  person's saved language beats the cookie (the lead's pages stay Norwegian).

## 1.11 Empty and error states

- Empty Departments list: "The office departments of the company, such as Finance. The production departments are under
  Production." (hr/resources/department.py:49; walked).
- Empty Team list: "The people of your team appear here. Someone who manages a department sees the people placed in it."
  (hr/resources/employee.py:106).
- No active leave type: the request form says so and where types are added (hr/forms/leave.py:73-85).
- A refused write says why on its field or as the page's message, and nothing is saved (core/crud.py:1151-1166).

## 1.12 Tests that hold the chapter

hr/tests/ (test_departments, test_employees, test_scope, test_leave, test_roster, test_attendance,
test_one_path, test_governing, test_boundary, ...), core/tests_settings.py and core/tests_platform.py (platform
settings), core/tests_versions.py and core/tests_rev.py (versions), core/tests_private_log.py (private texts), and the walk
`core/tests_e2e_ch00_01.py`.

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 1-G1 | medium | **The company's name and time zone are not editable on a page**: environment variables, changed only by a redeploy. The comments say "until the platform owner's settings hold it". | config/settings.py:237-239, 427-430 |
| 1-G2 | medium (FIXED 2026-12-28: the balance stands on the request, the approval and the person’s page) | **The leave balance is shown nowhere**: `hr.leave.balance` (days left of the yearly allowance) is called by no page; a person or a lead learns it only from a refusal. | hr/leave.py:70-74 (no caller outside the tests) |
| 1-G3 | low (FIXED on this branch) | **The refusal over the allowance printed raw decimals**: a `Decimal` through `%`, so "2.50" in Norwegian and Turkish where the page says "2,50", and "2.00" where the Leave types list says "2". Now `floatformat(-2)`, as the list. Red first: CI run 47117956752 (ref `ci/behaviour-ch00-01-red`, head 229b7a51: the story without the fix), the story's step 1.8 in Norwegian. | hr/services.py:591-597 |
| 1-G4 | medium (FIXED 2026-12-28: the page Hours worked; not payroll) | **Worked time is not summed anywhere**: no page totals a person's worked minutes of a day or week from the stretches (README: "Nothing in the code sums worked time yet"); payroll is postponed by the owner. | hr/read.py (no sum), README "Totals" |
| 1-G5 | closed | **No production department in this chapter**: the Production > Team mount and the production realm were not walked by chapter 1 (its people are all office people). Chapter 2's walk places people in Test Hall A and walks Production > Team, the Crew block and the leaders-only Team overview (docs/behaviour/02-sites-systems-units.md, 2.2). All production is still held by hr/tests only. | hr/urls.py:11, hr/scope.py:24-28 |
| 1-G6 | low | **Restore is in Django's admin only** (an English, classic page outside the app's look) and only for departments, shifts, holidays and leave types; a deleted role is not restorable at all (0-G6). | core/admin.py:26-55, hr/admin.py |
| 1-G7 | low | **The team lead cannot invite her own staff**: only the platform admin creates accounts (0-G9); HR's "Create" on Employees makes a person without an account. | core/resources.py:1-2 |
| 1-G8 | closed | New look: a person's and a leave request's read pages, the activity log and the platform settings were classic bodies in the new frame; newlook-reads-admin (main 92250002) drew them in the new look. | core/tests_newlook_coverage.py (`GAPS`) |
| 1-G9 | low | **No export** of the Team list, the leave list, the attendance or the activity log (CSV/PDF), short of the platform admin's database viewer. | core/urls.py:14-16 |
| 1-G10 | closed (audit) | Usernames and role names were unique case-sensitively: `Test.Lead` and `test.lead` could both exist. The forms refuse a second spelling and name the first, and unique indexes over the folded name hold it (core 0032; a database with a pair stops before the release, by name). An e-mail address stays unique by the form only: two accounts made outside it may share one, and each gets its own link (core/tests_account_mail.py). | core/people.py `same_name`, core/tests_one_name.py |
| 1-G11 | **medium** (FIXED 2026-12-28: only a holder of Everyone names a manager) | **Departments: Edit widens a person's own reach without a word.** The office department form offers any active account as manager, the editor too, and a department's manager reaches everyone placed in it and below it. A person whose role holds Departments: Edit plus Leave requests: Edit (and Attendance: Create) can make themselves manager of the top office department, then read the whole office's Team list and plans, decide everyone's leave but their own, see every request's type (sick leave included) and enter anyone's attendance. The change is logged, but the matrix says nothing under Departments (no `Area.note`), and "the role is the verb, the department the rows" is defeated by a verb. Production departments: Edit will do the same (chapter 2). Options for the owner: only a holder of Everyone sets a manager, or a note under the area as for Regulatory reports. Not fixed here. | hr/forms/office_department.py:48-49; hr/scope.py:5-7, 164-174; hr/resources/leave.py:98-103; config/access.py:99 |
| 1-G12 | **medium** (FIXED 2026-12-28: the setting is named for what it decides, a rest shorter than the minimum) | **The rest rule's "Block" blocks only a short rest.** The setting is labelled "A short rest, a long week or too many days in a row" and its help says "Block: the plan is refused", but only a rest shorter than the minimum follows it; a week over the standard and too many days in a row always only warn. HR that sets Block to enforce the consecutive-days limit gets a 7-day run saved with a notice. Fix the label or the rule (owner's choice). Not fixed here. | hr/models/scheduling.py:146-147; hr/forms/scheduling.py:99; hr/rules.py:99-104, 115 |
| 1-G13 | low | **"On site now" (the muster count) counts a self clock-in made from any device and network**: nothing binds a punch to the site. If the count is meant for an evacuation, that is an owner decision to record. | hr/services.py:853-872 |
| 1-G14 | low (presets on a page since 2026-12-28: `/roles/ready/`) | **Preset roles and role-changing migrations are not catalogued as pages**: `manage.py ready_roles` makes preset roles, and hr/0010, hr/0012 and experiments/0005 change preset roles' rights (logged as the system), so a role can come to exist or change without the Roles page. | core/roles.py `create`; docs/ops/first-admin.md (step 2) |
