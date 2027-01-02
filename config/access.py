from django.utils.translation import gettext_lazy as _

from core.access import Area

# Under both kinds of department: whoever sets up a farm's departments must know what else the job takes
# (hr.scope.names_managers).
NAMES_MANAGERS = _('A department’s manager sees its people in HR, so naming one, or putting an office department under another, '
                   'also takes Everyone on Employees. Without it a new department has no manager yet, and an edit leaves the '
                   'manager as it is.')

# What the role form's permission matrix offers, one line per area (core.access). The matrix groups
# the areas the way the menu (config/navigation.py) places their pages.
AREAS = [
    Area(_('Sites'), 'farm.Site'),
    Area(_('Storage locations'), 'inventory.StorageLocation'),
    Area(_('Production departments'), 'farm.ProductionDepartment', note=NAMES_MANAGERS),
    Area(_('Systems'), 'farm.System'),
    Area(_('Equipment'), 'farm.Equipment'),
    Area(_('Tanks, ponds & cages'), 'farm.Tank'),
    # The named wall screens of Operations › Monitoring screen. Anyone who may read Monitoring may choose a board: a board is
    # configuration, so these rights are for making and changing them.
    Area(_('Monitoring boards'), 'monitoring.MonitorBoard'),
    # Where a sample is taken: the points of a unit, a loop or a piece of equipment (the samples are Water chemistry).
    Area(_('Sampling points'), 'farm.SamplingPoint'),
    Area(_('Species'), 'farm.Species'),
    Area(_('Feeds'), 'farm.Feed'),
    Area(_('Water limits'), 'farm.WaterLimit'),
    # How long a water value counts as fresh, one seeded row per parameter: Read, Edit.
    Area(_('Water value age limits'), 'farm.WaterFreshness', actions=('view', 'change')),
    Area(_('Medicines'), 'farm.Medicine'),
    Area(_('Slaughter facilities'), 'farm.SlaughterFacility'),
    Area(_('Handling rules'), 'farm.HandlingRule'),
    # What a site's sea-lice counts are judged by: the regulation's limits per area, and a site's own.
    Area(_('Sea-lice limits'), 'farm.LiceRule'),
    # How many visits of a vet or fish-health biologist a year a site has, by its production form and its fish.
    Area(_('Health controls'), 'farm.HealthControlRule'),
    # From which share of a unit's fish their deaths are raised, and from which critical, by the size of the fish.
    Area(_('Mortality limits'), 'farm.MortalityLimit'),
    # How an average weight was measured (a sample by hand, a camera later): what every weighing names.
    Area(_('Weight sources'), 'farm.WeightSource'),
    # The kinds of equipment and their technical fields: the catalogue comes with the program, so Read alone.
    Area(_('Equipment types'), 'farm.EquipmentType', actions=('view',)),
    # What a monitoring card holds and which unit's card gets which. Reading Monitoring needs neither: a card never asks
    # for a template right.
    Area(_('Monitoring card templates'), 'monitoring.CardTemplate'),
    Area(_('Monitoring card rules'), 'monitoring.CardTemplateAssignment'),
    # The two ends of a card's pH window, per water type: rows the platform makes, changed only.
    Area(_('Monitoring card pH scales'), 'monitoring.PhWindowScale', actions=('view', 'change')),
    Area(_('Suppliers'), 'farm.Supplier'),
    Area(_('Document library'), 'knowledge.Document'),
    # Edit also reviews an entry (marks it reviewed, or takes it back to draft).
    Area(_('Knowledge entries'), 'knowledge.KnowledgeEntry'),
    # The stock: Read is the Production units page and Monitoring, Create records an operation (a stocking, a mortality,
    # a weighing), Delete voids one. Operations are never edited: a correction is a void and a new entry.
    Area(_('Production units'), 'farm.StockOperation', actions=('view', 'add', 'delete')),
    # The feeding records: Read is the Meal board and the Records page (and the feeding part of a unit's drawer),
    # Create records a feeding or a meal, Delete voids one. Records are never edited: a correction is a void and a
    # new entry.
    Area(_('Feeding records'), 'farm.FeedingRecord', actions=('view', 'add', 'delete')),
    # The feeding tables and where they apply (Setup › Feeding rules › Feeding protocols and Feeding protocol assignments).
    Area(_('Feeding protocols'), 'farm.FeedingProtocol'),
    Area(_('Feeding protocol assignments'), 'farm.ProtocolAssignment'),
    # The water temperature over the fish's weight and where it applies (Setup › Feeding rules › Water temperature profiles and
    # Profile assignments), read by the production plans.
    Area(_('Water temperature profiles'), 'farm.TemperatureProfile'),
    Area(_('Temperature profile assignments'), 'farm.TemperatureProfileAssignment'),
    # Water samples: Read is the Water chemistry page (and a unit's water in the drawer), Create records a
    # sample or a round, Delete voids a sample. Samples are never edited: a correction is a void and a new entry.
    Area(_('Water chemistry'), 'farm.WaterMeasurement', actions=('view', 'add', 'delete')),
    # The store: Read is the Storage page, Create records a delivery, an issue, a write-off, a return, a transfer
    # or a count, Delete voids one. Operations are never edited: a correction is a void and a new entry.
    Area(_('Storage'), 'inventory.InventoryOperation', actions=('view', 'add', 'delete')),
    # The harvests: Read is the Harvests page. A harvest is recorded and voided as a stock operation (Production
    # units: Create and Delete), with where the fish went, so nothing else is offered here.
    Area(_('Harvests'), 'farm.HarvestRecord', actions=('view',)),
    # The planned harvests and transports, and the target weight per batch: read, plan, change, delete.
    Area(_('Harvest plan'), 'farm.HandlingPlanItem'),
    Area(_('Production plans'), 'farm.ProductionPlan'),
    # Treatments: Read the list (and a unit's health in the drawer), Create records one, Edit changes its last
    # day (logged), Delete voids one, which lifts its withdrawal. Nothing else of a treatment is edited.
    Area(_('Treatments'), 'farm.Treatment'),
    # Health events: Read, Create, Edit on the event's form (logged), Delete voids one with its reason.
    Area(_('Health events'), 'farm.HealthEvent'),
    # Sea-lice counts: Read the page with the site's weekly averages, Create records a count, Delete voids one.
    Area(_('Sea-lice counts'), 'farm.LiceCount', actions=('view', 'add', 'delete')),
    # Regulatory reports: Read is the Reports page, a report and its exports; Create starts a report, a notice or a
    # correction; Edit fills in a draft and records that it was filed (a state change under Edit, as a review is for
    # knowledge entries); Delete discards a draft. A filed report is never changed or deleted. A report is computed from
    # the farm's records, so its reader sees and exports those figures without the farm areas' Read: kept on purpose (a
    # regulatory filing needs them; owner decision F-173, 2026-11-10) and said under the area in the role matrix.
    Area(_('Regulatory reports'), 'reports.Report', actions=('view', 'add', 'change', 'delete', 'notify'),
         # Named in full: whoever grants the area must know that diagnoses and treatments come with it (review R17).
         note=_('Read also shows and exports the farm figures a report is computed from (stock and biomass, feed '
                'given, slaughter and harvest plans, smolt, cleaner fish, sea-lice counts and treatments with their '
                'medicines, health events with diagnosis and deaths, escapes, sea temperature) to a person without '
                'Read on the farm areas they come from, also of the tanks in a confidential experiment. Notify opens '
                'none of it: who reads the health events records with it that Mattilsynet was told of one.')),
    # Questions for the authority: the register of what only Mattilsynet, Fiskeridirektoratet or the county can answer, which
    # the people who run the reports keep (Read, Create, Edit with the answer, Delete).
    Area(_('Questions for the authority'), 'reports.OpenQuestion'),
    # The authority's loss categories with their codes (Read, Create, Edit, Delete), and the category each cause recorded
    # here is reported under: one row per cause, seeded, so Read and Edit only.
    Area(_('Loss categories'), 'reports.LossCategory'),
    Area(_('Causes of loss'), 'reports.LossPlacement', actions=('view', 'change')),
    # Messages: Read is the Messages page, writing in one's own conversations and starting a direct one; Create
    # also creates channels. Only the members of a conversation read it, whatever the role (messaging/services.py).
    Area(_('Messages'), 'messaging.Conversation', actions=('view', 'add')),
    # Tasks: Read is the Tasks page, a task's drawer and adding a note; a person a task is for may also start it,
    # tick its checklist and complete it. Edit also cancels and reopens any task and edits its checklist.
    Area(_('Tasks'), 'tasks.Task'),
    # Recurring tasks: the rules that plan tasks ahead; Create, Edit and Delete change the plan.
    Area(_('Recurring tasks'), 'tasks.TaskSeries'),
    # HR: the people (Everyone reads every employee, otherwise only the team: HR's row scope, hr/scope.py) and the
    # office departments (the production departments are the farm's own, edited under Production). All production reads every
    # person placed in a production department (Production › Team), a department without a manager too, and never an office
    # person or a leave reason: the head of production's reach.
    Area(_('Employees'), 'hr.Employee', actions=('view', 'add', 'change', 'all_production', 'all')),
    Area(_('Departments'), 'hr.OfficeDepartment', note=NAMES_MANAGERS),
    # The shift patterns and the holidays the roster and the leave charge read, and the scheduling limits (one row: Edit
    # only). The three have no menu line of their own but Shift planning settings: it leads to the other two.
    Area(_('Shifts'), 'hr.Shift'),
    # The roster: Read is the Shift schedule (the viewer's team), Create plans a day, Edit changes a plan, Delete clears a
    # cell; the rules (rest, hours, leave) run on every save. Crew adds, under one's own week, the name and shift code and times
    # of the people in one's own production department that day: nothing else of theirs (hr.read.crew_week).
    Area(_('Shift schedule'), 'hr.ShiftAssignment', actions=('view', 'add', 'change', 'delete', 'crew')),
    # Attendance: Read is People today (the team's board, and clocking oneself in and out) and the Attendance page, Create
    # enters presence by hand (with a reason), Edit corrects a stretch (logged), Delete voids one. Names on site is for who
    # leads an evacuation and is not everybody's lead: the Production manager preset holds it (hr.roles).
    Area(_('Attendance'), 'hr.AttendanceRecord', actions=('view', 'add', 'change', 'delete', 'on_site'),
         note=_('Names on site shows the name of everyone clocked in on the farm, for an evacuation; Everyone, under '
                'Employees, does too. Without either a person reads the names of the people they lead there, and the others '
                'as a number.')),
    # Leave requests: Read is the team's requests, Create files one (for oneself or a person of the team), Edit also approves,
    # rejects and cancels (as a review is for knowledge entries), nobody deletes one: a wrong request is cancelled. Leave
    # types are the owner's list.
    Area(_('Leave requests'), 'hr.LeaveRequest', actions=('view', 'add', 'change')),
    Area(_('Leave types'), 'hr.LeaveType'),
    # Extra leave: days one person has on top of a type's yearly allowance; of use only with Employees: Everyone.
    Area(_('Extra leave'), 'hr.LeaveAllowance'),
    Area(_('Holidays'), 'hr.Holiday'),
    Area(_('Shift planning settings'), 'hr.SchedulingSettings', actions=('view', 'change')),
    # Whose ordinary week, longest day and averaging are not the company's standard (reached from Shift planning settings).
    Area(_('Working time groups'), 'hr.WorkingTimeGroup'),
    # Experiments: Read the list and the read pages, Create makes an experiment (and copies one), Edit changes it, designs
    # and places it, starts it and releases or replaces a tank, Delete removes a draft. A started experiment is never
    # deleted. Who may do what to which experiment (its team) comes with the permissions plan. An experiment's read page
    # shows the figures of its own tanks read from the farm's records, without the farm areas' Read: kept on purpose (a
    # trial needs its own tanks' figures; owner decision F-168, 2026-11-10) and said under the area in the role matrix.
    # Oversee (core.sealing, experiments.sealing): the farm facts of every sealed experiment's tanks (their stock,
    # feeding, water, health, lice, tasks and alarms) as for any tank, never the experiment's design, results or team;
    # the experiment shows as a card (a research trial, its lead and phone, its approval, its days). Given by default to
    # the roles that care for the fish (experiments migration 0005); the platform admin gives and withholds it (owner
    # amendment C1), and the matrix says which duties it touches.
    Area(_('Experiments'), 'experiments.Experiment', actions=('view', 'add', 'change', 'delete', 'oversee'),
         note=_('Read also shows the farm figures of an experiment’s own tanks (batches, fish, biomass, survival, feed '
                'conversion) to a person without Read on the farm areas they come from.'),
         duties=_('Oversee shows the fish of every confidential experiment’s tanks as farm facts (stock, mortality, '
                  'feeding, water, health, lice, medicine withdrawal, tasks and night alarms), never the experiment’s '
                  'design, results or team. A person without it does not see those tanks at all: give it to whoever '
                  'must keep those fish alive or report on them.')),
    # Sensors: the configuration of where live values come from. Edit on Channels also saves a channel's calibrations.
    # Edit also acknowledges the messages lost while only the ingest held them (sensors.services.ack_kept_loss): the
    # heartbeat of the farm's server fails until a person has (REVIEW-followups-2 F2-1).
    Area(_('Sensor connections'), 'sensors.Connection'),
    Area(_('Sensor message formats'), 'sensors.PayloadFormat'),
    Area(_('Sensor devices'), 'sensors.Device'),
    Area(_('Sensor channels'), 'sensors.Channel'),
    # Where a channel's values belong: Create is the Move dialog (also from a monitoring card), Edit changes only the end
    # and the note, Delete hides a wrong binding with its history.
    Area(_('Sensor bindings'), 'sensors.Binding'),
    # Sensor readings: Read is the Sensor charts and Live sensor values pages and a place's charts in a monitoring window. Nobody writes
    # them but the ingest service.
    Area(_('Sensor readings'), 'sensors.Reading', actions=('view',)),
    # Dead letters: Read is their page, Edit marks one resolved (logged). The ingest writes them; nobody deletes one.
    Area(_('Sensor messages not stored'), 'sensors.DeadLetter', actions=('view', 'change')),
    # The sensors' alarm rules: read, create, edit, delete. The default "No fresh value" rule of each water quantity is
    # never deleted: Delete is what switches one off (with a reason, logged as critical; owner decision of 2026-11-20,
    # sensors/forms.py SWITCH_OFF), said under the area in the role matrix. Events: Read is their page. Acknowledging one
    # is the alarms' acknowledgement of its alarm, by the alarms' one rule (alarms.read.may_acknowledge, asked by
    # alarms.services: Alarms: Edit, or a person it was sent to), not a right of the events of its own (the data-layering
    # audit, L-5).
    Area(_('Sensor alarm rules'), 'sensors.AlarmRule',
         note=_('Delete also switches off the default “No fresh value” rule of a water quantity (with a reason, logged '
                'as critical): a probe of that quantity that stops sending then raises no alarm of its own (for the '
                'dissolved oxygen of a unit with fish, the alarm system’s critical alarm still says it, as it does when '
                'only a warning or delayed rule covers the probe). A default rule is never deleted.')),
    Area(_('Sensor alarm events'), 'sensors.AlarmEvent', actions=('view',)),
    # The broker credentials, a right apart from the devices: Create and Edit show a secret once (made, or replaced).
    Area(_('Sensor credentials'), 'sensors.Credential'),
    # The alarms (Company › Alarms): Read is the page with every alarm's history, Edit acknowledges one (a person an alarm was
    # sent to may acknowledge it without Edit). Nothing in them is ever changed or deleted. Who is notified is the recipient
    # rules: read, create, edit, delete.
    Area(_('Alarms'), 'alarms.Alarm', actions=('view', 'change')),
    # Snoozing an alarm (owner decision Q5: a right of its own, a reason, at most the severity's longest snooze): Read is
    # the list of snoozes, Create snoozes an open alarm and ends a snooze early. A snoozed alarm is still raised and kept;
    # nobody is notified of it and it is not escalated until the snooze ends.
    Area(_('Alarm snoozes'), 'alarms.AlarmShelve', actions=('view', 'add')),
    Area(_('Alarm recipients'), 'alarms.RecipientRule'),
    # The alarm rules: per severity the delays, the escalation time and the delivery attempts (one seeded row each: Read,
    # Edit), per water parameter the deadband (read, create, edit, delete). The alarm admin's rights.
    Area(_('Alarm severity rules'), 'alarms.SeverityPolicy', actions=('view', 'change')),
    Area(_('Alarm deadbands'), 'alarms.ParameterDeadband'),
    # The platform owner's settings (one row: Read, Edit). "Platform owner" is the role that holds Edit here: the correction
    # window and whether a second person approves a withdrawal acknowledgement (when an alarm escalates is its severity's
    # rule, above).
    Area(_('Platform settings'), 'core.PlatformSettings', actions=('view', 'change')),
    # Opening balances: Read is their list. Registering one is the platform owner's right (Platform settings: Edit), never
    # a right of its own: it is the one record dated beyond the correction window.
    Area(_('Opening balances'), 'farm.OpeningBalance', actions=('view',)),
    Area(_('Activity log'), 'core.AuditLog', actions=('view',)),
    # The Server page: whether the farm's server is well, for whoever runs it. Its own heartbeat writes it, nobody else.
    Area(_('Server'), 'core.ServerLine', actions=('view',)),
]
