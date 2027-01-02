# Chapter 11: harvest and production plans — planned harvests and transports, slaughter facilities, the harvest, what was harvested

Part of the behaviour catalogue (owner, 2026-11-27). Every claim cites the file it was read from; a line number is that of
`main` 02025776 (December 2026), so today the named function is further up or down. The end-to-end walk of this
chapter is `HarvestReportStory.chapter_11` in `farm/tests/story_ch11_12.py`, run by `farm/tests/test_e2e_ch11_12.py` after
chapters 0-10; its plans ahead (11.7-11.12) are walked last, by `HarvestReportStory.production_plans`, on Wednesday
16.12 after chapter 12a.

Where the inputs come from:
- the fish and the book are chapter 7's; the transfer and its handling check are chapter 7's too;
- the fasting rules are chapter 6's; the medicine withdrawal and its guard are chapter 10's;
- the meal board and the feedings are chapter 8's.

**Where the story stands in.** The walk harvests 55 g salmon from a freshwater RAS tank on a land site, because those are
the fish the story has; nothing asks about a harvest far under a harvest weight when none is set (11-G3). The harvest
inside the bath's withdrawal is **refused for food** and recorded as **destroyed** (11-G4, fixed in core-fixes-6): the
facility it names is the one its plan gave (since farm 0096 fish destroyed at the site name none; the walk keeps it). The
withdrawal's end, 29.12, rests on
the salmon's assumed water temperature of 30 °C left from chapter 10's 4-G7 walk (at 4 °C it would be 30.12). **The plans
ahead are walked**, their numbers re-checked at core-fixes-5's landing: the feeding projection they read (the
production plans, the growth plan, the batch plan and the feed plan, 11.3b) gives way to the temperature profile once a
measured temperature is past 48 hours (8-G10), so TT-01's meals of 11.12 and 15.12 and every day ahead are the
profile's.

## 11.1 Pages and actions

All under Operations › Harvest (config/navigation.py:123-126), the slaughter facilities under Setup › Harvest and
logistics (config/navigation.py:215-218).

| Page or dialog | What it does | Right | Where |
|---|---|---|---|
| Harvested (`/operations/harvests/`) | One row per harvest: the fish, the kilos weighed, the book's kilos and the difference, where they went, the plan it fulfilled, the warnings acknowledged; totals per batch and per site; filters, 50 a page, voided harvests on request. | Harvested: Read (only Read) | farm/harvest/views.py:1-8, 53-123; config/access.py:61 |
| Harvest plan (`/operations/harvest-plan/`) | The planned harvests and transports: each with its derived status, the fast it asks of its unit, a medicine withdrawal on its day, the earliest suitable day of a harvest, planned against actual, and "Record harvest" / "Record transfer". | Harvest plan: all four | farm/resources/harvest_plan.py:1-10, 43-147; config/access.py:62-63 |
| Production plans (`/operations/production-plans/`) | Every batch in stock in each unit, its target weight, its estimated weight now, the day it reaches the target, the feed to get there and its FCRs; "Growth plan"; "Plan harvest"; a line to the feed plan for who may read the store. Walked (11.7, 11.8). | Production plans: all four | farm/resources/harvest_plan.py:152-181; farm/harvest/lists.py:190-242; config/access.py:64 |
| Growth plan (`/operations/production-plans/growth/<unit>/<batch>/`) and Batch plan (`…/batch/?batch=`) | A batch in a unit, its plan ahead day by day (or from a measured point, `?from=`), the measured weights beside it, a file of every day; a batch over every unit it is in. Walked from today (11.9, 11.10); `?from=` and the file not walked. | Production plans: Read | farm/harvest/views.py:147-198 |
| Feed plan (`/operations/feed-plan/`, and a feed at a site) | Per site and feed: on hand, the need day by day, the day it runs out, the order-by day, the status and why; the batches that eat it. Walked (11.11). | Storage: Read | inventory/views.py:591-624; inventory/feed_plan.py:1-38; config/navigation.py:115-117 |
| Record harvest (a unit's drawer, or a plan's link) | The stock's harvest dialog: batch, date, fish, kilos weighed, "everything", slaughter facility, transport, vessel, notes; the handling check's box. | Production units: Create | farm/forms/stock.py:702-768 |
| Slaughter facilities (Setup) | Name, Mattilsynet's approval number, operator, status; address and coordinates; the species it takes and its capacity. | Slaughter facilities | farm/forms/harvest.py:31-80; config/access.py:25 |

## 11.2 Rules and computed numbers

### One ledger
- A harvest is a stock operation; its count, round kilos and date stay on its line and the operation. A plan holds
  intentions, and its actuals are read from the operation that fulfils it (farm/models/harvest.py:1-7).

### A planned harvest or transport
- A harvest is fulfilled by a harvest, a transport by a transfer; a harvest names a slaughter facility and no
  destination unit, a transport a unit and no facility (farm/models/harvest.py:222-229, 299-302).
- **Its status is derived, never stored**: cancelled when it has a reason for that, done when the operation that fulfils
  it counts, overdue when its day has passed, planned otherwise (farm/models/harvest.py:232-237, 325-335).
- A new or moved plan names fish that are in the unit now, a day inside the backdating window, and a facility that is
  active and takes the batch's species; a done plan cannot be cancelled ("void the operation that recorded it first")
  (farm/models/harvest.py:337-361, 125-130).
- **A plan of a unit on a day its writer may not read is refused**, first: the stock's guard sentence (core-fixes-6a-2
  B3: a plan dated inside a past trial cell's days, written through the tab, vanished for its writer). A day ahead is
  never asked, so a plan on a unit booked to a trial later is not refused, and a booking is never told (it is hidden
  from them once written: core-fixes-6 plan S6). farm/forms/harvest.py `HandlingPlanItemForm.clean`.
- **Its row** says the fast it asks of its unit, the withdrawal in force on its day (the unit's, of every batch in it),
  and for a harvest the earliest suitable day; an open plan of fish still in the unit offers "Record harvest" or "Record
  transfer" (farm/resources/harvest_plan.py:113-130).
- **Planned against actual**: a done harvest's fish and kilos weighed, a done transport's fish and the book kilos that
  moved (farm/resources/harvest_plan.py:133-147).
- **More planned than the facility takes**: when the facility has a capacity in tonnes a day, each open harvest plan of a day
  with more planned for slaughter there says so on the list, and so does saving one; plans of the day without kilos are said.
  Never refused (farm/harvest/read.py `day_loads`). Not walked.
- **Recorded from a plan**, the dialog starts from it: on today, with the planned day named beside the date (11-G2); the
  plan's fish, facility, transport and vessel; the leg to the destination unit (farm/forms/stock.py;
  farm/stock/views.py). A harvest recorded on another day or at another facility than planned is said, never
  refused: the planned-slaughter notice counts it as it was recorded (farm/forms/stock.py, `handling`); of fish that do not
  go to food the dialog says that the notice does not hold them.

### The harvest
- **Count and kilos**: at most the fish the book holds; the fish leave the book at the batch's average in the unit, and
  the last fish take whatever it holds, so a harvest is never refused for weighing more than the book; "everything"
  turns the book's remainder into an unaccounted loss of the same operation (farm/stock/services.py:1153-1180).
- Cleaner fish are not harvested: their cull says so (farm/stock/services.py:1164-1166).
- **Where they went**: the facility is required of fish for food and of fish sorted out at the slaughterhouse (active, taking
  the species); for other fish destroyed or sent to ensilage it is kept when given and said as "No facility" when not, and
  the dialog says so once that is chosen, before the save; the facility a plan offered gives way to "No facility" then, and is
  offered again for food (HRV-LATE-1; farm/models/harvest.py `needs_facility`, farm 0096;
  farm/tests/test_harvest_without_facility.py). The transport supplier and the wellboat
  are optional; and whether the fish go to food: For food (the default), Destroyed or Ensilage, not for food
  (HarvestRecord.purpose, farm 0065; farm/forms/stock.py HarvestForm). Not for food, the dialog requires **why** (sorted
  out at the slaughterhouse, or a cull reason; `loss_reason`, farm 0068): from January 2027 they are reported as a loss
  with its cause. For food it does not ask. The Harvested list says it under where they went.
- **The handling check** (chapter 7's shared check, kind harvest): the medicine withdrawal of every batch in the unit
  ("Not suitable for harvest — medicine withdrawal of B-2026-001: harvest from about 29.12.2026."), and the fast of the
  harvest rule from the fish's last feeding; one box for every warning, carrying their fingerprint; going on is stored
  and the log entry is critical. Never a block, but one: **a harvest for food inside a medicine withdrawal is refused**,
  whatever is ticked ("These fish cannot be harvested for food: Not suitable for harvest — medicine withdrawal of
  B-2026-001: harvest from about 29.12.2026. Choose "Destroyed" or "Ensilage" as where the fish go, or harvest them for
  food once the withdrawal has ended."); a harvest not for food is asked and goes ahead past the box (11-G4;
  farm/stock/services.py `refuse_food`; farm/handling/check.py:1-48). With no withdrawal provider registered (the health
  records not in) a harvest for food is refused as well: the withdrawal was not checked (core-fixes-6a-2 B5). A harvest
  or a live delivery dated before today, on a day no withdrawal held the unit's fish, of fish a withdrawal holds TODAY
  is asked ("Held today by a medicine withdrawal of B-2026-001 (…): this harvest is dated …, before it, and is asked
  about and logged as critical."), stored and logged as critical, never refused: a harvest for food refused today and
  entered again dated the day before the course looks like a late entry (core-fixes-6a-2 B6). Its row says so ever after, on Harvested,
  Stock records, Warnings gone past and in the files: "Held by a medicine withdrawal of B-2026-001 on the day it was recorded (…): this
  harvest is dated …, before it.", never "Not suitable for harvest" (the law review's L2 of 02.01.2027; an older row by the first day of
  its course).
- **The earliest suitable day**: the later of the withdrawal's end and the first day the purge can be complete, and
  which of the two decides (farm/handling/check.py:40-44, 421-437). Of fish with no feeding on record it says "No feeding of
  these fish is recorded …: the fast is not checked", on the harvest plan, the production plans and the plan's dialog.
- **The withdrawal guard** leaves the harvest it records to its own handling check (farm/health/withdrawal.py:1492).
  A transfer that puts held fish and fish that are not together is asked about by the guard (the owner's decision 8)
  (farm/health/withdrawal.py:1492-1494).

### What was harvested
- The book kilos are what the fold took out for the line; the difference is weighed − book, in kg and in % of the
  book; voided harvests stay in the history and count in no total (farm/harvest/read.py:1-12, 24-36, 126-140).

### Slaughter facilities
- Every harvest for food names its facility, so a report can be filed per facility; a facility harvests went to is set inactive,
  never deleted, and new harvests offer only active ones that take the species or list none
  (farm/models/harvest.py:51-60, 125-130).
- The approval number is 1 to 6 letters or digits, stored in capitals (farm/models/harvest.py:26-29, 63-64;
  farm/forms/harvest.py:72-73).

### Production plans, the plan ahead and the feed plan
- One live target weight per batch; when it is reached is worked out on read from the feeding projection, never
  stored; the farm's wished date is the batch's expected harvest (farm/models/harvest.py:194-208).
- **The plan ahead** starts from today's estimate and plans today too, what is left of today's ration (the board's
  calculated ration less the feed recorded today), read as the board reads it; each day after reads the temperature
  profile in force at the weight reached (else the unit's latest measured, held; else a stand-in), the protocol band
  there, its SFR, FCR and uneaten share. A fasting day of a planned harvest or transport (the days of its fast and the
  handling's day itself) gives no feed and no growth; the expected mortality lowers the fish, never the weight. It ends
  on the day the target is reached (farm/harvest/forecast.py:1-30, 142-212; farm/feeding/growth.py:214-278;
  farm/handling/fasting.py:428-430).
- **Plan harvest** opens a planned harvest of the fish in the unit at the target weight, on the day the target is
  reached, else the batch's expected harvest (farm/resources/harvest_plan.py:230-259).
- **The feed plan** counts each batch's feed to its target and a safety margin of days after it (10), a batch without
  a target over 90 days; per site and feed, the stock on hand at the end of today less the need day by day; it runs out
  on the first day below 0; the order-by day is that day less the feed's delivery time (its own, else its
  manufacturer's) and an order margin (2); the status is critical, warning (order within 7 days, no delivery time, a
  batch not counted to its horizon, expired lots or lots that expire before they are eaten) or OK (inventory/feed_plan.py:1-38,
  281-410; core/platform.py:79-85).
- **To order** (package 10, D6): ordered today, the kilos that cover a number of days (30) from the day the order would arrive
  and bring the stock back to the reorder level, the lots on hand eaten first and none after its expiry; always with the day it
  covers to and that orders under way are not known; a dash and the reason where the plan cannot say. Under the day it runs
  out stand the days left and, where lots expire before they are eaten, the days without them; under the order-by day the
  delivery time, and without one the way to the feed's form, for who may edit it (inventory/feed_plan.py `Line.to_order`,
  `Line.usable_runs_out`; inventory/tests/test_order_amount.py). Not walked here.

## 11.3 What the story walks (HarvestReportStory.chapter_11, numbers by hand)

The state chapters 0-10 leave (Tuesday 15.12): B-2026-001 in TT-01 (480 fish, book 55 g, held by the bath until about
28.12 (harvest from about 29.12)), TT-02 (300 at 60 g, free) and TT-03 (200, held by the antibacterial until 20.12
(harvest from 21.12)); TT-02's transport to TT-03, planned for 10.12 under the salmon's 36 h rule, never
recorded.

- **The overdue transport**: its row says overdue and offers "Record transfer"; its fast ran to the planned day and
  stopped there, so TT-02 has a ration again today. The dialog opened from it starts on today,
  "Planned for 10.12.2026." beside the date, with the leg to TT-03. Recorded, all 300 fish: free fish into held ones, so the
  withdrawal guard asks first (a combining, with nothing freed and no harvest inside); ticked, it goes. The plan is
  done, planned against actual: **300** fish, 300 × 60 g = **18 kg** of the book; TT-03 holds 500.
- **A slaughter facility**, Test Slaughter AS, taking salmon: approval number "m-12" refused ("1 to 6 letters or digits,
  as Mattilsynet gives it."), " m123 " taken as **M123**.
- **A planned harvest**: TT-01 fed its morning meal from the board at 08:00; then 100 fish planned for 17.12 at Test
  Slaughter AS, 5.5 kg. Its row: planned, the bath's withdrawal in force (harvest from 29.12), earliest suitable day
  **29.12**, decided by the withdrawal (the purge of the salmon's 48 hours from this morning's meal, counted to the start
  of a harvest's day, is complete for a harvest on 18.12).
- **The harvest**, recorded from the plan today (the dialog's day, 15.12, the count 100 and the facility filled in from
  the plan; where the fish go: For food), weighed at 5.8 kg: **refused for food** inside the bath's withdrawal ("These
  fish cannot be harvested for food: Not suitable for harvest — medicine withdrawal of B-2026-001: harvest from about
  29.12.2026. …", 11-G4). Recorded as **Destroyed, not for food**: asked first in one box, the withdrawal and the fast
  ("Fed on the day of the handling itself …"); ticked, it goes, its log entry critical. The plan is done (**100** fish, **5.8 kg**); TT-01 holds **380**.
- **Harvested**: the 100 fish left the book at 55 g, **5.5 kg**; weighed **5.8**, **0.3 kg** more, 0.3 ÷ 5.5 =
  **5.45 %** of the book. They were destroyed, so the list adds them up as **not for food**, apart from any harvest for food.
- **Rights**: the operator's role reaches neither Harvested nor the harvest plan (403).
- **Both looks and three languages**: Harvested, the harvest plan, the slaughter facilities, the production plans,
  TT-01's growth plan and the feed plan drawn with what the walk left on them, and their menu words, in English,
  Norwegian and Turkish.
- **Not walked**: a cancelled plan, a plan moved or edited, a harvest of "everything" and its unaccounted loss, a harvest
  voided (its plan open again), a delivery and an escape, the plan's note for another week or facility, a live
  delivery's withdrawal words, cleaner fish refused a harvest; the growth plan from a measured point (`?from=`) and its
  file, the segments; a target changed or deleted; the feed plan's file, a feed that runs out and its order-by day, a
  batch without a target.

### 11.3b The plans ahead (HarvestReportStory.production_plans, Wednesday 16.12, 08:00 in Oslo, after chapter 12a)

**Re-checked at core-fixes-5's landing**: every number below comes from the feeding projection, at core-fixes-5's 48 hours
(8-G10: the 11.0 °C measured on 09.12 no longer gives a ration after 11.12; the temperature profile does). The walk runs
before any meal of the day, so today's "what is left of its ration" is the whole ration; the second harvest of chapter 12a, planned for
22.12 (50 fish, 4.5 kg; the story's step 12a.3b), is open, so its fast is in the plan.

- **TT-01's fish now**: the estimate since the grading's 26.4 kg (480 fish at 55 g) grows by each meal × 95 % eaten ÷ FCR
  1.00 (the first band's, below its middle, 75 g): 0.094 (8.12) and 0.094 kg (11.12, at the profile's 10.2 °C: 10.2)
  make it (26 400 + 178.6) ÷ 480 = 55.37208 g. On 15.12 the day's stock lines come before its meals: the 100 fish
  harvested left at 55.37208 g, and the morning's 0.094 kg (the board's 26.57860 kg × 1.42149 %, the profile's
  10.21488 °C at that weight, ÷ 4 = 0.0944529 kg, to the gram) grew the 380 that stayed by 89.3 g: (380 × 55.37208 +
  89.3) ÷ 380 = **55.6071 g** (one meal is under the 380's day's ration, 0.2991 kg, so it is counted theirs: 11-G7). **380 fish at 55.6071 g**. No target yet: nothing
  planned ahead. (Before core-fixes-5: 0.099 and 0.100 kg at the 11.0 °C held, 55.6320 g.)
- **A target**: 0 g refused; **59 g** set for B-2026-001 (one live target per batch, for every unit it is in).
- **The plan ahead to 59 g** (the production plans' row and TT-01's growth plan, the same days):
  - every day the temperature profile at the weight reached, 10 + 4 × (w − 50) ÷ 100 °C, the SFR 1.2 + 0.4 × (T − 8) ÷ 4
    % of it, today included (the 11.0 °C of 09.12 is past the 48 hours: core-fixes-5, 8-G10): today, 16.12, the board's
    ration at **10.2243 °C**, 380 × 55.6071 g = 21.13069 kg × 1.42243 % = 0.3005689 kg, growing each fish by 0.3005689
    × 0.95 ÷ 380 = 0.7514 g, to **56.3585 g**; 17.12 at **10.2543 °C**, **57.1217 g**; 18.12 **57.8969 g**; 19.12
    **58.6843 g**;
  - 20, 21 and 22.12: the fast of the harvest planned for 22.12 (48 hours before its day, and the day itself), no feed
    and no growth, **58.6843 g**;
  - 23.12: **59.4841 g**, the target reached on **23.12** (without the fast: 20.12). The row says "target on 23.12.2026,
    on the temperature profile Test salmon water";
  - feed to the target 0.3006 + 0.3053 + 0.3101 + 0.3150 + 0.2778 (330 fish: 50 leave on 22.12) = **1.5087 kg**; FCR on feed given and economic FCR
    1 ÷ 0.95 = **1.0526** (no deaths expected, so the two agree). (Before core-fixes-5: 16.12 at the 11.0 °C held,
    56.4247 g, the target on 23.12 at 59.5546 g, 1.5691 kg.)
- **Plan harvest** on TT-01's row starts on **29.12** with 380 fish × 59 g = **22.420 kg**: the target is reached on
  23.12, inside the bath's withdrawal (harvest from 29.12, asserted on the harvest plan's row in 11.3; the production
  plans row's own withdrawal column is read, not asserted), so the later day is offered (11-G5).
- **TT-03**'s fish of the batch are past 59 g already (200 at 75 g and 300 at 60 g in the book): "Target reached".
- **The batch plan** of B-2026-001: TT-01 and TT-03.
- **The feed plan**, Test Grower 3 mm (TG-3) at North: on hand 2090 kg at the end of chapter 5, less the meals since
  (0.094 + 0.036 + 0.094 + 0.094) = **2089.682 kg**. TT-01 eats it from 16.12 to its target and the 10 days' margin
  after it, to **02.01**: **5.0474 kg** (the days above, then 0.3250 … 0.3756 kg a day, to 68.2256 g; before
  core-fixes-5 2089.671 kg and 5.0706 kg) for 380 fish; the 50 planned to leave on 22.12 are not fed after it (11-G6):
  50/380 of the 3.8165 kg from 23.12 on, 0.5022 kg less, **4.5452 kg**; TT-03 eats it too (its kilos read, not worked by hand). It does
  not run out within the plan, so no order-by day; the delivery time is the mill's, **3** days. Status **warning**, and
  on the line L-2599's **20 kg** expired and kilos of L-2612 left uneaten at its expiry, **20.12**. These are the
  warning's reasons unless a batch not counted to its horizon outranks them; the words of the warning are read, not
  asserted.
- **What 11.3b leaves**: a production plan of **59 g** for B-2026-001 (every unit it is in).
- **Rights**: the operator's role does not reach the production plans (403). The same person, a store worker since
  chapter 5, reads the feed plan (200), read with the Storage page's right. Without the production plans' right a
  person is shown a batch only as "unit · batch" with its kilos, its days and the day it is counted to, never its fish,
  weight or target, and confidential work only as one signed line (inventory/views.py:590-591;
  inventory/feed_plan_page.py:37, 302-325; inventory/feed_plan.py:219-228). The walk opens only the main page for him;
  the batches' page is pinned by the feed plan's own tests (11-G8).

## 11.4 What it logs

- **A harvest**: the stock operation's entry, with its lines, the facility, the transport, the vessel and where the fish
  go; critical when
  handling warnings were acknowledged, which it lists (farm/stock/services.py:911-921).
- **A plan**: created and changed on its tab, as every record (farm/resources/harvest_plan.py:43-60). One saved for more fish
  or kilos than its unit is expected to hold has the words the person went on past in a critical entry: an edit's own, a new
  plan's beside its creation (farm/harvest/enough.py).
- **A target** (production plan): created and changed on its tab, as every record. The plans ahead and the feed plan
  are worked out on read and log nothing.

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 11-G1 | closed (audit of 2026-12) | **An overdue plan stays as it is until someone acts**: nothing says, beyond its row's status, that a transport planned five days ago never happened, and its fast is over once its day passed (the walk: on 15.12 TT-02 has a ration again). The walk found TT-02's plan of 10.12 overdue on 15.12 by reading the list. **Closed: Production › Overview says the plans whose day passed in one row of Needs attention (config/attention.py), with the way to them.** | farm/models/harvest.py:325-330 |
| 11-G2 | closed (audit of 2026-12) | **Recorded from an overdue plan, the dialog starts on the planned day, and a late harvest kept on it passes the fast check on feedings it cannot see.** The check runs on the form's day and counts from the latest feeding on or before it: a harvest planned for Monday that slips, its fish fed on Tuesday and Wednesday (the plan's fast is over, 11-G1), recorded on Thursday with the day the dialog offers, is booked as harvested fasted on Monday, and the book, the biomass and the reports all see Monday. The walk typed today over the 10.12 the transfer's dialog offered. **Closed: the harvest’s and the transfer’s dialog start on today, the planned day named beside it.** | farm/forms/stock.py:625-628; farm/handling/check.py:241-257; farm/feeding/read.py:926-928 |
| 11-G3 | low (the story stands in) | **Nothing asks about a harvest far under a harvest weight**: with no target set, 55 g salmon are harvested with no word; with one set, the production plan's target is not read by the harvest dialog. | farm/forms/stock.py:702-768; farm/models/harvest.py:194-197 |
| 11-G4 | **high**, **fixed in core-fixes-6** (decided by the coordinator, 2026-12-12; review 11-12a, Q1) | **A harvest for human consumption went ahead inside a medicine withdrawal on one tick.** Now the harvest says where the fish go (HarvestRecord.purpose, farm 0065: For food, Destroyed or Ensilage, not for food), a harvest for food inside a withdrawal (a known end or an unknown one) is refused whatever is ticked, naming the held batches and their ends, never the treatment, medicine or confidential work, and only a harvest not for food goes ahead, asked, ticked and logged critical. The walk is refused for food and records the 100 fish of TT-01 as destroyed (11.4). A live delivery keeps the owner's decision 12 (warned, ticked); a later write that puts a recorded harvest inside a withdrawal stays a warning. | farm/stock/services.py `refuse_food`; farm/forms/stock.py HarvestForm; farm/tests/test_food_harvest_refused.py |
| 11-G5 | closed (audit of 2026-12) | **Plan harvest offers the day the target is reached even inside a medicine withdrawal**: TT-01's row offers 23.12 while the bath holds the fish to 28.12 (harvest from 29.12); the row computes and shows the earliest suitable day but does not use it, nor does the expected-harvest fallback, and the plan form checks no withdrawal. TT-03's fish are at their target already, so its row offers today, 16.12: inside the florfenicol hold (harvest from 21.12) and with no fast (read, not asserted). A plan saved on the offered day starts a fast for a harvest that 11-G4 will refuse as food, and puts held fish into the planned-slaughter notice (12a); the row's withdrawal chip keeps it from being silent. Decided: offer the later of the target day and the earliest suitable day; with an unknown end offer no day and say why; say when the withdrawal is not checked; the plan form says when its day is inside a withdrawal. **Closed: Plan harvest offers the later of the target day (or the expected harvest) and the earliest suitable day, from Production plans and the batch plan; with an end not known no day; the plan form says, before and after it is saved, that its day is inside a withdrawal or that none is checked. A plan is never refused.** | farm/resources/harvest_plan.py:215-219, 246-247, 253-259; farm/harvest/lists.py:179-187; farm/models/harvest.py:337-361; farm/feeding/growth.py:274-277 |
| 11-G6 | closed (audit of 2026-12) | **The plan ahead keeps the fish a planned departure takes away**: only the expected mortality lowers the count, and a plan is read only as its fasting days. A planned harvest overstates the need: after 22.12 TT-01 is counted for 380 fish though 50 are planned to leave, 50/380 of its 3.8219 kg after that day, 0.5029 kg of the 5.0706 (the safe direction: feed ordered early). A planned transport never reaches its destination in the plan: the fish stay in their source unit, possibly on another feed's line, and a destination on another site (smolt to sea) has no need counted until the transfer is recorded: a late order (read, not run). Decided: the plan ahead and the feed plan stop counting fish planned to leave, and count them where they go. **Closed: an open plan’s fish leave the plan ahead at the end of its day, and a transport’s are fed where they go from the next day, on that site’s store (forecast.py `_Leaving`, `Forecast.departures`, `arrivals`); overdue, no number of fish or no destination: they stay counted, and the pages say so.** | farm/feeding/growth.py:214-251; farm/harvest/forecast.py:215-249; inventory/feed_plan.py:1-38; farm/forms/harvest.py:208-213 |
| 11-G7 | closed (audit), with one known limit | One rule for whom a day's feed went to (`farm/feeding/order.py`): first the fish there at the end of the day, up to their day's ration; what is above it was eaten by the fish that left the unit that day and goes with them. The 1000 fish of 100 g fed 1.5 kg before 900 were harvested leave the 100 at 101.425 g (was 114.25 g), and a tank fed and then emptied into another no longer offers the day's ration again there (farm/tests/test_fed_then_moved.py). **The limit**: a stock operation still has no time, so feed that fits the ration of the fish that stayed is counted theirs, as TT-01's 0.094 kg here (55.6071 g, where a meal shared by all 480 gives 55.5581 g: 0.09 %). Before: **within a day the stock's lines come before the day's meals in the estimate**: the projection credits a day's feedings at the end of the day, to the fish there then, after every stock line of the day; a stock operation has a date and no time, so it cannot know a harvest came after a meal. Fish that leave after a meal leave at the estimate before it, and the meal's growth goes to the fish that stay. TT-01's 100 harvested fish ate the 08:00 meal of 15.12 and left later that day; the 380 left are put at 55.6071 g, not 55.5581 g (core-fixes-5's numbers: 55.6320 against 55.5799 g before). Where the ration caps growth (a measured or a profile temperature) the fish left gain at most their own day's ration, and the board then shows the rest "over the ration" and leaves nothing for their day; at a stand-in temperature nothing caps it: 1000 fish at 100 g fed 1.5 kg and then 900 harvested leave the 100 at 114.25 g against 101.425 g, **12.6 % high**, read by the next days' rations until a weighing (the review's transcription, not run here). core-fixes-5 does not change it, so the split and its threshold count the fish at the start of the day and the estimate those at its end. No date-only rule is right both ways. Decided for core-fixes-6: give stock operations a time and credit in time order ("the truth is the time it happened"), or one stated default order; either way one rule for whom a day's feed went to. | farm/feeding/fold.py:217-236; farm/feeding/projection.py:14-24, 626-628 |
| 11-G8 | info (found by the plans walk, 11.3b; review 11-12a addendum, F1: restated) | **The feed plan is read with the Storage page's right, so a store worker without the production plans' right reads it**: the walk's operator is refused the production plans (403) and opens the feed plan (200). He is shown each batch eating a feed only as "unit · batch" with its kilos, its days and the day it is counted to (on the page of a feed at a site), and the notices that name it; never its fish, its weight or its target (FP1-7). The main rows are per site and feed, and the file has no batch column. Confidential work is sealed: a person's view is their own reading through the sealed managers, and the rest is one signed "Difference from confidential work" line. Said for the owner to see; no code. | inventory/views.py:590-591; inventory/feed_plan_page.py:37, 302-325; inventory/feed_plan.py:219-228; inventory/tests/test_feed_plan.py:542-556 |

## Bugs (sure of)

None found in this chapter's code.
