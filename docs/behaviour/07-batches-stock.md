# Chapter 7: batches and stock — stocking, weighing, mortality, cull, transfer, grading and splitting, the book

Part of the behaviour catalogue (owner, 2026-11-27). Drafted read-only at `main` 2793ce7d, its citations moved to
`main` 16656f18 (2026-12-07) on the branch `wip/behaviour-ch06-08`; every claim cites the file and line it was read
from. What the walk does is checked by it; the claims on code changed since the draft (fasting, the first day's ration,
the estimate's credit, a Closed site, the backdating window) were read again; the rest is the draft's reading, cited.
The end-to-end walk of this chapter is `FeedingStory.chapter_07` in `farm/tests/story_ch06_08.py`, run by
`farm/tests/test_e2e_ch06_08.py` after chapters 0-6.

Out of scope here:
- harvest, delivery and escape are only touched where the book needs them (chapter 11 holds the harvest);
- the feeding a batch gets is chapter 8;
- the handling check's withdrawal half is the harvest's, chapter 11 (the withdrawal itself is chapter 10).

## 7.1 Pages and actions

| Page (address) | Actions | Right | Code |
|---|---|---|---|
| Production units (`/operations/units/`) | List of units, with filters for site, kind, status and fish/empty, and each unit's fish, biomass, average, density, capacity, survival and days stocked. A unit's **drawer** shows its batches, the latest operations with Void, its feeding and ration, and Record buttons. Buttons on the page: New batch, then per unit Record mortality, Sampling weigh-in, Transfer / split, Grading, Record cull, Harvest, Deliver fish, Record escape. | Production units: Read = view, Create = record, Delete = void (config/access.py:39-41) | farm/stock/views.py:129-186, 207-292, 401-410; farm/urls.py:21-26 |
| New batch (`/operations/units/new-batch/`) | Stock a new batch into one or several units (a row each). | Production units: Create | farm/stock/views.py:313-346; farm/stock/services.py:812-844 |
| An operation's dialog (`/operations/units/<unit>/<kind>/`) | Record one of the eight kinds above, with a draft refresh for the weighing estimate. | Production units: Create | farm/stock/views.py:460-518 |
| Batch details (`/operations/units/batch/<pk>/`) | Give a batch its year class and provenance. | Production units: Create | farm/stock/views.py:550-570; farm/stock/services.py:868-897 |
| Void (`/operations/units/void/<pk>/`) | Void an operation, with a reason. | Production units: Delete | farm/stock/views.py:573-596; farm/stock/services.py:1077-1122 |
| Opening balances (`/administration/opening-balances/`) | List; new: fish the farm had before it started using the platform. | Read: Opening balances (config/access.py:180-182). New: the platform owner only (Platform settings: Edit) | farm/stock/opening.py; farm/stock/services.py:844-865; config/navigation.py:64 |

The farm overview's stock tiles read the same book (farm/stock/views.py:599-631). Nothing is edited: a correction is a
void and a new entry (farm/models/stock.py:9-10).

## 7.2 Rules

### One write path
Every operation goes through `_commit` (farm/stock/services.py:1-48, 240), in one transaction:
1. It locks batches, then units, in key order, so writers never deadlock. A harvest locks every batch in its unit.
2. It refuses a form sent twice (its token).
3. It checks what needs no folding (`_check_static`, farm/stock/services.py:386-429), then writes.
4. It folds every batch it touches and every batch ever in its units, over the **whole timeline**: no share ever below
   0 fish, a weighing only where fish are, one species per unit, and every later feeding, treatment and sea-lice count
   still finding fish (farm/stock/services.py:455-505).
5. It asks two questions, the capacity and the size mix.
6. It moves the unit statuses and writes the log.

The right is asked by each writer itself (farm/stock/services.py:840-842; e.g. farm/stock/services.py:814). Every stock write and void also refuses a person who may not read the fish data of a unit it touches (a tank
in confidential work: "A unit of this record is in confidential work whose fish data is not shared with you: …";
sealing-hotfix; chapter 12c) (farm/stock/services.py:217-230, 252, 290, 1087).

### Dates
- **Today is the site's own day**, never the server's or the browser's (farm/stock/dates.py:1-7, 20-22).
- A record is dated **not in the future** and **at most the correction window back**: 31 days by default, the platform
  owner's setting (45 in the story, chapter 1) (farm/stock/dates.py:92-103).
- A stocking older than the window is told the way out: an opening balance (farm/stock/dates.py:85-89; farm/stock/services.py:392-393).
- No operation on a batch is dated before its stocking day (farm/stock/services.py:395-400).

### Stocking (a new batch)
- One or several units, each once, with fish and an average weight. The average is quantised to 0.0001 g
  (farm/stock/services.py:99, 808-809, 825-830).
- The batch code is generated, `B-<year of stocking>-<three digits>` (walked: B-2026-001), and never reused, even after a void (farm/stock/services.py:267;
  farm/models/stock.py:235-247).
- The batch has no count of its own: its input lines are the count. Its status is derived: in stock while its lines add
  up to more than 0 (farm/models/stock.py:239-244).
- **A unit takes fish only when it is active, preparing or fallow and on a live site** (farm/models/stock.py:155-215;
  farm/stock/services.py:405-422). A Closed site takes no fish from a stocking or from another site, but its own fish may
  move and be graded between its units while it winds down; since core-fixes-3 a site is closed from its "Closed from"
  day, judged on the arrival's own day (2-G11, fixed on main by core-fixes-1; chapter 2:
  farm/models/stock.py:164-216; farm/stock/services.py:401-416). Not walked.
- **The species must be active or experimental** (farm/stock/services.py:101, 422-426).
- **A cleaner fish needs its provenance**: farmed or wild-caught. The origin says it for the own hatchery and the wild
  catch (farm/stock/services.py:427-429, 833-834).
- **One species per unit**. On a sea site, cleaner fish may join the production species (D-1) (farm/stock/services.py:466-472;
  farm/stock/read.py:102-108).

### Opening balance
The platform owner only (`core.change_platformsettings`, farm/stock/services.py:844).
- The operation is dated inside the window (the takeover day).
- The batch's stocking date is the real one, possibly earlier.
- The year class and the source document are required.
- The stocking date must be on or before the takeover day (farm/stock/services.py:847-865).
- Its average counts as measured on the takeover day (farm/stock/fold.py:18-19, 174-175).
- It is logged as critical (farm/stock/services.py:769-773).

### Mortality and cull
- At least 1 fish (the forms, farm/forms/stock.py:271, 293).
- The fish leave **at the share's own average**, so the average does not move (farm/stock/fold.py:10, 117-118).
- A mortality may carry the **weighed weight of the dead fish**, kept beside the book and never in it
  (farm/stock/services.py:905-912; farm/stock/fold.py:51-53).
- The cause or reason "other" needs notes (farm/stock/services.py:900-902).
- A cull's reasons depend on the fish: Mattilsynet's six for a cleaner fish, the others for production fish (farm/stock/services.py:915-930).
- Either may name a health event: live, of the unit's site, covering the unit, and not dated after it (farm/stock/services.py:432-442).

### Weighing
- The average is given directly, **or** as fish weighed plus their weight together (avg = kg × 1000 / fish, quantised
  to 0.0001 g). Not both, and never neither (farm/stock/services.py:933-949; farm/forms/stock.py:326-369).
- From that day the share's biomass is **count × the measured average** (farm/stock/fold.py:14, 166-170).
- A weighing where the batch has no fish is refused (farm/stock/fold.py:167-168).
- The weight source (Setup › Weight sources) is asked only when the farm has more than the manual one
  (farm/forms/stock.py:343-355).

### Transfer and split
- Out of one unit into one or several (a split is a transfer into several). Each destination appears once, and the
  source is never one of them (farm/stock/services.py:952-976).
- **The fish leave at the source's average and arrive with exactly the grams that left**, so biomass is conserved
  (farm/stock/fold.py:15, 128-133).
- The batch stays the same (owner decision Q7).
- A transfer runs the **handling check**: the fast before a transport, and a withdrawal for a harvest only. A fast that
  is too short is a warning; going on stores an acknowledgement and makes the log entry critical
  (farm/stock/services.py:39-43, 751-777).

### Grading
- The outputs carry **their measured weight** (farm/stock/fold.py:16-17, 113-114).
- When fish stay in the source, their average must be given: "N fish stay in TT-01: weigh them too."
  (farm/stock/services.py:988-996). It is written as a weighing line of the same operation.
- Within an operation, removals come first, then weighings, then arrivals (farm/stock/fold.py:4-6, 96-105).
- The size class is on the line, and the batch stays the same (owner decision Q6).
- A grading's outputs are never held to the book: they leave with their measured weight, and the remainder's
  weighing then sets the source's biomass (so a grading is a weighing of the whole lot, not a conserving move). Only
  fish of a stated weight leaving outside a grading are refused when they would weigh as much as the share or more
  (OVER_BOOK, farm/stock/fold.py:113-122).
- The check is the grading's own fast rule and the transport rule, whichever is longer (chapter 6).

### The questions
Both are asked only of the operations that bring fish in (farm/models/stock.py:220-221; farm/stock/services.py:445-452):
- **Capacity**: production fish above the unit's max biomass need the box "over_capacity_ack". Cleaner fish are not
  counted (D-2).
- **Size mix**: lots of one species further apart than the species' `max_weight_ratio` (1–1000; empty: no check) need
  the box "size_mix_ack" (farm/stock/sizes.py:1-19; farm/models/species.py:24, 142-144;
  farm/stock/services.py:618-632).
  - Mixing exactly at the limit is allowed. Over the limit counts.
  - The weights compared are the lots' measured averages, or the feeding estimate where feed was credited since.

Both are asked of every later day too: a backdated stocking before a later one (farm/stock/services.py:21-29). A void asks about the fish
it brings back too, but only where they put a unit over (or mix it) that was not without the void; a unit over its max
biomass already is not asked again, however many fish come back (7-G10) (farm/stock/services.py:546-553, 576-578,
1040-1063).

### Unit statuses follow the fish
- An arrival into an empty unit that is preparing or fallow makes it **active**. A cleaning or inactive unit takes no
  arrival; only a void that brings fish back into one makes it active (farm/models/stock.py:155;
  farm/stock/services.py:417-420, 682-696).
- Losing the last fish makes active → **fallow**, and harvesting or quarantine → **cleaning**. Maintenance stays.
- A deleted unit that would hold fish again is refused: "… restore it first." (farm/stock/services.py:103, 682-706;
  farm/models/tank.py:200).

### Void
- A reason is required. Voiding twice is refused. An operation older than the window is refused: "Operations older
  than 31 days cannot be voided." at the default window, 45 in the story (farm/stock/services.py:780-804).
- The timeline is checked without the operation, so a void is **refused when later records need its fish**. The
  message names them: "The feeding of … in … would have no fish: void it first." (farm/stock/services.py:483-494).
- **Voiding a stocking voids its batch** (farm/stock/services.py:1112-1116).
- The withdrawal guard is asked as for a move (farm/stock/services.py:1119-1122).

### The book
Computed on read, never stored (farm/stock/read.py:1-14; farm/stock/fold.py:1-20):
- fish N = the sum of the live lines;
- biomass B = the fold's grams / 1000;
- average = B × 1000 / N;
- **density = B / water volume (else volume)** (farm/stock/read.py:508-515);
- **capacity = 100 × B / max biomass** (farm/stock/read.py:518-524);
- **survival = 100 × (1 − deaths / fish in)** over the current stay; culls are not deaths (owner decision Q2)
  (farm/stock/read.py:400-402, 548-550);
- losses = deaths + culls;
- days stocked = today − the start of the current stay;
- last weighing = the latest weighing of the stay (it starts empty after a plain stocking: farm/stock/fold.py:174-175).

Cleaner fish are their own figures, never in the unit's fish, biomass, density or capacity (farm/stock/read.py:464-467).
The last fish out take whatever the book holds, so no biomass is ever left without fish (farm/stock/fold.py:13, 115-116).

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
  100 × (1 − 20 ÷ 1000) = 98 %; TT-02's survival 100 % (a cull is no death), losses 10.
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
  cull voided with no box ticked, although the 10 fish it brings back leave TT-02 at 18 kg above its 15.70: TT-02 was
  over without the void too (17.4 kg), so nothing is asked (7-G10); TT-02 holds 300 fish, 18.000 kg
  (farm/stock/services.py:576-578). The draft read "asked about TT-02's capacity again": the walk shows otherwise.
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
  3 kg)" (farm/stock/services.py:709-728, 751-777).
- Its label names the units, the batches and the date, so a search for a code finds it (farm/stock/services.py:731-748).
- **Critical entries**: handling warnings gone past, and every opening balance (farm/stock/services.py:773-777).
- **Voids**: "Voided" with the reason and the questions answered (farm/stock/services.py:802-804).
- **Unit statuses moved by stock**: logged as an update of the unit (farm/stock/services.py:700-706).
- **Batch details**: logged as an update of the batch (farm/stock/services.py:887-896).
- **A stocking's void**: also deletes its batch, logged (farm/stock/services.py:1112-1116).

## 7.5 Both looks, three languages, empty states

Walked: the stock dialogs in the classic look only; their new look and languages are held by
farm/tests/test_stock_dialogs_next.py. The menu's "Production units" in three languages: the looks test of
farm/tests/test_e2e_ch06_08.py.

- **New look**:
  - Production units draws on the shared list page with the drawer drawn by the server
    (farm/stock/views.py:182-185; farm/stock/units_next.py);
  - every stock dialog is the record-form island (core/dialogs.py; farm/dialogs.py), including the transfer and the
    grading rows. Since newlook-store-messages those rows show their caption ("To units", "Size classes"); they are
    2 and 4 columns, so not cards;
  - the walk should record each kind through `?ui=next` too, and check the 422 path with its reasons on the fields.
- **Words to check in nb and tr**:
  - the capacity and size questions (farm/stock/services.py:618-632);
  - the window refusal with its way out (farm/stock/dates.py:77-89);
  - "N fish stay in … weigh them too";
  - the void-blocked sentences.
- Numbers are localised by `number`/`times` (farm/stock/services.py:74).

## 7.6 Tests that hold the chapter today

- farm/tests/test_stock.py, test_stock_dialogs_next.py, test_batch_details.py, test_opening_balance.py;
- test_escape_delivery.py, test_cleaner_size_limit.py, test_stock_overview.py, test_production_units_next.py;
- check_stock (the integrity command).

The end-to-end walk: farm/tests/test_e2e_ch06_08.py (FeedingStory.chapter_07).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 7-G1 | low-medium | **No page shows a batch's past.** The Batch plan (Operations › Harvest › Production plans › Batch plan) shows the units a batch is in **now**, with their plan ahead (farm/harvest/views.py:181-193; farm/harvest/batch_plan.py:97-108). No page in the files read lists a batch's operations across units, or its life since stocking. A farm tracing a batch reads the units' drawers. | farm/stock/views.py; farm/urls.py:21-27 |
| 7-G2 | medium | **Survival is per unit stay, never per batch** (stock read and batch plan read; a grep finds no batch survival in farm/harvest). After a split, TT-02 reads 100 % while the batch lost 2 % before it was moved. There is no batch-level survival in the book. | farm/stock/read.py:400-401, 549-550; farm/stock/fold.py:173-178 |
| 7-G3 | low-medium | **"Last weighed" is cleared on every arrival into an empty share** except an opening balance: a stocking, fish moved in by a plain transfer and fish graded in. The drawer and the meal board then say "as stocked" (TT-02 "60 g as stocked": weighed on 03.12 in TT-01, never stocked at 60 g; TT-03 "75 g as stocked", measured at the grading). The estimate does carry the measured day (chapter 8), and the regulatory biomass report reads it there. Carry the measured day through transfers, or print the estimate's. | farm/stock/fold.py:174-175; templates/farm/_unit_drawer.html:46; templates/farm/_meal_board_table.html:42 |
| 7-G4 | low-medium | **A weighing's spread is not kept.** A sample is reduced to its average, and lots keep a weighing's spread only as a share (sizes.py). Coefficient of variation, the usual grading trigger, cannot be shown. | farm/stock/services.py:933-949; farm/stock/sizes.py:9-11 |
| 7-G5 | low | **The weighed weight of dead fish never enters the book**, by design, and is used only by FCR (chapter 8). A large mortality of fish visibly lighter than the average leaves the book's biomass low until the next weighing, and the page does not say so. | farm/stock/fold.py:51-53 |
| 7-G6 | low (**FIXED on main**) | **A Closed site took fish** (2-G11): core-fixes-1 refuses a line that brings fish onto a Closed site's unit unless every fish of the operation comes from that site (a site winding down moves its own fish). | farm/models/stock.py:164-216; farm/stock/services.py:401-416 |
| 7-G7 | **medium** (review 06-08, M3) | **A fish count cannot be corrected at all.** The database knows the reason "Count correction", and the regulatory biomass statistics have a column for counting errors that reads it, but no page writes it: a unit offers mortality, weighing, transfer, grading, cull, harvest, delivery and escape, and an adjustment is written only by the escape dialog and by a harvest of "everything". A count that finds fewer fish can only be entered as a mortality (inflating the mortality the reports count) or an escape (an escape record, read by the escape notice); a count that finds more fish cannot be entered at all. Routine in salmon farming (a vaccination count, a counter at a transfer). A "Count correction" dialog (± fish, notes required, logged, reported apart). | farm/models/stock.py:146-150; farm/stock/views.py:401-410; farm/stock/services.py:1030-1032, 1045-1058; reports/compute/biomass.py:28-37 |
| 7-G11 | low | **The correction window is one number for every record kind** (31 days by default): a record found wrong after it can no longer be voided. | core/models.py:448-450 |
| 7-G8 | low | **Unit status moves are logged as the person's**: the unit's log says the operator changed the status, not that the stock did. The label could say "by the stock operation …". | farm/stock/services.py:700-706 |
| 7-G9 | low-medium (found by the walk) | **A session ends two weeks after it was last saved, even while used every day, and a form sent after that is lost.** config/settings.py sets no session age and no SESSION_SAVE_EVERY_REQUEST, so Django's default of two weeks applies, counted from the session's last save. A session is saved only when it changes: Django saves it at sign-in (and on a password change), and the project's own code changes it only when the person moves to another panel (the workspace middleware remembers the panel, core/middleware.py:16-19). A page view in the same panel does not save it. Only the monitoring wall keeps its session alive, once a day, for this very reason (monitoring/views.py:50-57, an owner decision); working pages do not. In the walk the admin's session was last saved on 23.11 08:00 and the grading sent on 07.12 08:00 went to the sign-in page (302). A person working daily on a floor tablet is sent to the sign-in page every fortnight, and a form posted then (a grading with its rows, in the walk) goes to the sign-in page with nothing kept. The story signs in again (`FeedingStory.sign_in_again`). Renewing the session on use alone would make 0-G8 worse (a shared tablet stays signed in as its last person for as long as anyone uses it): **7-G9 and 0-G8 are one item**, and the coordinator decides the session policy in core-fixes-4 (an idle limit renewed on use, and a POST refused for an expired session keeping its form, are the candidates). The walk does not assert the 302 before `sign_in_again`, so a fix turns nothing red. | config/settings.py:96-118, 389; core/middleware.py:16-19; monitoring/views.py:50-57; farm/tests/story_ch06_08.py |
| 7-G10 | low (found by the walk) | **A void that brings fish back into a unit already over its max biomass is not asked.** A void asks only about a unit it puts over that was not over without it, so a unit at 16 kg against 15.70 can take any number of fish back by a void with no box ticked and no answer in the log. A new operation that brings production fish in is asked whenever it leaves the unit over. The void's own docstring says the opposite ("asked about as an arrival is"), so whichever way it is decided, the docstring changes too. Taken into core-fixes-4. | farm/stock/services.py:546-553, 576-578, 1078-1082 |
| 7-G12 | **medium** (review 06-08, M2) | **Density, capacity and the arrival's capacity question read the last weighing's biomass.** The book's biomass moves only at a measured point, so as the fish grow the real density runs above the page's: a tank weighed at 80 % of its max biomass is about 125 % thirty days later at 1.5 % a day (1.015³⁰ = 1.563), while the drawer and the monitoring cards still say 80 %, with no age beside it, and a transfer in is asked against the 80 %. The unsafe direction: density is the welfare figure. FP-01 (the ration loop) does not require them on the book. Owner question: show the estimated density and capacity beside the book's with the measured point's age, and ask the capacity question on the estimate. | farm/stock/read.py:513-520; farm/stock/fold.py:166-170; templates/farm/_unit_capacity.html:1-5; farm/stock/services.py:576-578 |

## Bugs (sure of)

- 7-G3: "as stocked" is written for fish whose average was measured (a transfer, a grading).
- 7-G10: the void's docstring says the opposite of what the code does.

The stock write path itself is the most defended code read: locks, whole-timeline folds and database checks on
every line sign (farm/models/stock.py:399-402).
