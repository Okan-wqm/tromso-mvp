# Chapter 12a: the regulatory reports that read the book — what is due, a site set up, the planned-slaughter notice, a listed disease

Part of the behaviour catalogue (owner, 2026-11-27; the plan's chapter 12 split by the coordinator on 2026-12-12: 12a the
reports, 12b tasks, messages and knowledge, 12c experiments and confidentiality, each its own chapter later). Read from
the code at `main` 8b8c4fa0, on the branch `wip/behaviour-ch11-12`; every claim cites the file and line it was read from.
The end-to-end walk of this chapter is `HarvestReportStory.chapter_12` in `farm/tests/story_ch11_12.py`, run by
`farm/tests/test_e2e_ch11_12.py` after chapters 0-11.

Where the inputs come from: the sites (chapter 2), the species' official codes (chapter 4), the fish and the book
(chapter 7), the lice counts and the health events (chapter 10), the harvest plan and the slaughter facilities (chapter
11).

**Not walked here**: filing a periodic report and what it freezes (the disease notice's filing is walked), a correction, the exports and the print page, the questions
for the authority, the yearly duties outside the system, closing a due row with a reason, and every report's figures
but the planned slaughter's (the monthly biomass, the smolt, the cleaner fish, the sea lice, the yearly stock, an escape,
a welfare event).

## 12a.1 Pages and actions

Under Production › Reports (config/navigation.py:140-145). Right: **Regulatory reports**, whose Read also shows and
exports the farm figures a report is computed from (config/access.py:76-80).

| Page or dialog | What it does | Where |
|---|---|---|
| Regulatory reports (`/reports/`) | What is due (each row with its deadline and an overdue mark, the draft already started), the sites not set up for reports, the reports and notices kept, a tab per kind (the urgent notices first, then the scheduled reports), filters by kind, site and status. | reports/resources.py:163-166, 224-253; reports/kinds.py:88-93 |
| New report (`/reports/new/`) | Started from a due row (its kind, its site or facility, its period, or the health event or escape it is about), the person as its contact. | reports/resources.py:193-221; reports/due.py:55-68 |
| A report (`/reports/<pk>/view/`) | What it says (as filed, once it is; else as the records give it now), what keeps it from being ready, its deadline, the filing form. | reports/resources.py:256-291 |
| Record the filing, Correct, Export, Print | Not walked. | reports/views.py:1-2; reports/urls.py:12-22 |

## 12a.2 Rules and computed numbers

### What a site owes (worked out on read, never stored)
- **By what it produces and holds**: sea lice follow the salmonids at a sea site whatever it produces; juveniles owe the
  smolt report; every sea site the cleaner-fish report; food fish and broodstock at sea the monthly biomass, and on land
  or in fresh water the yearly stock (reports/due.py:113-132).
- **From its reports-from date** to the last closed period, minus those with a filed report; a week or month in which it
  held no fish of the kind owes nothing. A site that holds fish with no reports-from date, no production form or a
  species without an official code is listed as "not set up for reports", never hidden (reports/due.py:1-12, 72-78).
- **The planned slaughter** is owed per slaughter facility and ISO week, from the harvest plan (planned or done, not
  cancelled) and from harvests never planned, from the site's reports-from date; a harvest recorded from a plan is its
  plan's (reports/due.py:302-348; reports/compute/slaughter.py:48-56).
- **A listed disease** suspected or confirmed since the site's reports-from date, with no filed notice, is owed at once
  (reports/due.py:365-374; farm/health/diseases.py:1-15).
- Every date is a calendar day in Europe/Oslo, whatever clock a site keeps (reports/due.py:9-10).

### The planned-slaughter notice
- For a facility and a week: the kilos planned each weekday per locality and species, from the plan's round kilos (whether
  Mattilsynet's are round or gutted is unverified), reported as whole numbers, half up (reports/compute/slaughter.py:1-8,
  115-155; reports/compute/common.py:49-53).
- **Its deadline**: the earlier of Thursday of the week before and the first day the fish fast for a harvest of the week,
  but never before the day the week's plan was agreed (reports/compute/slaughter.py:192-206).
- **Not ready** while it has problems, among them a facility with no company that files for it with a 9-digit
  organisation number (reports/compute/slaughter.py:146-149).

### Filing (not walked)
- Recording the filing freezes the content the person was shown, named by its hash; refused for a stale form, a report
  filed already, one not ready (a notice given by telephone excepted), a time in the future, a channel with a receipt
  but none given, records changed since the preview, or an open question for the authority not confirmed
  (reports/services.py:46-80).

## 12a.3 What the story walks (HarvestReportStory.chapter_12)

The state chapters 0-11 leave (Tuesday 15.12): salmon at North (a land site, in fresh water), lumpfish at the sea site,
a harvest of 100 of TT-01's fish planned for 17.12 at Test Slaughter AS (M123) and recorded on 15.12 from the plan.

- **Nothing set up**: North and the sea site, both holding fish, are listed as not set up for reports.
- **North set up** on its site's form: food fish (matfisk), reports from 01.11.2026. It is no longer listed as not set up;
  no sea-lice report is due for a land site, so chapter 10's lice week at North reaches no due report (a report started
  by hand for it is not walked).
- **The planned-slaughter notice** of Test Slaughter AS for week 51 (14-20.12) is owed: due **15.12** (Thursday of the
  week before, 10.12; the first day of the 48 h fast before 17.12, 15.12; never before the plan was agreed, 15.12), not
  overdue yet.
- **Started from its due row**, a draft computed from the plan: approval number M123; North, salmon (SAL), Thursday:
  5.5 kg planned, reported as **6** (half up). Not ready: the facility has no company that files for it.
- **A listed disease**: bacterial kidney disease (a disease of salmon in fresh water too) suspected in TT-01 today (a vet
  visit). A disease notice is owed for it at once, and the health events list says "Notify Mattilsynet".
- **The notice filed**: started from its row; recorded as filed through Altinn with no receipt, refused ("Give the
  receipt or reference the authority gave."); recorded as phoned in, filed ("Recorded as filed. What was filed is kept
  as it is."), with no receipt needed. It is then no longer due, and the event no longer asks to notify Mattilsynet.
- **Overdue**: on Wednesday 16.12 the planned-slaughter notice of week 51, due 15.12 and still a draft, is marked overdue.
- **Rights**: the operator's role does not reach the reports (403).
- **Both looks and three languages**: the reports page drawn with Test Slaughter AS on it, and its menu word, in
  English, Norwegian and Turkish (the looks test of farm/tests/test_e2e_ch11_12.py).

## 12a.4 What it logs

A report is a record of its tab: created and changed with the shared log; its contact's address and number are private
in the activity log (reports/resources.py:180-181).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 12a-G1 | low (the story stands in) | **The planned-slaughter notice reads the plan's day as the slaughter day**: the days are the days the fish leave their units; a wellboat or the slaughterhouse's pens can shift them, and the page asks the person to check (said, not modelled). | reports/compute/slaughter.py:5-7, 145 |
| 12a-G2 | info | **Whether Mattilsynet's planned kilos are round or gutted is unverified**; the notice reports the plan's round kilos. | reports/compute/slaughter.py:5 |
| 12a-G3 | low (the walk acts it out) | **A harvest recorded from its plan on another day of the same week stays on the plan's day in the notice**: the walk's fish left on Tuesday 15.12, the notice says Thursday with the planned kilos. The harvest dialog says so only for another week or facility. | farm/forms/stock.py:736-753; reports/compute/slaughter.py:48-56 |

## Bugs (sure of)

None found in what this chapter walks.
