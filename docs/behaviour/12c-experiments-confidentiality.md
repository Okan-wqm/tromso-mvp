# Chapter 12c: experiments and confidentiality — a trial on the farm, and who sees what of it

Part of the behaviour catalogue (owner, 2026-11-27; the plan's chapter 12 split by the coordinator on 2026-12-12: 12a the
reports, 12b tasks, messages and knowledge, 12c experiments and confidentiality, the last chapter). Read from the code at
`main` 44547c82, on the branch `wip/behaviour-ch12c`, and checked again after `main` d3df2d49 (medicine stock slice 1,
core-fixes-6a) was merged into it; every claim cites the file and line it was read from, at that merge. The end-to-end
walk of this chapter is `ExperimentsStory.chapter_12c` in `farm/tests/story_ch12c.py`, run by
`farm/tests/test_e2e_ch12c.py` after chapters 0-12b. The reference for the experiments is README › Research › Experiments
(README.md:4747-5225) and `docs/experiments.md`; the plan and the owner's amendments of the seal are in
`F:\dev\balik-notes\plan\exp-access\`.

Where the inputs come from:
- the people and their roles are chapters 0 and 1's (the lead, the reader, the two platform admins); the places chapter 2's
  (North, Test Loop 1 with TT-01, TT-02 and TT-03, the pond TP-01); the protocols chapter 6's (Test grow-out and its draft
  copy);
- the fish chapter 7's and 11's (B-2026-001: 200 graded into TT-03 on 07.12, TT-02's 300 moved into it on 15.12);
- the medicated feeding of TT-03 on 12.12 and the florfenicol course that covers it, chapter 10's (8 days: harvest from
  21.12);
- the tasks, messages and log rows chapter 12b left as read gaps: 12b-G4 (messages are not sealed), 12b-G7 (a task's people
  are chosen by role alone), 12b-G12 (a withdrawn task's creation row outlives its seal);
- the gaps earlier chapters handed on: 5-G11 (the store reads every feeding), chapter 6's experiment right (an experiment
  writes the farm's own assignments, docs/behaviour/06-protocols-profiles-fasting.md:26-27) and chapters 7-8's guard of
  confidential work (docs/behaviour/07-batches-stock.md:43-44; docs/behaviour/08-feeding.md:46-47).

**Not walked here**: a template (Save as a template, a copy of one); a draft's tanks placed by hand (only the seeded deal,
and a by-hand placement refused on the copy); a whole system booked (`ReplicateSystem`); a factor other
than the diet; changing a draft's day 0 (the placements that move with it); a replacement tank (`replace_unit`); the open
audience and sealing a started open experiment (its refusal without Oversee is the start's, walked); a share to a
role, a share that ends by its date (its window is judged on the database's clock, which the story's clock does not move),
the results and the design parts; the team's windows; `manage.py experiments_take_lead`, `experiments_roles`,
`check_experiments`, `experiments_sealing_preflight`; the Research collaborator role; the database viewer and the admin;
alarms on a sealed cell and who is told; sensors and the monitoring wall; regulatory reports (they count every unit by
design); a write dated inside a past cell by someone who may not read it, refused by core-fixes-6a's guard (its own
tests: experiments/tests/test_write_paths_sealed.py; walked here only from the other side, an overseer's weighings of
past days of the cells taken); 12b-G11 (a replan read through the editor's seal). Their rules are described below as the code has them.

## 12c.1 Pages and actions

| Page | What it does | Who may (config/access.py:127) | Code |
|---|---|---|---|
| Experiments (`/research/experiments/`) | Three views, Experiments, Mine and Templates, filtered by status, site and species, searched by number, name, and the hypothesis of those whose design the person reads; the counts of groups and replicates through the design's own managers | Experiments: Read | experiments/resources.py:127-179; config/navigation.py:137-139 |
| The form (create, edit) | Details (name, species and site chosen once, hypothesis, endpoint, day 0, duration, notes) and Approval (FOTS reference, its last day, an on-call phone, care and biosecurity instructions); Design, Places and Team tabs on an existing one; History | Create makes one; Edit changes it | experiments/forms.py:31-114; experiments/resources.py:282-321 |
| Design (`<id>/design/`) | The factors' grid and the groups' grid, saved as a whole | Edit, and the team | experiments/resources.py:451-483; experiments/services.py:205-230 |
| Places (`<id>/places/`) | The seeded deal of a pool (Randomise) or a row a replicate by hand with a reason | Edit, and the team | experiments/resources.py:486-536; experiments/services.py:532-643 |
| Start (`<id>/start/`) | The design's errors (block) and warnings (one box with their fingerprint); starting fixes the design and writes the diet | Edit, and the team | experiments/resources.py:539-576; experiments/services.py:718-762 |
| Copy (`<id>/copy/`) | A new draft or template with the design, never the tanks, allocation or team | Create, and who reads the design | experiments/resources.py:579-634; experiments/services.py:766-822 |
| The read page (`<id>/view/`) | Overview (where it is in its days, a draft's findings or a started one's deviations, a row a replicate with its figures), Data (per tank its days, feedings and links), Team, Who looked (the lead's) | Read; the tabs by the parts the person holds | experiments/resources.py:43-45, 236-275 |
| Release, Replace (`<id>/release/<placement>/`, `<id>/replace/<placement>/`) | A tank of a running experiment leaves, or is replaced, with its reason | Edit, and the team | experiments/resources.py:638-708; experiments/services.py:880-978 |
| Sharing (`<id>/sharing/`) | Who may read it (open, sealed, private) and the shares of its parts; a revoke | the lead alone (the platform admin: 403) | experiments/resources.py:711-846; experiments/services.py:986-1083 |
| Raw data (`<id>/raw-data.csv`) | Every value recorded on its tanks on their days, one row each | who reads its data; every download and refusal logged | experiments/resources.py:812-830; experiments/rawdata.py:45-101 |
| Delete | A draft only, with its design and placements; a started one is refused | Delete, and the team | experiments/models.py:183-188 |

There is no page that closes an experiment (12c-G1). The menu: Experiments under Research, a heading of its own in the
Production workspace (config/navigation.py:135-139). Oversee is a column of the role matrix offered by Experiments
(config/access.py:127-133).

## 12c.2 Rules and computed numbers

### An experiment (experiments/models.py:79-188)
- **One species and one site**, chosen once; a generated number `E-<year of the site's clock>-<n>`, never reused, given on
  saving (experiments/forms.py:111-114; experiments/models.py:89-90, 139-142). Its creator is its lead, logged as a change of
  its team (experiments/resources.py:148-153).
- **Its status goes forward only**: draft, running, closed (experiments/models.py:44-56). A template is a draft without a
  start day or an allocation; a started experiment has its day 0, hypothesis, endpoint and allocation (database checks,
  experiments/models.py:152-163).
- **The design**: factors (one diet at most; a diet level names an active feeding protocol of the species, another level a
  label and a number), groups with a role (test, control, negative or positive control), a level of every factor, and
  numbered replicates (experiments/models.py:191-384). The grid is saved whole, matched by id, one row "Design" on the
  experiment in English; two factors or groups of one name are refused, every fault at once (experiments/services.py:97-110,
  121-184, 205-230).
- **The tanks**: a placement books one tank to one replicate for days, both included; a tank is in one experiment at a time,
  drafts included (an exclusion constraint) (experiments/models.py:387-427). The seeded deal sorts the pool's codes by
  SHA-256 of "seed:code" and gives the i-th to the i-th replicate in the design's order (experiments/allocation.py:17-27);
  as many items as replicates, or refused (experiments/services.py:590-643). By hand needs its reason
  (experiments/services.py:557-559). A tank another experiment holds is refused with that booking's days, never with the
  experiment (experiments/services.py:456-470; experiments/read.py:66-95); a form offers it disabled with the days
  (experiments/forms.py:385-402).
- **What is wrong with a design** is one list, derived on read (experiments/design.py:348-356): errors block Start (no
  hypothesis, endpoint, day 0 or lead; a day 0 past the farm's window; no group; a group without replicates or a level; two
  groups of the same levels; a protocol not active or of another species; a tank not allocated, off the site or outside the
  days; a unit's own or a batch's assignment in a tank's way) and warnings are acknowledged (one group; fewer than two
  replicates; no control; unequal groups; a protocol not assigned yet; tables that differ beyond the feed; a replicate in
  several systems; a system holding tanks of different groups; once day 0 has come, a tank without fish, with two batches,
  or not weighed on day 0) (experiments/design.py:118-339). The warnings carry a fingerprint, so a start whose warnings
  changed is asked again (experiments/design.py:59-65; experiments/forms.py:540-552).
- **Start** fixes the design for every writer (migration 0002's triggers) and applies the diet through the farm's own
  assignments: each diet group's protocol on each of its tanks, unit by unit, from the placement's first day to its last,
  noted "<number> · <group>" (experiments/services.py:691-762). It is refused for a superuser and for anyone without
  Oversee when day 0 has passed and the experiment is sealed or private: it seals the records of those days
  (experiments/services.py:738, 1049-1061). One row "Status: Draft → Running" with the warnings acknowledged
  (experiments/services.py:753-761).
- **Once started** the hypothesis, endpoint, day 0 and duration are disabled on the form ("Copy it to change the design"),
  the name, notes and approval stay editable (experiments/forms.py:31-34, 88-91).
- **The overview** reads every figure from the farm for the same stay and days: the batches of the species in each tank on
  its days, the fish and the book biomass now while it runs, the survival from the fish there at the end of the first day
  less the fish lost since (mortality, cull, an adjustment down; a move is no loss), the feed conversion from a measured
  point on day 0 (experiments/read.py:150-266).
- **Deviations** are derived, never stored, never refused: a batch that came in, fish moved between replicates or out of the
  trial, a feed on no band of the group's protocol, a ration that does not follow the diet (experiments/read.py:343-491).
- **Data and raw data**: per tank its days and the feedings of them; the CSV every value on its tanks on their days, one row
  each, voided records out, every download in the read log, the team's too (experiments/read.py:284-297;
  experiments/rawdata.py:45-101; experiments/resources.py:812-830).
- **Release** ends a tank's placement on its last day (yesterday at the earliest, never later than booked) with a reason,
  and ends its diet row the same day; **Replace** brings another tank into the replicate from today, free of every booking
  (experiments/services.py:880-978).
- **Copy** takes the design (the same protocol rows), the hypothesis, endpoint, duration and notes, and empty replicates;
  never the placements, the allocation, the team (its copier leads it), the approval or the care instructions
  (experiments/services.py:766-822; experiments/forms.py:29-31).
- **Delete**: a draft only, with its design and placements, one log row each; a started one says "It has started: it is kept
  as a record. Close it instead." (experiments/models.py:183-188) — and nothing closes one (12c-G1).

### Who reads an experiment (experiments/models.py:59-69; experiments/sealing.py:88-105)
- **Open**: everyone who reads experiments. **Sealed** (the default): its team, the people or roles its lead shares a part
  with, and the platform admin for support, each such read logged. **Private**: its team and its shares only
  (experiments/models.py:116-117; experiments/sealing.py:88-96). The lead alone sets it, logged
  (experiments/services.py:1064-1083; experiments/resources.py:750-809).
- **The parts** a share opens: design, results, systems (the tanks), data, water; the results bring the data, the design and
  the systems, the data the design and the systems, the water the systems (experiments/models.py:479-486;
  experiments/sealing.py:21-37). **So nobody can be granted a trial's data without its tanks** (REVIEW-12b's weak point
  answered: `granting('systems')` is data, results, systems and water, asserted); the reachable asymmetry is the other way:
  a holder of the water or the systems sees the tanks, never their fish.
- **A share** is for one person or one role, for a reason, until a day at most two years ahead; a revoke keeps the row;
  each share and revoke is one row "Shares" on the experiment (experiments/models.py:493-560; experiments/services.py:997-1046).
  Its window, and a team place's, is judged on the database's clock (experiments/sealing.py:40-46).
- **Oversee** (the role matrix): the farm facts of every sealed experiment's tanks (stock, feeding, water, health, tasks,
  alarms), never its design, results or team; the experiment shows as a card, "Research trial", its lead, its approval, its
  on-call phone, its days and its care instructions, each card read logged `oversee` (experiments/read.py:495-570;
  core/sealing.py:276-293). The platform admin is never an overseer (experiments/sealing.py:108-123).
- **An outsider** (anyone else): a sealed or private experiment does not exist: its pages answer 404, and its cells and
  every record on them dated inside them are absent from every page, list, count, choice and export
  (README.md:4986-4992).

### The seal (core/sealing.py)
- **A cell** is a tank or a system booked to a started sealed or private experiment for its days, on its site's clock (the
  view `experiment_cells`, migrations 0004, 0007, 0008; experiments/models.py:602-619). **A draft seals nothing**
  (experiments/migrations/0007_cells_from_start.py:12).
- **The rule is the managers'**: every model that reaches a unit, a system or another keyed record declares its seal
  (core/sealing.py:41-43, 536-591; a missing one fails the system check, core/sealing.py:629-648), and its managers narrow
  its rows for the person looking inside the same statement (core/sealing.py:1004-1015, 1145-1149). A record on a cell is
  hidden when its day is inside the cell (a row that spans days, when the two overlap; a unit or a system itself while
  today is inside) (core/sealing.py:677-691). Farm records are facts, which Oversee opens; the experiment's own are
  science (core/sealing.py:35-37, 784-791). The farm's declarations: farm/sealing.py:8-54; the tasks': tasks/sealing.py:7-14
  (a task with its unit or system and due day and its batch; a recurring task while its days overlap a cell); the store is
  exempt (inventory/sealing.py:1-11); messages and the library declare nothing (no `sealing.py` in `messaging` or
  `knowledge`: they reach no keyed record).
- **The primitives** for what a manager cannot say: `hidden_among(model, ids)`, which of given rows are hidden, in one
  statement driven by those ids (core/sealing.py:1082-1091); `visible_count` and `visible_exists`, a count or an existence
  through a relation asked of the related model's own manager, where a join would count the hidden rows too
  (core/sealing.py:839-861); a seal's `hidden_with`, a row hidden while one of its children is (core/sealing.py:549-550,
  774-778). The store's figures read as the system (inventory/read.py:91-103; inventory/views.py:245-257). The withdrawal is
  worked out as the system and holds the fish for everyone with the same end, names a unit or batch the person may not
  see "a restricted unit" or "a restricted batch" (farm/health/withdrawal.py:1677-1712), and of a source the person may
  not read (a course or a medicated feeding inside a cell) says "What holds them is in confidential work that is not
  shared with you." in place of its medicine, method and days (`withheld`, `describe`, core-fixes-6a;
  farm/health/withdrawal.py:1575-1620).
- **The activity log** leaves out the rows about a record hidden from the person (decided at read time,
  core/audit.py:62-131) and those stamped, when written, with a work hidden from them (core/audit.py:141-154, 157-176).
- **Sealing over past days**: starting a sealed experiment whose day 0 has passed, or sealing a started open one, makes the
  records of the days already passed the experiment's; only an Oversee holder does it (experiments/services.py:1049-1061).
- **A share of the water or the systems never shows the fish**: such a tank is "In confidential work — fish data not shared",
  no count, no stock or feeding dialog, no figures of its stay, and the stock and feeding services refuse its writes
  (farm/stock/read.py:743-765, 783-794; farm/stock/views.py:131-190; templates/farm/production_units.html:108;
  farm/stock/services.py:220-256).
- **The write guard** (core-fixes-6a): every stock, feeding and health write asks first whether a row of its units on its
  day (or its days) would be hidden from the writer, the seal's own rule asked of a row not written yet, and is refused
  with nothing of that day said; the dialogs read their day through it (core/sealing.py:1094-1142;
  farm/stock/services.py:220-256; farm/stock/read.py:768-780). An Oversee holder writes into the cells: walked, the night
  watch's transfer, feeding and weighings, two of these dated 12.12 and 14.12, days of the cells already passed.

### What an outsider sees on the pages that touch a sealed tank (walked unless said)

| Page | The outsider | Code |
|---|---|---|
| Production units, its drawer, the meal board | the tank absent while today is in its cell; a released one back, empty, its cell's lines hidden in its history; fish moved out of the cell in their new tank, their history line out of the cell hidden | farm/stock/views.py:131-190, 216-241 |
| A tank's history before its cell | the tank named on another unit's line from before the cell (TT-01's grading of 07.12 names TT-03; 12c-G6) | templates/farm/_unit_drawer.html:170 |
| Feeding records, Water chemistry | the rows dated inside the cell gone, those before it kept | farm/sealing.py:35, 44 |
| Tasks, Recurring tasks | a task at the tank due inside the cell gone, also one given to the outsider (12b-G7) | tasks/sealing.py:9-10 |
| Activity log | the rows about hidden records gone; a withdrawn task's creation row back once the task is gone (12b-G12) | core/audit.py:103-154 |
| Feed plan | the need the same, the eaters without the tank, one signed line "Difference from confidential work" (owner, 2026-12-03) | inventory/feed_plan_page.py:304-343; inventory/feed_plan.py:295 |
| Storage, Movements | the day's feed per site and feed from every feeding: a day only the trial eats singles it out (5-G11, 12c-G3) | inventory/views.py:245-257 |
| Withdrawal (a unit's row, its drawer, the harvest dialog) | the same block and end for everyone; the tank named "a restricted unit" and, in place of the course, "What holds them is in confidential work that is not shared with you." (core-fixes-6a; asserted whole, beside the team's block naming TT-03, the medicine, the method and the days). The words stored when someone who read the course acknowledged them stay as they saw them (12c-G2, open until core-fixes-6a-2's B1; not walked) | farm/health/withdrawal.py:1575-1620, 1677-1712 |
| Messages, the library | not sealed: a person's text may name the trial (12b-G4) | messaging/services.py:1-21 |
| The experiment | 403 without Experiments: Read; 404 with it | core/crud.py:782-783, 817-818; experiments/resources.py:123-125; experiments/sealing.py:302 |
| Regulatory reports (not walked) | every unit counted, by design; a unit or batch the reader may not see is "a restricted unit" | README.md:5030-5032 |

## 12c.3 What the story walks (ExperimentsStory.chapter_12c, numbers by hand)

The state chapters 0-12b leave (Wednesday 16.12, 10:30 in Oslo): B-2026-001 in TT-01 (380 fish) and TT-03 (500: 200 at 75 g
graded in on 07.12, 300 at 60 g moved in from TT-02 on 15.12, 33.000 kg); TT-02 and the pond TP-01 empty; TT-03's only
feeding, chapter 10's 0.050 kg of Test Medicated 3 mm on 12.12 at 08:00, covered by the florfenicol course (harvest from
21.12); nobody holding Oversee (experiments 0005 gives it on migrate, to roles that existed then: none in a fresh database).
Chapter 11's harvest from TT-01 inside its bath's withdrawal is recorded as destroyed since core-fixes-6a (11-G4); none of
it touches the trial's tanks.

- **Who reads what** (11:00): the lead takes English on her account menu (saved on her account, Norwegian before; her
  pages' language follows). Roles on the Roles page: Test researcher (Read on
  every area, Experiments: Create, Edit, Delete) for the lead; Test farm reader (Read on every area but Experiments, Water
  chemistry: Create) for the reader, the outsider; Test night watch (Read on every area, Experiments: Oversee) for a new
  person, Test Night (invited, his password set through the mail's link, signed in), with chapter 7's operator role. The
  reader is refused the experiments (403); the copy of Test grow-out is made active.
- **The draft**: E-2026-001 "Test diet trial", salmon at North, day 0 Saturday 12.12, 28 days (the final weighing 09.01.2027),
  bFCR, approval Test FOTS 30881 to 30.06.2027, an on-call phone, care instructions; sealed; the lead leads it.
- **The design**: the diet factor; Control (Test grow-out) and Test (its copy), one replicate each. Two groups named
  Control and control are refused ("Two groups are called control."), nothing saved. The log's row: "Factors: Diet (diet) /
  Control (control group): Diet = Test grow-out; 1 replicate / Test (test group): Diet = Test grow-out (copy); 1 replicate".
- **The deal**: a pool of one tank for two replicates refused ("The pool has 1 items for 2 replicates…"), nothing placed. Seed
  2026: SHA-256("2026:TT-03") = 7e1b2d4a… sorts before SHA-256("2026:TT-02") = ce40d3c1…, so **Control R1 = TT-03, Test R1 =
  TT-02**, 12.12 to 09.01; logged "Places" and "Allocation: Randomised, seed 2026".
- **A copy**, E-2026-002 (day 0 14.12): the design, no tanks, no allocation, its copier its lead. TT-03 by hand is refused it:
  "TT-03 is booked by another experiment from 2026-12-12 to 2027-01-09." (a draft reserves its tanks; the other experiment
  is not named). The copy is deleted.
- **A draft seals nothing**: the reader sees TT-02 and TT-03, and the medicated feeding of 12.12; she samples TT-03 at 11:00
  (10.6 °C, 9.10 mg/L). The owner plans "Test TT-03 oxygen round", daily at TT-03 for her from today: the save plans 16.12 to
  30.12, **15 tasks**, each made by nobody; the reader sees them, and the log's 15 creation rows.
- **Start**: no error; five warnings (the copy not assigned yet; one replicate a group; Test Loop 1 holding both groups' tanks;
  TT-02 and TT-03 not weighed on day 0). Day 0 has passed, so the owner (the platform admin: "…not an overseer, whatever its
  roles") and then the lead (no Oversee yet) are refused, each leaving the draft, no diet row and no "Status" row. With
  Oversee given her (a role, Test overseer), the warnings not acknowledged are asked; acknowledged, **it runs**: Test grow-out
  on TT-03 and the copy on TT-02 from 12.12 to 09.01, noted "E-2026-001 · Control" and "· Test"; the log's "Status: Draft →
  Running" with the five warnings. Oversee is taken back from the lead (it was hers to seal the past days): what she
  reads from here on she reads as the team.
- **Who sees what** (12:00): the team sees TT-02 and TT-03 with the chip "E-2026-001 · Control · R1", TT-03's **500** fish;
  the outsider sees neither, and no word of the trial; the night watch sees the 500 fish and the card "Research trial · Lead:
  Test Lead · Approval Test FOTS 30881 valid until 30.06.2027 · on call … · 12.12.2026 to 09.01.2027" with the care
  instructions, never the number or the name (the number is on the team's same page, the chip); the experiment answers him 404 and his list is empty; the platform
  admin opens it (support). **Sealed over past days**: the medicated feeding of 12.12 and the reader's own sample of today
  are gone from her pages, which keep TT-03's sample of 09.12 (before day 0); the team and the night watch see both. The
  oxygen round's 15 tasks leave the reader's Tasks and her log (12b-G7's recurring variant, walked). The overseer's log of
  the assignments carries "E-2026-001 · Control" (12c-G5).
- **The night watch at work**: 12:15, **50** of TT-03's fish to TP-01 (density) at the share's book average (15 000 + 18 000)
  g ÷ 500 = 66 g: TT-03 **450 fish, 29.700 kg**, TP-01 **50, 3.300 kg**; 12:25, 0.120 kg of Test Grower 3 mm into TT-03.
- **What the outsider sees of it** (12:40): TP-01 with 50 fish, held to 20.12 (**harvest from 21.12**), the same block and end
  as the team's; where the team's names TT-03 and the course ("Test Florfenicol, in feed from 12.12.2026 …: withdrawal 8
  days"), hers reads, whole, "These fish were treated in a restricted unit. What holds them is in confidential work that is
  not shared with you." (core-fixes-6a: no medicine, method or days); its history's transfer without the line out of
  TT-03. TT-01's history names TT-03 on the grading of 07.12 (12c-G6). The store's
  Movements of today: North, Test Grower 3 mm, **0.120 kg**, while her feeding records of the day are none (12c-G3). The feed
  plan of Test Grower 3 mm at North: the same need; the team's eaters TT-01, TT-03 and TP-01, hers TT-01 and TP-01 and the
  signed line "Difference from confidential work". Fifteen of her pages carry no word of the trial, and eleven of them are
  read beside the lead's, what the seal removes on the lead's page and not on hers: TT-03 on Production units,
  the pond's drawer, the meal board, the feeding records, the water, the feed plan's line and the assignments; the oxygen
  round on Today, Open and the recurring tasks; the trial's number in the activity log. TT-01's drawer and the water
  history name TT-03 to her by design (records from before the cell), and the feed plan and the store's movements name no
  unit: those four are read for the trial's words alone. The home page is not swept (its island is not in the tests'
  manifest).
- **The read page** (the team): Control R1, TT-03, B-2026-001, **450 fish, 29.7 kg, survival 100 %** (200 at the end of 12.12,
  none lost); Test R1, TT-02, **0 fish, survival 100 %** (300, none lost); no conversion yet, "Not weighed since the fish
  came in." for both (no weighing on day 0, which the start warned of). Three
  deviations: "TT-03 was fed Test Medicated 3 mm (1 feedings, 0.0 kg), which is on no band of Test grow-out." (12c-G4); "50
  fish were moved from TT-03 to TP-01 on 2026-12-16, and TP-01 is not a tank of the experiment."; "300 fish were moved from
  TT-02 to TT-03 on 2026-12-15, between two replicates.". Data: TT-03 **2 feedings, 0.170 kg**; TT-02 none. The raw data's
  rows of both feedings; the download in the read log.
- **The endpoint, bFCR** (12:50): the night watch enters the trial sheet's weighings on the tanks' stock dialogs, two of them
  on days of the cells already passed: 12.12 (day 0), TT-03's 200 at **75 g** and TT-02's 300 at **60 g** (the book's
  averages then: nothing recorded moves); TT-02 again on 14.12 at 60 g, the last day all its fish were there; TT-03 today,
  after the move and the feeding, 450 at **66.1 g** = **29.745 kg**. Control R1 from 12.12 to today: feed 0.050 kg (12.12;
  today's 0.120 kg is the next window's, the fish being weighed before the day's meals), growth 29.745 − 15.000 + 3.300 (the
  50 moved out, credited) − 18.000 (the 300 moved in, not grown here) = **0.045 kg**, **bFCR = eFCR = 0.050 ÷ 0.045 = 1.11**;
  Test R1 from 12.12 to 14.12: no feed, no growth, no conversion, "No feed recorded up to the last weighing.". TT-03's stay on
  Production units (row and drawer, from the 07.12 grading at 75 g): the same 1.11, its feed 0.170 kg, the team's; the
  outsider has no row of TT-03 and no drawer of it.
- **Shares** (the lead's page; the platform admin 403): the water to the reader (until 90 days from the database's today):
  TT-02 and TT-03 back on her Production units, "In confidential work — fish data not shared", no fish and no figures of the
  stay (the team's same page: 450 and 1.11); the sample, not the feeding, not the tasks. The data: TT-03's **450** fish, its
  bFCR **1.11**, the feeding and her tasks. Still 403 on the experiment (no
  Experiments: Read). Both revoked: neither tank. Four rows "Shares" on the experiment.
- **12b-G7, walked**: the owner gives "Test weigh twenty fish in TT-03", due today, to the reader, offered by role; the save
  says only "Task … created."; she sees it neither on her Tasks nor in its drawer (the lead's drawer at the same address
  opens it).
- **12b-G12, walked**: the owner pauses the oxygen round: its 15 tasks removed for good. The outsider's log shows the **15
  creation rows** again (TT-03, days inside the cell, for her) and none of the 15 removals; the team's shows 30.
- **Private**: the platform admin 404 and TT-03 off her Production units; sealed again, back. Who looked: the night watch's
  `oversee` reads and the admin's `support` reads.
- **Released**: TT-02, last day 14.12 refused ("…a tank leaves yesterday at the earliest."), 15.12 taken with its reason; its
  diet row ends 15.12. The reader sees TT-02 again, empty, and not chapter 11's transfer out of it on 15.12, inside its cell,
  nor the night watch's two weighings of it (the team's history has all three). Test R1's conversion now runs to its last
  day, 15.12, which has no weighing: none, and the page says "TT-02 has no weighing on 2026-12-15, its last day: …"; a
  weighing of 15.12 entered now comes after that day's move and is refused ("No fish of B-2026-001 are in TT-02 on
  15.12.2026 to weigh.", 12c-G7). Control R1 keeps its 1.11.
- **Fixed**: a changed hypothesis is not taken (the notes are); the delete page says "Close it instead." and the experiment
  stays; no route closes one (12c-G1).
- **12b-G4, walked**: the lead writes to the reader "Test: TT-03 runs E-2026-001 (Test diet trial) until 09.01.2027"; she
  reads it.
- **No address**: the read page's Team, Overview and Who looked tabs, the Sharing page, the night watch's and the reader's
  Production units name nobody by an e-mail address but the viewer, once.
- **Both looks and three languages**: the list, the read page, its Data tab and Production units for the lead with the trial
  on them and the menu's Research and Experiments (Forskning, Forsøk; Araştırma, Deneyler); Production units, the feeding
  records, the tasks and the feed plan's line for the lead and the outsider, TT-03 (and the task to weigh its fish) on the
  lead's and not on hers, and no word of the trial on hers (the looks test of farm/tests/test_e2e_ch12c.py).
- **The seal's check seen red**, on the merged main: with Oversee's rule broken so that a farm fact of a cell is hidden from
  nobody (core/sealing.py:291, 1072 and 1125, `fact and found.oversee` made `fact`; ref ci/behaviour-ch12c-red-merge, head
  902e3b89 = bbeb3e11 and that change; run 49178866734, 343 tests, 14 failures, all at assertions) both tests of the
  chapter fail on their first check of the cell, the outsider's Production units beside the lead's: story_ch12c.py:349,
  `sealed_from`'s outsider line (58), "'TT-03' unexpectedly found … : Production units, the outsider", the lead's same page
  having passed its line (57); chapters 0-12b and the trial's start walked green before it. The other 12 are the feed
  plan's ConfidentialTests (inventory.tests.test_feed_plan, the page producer a labels run adds). Before the merge the same
  break (at 291 and 1072) failed at the same check (run 49118014170, story_ch12c.py:329 then). Two earlier red proofs
  were mis-aimed and are kept as evidence of it: 49113837520 broke the seal's subquery,
  which is read only for a viewer with no id (core/sealing.py:313-321, 364-365, 374-390), so the walk, which signs people in, stayed green;
  49115281332 made a person's Reach hide nothing and failed on the overseer's page (story_ch12c.py:317 there), and showed
  that the outsider's own check, then a search for the trial's words, could not fail for a reader without Experiments:
  Read or Oversee: every outsider check now stands beside the team's same page.

**What 12c leaves**: E-2026-001 running, sealed, TT-03 in it to 09.01 and TT-02 released after 15.12; TT-03 weighed on 12.12
and 16.12 (450 fish, 29.745 kg, bFCR 1.11), TT-02 on 12.12 and 14.12; TP-01 with 50 fish held to 20.12; the night watch with Oversee (the lead without it again); the oxygen round paused; the weighing task at TT-03
for the reader.

## 12c.4 What it logs

- **The experiment**: created with its details; "Design", "Places", "Allocation", "Status" with the warnings acknowledged,
  "Shares", "Who may read it", "Reason it left", "Team", each one row on the experiment in English; its parts removed through
  the delete plan, a row each (experiments/services.py:205-230, 573-587, 753-761, 871-877, 1027-1029, 1080-1082). Its rows are
  shown only to whoever reads its design and systems (experiments/sealing.py:300-302).
- **The diet**: the farm's assignment rows, created and ended as the assignment page logs them (farm/feeding/assignments.py:106-151).
- **The reads**: a read of a sealed experiment by someone outside its team (its pages, the list, the activity log), the
  Oversee cards, every raw-data download and refusal, in the read log the lead reads on Who looked (core/sealing.py:1195-1213;
  experiments/sealing.py:192-207; experiments/read.py:567-569).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 12c-G1 | low | **No page closes an experiment.** The status machine has running → closed and the delete page says "Close it instead", but no service, route or form writes it: an experiment runs for ever, and the overview's reading of a closed one (the conversion to the last day, no "now") never applies. Walked: no `experiments:` route has "close" in its name. | experiments/models.py:50-56, 183-188; experiments/resources.py:323-339; experiments/read.py:184, 236-239 |
| 12c-G2 | **medium (confidentiality), open for the stored words**: the live words are fixed by core-fixes-6a (`farm.health.withdrawal.withheld`, `describe`), the stored ones wait for core-fixes-6a-2's B1 (a go-live item) | **A withdrawal's words named a hidden course.** Fish moved out of a cell are held for everyone with the same end (right), the unit "a restricted unit". Live, since 6a: every block, guard warning and the Treatments page say "What holds them is in confidential work that is not shared with you." in place of the course to whoever may not read it (walked: the outsider's block on TP-01 is exactly that, beside the team's naming TT-03, Test Florfenicol, in feed from 12.12.2026, withdrawal 8 days). Stored: an acknowledgement's reason and the log's "Handling/Withdrawal warnings acknowledged" keep the words as their writer saw them, so a team member's or an overseer's acknowledged move or harvest of held fish keeps the course's words in the activity log and every crud History tab, read by outsiders (core-fixes-6-PLAN 6a-2 B1: store ids, render at read time; read, not walked here: the walk's move asked no acknowledgement). | farm/health/withdrawal.py:1575-1658, 1677-1712; farm/handling/withdrawal.py:68-73 |
| 12c-G3 | low (5-G11 walked; inherent to the owner's "only kilos", 2026-12-03, and the coordinator's F5-3 of 2026-12-07) | **The store singles out a trial tank's feed by subtraction.** The Movements tab, the days of cover and the draw read every feeding, so on a day only the trial eats a feed at a site its kilos are exact: walked, North's Test Grower 3 mm of 16.12 is 0.120 kg, the trial tank's one feeding, and the row's own link opens an empty list for the outsider. | inventory/read.py:91-103; inventory/views.py:245-257; inventory/sealing.py:1-11 |
| 12c-G4 | low (a wrong figure and text) | **A deviation's kilos are cut, not rounded, and its count has no singular**: Django's `number_format` truncates, so 0.050 kg reads "0.0 kg", and "1 feedings" (walked); the pool's refusal says "1 items". | experiments/read.py:457-461; experiments/services.py:629-631 |
| 12b-G7 | **low-medium (safety)**, now walked | **A task's people are chosen by role alone**: walked both ways, a task at TT-03 due inside the cell given to the reader, who sees it nowhere, with a plain "created" for its giver; and the oxygen round planned for her before the start, gone from her pages from the start. Routed to core-fixes-6 as decided (refuse or warn when an assignee cannot see the place on the day). | tasks/read.py:144-148; tasks/forms.py:87-94; tasks/sealing.py:9-10 |
| 12b-G12 | low, now walked | **A withdrawn task's creation row outlives its seal**: walked, the 15 creation rows of the paused oxygen round (title, "TT-03 · Test tank 3 (Unit)", due days inside the cell, the reader) are back in the outsider's log once the tasks are removed; the removals stay hidden. What they show was open when written. | tasks/services.py:289-297; core/audit.py:103-154 |
| 12b-G4 | info, now walked | **Messages and the library are not sealed**: walked, the lead's message naming TT-03 and E-2026-001 reaches the reader. Whether the planned AI assistants honour the seals is to be decided before they land. | messaging/services.py:1-21; messaging/events.py:1-14 |
| 12c-G5 | low (confidentiality) | **The diet's assignment rows carry the experiment's number and group** in their notes ("E-2026-001 · Control"): an Oversee holder reads them on the assignments' log and the assignment's form, where the card promises never the number, name, group or replicate. | experiments/services.py:709-710; experiments/read.py:501-504; farm/sealing.py:36 |
| 12c-G7 | low (a trial figure lost; said on the page) | **A replicate whose fish leave before its tank's last day keeps no conversion.** A tank's window ends on its placement's last day once that has come, and needs a weighing that day; the day the fish leave, a weighing entered after the move finds no fish (the order of entry orders a day's operations), and the last weighing before it is not taken as the end. Walked: TT-02 weighed on 12.12 and 14.12, its fish moved out on 15.12 (chapter 11), released with 15.12: Test R1 "TT-02 has no weighing on 2026-12-15, its last day", and the 15.12 weighing refused. Weigh before the move, or read the window to the last measured point on or before the last day (a design call). | experiments/read.py:236-266; farm/feeding/read.py:938-956; farm/stock/fold.py:107-110 |
| 12c-G6 | low (MVP-READY:274, routed to core-fixes-6 as a sealing follow-up) | **A unit's history names a tank hidden today on a line from before its cell**: walked, TT-01's drawer names TT-03 on the grading of 07.12 to the outsider. | farm/stock/views.py:216-241; templates/farm/_unit_drawer.html:170 |

Chapter 5's 5-G11 is answered by 12c-G3; 12b-G11 stays read, not walked.

## Bugs (sure of)

- 12c-G4: a deviation's kilos cut to one decimal (0.050 kg as "0.0 kg") and "1 feedings" (experiments/read.py:457-461).
