# Chapter 6: feeding protocols and assignments, temperature profiles, fasting rules

Part of the behaviour catalogue (owner, 2026-11-27). Drafted read-only at `main` 2793ce7d, its citations moved to
`main` 16656f18 (2026-12-07); every claim cites the file and line it was read
from, as the lines stood then. What the walk does is checked by it; the claims on code changed since the draft (fasting, the first day's ration,
the estimate's credit, a Closed site, the backdating window) were read again; the rest is the draft's reading, cited.
The end-to-end walk of this chapter is `FeedingStory.chapter_06` in `farm/tests/story_ch06_08.py`, run by
`farm/tests/test_e2e_ch06_08.py` after chapters 0-5; what it needs fish for is walked in chapter 8.

Chapter 6 holds the tables a ration is read from. The ration itself, the estimate between weighings and the meal board
are chapter 8. The stock the tables are applied to is chapter 7.

## 6.1 Pages and actions

All pages but Handling rules are in Operations › Feeding (config/navigation.py:110-121). Handling rules are in Setup,
in the stock area (config/navigation.py:201).

| Page (address) | Actions | Right (role matrix area) | Code |
|---|---|---|---|
| Protocols (`/operations/feeding/protocols/`) | list (search: name, species, notes; filters: species, status; the count of rows in force today); create (always a draft); edit; delete; **Feeding table** tab (a grid of weight bands × temperature columns, saved as a whole, a draft refresh when the columns are typed); **Duplicate** (a draft copy with its table) | Feeding protocols (config/access.py:47) | farm/resources/feeding_protocol.py:29-148, 218-265; farm/forms/feeding_protocol.py; farm/feeding/protocols.py |
| Assignments (`/operations/feeding/assignments/`) | list (search: protocol, unit, batch, notes); new (one or several units, a whole batch, or a batch in chosen units: a row each, one group); edit one row; delete before its first day | Protocol assignments (config/access.py:48) | farm/resources/feeding_protocol.py:269-287; farm/resources/assignment_tab.py:56-; farm/forms/assignment.py; farm/feeding/assignments.py |
| Temperature profiles (`/operations/feeding/temperature-profiles/`) | list; create (draft); edit; delete; **Points** tab (a row list, editable until assigned); Duplicate | Temperature profiles (config/access.py:51) | farm/resources/temperature_profile.py:26-188; farm/feeding/profiles.py |
| Profile assignments | as protocol assignments | Profile assignments (config/access.py:52) | farm/resources/temperature_profile.py:191-; the same farm/forms/assignment.py |
| Handling rules (`/handling-rules/`) | list (search: species, note); create; edit; delete; the fast typed as hours or days | Handling rules (config/access.py:26) | farm/resources/handling_rule.py; farm/forms/handling.py; farm/models/handling.py:44-120 |

There is no export. The rows of an assignment are also written and ended by an experiment's start and amendments, under
the experiment's right (farm/feeding/assignments.py:1-5, 105-110). That is chapter 12c's.

## 6.2 Rules

### Feeding protocols
- **One species, a name unique among live protocols** (case-insensitive) (farm/models/feeding_protocol.py:102-104,
  124-126).
- **Status: draft → active → retired** (farm/models/assignment.py:33-36, 81-100):
  - a new protocol is offered only Draft (farm/forms/feeding_protocol.py:77-80);
  - active needs a table ("Fill in its feeding table first …", farm/models/feeding_protocol.py:147;
    farm/models/assignment.py:69-70);
  - an assigned protocol cannot go back to draft (farm/models/assignment.py:75-76);
  - it cannot be retired while a row is in force today or later (`TargetedAssignment.runs_today_or_later`). "Today"
    there is each row's own place's clock (6-G5, closed by core-fixes-5).
- **Fixed once assigned** (owner decision Q3): the species, the expected FCR, the uneaten share, the expected
  mortality, the three between-band rules (farm/models/feeding_protocol.py:68-69) and the table
  (farm/feeding/protocols.py:67-69). The form disables those fields with "Fixed: the protocol is assigned. Duplicate it
  to change it." (farm/forms/feeding_protocol.py:72-76); the model refuses them too (farm/models/assignment.py:88-91).
- **The general values**, each a database check with its message (farm/models/feeding_protocol.py:40-56, 123-137):
  - expected FCR 0.50–3.00 (required);
  - uneaten feed 0–50 % (empty: none);
  - expected mortality 0–30 % a month (empty: none; read by the plan ahead only);
  - each between-band rule `smooth` (a new protocol's) or `step` (farm/models/assignment.py:39-42;
    farm/forms/feeding_protocol.py:85-90 keeps the stored one when the form does not send it).
- **The feeding table** (farm/forms/feeding_protocol.py:93-215; farm/feeding/protocols.py:46-86):
  - temperature columns are typed as "4 8 12 16" (a decimal comma or point). There are 2 to 12 of them
    (MAX_COLUMNS, farm/forms/feeding_protocol.py:22), each once, at most one decimal, within the temperature parameter's range (farm/forms/feeding_protocol.py:101-123). Two
    columns are the minimum: the SFR is read between them, never outside;
  - a band runs from its lower weight up to, not including, its upper weight; only the last band may lack an upper
    weight; the bands meet without gaps, and at least one is needed (farm/forms/feeding_protocol.py:198-210). The database refuses an overlap
    (exclusion constraint) and two bands starting at one weight (farm/models/feeding_protocol.py:203-208);
  - each band has its feed (a feed named by a live protocol cannot be deleted, farm/models/feeding_protocol.py:170), meals a day 1–48, and optionally
    its own FCR, uneaten share and mortality (empty: the protocol's) (farm/models/feeding_protocol.py:154-179);
  - every band has an SFR in every column, 0–15 % a day (0 is "do not feed at this temperature")
    (farm/feeding/protocols.py:46-50; farm/models/feeding_protocol.py:41-43, 216-239);
  - saving replaces the stored bands and cells in one transaction, under the protocol's lock and version. It is
    refused when the protocol is assigned or was changed meanwhile, and an active protocol cannot lose its table
    (farm/feeding/protocols.py:61-86).
- **Duplicate** writes a draft named "… (copy)", "… (copy 2)" …, with the general fields and the whole table
  (farm/feeding/protocols.py `duplicate`). The name is the next free one, cut with "…" where it would not fit, so a protocol whose
  name fills its 100 characters is duplicated too (core/copies.py). It needs the add right; what is refused is said on the
  page (farm/resources/assignment_tab.py `DuplicateView`).
- **Delete** follows core.crud. A protocol that rows name is protected (`ProtocolAssignment.protocol` PROTECT,
  farm/models/feeding_protocol.py:270-271).

### Assignments (protocols and temperature profiles alike)
- **One rule, written once** for both tables (farm/models/assignment.py:1-13). A row targets a unit, a whole batch or
  a batch in one unit (farm/models/assignment.py:167-171). The database keeps one live row in force per unit, per batch and per batch in a unit
  on any day (three exclusion constraints, farm/models/assignment.py:107-129), and a row must name a unit or a batch, its last day on or after
  its first (farm/models/assignment.py:111-115).
- **The most specific row wins**: the batch in this unit, else the unit's row, else the whole batch's
  (farm/feeding/resolve.py:29-44). A unit's row for another species is read past and kept, so the page can say why
  (farm/feeding/resolve.py:39-40; farm/feeding/ration.py:415-422). A whole-batch row follows the batch through transfers and splits; after a
  grading each part resolves its own row (farm/feeding/resolve.py:6-9).
- **On create** (farm/forms/assignment.py:85-163; farm/feeding/assignments.py:54-72):
  - only an active table is offered (farm/forms/assignment.py:92-94) and accepted (farm/models/assignment.py:175-181);
  - a batch must be of the table's species ("%(batch)s is %(species)s; the protocol is for …", farm/models/assignment.py:182-184), and
    since core-fixes-4 a unit-only row the species of the fish in the unit (6-G2): it is refused when, on a day it covers
    up to today (today's fish for a row that starts later), the unit held fish none of which are of the table's species
    ("T-01 holds Atlantic salmon (SAL) on 11.12.2026; the protocol is for Rainbow trout (RBT).", said on the dialog's
    Units). Cleaner fish beside the production fish take a table of their own species; an empty unit takes any species'
    row (a planned stocking); a started row is ended whatever came into its unit since, and a row whose first day moves
    earlier (or last day later) is asked the fish of the days it gains (core-fixes-4 REVIEW-1 L10) (`TargetedAssignment.clean`,
    `_asked_days`, `_other_species`, farm/models/assignment.py; the dialog, the edit form and an experiment's start alike;
    test farm/tests/test_unit_assignment_species.py);
  - no row is written, changed or deleted in a unit whose fish data the person may not read today (a trial's tank they
    hold the water or the systems of), as no stock or feeding is recorded there, nor a whole batch's row when a unit
    holding the batch now is such a unit; the species check never names such a unit's fish to them, and the dialog
    offers no batch they read only in such units (core-fixes-4 REVIEW-1 L10: `farm.feeding.assignments._refuse_withheld`,
    `AssignmentTab.allowed`, `farm.forms.assignment.batches_in_stock`; experiments/tests/test_withheld_assignments.py);
  - the batches offered are those with fish now (farm/forms/assignment.py:40-50);
  - the first day may be at most the correction window back (31 days by default, 45 in the story) (farm/forms/assignment.py:47-52). It is read on
    the clock of each unit chosen, or of the units a whole batch is in now (6-G4, closed by core-fixes-5);
  - units the chosen batch has not been in yet are accepted, with a notice after saving ("… has not been in TT-03 yet:
    the row applies once it is.") (farm/forms/assignment.py:150-163);
  - the rows are written together, each logged, after the table is locked and asked again whether it is still active
    ("… is no longer active: it was changed meanwhile.") (farm/feeding/assignments.py:105-123). The right is asked by the
    write itself (`access.require`, farm/feeding/assignments.py:96-102).
- **On edit**, the unit and the batch are fixed (farm/forms/assignment.py:172). Before its first day everything else may
  change. From its first day only the last day and the notes change, and the last day is yesterday at the earliest
  ("The days before yesterday keep their protocol …") (farm/forms/assignment.py:190-201; farm/models/feeding_protocol.py:264-268). A started row
  cannot be deleted (`delete_blockers`, farm/models/assignment.py:194-198).
- **Ending a row from code** (an experiment): shortened only, never before its first day, yesterday at the earliest once
  started; logged as an edit with before and after (farm/feeding/assignments.py:126-150).
- A row stays with a deleted or voided unit or batch (DO_NOTHING), and the database refuses a hard delete
  (farm/models/feeding_protocol.py:272-275).

### Temperature profiles
- **What it is**: the water temperature over the fish's weight for one species, as points (weight g → °C). Between two
  points the rule is smooth or a step; before the first point the first value applies, after the last the last
  (farm/models/temperature_profile.py:1-12; farm/feeding/growth.py:86-97).
- **The same status rules as a protocol** (`Assignable`). Species and the between-points rule are fixed once assigned,
  and so are the points (the Points list is shown only while unassigned) (farm/models/temperature_profile.py:33-70;
  farm/resources/temperature_profile.py:48-50).
- **Points**: at most 30 (MAX_POINTS, farm/models/temperature_profile.py:30), one per weight (a unique constraint),
  weight 0–max and temperature within the parameter's range (farm/models/temperature_profile.py:95-100). An active profile keeps at least one point
  (farm/resources/temperature_profile.py:57-63).
- **What reads it** (farm/feeding/ration.py:555-609):
  - the plan ahead, at the fish's projected weight;
  - **today's ration and any past day's ration with no measured temperature**: with neither, the stand-in (the
    species' optimum, else the platform's default) (farm/feeding/ration.py:14-17, 593-609).

  The model, the menu's comment and the list's empty text say so (6-G6).
- A profile in force without points is read past as no profile, and the page names it (farm/feeding/ration.py:606-609,
  308-310).

### Fasting rules (handling rules)
- **One live rule per kind of handling and species**, plus one per kind for every species (NULL counted equal); the
  kinds are harvest, transport, grading and treatment (farm/models/handling.py:44-110). Walked: a second salmon harvest
  rule refused ("There is already a rule for this handling and species.").
- **The platform's four starting rules**, for every species, flagged to be checked with the farm's vet: harvest 72 h,
  transport, grading and treatment 24 h (farm/migrations/0017_handling_rules.py:19-41), each with a longest fast of a day
  more (96 h and 48 h; farm/migrations/0064_plan_time_fast_maximum.py). A fast planned or checked that runs longer than the
  rule's longest is said, never refused. Walked: the four listed.
- **The fast** is stored in hours, 0 to 720, typed as a number of hours or days (5 days = 120 h; a rule of whole days
  is shown back as days); a harvest's rule may also, or instead, ask for purging in degree-days, 0 to 1000; the other
  kinds need hours (farm/models/handling.py:16-18, 71-111; farm/forms/handling.py:12-24). Walked: the salmon's harvest
  typed as 2 days, kept as 48 h; 31 days refused ("At most 720 hours (30 days)."); a salmon transport of 36 h.
- **Which rule applies**: the species' own row, else the row for every species, else none; none means "not checked",
  never a default. A grading takes the longer of its own rule and the transport's (farm/handling/fasting.py:85-108).
- **The hours fasted** run from the last feeding (its time, else the end of its day) to the time of the plan the handling
  is recorded from, or with no time to the start of the handling's day, on the site's clock, in **real** hours: across a clock change a fast from 00:00 two days before is 47 hours in
  spring, not 48 (farm/handling/fasting.py:12-16, 206-211; core/elapsed.py). The draft's bug 6-B1 (wall-clock hours) is
  fixed on main (core-fixes-2).
- **Degree-days**: the daily means of the full days after the feeding day up to the day before the handling, the walk
  chapter 9 and the withdrawal share (farm/handling/fasting.py:17-22).
- **When feeding must stop** for a planned harvest or transport on day D (`start_of_fast`, the one function the board,
  the plans and the earliest harvest date ask) is the earlier moment of two starts, so both are reached (the code's
  docstrings say "the later", counted back from D): the plan's time, or D's start when it has none, less the rule's real hours, and the degree-days' day
  walked back (farm/handling/fasting.py:24-36, 319-338). **The day it starts on, when it starts inside it, is fed
  until then** (the owner's decision of 2026-12-06): its ration is the share of the day before the start in real
  hours, and a feeding of that day needs its time; every later day to D is a fasting day in full, for the whole unit
  (farm/handling/fasting.py:30-34, 432-453). Feed given during a fast is credited as it would be without it
  (core-fixes-2; farm/feeding/ration.py:610-611; farm/feeding/projection.py:491-497, 506). Unit-tested, not walked (TT-02
  reads a stand-in, which never caps), and the unit test feeds 1 kg against a 6.08 kg ration, so it cannot tell a
  capped credit from an uncapped one (farm/tests/test_fast_first_day.py:196-199). Walked in chapter 8: a
  transport planned on 10.12 under the 36 h rule starts its fast at 08.12 12:00, and on 08.12 the board says "Feed
  until 12:00" with half the day's ration.
- Too short a fast never blocks: the stock operation stores an acknowledgement and logs it as critical (chapter 7;
  farm/models/handling.py:61-63).

## 6.3 What the story walks (FeedingStory.chapter_06, numbers by hand)

- **A protocol** "Test grow-out", Atlantic salmon, FCR 1.10, 5 % uneaten, offered Draft only, smooth between its bands;
  refused active without a table ("Fill in its feeding table first: a protocol without one cannot be active.").
- **Its table**, columns 8 and 12 °C, bands 50–100 g (TG-3, 4 meals, FCR 1.00, SFR 1.2 / 1.6 %) and 100–200 g (TG-3, 3
  meals, the protocol's FCR, SFR 1.0 / 1.4 %); refused first: one column ("Give at least two temperature columns: the SFR
  is read between them, never outside them."), bands that do not meet ("The bands must meet: one starts at 110 g, the
  band before it ends at 100 g."); the log's line a band, word for word; then active; Duplicate gives "Test grow-out
  (copy)", a draft with both bands.
- **A temperature profile**, 50 g → 10 °C and 150 g → 14 °C, smooth, made active once it has its points.
- **The fasting rules** above.
- **Where each applies**: the protocol and the profile to TT-01 from 21.11 (a unit's row, before the unit holds fish);
  only active tables are offered (the copy, a draft, is not); once assigned, the protocol's species, FCR and uneaten
  share are disabled on its form, and retiring it is refused ("It is assigned for today or later: end those assignments
  first.").
- **Rights**: the team lead is refused the protocol page (403).
- Walked in chapter 8, where fish are: the whole batch's row and the most specific row winning; the ration read from
  the table, smooth, between the columns, at a profile's temperature and at the species' optimum.
- **Not walked**: a batch-in-unit row, the ending of a started row (yesterday at the earliest), a unit row for another
  species read past, the table's other refusals (precision of a column, SFR range, an inactive feed, a stale save), the
  profile's step rule, degree-day purging.


## 6.4 What it logs

- **Protocols**: create, change, delete and restore with their fields (core.crud). The table is one change, "Feeding
  table", with every band in one line each, in English: "50–100 g: TG-3, 4 meals, FCR 1; 8 °C 1.2 %, 12 °C 1.6 %"
  (farm/feeding/protocols.py:28-43, 85).
- **Duplicate**: logged as created, with its fields and its table (farm/feeding/protocols.py:117-118).
- **Assignment rows**: each logged as created (protocol, unit, batch, first and last day, notes)
  (farm/feeding/assignments.py:18-24, 75-78, 119-122); an edit or an end has before and after (farm/feeding/assignments.py:145-149).
- **Profiles**: points logged as a row list ("50 g 10 °C; 150 g 14 °C") (farm/feeding/profiles.py:22-25;
  farm/resources/temperature_profile.py:53-54); Duplicate as created.
- **Handling rules**: the stored hours and degree-days, not the amount and unit typed
  (farm/resources/handling_rule.py:31-35).
- **Versions and conflicts**: every table here is an `AuditedModel`. A table saved over a newer version is refused
  (farm/feeding/protocols.py:70-73).

## 6.5 Both looks, three languages, empty states

Walked: the protocol, profile, rule and assignment pages in the classic look only; "Protocols" in the menu in three
languages (the looks test of farm/tests/test_e2e_ch06_08.py). The rest below is read, not walked.

- **New look**:
  - the protocol and assignment lists draw from `list_rows` (farm/resources/feeding_protocol.py:43-44, 282-283);
  - the protocol form's Feeding table is a panel of the record-form island, with a draft refresh on the columns
    (farm/resources/feeding_protocol.py:77-81);
  - the profile list and its Points panel likewise (farm/resources/temperature_profile.py:122-160).
  - Since newlook-store-messages, the bands grid (7 + one column per temperature) is drawn as cards under 640 px
    (RowGrid, `table[data-cards]`). The walk should open it at 390 px in both looks.
- **Classic**: the protocol list `templates/farm/feeding_protocol_list.html`, the form `templates/farm/feeding_protocol_form.html`
  (farm/resources/feeding_protocol.py:35-36), the assignment list `templates/farm/assignment_list.html`
  (farm/resources/assignment_tab.py:67).
- **Words to check in nb and tr**:
  - the table refusals (farm/forms/feeding_protocol.py:107-121, 202-209);
  - "Fixed: …";
  - the no-ration reasons (farm/feeding/ration.py:415-448);
  - the fasting sentence "Fasting before the harvest of …: from … (72 h)." (farm/handling/fasting.py:432-).
- **Empty state**: "The feeding tables the farm feeds by: per weight band and water temperature, the feed and the share
  of the body weight given a day." (farm/resources/feeding_protocol.py:41-42).

## 6.6 Tests that hold the chapter today

- farm/tests/test_protocols.py, test_growth.py, test_ration_source_said.py, test_cleaner_ration.py;
- test_fast_of_the_unit.py, test_fasting_sentence.py, test_migration_purging.py;
- test_feeding_pages_next.py (protocols, assignments);
- the profiles' tests (grep `TemperatureProfile` in farm/tests).

The end-to-end walk: farm/tests/test_e2e_ch06_08.py (FeedingStory.chapter_06, and chapter 8 for what needs fish).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 6-G1 | medium | **No feeding table is ever applied without a person assigning it**, and nothing tells a farm that a stocked batch has no protocol except the board's "No protocol is assigned to these fish." (a grep for the reason finds it in farm/feeding/ration.py only; the overview's feed tiles, farm/feeding/views.py:467-498, count kilos only). There is no list of "batches in stock without a protocol" and no warning at stocking. A new batch is fed at the operator's guess until someone assigns. | farm/feeding/ration.py:508-513 |
| 6-G2 | closed (core-fixes-4; red in run 48843527281) | **A unit-only row was not checked against the species of the fish in the unit** (only a row with a batch was); now it is, as above. A salmon protocol assigned to a trout tank is accepted silently; on read the trout get "no protocol" with the reason. A notice at saving (as for units the batch has not been in) would catch the slip. | farm/models/assignment.py:175-184; farm/feeding/resolve.py:37-40 |
| 6-G3 | low | **A retired protocol's or profile's started rows cannot be told apart from live ones on the list** except by reading the status column. Retiring needs every row ended first, so this is cosmetic. | farm/models/assignment.py:77-80 |
| 6-G4 | closed (core-fixes-5; red in run 48846663980) | Before core-fixes-5: **a new assignment's first day was checked against the company's correction window, an edit's against the unit's site**, so on a site whose clock is ahead of the company's a new row could start one day before that site's window. Now the new-assignment dialog checks the first day on the clock of each unit chosen, or of the units a whole batch is in now, in the form's `clean()`; the edit dialog does the same for its row's place (tests: farm/tests/test_assignment_site_day.py, a site behind the company and one ahead of it). | farm/forms/assignment.py `within_window`; farm/feeding/assignments.py `places` |
| 6-G5 | closed (core-fixes-5, with 6-G4) | Before core-fixes-5: **"Assigned for today or later" (retire) used the company's today**, so a row ending "yesterday" on a site ahead of the company blocked retiring for a few hours. Now a protocol or a profile may be retired only when no row runs today or later on its own place's clock (a row's today is its unit's site's, a whole batch's the latest of its sites'); ending a row reads its own today. | farm/models/assignment.py `TargetedAssignment.runs_today_or_later`, `todays`; farm/feeding/assignments.py `end` |
| 6-G6 | closed (audit) | The model, the menu's comment and the list now say "read where no temperature is measured, for today's ration, past days and the plans ahead". Before: **the temperature profile was said to be read for the days ahead only**: the model's docstring, the menu's comment, and the text a person sees, the Temperature profiles list's empty state ("… read by the production plans for the days ahead.", in the three languages). Yet today's ration and a past day without a measured temperature read it, and it caps growth (the owner's 2026-12-01 rule; the walk's TT-01 at 10.2 °C). A farmer told otherwise assigns one without expecting it to change today's ration. | farm/models/temperature_profile.py:7-9; farm/resources/temperature_profile.py:96-97; templates/farm/temperature_profile_list.html:23; config/navigation.py:115-116; farm/feeding/ration.py:518-526 |
| 6-G7 | low (**FIXED on this branch**) | **The band-gap refusal printed its weights unlocalised** (`.normalize():f`: "62.5" in nb and tr). Now formatted in the person's language, as the pages' band ranges write a weight (62,50 g in Turkish). Red first: CI 47744951057 (ref `ci/behaviour-ch06-08-red-g7b`, head 4f76dd3f: the Turkish assertion without the fix). Narrow (review 06-08, L1): the pages write a band weight with digit grouping (`band_range`: 1,500 g) and the refusal does not, and the same grid's screen-reader labels still write "SFR at 12.5 °C" in nb and tr (farm/forms/feeding_protocol.py:126-127, 169; farm/feeding/ration.py:452-457). | farm/forms/feeding_protocol.py:206-211; farm/feeding/ration.py:452-457; farm/tests/story_ch06_08.py |
| 6-G8 | low (**DECIDED and done on main**) | **A fasting day was a whole day.** The owner decided on 2026-12-06 that a fast starting inside a day leaves that day fed until its start, its ration pro rata; core-fixes-2 does it (`Fast.feeds_until`, `fed_share`). Walked in chapter 8. | farm/handling/fasting.py:30-34, 432-453 |
| 6-G9 | low | **Handling rules' starting values (migration 0017) are flagged "to be checked with the farm's veterinarian"**: an owner task before go-live, not code. | farm/models/handling.py:61-63 |
| 6-G10 | info | No export of a protocol's table (CSV) and no import; a farm with many tables types them by hand. | farm/resources/feeding_protocol.py |
| 6-G11 | closed (core-fixes-5; the coordinator's calls of 2026-12-12) | Before core-fixes-5: **a handling plan had no time, so the real fast was the rule plus the hours of the handling's day** (a harvest at 10:00 under 72 h followed 82 h without feed). Now a plan may have a time on its site's clock and the fast is counted to it (a time the clocks show twice or skip is read at its earlier instant); without one, to 00:00 as before. A rule may say its longest fast (`max_fasting_hours`, always above its minimum: model, form and a database check); 0064 gives the four starting rules still as 0017 wrote them their minimum and a day (harvest 96 h, transport, grading and treatment 48 h), for the farm's vet to confirm before go-live. A plan or a handling check whose fast runs longer says so, never a block. | farm/handling/fasting.py `handling_moment`, `at_of`; farm/models/handling.py `HandlingRule.max_fasting_hours`; farm/migrations/0064_plan_time_fast_maximum.py |

## Bugs (sure of)

- None open: 6-G4 (a new assignment's window read on the company's clock) was closed by core-fixes-5.

The draft's 6-B1 (a fast counted in wall-clock hours, one hour long across the spring clock change) is fixed on main by
core-fixes-2: every elapsed time is real time (core/elapsed.py; farm/handling/fasting.py:206-211, 319-338), held by
farm/tests/test_fasting_clock_change.py.
