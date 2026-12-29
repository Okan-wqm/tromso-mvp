# Chapter 2: sites, production departments, systems, tanks, ponds and cages, sampling points, the sites' clocks

Part of the behaviour catalogue (owner, 2026-11-27). Read from the code at `main` f3794bf8 (2026-12-04), on the branch
`wip/behaviour-ch02-03`; every claim cites the file and line it was read from. The end-to-end walk of this chapter is
`FarmStory.chapter_02` in `farm/tests/story_ch02_03.py`, run by `farm/tests/test_e2e_ch02_03.py` after chapters 0 and 1.

## 2.1 Pages and actions

Sites are in the Company panel; the rest are in Production > Setup > Facility structure (config/navigation.py:179-189).

| Page (address) | Actions | Right (role matrix area) | Code |
|---|---|---|---|
| Sites (`/sites/`) | list (cards), search by name, code or region, create, edit, delete; Contacts tab (a row list) | Sites (config/access.py:8) | farm/resources/site.py:11-77, farm/forms/site.py, farm/models/site.py:33-271 |
| Production departments (`/production-departments/`) | list, site filter (with "without a site"), create, edit, delete | Production departments (config/access.py:10) | farm/resources/production_department.py:12-75, farm/forms/production_department.py, farm/models/production_department.py |
| Systems (`/systems/`) | list in tree order with each system's count of units, site, department and status filters, create, edit, delete | Systems (config/access.py:11) | farm/resources/system.py:29-131, farm/forms/system.py, farm/models/system.py |
| Tanks, ponds & cages (`/tanks/`) | list, search by name, code or regulatory unit ID, filters by site, department, system, kind, status and water type, create, edit, delete | Tanks, ponds & cages (config/access.py:13) | farm/resources/tank.py, farm/forms/tank.py, farm/models/tank.py |
| Sampling points (`/sampling-points/`) | list (with a notice for each owner whose outlet shares are not 100 %), filters, create, edit, make inactive, delete | Sampling points (config/access.py:18) | farm/resources/water_point.py, farm/forms/water_point.py, farm/models/water_point.py |
| Production > Team (`/production/team/...`) | the HR pages of chapter 1 for the people placed in a production department: Team list, organisation chart, Today, schedule (with Crew), leave, attendance, overview | as in chapter 1, plus All production (Employees) and Crew (Shift schedule) | hr/urls.py:11, 36-37; config/navigation.py:165-178 |
| Admin (`/admin/farm/...`) | read-only lists; Restore for sites, departments, systems, units, points and equipment | staff | farm/admin.py:9; core/admin.py:26-72 |

There is no export. A unit's water page, chart and drawer are chapter 9's; its stock is chapter 7's.

## 2.2 Rules

### Sites
- Name, code and lokalitetsnummer (5 digits) are each unique among live sites. The organisation number is 9 digits,
  typed with or without spaces, the first 8 or 9 and the last its check digit (farm/organisation.py; farm/models/site.py:184-239; farm/forms/site.py:28-37).
- **Coordinates** come in pairs, and a sea cage site needs them. Altitude is 0-5000 m: it sets the air pressure the
  oxygen saturation is computed from (farm/models/site.py:17-24, 225-235); the form says a sea cage's missing coordinates on
  each field first (farm/forms/site.py:96-107). Walked: the sea site refused without
  coordinates, then made with them.
- **Every site has a time zone.** A new site gets the company's, and the database refuses an empty one
  (farm/models/site.py:126-128, 236). The form offers six zones (farm/models/site.py:68-75), and the company's zone must
  be one of them: system check farm.E001 refuses to start the server otherwise (farm/checks.py:8-27), so the form's
  "the company's when it is not among them" (farm/forms/site.py:88-91) is never reached.
- **The site's clock is every unit's clock.** A unit reads the day and time of its department's site
  (`zone_of`, farm/models/site.py:246-250; farm/stock/dates.py:20-41). A figure over sites on different clocks counts
  each site on its own day (farm/clocks.py:1-57). Walked: the Sites list says each site's "Created" day on its own clock.
- **Delete** (farm/models/site.py:168-177; the plan core/softdelete.py:196-248 follows the links):
  - a site whose units have stock records is refused (set it to Closed instead); a Closed site takes no fish (2-G11,
    fixed): no stocking and no fish from another site; its units are left out of the stocking lists and buttons
    (`takes_fish_now`, `takes_fish`, farm/models/stock.py) and of a planned transport's destinations
    (farm/forms/harvest.py), each on the day in question (`Site.is_closed_on`: today, the plan's day, a booking's
    days; H2-11 of REVIEW-2 of core-fixes-3: a site closed from a later day takes fish and bookings until then), and the stock write path refuses every line that brings fish into one from anywhere but
    its own site, with the reason ("T-01 is on Bergen, which is closed, so it cannot take fish: set the site’s status
    to Active first.", farm/stock/services.py `_check_static`). Its own fish may still be moved and graded between its
    units while it winds down (`arrivals_from`, the move dialog's `destinations`; the coordinator's call on review 1 of
    core-fixes-1), leave, die or be harvested (farm/tests/test_site_structure.py `ClosedSiteTests`). No experiment's
    tank or loop on it is booked or offered ("T-01 is on Bergen, which is closed: nothing on a closed site is
    booked.", experiments/services.py `closed_site_refusal`). The first day it is closed is kept
    ("Closed from" on the site form, `Site.closed_on`, on its clock: open on the days before, so a site closed on the
    afternoon of a day fish came in is closed from the next day; left empty, today; none for a site Closed before farm
    0062_site_closed_on: closed on every day) and an arrival is judged on the site's
    status on its own day (`Site.is_closed_on`): fish stocked three days before the close are still taken, today's
    are refused. The write path locks the units' production departments and sites after the units
    (`_places_locked`, FOR NO KEY UPDATE), so a close waits for an arrival being recorded (`ClosedSiteRaceTests`, two
    real transactions), and an alarm naming the site is written meanwhile (`SiteLockStrengthTests`). A void of a loss or a move out of a Closed site is taken: the fish never left
    (`test_a_removal_from_a_closed_site_may_be_voided`);
  - a site with live units is refused ("3 units still belong to it.");
  - it is refused too while records point at it with PROTECT: sensor devices, holidays of that site, regulatory reports,
    experiments (sensors/models/device.py:30, 45; hr/models/scheduling.py:99; reports/models.py:58, 74;
    experiments/models.py:79, 94);
  - otherwise its departments (with their equipment), systems, storage locations, recurring tasks and alarm recipient
    rules go with it, and office departments on it lose their site (SET_NULL, hr/models/office_department.py:28).
  Walked: Test Site North with its three units is not deleted, and the confirmation says why.
- **Contacts** are a row list with at most one primary contact. Contact e-mail and phone are private in the log
  (farm/resources/site.py:11-40), and shown, as links that call and write, at the top of the site's read page
  (`/sites/<id>/view/`: the site's name on the list, for who may read and not edit; "View" on its form) and on the
  page of an alarm at the site, to who may read the site.

### Production departments
- Code is unique among live departments; the name is unique per site. A live department is on a site (a database
  check) (farm/models/production_department.py:69-90).
- **The site is fixed once the department is created** (farm/forms/production_department.py:13). A department left
  without a site is put back by the owner's rule (farm/models/production_department.py:92-141).
- **The Manager is chosen only by someone with Everyone or with Departments: Edit (the office departments).** Anyone
  else sees the field disabled, and a manager forged into their POST is ignored (farm/forms/production_department.py:43-47).
  Walked: a person who may edit production departments and holds some HR rights (Shift schedule: Read and Crew), but
  neither Everyone nor Departments: Edit, changes the capacity, and the manager forged into the POST stays as it was.
  - Departments: Edit (the office departments' right) opens this field too: a person who holds it and Production
    departments: Edit can make themselves the manager of a production department and reach its people (the same gap as
    1-G11, see 2-G6).

### Systems
- Code is unique per site. The department must be on the system's site, and the parent on the same site and not
  below the system (farm/models/system.py:100-122, 193-214). Walked: a north system in the sea site's department is
  refused.
- **Water layout** is the one place the water rules learn from (farm/models/system.py:125-191):
  - recirculating: RAS, biofloc, aquaponics;
  - flow-through;
  - separate water bodies: cages, ponds, raceways;
  - a hatchery, a nursery or "other" states its water flow, or it is not stated.
  - The list says which systems leave it unstated (farm/resources/system.py:19-23). Walked.
- **A new system starts with its "Loop" sampling point**, logged as the person's (farm/resources/system.py:42-46,
  farm/water/points.py:54-73). Walked.
- The list counts each system's units; nobody types the count (farm/models/system.py:227-236).
- **Delete** (2-G9, fixed): a system whose live units hold fish is refused, and so is one with a loop nested in it
  whose units do ("Units in it hold fish: move or harvest them first, or take those units out of the system.";
  neither named nor counted, as the plan is read as the system), besides a withdrawal and an experiment's booking
  (farm/models/system.py `delete_blockers`). Its empty units are taken out of it (SET_NULL), and **the restore of that
  delete puts them back**: the delete keeps each cleared link it may put back (`AuditedModel.relinked_on_restore`,
  `core.models.DetachedLink`), and the restore puts each back, logged on the unit, unless the unit was deleted, put
  into another loop or moved to another site since, or a medicine withdrawal its loop would change: it stays as it is,
  and the restore says why, in the reader's language and in the admin's Restore (core/softdelete.py `restore`,
  `_relink`; farm/tests/test_tanks.py `TankDeletePlanTests`).
- **A system fish on the farm lived in is not deleted once their units were moved out of it** (FAC-1; farm/models/system.py
  `_lived_in`): the water of that time is read from it. The refusal says to set it to Offline instead.
- **Its parent is kept over time** (FAC-V1; farm/models/loop_period.py `SystemParentPeriod`): another parent on the form asks
  "Moved on" and "It was entered wrongly", as a unit's system does (below). A parent gives the rations their temperature,
  never a withdrawal.

### Tanks, ponds and cages (units)
- **Kind** (tank, pond, cage) is chosen once (farm/forms/tank.py:100). Each kind has its own fields; the fields other
  kinds use stay empty, which the database checks (farm/models/tank.py:111-175, 275-317).
- **Every measure has bounds per kind**, in one table (farm/models/tank.py:152-166).
- **Computed, never typed.** Volume, water volume and max biomass are columns the database computes
  (farm/models/tank.py:235-257, 400-413):
  - water surface: circle π·d²/4; ellipse π·L·W/4; D-end (L−W)·W + π·W²/4; rectangle, square and raceway L·W; pond as
    entered; "other" = stated volume / depth;
  - volume = surface × depth, rounded to 0.001 m³;
  - water volume = surface × water depth;
  - max biomass = (surface × (water depth, else depth), rounded to 0.001) × max density, to 0.01 kg;
  - freeboard = depth − water depth (farm/models/tank.py:462-467).
- **The status machine** (farm/models/tank.py:180-202, 534-573):
  - a new unit starts as preparing, fallow, maintenance or inactive;
  - the allowed moves are in `TRANSITIONS`; maintenance → active and harvesting → active are the ways back for a unit with
    its fish still in it;
  - active and harvesting need fish; preparing, fallow, cleaning and inactive need none.
  Walked: preparing → inactive. A new unit posted as active is refused by the form's offered statuses (only those a new
  unit starts in, farm/forms/tank.py:152), before the model's own rule; that rule is the backstop, held by
  farm/tests/test_tanks.py.
- **While fish are in it**, its measures cannot change (farm/forms/tank.py:223-226) and it cannot be deleted
  (farm/models/tank.py:522-525).
- A unit with stock or water records stays on its site, and equipment with water records at its points on its own. Its regulatory unit ID is unique per site
  (farm/models/tank.py:484-516, 432-438).
- The system must be on the unit's site, and in its department when the system has one; a system with no department
  serves every department of its site (farm/models/tank.py:594-605; farm/forms/tank.py:177-184). Walked: a
  cage-department unit in a north loop is refused.
- **The system it is in is kept over time** (FAC-1; farm/loops.py, farm/models/loop_period.py `UnitSystemPeriod`): the water of
  a past day is read from the system the unit was in that day, for the withdrawal, the fasts, the rations, the water
  history, the charts, the replay and the alarms' history. Choosing another system on the form asks (farm/forms/loop.py):
  - **Moved on**: when, on the site's clock; empty is now. Not in the future, and not before its last move. On the day of the
    move both systems count, the lower for the withdrawal.
  - **It was entered wrongly**: it never was in the system it is taken out of; the days since that was entered are read from
    the one chosen.
  - A move now asks nothing of days gone by; the other two ask the withdrawal guard's question when they would free fish.
- A unit's code is unique company-wide among live units (farm/models/tank.py:425-428).
- **A new unit starts with its sampling points** (farm/water/points.py:23-29). Walked:
  - tank: inlet, middle, side outlet, bottom drain;
  - pond: inlet, middle, outlet;
  - cage: middle.
- Deleting or restoring a unit (or a system) waits while a medicine withdrawal still holds fish that were in it
  (farm/models/tank.py:515-520, farm/models/system.py:216-224); a system's delete also waits while its units hold
  fish (see Systems).
- Deleted, a unit keeps its points out of sight, and they come back with it (farm/models/water_point.py:135-144).
  Walked.

### Sampling points
- Each point has exactly one owner (unit, system or equipment), a kind from a fixed list, and a flow role (in, within,
  out) per kind (farm/models/water_point.py:41-101).
- **The kinds an owner may have** (farm/models/water_point.py:87-98):
  - tank: all six;
  - pond: inlet, middle, depth, outlet;
  - cage: middle and depth;
  - system and equipment: inlet, middle, outlet.
  Walked: a bottom drain on a cage is refused, by the form's offered kinds (farm/forms/water_point.py:82-84), before the
  model's rule (farm/models/water_point.py:305-308), which is the backstop held by farm/tests/test_water_points.py.
- A point's owner, and a system's site, are fixed once made (farm/forms/water_point.py:43; farm/forms/system.py:15).
- One active middle point per owner. Names are unique per owner, ignoring case (farm/models/water_point.py:195-210).
  Walked: a second middle point is refused.
- A depth point has a depth no deeper than its unit (farm/models/water_point.py:313-323); a flow is stated only at an
  inlet or outlet (the database check farm/models/water_point.py:182-186, and `tidy()`). Walked: the depth rule (the
  flow rule is held by farm/tests/test_water_points.py).
- **An owner's active outlet shares add up to at most 100 %** (farm/models/water_point.py:324-328). The list notes an
  owner whose shares do not add up to 100 (farm/water/points.py:88-102; farm/resources/water_point.py:162-166).
- The refusals' numbers are written as the list writes shares (`floatformat` −2, in the reader's language): fixed on this
  branch, red first (2-G1).

### Production > Team (the people of production departments)
- **Realm:** a person placed today in a live production department is a production person. Their HR pages are served
  under Production > Team; Company > HR keeps everyone else (hr/scope.py:11-14, 41-66). Walked: the two production
  people are on Production > Team's list and not on Company > HR's.
- A department's Manager reaches its people (hr/scope.py:77-95). Walked: the lead, manager of Test Hall A, plans its
  operator.
- **All production** reaches every production person, never an office person or a leave reason (config/access.py:94-98).
- **Crew:** under one's own week, the name, shift code and times of the colleagues in one's own production department,
  nothing more (hr/read.py:313-370; hr/resources/roster.py:71-81; config/access.py:103-106). Walked.
- **Team overview** is shown under Production > Team only to someone who leads production people, and refused at its
  address to anyone else (hr/scope.py:274-279; config/navigation.py:172; core/middleware.py:237-251). Walked.

## 2.3 Numbers worked out by hand (walked)

- **A circular tank,** d = 4 m, depth 1.5 m, water depth 1.2 m, max density 50 kg/m³:
  - surface π·16/4 = 12.566370614;
  - volume 12.566370614 × 1.5 = 18.849555921 → 18.850 m³;
  - water volume × 1.2 = 15.079644737 → 15.080 m³;
  - max biomass 15.080 × 50 = 754.00 kg;
  - freeboard 1.50 − 1.20 = 0.30 m.
  - The edit form shows them as saved (farm/forms/tank.py:262-265): English "18.850", "15.080", "0.30", "754";
    Turkish "18,850", "0,30".
- **A D-ended tank,** L = 10 m, W = 2 m, depth 1 m, no water depth:
  - (10 − 2)·2 + π·2²/4 = 16 + 3.141592654 = 19.141592654 m²;
  - volume 19.142 m³;
  - max biomass read on the depth: 19.142 × 50 = 957.10 kg.
- **A pond,** area 500 m², depth 1.2 m, water depth 1.0 m, density 20: volume 600.000 m³, water volume 500.000 m³, max
  biomass 500.000 × 20 = 10 000.00 kg.
- **A cage,** 50 m across, net 20 m deep, density 25:
  - π·50²/4 = 1963.495408494 m²;
  - × 20 = 39 269.908 m³;
  - × 25 = 981 747.70 kg.
- **Sampling points:** a tank 4, a pond 3, a cage 1, a system 1. The walk's 4 units and 3 systems make 4 + 4 + 3 + 1 + 3 =
  15 points.
- **Outlet shares:** a side outlet at 90 % plus a bottom drain at 10 % = 100, which is taken. A third outlet at 0.5 makes
  100.5, which is refused: "The outlets of TT-01 would take 100.50 % of its outflow: at most 100." In Turkish:
  "TT-01 çıkışları, çıkış akımının 100,50 % kadarını alırdı: en çok 100."
- **Two sites on two clocks:** at 16:00 UTC Oslo reads 17:00 on 18.11 and Tokyo 01:00 on 19.11. North (created at 09:5x
  UTC) is "Created 18.11.2026", and Sea (created at 16:00 UTC) is "Created 19.11.2026" (farm/resources/site.py:74-75).
- **Versions:** TD-01 was created at 1, went inactive at 2, was deleted at 3 and restored at 4.

## 2.4 What it logs

- Sites, departments, systems, units and points: create, change, delete and restore, with their fields. A unit's water
  origin was left out of its logged fields (2-G8, fixed): a unit's log is now every column its form saves
  (farm/resources/tank.py `logged_fields`, read from TankForm's own list) but the stated volume, which the volume
  shows. A guard, core/tests_logged_fields.py, holds every tab whose records crud writes: it changes each column a
  tab's form saves, alone, on a record of the test world and requires the tab's log to show it, and each column a row
  list's form saves (a site's contacts, an experiment's team) and requires what the list's log keeps to show it. It
  found a document's file, a team member's days (who reads a confidential experiment, and until when), a calibration's
  note and a lice report's sensitivity test's other substance left out; each is logged now. HR's service-written tabs
  log through their services and are outside it.
  - A unit's log also has its computed volumes and max biomass (farm/resources/tank.py `WORKED_OUT`).
  - A system's restore that puts a unit back in it is logged on the unit ({'System': [None, the system]}), as the
    delete's clearing was.
  - A point's log has every field it states (farm/water/points.py:29-31).
- The default points are logged as created by the person who made the owner (farm/water/points.py:54-73). Walked: the
  loop point's entry is the owner's.
- Contacts are logged as a row list, with private values (farm/resources/contact.py).
- **Versions and conflicts:** every one of these is an `AuditedModel`, so stale edits and stale deletes are refused
  (chapter 1, 1.9).

## 2.5 Both looks, three languages, empty states

- **New look:** every list of this chapter draws its rows from its tab's `list_rows` (sites as cards):
  farm/resources/site.py:52, production_department.py:49, system.py:78, tank.py:96, water_point.py:135. The site
  form's row lists draw as panels (farm/resources/site.py:42-45). Walked: the Sites cards; the units list in both looks
  (the same four codes, and TT-01's volume, water volume and max biomass as the list writes them: 18.85, 15.08, 754).
- **Languages:**
  - the units' page in en, nb and tr in both looks (the menu's Equipment, Sampling points, Production departments);
  - the tank form's computed values in English and Turkish;
  - the outlet refusal in English and Turkish.
- **Empty states:**
  - sites: "Add the first site; production departments, systems and tanks are set up under a site."
    (farm/resources/site.py:49);
  - production departments: "Production departments organise a site, e.g. a hatchery hall or a grow-out unit."
    (farm/resources/production_department.py:40).

## 2.6 Tests that hold the chapter

farm/tests/test_sites.py, test_site_structure.py, test_production_departments.py, test_systems.py, test_systems_next.py,
test_tanks.py, test_water_points.py, test_clocks.py, test_setup_lists_next.py, test_system_salinity.py; hr/tests
(test_production_team.py, test_crew.py, test_realm.py); and the walk `farm/tests/test_e2e_ch02_03.py`.

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 2-G1 | low (FIXED with this chapter) | **Two sampling-point refusals printed their numbers unlocalised** (`format(x.normalize(), 'f')`): "100.5" in Norwegian and Turkish where the list writes "100,50", and the unit's depth unlocalised ("1.5"). Now written with `floatformat(-2)`, as the list's share notice does. This is the same class as 1-G3. Red first: CI run 47381380668 (ref `ci/behaviour-ch02-03-red`, head 09ec83bc: the story without the fix) failed at the share's English sentence ("100.5" against "100.50"); the old code printed 100.5 in every language. The Turkish and Norwegian assertions came after the fix and were not seen red; the depth sentence went with the same fix, its red not shown on its own. | farm/models/water_point.py:320-328 |
| 2-G2 | low (for a Tromsø go-live: Europe/Oslo is offered) | **Six time zones only** (UTC, Oslo, Istanbul, London, New York, Tokyo), for the sites and for the company itself: the server does not start with another company zone (farm.E001), and the model's choices refuse another site zone. A farm elsewhere cannot be set up, though the tests run sites on ten zones. | farm/models/site.py:68-75, 128; farm/checks.py:8-27 |
| 2-G3 | low (FIXED by the facility fixer: water capacity, in use since and notes are on the site's form, the first two marked "Information only"; `is_active`, `facilities`, `settings`, `metadata` stay in the database, off the pages, with their reason in the data map) | **The Site table has columns no page writes or shows**: `is_active` beside `status`, `water_capacity_m3`, `established_date`, `facilities`, `settings`, `metadata`, `notes`. Two flags can disagree (the source's fault, removed elsewhere). | farm/models/site.py:101, 130-144 |
| 2-G4 | low | **A system's total volume and max biomass are typed, not summed from its units**, and nothing compares them. | farm/models/system.py:86-93 |
| 2-G5 | low | **Sampling points' flows and shares are design values**: there are no measured flows and no outlet→inlet links (the mass balance is not built). | farm/models/water_point.py:10-13 |
| 2-G6 | medium | **Departments: Edit opens the production departments' Manager field.** The guard lets in Everyone or Departments: Edit (the office departments' right). A person whose role holds Production departments: Edit and Departments: Edit can therefore make themselves manager of a production department and reach its people; with HR's rights besides (Shift schedule, Attendance, Leave requests: Edit) also their plans, attendance and leave types, sick leave included. This is the same gap as 1-G11 and belongs on the owner's list beside it. Not fixed here. | farm/forms/production_department.py:43-47 |
| 2-G7 | low | **Other unlocalised numbers of the same class (`format(x.normalize(), 'f')`)** in core/already.py:140-142 (the "already recorded" page's values), farm/resources/feed.py:13 and sensors/forms.py:156. They belong to chapters 4, 8 and 9: to be checked there, not widened here. | core/already.py:140-142; farm/resources/feed.py:13; sensors/forms.py:156 |
| 2-G8 | **medium** (FIXED on main by core-fixes-1) | **A unit's water origin changes with no activity-log row.** The unit form has `water_origin`, but the unit's logged fields (`LOGGED_FIELDS`) leave it out, and an update whose two snapshots are equal writes no row: the version moves, the log says nothing. Yet the origin decides how NH3 and CO2 are worked out and closes an alarm of its own. Fixed by rule: the unit's logged fields are read from its form (farm/resources/tank.py `logged_fields`), and every tab crud writes is held by the guard core/tests_logged_fields.py (each column a form saves, changed alone, must change the log; and each column a row list's form saves, its row's log line), which found three more of the class, now logged: a document's file replaced by one of the same name (red in CI run 47515600847), an experiment team member's days, a channel calibration's note and a sensitivity test's other substance (review 1 of core-fixes-1, M2). Red first: CI run 47513753328 (ref `ci/core-fixes-1-red`, head 603fc550): no entry for the origin's change; the guard named it. HR's service-written tabs log from their services' own lists, outside the guard. | farm/forms/tank.py:89-90; farm/resources/tank.py:14-18, 46-50; core/audit.py:350-355; farm/models/tank.py:363-367 |
| 2-G9 | **medium** (FIXED on main by core-fixes-1) | **A system whose units hold fish can be deleted.** Its delete asks only for a withdrawal; its units are detached (SET_NULL), so the units' own blocker (fish) is never asked. The units leave the loop, the loop's middle point and probe bindings go out of sight (a unit without its own sample read its water from them), and restoring the system does not put the units back in it: each is re-entered. Fixed: the delete is refused while a unit in it, or in a loop nested in it, holds fish (System.delete_blockers, en/nb/tr), and the restore of a delete puts back the units it took out (core.models.DetachedLink, `AuditedModel.relinked_on_restore`), saying in the reader's language what it leaves as it is (a unit deleted, moved or refused since); a restore that would put back a unit the person may not see (a sealed experiment's) is refused to them unnamed and keeps the link (review 1 of core-fixes-1, M1). Red first: CI run 47513753328 (ref `ci/core-fixes-1-red`, head 603fc550). Still open (review 1, L3, L4): a unit put into another loop and taken out again after the delete is put back by the restore; a unit edited into the loop while the loop is being deleted is not locked out. | farm/models/system.py:216-224; farm/models/tank.py:353-355; core/softdelete.py:196-225 |
| 2-G10 | **medium for sea sites**, low for a land-based go-live | **A cage's volume is a full cylinder (or box) down to the net depth**: a net with a cone at the bottom holds less (a 50 m cage, 15 m wall and 5 m cone: about 32 725 m³ against 39 270 stored, +20 %), so its density reads low and its max biomass high. Already an open owner question in the repo. Not fixed here. | farm/models/tank.py:247-257; farm/forms/tank.py:44; docs/aquaculture-platform-bugs.md:250-251; README.md:300-301 |
| 2-G11 | low-medium (FIXED on main by core-fixes-1) | **A Closed site still takes fish.** Site and system statuses are labels (lists, badges, overview counts); stocking asks only the unit's status and that the site is not deleted. The site delete refusal itself says "set its status to Closed instead". A closed locality stocked by mistake is recorded on it. Fixed: `TAKES_FISH` and `takes_fish` leave out a unit on a Closed site, so do a planned transport's destinations, and the stock write path refuses any line that brings fish into one from anywhere but its own site, with the reason in en/nb/tr; no experiment's tank or loop on it is booked or offered (the places and a replacement). Its own fish may still be moved and graded between its units, leave, die or be harvested (the coordinator's call on review 1 of core-fixes-1, L5). Red first: CI run 47513753328 (ref `ci/core-fixes-1-red`, head 603fc550). Review 1's L5, closed on wip/core-fixes-3 (red in run 47685328132): an arrival is judged on the site's status on its own day (`Site.closed_on`, `is_closed_on`); the write path locks the arriving units' departments and sites after the units, so a close waits for it; a void of a removal on a Closed site is taken by decision (the fish never left). Only the latest close is kept: a site opened again takes back-dated arrivals of an earlier closed spell. REVIEW-2 of core-fixes-3 (H2-11, red in `ci/core-fixes-3-red-r2-h211`): one rule, every reader asks `is_closed_on` for the day in question (`takes_fish_now` replaces `TAKES_FISH`); a site closed from a later day takes fish and bookings until then. | farm/models/stock.py:153-161; farm/models/site.py:175 |
| 2-G12 | low-medium | **A site's time zone can be changed at any time, with records in place**: day-dated records (feedings, stock operations) keep their day, while moments (a water sample's time) are read on the new clock, so a sample and a feeding of one day can fall on two. What it does to the probe-day closings is not tested. The change is logged. Owner decision: lock the zone once a site has records, or warn. Not fixed here. | farm/models/site.py:128; farm/models/feeding.py:63; farm/models/stock.py:335; farm/forms/water.py:306 |
