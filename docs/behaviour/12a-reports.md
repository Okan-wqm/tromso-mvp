# Chapter 12a: the regulatory reports that read the book — what is due, a site set up, the planned-slaughter notice, a listed disease

Part of the behaviour catalogue (owner, 2026-11-27; the plan's chapter 12 split by the coordinator on 2026-12-12: 12a the
reports, 12b tasks, messages and knowledge, 12c experiments and confidentiality, which has no chapter: README, Research ›
Experiments). Every claim cites the file it was read from; a line number is that of `main` 02025776 (December 2026), so today
the named function is further up or down.
The end-to-end walk of this chapter is `HarvestReportStory.chapter_12` in `farm/tests/story_ch11_12.py`, run by
`farm/tests/test_e2e_ch11_12.py` after chapters 0-11.

Where the inputs come from: the sites (chapter 2), the species' official codes (chapter 4), the fish and the book
(chapter 7), the lice counts and the health events (chapter 10), the harvest plan and the slaughter facilities (chapter
11).

**Walked and not walked.** A notice's filing is walked (12a.3); a periodic report's filing, a correction, the exports
and the print are not. Not walked either: the questions for the authority, the yearly duties outside the system,
closing a due row with a reason and reopening it, the "no longer matches" list, a filing recorded late, § 44a's "site
taken into use" and "site emptied", and every report's figures but the planned slaughter's (the monthly biomass, which
reads the feeding projection, at the ration-capped estimate since core-fixes-5 (L8), the smolt, the cleaner fish, the sea lice,
the yearly stock, an escape, a welfare event).

## 12a.1 Pages and actions

Under Production › Reports (config/navigation.py:143-148). Right: **Regulatory reports**, whose Read also shows and
exports the farm figures a report is computed from (config/access.py:76-80).

| Page or dialog | What it does | Where |
|---|---|---|
| Regulatory reports (`/reports/`) | What is due (each row with its deadline and an overdue mark, the draft already started), the sites not set up for reports, the reports and notices kept, a tab per kind (the urgent notices first, then the scheduled reports), filters by kind, site and status. | reports/resources.py:163-166, 224-253; reports/kinds.py:88-93 |
| New report (`/reports/new/`) | Started from a due row (its kind, its site or facility, its period, or the health event or escape it is about), the person as its contact. | reports/resources.py:193-221; reports/due.py:55-68 |
| A report (`/reports/<pk>/view/`) | What it says (as filed, once it is; else as the records give it now), what keeps it from being ready, its deadline, the filing form. | reports/resources.py:256-291 |
| A site's reports of a year (`/reports/year/`) | A site and a year chosen: every period it reports for with where it stands and the way into it, what is still to do, its notices and the yearly duties outside this system. | reports/site_year.py; reports/views.py `year_page` |
| What changed in its records since it was filed (on a report's page) | The records it read that were made, changed, voided or corrected since, when, by whom and the way to their entries in the activity log; one the reader may not see is only counted. | reports/changed.py |
| Duties outside this system, Questions for the authority, Loss categories, Causes of loss | The yearly duties a person files elsewhere and records here; the register of what the authority has not answered; the authority's categories of loss, and the category each recorded cause is reported under. Each is explained in the README, Regulatory reports; not walked. | reports/duties.py; reports/resources.py |
| Record the filing, Correct, Export, Print | A notice's filing is walked (12a.3); a correction, the exports and the print are not. A draft's print page and exports say a count of feeding days outside the feeding table only to whoever has the feeding right and may read every feeding it counts ("Yes" to the others), and carry the hash of what they show; a filed report's are its snapshot, the same for everyone (core-fixes-6a-2 B7). | reports/views.py:1-2, `_content`; reports/compute/common.py `said_to`; reports/urls.py:12-22 |

## 12a.2 Rules and computed numbers

### What a site owes (worked out on read, never stored)
- **By what it produces and holds**: sea lice follow the salmonids at a sea site whatever it produces; juveniles owe the
  smolt report; every sea site the cleaner-fish report; food fish and broodstock at sea the monthly biomass, and on land
  or in fresh water the yearly stock (reports/due.py:113-132).
- **From its reports-from date** to the last closed period, minus those with a filed report; a week or month in which it
  held no fish of the kind owes nothing. A site that holds fish with no reports-from date, no production form or a
  species without an official code is listed as "not set up for reports", never hidden (reports/due.py:1-12, 72-78, 195-243).
- **The planned slaughter** is owed per slaughter facility and ISO week, from the harvest plan (planned or done, not
  cancelled) and from harvests never planned, from the site's reports-from date; a plan counts on its slaughter day (the
  day the fish leave when none is given), and once its harvest is recorded on that day and at that facility, also when its
  unit was deleted since (reports/due.py `_slaughter`; reports/compute/slaughter.py `placed`, `plans`). A harvest whose fish
  were destroyed or sent to ensilage owes none, planned or not: nothing of it is slaughtered to be eaten, and its plan's
  notice says so (HRP-3).
- **A listed disease** suspected or confirmed since the site's reports-from date, with no filed notice, is owed at once
  (reports/due.py:365-374; farm/health/diseases.py:1-15).
- Every date is a calendar day in Europe/Oslo, whatever clock a site keeps (reports/due.py:9-10).

### The planned-slaughter notice
- For a facility and a week: the kilos planned each weekday per locality and species, from the plan's round kilos (whether
  Mattilsynet's are round or gutted is unverified), reported as whole numbers, half up (reports/compute/slaughter.py:1-8,
  115-155; reports/compute/common.py:49-53).
- **Its deadline**: the earlier of Thursday of the week before and the first day the fish fast for a harvest of the week.
  A slaughter planned after it does not move it (§ 9a has no exception): the due row, the page and the filing say it was
  planned after the deadline, and the filing is late (reports/compute/slaughter.py `deadline`, `planned_late`).
- **Not ready** while it has problems, among them a facility with no company that files for it with a 9-digit
  organisation number (reports/compute/slaughter.py:146-149).

### Filing
- Recording the filing freezes the content the person was shown, named by its hash; refused for a stale form, a report
  filed already, a time in the future, a monthly biomass "filed" through a form after its form closed in June 2026 (it goes by
  Fiskeridirektoratet's API only, LAW-23), a channel with a receipt but none given (checked before readiness), one not
  ready, records changed since the preview, or an open question for the authority not confirmed
  (reports/services.py:46-115).
- **A notice given by telephone is recorded even when not ready**: its problems are kept in the log as "Not ready when
  filed". It is the one way to file an incomplete notice (12a-G5) (reports/services.py:68-76, 110).
- **A notice owed at once** names no later day; it is overdue, and its filing late, 24 hours after it was found (with no
  time known, at the end of the next day in Oslo) (reports/compute/notices.py `late_from`).

## 12a.3 What the story walks (HarvestReportStory.chapter_12)

The state chapters 0-11 leave (Tuesday 15.12): salmon at North (a land site, in fresh water), lumpfish at the sea site,
a harvest of 100 of TT-01's fish planned for 17.12 at Test Slaughter AS (M123) and recorded on 15.12 from the plan.

- **Nothing set up**: North and the sea site, both holding fish, are listed as not set up for reports.
- **North set up** on its site's form: food fish (matfisk), reports from 01.11.2026. It is no longer listed as not set up;
  no sea-lice report is due for a land site, so chapter 10's lice week at North reaches no due report (a report started
  by hand for it is refused, not walked).
- **Chapter 11's harvest owes no planned-slaughter notice**, though it was planned: its fish were destroyed (HRP-3).
- **The planned-slaughter notice** of Test Slaughter AS for week 51 (14-20.12) is owed for a harvest of 100 fish (5.5 kg)
  planned today for Thursday 17.12: due **10.12** (Thursday of the week before; the first day of the 48 h fast before 17.12
  is 15.12). The plan was entered on 15.12: overdue from the start, and the row says "planned after the deadline … notify
  now, and expect Mattilsynet to ask why".
- **Started from its due row**, a draft computed from the plan: approval number M123; North, salmon (SAL), Thursday:
  5.5 kg planned, reported as **6**; nothing of the destroyed fish, which it names in a warning. Not ready, three blockers: the facility has no company that files for it, and North
  has neither its organisation number nor its lokalitetsnummer.
- **A second plan**, 50 fish for Tuesday 22.12 (week 52), 4.5 kg: its notice is due **17.12**, the Thursday of the week
  before, earlier than its fast (20.12). Its draft says Tuesday **5**: 4.5
  rounded half up (half to even would say 4).
- **A listed disease**: bacterial kidney disease (a disease of salmon in fresh water too) suspected in TT-01 today (a vet
  visit). A disease notice is owed for it at once, and the health events list says "Notify Mattilsynet".
- **The notice filed**: started from its row, not ready (it does not say when the disease was found; North lacks its two
  numbers). Recorded as filed through Altinn with no receipt, refused ("Give the receipt or reference the authority
  gave.", checked before readiness); recorded as phoned in, filed ("Recorded as filed. What was filed is kept as it
  is."): channel telephone, no receipt, not late, its content frozen as shown, and the log keeping "Not
  ready when filed". It is then no longer due, and the event no longer asks to notify Mattilsynet.
- **Overdue**: on Wednesday 16.12 the planned-slaughter notice of week 51, due 10.12 and still a draft, is marked overdue;
  week 52's, due 17.12, is not. Thursday's harvest is then called off, and week 51 owes nothing any more.
- **Rights**: the operator's role does not reach the reports (403).
- **Both looks and three languages**: the reports page drawn with Test Slaughter AS on it and the notice's own page with
  M123, and its menu word, in English, Norwegian and Turkish (the looks test of farm/tests/test_e2e_ch11_12.py).

**What 12a leaves** (Wednesday 16.12, 07:00 UTC): North set up for reports (food fish, from 1.11); the week-51
planned-slaughter notice a draft of a harvest called off; an open harvest plan on TT-01 for Tuesday 22.12 (50 fish, 4.5 kg, its 48 h
fast on 20-21.12) with its week-52 notice a draft, due 17.12; the BKD suspicion in TT-01 and its notice filed by
telephone. A later chapter that travels past 17.12 or 22.12 sees that notice and that plan overdue, and the plans'
forecast reads that fast.

## 12a.4 What it logs

A report is a record of its tab: created and changed with the shared log; its contact's address and number are private
in the activity log (reports/resources.py:180-181).

The filing is one change of the report, in English whoever records it: the status, when, by whom, the channel, the
receipt, the content's hash, the deadline and whether it came late, and, for a notice phoned in while not ready, its
problems as "Not ready when filed" (the walk asserts "Say when it was found." there) (reports/services.py:97-114).

## GAPS

| # | Severity | Gap | Where |
|---|---|---|---|
| 12a-G1 | closed (audit of 2026-12) | **The notice reads the plan's day as the slaughter day, and the person has no way to give another.** The days are the days the fish leave their units; with a wellboat or the slaughterhouse's pens the fish are slaughtered a day or two later, and every such notice says the leaving day. The page says "check", the plan has no slaughter day and the report form no day field, and moving the plan's date would move its fast too. Systematic for any farm not beside its slaughterhouse. **Closed: a harvest plan has an optional slaughter day, on or after the day the fish leave; the notice counts the plan on it.** | reports/compute/slaughter.py:5-7, 135, 145; farm/models/harvest.py:262-288; reports/forms.py:93-106 |
| 12a-G2 | info | **Whether Mattilsynet's planned kilos are round or gutted is unverified**; the notice reports the plan's round kilos (the repo's open question Q5, decision D-3). | reports/compute/slaughter.py:5; docs/regulatory-reports.md:198, 331 |
| 12a-G3 | closed (audit of 2026-12) | **A harvest recorded from its plan on another day of the same week stays on the plan's day in the notice, and the page's one warning is false then.** The walk's 100 fish left on Tuesday 15.12, inside the bath's withdrawal; the notice says Thursday with the planned kilos. The harvest dialog's note and the report's own warning fire only for another week or facility; the one sentence shown, "The days are the days the fish leave their units", is false here. Residue control samples at slaughter: this harvest is the one most worth sampling. Filed before the harvest, the notice is listed as no longer matching, but its differences show nothing. **Closed: a plan whose harvest is recorded counts on the day and at the facility of the record, and both weeks’ reports say so.** | reports/compute/slaughter.py:48-56, 59-66, 145; farm/forms/stock.py:753-754; reports/services.py:223-253 |
| 12a-G4 | closed (audit of 2026-12) | **A notice owed at once has no deadline**: never marked overdue, its filing recorded as not late. A BKD suspicion of 1 March phoned in on 22 March looks the same in the due list for three weeks and is filed "late: no"; § 7 says *umiddelbart*. The health events banner stays critical meanwhile. **Closed: overdue, and filed late, 24 hours after the time found, or at the end of the next day when no time is known; the pages still say “at once”.** | reports/kinds.py:37, 75-85; reports/compute/__init__.py:81-83; reports/due.py:192; reports/services.py:90-91 |
| 12a-G5 | low (review 11-12a, M5; the walk acts it out) | **A notice phoned in is recorded even when not ready**: the one way to file an incomplete notice, its problems kept in the log ("Not ready when filed"). The walk's notice lacked the time found and North's organisation number and lokalitetsnummer, which also block the planned-slaughter notice. The right design, said here. Owner question: does Mattilsynet direct a written notice after the call? | reports/services.py:68-76, 110; reports/compute/notices.py:38-42; reports/compute/common.py:76-84 |
| 12a-G6 | low (review 11-12a, L2) | **A listed disease is owed only from its site's reports-from date**: a suspicion at a site not set up is not in the due list (the health events banner still says so). The walk set North up first. | reports/due.py:365-374 |
| 12a-G7 | closed (audit of 2026-12) | **A report of a kind the site does not owe can be started and filed by hand**: the report form checks no site type, so a sea-lice report for North, a land site in fresh water, can be filed with chapter 10's counts. The reporting end of 10-G5. **Closed: a kind the site’s type can never owe is refused with the reason (reports/due.py `ruled_out`); a production form or a reports-from date not given yet refuses nothing.** | reports/forms.py:69-146; reports/compute/lice.py:1-10 |
| 12a-G8 | closed (audit of 2026-12) | **§ 44a's "site taken into use" and "site emptied" are never derived**: a person starts them. North's first fish came on 23.11, after its reports-from date. **Closed: the due list derives both from the stock, a stay at a time, on or after reports-from; an opening balance takes no site into use.** | reports/due.py:267-296 |
| 12a-G9 | closed (audit of 2026-12) | **The "agreed" day is the day the plan was entered**: a plan typed in after the Thursday for a slaughter agreed before it moves the deadline later, and the filing is recorded on time. Owner question with 12a-G4's tolerance. **Closed (LAW-5): the deadline stands, the row says the slaughter was planned after it, and the filing is recorded as late.** | reports/compute/slaughter.py:203-206; reports/services.py:90-91 |

## Bugs (sure of)

None in the product's behaviour.
