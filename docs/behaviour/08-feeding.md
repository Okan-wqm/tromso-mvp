# Chapter 8: feeding — records, meal board, rations, acknowledgements, the estimate between weighings

Part of the behaviour catalogue (owner, 2026-11-27). Every claim cites the file it was read from; a line number is that of
`main` 16656f18 (2026-12-07), so today the named function is further up or down. What the walk does is checked by it; the rest
is a reading of the code.
The end-to-end walk of this chapter is `FeedingStory.chapter_08` in `farm/tests/story_ch06_08.py`, run by
`farm/tests/test_e2e_ch06_08.py` after chapters 0-7.

Where the inputs come from:
- the tables a ration reads (protocols, assignments, temperature profiles, fasting rules) are chapter 6;
- the book of fish and biomass is chapter 7;
- the measured water temperature is chapter 9's water read.

## 8.1 Pages and actions

All in Operations › Feeding (config/navigation.py:110-114). Right: **Feeding records**.
- **Read** is the Meal board and Records.
- **Create** records a feeding or a meal.
- **Delete** voids one.
- There is no edit (config/access.py:42-45). Each view refuses what its buttons do not offer (farm/feeding/views.py:1-9).

| Page (address) | Actions | Code |
|---|---|---|
| Meal board (`/operations/feeding/board/`) | Today, on each site's clock, per unit with fish: the fish, their measured and estimated weight, the water temperature, the protocol and why (or why none), the band, SFR, ration, meals, feed and pellet, fed today, remaining, the next meal, and **Record meal** (the next meal filled in). Filters: site, department, system. | farm/feeding/views.py:250-303; farm/feeding/pages.py:167-226 |
| Feeding round (`/operations/feeding/board/round/`) | What was fed in the units of a site, a production department or a system: a row for the fish of each unit and one for the cleaner fish beside them, recorded together. The next meal is said, never filled in. | farm/feeding/feeding_round.py; farm/feeding/services.py `record_feeding_round` |
| Records (`/operations/feeding/`) | **List**: every feeding, with filters for site, unit, batch, feed, from/to and voided. **By unit and day**: the calculated ration against the feed given, the deviation, and the weighings' corrections; 7 days by default, at most 31 a page. | farm/feeding/views.py:116-241; pages.py:244-388 |
| Record feeding (`/operations/feeding/new/`, then `/operations/units/<unit>/feeding/`) | Choose a unit: those with fish, plus those whose fish left on a day that may still be dated. Then the dialog: date, feed, kilos, meals, time, feeder, notes, "fed to" (production or cleaner fish), and the high-rate box. | farm/feeding/views.py:328-427; farm/forms/feeding.py |
| Void (`/operations/feeding/void/<pk>/`) | Void with a reason. | farm/feeding/views.py:449-469; farm/feeding/services.py:147-163 |
| A unit's drawer (Production units) | Its feedings (the last 10), the ration and Record feeding. | farm/feeding/views.py:473-498; farm/stock/views.py:290-296 |

## 8.2 Rules

### A feeding record
- **What it is:** one unit, one day, one feed and its kilos. Optional: the time, meals (1–48), a feeder and notes
  (farm/models/feeding.py:36-79). Kilos run 0.001–100 000 (farm/models/feeding.py:15-16, 101-102). Several records a day are fine.
- **The batches fed are not stored.** The feed goes to the batches of its target in the unit at the start of the day,
  split by their book biomass then, or by the biomass at the end of the day when the unit was empty at its start
  (farm/feeding/fold.py:10-16; farm/feeding/read.py:7-8). So a backdated stock operation can never leave a stored batch
  wrong.
- **Fish of its target are required** at the start or the end of its day, else it is refused: "TT-01 holds no fish on
  …" or "… no cleaner fish …" (farm/feeding/services.py:70-75). A later stock operation that would leave a feeding
  without fish is refused in turn (chapter 7).
- **The feeding round** records many at once, each as its own dialog does: all or none, every refusal and question on its own row, a
  row without an amount or with 0 skipped. What is recorded of the day already stands in the row, and what came after the page was
  opened is asked about (farm/feeding/services.py `_not_as_shown`). It asks nothing of the store, as no feeding does.
- **Two people and one meal**: a unit's own dialog (Record meal, Record feeding, Enter again) says beside the amount what is recorded of
  the fish it feeds on its day, and asks the round's question when somebody recorded or voided one since it was opened; also when it
  was opened on an earlier day and is still dated that day. The tick is logged as critical ("Unusual figures confirmed"). Not shown
  nor asked: what the person may not read (farm/forms/feeding.py `say`, `answer`).
- **The feed must be active and not deleted** (farm/feeding/services.py:66-69). The feeds that suit the fish of the feeding's day are offered first. Another
  active feed gives a notice, not a refusal (farm/feeding/views.py:388-394).
- **The feeder must be equipment of the Feeding category on the unit's site** (farm/models/feeding.py:20-26, 116-119).
- **Confidential work**: a feeding or its void is refused to a person who may not read the unit's fish data (the
  stock's guard; chapter 12c) (farm/feeding/services.py:57, 100, 154; farm/stock/services.py:220-234).
- **Dates** follow the farm's rule: not in the future, at most the correction window back (farm/feeding/services.py:65;
  chapter 7). A time later than now on the unit's site's clock is refused, "The time cannot be in the future." (8-G5;
  in the hour the clocks go back the first of its two passes is asked, so a true feeding is taken).
- **Fed to:** the production fish or the cleaner fish beside them (D-1). Each feed goes only to its own fish
  (farm/models/feeding.py:29-33). Asked in a unit that holds cleaner fish or held them on a day that may still be dated; left
  empty it is the only fish there on the feeding's day, else what the feed suits, else it is asked (farm/forms/feeding.py
  `DaysFish`, `clean`).
- **The acknowledgement (owner decision Q-F5).** The day's feed of the target in the unit is checked, this feeding
  included. Above **the platform owner's limit** (Platform settings › Feeding, 10 % until they set
  another: `core.platform.feeding_ack_percent`) of the target's biomass estimated at the start of the day (8-G2,
  core-fixes-4, and REVIEW-1 of core-fixes-4 M1: each batch's fish the day's feed was given to, those of the start of the
  day, at its estimate after the day's measured points and before its feed; the estimate a threshold reads, whose growth
  never goes above the day's ration, REVIEW-06-08 M5, computed as the system: farm/feeding/read.py `threshold_of`,
  `ShareDay.capped_start_kg`), the box must be ticked. It is asked only after the guard of the record just written
  (REVIEW-2 H1): a feeding dated inside a confidential cell the person may not read, in a unit open today, is refused
  with nothing of that day's biomass. Its count of days fed outside the table takes in the feeding asked about, as its
  kilos do, and is the person's (REVIEW-2 M1 and M2, `counts_shown`). The record keeps `high_rate_ack` and the log shows it (farm/feeding/services.py `_high_rate`;
  farm/models/feeding.py:77-78). The unit is locked, so two feedings of one day take turns
  (farm/feeding/services.py:54, 130-135).
- **Medicated feed** goes through the withdrawal guard (chapter 10). Without an in-feed treatment covering the day, it
  gives a warning after saving (farm/feeding/services.py:114-115; farm/feeding/views.py:401-404).
- **A fasting day** (chapter 6) shows on the dialog. A day the fast covers whole never blocks a feeding: it is
  recorded, and the fish grow as on that day without the fast (farm/feeding/ration.py:610-611;
  farm/feeding/projection.py:491-497, 506). On the first day of a fast that starts inside it, a feeding of the
  fish the fast is of (the plan's batch: the production fish or the cleaner fish) needs its time, as the fast is counted from the last meal: "Record the time of the last meal:
  feeding must stop at [the start]." (farm/feeding/services.py:88-90; farm/handling/fasting.py:536-546, 650-654). Before
  the start the dialog says until when (farm/feeding/views.py:358-364). A feeding of those fish after the fast
  began is kept, with a warning of how short the fast now is, from their last feeding: "This feeding is after the fast
  began (…): the fish fast … before …, and the rule asks for …" (farm/feeding/views.py:395-400;
  farm/handling/fasting.py:455-467, 640-647). Not walked.
- **Void:** a reason, within the window, through the withdrawal guard. It moves no fish (farm/feeding/services.py:147-163).

### The ration (the meal board's)
Computed on read, never stored (farm/feeding/ration.py:1-36).
- The table: the assignment that wins (chapter 6).
- The band at the fish's **estimated** average (owner decision Q7).
- The temperature, by one rule (farm/feeding/temperature.py:1-28):
  1. the unit's own newest fresh value (Water freshness, 24 h unless changed), else the nearest system's;
  2. with nothing fresh, the newest of all, saying "Based on the temperature from … (5 days old)"
     (farm/feeding/temperature.py:57-74); older than the platform owner's limit (48 h unless changed) it gives way to the
     temperature profile in force, when there is one, and the pages say so (8-G10); without a profile it stays, **however old**
     (owner amendment A11);
  3. with none ever recorded, the temperature profile in force at the fish's weight;
  4. else the species' optimum;
  5. else the platform's default, said: "no temperature measured: ration at 10.0 °C, the default setting — record a
     temperature" (farm/feeding/ration.py:377-386).
- The SFR between columns, and between bands when the rule is smooth (chapter 6).
- **R = projected biomass × SFR / 100** kg a day, a meal = R / meals (farm/feeding/ration.py:23-26, 407-409).
- No ration, with its reason, when there is (farm/feeding/ration.py:411-449):
  - no protocol, or the unit's row is for another species;
  - a weight outside the bands;
  - a temperature outside the table;
  - a day a fast covers whole (farm/feeding/ration.py:610-616). The first day of a fast that starts inside it has a
    ration: the share of the day before the start, in real hours, with the band's meals each that much smaller
    (farm/feeding/ration.py:23-26, 398-409).
- Cleaner fish without a table of their own beside production fish have no ration and **no warning** (farm/feeding/ration.py:7-11, 584-587).

### The estimate between weighings (owner requirement 2)
Kept by the feeding walk and never written back. FCR and the feed rate read the measured book; density, capacity (7-G12), the
acknowledgement and the size check read the threshold's estimate, the same walk with no growth above the day's ration at any temperature,
a stand-in's included (REVIEW-06-08 M5: farm/feeding/projection.py `Track.capped`, `ShareDay.capped_start_g`), so feed
can never raise the biomass it is rationed or questioned on (FP-01) (farm/feeding/projection.py:1-7).
- **Restart points.** It restarts at every measured point: a stocking, a weighing, a grading's remainder, fish graded
  in (farm/feeding/projection.py:12-13).
- **Fish leaving or moving.** Fish that leave take the estimate's own average. Whose the day's feed was is one rule
  (farm/feeding/order.py: 11-G7): first the fish there at the end of the day, up to their ration; what is above it was eaten by
  those that left the unit that day, up to theirs, and goes with them; the dead, the culled and the missing are gone before the
  meals. What it cannot see: half a ration fed and then half the fish moved reads as fed to those that stayed. A plain transfer carries its estimated
  grams and its measured day (farm/feeding/projection.py:14-16).
- **Growth.** After each feeding, in the day's order (the time, then the order of entry; an untimed record last:
  farm/feeding/read.py:104-106), the batch gains its part × (1 − uneaten) ÷ expected FCR, both read at its estimate then
  (farm/feeding/projection.py:17-20, 491-554). A fast never changes what the fish grew from what they ate: the feed is credited by the day without its fast
  (farm/feeding/projection.py:491-497, 506).
- **The cap (owner decision Q4).** **Only up to the day's calculated ration.** Feed above it is "over the ration", not
  growth. The cap holds only when the ration is read at a measured temperature or a profile's: at a stand-in, all feed
  counts (farm/feeding/ration.py `Basis.credit_sfr_pct`). Outside the table, at a measured or a profile's temperature,
  the cap is the ration of the table's nearest column (8-G1, the owner's decision of 2026-12-06, built in core-fixes-4:
  `Table.nearest_sfr`), and every page that shows the feeding and its growth says "Fed outside the table" (the meal
  board, the drawer, Records and its days, the growth plan, the batch plan, Production plans, the monitoring card, and
  the feed plan and its page of a feed at a site, in a notice naming each batch planned from such an estimate).
- **The calculated ration of a day:**
  - each recorded meal counts R ÷ M at the estimate before it (a record's meals, or 1 when it says none), up to the whole
    day;
  - the share of the day still to come (1 less 1 ÷ M a meal given, whatever band the fish were in then) counts at the
    current R (farm/feeding/projection.py `_Credit`, `ShareDay.to_come`); a fast that has begun ends what is left, never the
    calculated ration;
  - what its fish ate in another unit before they were moved here counts as given, and is said beside it;
  - the next meal is R ÷ M at the current estimate;
  - left = max(0, calculated − fed) (farm/feeding/projection.py:299-312);
  - over = fed − credited (farm/feeding/projection.py:327-329);
  - deviation = fed − calculated, and in % of calculated (farm/feeding/projection.py:481-488).
- **Not modelled.** A feeding of fish with no expected FCR (no protocol, outside the bands) adds nothing and is counted
  as a "blind" day; the pages say the estimate is incomplete, how many days and which. There is never a default FCR (farm/feeding/projection.py:27-28, 509-511).
- **A day without a feeding** adds nothing. Only the plan ahead counts a ration as given (farm/feeding/projection.py:25-26).
- **A weighing is a correction point.** The walk keeps:
  - the estimate and the measured value;
  - the days between them;
  - the realised bFCR since the previous point;
  - the expected FCR of the feed given meanwhile (Σ feed ÷ Σ expected growth)

  (farm/feeding/projection.py:44-47). These are shown on Records by day (farm/feeding/pages.py:304-307).

### FCR, feed rate and last fed
Computed on read (farm/feeding/read.py:1-26).
- **The FCR window** runs from a stay's first measured point i to its last weighing j (or the harvest that closed it).
- **Within the window:**
  - F = the feed of days i ≤ d < j (j included for a harvest);
  - G = B_j − B_i + removed − added;
  - economic gain = G − the lost fish (dead or culled, at their weighed kilos when weighed, else at the book's grams;
    escaped or unaccounted; and those of a harvest that was destroyed or sent to ensilage, at its weighed kilos).
- **The two FCRs:** bFCR = ΣF / ΣG and eFCR = ΣF / Σ economic gain. They are shown only when F > 0 and the gain > 0.
- **Feed rate** (SFR) = 100 × the feed of the last 7 days with fish ÷ the sum of B on those days. B does not grow
  between weighings, so it reads high as the last weighing ages, and the page says so.
- **A unit's figures** are its production fish's, and its cleaner fish's when they are alone in it (`read.own_shares`).
- **Last fed** = the latest live record of the unit's current stay. A record with no time counts from the end of its
  day (farm/feeding/read.py:727-748).

## 8.3 What the story walks (FeedingStory.chapter_08, numbers by hand)

On Tuesday 08.12, on the fish chapter 7 left (B-2026-001: TT-01 480 fish at 55 g measured by the grading, 26.4 kg;
TT-02 300 at 60 g, 18 kg; TT-03 200 at 75 g, 15 kg), with chapter 6's protocol (smooth; bands 50–100 g FCR 1.00 and
100–200 g; SFR 1.2 / 1.6 % at 8 / 12 °C in the first) and profile (50 g → 10 °C, 150 g → 14 °C) on TT-01:

- **The most specific row wins**: the protocol assigned to the whole batch from today feeds TT-02 and TT-03 (scope
  "batch"); TT-01 keeps its own unit's row (scope "unit").
- **TT-01's ration at the profile's temperature** (no water measured): 10 + (14 − 10) × (55 − 50) ÷ (150 − 50) = 10.2 °C;
  55 g is below the first band's middle (75 g), so the smooth table reads that band; SFR 1.2 + (1.6 − 1.2) × (10.2 − 8)
  ÷ (12 − 8) = 1.42 %; ration 26.4 × 1.42 ÷ 100 = **0.37488 kg**, 4 meals of **0.09372 kg**.
- **TT-02's ration at a stand-in**: no profile and no water there, so the species' optimum (12 °C, chapter 4): SFR 1.6 %,
  18 × 1.6 ÷ 100 = **0.288 kg**, 4 meals of 0.072 kg.
- **Record meal from the board**, by the operator: the dialog is filled with the next meal rounded to the gram (0.094 kg),
  one meal, the band's feed; credited in full (under the day's ration), the fish grow 0.094 × (1 − 5 % uneaten) ÷ 1.00 =
  0.0893 kg: the estimate is (26 400 + 89.3) ÷ 480 = **55.18604 g**.
- **The high-rate box**: 3 kg more on TT-01 the same day is asked first and not saved: 3.094 kg against the 26.4 kg
  estimated at the start of the day (8-G2; here the same as the book, the grading's remainder, nothing fed since until
  today), "… is 11.7 % of the 26.4 kg estimated in TT-01 at the start of that day …".
- **The store's draw** (the promise of chapter 5): North's TG-3 is drawn from the lot with the earliest expiry among those
  not expired, L-2612 in the silo (20.12.2026), not the expired L-2599 nor L-2611 (2027); North holds 2090 − 0.094 =
  **2089.906 kg**, fed this week 0.094 kg, first fed there today, so days of cover 2089.906 ÷ (0.094 ÷ 1) = **22 233.0**; L-2612's trace shows the
  0.094 kg fed from TSI-1 on 08.12.
- **A fast's first day** (the owner's decision of 2026-12-06): a transport of TT-02's fish to TT-03 planned on 10.12 under
  the salmon's 36 h rule starts its fast at 08.12 12:00; on 08.12 the board says "Feed until 12:00" and TT-02's ration is
  12 of 24 hours of 0.288 kg = **0.144 kg**. Record meal fills in 0.144 ÷ 4 = **0.036 kg**, timed now (08:00); sent
  without its time it is refused ("Record the time of the last meal: feeding must stop at 12:00.", 422, nothing kept),
  and timed 08:00 it is taken.
- **Not walked**: a measured water temperature (chapter 9), a ration outside the table (too cold or too hot: 8-G1, built
  in core-fixes-4 and held by farm/tests/test_fed_outside_table.py), the weighing that corrects the estimate and the realised FCR, Records by unit and day with its deviation,
  "blind" days, two batches in one unit, a medicated feed (chapter 10), a feeder, a void, a feeding refused for want of
  fish, the never-delivered feed's warning (chapter 5's overview: a feed fed and never delivered; TG-3 is delivered), a
  feeding after a fast began and its warning, and two of chapter 5's promises: feed beyond the book (more than the
  store holds) and a draw from an expired lot (taken last, and marked) (inventory/fold.py:297-359; held by
  inventory/tests only).


## 8.4 What it logs

- **A feeding:** created, with unit, date, time, feed, fed to, kilos, meals, feeder, notes, and `high_rate_ack` when
  ticked. The label is "Feeding · TF-01 · 2026-11-23 · 0.3 kg · TG-4", in English (farm/feeding/services.py:28-36,
  93-95).
- **A void:** "Voided", with the reason (farm/stock/services.py:942-948).
- Nothing about rations or estimates is logged, because nothing about them is stored.

## 8.5 Both looks, three languages, empty states

Walked (`test_both_looks_and_three_languages`): the meal board in the classic look and the new one, in English, Norwegian and
Turkish, says TT-02's fast that starts at 12:00 ("Feed until 12:00", "Fôr til kl. 12:00", "Yemleme bitişi: 12:00") with the
menu's words. Not walked: a stock or feeding dialog through `?ui=next`, a phone's width.

- **New look:**
  - the Meal board, Records (list and by day) and the choose-unit list are the shared list page with the props of
    farm/feeding/pages.py (farm/feeding/views.py:63-69);
  - the feeding dialog and its void are the record-form island (core/dialogs.py; farm/dialogs.py: feeding, feeding
    void);
  - the walk should record a meal through the board in both looks and check the props' next meal against the hand
    numbers.
- **Every page that shows a ration says its temperature and source**, held by farm/tests/test_ration_source_said.py
  (farm/feeding/ration.py:349-370).
- **Words to check in nb and tr:**
  - the high-rate refusal;
  - the no-ration reasons;
  - the stand-in warning;
  - "Based on the temperature from …";
  - the fasting sentence.

## 8.6 Tests that hold the chapter today

- farm/tests/test_feeding.py, test_feeding_pages_next.py, test_growth.py, test_growth_today.py;
- test_cleaner_ration.py, test_meal_pips.py, test_ration_source_said.py;
- test_migration_feeding_acknowledgement.py;
- test_fed_then_moved.py (whose a day's feed was), test_feed_conversion_wasted.py, test_fast_of_cleaner_fish.py,
  test_feeding_of_its_day.py, test_feeding_said.py;
- the projection's tests (grep `Projector` in farm/tests).

The end-to-end walk: farm/tests/test_e2e_ch06_08.py (FeedingStory.chapter_08).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 8-G1 | closed (core-fixes-4; red in run 48843527281): the owner, 2026-12-06: feed outside the temperature table counts as growth at the nearest column of the table, shown as "Fed outside the table" | Before core-fixes-4: **Feed given on a day with no ration is all credited as growth.** On a fasting day this is settled: the feed grows the fish as on that day without the fast, capped by that day's ration (farm/feeding/ration.py:527-528; farm/feeding/projection.py:267-273, 281). The open question is the temperature outside the table (too cold or too hot), measured. The cap of Q4 needs a ration to cap at (`has_ration`, farm/feeding/projection.py:288), so in water too cold for the table every kilo recorded counts at the band's FCR. Yet a cell of SFR 0 % ("do not feed at this temperature") caps growth at 0. A cold week thus inflates the estimate, and with it the next days' rations, until the next weighing. Decided (feed outside the table counts at the nearest row, shown as "fed outside the table"), being built in core-fixes-4; the walk does not pin today's behaviour. | farm/feeding/projection.py:281-295; farm/feeding/ration.py:281-290, 536-538 |
| 8-G2 | closed (core-fixes-4; red in run 48843527281); a weighing day in round 2 (run 48850417165): the 10 % acknowledgement reads the estimated biomass, capped by the ration (REVIEW-06-08 M5) | Before core-fixes-4: **The 10 % acknowledgement is measured against the book biomass**, which does not grow between weighings. A month after a weighing a normal ration can read above 10 % for fry or fast growers, so the box gets ticked by habit and stops meaning anything. Decided (the estimated current biomass), being built in core-fixes-4. **A caution for the build** (review 06-08, M5): at a stand-in temperature the estimate credits feed above the ration, so an acknowledgement read on it lets feed and threshold rise together (1.095⁷ = 1.89× in a week at just under 10 % a day, against 1.665× on the book); the estimate it reads should credit no growth above the day's ration at any temperature, or keep the book where the ration was read at a stand-in. | farm/feeding/services.py:77-91; farm/feeding/ration.py:285-290 |
| 8-G3 | low-medium | **A medicated feeding with no treatment covering it only warns after saving.** The fish's withdrawal is "unknown" until someone records the treatment. A withdrawal warns at the harvest and stores the acknowledgement; it blocks no handling action but a harvest for food (11-G4). Chapter 10 walks it. | farm/feeding/views.py:392-395 |
| 8-G4 | closed (core-fixes-5; red in run 48846663980) | Before core-fixes-5: **the board told the next shift to feed again, or to stop early**: its "N kg left" and next meal were the meals left × a meal, never the kilos fed against the ration. Now one rule: left is the calculated ration less the feed recorded that day, never below 0, nothing once the day's feeding has stopped (`left_kg`); the next meal is the band's meal at the estimate now, never more than what is left, none when nothing is (`next_meal_kg`). Less than a gram is nothing (`RESOLUTION_KG`); with nothing left the board says "ration given". The board, Record meal, the drawer, the cards and the plan from today read it (tests: farm/tests/test_left_today.py). | farm/feeding/projection.py `ShareDay.left_kg`, `next_meal_kg`, `RESOLUTION_KG` |
| 8-G5 | closed (audit) | Now refused by the service, on the clock of the unit's site (`farm/feeding/services.py` `_check_time`; farm/tests/test_feeding_of_its_day.py). Before: **a feeding today could carry a time later than now** (no check in the form or the service). Its moment then counts as the last feeding, so the fast before a harvest is understated, which is safe. But the board's order of meals and "fed today" include a meal not given yet. | farm/forms/feeding.py:59-66; farm/feeding/services.py:43-76 |
| 8-G6 | low | **The estimate is never shown as a number with its age on the Records list**, only on the board and by day. A unit's drawer shows the ration but not how old the measured point is. | farm/feeding/views.py:439-464 |
| 8-G7 | closed (audit) | The first three are now dated, "(01.12.2026, 02.12.2026, 03.12.2026 and 2 more)", wherever their count may be read (`projection.blind_said`). Before: **"Blind" feeding days** (no protocol or outside the bands) are counted, "Estimate incomplete: N feeding days without an expected FCR" (farm/feeding/pages.py:119-123), but not dated on the pages. A farmer cannot see which days made the estimate incomplete. | farm/feeding/projection.py:509-511 |
| 8-G8 | info | The feed rate (SFR) shown reads high as the last weighing ages (said on the page). The walk should hold that it is the book's, not the estimate's. | farm/feeding/read.py:17-20 |
| 8-G9 | closed (core-fixes-5) | Before core-fixes-5: **an untimed feeding entered before a plan existed kept the fast short, and nothing asked for its time.** Now an untimed feeding counts from the end of its day everywhere; entered after the plan, its time is asked (the first-day rule); entered before it, the plan says what it does to the fast and what to do ("The feeding of 02.12.2026 has no time: it counts from the end of its day, so the fish fast 24.0 h before 04.12.2026, and the rule asks for 36 h. Void it and enter it again with the time of its last meal."), on the meal board, in the plans list and in every fast's reason. | farm/handling/fasting.py `Fast.untimed_said`, `read_untimed` |
| 8-G10 | closed (core-fixes-5; owner amendment A11 narrowed, the owner's question answered by the coordinator) | Before core-fixes-5: **a stale measured temperature always beat a temperature profile**, however old. Now a measured temperature older than the platform owner's limit (Platform settings › Plans, `ration_temperature_max_age_hours`, 48 h until they set another; "older than": exactly 48 h still counts) gives way to the temperature profile in force, and the pages say so ("at 12.0 °C, temperature profile Hall A; the measured 10.0 °C of … is older than 48 h"); the Water column keeps the measured value, stale. Without a profile the measured value stays, however old, never a stand-in. A past day is read under the rule at its own end. Chapter 9 walks it (9.7). | farm/feeding/ration.py `Policy.basis`; farm/tests/test_stale_temperature.py |

## Bugs (sure of)

- None open: 8-G4 (the board's "left" and next meal against the owner's "left") was closed by core-fixes-5.

8-G1 was a rule question (Q4 with no ration) rather than a fault; the owner decided it on 2026-12-06, and core-fixes-4
built it. Chapter 6's 6-B1 (wall-clock fasting hours across summer time) reached the meal
board through `fasting_on`; core-fixes-2 fixed it on main: fasts are counted in real hours (farm/handling/fasting.py:626-627,
512-516).
