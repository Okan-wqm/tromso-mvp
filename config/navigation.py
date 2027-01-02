from django.utils.translation import gettext_lazy as _, pgettext_lazy

from core.navigation import Entry, Group, Section, Workspace

# Lines shown only to some (hr.scope). A hidden line means no access: its pages refuse the person too
# (core.middleware.MenuAccessMiddleware), and the role matrix says so under the area (show_note).
NOT_PRODUCTION_ONLY = 'hr.scope.not_production_only'
LEADS = 'hr.scope.leads'
OFFICE = {'show_when': NOT_PRODUCTION_ONLY, 'show_note': _('not for a person whose HR is all in Production')}
LEADERS = {'show_when': LEADS, 'show_note': _('only for a person who leads production people')}

# The panels of the console, switched from the top left. Company holds what belongs to the company
# as a whole (every signed-in person has it); Production holds the farm's production side and is
# offered to people who can use something in it. Each has its own overview. Company also holds the
# knowledge (the library and the knowledge entries); the HR pages will join it.
#
# Production's menu is in daily order (docs/design/system/README.md, Shell): Operations first (the daily
# production records: stocking, feeding, water chemistry, health, harvest, from Production units on), and Setup (the
# farm's structure, its reference lists and its suppliers, entered once and changed seldom) last, folded away.
# A third, Reports, holds what is told to the authorities from those records; a fourth, Communication,
# how the people running production talk to each other: Messages.
#
# Where an entry sits here is also where the role matrix and the tab's page heading place it.
#
# `area` is the entry's area hue (docs/design/system/README.md, Colour: farm, water, feed, stock, else neutral), drawn on its
# rail icon and on its pages' heads; the nearest one set wins: the entry's, its group's, its section's, its panel's.
WORKSPACES = [
    Workspace('company', _('Company'), always=True, sections=[
        Section('', [
            Group('', [Entry(_('Overview'), 'home', 'home')]),
            Group(_('Facility'), area='farm', entries=[
                Entry(_('Sites'), 'farm:site_list', 'building', 'farm.view_site'),
                # Where stock is kept on each site: feed stores, silos, cold rooms, medicine cabinets.
                Entry(_('Storage locations'), 'inventory:storagelocation_list', 'warehouse',
                      'inventory.view_storagelocation'),
            ]),
            # What the company knows: the documents of its library and the knowledge taken from them, which AI
            # agents will watch the farm with. It belongs to the organisation, not only to production.
            Group(_('Knowledge'), [
                Entry(_('Library'), 'knowledge:document_list', 'book-open', 'knowledge.view_document'),
                Entry(_('Knowledge entries'), 'knowledge:knowledgeentry_list', 'lightbulb',
                      'knowledge.view_knowledgeentry'),
            ]),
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
            Group(_('Administration'), [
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
        # The company's office people: who they are, where they work and their time (the production people are under
        # Production › Team: the same records, split by where a person is placed, hr.scope). A team lead reads and plans only
        # their own team. A person whose HR is all in Production is not shown the lines Production › Team repeats (`show_when`),
        # and a hidden line means no access: their pages refuse such a person too.
        Section(_('HR'), [
            Group(_('HR dashboard'), [
                Entry(_('Today & attendance'), 'hr:today', 'user-check', 'hr.view_attendancerecord', **OFFICE),
                Entry(_('Team list'), 'hr:employee_list', 'users', 'hr.view_employee', **OFFICE),
                Entry(_('Departments'), 'hr:officedepartment_list', 'layout-grid', 'hr.view_officedepartment'),
                Entry(_('Organization chart'), 'hr:orgchart', 'network', 'hr.view_officedepartment', **OFFICE),
            ]),
            Group(_('Time & shifts'), [
                Entry(_('Shift schedule'), 'hr:shiftassignment_list', 'calendar', 'hr.view_shiftassignment', **OFFICE),
                Entry(_('Team overview'), 'hr:overview', 'users', 'hr.view_shiftassignment', **OFFICE),
                Entry(_('Attendance'), 'hr:attendancerecord_list', 'user-check', 'hr.view_attendancerecord', **OFFICE),
                Entry(_('Leave requests'), 'hr:leaverequest_list', 'calendar-off', 'hr.view_leaverequest', **OFFICE),
                Entry(_('Scheduling settings'), 'hr:schedulingsettings_list', 'settings', 'hr.view_schedulingsettings'),
                # Reached from Scheduling settings: no line in the menu, still in the role matrix.
                Entry(_('Shifts'), 'hr:shift_list', 'timer', 'hr.view_shift', hidden=True),
                Entry(_('Holidays'), 'hr:holiday_list', 'calendar', 'hr.view_holiday', hidden=True),
                Entry(_('Leave types'), 'hr:leavetype_list', 'calendar-off', 'hr.view_leavetype', hidden=True),
                Entry(_('Extra leave'), 'hr:leaveallowance_list', 'calendar-off', 'hr.view_leaveallowance', hidden=True),
                Entry(_('Working time groups'), 'hr:workingtimegroup_list', 'clock', 'hr.view_workingtimegroup', hidden=True),
            ]),
        ]),
    ]),
    Workspace('production', _('Production'), area='farm', sections=[
        Section('', [Group('', [Entry(_('Overview'), 'production_home', 'home')])]),
        # The daily production records: the fish in each unit and what happens to them, the water they are in,
        # their feeding, their harvest and their health. Feeding has four pages: today's meals per unit, what was
        # fed against the ration, the feeding tables and where each applies. Harvest has three: what was harvested,
        # what is planned, and the target weight per batch.
        Section(_('Operations'), [
            Group('', [
                Entry(_('Production units'), 'farm:production_units', 'layers', 'farm.view_stockoperation'),
                # A live card per unit for the control room's wall, from the same records (the page needs the same right).
                Entry(_('Monitoring'), 'monitoring:monitor', 'monitor', 'farm.view_stockoperation'),
                Entry(_('Water chemistry'), 'farm:water', 'droplet', 'farm.view_watermeasurement', area='water'),
                # The store: what is on hand where, deliveries, moves, write-offs and counts; the feed fed is read
                # from the feeding records.
                Entry(_('Storage'), 'inventory:storage', 'package', 'inventory.view_inventoryoperation', area='feed'),
                # The farm's jobs, each at one place for its people, and the recurring tasks that plan them.
                Entry(_('Tasks'), 'tasks:task_list', 'list-checks', 'tasks.view_task', area='neutral'),
                Entry(_('Recurring tasks'), 'tasks:taskseries_list', 'repeat', 'tasks.view_taskseries', area='neutral'),
            ]),
            Group(_('Feeding'), area='feed', entries=[
                Entry(_('Meal board'), 'farm:meal_board', 'utensils', 'farm.view_feedingrecord'),
                Entry(_('Records'), 'farm:feeding_records', 'clipboard-list', 'farm.view_feedingrecord'),
                Entry(_('Protocols'), 'farm:feedingprotocol_list', 'table', 'farm.view_feedingprotocol'),
                Entry(_('Assignments'), 'farm:protocolassignment_list', 'link', 'farm.view_protocolassignment'),
                # The feed every batch in stock will eat, day by day, against the store's stock at its site: when each feed
                # runs out and when to order it (inventory/feed_plan.py). Read with the Storage page's right.
                Entry(_('Feed plan'), 'inventory:feed_plan', 'wheat', 'inventory.view_inventoryoperation'),
                # The water temperature over the fish's weight read where none is measured, for today's ration, past days and
                # the plans ahead (owner decisions 15-17), and where it applies.
                Entry(_('Temperature profiles'), 'farm:temperatureprofile_list', 'activity', 'farm.view_temperatureprofile'),
                Entry(_('Profile assignments'), 'farm:temperatureprofileassignment_list', 'link', 'farm.view_temperatureprofileassignment'),
            ]),
            Group(_('Harvest'), area='stock', entries=[
                Entry(pgettext_lazy('page', 'Harvested'), 'farm:harvests', 'package-check', 'farm.view_harvestrecord'),
                Entry(_('Harvest plan'), 'farm:handlingplanitem_list', 'calendar', 'farm.view_handlingplanitem'),
                Entry(_('Production plans'), 'farm:productionplan_list', 'target', 'farm.view_productionplan'),
            ]),
            # The fish's health: what was given them, what was seen and found, and the sea lice counted.
            Group(_('Health'), area='stock', entries=[
                Entry(_('Treatments'), 'farm:treatments', 'syringe', 'farm.view_treatment'),
                Entry(_('Health events'), 'farm:healthevent_list', 'stethoscope', 'farm.view_healthevent'),
                Entry(_('Sea-lice counts'), 'farm:lice_counts', 'bug', 'farm.view_licecount'),
                # The fasts and medicine withdrawals somebody went on past, with what they were shown: evidence, read only.
                Entry(_('Warnings gone past'), 'farm:warnings_gone_past', 'shield', 'farm.view_treatment'),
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
        Section(_('Reports'), area='neutral', groups=[
            Group('', [
                Entry(_('Regulatory reports'), 'reports:report_list', 'file-text', 'reports.view_report'),
                Entry(_('Questions for the authority'), 'reports:openquestion_list', 'list-checks',
                      'reports.view_openquestion'),
                Entry(_('Causes of loss'), 'reports:lossplacement_list', 'list-checks', 'reports.view_lossplacement'),
                Entry(_('Loss categories'), 'reports:losscategory_list', 'list-checks', 'reports.view_losscategory'),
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
        # department (core.crud.Mount, hr.scope's realm): the same records, rules and log, one set. Last, so the other
        # branches' sections above it stay where they are. Attendance is read with the same right as Today, so a Today
        # reader has it too. Team overview is shown to, and opened by, the people who lead production. The number beside
        # Leave requests is the pending requests the person may decide.
        Section(_('Team'), area='neutral', groups=[
            Group(_('Time & attendance'), [
                Entry(_('Today & attendance'), 'hr:production_today', 'user-check', 'hr.view_attendancerecord'),
                Entry(_('Shift schedule'), 'hr:production_shiftassignment_list', 'calendar', 'hr.view_shiftassignment'),
                Entry(_('Leave requests'), 'hr:production_leaverequest_list', 'calendar-off', 'hr.view_leaverequest',
                      badge='hr.read.pending_leave_badge'),
                Entry(_('Attendance'), 'hr:production_attendancerecord_list', 'user-check', 'hr.view_attendancerecord'),
                Entry(_('Team overview'), 'hr:production_overview', 'users', 'hr.view_shiftassignment', **LEADERS),
            ]),
            Group(_('People'), [
                Entry(_('Team list'), 'hr:production_employee_list', 'users', 'hr.view_employee'),
                Entry(_('Organization chart'), 'hr:production_orgchart', 'network', 'hr.view_employee'),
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
            # The reference lists the production side picks from: species, feeds, the water limits per species,
            # the medicines with their withdrawal and the fast before fish are handled (harvest, transport,
            # grading, treatment), the monitoring cards' templates and their rules; chemicals as their tab arrives.
            Group(_('Reference data'), area='neutral', entries=[
                Entry(_('Species'), 'farm:species_list', 'fish', 'farm.view_species', area='stock'),
                Entry(_('Feeds'), 'farm:feed_list', 'wheat', 'farm.view_feed', area='feed'),
                Entry(_('Water limits'), 'farm:waterlimit_list', 'gauge', 'farm.view_waterlimit', area='water'),
                # How long a water value counts as fresh, per parameter (the user's, alarm plan §7c).
                Entry(_('Water freshness'), 'farm:waterfreshness_list', 'timer', 'farm.view_waterfreshness', area='water'),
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
                Entry(_('Card templates'), 'monitoring:cardtemplate_list', 'layout-dashboard',
                      'monitoring.view_cardtemplate'),
                Entry(_('Card template rules'), 'monitoring:cardtemplateassignment_list', 'list-checks',
                      'monitoring.view_cardtemplateassignment'),
                # The two ends of a card's pH window, per water type (owner decision 15, 2026-11-16).
                Entry(_('pH window scales'), 'monitoring:phwindowscale_list', 'gauge',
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
        Section('', [Group('', [Entry(_('Overview'), 'sensors:home', 'home')])]),
        # What the channels say: their values over time and now (the right to read sensor readings).
        Section(_('Operations'), [
            Group('', [
                Entry(_('Charts'), 'sensors:charts', 'chart-line', 'sensors.view_reading'),
                Entry(_('Live values'), 'sensors:live', 'radio', 'sensors.view_reading'),
                # What the ingest could not store, kept as evidence and counted.
                Entry(_('Dead letters'), 'sensors:dead_letters', 'inbox', 'sensors.view_deadletter'),
                # The sensors' alarm rules and their events; who is notified of them is Company › Alarms.
                Entry(_('Alarm rules'), 'sensors:alarmrule_list', 'bell', 'sensors.view_alarmrule'),
                Entry(_('Alarm events'), 'sensors:alarm_events', 'alert', 'sensors.view_alarmevent'),
            ]),
        ]),
        Section(_('Administration'), area='neutral', groups=[
            Group('', [
                Entry(_('Credentials'), 'sensors:credential_list', 'key-round', 'sensors.view_credential'),
            ]),
        ]),
        Section(_('Setup'), collapsed=True, groups=[
            Group('', [
                Entry(_('Connections'), 'sensors:connection_list', 'plug', 'sensors.view_connection'),
                Entry(_('Payload formats'), 'sensors:payloadformat_list', 'braces', 'sensors.view_payloadformat'),
                Entry(_('Devices'), 'sensors:device_list', 'cpu', 'sensors.view_device'),
                Entry(_('Channels'), 'sensors:channel_list', 'activity', 'sensors.view_channel'),
                # Where each channel's values belong over time; a move ends a binding and starts the next.
                Entry(_('Bindings'), 'sensors:binding_list', 'link', 'sensors.view_binding'),
            ]),
        ]),
    ]),
]
