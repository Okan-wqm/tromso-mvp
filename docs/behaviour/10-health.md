# Chapter 10: health — events, treatments, medicine withdrawal, medicated feed, sea lice

Part of the behaviour catalogue (owner, 2026-11-27). Every claim cites the file it was read from; a line number is that of
`main` 014a9424 (December 2026), so today the named function is further up or down.
The end-to-end walk of this chapter is `WaterHealthStory.chapter_10` in `farm/tests/story_ch09_10.py`, run by
`farm/tests/test_e2e_ch09_10.py` after chapters 0-9.

Where the inputs come from:
- the medicines and their withdrawal per species, the species' assumed water temperature, the vets and the feeds are
  chapter 4's;
- the fasting rules are chapter 6's; the fish and their moves are chapter 7's; the feedings are chapter 8's;
- the water temperature the degree-days add up is chapter 9's.

Out of scope here: the harvest that a withdrawal warns (chapter 11), and the regulatory reports and the disease notice
(chapter 12a). The store's side of a medicine (received, moved, counted, written off) is chapter 5's (5.6); what a treatment
takes from it is in 10.4.

## 10.1 Pages and actions

All under Operations › Health (config/navigation.py:128-132).

| Page or dialog | What it does | Right | Where |
|---|---|---|---|
| Treatments (`/operations/health/treatments/`) | Every treatment, newest first, with the batches it reached and the withdrawal it puts on each ("until about 28.12.2026 (harvest from about 29.12.2026)"); filters by site, unit, batch, method, medicine, dates, "under withdrawal today", vaccinations, voided; the courses whose unknown end has stopped holding fish (rule 8). | Treatments: Read | farm/health/views.py:98-173; farm/handling/withdrawal.py:53-64 |
| Record treatment | The units (those with fish, of one site), method, medicine, reason, first and last day, dose and amount with their units, bath time, prescription, vet, the health event it answers, notes; the fast before it and its box; the withdrawal guard's question and its box. From a unit's drawer, that unit ticked. | Treatments: Create | farm/health/views.py:176-202; farm/forms/health.py:228-314 |
| Change last day | The course ended on another day: the withdrawal counts from the new last day. A course planned ahead is asked about from its last day on, here, on Treatments and on Production › Overview. | Treatments: Edit | farm/health/views.py:205-223; farm/health/services.py:305-338 |
| Void treatment | With a reason; its withdrawal goes with it, through the guard. | Treatments: Delete | farm/health/views.py:226-245; farm/health/services.py:341-356 |
| Lift the floor of a withdrawal (`/operations/health/treatments/floors/<pk>/lift/`) | A floor keeps a withdrawal at the end it was shown to when the days counted would give an earlier one. Lifted with a reason, through the guard; the floor stays with its treatment, lifted, with who and why. Offered on Treatments while it holds; Show "Held by a floor" finds them. | Treatments: Edit | farm/health/views.py `lift_floor`; farm/health/services.py `lift_floor` |
| Health events (`/operations/health/events/`) | Observations, vet or fish-health visits, lab results, rises in mortality: a site, some of its units or the whole site, the signs, the diagnosis and its confirmation, the examination, the closing. Edited on their form; voided with a reason. A listed disease suspected or confirmed and not yet notified raises "Notify Mattilsynet". | Health events: all four | farm/resources/health_event.py:16-45; farm/forms/health.py:156-214; farm/health/lists.py:1-8 |
| Warnings gone past (`/operations/health/warnings/`) | Every warning of a fast too short or of a medicine withdrawal a person went on past, newest first, with the values they were shown, who and when; filters, 50 a page, a file. | Treatments: Read | farm/handling/gone_past.py |
| Complete the paperwork (`/operations/health/treatments/<pk>/paperwork/`) | Fills in what a treatment marked "Paperwork missing" lacks. | Treatments: Edit | farm/health/services.py `complete_paperwork` |
| Sea-lice counts (`/operations/health/lice/`) | The weekly averages per stage of each site at sea against the statutory limit (the latest 12 weeks of counts of each), then every count; Record count; Void. | Sea-lice counts: Read, Create, Delete | farm/health/views.py:296-364; config/access.py:70-71 |
| A unit's drawer, Health section | Its open health events, its treatments of the last days and its latest sea-lice count, each shown to whoever may read those records (Treatments, Health events, Sea-lice counts: Read), with the dialogs they may use. | each part its own right | farm/health/views.py:389-415 |
| A unit's drawer, Harvest and handling section | The withdrawal line of its fish, shown to everyone who sees the units: it is food safety. What holds them (the medicine, the method, the course's days, a medicated feed) is said only to whoever may read the course: of fish held by a course in confidential work not shared with the person (fish moved out of a trial's cell), the batch and its end are said and, in place of the course, "What holds them is in confidential work that is not shared with you."; the same on every page, dialog and question that says a withdrawal (12c-G2, core-fixes-6). | Production units: Read | farm/health/views.py:1-8, 391-392; farm/health/withdrawal.py `withheld`, `describe` |

## 10.2 Rules and computed numbers

### A treatment
- **The one write path** for treatments, sea-lice counts and an event's void, each in one transaction with the stock's
  own rules where they are the same: the units locked as a stock operation locks them (a treatment and a harvest take
  turns), the farm's dates, the form's key, the one void of every daily record (farm/health/services.py:1-9).
- **Units**: at least one, each once, all on one site, none deleted, each holding fish on the first day
  (farm/health/services.py:236-247, 258-260).
- **Days**: the first day at most 28 days ahead (a planned course, below), and however long ago: past the correction window the dialog asks, the log entry is
  critical and the list marks it "Recorded late" (farm/health/late.py; its own void and last day count the window from the day it was
  recorded); the last day not before the first and at most 28 days ahead
  (farm/health/services.py:93-99; farm/models/health.py:35).
- **Method and medicine**: a bath, medicated feed, an injection or a dip names its medicine and is given the way the
  medicine is ("Test Salmosan is given as bath."); a treatment without a medicine names none; the medicine is active; a
  vaccine is a vaccination and a vaccination a vaccine; "other" (method or reason) says what it was in the notes; only
  a bath, a dip or a freshwater bath has a bath time (farm/health/services.py:102-121, 251-255; farm/models/health.py:275-298).
- **The health event** it answers is of the same site and not dated after it (farm/health/services.py:124-131).
- **The fast before it** (the shared handling check, kind treatment; 24 hours for every species, chapter 6): every
  unit on the first day, except medicated feed, which is the feeding itself. Too short a fast is a warning; the person
  goes on by ticking the box, which carries the warnings' fingerprint, so warnings that changed are asked again; going
  on is stored on the treatment and makes its log entry critical. Never a block (farm/health/services.py:19-23,
  195-205, 261-262, 275-282; farm/handling/check.py:592-610).
- **Fish moved in the middle of a course** (farm/health/courses.py; farm/models/health.py `TreatmentMove`): the move asks whether it goes
  on in the new unit and who goes on with it. Goes on: the course was given there from the day of the move (the withdrawal, the
  medicated feed it covers). Stops: its withdrawal is that of another length than the product text's. The new unit's health part
  says the course, its end and who goes on with it, or that nobody has said.
- **A course may be planned** up to 28 days ahead (its first day too): it holds nothing and binds nobody until it begins, goes with the
  fish at a move (asked), and counts as given from its first day; "Given as planned?" asks on its last day.
- **Copy of the prescription**: a PDF or a photo kept with the treatment for good, opened from its row; never changed or deleted.
- **"Sedated with"** on the sea-lice count and the weighing makes the treatment the sedative is, with its withdrawal on the whole unit;
  it asks about harvests already inside it, not for a fast, and its paperwork stays marked on Treatments.
- **The same substance again** to some of the same fish within the platform's days (90) is asked about, with how the last one worked
  (farm/health/repeated.py).
- **Its effect** (farm/health/effect.py; farm/models/treatment_effect.py): an open item from 14 days (the platform's) after its last day
  until somebody with Treatments: Edit has said it, beside the counts and the dead before and after. Written once, the latest counts.
- **A sea-lice medicine given for another reason** is a warning too: the weekly sea-lice report will not list it
  (farm/health/services.py:177-192).
- **A prescription-only medicine** asks who prescribed it and the prescription's number, and every medicine the amount used
  once its course is over (LAW-6, 4-G2; farm/health/read.py `missing_details`): warnings of the same kind as the next.
- **Where the medicine came from** (slice 2 of plan/medicine-stock/SPEC.md; farm/models/health.py `MedicineSource`,
  `source_errors`; farm/health/services.py `paperwork`, `complete_paperwork`): asked with no default, the farm's store,
  brought for this treatment (supplier of medicines, lots, document) or medicated feed (in feed only). A source not
  said, or a brought medicine with no supplier, is a warning gone past with the box: the treatment is saved, holds its
  fish, is logged critical and is marked "Paperwork missing" until Complete the paperwork (Treatments: Edit) fills
  what is missing, empty fields only, the source only from blank, never a recorded value changed. A store treatment
  has no typed amount; the outside details belong to a brought medicine only; four database checks hold the same.
- **A store treatment's amount** is what its live takings took (farm/health/read.py `amount_used`; the lice report
  reads it and says when nothing was taken yet). It is not voided, nor its last day moved before a taking, while a
  live taking exists (farm/health/services.py `_takings_hold`, read as the system under the treatment's lock); with no
  store registered neither is done. Take from the store is offered (the list's action, the save going on to it) only to
  whoever may take (Storage: Create and Treatments: Read; the store's one rule, asked through the store hook).

### The medicine withdrawal (worked out on read, nothing stored)
- **Per species**: the medicine's row for the batch's species, else its row for every species, else none, and then the
  end is unknown and said so ("no withdrawal is recorded for …"), never silently none. Days, degree-days or both, and
  the farm's safety margin on top, rounded up (farm/health/withdrawal.py:8-14).
- **The prescription's own withdrawal counts when it is longer**, for degree-days and days each; a shorter one never
  shortens it. A dose above the product text's or a course of another length counts the product's 1.5 times (none: 25
  degree-days; regulation (EU) 2019/6 art. 115 no. 1), and what cannot be compared is said (farm/health/withdrawal.py
  `Rule`; farm/health/product_text.py).
- **It holds the fish that were exposed, not their batch**: the fish of the batch in a treated unit on a course day;
  every move out of a held lot holds the lot the fish go into; a unit is held as a whole (fish that share it are held,
  and stay held after either moves on); fish that left before the first day are not held
  (farm/health/withdrawal.py:15-30).
- **Medicine given before the fish came** (HLT-2; farm/health/arrival.py): asked when a batch is stocked or taken over. It
  holds the whole batch from its first day here. Days count from its real last day; degree-days only from the day after the
  arrival, as the water before is not known here; "Not known" is an unknown end. A batch never asked holds nobody, and the
  harvest's check says "not asked" in the place of "No medicine withdrawal in force.".
- **Days**: the first day the fish may be harvested is the last day + the days + 1 (farm/health/withdrawal.py:41-42).
- **Degree-days**: the batch's daily mean temperature from the day after the last day until the sum reaches the
  degree-days; the next day is the first free day. The batch's day is the lowest of every unit it is in, a unit never
  treated included (the safe side), and since 27.12.2026 (WAT-3) a unit nothing was measured in that day too: it counts at
  the assumed temperature under its cap, or at 0 °C. Days not reached yet (today included, until something is measured of
  it) are projected at the mean of what the batch's last 7
  **measured** days within 30 days counted (a day measured in none of its units is not one), shown as "about" (farm/health/withdrawal.py:37-40, 43-50, 58-61; chapter 9's
  degree-days). While the count runs, Production › Overview names the units with no temperature of today to who may record a
  sample (config/attention.py `_temperatures`).
- **An end never moves earlier without a question** (farm/health/withdrawal.py:51-55).
- **Days and degree-days both**: the later end wins; several treatments: the latest end shows
  (farm/health/withdrawal.py:56-57).
- **Medicated feed** that fed fish on a day no live in-feed treatment of the unit covers holds them with an unknown
  end, until such a treatment is recorded or the feeding voided; such an end holds for 180 days and never less than 500
  degree-days (the platform settings; LAW-4)
  and is then listed as an unresolved old course. Never for degree-days (farm/health/withdrawal.py:62-76).
- **The words**: "harvest from 29.12.2026", "harvest from about …" when projected, "end unknown"; the Treatments list
  says both days, "until 28.12.2026 (harvest from 29.12.2026)" (farm/handling/withdrawal.py:26-37, 53-64).

### The withdrawal guard
- **Every write that can create, grow, shorten or end a withdrawal** goes through one function: a treatment, its last
  day and its void, a medicated feeding and its void, a medicine's withdrawal rows, a water sample and its void, a stock
  operation and its void, a feed's type, a species' assumed temperature, a sampling point (farm/health/withdrawal.py:
  1475-1481).
- It works the withdrawals out before and after the write, in a savepoint, and asks when the write brings a recorded
  harvest inside a withdrawal, or makes the withdrawal of fish held today end earlier, and for a stock operation when it
  combines held fish with fish that are not. Of a harvest it says that medicated fish may have gone to food, or, recorded as
  not for food, that it is; an outsider to a hidden harvest is told that those who may read it can see which. The box carries what was shown; going on is stored and logged as critical
  (farm/health/withdrawal.py:1482-1497).
- **What it brought inside stays as a case** (farm/health/cases.py): every harvest for food or live delivery a person went on past
  opens one, and the daily check opens one for what came inside without a question (`check_withdrawal --open-cases`). It stands on the
  harvest's row (Stock records, Harvested, the unit's drawer), the batch, both overviews and the Control centre, critical, with **What
  was done** (Treatments: Edit): who was told and when (the slaughterhouse or the receiver, the vet, Mattilsynet), or why not, and what
  became of the fish. It closes when all of it is written; what was written stays, and the row and the file say it for good. A second
  withdrawal found later opens it again; a course voided afterwards closes it and is said so. Fish destroyed, and a live delivery
  ticked as inside when it was recorded, make none.
- **A second person**: where the platform owner asks for a second approval of a withdrawal warning, the approval flow
  does not exist yet, so going on is refused (fails closed) (farm/handling/check.py:613-645).

### Health events
- A site chosen once (it renders the form again with its units), some of its units or none (the whole site); the date
  by the farm's rule when it is entered or changed (farm/forms/health.py:165-214).
- A listed disease is notified to Mattilsynet at once, on suspicion (dyrehelseforskriften § 7); sea lice are the
  exception, reported weekly (farm/health/diseases.py:1-15). That Mattilsynet was told is the filing of a notice, not a
  field of the event (farm/health/notices.py:1-13), and it was told of the diagnosis the notice names: another listed disease
  on the same event is owed again, as a correction of that notice (HLT-1; reports/tests/test_told_diagnosis.py).
- While a listed disease (the EU list or category F, sea lice left out) is suspected or confirmed at a site and its event is
  open, fish are not taken out of the site or into it, nor slaughtered, without Mattilsynet's permission (dyrehelseforskriften
  § 9 and § 12). The dialogs that move fish say it when they open; the save asks for a tick and the permission, stores both and
  logs them as critical. It never refuses (LAW-3; farm/health/read.py `stopping_movements`, farm/tests/test_listed_disease.py).
- Two people on one event: the save from the form opened before is refused (the shared edit page's version check)
  (core/crud.py:1079-1094, 1104-1117).
- **An event of a unit on a day its writer may not read is refused**, first, before anything else is said: "A unit of
  this record is in confidential work whose fish data is not shared with you: …" (core-fixes-6a-2 B3: written through the
  tab past every guard, an event dated inside a past trial cell's days vanished for its writer into the trial's
  records). The tab hands its form who writes it (farm/forms/health.py `HealthEventForm.clean`, farm.stock.services
  `refuse_withheld` with the event's day; experiments/tests/test_crud_writes_sealed.py).
- **A void** is refused while a record names the event, also one the person may not read (read as the system): they
  are told how many they may read, or "It reaches records you may not see: …" when they may read none (the delete
  plan's rule; farm/health/services.py `void_event`).

### Sea-lice counts
- The unit holds production fish that day (the lice are counted on the salmon, not on the cleaner fish beside them);
  one live count per unit and day: a correction is a void and a new count (farm/health/services.py:360-383;
  farm/health/read.py:45-49).
- **The site's week**: each unit counted in the ISO week, its latest live count; per stage the unit's average is its
  lice ÷ its fish examined, the site's average the mean of the units' averages, every unit weighing the same
  (farm/health/read.py `lice_weeks`). Beside it, how many of the units that held production fish that week were counted
  (`count_stocked`; before HLT-5 the units with fish today). A figure is written with a third decimal where it says
  something: 0.496 beside the limit 0.50.
- **A site not at sea** (10-G5) has no weekly average: the page names it and lists its counts. A count, or a treatment
  for sea lice, on such a site is recorded and says that sea lice live in sea water: the wrong unit, or a site of the
  wrong type, is seen (farm/health/lice.py `at_sea`; farm/health/services.py `not_at_sea`).
- **The limit** (lakselusforskriften § 8): below 0.5 adult females per fish, below 0.2 in the spring weeks of the
  site's area; the minimum fish examined and how often (farm/health/lice.py:1-15; farm/health/read.py:93-118).

## 10.3 What the story walks (WaterHealthStory.chapter_10, numbers by hand)

The state chapters 0-9 leave: B-2026-001's salmon in TT-01 (480), TT-02 (300) and TT-03 (200); the salmon's lice
medicine Test Salmosan, a bath, prescription only, 150 degree-days + 12.5 % = 169 for salmon, 7 days for every other
species; the salmon's assumed water temperature 4 °C; on 09.12 TT-01 at 11.0 °C, TT-02 at 10.5, TT-03 at 10.8.

- **A health event** (Friday 11.12): lice seen on TT-01's fish, an observation with reduced appetite; dated tomorrow,
  refused ("The date cannot be in the future."); today, taken. The deputy adds a recommendation; the owner's save from
  the form opened before is refused ("Someone else changed this health event while you were editing it. …"), nothing
  overwritten.
- **TT-01 fed** its next meal from the board at 08:00: its ration at the profile's 10.2 °C, 0.3763452 ÷ 4 = 0.0940863,
  **0.094 kg**.
- **A bath with Test Salmosan** in TT-01 today, answering the event: refused as medicated feed ("Test Salmosan is given
  as bath."); then asked about the fast ("Fed on the day of the handling itself …"); taken once the box carries what
  was shown, with no prescriber, no prescription number and no vet, which the same box asks about (4-G2); its log entry
  critical, with the warnings acknowledged.
- **Its withdrawal**: it holds B-2026-001 in TT-01 only (the fish in TT-02 and TT-03 left before the course). 169
  degree-days from 12.12, every day ahead projected at the batch's one measured day, 09.12, at its coldest unit, TT-02's
  10.5 °C: 16 days give 168.0, the 17th 178.5, reached on 28.12, so **until about 28.12.2026 (harvest from about
  29.12.2026)**.
- **Medicated feed** (8-G3), Saturday 12.12: an antibacterial given in feed (10 days for every species) and a medicated
  feed are added; TT-03 is fed 0.050 kg of it with no in-feed treatment: taken, with the warning "No in-feed treatment
  covers this day: …", and its fish held with an end unknown.
- **The in-feed treatment that covers it** in TT-03 today: 12.12 + 10 + 1 = **harvest from 23.12.2026**, earlier than
  "unknown", so the withdrawal guard asks first ("B-2026-001 in TT-03 is held (…): after this change its withdrawal
  would end earlier, the fish may go to food from 23.12.2026 instead of an unknown end."); taken once its box carries
  what was shown. No fast is asked.
- **The antibacterial's withdrawal shortened to 8 days** (chapter 4's promise): the course would end 12.12 + 8 + 1 =
  **21.12** instead of 23.12, so the rows are refused until the box carries what was shown; saved, the change is logged
  as critical.
- **A sea-lice count** in TT-01 (standing in: TT-01 is fresh water, 10-G5): 20 fish, 3 adult females, 5 mobile, 8 attached; a second count of the same day refused
  ("TT-01 already has a count on 12.12.2026: void it first to correct it."): **0.15** adult females, **0.25** mobile,
  **0.4** attached per fish. North is on land: no weekly average, and the page says so.
- **Rights**: the operator's role reaches neither Treatments nor the counts (403).
- **Degree-days over past days** (Tuesday 15.12, nothing measured since 09.12): 12 to 14.12 count at the salmon's
  assumed 4 °C (the cap, the coldest day measured before the gap, is 10.5): 12; the 157 left are projected at 10.5 from
  today, reached on 29.12: the bath's end slips to **harvest from about 30.12.2026**.
- **The salmon's assumed temperature set to 30 °C** (4-G7: any species may take 0 to 40, and a value above
  its optimum is said after the save): a past day still counts at
  most at the cap, 10.5: 31.5, the 137.5 left reached on 28.12, **harvest from about 29.12** instead of 30.12. Fish
  held today would go sooner, so the species' form asks first; taken once its box carries what was shown.
- **Both looks and three languages**: the Treatments list's "until about 28.12.2026 (harvest from about 29.12.2026)"
  and the meal board's six-day-old temperature, in English, Norwegian and Turkish, classic and new look; Health events
  and Sea-lice counts drawn with TT-01 on them, with their menu words.
- **Not walked**: the drawer's Health and Harvest and handling sections, a change of a last day and a void of a
  treatment (and the guard on them), a measured day after a gap, a hold that follows fish
  moved (rule 1 B, C), the unknown end of a species without a row, the 180-day give-up and the unresolved courses, a
  listed disease and its notice, a vaccination, a second person's approval, the harvest's withdrawal warning (chapter
  11), the lice limit's spring weeks and the minimum sample, a health event's void, a lice count's void.

## 10.4 Medicine stock: the store (slice 1) and the treatment's taking (slice 2)

The owner decided on 2026-12-06 that medicine stock and lots are in the MVP (5-G1). Slice 1 of plan/medicine-stock/SPEC.md
keeps medicines in the store: received with their lot number and expiry, counted in kg or L, written off, moved and
counted, never issued nor returned to the supplier (docs/behaviour/05-storage-inventory.md, 5.6). Slice 2 links the
store to the treatment: a treatment says where its medicine came from; one from the store takes it with Take from the
store (one lot from one location on a day of the course, never an expired lot), its amount used is what it took, and it
is not voided nor shortened past a live taking. The story walks it in 10.3b: chapter 10's bath of Test Salmosan is
from the store; S-2599 (expired on 10.12.2026) is refused, 0.4 kg of S-2611 is taken from TMC-1 on 11.12.2026, and the
Treatments list says "0.4 kg from the store: lot S-2611 (TMC-1, 11.12.2026)".

## 10.5 What it logs

- **A treatment**: created with its fields, labelled with its units and days; critical when the person went on past a
  fast's warning, with "Handling warnings acknowledged" and, for a sea-lice medicine given for another reason,
  "Warnings acknowledged" (farm/health/services.py:275-282, 288-296).
- **Paperwork missing** when the treatment was saved: critical, with "Paperwork warnings acknowledged".
- **Complete the paperwork**: the old and the new values of the details filled in (normal).
- **A last day changed**: the old and the new day (farm/health/services.py:327-335).
- **A void**: "Voided" with its reason (farm/health/services.py:352-353).
- **The withdrawal guard's acknowledgement**: one per warning, and a critical entry on the record
  (farm/health/withdrawal.py `acknowledge`). A harvest or a live delivery that came inside a withdrawal without anybody's
  write (a probe's day closed late) is found by the server's daily check and answered for afterwards by a command, with a
  reason: the same acknowledgement, and the critical entry on the harvest itself (services.py `acknowledge_inside`).
- **What those entries say** (core-fixes-6a-2 B1, 12c-G2's stored half): the warnings gone past ("Handling warnings
  acknowledged", "Withdrawal warnings acknowledged") are stored with the records they name (the course or medicated
  feeding, a fast's feeding, the units, batches and harvests named) and said when read: their writer's words to a reader
  who may read every one of those records, else the words anybody may read (a course of confidential work withheld, a
  hidden unit "a restricted unit"), on the activity log and every History tab (core.audit.sealed / said). Entries from
  before are sealed by farm 0066 ("These warnings name confidential work that is not shared with you."). The
  acknowledgement rows keep the words anybody may read; the database viewer masks them.

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 10-G1 | closed (the medicine store, 10.4) | **There was no medicine stock** (5-G1). Now a treatment whose medicine comes from the store takes it there, from a lot that has not expired, and what it used and its lot are on record. A medicine brought for the treatment is not taken from the store: its lots are typed. | inventory/forms.py; farm/health/store.py |
| 10-G2 | low-medium (chapter 4's 4-G2, walked); closed by the health fixes of 28.12.2026: asked, marked, never refused | **A prescription-only medicine is recorded without a prescription**: the walk's bath with Test Salmosan (prescription only) is taken with no "Prescribed by" and no prescription number, though the form's help says the number is for such a medicine. | farm/forms/health.py:254; farm/health/services.py:228-285 |
| 10-G3 | **medium** (chapter 8's 8-G3, walked; beside 4-G6, review 09-10, M2) | **A medicated feeding with no in-feed treatment only warns after it is saved, and its hold lapses silently.** The fish are held with an end unknown, which warns at a harvest and holds them for 180 days (the platform setting); from the next day (since LAW-4 not before 500 degree-days) they are not held, with no warning, and the course is listed as unresolved: the same lapse as 4-G6's rule 8. At 3-4 °C, 180 days are 540-720 degree-days, and whether that covers the medicine is unknown, since **a medicated feed names no medicine**: any live in-feed treatment of the unit covering the day gives the hold its end, whatever its medicine (the guard asks once, as the walk's 10.6 shows; nothing compares the treatment's medicine with the feed). Owner questions: ask for the treatment in the feeding's own dialog; a medicated feed names its medicine, and only a treatment with that medicine covers it; one decision with 4-G6 on the lapse. | farm/feeding/views.py:401-404; farm/health/withdrawal.py:62-76, 717-720; farm/models/feed.py |
| 10-G4 | info (a vet's question, named in the code) | **The degree-days of a withdrawal are the exposed batch's, at its coldest unit, a unit never treated included.** The walk's bath in TT-01 counts at TT-02's 10.5 °C. The safe side, kept until a vet says whether they follow the held fish alone. | farm/health/withdrawal.py:37-40 |
| 10-G5 | low-medium (review 09-10, M3; acted out by the walk); closed by the health fixes of 28.12.2026: asked and said, never refused (10.2, Sea-lice counts) | **A sea-lice count and a sea-lice bath are taken on salmon in fresh water, and the statutory lice week is worked out for a land site.** The count checks the unit, the date, the production fish and one count a day; the treatment checks method, medicine and reason; neither reads the unit's water type or the site's type, and the site's week works out the § 8 averages and limit for any site. The walk records lice, an azamethiphos bath and a count on TT-01, a freshwater RAS tank on the land site North: *Lepeophtheirus salmonis* is a marine parasite, and fresh water is itself a delousing method. These steps stand in until a later chapter puts salmon in a sea cage (chapter 11 keeps them on land). Refuse, or ask, a lice count and a sea-lice treatment in fresh water (brackish: the vet's call), and work the statutory week out for sea sites only. Chapter 12a: the due list owes no sea-lice report for a land site, so North's week reaches no report there; a report started by hand for it is not refused (12a-G7, read, not walked). | farm/health/services.py:102-121, 195-205, 360-383; farm/health/read.py:67-118 |

## Bugs (sure of)

None in the product's behaviour.
