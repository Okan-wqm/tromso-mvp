# Chapter 5: storage and inventory

Part of the behaviour catalogue (owner, 2026-11-27). Read from the code at `main` 22beb99d (2026-12-06), on the branch
`wip/behaviour-ch04-05`; every claim cites the file and line it was read from. The end-to-end walk of this chapter is
`StoreStory.chapter_05` in `farm/tests/story_ch04_05.py`, run by `farm/tests/test_e2e_ch04_05.py` after chapters 0-4.

**The store keeps feed and, since slice 1 of plan/medicine-stock (wip/medicine-stock-1), medicines.** A store item links
to a feed or to a medicine; chemicals and consumables are not kept. What follows is the feed store as it was walked, and
section 5.6 says what medicines add (5-G1: the owner decided on 2026-12-06 that medicine stock and lots are in the MVP;
the taking of a medicine for a treatment is slice 2). What the store's book draws from the feeding records (the days of cover, the feeding
beyond the book, which lot was fed first) needs fish and feedings; it is described here from the code and held by
inventory/tests. Chapter 8 walks the days of cover and the lot fed first; the feeding beyond the book and a draw from an
expired lot are not walked (8.3).

## 5.1 Pages and actions

| Page (address) | Actions | Right (config/access.py) | Code |
|---|---|---|---|
| Storage locations (`/storage-locations/`, Company › Facility) | list with what each holds now (kg and L apart, and lots), search by name or code, filters by site, kind and status; create, edit, delete; a Reorder levels list (`/storage-locations/<id>/reorder/`) | Storage locations (:9) | inventory/models.py:60-146, 429-457; inventory/forms.py:33-126; inventory/resources.py |
| Storage (`/operations/storage/`, Production › Operations) | four tabs: Overview (per site and feed: on hand, fed in the last 7 days, days of cover; warnings: feeding beyond the book, a feed fed on a site that never had it delivered, expired lots fed, low stock, over capacity, expiring and expired lots; the value per currency), Stock (a row per lot in a location, with its actions; filters by site, location and feed, and a switch to show emptied lots), Movements (the operations, filters by site, location, kind, feed, supplier, dates and voided; the feeding read from the records), Counts (each count with its variance) | Storage: Read (:58) | inventory/views.py:75-270; inventory/read.py:150-163, 319-431 |
| Receive delivery, Transfer, Issue, Write off, Return to supplier, Count a location (dialogs from the Storage page) | record an operation | Storage: Create (:58) | inventory/views.py:297-557; inventory/forms.py:129-401; inventory/services.py:394-474 |
| Void operation | void an operation with its reason | Storage: Delete (:58) | inventory/views.py:560-579; inventory/services.py:478-502 |
| A feed's book (`/operations/storage/items/<id>/?site=`) and a lot's trace (`/operations/storage/lots/<id>/`) | read: per day what arrived, left, was fed, was fed beyond the book, the counts' variance and the closing stock; a lot's lines and the feeding estimated to have drawn it | Storage: Read | inventory/views.py:273-293; inventory/read.py:434-506 |

Operations are never edited: a mistake is voided and recorded again (inventory/models.py:1-19; config/access.py:56-58).
There is no export (5-G6). `manage.py check_inventory` checks the whole ledger from scratch (inventory/integrity.py:1-4,
56).

## 5.2 Rules

### Locations

- **A location belongs to a site chosen once** (the edit page draws it disabled); deleting the site takes its locations
  along, and is refused while one holds stock (inventory/models.py:60-80, 142-146; inventory/forms.py:44-48). Walked: the
  feed store's site disabled; its delete confirmation says why it is not deleted ("It holds stock: move it to another
  location or write it off first.").
- **Code unique among live locations, name unique per site** (inventory/models.py:101-111).
- **A silo may name the feeder it fills**, a live feeder on the same site; only a silo does (inventory/models.py:84-89,
  114-117, 127-140). The link is configuration only: no feeding is drawn from the silo of its feeder (5-G8). Walked: the
  silo fills TFD-1; a warehouse with a feeder refused ("Only a silo fills a feeder: clear the feeder, or make the location
  a silo.").
- **Capacity** in kg or units, both or neither; above it the overview warns, nothing is refused (inventory/models.py:90-92,
  118-123, 136-138). Walked: a capacity without its unit refused; the sea store's 400 kg above its 300 warned; the silo's
  600 kg on its 600 not.
- **Inactive:** takes no new stock (a delivery or a transfer into it is refused); what it holds still shows and can leave
  (inventory/models.py:69-70; inventory/services.py:296-300).
- **Reorder levels:** one per feed per location (a medicine has none: LAW-2, 5.6), at most 100, saved as a list and logged on the location; below it the
  overview says "low stock" (inventory/models.py:429-457; inventory/forms.py:86-126; inventory/resources.py:14-36;
  inventory/read.py:420-424). Walked: 1500 kg of the grower in the feed store, the log's words; 1500 on hand is not low,
  1490 is.

### Items and lots

- **An item is a feed in the store**, made the first time the feed is delivered or given a reorder level; a person never
  picks an item (inventory/models.py:149-191; inventory/services.py:81-92). It links to a feed only (5-G1).
- **A lot** is the number and expiry printed on the bag, both optional for feed; a lot without a number is one per expiry
  date. The delivery (or count) that first names a lot makes it; a known number with another expiry is refused; a lot
  whose every line is voided goes with them (inventory/models.py:194-226; inventory/services.py:95-134, 497-501). Walked:
  L-2611 delivered twice (one lot, two lines); its number with another expiry refused ("Lot L-2611 of Test Grower 3 mm
  (TG-3) is recorded with the expiry date 31.05.2027."); L-2620 gone with its voided delivery.
- **An expired lot** delivered is asked about (a tick, stored and logged critical: "Delivery" below; 5-G4); found by a count
  it is recorded without a question (it is on the shelf), and the overview shows it. Walked: L-2599, expired the day before,
  found by the count and listed as expired.

### Operations (the one write path, inventory/services.py:1-25, 145-187)

Each operation is one transaction that locks its items and locations, refuses a form sent twice, checks what needs no
folding, writes the operation and its lines, then folds every item it touches and refuses a departure that would take a
lot in a location below 0 on its day or later; then it writes the activity log.

- **The date** is on the clock of every site the operation touches: not in the future, at most the correction window
  back (inventory/services.py:294; farm/stock/dates.py:97-103). Walked: a delivery dated tomorrow refused; at 16:30 UTC a
  transfer dated 21.11 from the sea site (21.11 already in Tokyo) to North (still 20.11 in Oslo) refused ("The date cannot
  be in the future.").
- **Delivery:** a live supplier of what is delivered, one to 30 lines of feed, lot, location, kilos and, optionally, the
  cost per kg with its currency (both or neither) (inventory/services.py:301-309, 400-420; inventory/forms.py:188-249).
  The supplier list offers the suppliers of feed and of medicines, whatever their status, which it names. **Asked, never
  refused** (`_delivery_warnings`; 5-G2, 5-G4, 5-G10): a supplier suspended or blocked, a lot expired on the day it came,
  medicated feed without its lot number or its expiry. Each is its own box in the dialog; ticked, it is stored on the
  delivery (`supplier_ack`, `expired_ack`, `no_lot_ack`), shown in Movements, and the log's entry is critical with the
  words. Walked: the vet not offered; a cost
  without its currency refused; two lots delivered, the flash and the log's lines word for word.
- **Issue** (for a use other than feeding: treatment, samples, maintenance, other) and **write-off** (expired, damaged,
  contaminated, spilled, other): one lot out of one location; "other" needs its words (inventory/models.py:246-259;
  inventory/services.py:428-441; farm/stock/services.py:1044-1046). Walked: an issue with "other" and no notes refused; a
  write-off of 700 kg from 600 refused ("Only 600 kg of Test Grower 3 mm (TG-3), lot L-2612, are in TSI-1 on
  20.11.2026.").
- **Return to supplier** takes stock out (inventory/services.py:444-449). Its dialog proposes the supplier of the lot's
  first delivery, but takes any live supplier of feed, one that never delivered the lot too (inventory/views.py:423-427).
  Walked: 50 kg back to the mill.
- **The departure dialogs offer only the lots with stock at the site's today** (inventory/views.py:393): a backdated
  issue or write-off of a lot that feeding has drawn to 0 since cannot be chosen, though the write path, which checks
  the lines alone, would take it.
- **Transfer:** a lot from one location to another, on the same site or another, a pair of lines
  (inventory/services.py:453-461). Walked: 400 kg to the sea site; to the same location refused.
- **Count:** one location at a time of a day; the dialog lists the lots the book has there at that time (and, as information,
  the day's entries there with a later time: they come after the count), each to be filled in (0
  when none is left), plus the lots found that the book did not have there (any feed, an inactive one too: inventory/forms.py:398); a lot the
  book has there at that time and the count does not list (delivered while the dialog was open) refuses it and is named
  (inventory/services.py `_check_counted`), and the dialog is drawn again with it, the figures typed kept; no
  approval; the variance is worked out on read against the book just before it (inventory/models.py:278-294;
  inventory/services.py:465-474; inventory/views.py:433-488; inventory/read.py:509-521). Walked: read off the dialog; L-2611
  1500 → 1470 (−30); L-2599 found, 0 → 20 (+20).
- **Feeding is drawn at its time** (R3-H2 of REVIEW-3, the coordinator's call): a feeding after a mid-day count of
  its site's store is drawn from what was counted, one with no time by the rule of any entry (inventory/fold.py
  `occurred`).
- **A same-day operation that happened after a count of its location comes after it** (5-G3, fixed on
  wip/core-fixes-3; REVIEW-2's "the truth is the time it happened": an entry on a day that has a count at one of its
  locations is asked the time it happened, with no default, the day's counts listed, inventory/services.py `_placed`;
  each location is cut at its own counts only, inventory/fold.py `_stages`). Walked, each answered "after" the count (counted now, its
  time not given, so the side is asked), each voided again:
  - 10 kg delivered after the count bring the store to 1470 + 20 + 10 = 1500 kg; the count reads as it did;
  - 400 kg transferred out of the feed store after the count move what was counted: the feed store 1490 − 400 = 1090
    kg, the sea store 400 → 800 kg, and the count's L-2611 still 1500 → 1470 (−30);
  - the expired lot the count found (L-2599, 20 kg, offered on the Stock tab) is written off the same day.
  Before the fix the count took them in: the delivery vanished into a −10 kg variance, the transfer made 400 kg (the
  variance +370), and the write-off was refused ("Only 0 kg ...").
- **Void:** with its reason, within the correction window of every site it touches; refused when a later departure needs
  its stock, the message naming that departure (inventory/services.py:312-354, 478-502; inventory/views.py:234-241).
  A void that would put back into a deleted location what it took out of it is refused too (inventory/services.py
  `_check_timeline`). Stock that comes back there by itself (a feeding voided after the silo was deleted) refuses nothing:
  the overview names the location, the lot and the kilos and asks to have it restored.
  Walked: the first delivery refused while the write-off needed its lot ("The write-off of 20.11.2026 from TSI-1 would be
  left without its stock: only 0 kg ... Void that operation first, or correct this one."); the write-off voided, its
  reason kept.

### What the pages work out (inventory/read.py:1-12; inventory/fold.py:1-37)

- **On hand** of a lot in a location at the end of its site's today: the lines in day order (arrivals, departures,
  counts; since core-fixes-3 each placed by the time it happened against its location's counts), less the feeding drawn (inventory/fold.py:170-238, 362-370).
- **Feeding draws on read, never refused:** each day's feeding of a site's units takes from the site's lots, the earliest
  expiry first, never what a later departure needs; what nothing covers is "beyond the book" (inventory/fold.py:297-359).
  A feeding is never refused or delayed by the store. Chapter 8 walks the earliest-expiry draw, not the feed beyond the
  book.
- **The store reads every feeding, a confidential experiment's too**, summed per site, feed and day (the Movements tab's
  feeding rows, the days of cover, the draw): the store's tables are exempt from the seal (inventory/read.py:90, 105,
  101; inventory/views.py:244; inventory/sealing.py) (5-G11).
- **Days of cover** = on hand ÷ (kilos fed in the last 7 days ÷ 7), or ÷ the days since the feed's first feeding at the
  site when it was first fed there less than 7 days ago (at least 1), the page saying over how many (inventory/read.py
  `SiteItem`, `overview`). No feeding yet: none (walked).
- **A row at nothing:** an item with a reorder level at a live location of the site, and a feed of the store fed there in
  the last 7 days, keep their row at 0 kg (inventory/read.py `overview`); the company overview names every location of the
  site below its level.
- **Expiring** within 30 days (up to today + 30), **expired** before today (inventory/read.py:371-378). Walked: L-2612
  expiring on today + 30; L-2599 expired.
- **Value** = on hand × the lot's average delivered cost, per currency, never added across currencies; a lot delivered in
  two currencies has a value in each, by what was paid in it (inventory/read.py `costs`, `Bucket.value`). Walked: L-2611 (1500 × 18.40 + 500 × 19.00) ÷ 2000 =
  18.55 NOK a kg; North 1470 × 18.55 + 600 × 18.00 = 38068.50 NOK; the sea site 400 × 18.55 = 7420.00 NOK.
- **A feed's book per site** (inventory/read.py:448-481). Walked: North on 20.11: in 2600, out 500, variance −10, closing
  2090.
- **A lot's trace** (inventory/read.py:492-506). Walked: L-2611's seven lines.

## 5.3 Who may

Storage locations is an area with Read, Create, Edit and Delete; Storage has Read (the page), Create (every operation)
and Delete (void), never Edit (config/access.py:9, 56-58). The buttons a person cannot use are not shown, and the views
and the write path refuse them too (inventory/views.py:75-93, 313, 385, 433, 560; inventory/services.py:395-397). Walked:
a store worker (Storage: Read and Create) given to the reader on the Users page records an issue, is given no void (the page's flags, asserted on its context rather than on the drawn buttons), and is
refused the void page (403); the team lead (no right) is refused the Storage page.

## 5.4 What is logged

Every operation (what, where, which lots, when; its lines in words, the cost with its currency) and every void with its
reason; a lot made or voided; a location and its reorder levels (inventory/services.py:357-391, 497-501;
inventory/resources.py:29-36). Walked: the first delivery's lines and the reorder level word for word.

## 5.5 Both looks and three languages

The Storage page has a new-look template; Receive delivery, the four departures, the void, a feed's book and a lot's
trace are drawn in the new look too, from the same forms and views (inventory/dialogs.py; main 2793ce7d); Count a
location keeps its classic dialog. The walk records through the classic dialogs and asserts the numbers the pages work
out rather than their wording. The feed plan (landed with feed-plan; walked in chapter 11) put a line and a link on
the overview, under its table in the new look (templates/inventory/_overview.html:41;
templates/inventory/storage_next.html:59). The looks
test opens the issue dialog in the new look from the feed store's row of L-2611 (the lot in its location chosen from the
row) and reads the Storage page's menu word in English, Norwegian and Turkish (Storage, Lager, Depo).

## 5.6 Medicines in the store (slice 1 of plan/medicine-stock/SPEC.md)

- **A medicine is a second kind of item**, in the same ledger, fold and write path (inventory/models.py `InventoryItem`:
  `medicine`, the exactly-one check, `category` → `medicines`). It is counted as the product in **kg or L**, said once
  ("Counted in", no default) by the delivery or count that first stocks it (inventory/services.py `item_for`); while
  its item has no live line and no reorder level, another unit retires it and a new item is made, else it is refused.
  The retire belongs to the delivery or count: refused, it takes the retire back (REVIEW-slice1 L3). Nothing is
  written on a retired item ("Test Florfenicol (retired, kg)"): `_commit` refuses an entry on one once it holds the
  item's lock, `item_for` locks the item before it reads its live lines, and `check_inventory` names a live line on a
  retired item (L2).
- **Take from the store** (slice 2; inventory/services.py `draw_for_treatment`, inventory/models.py `TreatmentDraw`):
  a store treatment's medicine leaves as an issue for the treatment, one lot from one location on a day of the course,
  its draw written before the log entry; refused for a voided treatment, one not from the store, another medicine's lot,
  a day outside the course or not come yet, an expired lot, a shortfall. "Treatment" is the reason of takings only. A
  taking is sealed with its treatment (inventory/sealing.py); the book reads as the system and counts it for everyone.
  Outside the work a taking is one anonymous row per day, location and lot on Movements and the lot page
  ("Taken for confidential work", inventory/read.py `hidden_takings`); the lot page names a taking's treatment only
  with Treatments: Read; the Overview lists the store treatments waiting for their medicine. Take from the store needs
  Storage: Create and Treatments: Read, one rule (inventory/services.py `may_take`) that every page offering it asks;
  its void needs Storage: Delete and Treatments: Read (`may_void`), asked by the service, the void page and Movements.
  A write leaving a hidden taking short is refused as "A taking for confidential work of … from …", never naming its
  kind or work (`_explain`). Enter again of a voided taking opens Take from the store for its treatment, or for the one
  recorded in its place once that is voided (`again_treatment`), within its confidential work, once.
- **What it was ordered for** (LAW-2, 28.12.2026; inventory/ordered.py): a delivery's line keeps the prescription number
  and the site it was ordered for (empty: its location's). Asked with a tick (`medicine_ack`), stored and logged as
  critical, never refused: a taking of a lot ordered on another prescription or for another site, or left over from an
  earlier treatment on another prescription, and a transfer to a site it was not ordered for. The Overview lists what is
  left of a medicine once all its treatments are over, with Write off.
- **Its lots need their number and expiry** (Q-S5; inventory/services.py `_check_lot`), on a delivery and on a count's
  found row. A label with a month only is entered as the month's last day, as the expiry field says (L5).
- **It never leaves by an issue nor a return to the supplier** (SPEC D12): the dialogs do not offer its lots, the Stock
  tab gives its row Transfer and Write off only, and the write path refuses one (inventory/services.py `_free_issue`).
  It is written off, the reasons gaining **Returned to the pharmacy** (a medicine's only) and **Handed in for
  destruction**, each with who received it in the notes (required, as for "other").
- **The supplier list** offers the suppliers of feed and of medicines; each line is checked against what its supplier
  supplies.
- **The overview** gives a medicine its own row per site (no days of cover), and lists expiring lots by the platform
  setting "Store: a lot is expiring this many days before its expiry date" (30; core/platform.py
  `expiry_warning_days`); a lot is usable through its expiry date, on its location's site's clock.
- **The locations list** says what a location holds in kg and in L apart, never added; the company overview's feed
  block lists feed's low stock only.
- **Walked** (StoreStory.chapter_05, 5.10): a medicine cabinet TMC-1 on North; Test Salmosan from the vet supply without
  "Counted in" refused ("Say what Test Salmosan is counted in: kg or L."), without an expiry refused ("A lot of medicines
  and vaccines needs its number and its expiry date."); 2 kg of S-2611 and 0.5 kg of S-2599 (expires 10.12.2026)
  delivered; S-2599 not offered by the Issue dialog and its issue refused; its write-off "Returned to the pharmacy" with
  no note refused ("Say who received it, with their document number."); the overview lists S-2599 expiring before
  L-2612 and North's Test Salmosan at 2.5 kg; the cabinet counted, no variance.

## GAPS

Owner decisions of 2026-12-06 that bear on this chapter: medicine stock and lots are in the MVP (5-G1, to be built); and
for the feeding the store draws (chapter 8): feed given outside the temperature table counts as growth at the nearest
row of the table, shown as "fed outside the table" (8-G1), and the 10 % acknowledgement of a feeding reads the
estimated current biomass, not the book's (8-G2).

| # | Severity | Gap | Where |
|---|---|---|---|
| 5-G1 | **high: DECIDED, in the MVP** (owner, 2026-12-06: medicine stock and lots are in the MVP). Slice 1 (the store half, 5.6) on wip/medicine-stock-1; the taking for a treatment is slice 2 (plan/medicine-stock/SPEC.md) | **No medicine stock.** The store keeps feed only: an item links to a feed and nothing else, the supplier categories the store offers are feed's, and the rule that a medicine's lot needs its number and expiry (owner decision Q-S5) cannot be reached. A medicine cabinet can be made as a location, but holds nothing a treatment draws from: a treatment's amount used is not taken from any lot, and a treatment has no field for the medicine's lot at all (farm/models/health.py:316-363), so which lot of a medicine treated which fish cannot even be typed. Chemicals and consumables are not stocked either. | inventory/models.py:149-191; inventory/forms.py:29-30, 174-175; inventory/services.py:55-57, 104-107 |
| 5-G2 | **medium** (FIXED for a delivery, audit of 2026-12-26: asked with a tick, stored as `supplier_ack`, logged critical, never refused; a return to one is not asked: the goods leave) | **A delivery or a return from a blocked or suspended supplier was accepted** without a word (the store's side of 4-G1). | inventory/forms.py:165-175; inventory/services.py:301-309 |
| 5-G3 | **medium-high** (stock integrity) (FIXED on wip/core-fixes-3, red in run 47685328132: a day is cut at each count of a location in the order entered; what is entered after a count comes after it, from what it counted; the story's walk above is the fixed one. Left for the owner (Q-S7's mirror): a departure entered before a count and covered only by an arrival entered after it is now refused, and a delivery back-dated or re-entered after a same-day count adds to what was counted) | **A same-day operation entered after a count of its location is taken in by the count, without a word.** By decision a count sets the location at the end of its day (owner decision Q-S7; README.md:3118-3121; held by inventory/tests/test_fold.py:113), but nothing says so when a later entry is swallowed, and the write path checks only that nothing goes below 0. Walked as it is, each voided again: a delivery of 10 kg recorded after the count vanishes into a −10 kg variance; **a transfer of 400 kg out of the counted store makes stock**: the store stays at the counted 1490 kg while the sea store goes from 400 to 800 kg (the farm's total from 2490 to 2890 kg, 400 kg that do not exist, counted in the sea site's days of cover and value), and the count's L-2611 variance turns from −30 into +370; **the expired lot the count found cannot be written off the same day** (the Stock tab offers its 20 kg; the write-off is refused with "Only 0 kg ... in TFS-1 on 20.11.2026", since a day's departures come before its counts). Not fixed here: on the core bugs list. Fix at one layer: refuse an operation in a counted location dated on or before the count's day and entered after it ("void the count first"), or ask. | inventory/fold.py:5-30, 170-238; inventory/services.py:312-337 |
| 5-G4 | low-medium (FIXED for a delivery, audit of 2026-12-26: a lot expired on the day it came is asked with a tick, stored as `expired_ack`, logged critical, never refused; one a count finds is recorded, it is on the shelf) | **An expired lot was delivered or counted without a word**; it shows as expired on the overview afterwards. | inventory/services.py:104-129; inventory/read.py:374-378 |
| 5-G5 | low (FIXED, audit of 2026-12-26: `costs` gives what a kilo of the lot cost in each currency, `Bucket.value` one amount per currency) | **A lot delivered in two currencies was valued in the latest one only**: the lines in the other currency drop out of its average cost, and the lot's whole on-hand is then valued at that average, so kilos bought in EUR are shown as NOK at the NOK price. | inventory/read.py:195-208; inventory/read.py:190-192 |
| 5-G6 | low | **No export** of the store (stock, movements, counts) and no valuation beyond the overview's figure per site and currency. | inventory/views.py |
| 5-G7 | low | **The feed's price per kg and the delivered cost are two prices** (4-G4). | farm/models/feed.py:178-180; inventory/models.py:404-405 |
| 5-G8 | low | **A silo's feeder is configuration only**: the feeding of a site is drawn from the site's lots by expiry, not from the silo that fills the feeder, so a silo's book and a lot's trace are estimates (as the model says: "a later phase can draw a feeder's feeding from its silo first"). Chapter 8 walks the draw. | inventory/models.py:66-68; inventory/fold.py:344-359 |
| 5-G9 | low-medium (a defect) (FIXED on wip/core-fixes-3, red in run 47685328132: the delivery form and the service apply the database check's own rule, `farm.models.feed.currency_code`, on the currency's field; "kr" is refused with "The currency is a three-letter code, e.g. NOK or EUR."; a typo such as "NKO" still passes, a well-formed code) | **A delivery's currency is not checked before the database.** The line form's currency is any three characters, upper-cased, and the service checks only cost and currency both or neither; the line's database check wants three capital letters. So "kr", which a Norwegian writes for kroner, is refused by the database, which nothing catches: a server error, and the typed delivery (up to 30 lines) is lost; nothing is saved. A typo such as "NKO" is a third currency on the overview, and as the lot's latest line it re-prices the whole lot (5-G5). Read, not run. Not fixed here: on the core bugs list. | inventory/forms.py:223-225, 232-245; inventory/services.py:406-415; inventory/models.py:417-419; inventory/views.py:329-332 |
| 5-G10 | low-medium (food safety; traceability) (PARTLY FIXED, audit of 2026-12-26, within Q-S5: medicated feed delivered without its lot number or its expiry is asked with a tick, stored as `no_lot_ack`, logged critical, never refused; which lot fed which unit stays the site's estimate, 5-G8) | **Medicated feed is ordinary feed in the store, and feed without a lot number cannot be told apart.** A lot's number and expiry are required for medicines only, so a medicated feed's are optional; its feeding is drawn per site by expiry, an estimate, not from the lot or the silo fed (5-G8), and nothing ties a medicated-feed lot to the in-feed treatment, so which lot reached which unit is not known, though its withdrawal decides a harvest. Feed delivered without a number is kept in one lot per expiry date, and feed with neither number nor expiry in one lot per feed, which never shows as expiring and is drawn after every dated lot: a recall naming lot numbers cannot be traced to the units that ate it. Owner decision Q-S5 to revisit: require the lot for medicated feed at least. | inventory/services.py:55-57, 110-129; inventory/models.py:219-222; inventory/fold.py:338-342 |
| 5-G11 | low (chapter 12c to check) | **The store reads every feeding, a sealed experiment's too**, summed per site, feed and day (Movements, days of cover, the draw). Chapter 12c should check that such a figure cannot single out one experiment's tank (a site where only the experiment eats that feed). | inventory/read.py:90, 105, 150; inventory/views.py:244; inventory/sealing.py |

Not gaps, by design (owner decisions Q-S1 to Q-S7): feeding is never refused by the store; a count has no approval step;
a capacity warns and never refuses; the variance is read, never stored.
