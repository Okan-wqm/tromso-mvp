# Chapter 7: batches and stock — stocking, weighing, mortality, cull, transfer, grading and splitting, the book

Part of the behaviour catalogue (owner, 2026-11-27). Every claim cites the file it was read from; a line number is that of
`main` 16656f18 (2026-12-07), so today the named function is further up or down. What the walk does is checked by it; the rest
is a reading of the code.
The end-to-end walk of this chapter is `FeedingStory.chapter_07` in `farm/tests/story_ch06_08.py`, run by
`farm/tests/test_e2e_ch06_08.py` after chapters 0-6.

Out of scope here:
- harvest, delivery and escape are only touched where the book needs them (chapter 11 holds the harvest);
- the feeding a batch gets is chapter 8;
- the handling check's withdrawal half is the harvest's, chapter 11 (the withdrawal itself is chapter 10).

## 7.1 Pages and actions

| Page (address) | Actions | Right | Code |
|---|---|---|---|
| Production units (`/operations/units/`) | List of units, with filters for site, kind, status and fish/empty, and each unit's fish, biomass, average, density, capacity, survival and days stocked. A unit's **drawer** shows its batches, the latest operations with Void, its feeding and ration, and Record buttons. Buttons on the page: New batch, then per unit Record mortality, Sampling weigh-in, Transfer / split, Grading, Record cull, Harvest, Deliver fish, Record escape, Count correction. | Production units: Read = view, Create = record, Delete = void (config/access.py:39-41) | farm/stock/views.py:130-190, 211-296, 429-439; farm/urls.py:21-26 |
| New batch (`/operations/units/new-batch/`) | Stock a new batch into one or several units (a row each). | Production units: Create | farm/stock/views.py:317-350; farm/stock/services.py:956-988 |
| Stock records (`/operations/units/records/`) | Every stock operation, newest first, with filters for site, unit, batch, supplier, strain, kind, days and voided, Void, Enter again and a file (CSV or for Excel). | Production units: Read; Void: Delete | farm/stock/records.py |
| An operation's dialog (`/operations/units/<unit>/<kind>/`) | Record one of the nine kinds above, with a draft refresh for the weighing estimate. | Production units: Create | farm/stock/views.py:493-554 |
| Mortality round (`/operations/units/round/`) | The day's dead of a site, a production department or a system: a row for each batch in a unit with fish, recorded together. | Production units: Create | farm/stock/mortality_round.py; farm/stock/services.py `record_mortality_round` |
| Batch details (`/operations/units/batch/<pk>/`) | Give a batch its year class and provenance, and answer what medicine its fish were given before they came. | Production units: Create | farm/stock/views.py:594-614; farm/stock/services.py:1012-1041 |
| Void (`/operations/units/void/<pk>/`) | Void an operation, with a reason. | Production units: Delete | farm/stock/views.py:617-640; farm/stock/services.py:1243-1288 |
| Opening balances (`/administration/opening-balances/`) | List; new: fish the farm had before it started using the platform. | Read: Opening balances (config/access.py:180-182). New: the platform owner only (Platform settings: Edit) | farm/stock/opening.py; farm/stock/services.py:988-1009; config/navigation.py:64 |

The farm overview's stock tiles read the same book (farm/stock/views.py:643-675). Nothing is edited: a correction is a
void and a new entry (farm/models/stock.py:9-10).

## 7.2 Rules

### One write path
Every operation goes through `_commit` (farm/stock/services.py:1-49, 244), in one transaction:
1. It locks batches, then units, in key order, so writers never deadlock. A harvest locks every batch in its unit.
2. It refuses a form sent twice (its token).
3. It checks what needs no folding (`_check_static`, farm/stock/services.py:450-495), then writes.
4. It folds every batch it touches and every batch ever in its units, over the **whole timeline**: no share ever below
   0 fish, a weighing only where fish are, one species per unit, and every later feeding, treatment and sea-lice count
   still finding fish (farm/stock/services.py:523-575).
5. It asks its questions: the capacity (a sea unit's number of fish with it), the size mix, and those below.
6. It moves the unit statuses and writes the log.

The right is asked by each writer itself (farm/stock/services.py:984-986; e.g. farm/stock/services.py:958). Every stock write and void also refuses a person who may not read the fish data of a unit it touches (a tank
in confidential work: "A unit of this record is in confidential work whose fish data is not shared with you: …";
sealing-hotfix; chapter 12c) (farm/stock/services.py `refuse_withheld`). The guard asks the write's own day first
(core-fixes-6 A1: `dated=`, core.sealing.hidden_places): a write dated inside a past cell the person may not read is
refused there, before its book is read, so neither its refusals ("Only N fish", "N fish stay", "No fish of …") nor its
questions tell anything of that day; a message about another record inside a cell is said without its unit, day or
figures.

### Dates
- **Today is the site's own day**, never the server's or the browser's (farm/stock/dates.py:1-7, 20-22).
- A record is dated **not in the future** and **at most the correction window back**: 31 days by default, the platform
  owner's setting (45 in the story, chapter 1) (farm/stock/dates.py:92-103).
- A stocking older than the window is told the way out: an opening balance (farm/stock/dates.py:85-89; farm/stock/services.py:456-457).
- No operation on a batch is dated before its stocking day (farm/stock/services.py:459-464).

### Stocking (a new batch)
- One or several units, each once, with fish and an average weight. The average is quantised to 0.0001 g
  (farm/stock/services.py:102, 952-953, 969-974).
- The batch code is generated, `B-<year of stocking>-<three digits>` (walked: B-2026-001), and never reused, even after a void (farm/stock/services.py:274;
  farm/models/stock.py:235-247).
- The batch has no count of its own: its input lines are the count. Its status is derived: in stock while its lines add
  up to more than 0 (farm/models/stock.py:239-244).
- **A unit takes fish only when it is active, preparing or fallow and on a live site** (farm/models/stock.py:155-215;
  farm/stock/services.py:469-488). A Closed site takes no fish from a stocking or from another site, but its own fish may
  move and be graded between its units while it winds down; since core-fixes-3 a site is closed from its "Closed from"
  day, judged on the arrival's own day (2-G11, fixed on main by core-fixes-1; chapter 2:
  farm/models/stock.py:164-216; farm/stock/services.py:465-482). Not walked.
- **The species must be active or experimental** (farm/stock/services.py:104, 488-492).
- **A cleaner fish needs its provenance**: farmed or wild-caught. The origin says it for the own hatchery and the wild
  catch (farm/stock/services.py:493-495, 977-978).
- **One species per unit**. On a sea site, cleaner fish may join the production species (D-1) (farm/stock/services.py:534-540;
  farm/stock/read.py:106-112).
- **Medicine before they came, withdrawal not over?** (HLT-2) is asked with no default, here and on an opening balance:
  No, Yes (the medicine, its last day, the prescription number when known) or Not known. It never refuses the fish; Yes
  and Not known hold them (chapter 10; farm/health/arrival.py). It is answered or changed later in Batch details; a
  wrong medicine is voided under Health › Treatments, which opens the question again.

### Opening balance
The platform owner only (`core.change_platformsettings`, farm/stock/services.py:988).
- The operation is dated inside the window (the takeover day).
- The batch's stocking date is the real one, possibly earlier.
- The year class and the source document are required.
- The stocking date must be on or before the takeover day (farm/stock/services.py:991-1009).
- Its average counts as measured on the takeover day (farm/stock/fold.py:18-19, 193-194).
- It is logged as critical (farm/stock/services.py:911-915).

### Mortality and cull
- At least 1 fish (the forms, farm/forms/stock.py:275, 297).
- The fish leave **at the share's own average**, so the average does not move (farm/stock/fold.py:10, 122-123).
- A mortality may carry the **weighed weight of the dead fish**, kept beside the book and never in it
  (farm/stock/services.py:1049-1056; farm/stock/fold.py:55-57).
- The cause or reason "other" needs notes (farm/stock/services.py:1044-1046).
- A cull's reasons depend on the fish: Mattilsynet's six for a cleaner fish, the others for production fish (farm/stock/services.py `cull_reasons`). None is chosen beforehand.
- Both lists name every case the authority asks for from 1 January 2027 (LAW-1, farm 0068): among them infectious disease, smoltification, egg or fry mortality, failed adaptation, injury, poisoning, deficiency disease and tumour for the dead; healthy fish culled to stop an infection spreading, samples, and fish harmed by the environment, by handling or by a treatment for the culled.
- The mortality round records many at once, each as its own dialog does: all or none, every refusal and question on its own row, a
  row without a number or with 0 skipped (nothing records that none were found dead). What is recorded of the day already stands in
  the row, and what came after the page was opened is asked about (farm/stock/unusual.py `_not_as_shown`).
- Either may name a health event: live, of the unit's site, covering the unit, and not dated after it (farm/stock/services.py:498-508).

### Weighing
- The average is given directly, **or** as fish weighed plus their weight together (avg = kg × 1000 / fish, quantised
  to 0.0001 g). Not both, and never neither (farm/stock/services.py:1077-1093; farm/forms/stock.py:330-373).
- From that day the share's biomass is **count × the measured average** (farm/stock/fold.py:14, 185-189).
- A weighing where the batch has no fish is refused (farm/stock/fold.py:186-187).
- The weight source (Setup › Weight sources) is asked only when the farm has more than the manual one
  (farm/forms/stock.py:347-359).

### Transfer and split
- Out of one unit into one or several (a split is a transfer into several). Each destination appears once, and the
  source is never one of them (farm/stock/services.py:1096-1120).
- **The fish leave at the source's average and arrive with exactly the grams that left**, so biomass is conserved
  (farm/stock/fold.py:15, 133-138).
- The batch stays the same (owner decision Q7).
- **In the middle of a course of medicine** the move (a grading too) asks whether the course goes on where the fish come to, and who
  goes on with it; the answer is kept and logged, critical when it stops (farm/health/courses.py; chapter 10).
- A transfer runs the **handling check**: the fast before a transport, and a withdrawal for a harvest only. A fast that
  is too short is a warning; going on stores an acknowledgement and makes the log entry critical
  (farm/stock/services.py:40-44, 892-921).

### Grading
- The outputs carry **their measured weight** (farm/stock/fold.py:16-17, 118-119).
- When fish stay in the source, their average must be given: "N fish stay in TT-01: weigh them too."
  (farm/stock/services.py:1132-1140). It is written as a weighing line of the same operation.
- Within an operation, removals come first, then weighings, then arrivals (farm/stock/fold.py:4-6, 101-110).
- The size class is on the line, and the batch stays the same (owner decision Q6).
- A grading's outputs are never held to the book: they leave with their measured weight, and the remainder's
  weighing then sets the source's biomass (so a grading is a weighing of the whole lot, not a conserving move). Only
  fish of a stated weight leaving outside a grading are refused when they would weigh as much as the share or more
  (OVER_BOOK, farm/stock/fold.py:118-127).
- The check is the grading's own fast rule and the transport rule, whichever is longer (chapter 6).

### The questions
Two are asked only of the operations that bring fish in (farm/models/stock.py:220-221; farm/stock/services.py:511-520):
- **Capacity**: production fish above the unit's max biomass need the box "over_capacity_ack". Cleaner fish are not
  counted (D-2).
- **Size mix**: lots of one species further apart than the species' `max_weight_ratio` (1–1000; empty: no check) need
  the box "size_mix_ack" (farm/stock/sizes.py:1-19; farm/models/species.py:24, 142-144;
  farm/stock/services.py:748-768).
  - Mixing exactly at the limit is allowed. Over the limit counts.
  - The weights compared are the lots' measured averages, or the feeding estimate where feed was credited since.
- **A site at sea** (farm/stock/at_sea.py; the numbers in Settings › Platform settings). More than 200,000 production fish in
  one unit (§ 47a), salmon or rainbow trout above 25 kg/m³ in an open cage (§ 25) and fish that take the site above what its
  permits allow (§ 47) are asked about on the capacity's box, with every limit gone past said at it. The first production fish
  put on the site less than two months after its last ones left (§ 40) are asked about on a box of their own, "fallow_ack".
  The site's card says until when it stands fallow, or "Not known". Nothing is refused.

A third is asked of every operation that takes fish into a site or out of one (a stocking, a harvest, a delivery, a transfer or
grading between two sites), arriving or leaving: **a listed disease** suspected or confirmed at the site (chapter 10). Its box is
"listed_disease_ack", with Mattilsynet's permission beside it.

The first two are asked of every later day too: a backdated stocking before a later one (farm/stock/services.py:19-27). A void asks exactly
what an arrival asks of the fish it brings back, at the voided operation's own moment, whenever they leave a unit over
its max biomass (or holding a mix), however it was without them (7-G10, since core-fixes-4): one function gives the fish
a change brings into units, for a new operation and for a void (farm/stock/services.py `entering`), and
farm/tests/test_entering_questions.py records and voids every operation kind against a unit over its capacity.

**Figures that look typed wrong** are asked about on every dialog that records stock (audit STK-12, farm/stock/unusual.py),
never refused, with the box "The figures are right" (`unusual_ack`, the fingerprint of the questions shown): a loss above the
farm's share of the batch's fish in the unit (platform setting, 10 %), a sample of more fish than the unit holds, a weight
too far from the estimate (platform setting, 50 %; a grading's lots together, and a light one alone), the same fish recorded already (by whom and when), a dialog opened on an
earlier day and still dated that day. What was gone past is in the log entry, critical.

### Unit statuses follow the fish
- An arrival into an empty unit that is preparing or fallow makes it **active**. A cleaning or inactive unit takes no
  arrival; only a void that brings fish back into one makes it active (farm/models/stock.py:155;
  farm/stock/services.py:483-486, 818-832).
- Losing the last fish makes active → **fallow**, and harvesting or quarantine → **cleaning**. Maintenance stays.
- A deleted unit that would hold fish again is refused: "… restore it first." (farm/stock/services.py:106, 818-842;
  farm/models/tank.py:200).

### Void
- A reason is required. The second void of an operation changes nothing and says who voided it, when and why (audit
  STK-V1). An operation older than the window is refused: "Operations older
  than 31 days cannot be voided." at the default window, 45 in the story (farm/stock/services.py:924-948).
- The timeline is checked without the operation, so a void is **refused when later records need its fish**. The
  message names them: "The feeding of … in … would have no fish: void it first." (farm/stock/services.py:551-562).
- **Voiding a stocking voids its batch** (farm/stock/services.py:1278-1282).
- The withdrawal guard is asked as for a move (farm/stock/services.py:1285-1288).

### The book
Computed on read, never stored (farm/stock/read.py:1-17; farm/stock/fold.py:1-24):
- fish N = the sum of the live lines;
- biomass B = the fold's grams / 1000;
- average = B × 1000 / N;
- **density = the estimated biomass / water volume (else volume)**: the book's biomass grown by the feed since the last
  measured weight, up to each day's ration (7-G12; farm/stock/read.py `UnitStock.held_kg`, `density`);
- **capacity = 100 × the estimated biomass / max biomass** (farm/stock/read.py `UnitStock.capacity`);
- **survival = 100 × (1 − deaths / fish in)** over the current stay (fish in: as every recount since corrected them,
  fewer or more; so are the batch's fish stocked below, audit STK-9), "Survival here"; culls are not deaths (owner decision
  Q2), and fish taken as samples are left out of both figures, so taking them moves the survival by nothing
  (farm/stock/survival.py) (farm/stock/read.py `BatchShare.survival`, `UnitStock.survival`); never shown, nor the stay's losses, to a person
  who may not read every line of the stay (a death in a trial tank's past cell: "part of this stay is in confidential
  work", `BatchShare.stay_seen`; core-fixes-4 REVIEW-1 M5, experiments/tests/test_batch_survival_sealed.py);
- **batch survival = 100 × (1 − the batch's deaths / its fish stocked)** since its stocking, in every unit (since the
  takeover for an opening balance), "Batch survival" (7-G2, core-fixes-4: farm/stock/read.py `BatchLife`): in the drawer,
  under the list's figure and on the monitoring card of a one-batch unit, and on the Batch plan; never made with lines
  hidden from the person (part of the batch in a confidential trial's tank: not shown, with why);
- losses = deaths + culls;
- days stocked = today − the start of the current stay;
- last weighing = the day the share's average was last measured (7-G3, core-fixes-4: farm/stock/fold.py `_measured`): a
  weighing; a stocking's mean weight, said "as stocked" with its day; fish graded in (the grading's day); an opening
  balance (the takeover day); fish moved by a plain transfer bring the day theirs was measured.

Cleaner fish are their own figures, never in the unit's fish, biomass, density or capacity (farm/stock/read.py:575-578).
The last fish out take whatever the book holds, so no biomass is ever left without fish (farm/stock/fold.py:13, 120-121).

## 7.3 What the story walks (FeedingStory.chapter_07, numbers by hand)

The state chapters 0-6 leave: the correction window is 45 days (chapter 1), the salmon's size limit 2 (chapter 4), two
weight sources (chapter 4), the protocol and profile on TT-01 (chapter 6), the salmon's own transport rule of 36 h.

| Day | Operation | TT-01 (water 15.080 m³, max 754.00 kg) | TT-02 (0.785 m³, max 15.70 kg) | TT-03 (3.770 m³, max 188.50 kg) |
|---|---|---|---|---|
| 23.11 | Stock B-2026-001: 1000 salmon at 50 g, own hatchery | 1000 fish, 50.000 kg, 50 g; preparing → **active** | | |
| 26.11 | Mortality 20, disease, by the operator | 980 × 50 = **49.000 kg** | | |
| 03.12 | Weighing: 50 fish weigh 3.000 kg → 3.000 × 1000 ÷ 50 = **60.0000 g** | 980 × 60 = **58.800 kg** | | |
| 04.12 | Transfer 300 to TT-02 (asked: 18 kg above its 15.70; ticked) | 680 × 60 = **40.800 kg** | 300 fish, **18.000 kg**, 60 g (its status not asserted) | |
| 05.12 | Cull 10 in TT-02, small size | | 290 × 60 = **17.400 kg** | |
| 07.12 | Grading of TT-01: 200 to TT-03 at 75 g; the 480 that stay weighed at 55 g | 480 × 55 = **26.400 kg** | | 200 fish, **15.000 kg**, 75 g; active |

- **Checks after 07.12**: the batch has 480 + 290 + 200 = 970 = 1000 − 20 − 10 fish and 26.4 + 17.4 + 15.0 = 58.8 kg;
  TT-01's density 26.400 ÷ 15.080 = 1.7507 kg/m³, capacity 100 × 26.400 ÷ 754 = 3.50 %, survival over its stay
  100 × (1 − 20 ÷ 1000) = 98 %; TT-02's survival over its stay 100 % (a cull is no death), losses 10; the batch's
  survival since its stocking 98 % in both, TT-02's drawer saying "Survival here" 100.0 % and "Batch survival" 98.0 %, and
  its fish "weighed 03.12.2026" (moved there after TT-01's weighing).
- **Refused**: a discontinued species (the tilapia, set so on its page: the new batch's species list offers active and
  experimental ones; the promise of chapter 4); a stocking dated 60 days back ("Operations can be dated at most 45 days
  back.", with the opening balance's way out); a grading without the remainder's weight ("480 fish stay in TT-01: weigh
  them too."); 1000 dead in TT-02 ("Only 290 fish of B-2026-001 are in TT-02 on 07.12.2026."); a weighing of TT-03 dated
  before its fish came ("No fish of B-2026-001 are in TT-03 on 05.12.2026 to weigh."); a new batch of 120 g into TT-01
  beside its 55 g fish asked first (120 ÷ 55 = 2.18 above the limit 2), nothing written.
- **The questions**: the transfer into TT-02 asked about its capacity ("TT-02 would hold 18 kg on 04.12.2026 ..."),
  recorded once ticked, the box kept on the operation.
- **Voids**: the transfer refused while the cull needs its fish ("The cull of 05.12.2026 in TT-02 would be left without
  its fish: only 0 fish of B-2026-001 would be there that day. Void that operation first, or correct this one."); the
  cull's void asked first (422, "TT-02 would hold 18 kg on 05.12.2026 …"): the 10 fish it brings back leave TT-02 at 18 kg
  above its 15.70, however over it was without them (17.4 kg; 7-G10, core-fixes-4); voided once the box is ticked, the
  answer in the void's log; TT-02 holds 300 fish, 18.000 kg.
- **Rights**: an operator role (Production units and Feeding records: Read and Create) given to the reader records the
  mortality and is refused its void (403).
- **Two clocks**: at 16:30 UTC on 07.12 (08.12 in Tokyo) lumpfish, farmed, are stocked into the sea cage TC-01 dated
  08.12; the same date is refused on North's TT-03 ("The date cannot be in the future.").
- **The weighing dialog asks the weight source** (two exist).
- **Not walked**: an opening balance, batch details (year class), a harvest, a delivery, an escape, a status other than
  active and fallow, a unit going fallow, a void of a stocking.


## 7.4 What it logs

- **Every operation**, in English: kind, date, notes, the two acknowledgements when ticked, the health event, and its
  lines. One line looks like "TT-01 · B-2026-001: -20 fish, Disease"; a weighing like "weighed, average 60 g (50 fish,
  3 kg)" (farm/stock/services.py:845-864, 892-921).
- Its label names the units, the batches and the date, so a search for a code finds it (farm/stock/services.py:867-889).
- **Critical entries**: handling warnings gone past, and every opening balance (farm/stock/services.py:915-921).
- **Voids**: "Voided" with the reason and the questions answered (farm/stock/services.py:946-948).
- **Unit statuses moved by stock**: logged as an update of the unit (farm/stock/services.py:836-842).
- **Batch details**: logged as an update of the batch (farm/stock/services.py:1031-1040).
- **A stocking's void**: also deletes its batch, logged (farm/stock/services.py:1278-1282).

## 7.5 Both looks, three languages, empty states

Walked: the stock dialogs in the classic look only; their new look and languages are held by
farm/tests/test_stock_dialogs_next.py. The menu's "Production units" in three languages: the looks test of
farm/tests/test_e2e_ch06_08.py.

- **New look**:
  - Production units draws on the shared list page with the drawer drawn by the server
    (farm/stock/views.py:186-189; farm/stock/units_next.py);
  - every stock dialog is the record-form island (core/dialogs.py; farm/dialogs.py), including the transfer and the
    grading rows. Since newlook-store-messages those rows show their caption ("To units", "Size classes"); they are
    2 and 4 columns, so not cards;
  - the walk should record each kind through `?ui=next` too, and check the 422 path with its reasons on the fields.
- **Words to check in nb and tr**:
  - the capacity and size questions (farm/stock/services.py:748-768);
  - the window refusal with its way out (farm/stock/dates.py:77-89);
  - "N fish stay in … weigh them too";
  - the void-blocked sentences.
- Numbers are localised by `number`/`times` (farm/stock/services.py:76).

## 7.6 Tests that hold the chapter today

- farm/tests/test_stock.py, test_stock_dialogs_next.py, test_batch_details.py, test_opening_balance.py;
- test_escape_delivery.py, test_cleaner_size_limit.py, test_stock_overview.py, test_production_units_next.py;
- check_stock (the integrity command).

The end-to-end walk: farm/tests/test_e2e_ch06_08.py (FeedingStory.chapter_07).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 7-G1 | low | **No page sums up a batch's life.** Stock records (7.1) lists a batch's operations across all its units, chosen by its batch filter; the Batch plan (Operations › Harvest › Production plans › Batch plan) shows the units it is in **now**, with their plan ahead. Its growth, feed and losses since stocking stand on no page of their own. | farm/stock/records.py; farm/harvest/batch_plan.py |
| 7-G2 | closed (core-fixes-4; red in run 48843527281): "Survival here" and "Batch survival" since its stocking, each named | Before core-fixes-4: **Survival is per unit stay, never per batch** (stock read and batch plan read; a grep finds no batch survival in farm/harvest). After a split, TT-02 reads 100 % while the batch lost 2 % before it was moved. There is no batch-level survival in the book. | farm/stock/read.py:400-401, 549-550; farm/stock/fold.py:173-178 |
| 7-G3 | closed (core-fixes-4; red in run 48843527281): the measured day kept for every way in, "as stocked <day>" for a stocking | Before core-fixes-4: **"Last weighed" is cleared on every arrival into an empty share** except an opening balance: a stocking, fish moved in by a plain transfer and fish graded in. The drawer and the meal board then say "as stocked" (TT-02 "60 g as stocked": weighed on 03.12 in TT-01, never stocked at 60 g; TT-03 "75 g as stocked", measured at the grading). The estimate does carry the measured day (chapter 8), and the regulatory biomass report reads it there. Carry the measured day through transfers, or print the estimate's. | farm/stock/fold.py:174-175; templates/farm/_unit_drawer.html:46; templates/farm/_meal_board_table.html:42 |
| 7-G4 | low-medium | **A weighing's spread is not kept.** A sample is reduced to its average, and lots keep a weighing's spread only as a share (sizes.py). Coefficient of variation, the usual grading trigger, cannot be shown. | farm/stock/services.py:909-925; farm/stock/sizes.py:9-11 |
| 7-G5 | low | **The weighed weight of dead fish never enters the book**, by design, and is used only by FCR (chapter 8). A large mortality of fish visibly lighter than the average leaves the book's biomass low until the next weighing, and the page does not say so. | farm/stock/fold.py:55-57 |
| 7-G6 | low (**FIXED on main**) | **A Closed site took fish** (2-G11): core-fixes-1 refuses a line that brings fish onto a Closed site's unit unless every fish of the operation comes from that site (a site winding down moves its own fish). | farm/models/stock.py:160-180; farm/stock/services.py:379-392 |
| 7-G7 | closed (core-fixes-5; red in run 48846663980) | Before core-fixes-5: **a fish count could not be corrected at all**: fewer fish found could only be entered as a mortality or an escape, more fish not at all. Now a **Count correction** dialog on every unit's drawer, in both looks (batch, date, fewer or more fish, how many, and why the count differs, kept as the notes): a count adjustment of the reason count correction, never deaths and never an escape; the monthly biomass report counts it as a counting error. Fish found are asked about as an arrival is (capacity at the estimate, size mix), but the unit's status and a Closed site do not stop them (decided); they are of a batch the unit holds that day ("No fish of … are in … on …"), and above a tenth of the book they are asked again and the log entry is critical. Its questions read the book of their day only after the guard of the rows just written: dated inside a confidential cell the person may not read, the write is refused with nothing of that day (REVIEW-2 H1). The one-window question stays open as 7-G11. | farm/stock/services.py `record_count_correction`, `_check_count_corrections`, `_check_adjustment`; reports/compute/biomass.py |
| 7-G11 | low | **The correction window is one number for every record kind** (31 days by default): a record found wrong after it can no longer be voided. | core/models.py:437-439 |
| 7-G8 | closed (audit STK-7) | Before it: **Unit status moves are logged as the person's**: the unit's log says the operator changed the status, not that the stock did. The label could say "by the stock operation …". Now the entry is labelled with the stock operation, and its void puts back the status the operation had moved the unit from. | farm/stock/services.py `_follow_status` |
| 7-G9 | closed (core-fixes-4; red in run 48843527281): 8 hours without use, 14 days from sign-in (REVIEW-06-08 M4; README, Security in the pages, How long a session lasts); a form sent after the end is said not saved (REVIEW-1 M6), not kept | **Before core-fixes-4 a session ended two weeks after it was last saved, even while used every day, and a form sent after that was lost.** Django's default applied, counted from the session's last save, which only a sign-in (or a password change) or a change of panel made; only the monitoring wall renewed its session, once a day. In the walk the admin's session, last saved on 23.11 08:00, sent the grading of 07.12 08:00 to the sign-in page (302). Renewing the session on use alone would have made 0-G8 worse: 7-G9 and 0-G8 were one item. Now (REVIEW-06-08 M4, the coordinator's call): a session ends 8 hours after its last use and 14 days after its sign-in; a timed poll is no use, a monitoring wall's is, for the wall only (leaving a wall nobody used for 8 hours asks for the sign-in, REVIEW-1 M2); the story signs its people in again after every night (`Story.signs_in_again`, which asserts that each was sent to the sign-in page first). A form sent after a session ended is not saved, and the sign-in page and the page after it say so ("What you entered was NOT saved — enter it again.", REVIEW-1 M6); keeping the form itself across the sign-in is still open. | config/settings.py `SESSION_IDLE_MINUTES`, `SESSION_MAX_DAYS`; core/middleware.py `SessionTimeMiddleware`; frontend/poll.ts; core/tests_session_time.py; farm/tests/story_ch06_08.py |
| 7-G10 | closed (core-fixes-4; red in run 48843527281): a void asks what an arrival asks (`entering`) | Before core-fixes-4: **A void that brings fish back into a unit already over its max biomass is not asked.** A void asks only about a unit it puts over that was not over without it, so a unit at 16 kg against 15.70 can take any number of fish back by a void with no box ticked and no answer in the log. A new operation that brings production fish in is asked whenever it leaves the unit over. The void's own docstring says the opposite ("asked about as an arrival is"), so whichever way it is decided, the docstring changes too. Taken into core-fixes-4. | farm/stock/services.py:504-511, 534-536, 1036-1040 |
| 7-G12 | closed (core-fixes-5; the owner's question answered by the coordinator, 2026-12-12) | Before core-fixes-5: **density, capacity and the arrival's capacity question read the last weighing's biomass**, which does not grow between weighings: a tank weighed at 80 % of its max biomass read 80 % a month later at about 125 %. Now density, capacity, the Over mark, a dialog's room, the capacity question and the size chips read the estimated biomass (each batch's book at the ration-capped estimate, `ShareDay.capped_factor`), and the biomass printed beside density is that estimate (`UnitStock.held_kg`). One figure for everyone who may see the unit's stock: computed as the system from the fish's measured points (`estimated`). Where it differs from the book it says so with the age of the measured weight ("Estimated from the weight measured …, 20 days ago, and the feed since") and what is incomplete or partly at the table's nearest temperature, with the count of feeding days for a person with the feeding right from whom no feeding on those days is hidden, without it otherwise (REVIEW-2 M1 and M2, `counts_shown`). The golden cards hold T-02 at 1,170 kg, 11.7 kg/m³ and 23 % (farm/tests/test_golden.py). | farm/feeding/read.py `estimated`, `with_estimates`, `Estimate`, `counts_shown`; farm/stock/read.py `UnitStock.held_kg`; farm/stock/services.py `_held_estimates` |

## Bugs (sure of)

- 7-G3: "as stocked" was written for fish whose average was measured (a transfer, a grading): fixed in core-fixes-4.
- 7-G10: the void's docstring said the opposite of what the code did: the code now does what it says (core-fixes-4).

The stock write path itself is the most defended code read: locks, whole-timeline folds and database checks on
every line sign (farm/models/stock.py:399-402).
