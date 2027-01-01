# Chapter 4: reference data

Part of the behaviour catalogue (owner, 2026-11-27). Read from the code at `main` 22beb99d (2026-12-06);
every claim cites the file and line it was read from, as the lines stood then. The end-to-end walk of this chapter is
`StoreStory.chapter_04` in `farm/tests/story_ch04_05.py`, run by `farm/tests/test_e2e_ch04_05.py` after chapters 0-3.

The reference lists the production side picks from: who the farm buys from, the species, the feeds, the medicines, how a
weight was measured, the water limits per species and how long a water value counts as fresh. The other lists of the
Reference data menu belong to later chapters, where what reads them is walked: handling rules (the fast before fish are
handled, chapters 6 and 10), sea-lice limits and health controls (chapter 10), and the monitoring cards' templates, rules
and pH window scales (chapter 9). Slaughter facilities are in the group Harvest and logistics beside it (chapter 11).

## 4.1 Pages and actions

Every page below is a tab on core.crud: a list with search and filters, a create dialog, an edit dialog, a delete
confirmation, in the classic look and the new one (`?ui=next`). A deleted record is restored in Django's admin (Restore),
which brings back what its delete took along (core/admin.py:26-58; core/softdelete.py:355). There is no export.

| Page (address) | Actions | Right (config/access.py) | Code |
|---|---|---|---|
| Suppliers (`/suppliers/`, Production › Setup › Purchasing) | list, search by name, code, organisation number, e-mail or place; filters by what it supplies, site served and status; create, edit, delete; a Contacts list on the Contact tab (`/suppliers/<id>/contacts/`) | Suppliers (:35) | farm/models/supplier.py:116-267; farm/forms/supplier.py; farm/resources/supplier.py:11-104 |
| Species (`/species/`, Production › Setup › Reference data) | list, search by any name or code; filters by category, water, cleaner fish and status; create, edit, delete | Species (:19) | farm/models/species.py:62-248; farm/forms/species.py; farm/resources/species.py:17-131; farm/species_catalog.py |
| Feeds (`/feeds/`) | list, search by name, code or manufacturer; filters by feed type, manufacturer, species suited and status; create, edit, delete; a Suitable for list (`/feeds/<id>/suitability/`) | Feeds (:20) | farm/models/feed.py:112-354; farm/forms/feed.py; farm/resources/feed.py:16-169 |
| Medicines (`/medicines/`) | list, search by name, substance, MT number or manufacturer; filters by kind, administration and status; create, edit, delete; a Withdrawal list (`/medicines/<id>/withdrawals/`) | Medicines (:24) | farm/models/health.py:57-271; farm/forms/health.py:48-152; farm/resources/medicine.py |
| Weight sources (`/weight-sources/`) | list with the number of live weighings naming each; create, edit, delete | Weight sources (:28) | farm/models/stock.py:422-468; farm/forms/weight_source.py; farm/resources/weight_source.py |
| Water limits (`/water-limits/`) | list grouped by species, with a warning above it naming the fish kept today that no limit judges; filters by species and parameter; create, edit, delete | Water limits (:21) | farm/models/water.py:258-383; farm/forms/water.py:452-494; farm/resources/water_limit.py |
| Water freshness (`/water-freshness/`) | list of the rows the platform made, one per water parameter; **edit only**: no page adds or deletes one | Water freshness: Read and Edit only (:23) | farm/models/water.py:285-310; farm/forms/water.py:886-900; farm/resources/water_freshness.py; farm/water/freshness.py |

The menu: Reference data and Purchasing are groups of Production › Setup, folded away (config/navigation.py:179, 191-221).

## 4.2 Rules

### Suppliers

- **What it supplies** is a list of categories, at least one (14 categories, goods first, then services), kept in the
  categories' order (farm/models/supplier.py:32-48, 143-144, 191-197). Walked: "transport, feed" kept as "feed,
  transport".
- **Unique among live suppliers:** the name whatever its case, the code, and the organisation number when one is given;
  the number is kept without spaces and in capitals (farm/models/supplier.py:27-29, 170-183, 244-246). Walked: the mill's
  name in other letters, its code and its number written with spaces, refused on their three fields.
- **What links to a supplier keeps its category.** Each record that buys from a supplier links through a SupplierLink:
  the link offers only live suppliers of its category, and a supplier cannot untick a category while live records link to
  it for it (farm/models/supplier.py:58-113, 217-236). The links today: equipment, a feed's and a medicine's
  manufacturer, a slaughter facility's operator, bought fish, a treatment's vet, a health event's vet and lab, a
  harvest's and a planned transport's carrier, the store's deliveries and returns (farm/models/equipment.py:121;
  farm/models/feed.py:144; farm/models/health.py:133, 353, 488, 495; farm/models/harvest.py:65, 155, 277;
  farm/models/stock.py:261; inventory/models.py:301). Walked: the
  mill cannot untick Feed while the grower names it ("1 feed is made by it: keep “Feed” ticked, or choose another
  manufacturer for it first.").
- **Status** (Active, Inactive, Suspended, Blocked) is a label: it is shown after the supplier's name in the lists that
  offer it, and nothing refuses a blocked supplier (4-G1); a delivery to the store from one suspended or blocked is asked
  about (chapter 5). Walked as it is: the vet blocked, then taken as a medicine's manufacturer.
- **Every edit carries the version it was opened at**; a save from a form opened before another change is refused and
  nothing is overwritten (core/confirmed.py:27-45). Walked: the owner opens the vet's form, the deputy blocks the vet,
  the owner's save from the form opened before is refused ("Someone else changed this supplier while you were editing
  it. ..."). A person's own second save from an old form gets a sentence of its own ("Your earlier save of this supplier
  was recorded ..."), seen in CI run 47515827361.
- **Rating** 1 to 5, or none; a website typed without its scheme gets https:// (farm/models/supplier.py:19, 146, 199-201;
  farm/forms/supplier.py:36-38).
- **Delivery time** (days, 0-365; 3 for a new supplier and for those that existed when it came): how long an order
  takes to arrive, inherited by the feeds it makes; the feed plan orders that many days before the stock runs out
  (farm/models/supplier.py:159-162, 202-205; feed-plan, chapter 11). Not walked here.
- **Contacts** are rows saved as a whole list, at most one primary (farm/models/contact.py:8, 11-35;
  farm/models/supplier.py:249-267; farm/resources/supplier.py:11-17).
- **Delete:** refused while a live record links to it with PROTECT: every link above but equipment ("1 feed still
  belongs to it.", core/softdelete.py:203-231, 248-255), and while a harvest's transport names it (a plain row the plan
  does not follow: farm/models/supplier.py:238-242). Its equipment is detached (SET_NULL: the piece keeps no supplier,
  and a restore does not give it back: only a unit's system is put back, core/softdelete.py:360;
  farm/models/tank.py:351); its contacts and its sites stay with it and come back with it. Walked: the mill with its feed
  is not deleted, and the confirmation says why.

### Species

- **The scientific name** is genus and species in Latin letters, an optional third word for a subspecies; it is written
  as "Salmo salar" whatever was typed, and is unique among live species whatever its case; the code is unique among live
  species (farm/models/species.py:12-19, 27-30, 113-123, 153-172, 245-248; farm/forms/species.py:112-116). Walked: "salmo
  SALAR" kept as "Salmo salar"; "Labrus sp." and the salmon's name in other letters refused. "Labrus sp" without
  its full stop passes the check, though the model says genus-level names are refused (4-G9).
- **The species catalogue** (farm/species_catalog.py:21-66: 9 grow-out species and 5 cleaner fish) fills in the empty
  fields of a species it knows when it is created or renamed: local name, family, the waters (only when none is ticked),
  the official code (a verified one only) and the cleaner-fish type. A typed value is never replaced; the page says what
  was filled (farm/forms/species.py:118-145; farm/resources/species.py:61-84). A catalogue species keeps its verified
  official code (farm/models/species.py:237-241). Walked: the salmon and the lumpfish filled in, the message word for
  word; Salmo trutta with SAL refused ("The official code of Salmo trutta is TRS.").
- **The official code** is what the Norwegian reports send; a species without one is marked "Missing" on the list
  (farm/models/species.py:66-68; farm/resources/species.py:108-111). Walked in the new look: the tilapia's "Missing".
- **At least one water** (fresh, brackish, sea) (farm/models/species.py:194-197, 227-228).
- **The size limit** (how many times heavier one batch may be than another in a unit, 1 to 1000): a new species left
  empty gets 2, a cleaner fish none, and the page says which (farm/models/species.py:142-145, 190-192;
  farm/forms/species.py:38-43, 125-128; farm/resources/species.py:64-70). Walked: salmon 2, lumpfish none, tilapia 2.
- **The assumed water temperature for withdrawal** and **the optimum temperature for rations** (0 to 40 °C, empty
  allowed) are the farm's assumptions; the first counts the degree-days of a day with no measured water, the second is
  what a ration is read at with no measured water and no profile (farm/models/species.py:70-79, 134-141, 182-189). Both
  are logged. Walked: 4 and 12 °C set on the salmon's form as the page draws it; the log has the two fields and nothing
  else.
- **Whether a species is a cleaner fish** is fixed once its fish have been stocked (farm/models/species.py:229-236).
- **Status:** active and experimental species are offered for new batches; inactive and discontinued ones are refused
  (farm/stock/services.py:104, 489). Chapter 7 walks it.
- **An edit goes through the withdrawal guard**: a species' assumed temperature changes the degree-days of its fish's
  withdrawals, so the edit page asks first when fish are reached (farm/resources/withdrawal_input.py:8-20;
  farm/resources/species.py:27-32). No fish yet: nothing asked here; chapter 10 walks it.
- **Delete:** refused while a withdrawal holds fish of it (farm/models/species.py:214-222) and while batches, feeding
  protocols, temperature profiles or experiments name it (PROTECT: farm/models/stock.py:257;
  farm/models/feeding_protocol.py:103; farm/models/temperature_profile.py:43; experiments/models.py:95). Its water
  limits and its handling rules go with it and come back with it (farm/models/water.py:325; farm/models/handling.py:69).
  Its feeds' suitability rows, its medicines' withdrawal rows and its card template rules stay, out of sight, and count
  again when it is restored (farm/models/feed.py:281-286, 308-309; farm/models/health.py:193-221;
  monitoring/models.py:318-329); the slaughter facilities, library documents and knowledge entries that name it keep the
  link, which stops counting until it is restored (farm/models/harvest.py:73; knowledge/models/document.py:112;
  knowledge/models/entry.py:65; core/softdelete.py:57, 206-209). Walked: the tilapia deleted with its temperature
  limit, both restored.

### Feeds

- **Name (any case) and code unique among live feeds** (farm/models/feed.py:196-203).
- **Manufacturer:** a live supplier of feed, or none (farm/models/feed.py:144-153). Walked: the vet offered as the
  grower's manufacturer is refused by the form's list.
- **The analysis as fed:** protein, fat, carbohydrate (NFE), fibre, ash and moisture together at most 100 %, the error on
  the last part given; phosphorus at most the ash; the digestible energy at most the gross; each also a database check
  (farm/models/feed.py:21-49, 212-221, 236-252). Walked: 46 + 24 + 12 + 1 + 8 + 8 = 99 accepted; protein 48 (101)
  refused on moisture. The pellet is 0.01 to 100 mm, the column a feeder's calibrations use, and the energy at most 40
  MJ/kg (farm/models/feed.py:27-33).
- **Price per kg with its currency**, both or neither (farm/models/feed.py:178-180, 222-228, 248-250). The price is shown
  and read by nothing (4-G4).
- **Its own delivery time** (days, 0-365, empty: its manufacturer's): the one rule is the feed's own days, else its
  manufacturer's, else none, and the feed plan then says so rather than assume one; the form says which is in force
  (farm/models/feed.py:183-184, 254-262; farm/forms/feed.py:74-81). Not walked here.
- **Suitable for:** rows of species, life stage and weight band (from the lower weight up to, not including, the upper),
  one per species and stage, at most 50, saved as a whole list and logged on the feed (farm/models/feed.py:289-354;
  farm/forms/feed.py:87-121; farm/resources/feed.py:16-46). Walked: Fry 5–50 g and Smolt 50–150 g; two Fry rows refused
  ("Two rows have the same species and life stage."); the log's words. The bands of two stages of one species may
  overlap: nothing checks it.
- **Status:** only active feeds are offered for a feeding, a feeding protocol and a delivery, and the feeding service
  refuses another (farm/forms/feeding.py:83; farm/forms/feeding_protocol.py:164; inventory/forms.py:229;
  farm/feeding/services.py:67).
- **An edit goes through the withdrawal guard** (a feed's type decides whether a medicated feeding holds the fish)
  (farm/resources/feed.py:66-71).
- **Delete:** refused while a feeding record names it, while the store keeps an item of it (PROTECT:
  farm/models/feeding.py:65; inventory/models.py:160-161) and while a feeding protocol's table uses it (a plain row:
  farm/models/feed.py:264-274). A store item is never deleted (inventory/screens.py:18), so a feed once delivered or
  given a reorder level can never be deleted, even with no stock: it is set inactive. Its suitability rows stay with it
  and come back with it.

### Medicines

- **A sea-lice medicine names its substance as Mattilsynet's lice report has it; other kinds have none.** A strength
  needs its unit and a unit its strength. Both are model rules with the error on the field to change, and database checks
  (farm/models/health.py:76-97, 149-186). Walked: a lice medicine without its substance, an antibacterial with one, a
  strength without a unit, each refused on its field.
- **Name unique among live medicines, any case** (farm/models/health.py:150-151).
- **Manufacturer:** a live supplier of medicines and vaccines (farm/models/health.py:133-139).
- **Prescription only** is ticked by default and shown on the list (farm/models/health.py:132;
  farm/resources/medicine.py:138-140). A treatment with such a medicine asks for its prescription (4-G2).
- **Withdrawal:** rows per species, or one row for every species without its own; degree-days, days or both (the later
  end wins), 0 meaning none; the farm's safety margin on top, applied as value × (1 + margin ÷ 100) rounded up; one row
  per species, at most 50 (farm/models/health.py:193-271; farm/health/withdrawal.py:125-175; farm/forms/health.py:96-152).
  Each row says where it is from, the product text or the vet; one the vet has set counts for at least the platform's
  minimum in degree-days (500 unless changed; LAW-4).
  A species with no row (and no row for every species) is held with an unknown end **for the days of the
  platform's setting after the course's last day (180 unless changed) and until that minimum in degree-days is
  reached, then freed with no warning** (withdrawal rule
  8: farm/health/withdrawal.py:65-73, 397-425; core/models.py:458-459); a degree-day row never gives up. A medicine is
  used with no row at all (4-G6). The Medicines pages said the fish wait "until a withdrawal is added"; they now say
  what the rule does (fixed red-first, 4-G6). Nothing is seeded. Walked: every
  species 7 days; Atlantic salmon 150 degree-days + 12.5 % = 168.75, rounded up to 169; two rows for the salmon refused
  ("Two rows are for the same species."); the log's words.
- **A change of the withdrawal of a medicine already given** is logged as critical and goes through the withdrawal guard,
  which asks before it moves a course's end (farm/resources/medicine.py:37-56). Chapter 10 walks it.
- **Status:** an inactive medicine is refused for a new treatment (farm/forms/health.py:268; farm/health/services.py:114).
- **Delete:** refused while a treatment names it (PROTECT, farm/models/health.py:117, 338). Its withdrawal rows stay with
  it and come back with it (farm/models/health.py:216).

### Weight sources

- The platform's **Manual sample** (code `manual`) is what a weighing that names no source means; it is made by
  migration 0054 (the model's comment says 0052) and kept by the database and by its delete refusal ("It is the source of
  a weighing that names none: it is kept.") (farm/migrations/0054_weight_source_and_step_rules.py:20-28;
  farm/models/stock.py:422-468). Walked: the list has it with 0 weighings; its delete is refused.
- **The code** is chosen once (the field is disabled on edit) and unique over all sources, deleted ones too; the name is
  unique among live ones (farm/forms/weight_source.py:16; farm/models/stock.py:442-448). Walked: `manual` refused for a
  new source, said above the form (4-G5); the camera's code posted on edit is not taken.
- **Delete:** refused while a weighing names it, voided ones included (`weighings` is not live-only); the list counts
  the live ones only, so a source named only by voided weighings reads 0 there and is still refused
  (farm/models/stock.py:459-468, 506; farm/resources/weight_source.py:29-35).

### Water limits

- **Per species, parameter and water type** (any water, or one water type), one live row each; a row for the unit's water
  type wins over the row for any water (farm/models/water.py:313-356). Walked: the same species, parameter and water
  again refused.
- **Four bounds**, any of them open, at least one given, going up: critical below ≤ warning below ≤ warning above ≤
  critical above; each inside the parameter's plausible range and at its precision (farm/models/water.py:259-282,
  349-382; farm/water/parameters.py:79-151). A value on a bound is in the inner band. Walked: oxygen 5, 7, 15, 20 mg/L
  accepted; a critical below 8 above the warning 7 refused; pH 13 refused ("Between 2 and 12 for this parameter."); pH
  6.125 refused ("At most 2 decimals for this parameter."); a temperature of 16.25 refused ("At most 1 decimal for this
  parameter.", 4-G3).
- **The parameters a limit is set on:** the 15 measured ones and the worked-out NH₃-N; NH₄-N takes none
  (farm/water/parameters.py:150-151).
- **Nothing is seeded**; the list warns about the fish kept today that no limit judges (farm/models/water.py:321-322;
  farm/resources/water_limit.py:61-69). No fish yet here: chapter 9 walks the warning.
- **The parameter's unit and range** are said on the form once it is chosen; the form is drawn again when it changes
  (farm/forms/water.py:462-494).

### Water freshness

- **One row per water parameter** (17: the 15 measured, NH₃-N and NH₄-N), seeded by migrations 0037, 0042 and 0044,
  never deleted: the database refuses a delete and a soft delete; of an insert it refuses only a second row for a
  parameter, and what keeps rows from being added is that no page adds one (farm/models/water.py:285-307;
  farm/migrations/0037_water_freshness.py:10-17; farm/migrations/0051_water_freshness_kept.py; core/operations.py:156). The tab offers only Edit (farm/resources/water_freshness.py:17). Walked:
  17 rows; no add or delete page.
- **1 hour to a year** (8760 hours) for every parameter, oxygen and temperature included (4-G8): a database check,
  said above the form, not on the field (farm/models/water.py:302-305;
  farm/water/freshness.py:26). Walked: 0 and 8761 refused, the message above the form.
- **A change takes effect at once:** the rows are read again after a save and at every request
  (farm/apps.py:19-30; farm/water/freshness.py:42-69). Walked: oxygen 24 → 12 hours, read as 12 right after.
- What it changes (stale values, alarms, a worked-out value never fresher than its oldest input) is chapter 9's.

## 4.3 Who may

Each list is an area of the role matrix with Read, Create, Edit and Delete; Water freshness has Read and Edit only
(config/access.py:19-35). The platform admin has every right. Walked: the team lead (no right on any of them) is refused
the supplier and species create pages (403). Not walked: a person with a reference-data role and no other: every
reference record of this chapter is made by the platform admin (the store's "allowed" side is walked in chapter 5 with
a non-admin role).

## 4.4 What is logged

Every create, edit, delete and restore of these records, with every field of its form (core/crud.py:640-643): nothing
of these forms is left out of the log. A supplier's own e-mail and phone, and a contact's, are private: the log says one
was set, never the text (farm/resources/supplier.py:29-31; farm/resources/contact.py:20-38). The row lists (contacts,
suitability, withdrawal) are logged on their record, the list before and after in words (core/crud.py:470-482).
Walked: the supplier's private e-mail; the contact named, its address kept out; the salmon's two temperatures; the
suitability and withdrawal lists word for word; the freshness change.

## 4.5 Both looks and three languages

Walked (`test_both_looks_and_three_languages`): the species in both looks with the official code's "Missing" and the size
limits (2×, No check); the feed's price and the medicine's margin as each language writes a decimal (18.50 / 18,50 NOK;
12.5 / 12,5 %), in both looks; the menu's words in English, Norwegian and Turkish.

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 4-G1 | **medium** (the store's deliveries FIXED, audit of 2026-12-26: one from a blocked or suspended supplier is asked with a tick, stored and logged critical, 5-G2; the other links are as they were) | **A supplier's status is only a label.** The form says "Blocked: never buy from it", yet a blocked or suspended supplier is offered and accepted everywhere a supplier is chosen: a feed's or a medicine's manufacturer, equipment, bought fish, a treatment's vet, a harvest's transport, the store's deliveries and returns. The lists only add "· Blocked" after its name, and the store's write path checks only that the supplier is live and supplies the category. Walked as it is: the blocked vet taken as Test Salmosan's manufacturer; the other links read, not walked. Owner decision: refuse a new purchase from a blocked supplier (and a suspended one?), or warn. Not fixed here. | farm/forms/supplier.py:34-35; farm/forms/feed.py:71-73; farm/forms/health.py:23-27; farm/forms/stock.py:393, 693; farm/forms/harvest.py:25; farm/forms/equipment.py:133; inventory/forms.py:165-175; inventory/services.py:301-309 |
| 4-G2 | low-medium; closed by the health fixes of 28.12.2026 (chapter 10, 10-G2) | **"Prescription only" is a label.** A treatment with such a medicine is recorded without "Prescribed by" or the prescription number, though the form's help says the number is for a prescription-only medicine. To be checked with treatments in chapter 10. | farm/models/health.py:132, 351-352; farm/forms/health.py:254; farm/health/services.py:229-230, 268 |
| 4-G3 | low (**FIXED on this branch**) | **"At most 1 decimals"**: the precision refusal of a water limit and the limit tab's help, and a water sample's refusal of a value or a phosphate with too many decimals, had no plural form, so the seven parameters kept to one decimal (temperature, oxygen saturation, CO₂, nitrate, TGP, salinity, turbidity) read "1 decimals" (nb "1 desimaler"). Now said with ngettext in all four places, Norwegian with both forms, Turkish with its one. Red first: CI run 47662782841 (ref `ci/behaviour-ch04-05-red`, head b6c79a72: the tests without the fix) failed on "1 decimals" in English and "1 desimaler" in Norwegian, for the limit (through the page and the model), the tab's help and a sample's value; the tab help's Norwegian line and the phosphate's stood after a failing assertion and were not seen red on their own. | farm/models/water.py:374-377; farm/forms/water.py:491-494; farm/water/services.py:82-86, 94-98, 182; farm/tests/test_decimals_said.py |
| 4-G4 | low | **The feed's price per kg is read by nothing.** The store values stock at what the deliveries cost (chapter 5), so the two prices of one feed can disagree without a word. | farm/models/feed.py:178-180; farm/resources/feed.py:165; inventory/read.py:195-208 |
| 4-G6 | **medium** (food safety) | **A medicine is used with no withdrawal row, and its hold lapses after 180 days.** The rows are a list of their own and a treatment does not ask for one; with no row for the fish's species (nor one for every species) the fish are held with an unknown end for the days of the platform's setting (180 unless changed) after the course's last day, then freed with no warning; only the Treatments page lists such a course as unresolved. (Since LAW-4 never before 500 degree-days.) Whether 180 days frees fish before a real withdrawal ends depends on the product (in water at 3-4 °C, 180 days are 540-720 degree-days): the vet's to say. The pages said the fish wait "until a withdrawal is added": **fixed red-first on this branch** (the three texts say what rule 8 does, both looks, nb and tr; red CI 47663861588, ref `ci/behaviour-ch04-05-red-f1`, head cb94b768: the classic list and the edit page red in all three languages; the new look's props, asserted after them, were not seen red on their own). The rule itself is an owner decision: refuse (or ask before) a treatment whose medicine has no row for the fish's species. | farm/health/services.py:102-120; farm/health/withdrawal.py:65-73, 397-425; core/models.py:458-459; farm/resources/medicine.py:24-31, 118-124, 129-134; templates/farm/medicine_list.html:26, 44; farm/tests/test_withdrawal_ceiling_said.py |
| 4-G7 | low (food safety; walked in chapter 10: 30 °C taken for salmon, a past day counted at the cap); closed by the health fixes of 28.12.2026: a value above the species' optimum temperature, or with no optimum to hold it against, is said after the save, never refused (`Species.assumed_temperature_doubt`) | **The assumed water temperature for withdrawal has no plausibility check for the species** (0-40 °C for any). On a past day with nothing measured it counts at that temperature, capped by the coldest mean measured in the 7 days before the gap; with no measurement at all it counts uncapped (salmon assumed at 12 °C on a site with no samples accrue degree-days three times faster than at 4 °C). Logged and guarded. | farm/models/species.py:21, 134-137; farm/water/degree_days.py:24-31, 484-490 |
| 4-G8 | closed 27.12.2026 with 9-G3 (was medium) | **Water freshness may be up to a year for every parameter, oxygen and temperature included.** A slip (2400 for 24) keeps a manual oxygen sample "fresh" for as long as the pages and the alarms read back, 30 days, and silences the critical "no fresh oxygen" meanwhile; a probe keeps its channel's own freshness. It was logged as normal and nothing asked; now a longer one is asked with one box and logged as critical (farm/forms/freshness.py). | farm/water/freshness.py:26; farm/models/water.py:302-305 |
| 4-G5 | low | **Two refusals are said above the form, not on their field:** the freshness hours (the database check's message; the form field has no bounds of its own), and a weight source's code already taken (its unique constraint holds over deleted sources too, so Django checks it, where the live-only codes of the other lists are put on their field by core/crud.py). Walked, both. | farm/models/water.py:302-305; farm/forms/water.py:889-900; farm/models/stock.py:445-446; core/crud.py:255-284 |
| 4-G9 | nit | **"Labrus sp" (no full stop) passes the scientific-name check**, though the model says genus-level names are refused; only "Labrus sp." is (walked). | farm/models/species.py:12-14 |

Not gaps, by design: nothing is seeded for water limits or medicine withdrawals (the farm and its vet enter them; what
holds fish meanwhile is 4-G6); the catalogue fills in only empty fields; a deleted species' feed and withdrawal rows
wait for its restore.
