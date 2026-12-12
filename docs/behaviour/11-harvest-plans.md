# Chapter 11: harvest and production plans — planned harvests and transports, slaughter facilities, the harvest, what was harvested

Part of the behaviour catalogue (owner, 2026-11-27). Read from the code at `main` 8b8c4fa0, on the branch
`wip/behaviour-ch11-12`; every claim cites the file and line it was read from. The end-to-end walk of this chapter is
`HarvestReportStory.chapter_11` in `farm/tests/story_ch11_12.py`, run by `farm/tests/test_e2e_ch11_12.py` after chapters
0-10.

Where the inputs come from:
- the fish and the book are chapter 7's; the transfer and its handling check are chapter 7's too;
- the fasting rules are chapter 6's; the medicine withdrawal and its guard are chapter 10's;
- the meal board and the feedings are chapter 8's.

**Where the story stands in.** The walk harvests 55 g salmon from a freshwater RAS tank on a land site, because those are
the fish the story has; nothing asks about a harvest far under a harvest weight when none is set (11-G3). The harvest
also **stands in for a destruction**: it goes to a slaughterhouse inside the bath's withdrawal on one tick, which the
coordinator has decided a harvest for food must not (11-G4, high, core-fixes-6). The withdrawal's end, 29.12, rests on
the salmon's assumed water temperature of 30 °C left from chapter 10's 4-G7 walk (at 4 °C it would be 30.12). **Not
walked yet:** the production plans' target weights, the growth plan and the forecast. Their numbers come from the feeding
projection, which feed-plan and core-fixes-4/5 are changing; they are described below as main has them, to be walked
and re-checked after those land.

## 11.1 Pages and actions

All under Operations › Harvest (config/navigation.py:120-123), the slaughter facilities under Setup › Harvest and
logistics (config/navigation.py:212-215).

| Page or dialog | What it does | Right | Where |
|---|---|---|---|
| Harvested (`/operations/harvests/`) | One row per harvest: the fish, the kilos weighed, the book's kilos and the difference, where they went, the plan it fulfilled, the warnings acknowledged; totals per batch and per site; filters, 50 a page, voided harvests on request. | Harvested: Read (only Read) | farm/harvest/views.py:1-8, 53-123; config/access.py:61 |
| Harvest plan (`/operations/harvest-plan/`) | The planned harvests and transports: each with its derived status, the fast it asks of its unit, a medicine withdrawal on its day, the earliest suitable day of a harvest, planned against actual, and "Record harvest" / "Record transfer". | Harvest plan: all four | farm/resources/harvest_plan.py:1-10, 42-136; config/access.py:62-63 |
| Production plans (`/operations/production-plans/`) | Every batch in stock in each unit, its target weight, its estimated weight now, the day it reaches the target, the feed to get there and its economic FCR; "Growth plan"; "Plan harvest". Not walked. | Production plans: all four | farm/resources/harvest_plan.py:141-170; config/access.py:64 |
| Record harvest (a unit's drawer, or a plan's link) | The stock's harvest dialog: batch, date, fish, kilos weighed, "everything", slaughter facility, transport, vessel, notes; the handling check's box. | Production units: Create | farm/forms/stock.py:696-762 |
| Slaughter facilities (Setup) | Name, Mattilsynet's approval number, operator, status; address and coordinates; the species it takes and its capacity. | Slaughter facilities | farm/forms/harvest.py:31-80; config/access.py:25 |

## 11.2 Rules and computed numbers

### One ledger
- A harvest is a stock operation; its count, round kilos and date stay on its line and the operation. A plan holds
  intentions, and its actuals are read from the operation that fulfils it (farm/models/harvest.py:1-7).

### A planned harvest or transport
- A harvest is fulfilled by a harvest, a transport by a transfer; a harvest names a slaughter facility and no
  destination unit, a transport a unit and no facility (farm/models/harvest.py:223-230, 297-300).
- **Its status is derived, never stored**: cancelled when it has a reason for that, done when the operation that fulfils
  it counts, overdue when its day has passed, planned otherwise (farm/models/harvest.py:233-238, 323-333).
- A new or moved plan names fish that are in the unit now, a day inside the backdating window, and a facility that is
  active and takes the batch's species; a done plan cannot be cancelled ("void the operation that recorded it first")
  (farm/models/harvest.py:335-359, 126-131).
- **Its row** says the fast it asks of its unit, the withdrawal in force on its day (the unit's, of every batch in it),
  and for a harvest the earliest suitable day; an open plan of fish still in the unit offers "Record harvest" or "Record
  transfer" (farm/resources/harvest_plan.py:102-119).
- **Planned against actual**: a done harvest's fish and kilos weighed, a done transport's fish and the book kilos that
  moved (farm/resources/harvest_plan.py:122-136).
- **Recorded from a plan**, the dialog starts from it: on the planned day, or today when it is done before it; the
  plan's fish, facility, transport and vessel; the leg to the destination unit (farm/forms/stock.py:606-622, 729-733;
  farm/stock/views.py:512-513). A harvest recorded on another week or at another facility than planned is said, never
  refused: it stays in the planned-slaughter notice of the plan's week (farm/forms/stock.py:736-753).

### The harvest
- **Count and kilos**: at most the fish the book holds; the fish leave the book at the batch's average in the unit, and
  the last fish take whatever it holds, so a harvest is never refused for weighing more than the book; "everything"
  turns the book's remainder into an unaccounted loss of the same operation (farm/stock/services.py:985-1012).
- Cleaner fish are not harvested: their cull says so (farm/stock/services.py:996-998).
- **Where they went**: the facility is required (active, taking the species); the transport supplier and the wellboat
  are optional (farm/models/harvest.py:142-149; farm/forms/stock.py:724-730).
- **The handling check** (chapter 7's shared check, kind harvest): the medicine withdrawal of every batch in the unit
  ("Not suitable for harvest — medicine withdrawal of B-2026-001: harvest from about 29.12.2026."), and the fast of the
  harvest rule from the fish's last feeding; one box for every warning, carrying their fingerprint; going on is stored
  and the log entry is critical. Never a block (farm/handling/check.py:1-48, 101-110, 585-603).
- **The earliest suitable day**: the later of the withdrawal's end and the first day the purge can be complete, and
  which of the two decides (farm/handling/check.py:40-44, 414-430).
- **The withdrawal guard** leaves the harvest it records to its own handling check (farm/health/withdrawal.py:1492).
  A transfer that puts held fish and fish that are not together is asked about by the guard (the owner's decision 8)
  (farm/health/withdrawal.py:1492-1494).

### What was harvested
- The book kilos are what the fold took out for the line; the difference is weighed − book, in kg and in % of the
  book; voided harvests stay in the history and count in no total (farm/harvest/read.py:1-12, 24-36, 126-140).

### Slaughter facilities
- Every harvest names its facility, so a report can be filed per facility; a facility harvests went to is set inactive,
  never deleted, and new harvests offer only active ones that take the species or list none
  (farm/models/harvest.py:51-60, 126-131).
- The approval number is 1 to 6 letters or digits, stored in capitals (farm/models/harvest.py:26-29, 63-64;
  farm/forms/harvest.py:72-73).

### Production plans (not walked)
- One live target weight per batch; when it is reached is worked out on read from the feeding projection, never
  stored; the farm's wished date is the batch's expected harvest (farm/models/harvest.py:195-209). To be walked after
  feed-plan lands, its numbers re-checked after core-fixes-4/5.

## 11.3 What the story walks (HarvestReportStory.chapter_11, numbers by hand)

The state chapters 0-10 leave (Tuesday 15.12): B-2026-001 in TT-01 (480 fish, book 55 g, held by the bath until about
28.12 (harvest from about 29.12)), TT-02 (300 at 60 g, free) and TT-03 (200, held by the antibacterial until 20.12
(harvest from 21.12)); TT-02's transport to TT-03, planned for 10.12 under the salmon's 36 h rule, never
recorded.

- **The overdue transport**: its row says overdue and offers "Record transfer"; its fast ran to the planned day and
  stopped there, so TT-02 has a ration again today. The dialog opened from it starts on the
  planned day, 10.12, with the leg to TT-03. Recorded today instead, all 300 fish: free fish into held ones, so the
  withdrawal guard asks first (a combining, with nothing freed and no harvest inside); ticked, it goes. The plan is
  done, planned against actual: **300** fish, 300 × 60 g = **18 kg** of the book; TT-03 holds 500.
- **A slaughter facility**, Test Slaughter AS, taking salmon: approval number "m-12" refused ("1 to 6 letters or digits,
  as Mattilsynet gives it."), " m123 " taken as **M123**.
- **A planned harvest**: TT-01 fed its morning meal from the board at 08:00; then 100 fish planned for 17.12 at Test
  Slaughter AS, 5.5 kg. Its row: planned, the bath's withdrawal in force (harvest from 29.12), earliest suitable day
  **29.12**, decided by the withdrawal (the purge of the salmon's 48 hours from this morning's meal, counted to the start
  of a harvest's day, is complete for a harvest on 18.12).
- **The harvest**, recorded from the plan today (the dialog's day, 15.12, the count 100 and the facility filled in from
  the plan), weighed at 5.8 kg: asked first in one box, the withdrawal ("Not suitable for harvest — medicine
  withdrawal of B-2026-001: harvest from about 29.12.2026.") and the fast ("Fed on the day of the handling itself …");
  ticked, it goes, its log entry critical. The plan is done (**100** fish, **5.8 kg**); TT-01 holds **380**.
- **Harvested**: the 100 fish left the book at 55 g, **5.5 kg**; weighed **5.8**, **0.3 kg** more, 0.3 ÷ 5.5 =
  **5.45 %** of the book.
- **Rights**: the operator's role reaches neither Harvested nor the harvest plan (403).
- **Both looks and three languages**: Harvested, the harvest plan and the slaughter facilities drawn with what the walk
  left on them, and their menu words, in English, Norwegian and Turkish.
- **Not walked**: a cancelled plan, a plan moved or edited, a harvest of "everything" and its unaccounted loss, a harvest
  voided (its plan open again), a delivery and an escape, the plan's note for another week or facility, the production
  plans, the growth plan and the forecast, a live delivery's withdrawal words, cleaner fish refused a harvest.

## 11.4 What it logs

- **A harvest**: the stock operation's entry, with its lines, the facility, the transport and the vessel; critical when
  handling warnings were acknowledged, which it lists (farm/stock/services.py:745-753).
- **A plan**: created and changed on its tab, as every record (farm/resources/harvest_plan.py:42-59).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 11-G1 | low-medium | **An overdue plan stays as it is until someone acts**: nothing says, beyond its row's status, that a transport planned five days ago never happened, and its fast is over once its day passed (the walk: on 15.12 TT-02 has a ration again). The walk found TT-02's plan of 10.12 overdue on 15.12 by reading the list. | farm/models/harvest.py:323-328 |
| 11-G2 | **low-medium** (review 11-12a, M3; decided: the dialog starts on today, core-fixes-6) | **Recorded from an overdue plan, the dialog starts on the planned day, and a late harvest kept on it passes the fast check on feedings it cannot see.** The check runs on the form's day and counts from the latest feeding on or before it: a harvest planned for Monday that slips, its fish fed on Tuesday and Wednesday (the plan's fast is over, 11-G1), recorded on Thursday with the day the dialog offers, is booked as harvested fasted on Monday, and the book, the biomass and the reports all see Monday. The walk typed today over the 10.12 the transfer's dialog offered. | farm/forms/stock.py:619-622; farm/handling/check.py:241-256; farm/feeding/read.py:603-605 |
| 11-G3 | low (the story stands in) | **Nothing asks about a harvest far under a harvest weight**: with no target set, 55 g salmon are harvested with no word; with one set, the production plan's target is not read by the harvest dialog. | farm/forms/stock.py:696-762; farm/models/harvest.py:195-198 |
| 11-G4 | **high** (decided by the coordinator, 2026-12-12: core-fixes-6; review 11-12a, Q1) | **A harvest for human consumption goes ahead inside a medicine withdrawal on one tick.** The handling check warns ("Not suitable for harvest …") and the person goes on past it, stored and logged critical; nothing marks the fish not for food. Decided: a harvest for food inside a withdrawal is refused; only a destination that is not food (destruction or ensilage) may go ahead, its acknowledgement logged critical. The walk does exactly this today (100 fish of TT-01 to Test Slaughter AS), standing in for a destruction until the fix lands. | farm/handling/check.py:1-48, 585-603; farm/forms/stock.py:696-753 |

## Bugs (sure of)

None found in this chapter's code.
