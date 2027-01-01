# Chapter 3: equipment, equipment types, maintenance

Part of the behaviour catalogue (owner, 2026-11-27). Read from the code at `main` f3794bf8 (2026-12-04);
every claim cites the file and line it was read from, as the lines stood then. The end-to-end walk of this chapter is
`FarmStory.chapter_03` in `farm/tests/story_ch02_03.py`, run by `farm/tests/test_e2e_ch02_03.py` after chapters 0-2.

## 3.1 Pages and actions

| Page (address) | Actions | Right | Code |
|---|---|---|---|
| Equipment (`/equipment/`, Production > Setup > Facility structure) | list in tree order (parts under their parent) with each piece's number of parts; search by name, code or serial number; filters by site, department, system (or "linked to no system"), category, type and status; create, edit, delete; a Feed calibration tab for feeders (`/equipment/<id>/calibrations/`) | Equipment (config/access.py:12) | farm/resources/equipment.py:18-211, farm/forms/equipment.py, farm/models/equipment.py:80-211 |
| Equipment types (`/equipment-types/`, Production > Setup > Reference data) | read only: each type with its category, whether active, its technical fields, and how many pieces of equipment are of it (a link to the Equipment list filtered by the type, for who may read equipment); filter by category. The types are reference data that migrations write from the catalogue; a read-only list in Django's admin too | Equipment types: Read (config/access.py) | farm/equipment_types_page.py, farm/equipment_types.py:1-20, farm/models/equipment.py:19-77, farm/admin.py:12-18 |
| Maintenance | **no maintenance record of its own** (GAPS 3-G1). What exists: a (recurring) task in the Maintenance category placed on the piece of equipment itself (a task's place may be a site, a department, a system, a unit or equipment), and the statuses: Maintenance and Repair of equipment, Maintenance of units and systems | Tasks, Recurring tasks (chapter 12b) | tasks/models.py:43-46, 92, 177, 345; farm/models/equipment.py:93-99; farm/models/tank.py:24-31; farm/models/system.py:55-59 |
| Admin (`/admin/farm/equipment/`) | read-only list; Restore of a deleted piece, as on Deleted records (its parts come back with it) | staff | core/admin.py:26-72 |

There is no export.

## 3.2 Rules

- **Type and category.** A piece of equipment has a type from the catalogue. The form's category narrows the types, and
  a type from another category is refused (farm/forms/equipment.py:162-169).
  - A type no longer offered is made inactive, and its equipment keeps it (PROTECT) (farm/models/equipment.py:19-28,
    112-114).
- **Technical specifications.**
  - The chosen type's schema decides the fields of the Specifications tab, and the values are checked against it on
    every save: types, bounds, choices (farm/models/equipment.py:142-143; farm/forms/equipment.py:138-160).
  - The field names carry the type's code, so a value typed for one type never fills another's.
  - Numbers are stored as JSON numbers (core/schema.py:114-129).
  - Walked: a pump with a flow of 120 m³/h and a head of 8 m; a negative flow refused.
- **Site.** The site comes from the production department. The systems, the parent and the parts are checked against
  it on every save: a parent on another site, a part of itself, or nested under itself is refused
  (farm/models/equipment.py:183-210). A system link on another site is refused (farm/models/equipment.py:252-258).
  - Walked: a link to the sea site's cage line refused (the model's rule). The pump put under its own part is refused by
    the form's parent choices, which leave out its own parts (farm/forms/equipment.py:120-122), before the model's rule
    (the backstop, held by farm/tests/test_equipment.py).
- **System links** (farm/models/equipment.py:216-258; farm/forms/equipment.py:172-188):
  - **a piece serves at least one system** ("Choose at least one.", farm/forms/equipment.py:39-45, core/links.py:67,
    101-102); a piece whose systems were all deleted since is listed under "linked to no system";
  - each link has primary, role and criticality 1-5;
  - one link is primary, and each system is linked once;
  - the links are saved as a whole list;
  - links to deleted systems are dropped at the next save, and the form says so (farm/forms/equipment.py:107-115).
- **Unique among live equipment:** the code, and the serial number when one is given. The warranty cannot end before the
  purchase date (farm/models/equipment.py:150-171). Walked: a second "SN-0001" refused.
- **Supplier:** only a live supplier of equipment and spare parts. That supplier keeps the category while equipment is
  bought from it (farm/models/equipment.py:118-130).
- **Feeder calibrations** (feeders only) (farm/models/equipment.py:261-309; farm/resources/equipment.py:18-48):
  - per feed size: grams per shot (0.1-100 000) and silo capacity (0-100 000 kg);
  - feed sizes are unique, at most 50 rows, saved as a whole list.
  - The type cannot be changed to a non-feeder while calibrations exist (farm/models/equipment.py:205-208).
  - Walked: two calibrations saved (3 mm 25 g, 4.5 mm 40 g); the feeder refused as a pump.
- **Delete:** a deleted production department takes its equipment with it, and a deleted piece takes its parts. A
  deleted system leaves the links in place (farm/models/equipment.py:101-110). Restoring a piece brings back the parts
  its delete took (core/softdelete.py:332-352, 355-432). Walked.
- **Sampling points of equipment.** None are made by default; the person adds an inlet, middle and outlets
  (farm/water/points.py:4-8, 34-40; chapter 2).
- **Maintenance as it works today** (tasks/models.py:241-282; tasks/services.py:237-277):
  - a recurring task placed on the equipment, in the Maintenance category;
  - its tasks are made from its first day to 14 days after the site's today (Platform settings › Tasks, `task_ahead_days`).
  - Walked, worked by hand: every 7 days from Wednesday 18.11.2026 gives 18.11, 25.11 and 02.12. The next, 09.12, is past
    18.11 + 14 = 02.12.

## 3.3 What it logs

- **Create, change, delete and restore**, with these fields (farm/resources/equipment.py:76-95):
  - the type, as a catalogue name translated when shown;
  - the systems as one line. Walked: "Test Loop 1 (TL1): primary, main pump, criticality 4";
  - each specification under its own label.
- **A status change** is logged with old and new values. Walked: Operational → Maintenance → Operational, two entries,
  each posted from the pump's form as the page draws it (its systems' rows, specifications and hidden version).
- **A calibration list** is logged as a row list, one line per row: "3.00 mm Starter: 25.00 g per shot, silo 250.00 kg"
  (farm/resources/equipment.py:43-48).
- **Versions and conflicts:** an `AuditedModel` like the rest (chapter 1, 1.9).

## 3.4 Numbers

- **Tree order** and the count of parts per piece (farm/resources/equipment.py:118-124). Walked: the motor listed as
  "part of TMP-1".
- **The calibrations' grams per shot** are read by feeding in chapter 8, which is where their numbers are checked.
- **The service's due days** (3.2).

## 3.5 Both looks, languages, empty state

- **New look:** the list draws its rows from `list_rows` (farm/resources/equipment.py:158). The form's calibration
  panel shows only for a feeder (farm/resources/equipment.py:62-69). Walked: the three pieces on the new look's list.
- **Empty list:** "Pumps, filters, feeders, sensors and generators of a production department, linked to the systems
  they serve." (farm/resources/equipment.py:137-138).
- **Languages:** the catalogue's texts are msgids, translated when shown (farm/equipment_types.py:17-18).

## 3.6 Tests that hold the chapter

farm/tests/test_equipment.py (types, specifications, links, calibrations, parts, delete and restore),
farm/tests/test_setup_lists_next.py, tasks/tests/test_series.py, and the walk `farm/tests/test_e2e_ch02_03.py`.

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 3-G1 | medium (for a real farm) | **No maintenance log of equipment.** Planned maintenance is a recurring task placed on the equipment, and that works. What is missing: a service record (what was done, parts, hours, cost), operating hours, and "last service / next due" on the equipment's own page. The model says the source's maintenance schedule and operating hours were not ported, and units lost their maintenance dates. A completed maintenance task is the only trace. | farm/models/equipment.py:89-91; farm/models/tank.py:340-342; tasks/models.py:177, 345 |
| 3-G2 | low | **A farm cannot add an equipment type**: a type missing from the catalogue needs a code change and a migration. That goes against the rule that reference data a farm would change is editable. The Equipment types page says what to do meanwhile: "Other equipment", and tell the platform admin. | farm/models/equipment.py:19-28; farm/equipment_types.py:1-5 |
| 3-G3 | closed | No sensor is chosen on a piece of equipment's own form (the source had one). In the Sensors panel a channel is bound to a sampling point, a system or a piece of equipment, and a device may say which piece of equipment it is. | sensors/models/binding.py `Binding.equipment`; sensors/models/device.py `Device.equipment` |
| 3-G4 | low | **No price or location on equipment** (not ported; operating hours: 3-G1). | farm/models/equipment.py:89-91 |
