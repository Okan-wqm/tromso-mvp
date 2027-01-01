# Chapter 9: water chemistry — samples, rounds, voids, the values judged, freshness, the ration's temperature

Part of the behaviour catalogue (owner, 2026-11-27). Every claim cites the file it was read from; a line number is that of
`main` 014a9424 (December 2026), so today the named function is further up or down. The end-to-end walk of this chapter is `WaterHealthStory.chapter_09` in `farm/tests/story_ch09_10.py`, run by
`farm/tests/test_e2e_ch09_10.py` after chapters 0-8.

The catalogue's plan gives chapter 9 "water, sensors and alarms" (BEHAVIOUR-CATALOGUE.md). This chapter is the water a
person measures and what the pages make of it. **Out of scope here, for a chapter of their own:**
- the sensors (live ingest, channels, probe days and their closing), except where a ration or a degree-day reads them;
- the alarms (rules, routing, delivery) and the monitoring cards;
- the calculator's chemistry (the Water Quality Management Chart, the dosing recipes, the simulator), held by
  farm/tests and chemcore's own tests; it stores nothing (farm/water/views.py:383-394).

Where the inputs come from:
- the sampling points of every unit, loop and piece of equipment are chapter 2's;
- the water limits per species and how long a value counts as fresh are chapter 4's;
- the fish (which species, in which unit, on which day) are chapter 7's; the ration is chapter 8's.

## 9.1 Pages and actions

All under Operations › Water chemistry (config/navigation.py:102). Right: **Water chemistry** (config/access.py:53-55):
- **Read** is the page, a unit's water in its drawer, Tank › Water and the charts.
- **Create** records a sample or a round.
- **Delete** voids a sample. Samples are never edited: a correction is a void and a new entry.

The buttons a person cannot use are not shown, and the views refuse them too (farm/water/views.py:12-15).

| Page or dialog | What it does | Where |
|---|---|---|
| Water chemistry (`/operations/water/`) | **Latest**: one row per unit's middle point (a unit without one is a row of its own that says so), and the other points of an owner with a sample in the last 30 days; each value judged, and the critical and warning points counted. Filters by site and by the point's status (critical, warning). **History** (`?view=history`, or an owner or a point in the address): the samples of 30 days back by default, at most 366 (the page says when it cut), 50 a page, each judged; "alerts only" judges the whole span first. | farm/water/views.py:150-170, 181-228, 235-278; farm/water/views.py:51-54; farm/water/read.py:98 |
| Record water sample (`/operations/water/record/`) | One sample at one point. Opened from a unit, a loop or a piece of equipment it offers that owner's active points, the middle one chosen; opened from nothing, every active point grouped by owner. The time defaults to now on the site's clock, to the minute; each value's help shows the fish's limits there. | farm/water/views.py:751-778; farm/forms/water.py:251-317, 100-102 |
| Water round (`/operations/water/round/`) | The middle points of a site's units and loops (a production department or a system narrows it), one row each, at one time and from one source; other kinds of point and the equipment's when asked. The columns default to the morning round's: temperature, oxygen in mg/L and in %. Empty rows are skipped; the rest are recorded together or not at all. | farm/water/views.py `record_round`; farm/forms/water.py `RoundScopeForm`, `RoundForm`, `RoundRowForm`; what every round shares: farm/rounds.py, farm/forms/rounds.py, templates/farm/round.html |
| Temperature days (`/operations/water/temperature-days/`) | The days closed with a probe's temperature for the withdrawals' degree-days, newest first: the place, the day's figure, who closed or corrected it; filters, 50 a page. A catch-up of the closing under way is said above the list: since when, and how many days it has left. | Water chemistry: Read; farm/water/days_page.py |
| Work out a temperature day again (`/operations/water/temperature-days/<pk>/again/`) | Voids one closed day, with a reason, and works it out again from the sensor's stored readings, by the sensor's place and range as they are set now; the withdrawal question is asked before anything is written. Without a reading there now, the day is voided and not replaced. | Water chemistry: Void; farm/water/days_page.py `work_out_again`; farm/water/services.py `correct_probe_day` |
| Void water sample (`/operations/water/void/<pk>/`) | Voids a sample with a reason. The history offers it only for a sample inside the window. | farm/water/views.py:848-867, 267-271 |
| Tank › Water (`/operations/units/<pk>/water/`) | New look only: every parameter on one time axis, sensors and samples together, the fish's limits as bands, the NH₃-N per sample, gaps and events. In the classic look the address redirects to the unit's history on Water chemistry. | farm/water/views.py:708-723 |
| System › Water (`/operations/systems/<pk>/water/`) | The same for a recirculating system, each of its points side by side, loop first. Classic: its history. | farm/water/system_page.py:1-6, 21-30 |
| A unit's chart (`/operations/water/units/<pk>/chart/`) | The Deffeyes chart of its water for the monitoring cards' window. A system's is in the calculator, its loop chosen under "Values from", and over a time on System › Water. | farm/water/views.py `unit_chart` |
| A unit's drawer, Water section (Production units) | The latest value of each parameter of its middle point with age, status and limits, Record water sample and the history. Nothing without the right. | farm/water/views.py:893-907 |
| Calculator (`/operations/water/calculator/`) | A water's values in, the chemistry out; nothing stored. Not catalogued here (above). | farm/water/views.py:383-418 |

## 9.2 Rules and computed numbers

### A sample
- **The one write path.** Every sample and every void is written in farm/water/services.py, in one transaction; the
  forms call it and the views show its refusals on the field they concern (farm/water/services.py:1-19).
- **Where.** At a sampling point: a place on a unit, a loop or a piece of equipment. The point and its owner are locked;
  a deleted point or owner, or an inactive point, takes no sample (farm/water/services.py:102-124).
- **When.** Not in the future, and at most the correction window back on the clock of the point's site: the rule of
  every daily record (farm/water/services.py:73-79; farm/stock/dates.py). The time is typed on the site's clock, never
  the browser's (farm/forms/water.py:77-88; farm/forms/water.py:302-306).
- **What.** At least one value ("Enter at least one value.") (farm/forms/water.py:307-308;
  farm/water/services.py:300-301). Each value inside its parameter's plausible range and at its precision: the form's
  fields check both (Django's own words), the service again ("Between -3 and 40: check the value.", "At most 2
  decimals.") for the doors that are not a form, and the database a third time (farm/forms/water.py:113-117;
  farm/water/services.py:89-99; farm/water/parameters.py:7-9).
- **The parameters** are a fixed list in code, each with one unit and one basis (nitrogen always as N): temperature
  (−3 to 40 °C, 1 decimal), dissolved oxygen (0-50 mg/L, 2), oxygen saturation (0-400 %, 1), pH on the NBS scale (2-12,
  2), alkalinity, hardness, CO₂, TAN, nitrite-N, nitrate-N, total gas pressure, salinity, conductivity at 25 °C,
  turbidity and phosphate as P (farm/water/parameters.py:1-12, 78-127).
- **The oxygen's basis.** An oxygen in one unit is worked out in the other with the point's temperature and salinity,
  fresh at the sample's time: the sample's own, else the latest at the point. A salinity is fresh water's 0 where every
  unit of the water is fresh water and no salt was added; else none is assumed. When the form is sent without what it
  needs, the field is asked for ("Needed with the oxygen: …"), and the basis found is stored with the sample
  (farm/water/services.py:190-213; farm/water/read.py:274-283, 2850-2890). When the sample a basis came from is voided,
  the oxygen is worked out again with what is fresh there at its own time and says so; with nothing found it is never OK
  (WAT-1, 27.12.2026; before, the voided value went on judging it). The void page names the oxygens it touches.
- **A pH on another scale** is stored on the NBS scale with what was measured beside it; **a phosphate typed as PO₄** is
  stored as P with what was typed (farm/water/services.py:135-196; farm/water/parameters.py:164-203). Not walked.
- **A form sent twice** records once (its token) (farm/water/services.py:295-298).
- **Through the withdrawal guard.** A temperature changes the degree-days a medicine's withdrawal counts, so a sample,
  a round and a void go through it (chapter 10) (farm/water/services.py:312-314, 376-379, 408).

### A round
- The rows with no value are skipped; with none left: "Enter at least one value." A point is listed once; at most 200
  rows. The time is checked for every point; every row's values are checked before anything is written, each refusal
  on its row and parameter (farm/water/services.py:323-379; farm/water/services.py:63).

### A void
- A reason ("Say why it is voided."), never twice, never for a sample older than the window; the sample stops counting
  and stays in the history (farm/water/services.py:382-408). It is the water's own void, not the shared one of the daily
  records (farm/stock/services.py, `voided`).
- Samples are never edited, with one exception: after a formula change the NBS pH of a pH measured on another scale is
  worked out again from what was measured (`manage.py rederive_ph`), each rewrite logged (farm/water/services.py:13-16).

### A value judged
- **On read, never stored**: a limit changed today judges every sample again at once (farm/water/evaluate.py:1-5).
- **The limit row** is per species, parameter and water type; the row for the unit's water type wins over the row for
  any water. Inside the warning bounds is OK, between the warning and the critical bounds a warning, beyond the
  critical bounds critical; a value equal to a bound is in the inner band (farm/water/evaluate.py:7-10, 57-67).
- **Every species** the value concerns (the fish in its unit that day) judges it; the worst wins. No fish, or no limit
  for their species: "No limit" (farm/water/evaluate.py:11-13).
- **A value older than its freshness is stale**, shown with its age, never OK (farm/water/evaluate.py:14-16). How long
  a value counts is the farm's reference data, one row per parameter (chapter 4) (farm/water/freshness.py:1-10). The
  worked-out NH₃-N and NH₄-N are never fresher than their oldest input; the oxygen worked out in its other unit keeps its
  own row's hours (9-G5) (farm/water/freshness.py:9-10; farm/water/read.py:993-1002).
- **A unit that holds fish with no fresh oxygen is critical** (owner decision of 2026-11-23): "Dissolved oxygen (mg/L
  O₂): no recent data", with the age when it had one. Counted in the point's status, on every page and in the alarms. A
  unit without fish stays "no recent data", never red (farm/water/read.py:1036-1047, 2832-2847;
  farm/water/messages.py:526-534).
- **Which worked-out value stands for a point and a place** (NH₃-N, NH₄-N: the newest fresh evidence, values of the
  same minute, a late result, a stale value held) is one pure judge (farm/water/judge.py:1-37); a measured value is
  chosen by the water's one rule (`read.choose`, owner rule A9). Not walked. Of two samples of one minute at
  one point the newest entered is shown and the worst of them decides the status, in any order of entry (UI-V1,
  27.12.2026: `read.worst_of_minute`; before, the later entry hid a critical one).
- **Worked out on read, never stored**: the un-ionised ammonia NH₃-N (which takes limits) and NH₄-N, from the TAN, pH,
  temperature and salinity of the same sample (farm/water/parameters.py:129-150). Not walked.
- The page counts the critical and the warning **points** (farm/water/views.py:223-227).

### The temperature a ration is read at
- From the unit's own-water points first, then its system's loop, then the loops of the systems that system is nested
  in; sensors and samples together (farm/feeding/temperature.py:1-14).
- **The newest fresh value wins.** With nothing fresh, the newest of all (owner amendment A11), and
  the board says so: "Based on the temperature from 09.12.2026 08:00 (2 days old)" (farm/feeding/temperature.py:15-17,
  53-65, 90-107). Past the platform owner's limit (48 hours: Platform settings) a temperature profile in force for the
  fish gives the ration instead, said with why: "at 10.2 °C, temperature profile Test salmon water; the measured 11.0 °C
  of 09.12.2026 08:00 is older than 48 h" (8-G10, core-fixes-5); without a profile the old value stays.
- **Nothing ever recorded**: the temperature profile in force, else a stand-in, named (farm/feeding/temperature.py:22-25).
- The board says the temperature and its source: "at 11.0 °C, measured", "…, temperature profile …", "…, species
  optimum" (farm/feeding/ration.py:349-370). A ration read at a measured temperature or a profile's caps growth; one at
  a stand-in does not (chapter 8) (farm/feeding/ration.py:299-310).

### Degree-days (read by chapters 6 and 10)
- A unit's day is the **lowest** of everything measured that day at its own points, else at its system's: closed probe
  days and the mean of the day's samples (farm/water/degree_days.py:7-18).
- A past day with nothing measured counts at **the species' assumed water temperature**, never above the coldest
  daily mean of the 7 days before the gap (and the first day measured after it); 0 °C when the species has none
  (farm/water/degree_days.py:24-31).
- A batch in several units takes the lowest unit's, and a unit nothing was measured in that day is one of them: it counts
  at the assumed temperature under its own cap too, or at 0 °C, and the text says so (WAT-3, 27.12.2026: before, it was
  left out, and an end could come too early).
- A daily mean of 0 °C or below adds nothing; every sum says its sources (farm/water/degree_days.py:33-38). Walked
  in chapter 10: past days at the assumed temperature, under the cap, and days ahead projected.

## 9.3 What the story walks (WaterHealthStory.chapter_09, numbers by hand)

The state chapters 0-8 leave: TT-01 with 480 salmon at an estimated 55.18604 g (its temperature profile 10 °C at 50 g, 14
°C at 150 g), TT-02 with 300 fasting for a transport on 10.12, TT-03 with 200 at 75 g, lumpfish in the sea cage TC-01;
the salmon's oxygen limits (critical below 5, warning below 7 mg/L) and an oxygen fresh for 12 hours (chapter 4).

- **Nothing measured** (Wednesday 09.12, 08:00 in Oslo): four points critical, the four units with fish and no fresh
  oxygen (TT-01, TT-02, TT-03, TC-01). TT-01's ration reads its profile at 55.18604 g: 10 + 4 × 5.18604 ÷ 100 =
  **10.2 °C**; TT-03's the salmon's optimum, a stand-in: 15 kg × 1.6 % = **0.240 kg**.
- **A sample at TT-01's middle point**, from the unit's address, the time filled in as 08:00. Refused first, nothing
  written: no value ("Enter at least one value."); 41 °C; an oxygen of 6.505; 09:00 ("The time cannot be in the
  future."); 24.10, 46 days back ("Samples can be dated at most 45 days back. …"). Then 11.0 °C and 6.50 mg/L, taken;
  the log keeps the time on the site's clock and the two values.
- **Judged**: 6.50 is a warning (three critical, one warning). TT-01's ration now reads 11.0 °C, measured: SFR 1.2 + 0.4
  × 3 ÷ 4 = 1.5 %, 26.4893 kg × 1.5 % = **0.3973395 kg**, 4 meals of **0.099334875 kg**; the temperature fresh.
- **The hall's round**: TT-02 10.5 °C and 7.20 mg/L (OK), TT-03 10.8 °C and 4.80 mg/L (critical); the empty rows
  skipped, three samples in all; two critical (TT-03, TC-01), one warning. TT-03's ration reads 10.8 °C: SFR 1.48 %, 15 kg × 1.48 % =
  **0.222 kg**.
- **A void and its correction**: TT-03's 4.80, typed for 8.40, voided (a reason asked first), the log keeps the
  reason; 8.40 recorded again. One critical (TC-01, silent), one warning.
- **TT-01's water history**: its Tank › Water address redirects, in the classic look, to its history on Water
  chemistry (asserted), which shows the 6.50.
- **Rights**: the operator's role of chapter 7 does not reach the page (403).
- **Two days later** (Friday 11.12): TT-01's 11.0 °C is past the platform's 48 hours, so its temperature profile gives
  the ration again (8-G10, core-fixes-5): **0.3763452 kg** at 10.2 °C (nothing fed since), said "at 10.2 °C, temperature
  profile Test salmon water; the measured 11.0 °C of 09.12.2026 08:00 is older than 48 h", and the Water column says
  "Based on the temperature from 09.12.2026 08:00 (2 days old)". The oxygen is two days old too, past its
  12 hours (and the worked-out %'s 24): the four units with fish are critical again, TT-01 saying "Dissolved oxygen
  (mg/L O₂): no recent data, 2 days old".
- **Both looks and three languages**: after chapter 10, the meal board's stale-temperature words (six days old) in
  English, Norwegian and Turkish, in the classic look and the new one, and Water chemistry drawn with TT-01 on it (the
  looks test of farm/tests/test_e2e_ch09_10.py).
- **Not walked**: a pH on another scale, a phosphate as PO₄, a salinity asked with an oxygen, NH₃-N and its limits, the
  history page's filters and "alerts only", the drawer's Water section, Tank › Water in the new look and the
  charts, a form sent twice, a void past the window, a point made inactive, the withdrawal guard on a water sample (no
  withdrawal was in force in this chapter), the sensors, the alarms, the calculator.

## 9.4 What it logs

- **A sample**: created, labelled "Water sample · TT-01 › Middle · 2026-12-09 08:00", with the time on the site's clock,
  the point, the source, each value, the oxygen's basis, a pH's or a phosphate's entered value, the notes, and a late
  result's words when it has one (farm/water/services.py:56-58, 216-230).
- **A void**: "Voided" with the reason (farm/water/services.py:400-406).

## 9.5 Both looks

The water page has its own new-look template on the shared list page (farm/water/views.py:166-170); Tank › Water and
System › Water exist in the new look only (farm/water/views.py:710-716; farm/water/system_page.py:24-25).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 9-G1 | low | **A sample's void is not the shared void of the daily records.** It repeats the reason, the window and the "already voided" refusals in its own words ("This sample is already voided.") rather than going through `farm.stock.services.voided`, which says it is "one rule for all". Two places to keep in step. | farm/water/services.py:382-408; farm/stock/services.py:924-948 |
| 9-G2 | info | **The form and the service word a range refusal differently**: the form's field gives Django's own words for its bounds and precision, the service "Between -3 and 40: check the value." and "At most 2 decimals.". Only the form's are seen on the page (the walk asserts only that the field is refused). | farm/forms/water.py:113-117; farm/water/services.py:89-99 |
| 9-G3 | closed 27.12.2026 (was medium; chapter 4's 4-G8, judged here; review 09-10, M1) | **One edit of a freshness row turns off the critical "no fresh oxygen" for up to 30 days, unasked, logged as normal.** Any freshness from one hour to a year is accepted, the oxygen's included, and that freshness decides whether a unit with fish has a fresh oxygen (owner decision of 2026-11-23). Raised from 12 to 720 hours, or 2400 typed for 24, the last oxygen typed by hand stays "fresh" for as long as the pages and the alarms read back, 30 days (the read window: an older sample is never read, and the unit is critical again): a hall whose rounds stop shows its last oxygen as current, and no page or alarm says "no recent data". Either oxygen row is enough (9-G5). A probe keeps its channel's own freshness, so this reaches manual samples only. The edit is a plain change: nothing asks, and the log entry is normal, though the shared edit's own rule says an edit that turns off something protecting fish says critical. Owner question: a ceiling for the oxygen and the temperature (e.g. 48 h), or a raise above the seeded value that asks first and logs critical. **Decided: a raise asks (one box) and is logged critical, never refused, no ceiling** (farm/forms/freshness.py; a probe's channel the same, above its quantity's default). | farm/water/freshness.py:25-26, 81-84; farm/models/water.py:302-305; farm/resources/water_freshness.py:9-34; core/crud.py:651-655; farm/water/read.py:98, 2303-2308, 2842-2845 |
| 9-G4 | info | **The water chapter of the plan is wider than this one**: sensors, alarms and the monitoring cards still need a chapter (9b), and the calculator its own walk. | BEHAVIOUR-CATALOGUE.md |
| 9-G5 | low-medium (review 09-10, M4) | **The oxygen worked out in its other unit keeps its own row's freshness.** A sample with mg/L only gets its % worked out on read, and the % is fresh for the % row's hours, not the mg/L's: the farm's 12 hours for mg/L (chapter 4) act as the %'s 24, since one fresh unit is enough against the silence, and the % is judged through the mg/L limits. In the walk, TT-01's 6.50 at 08:00 goes stale at 20:00, its % not until 08:00 next morning. The default seeds (24 h both) hide it. One freshness for the oxygen's two units, or the other unit's value taking its inputs' freshness. | farm/water/read.py:993-1002, 2035-2058, 2842-2845; farm/migrations/0037_water_freshness.py |

## Bugs (sure of)

None in the product's behaviour.
