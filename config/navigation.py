from django.utils.translation import gettext_lazy as _

from core.navigation import Entry, Group, Section, Workspace

# Lines shown only to some (hr.scope). A hidden line means no access: its pages refuse the person too
# (core.middleware.MenuAccessMiddleware), and the role matrix says so under the area (show_note).
NOT_PRODUCTION_ONLY = 'hr.scope.not_production_only'
LEADS = 'hr.scope.leads'
OFFICE = {'show_when': NOT_PRODUCTION_ONLY, 'show_note': _('not for a person whose HR is all in Production')}
LEADERS = {'show_when': LEADS, 'show_note': _('only for a person who leads production people')}

# The panels of the console, switched from the top left. Company holds what belongs to the company as a whole (every signed-in
# person has it); Production holds the farm's production side and Sensors where live values come from, each offered to people who
# can use something in it. Each has its own overview.
#
# A line's name says what the page is without the group it stands in ("Feeding records", never "Records"): the same name is the
# page's title, its tab and its place in the top bar, and the menu's search shows it alone. No two lines have one name
# (core/tests_menu.py). The everyday words a line is also found by are in config/menu_words.py.
#
# A panel's menu is in the order of a day's work, and what is set up once and changed seldom stands last, folded away the first
# time (`collapsed`): Administration, Reports, Setup. Every labelled part folds and stays as the person left it
# (core.navigation.rail).
#
# Where an entry sits here is also where the role matrix and the tab's page heading place it.
#
# `area` is the entry's area hue (docs/design/system/README.md, Colour: farm, water, feed, stock, else neutral), drawn on its
# rail icon and on its pages' heads; the nearest one set wins: the entry's, its group's, its section's, its panel's.
WORKSPACES = [
    Workspace('company', _('Company'), always=True, sections=[
        Section('', [
            Group('', [Entry(_('Company overview'), 'home', 'home')]),
            # The alarms of the water limits and the sensor rules, with who was notified, the escalations and the
            # acknowledgements (all kept), and the rules of who is notified. Nothing is sent until the push transport (the
            # mobile app) is connected; the pages say so.
            Group(_('Alarms'), [
                Entry(_('Alarms'), 'alarms:alarm_list', 'bell', 'alarms.view_alarm'),
                # Who snoozed which alarm, until when and why (ISA-18.2 shelving; owner decision Q5).
                Entry(_('Alarm snoozes'), 'alarms:alarm_snoozes', 'hourglass', 'alarms.view_alarmshelve'),
                Entry(_('Alarm recipients'), 'alarms:recipientrule_list', 'send', 'alarms.view_recipientrule'),
                # The alarm rules are the user's reference data (owner, alarm plan §7c): per severity and per parameter.
                Entry(_('Alarm severity rules'), 'alarms:severitypolicy_list', 'timer', 'alarms.view_severitypolicy'),
                Entry(_('Alarm deadbands'), 'alarms:parameterdeadband_list', 'gauge', 'alarms.view_parameterdeadband'),
            ]),
        ]),
        # The company's office people: who they are, where they work and their time (the production people are under
        # Production › Team: the same records, split by where a person is placed, hr.scope). A team lead reads and plans only
        # their own team. A person whose HR is all in Production is not shown the lines Production › Team repeats (`show_when`),
        # and a hidden line means no access: their pages refuse such a person too.
        Section(_('HR'), [
            Group(_('People'), [
                Entry(_('Office people today'), 'hr:today', 'user-check', 'hr.view_attendancerecord', **OFFICE),
                Entry(_('Office people'), 'hr:employee_list', 'users', 'hr.view_employee', **OFFICE),
                Entry(_('Office departments'), 'hr:officedepartment_list', 'layout-grid', 'hr.view_officedepartment'),
                Entry(_('Office organization chart'), 'hr:orgchart', 'network', 'hr.view_officedepartment', **OFFICE),
            ]),
            Group(_('Time & shifts'), [
                Entry(_('Office shift schedule'), 'hr:shiftassignment_list', 'calendar', 'hr.view_shiftassignment', **OFFICE),
                Entry(_('Office planned hours'), 'hr:overview', 'users', 'hr.view_shiftassignment', **OFFICE),
                Entry(_('Office attendance records'), 'hr:attendancerecord_list', 'user-check', 'hr.view_attendancerecord', **OFFICE),
                Entry(_('Office leave requests'), 'hr:leaverequest_list', 'calendar-off', 'hr.view_leaverequest', **OFFICE),
                Entry(_('Shift planning settings'), 'hr:schedulingsettings_list', 'settings', 'hr.view_schedulingsettings'),
                # Reached from Scheduling settings: no line in the menu, still in the role matrix.
                Entry(_('Shifts'), 'hr:shift_list', 'timer', 'hr.view_shift', hidden=True),
                Entry(_('Holidays'), 'hr:holiday_list', 'calendar', 'hr.view_holiday', hidden=True),
                Entry(_('Leave types'), 'hr:leavetype_list', 'calendar-off', 'hr.view_leavetype', hidden=True),
                Entry(_('Extra leave'), 'hr:leaveallowance_list', 'calendar-off', 'hr.view_leaveallowance', hidden=True),
                Entry(_('Working time groups'), 'hr:workingtimegroup_list', 'clock', 'hr.view_workingtimegroup', hidden=True),
            ]),
        ]),
        Section('', [
            Group(_('Facility'), area='farm', entries=[
                Entry(_('Sites'), 'farm:site_list', 'building', 'farm.view_site'),
                # Where stock is kept on each site: feed stores, silos, cold rooms, medicine cabinets.
                Entry(_('Storage locations'), 'inventory:storagelocation_list', 'warehouse',
                      'inventory.view_storagelocation'),
            ]),
            # What the company knows: the documents of its library and the knowledge taken from them, which AI
            # agents will watch the farm with. It belongs to the organisation, not only to production.
            Group(_('Knowledge'), [
                Entry(_('Document library'), 'knowledge:document_list', 'book-open', 'knowledge.view_document'),
                Entry(_('Knowledge entries'), 'knowledge:knowledgeentry_list', 'lightbulb',
                      'knowledge.view_knowledgeentry'),
            ]),
            Group(_('Administration'), collapsed=True, entries=[
                # The whole program on one page: each area, what of it needs a look and what can be done with its records
                # (core/control.py), and every deleted record with its way back (core/deleted.py).
                Entry(_('Control centre'), 'core:control', 'layout-dashboard', 'core.browse_database'),
                Entry(_('Deleted records'), 'core:deleted', 'trash', 'core.browse_database'),
                Entry(_('Activity log'), 'core:activity_log', 'history', 'core.view_auditlog'),
                Entry(_('Roles'), 'core:group_list', 'shield', 'auth.view_group'),
                Entry(_('Users'), 'core:user_list', 'users', 'auth.view_user'),
                Entry(_('Database'), 'core:database', 'database', 'core.browse_database'),
                # What the farm's server says of itself: the last backups, the disk, the jobs, the alarm worker (core/server.py).
                Entry(_('Server'), 'core:server', 'cpu', 'core.view_serverline'),
                # The platform owner's rules for the whole company: the correction window, second approvals, alarm escalation.
                Entry(_('Platform settings'), 'core:platformsettings_list', 'settings', 'core.view_platformsettings'),
                # The fish already on the farm when it started using the platform, registered by the platform owner.
                Entry(_('Opening balances'), 'farm:opening_balances', 'download', 'farm.view_openingbalance'),
            ]),
        ]),
    ]),
    Workspace('production', _('Production'), area='farm', sections=[
        Section('', [Group('', [Entry(_('Production overview'), 'production_home', 'home')])]),
        # The daily work and its records: the jobs, the fish in each unit and what happens to them, the water they are in and their
        # feed; then their feeding (today's meals per unit, what was fed against the ration, the feed ahead), their health and
        # their harvest (what was harvested, what is planned, the target weight per batch).
        Section(_('Operations'), [
            Group('', [
                # The farm's jobs, each at one place for its people; the recurring tasks that plan them are the last line.
                Entry(_('Tasks'), 'tasks:task_list', 'list-checks', 'tasks.view_task', area='neutral'),
                Entry(_('Production units'), 'farm:production_units', 'layers', 'farm.view_stockoperation'),
                # A live card per unit for the control room's wall, from the same records (the page needs the same right).
                Entry(_('Monitoring screen'), 'monitoring:monitor', 'monitor', 'farm.view_stockoperation'),
                Entry(_('Water chemistry'), 'farm:water', 'droplet', 'farm.view_watermeasurement', area='water'),
                # The store: what is on hand where, deliveries, moves, write-offs and counts; the feed fed is read
                # from the feeding records.
                Entry(_('Storage'), 'inventory:storage', 'package', 'inventory.view_inventoryoperation', area='feed'),
                Entry(_('Recurring tasks'), 'tasks:taskseries_list', 'repeat', 'tasks.view_taskseries', area='neutral'),
            ]),
            Group(_('Feeding'), area='feed', entries=[
                Entry(_('Meal board'), 'farm:meal_board', 'utensils', 'farm.view_feedingrecord'),
                Entry(_('Feeding records'), 'farm:feeding_records', 'clipboard-list', 'farm.view_feedingrecord'),
                # The feed every batch in stock will eat, day by day, against the store's stock at its site: when each feed
                # runs out and when to order it (inventory/feed_plan.py). Read with the Storage page's right.
                Entry(_('Feed plan'), 'inventory:feed_plan', 'wheat', 'inventory.view_inventoryoperation'),
            ]),
            # The fish's health: what was given them, what was seen and found, and the sea lice counted.
            Group(_('Health'), area='stock', entries=[
                Entry(_('Treatments'), 'farm:treatments', 'syringe', 'farm.view_treatment'),
                Entry(_('Health events'), 'farm:healthevent_list', 'stethoscope', 'farm.view_healthevent'),
                Entry(_('Sea-lice counts'), 'farm:lice_counts', 'bug', 'farm.view_licecount'),
                # The fasts and medicine withdrawals somebody went on past, with what they were shown: evidence, read only.
                Entry(_('Warnings gone past'), 'farm:warnings_gone_past', 'shield', 'farm.view_treatment'),
            ]),
            Group(_('Harvest'), area='stock', entries=[
                Entry(_('Harvests'), 'farm:harvests', 'package-check', 'farm.view_harvestrecord'),
                Entry(_('Harvest plan'), 'farm:handlingplanitem_list', 'calendar', 'farm.view_handlingplanitem'),
                Entry(_('Production plans'), 'farm:productionplan_list', 'target', 'farm.view_productionplan'),
            ]),
        ]),
        # Messages between the people running production, direct and in channels; their AI assistants join the
        # same conversations later (README, Messages). Neither structure nor a production record: a heading of
        # its own. The number beside it is the person's unread messages.
        Section(_('Communication'), area='neutral', groups=[
            Group('', [
                Entry(_('Messages'), 'messaging:inbox', 'message-square', 'messaging.view_conversation',
                      badge='messaging.read.unread_badge'),
            ]),
        ]),
        # The production people: the HR pages of Company › HR served again for the people placed in a production
        # department (core.crud.Mount, hr.scope's realm): the same records, rules and log, one set. The attendance records are
        # read with the same right as People today. Production planned hours is shown to, and opened by, the people who lead
        # production. The number beside the leave requests is the pending ones the person may decide.
        Section(_('Team'), area='neutral', groups=[
            Group(_('Time & attendance'), [
                Entry(_('Production people today'), 'hr:production_today', 'user-check', 'hr.view_attendancerecord'),
                Entry(_('Production shift schedule'), 'hr:production_shiftassignment_list', 'calendar', 'hr.view_shiftassignment'),
                Entry(_('Production leave requests'), 'hr:production_leaverequest_list', 'calendar-off', 'hr.view_leaverequest',
                      badge='hr.read.pending_leave_badge'),
                Entry(_('Production attendance records'), 'hr:production_attendancerecord_list', 'user-check', 'hr.view_attendancerecord'),
                Entry(_('Production planned hours'), 'hr:production_overview', 'users', 'hr.view_shiftassignment', **LEADERS),
            ]),
            Group(_('People'), [
                Entry(_('Production people'), 'hr:production_employee_list', 'users', 'hr.view_employee'),
                Entry(_('Production organization chart'), 'hr:production_orgchart', 'network', 'hr.view_employee'),
            ]),
        ]),
        # Research: trials of one species on one site, with their design, their tanks and the days. It reads the farm
        # and nothing reads it (README, Experiments).
        Section(_('Research'), area='stock', groups=[
            Group('', [
                Entry(_('Experiments'), 'experiments:experiment_list', 'flask', 'experiments.view_experiment'),
            ]),
        ]),
        # What the farm tells the authorities, computed from the records above and filed by people: neither structure
        # nor a daily record, so a heading of its own (docs/regulatory-reports.md, 5.6).
        Section(_('Reports'), area='neutral', collapsed=True, groups=[
            Group('', [
                Entry(_('Regulatory reports'), 'reports:report_list', 'file-text', 'reports.view_report'),
                Entry(_('Questions for the authority'), 'reports:openquestion_list', 'list-checks',
                      'reports.view_openquestion'),
                Entry(_('Causes of loss'), 'reports:lossplacement_list', 'list-checks', 'reports.view_lossplacement'),
                Entry(_('Loss categories'), 'reports:losscategory_list', 'list-checks', 'reports.view_losscategory'),
            ]),
        ]),
        Section(_('Setup'), collapsed=True, groups=[
            Group(_('Facility structure'), [
                Entry(_('Production departments'), 'farm:productiondepartment_list', 'layout-grid',
                      'farm.view_productiondepartment'),
                Entry(_('Systems'), 'farm:system_list', 'waves', 'farm.view_system'),
                Entry(_('Equipment'), 'farm:equipment_list', 'wrench', 'farm.view_equipment'),
                Entry(_('Tanks, ponds & cages'), 'farm:tank_list', 'cylinder', 'farm.view_tank'),
                # The named wall screens of Operations › Monitoring: which units, how each card is drawn.
                Entry(_('Monitoring boards'), 'monitoring:monitorboard_list', 'monitor', 'monitoring.view_monitorboard'),
                # Where in the water a sample is taken: a place on a unit, a loop or a piece of equipment.
                Entry(_('Sampling points'), 'farm:samplingpoint_list', 'droplet', 'farm.view_samplingpoint', area='water'),
            ]),
            # How much the fish are to eat: the feeding tables and where each applies, and the water temperature read where none is
            # measured. Set once a season; the day's feeding is under Operations › Feeding.
            Group(_('Feeding rules'), area='feed', entries=[
                Entry(_('Feeding protocols'), 'farm:feedingprotocol_list', 'table', 'farm.view_feedingprotocol'),
                Entry(_('Feeding protocol assignments'), 'farm:protocolassignment_list', 'link', 'farm.view_protocolassignment'),
                # The water temperature over the fish's weight read where none is measured, for today's ration, past days and
                # the plans ahead (owner decisions 15-17), and where it applies.
                Entry(_('Water temperature profiles'), 'farm:temperatureprofile_list', 'activity', 'farm.view_temperatureprofile'),
                Entry(_('Temperature profile assignments'), 'farm:temperatureprofileassignment_list', 'link', 'farm.view_temperatureprofileassignment'),
            ]),
            # The reference lists the production side picks from: species, feeds, the water limits per species,
            # the medicines with their withdrawal and the fast before fish are handled (harvest, transport,
            # grading, treatment), the monitoring cards' templates and their rules; chemicals as their tab arrives.
            Group(_('Reference data'), area='neutral', entries=[
                Entry(_('Species'), 'farm:species_list', 'fish', 'farm.view_species', area='stock'),
                Entry(_('Feeds'), 'farm:feed_list', 'wheat', 'farm.view_feed', area='feed'),
                Entry(_('Water limits'), 'farm:waterlimit_list', 'gauge', 'farm.view_waterlimit', area='water'),
                # How long a water value counts as fresh, per parameter (the user's, alarm plan §7c).
                Entry(_('Water value age limits'), 'farm:waterfreshness_list', 'timer', 'farm.view_waterfreshness', area='water'),
                Entry(_('Medicines'), 'farm:medicine_list', 'pill', 'farm.view_medicine', area='stock'),
                Entry(_('Handling rules'), 'farm:handlingrule_list', 'timer', 'farm.view_handlingrule', area='stock'),
                Entry(_('Sea-lice limits'), 'farm:licerule_list', 'bug', 'farm.view_licerule', area='stock'),
                Entry(_('Health controls'), 'farm:healthcontrolrule_list', 'stethoscope', 'farm.view_healthcontrolrule',
                      area='stock'),
                # From which share of a unit's fish their deaths are raised and critical (farm/stock/raised.py).
                Entry(_('Mortality limits'), 'farm:mortalitylimit_list', 'alert', 'farm.view_mortalitylimit', area='stock'),
                # How an average weight was measured: a sample weighed by hand, a biomass camera (farm.WeightSource).
                Entry(_('Weight sources'), 'farm:weightsource_list', 'gauge', 'farm.view_weightsource', area='stock'),
                # The kinds of equipment the Equipment form offers: written by migrations, read only.
                Entry(_('Equipment types'), 'farm:equipment_types', 'wrench', 'farm.view_equipmenttype'),
                # What a monitoring card holds and which unit's card gets which (monitoring/cards/).
                Entry(_('Monitoring card templates'), 'monitoring:cardtemplate_list', 'layout-dashboard',
                      'monitoring.view_cardtemplate'),
                Entry(_('Monitoring card rules'), 'monitoring:cardtemplateassignment_list', 'list-checks',
                      'monitoring.view_cardtemplateassignment'),
                # The two ends of a card's pH window, per water type (owner decision 15, 2026-11-16).
                Entry(_('Monitoring card pH scales'), 'monitoring:phwindowscale_list', 'gauge',
                      'monitoring.view_phwindowscale'),
            ]),
            # Harvest and logistics: the outside facilities harvested fish go to; wellboats join it when they get
            # records of their own.
            Group(_('Harvest and logistics'), area='stock', entries=[
                Entry(_('Slaughter facilities'), 'farm:slaughterfacility_list', 'factory',
                      'farm.view_slaughterfacility'),
            ]),
            # Who the farm buys from: goods, live fish and services. Purchase orders join it later.
            Group(_('Purchasing'), area='neutral', entries=[
                Entry(_('Suppliers'), 'farm:supplier_list', 'truck', 'farm.view_supplier'),
            ]),
        ]),
    ]),
    # The sensors: where live values come from (MQTT connections, the devices and their channels), how they are read
    # and kept, and where they are bound. A panel of its own, opened from the panel switcher like Production, offered to
    # people who can use something in it. Its Administration holds the broker credentials: a right of its own.
    Workspace('sensors', _('Sensors'), area='water', sections=[
        Section('', [Group('', [Entry(_('Sensors overview'), 'sensors:home', 'home')])]),
        # What the channels say: their values over time and now (the right to read sensor readings).
        Section(_('Operations'), [
            Group('', [
                Entry(_('Live sensor values'), 'sensors:live', 'radio', 'sensors.view_reading'),
                Entry(_('Sensor charts'), 'sensors:charts', 'chart-line', 'sensors.view_reading'),
                # The sensors' alarm rules and their events; who is notified of them is Company › Alarms.
                Entry(_('Sensor alarm events'), 'sensors:alarm_events', 'alert', 'sensors.view_alarmevent'),
                Entry(_('Sensor alarm rules'), 'sensors:alarmrule_list', 'bell', 'sensors.view_alarmrule'),
                # What the ingest could not store, kept as evidence and counted.
                Entry(_('Sensor messages not stored'), 'sensors:dead_letters', 'inbox', 'sensors.view_deadletter'),
            ]),
        ]),
        Section(_('Administration'), area='neutral', groups=[
            Group('', [
                Entry(_('Sensor credentials'), 'sensors:credential_list', 'key-round', 'sensors.view_credential'),
            ]),
        ]),
        Section(_('Setup'), collapsed=True, groups=[
            Group('', [
                Entry(_('Sensor connections'), 'sensors:connection_list', 'plug', 'sensors.view_connection'),
                Entry(_('Sensor message formats'), 'sensors:payloadformat_list', 'braces', 'sensors.view_payloadformat'),
                Entry(_('Sensor devices'), 'sensors:device_list', 'cpu', 'sensors.view_device'),
                Entry(_('Sensor channels'), 'sensors:channel_list', 'activity', 'sensors.view_channel'),
                # Where each channel's values belong over time; a move ends a binding and starts the next.
                Entry(_('Sensor bindings'), 'sensors:binding_list', 'link', 'sensors.view_binding'),
            ]),
        ]),
    ]),
]
