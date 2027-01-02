from django.utils.translation import gettext_lazy as _

from core.database import Section, Viewer

# What Administration › Database shows (core.database). Tables come from the models of the apps
# listed here, so a new tab's table appears by itself; every other app's tables (sessions, the
# Django admin's log) are not shown at all.
VIEWER = Viewer(
    sections=[
        Section(_('Facility'), ('farm',)),
        Section(_('Knowledge'), ('knowledge',)),
        Section(_('Storage'), ('inventory',)),
        Section(_('Messages'), ('messaging',)),
        Section(_('Reports'), ('reports',)),
        Section(_('Tasks'), ('tasks',)),
        Section(_('People'), ('hr',)),
        Section(_('Research'), ('experiments',)),
        Section(_('Monitoring'), ('monitoring',)),
        Section(_('Sensors'), ('sensors',)),
        Section(_('Alarms'), ('alarms',)),
        Section(_('Administration'), ('core', 'auth')),
    ],
    # Tables of a listed app that stay hidden, by table name.
    excluded=(
        # Sensor readings: billions of rows; the grid's pager would count them on every page. Their charts are the
        # Sensors panel's (README, Sensors).
        'sensors_reading',
        # The sealed cells: a database view the seal reads (experiments migration 0004), made of the placements and the
        # system bookings, which have tables of their own here.
        'experiment_cells',
    ),
    # Columns never read from the database: their cells show a placeholder, they cannot be sorted or
    # filtered (that would reveal them), and the CSV export leaves them out. Every column that holds
    # a secret belongs here, and so does what people write to each other: a message's text is for the
    # members of its conversation, which the platform admin reading the database is not (README, Messages).
    masked={'auth_user': ('password',), 'messages': ('body',), 'shift_assignments': ('note',),
            # What changed, as stored: it holds the digests of private values (core.audit.private), and whoever browses
            # the database can also edit a contact, so a digest shown here could be compared with a typed guess. What
            # changed is read on the activity log page, in words and without digests (review R21).
            'audit_log': ('changes',),
            'leave_requests': ('reason', 'decision_note'), 'leave_allowances': ('note',), 'attendance_records': ('note',),
            # A broker credential's hash, where the ingest's broker secret lies (a file name, masked as every column named
            # like a secret), and what a device sent that could not be stored (it may hold anything).
            'sensors_credential': ('password_hash',), 'sensors_connection': ('secret_file',),
            'sensors_dead_letter': ('payload',), 'sensors_device_listening': ('payload',),
            # What a kept row was (core.versions): the rows of a sealed unit's records too, which the viewer's grid,
            # not being their manager, would show past the seal. Each row's values now are on its own table.
            'core_row_versions': ('data',),
            # What a create form held when it was sent (core.already): digests of what people wrote, kept with the
            # form's key for ENTRY_KEY_SENT_DAYS; read only to answer the same form sent again (review D6-4).
            'entry_keys': ('sent',),
            # What holds fish a person went on past, as words: rows written before core-fixes-6a-2 keep them as their
            # writer saw them, a course of confidential work the reader may not read among them (REVIEW-1 of
            # core-fixes-6a, M2); rows since keep the words anybody may read. What was shown is read on the activity
            # log page, said for its reader (core.audit.sealed); the rows keep the withdrawal's source by its key.
            'handling_acknowledgements': ('withdrawal_reason',), 'withdrawal_acknowledgements': ('reason',)},
    # What each table holds, in one plain line for the person who runs the farm: no names of the code (the model's
    # docstring is for who reads the code). Every table shown has one (core.test_database fails without it).
    descriptions={
        # Facility
        'batches': _('A group of fish that came in together: species, origin, supplier and year class. How many are '
                     'left is counted from the stock lines.'),
        'delivery_records': _('Where live fish delivered out of the company went: who received them and, if there is '
                              'one, the receiving site’s number.'),
        'equipment': _('The pumps, filters, feeders, generators and other equipment of the production departments.'),
        'equipment_systems': _('Which systems each piece of equipment serves, with its role there and how critical it '
                               'is to the system (1 to 5).'),
        'equipment_types': _('The kinds of equipment there are, and the technical fields each one has. They come with '
                             'the program.'),
        'escape_records': _('What is known of each escape of fish: the cause, when it was found, the health of the '
                            'fish and how many were recaptured.'),
        'feed_suitability': _('Which species, life stages and fish weights each feed suits.'),
        'feeder_calibrations': _('How much feed each feeder gives per shot for a feed size, and how much its silo holds.'),
        'feeding_protocol_bands': _('The weight bands of each feeding table: from which to which fish weight, with the '
                                    'feed, the meals a day and the expected FCR.'),
        'feeding_protocol_rates': _('The cells of each feeding table: the feed a day, as a percentage of the fish’s '
                                    'weight, for a weight band at a water temperature.'),
        'feeding_protocols': _('The farm’s feeding tables, each for one species, with the expected FCR and whether it '
                               'is a draft, active or retired.'),
        'feeding_records': _('The feed given: to which unit, on which day, which feed and how many kilos, and the '
                             'meals and the feeder when noted.'),
        'feeds': _('The feeds the farm uses: the maker, the pellet, the analysis and the price.'),
        'handling_acknowledgements': _('The warnings of a medicine withdrawal or a too short fast that somebody went '
                                       'on past when handling fish, as they were shown.'),
        'handling_plan_items': _('The planned harvests and transports: which fish, which day, how many, where they go '
                                 'and who carries them.'),
        'handling_rules': _('How long fish must go without feed before they are handled, per kind of handling and species.'),
        'harvest_records': _('Where each harvest went: the slaughter facility, who carried the fish and on which '
                             'vessel or vehicle.'),
        'health_control_rules': _('How many health controls a year a site must have, by its form of production and its '
                                  'number of fish.'),
        'health_event_units': _('Which units each health event concerns; none for the whole site.'),
        'health_events': _('What was seen or found of the fish’s health on a site: observations, visits, lab results '
                           'and rises in mortality.'),
        'unit_rounds': _('That somebody looked for dead fish in a unit on a day and found none: which unit, which day, and by whom.'),
        'lice_counts': _('The sea lice counted in one cage on one day: how many fish were examined and how many lice '
                         'of each stage were found.'),
        'lice_rules': _('The sea-lice limits and how many fish to examine, per area and weeks of the year, and a '
                        'site’s own rules.'),
        'medicine_withdrawals': _('How long fish are held back from harvest after each medicine, in days or '
                                  'degree-days, per species, with the farm’s safety margin.'),
        'medicines': _('The medicines and vaccines the farm uses: active substance, strength, maker and whether a '
                       'prescription is needed.'),
        'mortality_limits': _('From which share of the fish in a unit their deaths are raised and from which they are '
                              'critical, by the kind and the size of the fish.'),
        'opening_balances': _('The fish the farm already had when it started using the program: the document their '
                              'numbers come from.'),
        'probe_day_baselines': _('How each medicine withdrawal stood when the program began to catch up on unclosed '
                                 'sensor days; removed when that is done.'),
        'probe_day_catch_ups': _('Up to which day the program is catching up on sensor days that were not closed in '
                                 'time; removed when that is done.'),
        'probe_day_closings': _('The days whose temperature readings from probes have been summed up and closed, per '
                                'time zone.'),
        'probe_days': _('One closed day of one temperature probe: the mean temperature and how much of the day it '
                        'measured. Used to count degree-days.'),
        'production_departments': _('The production departments of each site, such as a hatchery hall, a nursery or a '
                                    'grow-out unit.'),
        'production_plans': _('The target of each batch: the average weight it is grown to before harvest.'),
        'protocol_assignments': _('Which feeding protocol applies to which unit or batch, and from which to which day.'),
        'site_contacts': _('The people to contact at each site: name, role, phone and e-mail.'),
        'sites': _('The farm’s sites, on land or at sea: address, site number, form of production and status.'),
        'slaughter_facilities': _('The slaughterhouses harvested fish go to: approval number, address, operator and '
                                  'status.'),
        'slaughter_facility_species': _('Which species each slaughter facility takes.'),
        'species': _('The species the farm keeps: names, codes, the water they live in and the farm’s own assumptions '
                     'for them.'),
        'stock_movements': _('Every movement of fish: how many of which batch came into or left which unit, or were '
                             'weighed there.'),
        'stock_operations': _('What people recorded of the fish: each stocking, death, weighing, move, grading and '
                              'harvest, with who and when.'),
        'supplier_contacts': _('The people to contact at each supplier: name, role, phone and e-mail.'),
        'supplier_sites': _('Which sites each supplier delivers to or works at.'),
        'suppliers': _('The companies the farm buys from: what they supply, their address, terms, rating and status.'),
        'system_parent_periods': _('Which system each system was part of, and from when to when.'),
        'systems': _('The production systems of each site: recirculating systems, ponds, cage lines and hatcheries.'),
        'tanks': _('The units fish are held in: tanks, ponds and cages, with their measures, water and status.'),
        'temperature_profile_assignments': _('Which temperature profile applies to which unit or batch, and from which '
                                             'to which day.'),
        'temperature_profile_points': _('The points of each temperature profile: the water temperature expected at a '
                                        'fish weight.'),
        'temperature_profiles': _('The water temperature expected as the fish grow, per species; used where none is '
                                  'measured and in the plans ahead.'),
        'treatment_units': _('Which units each treatment was given in.'),
        'treatments': _('The treatments given to the fish: baths, medicated feed, vaccinations and treatments without '
                        'medicine, with dose and dates.'),
        'unit_system_periods': _('Which system each unit was in, and from when to when.'),
        'water_freshness': _('How long a water value counts as current, how often it is sampled, and how big a change '
                             'and how low a value is asked about, per parameter.'),
        'water_limits': _('The water each species can be kept in, or one life stage of it: from which value each parameter is a '
                          'warning and from which it is critical.'),
        'water_measurements': _('The water samples: what was measured at one place at one moment, such as temperature, '
                                'oxygen and pH.'),
        'water_sampling_points': _('The named places where water samples are taken: on a unit, a system or a piece of '
                                   'equipment, where water comes in, stays or leaves.'),
        'weight_sources': _('The ways an average weight can be measured, such as a sample weighed by hand or a camera.'),
        'withdrawal_acknowledgements': _('The warnings somebody went on past when a change moved a medicine '
                                         'withdrawal: fish freed, held again or harvested inside it.'),
        'withdrawal_case_steps': _('What was done about fish that left for food inside a medicine withdrawal: who was told and when, '
                                   'and what became of the fish.'),
        'withdrawal_cases': _('The harvests for food and live deliveries found inside a medicine withdrawal after the fish had left.'),
        'prescription_copies': _('The copies of prescriptions kept with their treatments: the file, its name and its size, each kept for good.'),
        'treatment_effects': _('How a treatment worked, as somebody judged it: the result, injuries and the conclusion, each word kept.'),
        'treatment_moves': _('What was said of a course when its fish were moved in the middle of it: whether it goes on there, '
                             'and who goes on with it.'),
        'withdrawal_floors': _('Days before which a medicine withdrawal does not end, whatever is measured later, with '
                               'the reason; a person can lift one.'),
        # Knowledge
        'document_pages': _('The text of each page of the library’s PDF files, so that the library can be searched.'),
        'document_species': _('Which species each library document is about.'),
        'documents': _('The library’s articles, reports, books, guidelines and regulations: authors, year, summary, '
                       'and the PDF when there is one.'),
        'knowledge_entries': _('What people know, in their own words and with its source, and whether somebody has '
                               'reviewed it.'),
        'knowledge_entry_species': _('Which species each knowledge entry holds for.'),
        # Storage
        'inventory_items': _('The products the store keeps, each one a feed or a medicine.'),
        'inventory_lines': _('Every movement in the store: how much of which lot came into or left which location, or '
                             'was counted there.'),
        'inventory_lots': _('The lots of each product: the number and the expiry date printed on the bag or box.'),
        'inventory_operations': _('What people recorded in the store: each delivery, issue, write-off, return, '
                                  'transfer and count, with who and when.'),
        'inventory_reorder_levels': _('How little of a product may be left in a location before the store says it is low.'),
        'inventory_treatment_draws': _('Which medicine taken from the store went to which treatment.'),
        'storage_locations': _('The places on each site where stock is kept: warehouses, silos, cold rooms and '
                               'medicine cabinets.'),
        # Messages
        'assistants': _('AI assistants that will take part in conversations as people do. The program makes none yet.'),
        'conversation_participants': _('Who is a member of each conversation, who owns a channel, and how far each '
                                       'person has read.'),
        'conversations': _('The direct conversations between two people, and the channels with their names.'),
        'messages': _('The messages people send each other: who and when. What they wrote is masked here.'),
        # Reports
        'regulatory_due_closures': _('Reports that were due but will not be filed, closed by a person with the reason.'),
        'regulatory_duties_done': _('Yearly duties done outside this program, per site: the day and the authority’s '
                                    'reference.'),
        'regulatory_loss_categories': _('The categories the authority takes losses of fish under, in its own words, '
                                        'with their codes when known.'),
        'regulatory_loss_placements': _('Which of the authority’s categories each cause of loss is reported under.'),
        'regulatory_open_questions': _('Questions only the authority can answer, which reports depend on: who asked, '
                                       'when, and the answer.'),
        'regulatory_report_resistance_suspicions': _('Suspicions that lice resist a treatment, told in the weekly '
                                                     'sea-lice report.'),
        'regulatory_report_sensitivity_tests': _('Results of tests of how well a treatment works on the lice, told in '
                                                 'the weekly sea-lice report.'),
        'regulatory_report_snapshots': _('The content of each filed report as it was when it was filed; it never changes.'),
        'regulatory_report_treatment_answers': _('Answers for the weekly sea-lice report: whether a treatment came '
                                                 'before the count, and which were given together.'),
        'regulatory_report_unit_answers': _('Which units were used at reduced capacity in a month, for the monthly '
                                            'biomass report.'),
        'regulatory_reports': _('The reports and notices to the authorities, drafts and filed ones, with who filed '
                                'them and when.'),
        # Tasks
        'task_assignees': _('Who each task is for.'),
        'task_checklist_items': _('The lines of each task’s checklist, and who ticked them and when.'),
        'task_notes': _('The notes people have written on a task; they are never changed or removed.'),
        'task_series': _('The rules that plan tasks ahead: what, where, how often, and from which day to which.'),
        'task_series_assignees': _('Who the tasks of each recurring task are for.'),
        'task_series_checklist_items': _('The checklist lines of each recurring task, copied to every task it plans.'),
        'tasks': _('The jobs to do on the farm: what, where, by when, and whether each is open, in progress, done or '
                   'cancelled.'),
        # People
        'attendance_records': _('One stretch of a person’s presence: from a clock-in to a clock-out, by the person or '
                                'entered by hand; its note is masked.'),
        'clock_out_proposals': _('When a person says they left, after forgetting to clock out; whoever closes the '
                                 'attendance record reads it.'),
        'employees': _('The people who work for the company: number, name, kind of employment, first and last day. No '
                       'pay, bank or identity number.'),
        'holidays': _('Days that are not working days, for every site or for one.'),
        'leave_allowances': _('Extra days of leave for one person, type and year (carried over, or given on top), with '
                              'why.'),
        'leave_requests': _('A person’s request to be away from a first to a last day, and how it was decided; its '
                            'reason and note are masked.'),
        'leave_types': _('The kinds of leave the company grants (annual, sick, parental), with the days a year and '
                         'whether a request needs approval.'),
        'office_departments': _('The company’s office departments (finance, administration), nested under one another.'),
        'postings': _('Where each person works from a day: one department, production or office, and the title.'),
        'scheduling_settings': _('The company’s limits and defaults for planning shifts: rest, breaks, hours a day and '
                                 'a week, and days in a row.'),
        'shift_assignments': _('One person’s plan for one day: the shift they start that day, or none for planned off.'),
        'shifts': _('The shift patterns of the roster: a start and an end on the wall clock of the site, a break and a '
                    'grace.'),
        'working_time_groups': _('The ordinary working hours of a kind of work, for the people who do not have the '
                                 'company’s standard week.'),
        # Research
        'experiment_factors': _('What the groups of an experiment differ in: the diet, or another thing such as '
                                'temperature or density.'),
        'experiment_group_levels': _('Which diet or other value each group of an experiment gets.'),
        'experiment_groups': _('The groups of each experiment, such as a control group and the groups compared with it.'),
        'experiment_levels': _('The values a group can get: a feeding protocol for a diet, or a named value such as a '
                               'dose.'),
        'experiment_members': _('Who is in the team of each experiment, and in which role.'),
        'experiment_replicate_systems': _('Which whole system is booked to which replicate of an experiment, and for '
                                          'which days.'),
        'experiment_replicate_units': _('Which tank is booked to which replicate of an experiment, and for which days.'),
        'experiment_replicates': _('The numbered replicates of each experiment group.'),
        'experiment_shares': _('Which part of an experiment was shared with whom outside its team, for how long and why.'),
        'experiments': _('The trials: site, species, design, dates and status, and the templates new ones are copied from.'),
        # Monitoring
        'monitor_board_units': _('Which units are on each monitoring board, and the card template of a unit when it is '
                                 'not the board’s own.'),
        'monitor_boards': _('The named wall screens of Monitoring: the name, how wide the cards are and how often the '
                            'screen refreshes.'),
        'monitor_card_assignments': _('Which card template a unit gets on Monitoring: a rule for one unit, system, '
                                      'species or kind, or one rule for all.'),
        'monitor_card_templates': _('The layouts a monitoring card can have: the name and what the card shows. The '
                                    'built-in ones never change.'),
        'monitor_ph_window_scales': _('The lowest and the highest pH drawn on a monitoring card, per water type.'),
        # Sensors
        'sensors_alarm_event': _('Each time a sensor alarm rule applied: when it began and ended, and the most extreme '
                                 'value reached.'),
        'sensors_alarm_rule': _('When a sensor needs a look: no fresh value, device offline, a value too high or too '
                                'low, or one changing too fast.'),
        'sensors_alarm_rule_watch': _('Since when a value has been past the limit of an alarm rule that waits for a '
                                      'time before it applies.'),
        'sensors_binding': _('Where each sensor channel measures, and from when to when: a sampling point, a system or '
                             'a piece of equipment.'),
        'sensors_calibration': _('The calibrations of each sensor channel: the correction that applies from a moment '
                                 'on, and who made it.'),
        'sensors_channel': _('Each value a sensor device sends: what it measures, in which unit, and how often it is '
                             'stored.'),
        'sensors_channel_state': _('The newest value of each sensor channel, and the last one that was stored.'),
        'sensors_connection': _('The message servers the sensor values come from: the address, the sign-in name and '
                                'whether it is in use.'),
        'sensors_contract': _('Settings this program and the sensor service share, such as how late a value may '
                              'arrive. One row.'),
        'sensors_credential': _('The names sensor devices sign in with. Their secrets are stored unreadable and masked '
                                'here.'),
        'sensors_dead_letter': _('Messages from sensor devices that could not be stored, kept as evidence and counted. '
                                 'What they held is masked here.'),
        'sensors_device': _('The sensor devices, such as probes and controllers: the site they are at and how often '
                            'they should send.'),
        'sensors_device_listening': _('Until when somebody listens to a sensor device, and its newest message '
                                      'meanwhile; removed a day after.'),
        'sensors_device_state': _('When each sensor device last sent something, and how many of its messages were '
                                  'taken, came late or could not be stored.'),
        'sensors_ingest_status': _('Whether the service that receives sensor values is running and connected, and how '
                                   'many messages wait or were lost.'),
        'sensors_kept_loss_acks': _('Who confirmed having seen that sensor messages were lost, when, and how many they '
                                    'were.'),
        'sensors_payload_format': _('How the messages of a kind of sensor device are written, so that their values can '
                                    'be read.'),
        'sensors_quality_flag': _('The marks a sensor reading can carry, such as out of range, and which of them make '
                                  'it unusable.'),
        # Alarms
        'alarm_acknowledgement_notes': _('What people wrote when they acknowledged an alarm: what they found or did.'),
        'alarm_acknowledgements': _('Who said they had seen an alarm, and when.'),
        'alarm_clearances': _('When each alarm ended, and why.'),
        'alarm_deadbands': _('How far back inside its limit a water value must come before its alarm ends, per parameter.'),
        'alarm_delivery_attempts': _('Each try at sending an alarm to a person: whether it went through, or what went '
                                     'wrong.'),
        'alarm_escalations': _('When an alarm went on to the next people because nobody had acknowledged it in time.'),
        'alarm_notifications': _('Which alarm is told to which person, in which way, and since when it was ready to be '
                                 'sent.'),
        'alarm_open': _('The alarms that have not ended yet.'),
        'alarm_outbox': _('The alarm messages still waiting to be sent.'),
        'alarm_queue_repairs': _('When the program found and repaired a mismatch in its lists of open alarms and '
                                 'waiting sensor events.'),
        'alarm_recipient_rules': _('Who is told of which alarms: by site, department and severity, at which step, how, '
                                   'and whether only while on shift.'),
        'alarm_severity_policies': _('How alarms of each severity behave: how long before one is raised, goes on to '
                                     'the next people or is sent again.'),
        'alarm_shelve_ends': _('Who ended the snooze of an alarm early, and when.'),
        'alarm_shelves': _('Who snoozed an open alarm, until when and why. The alarm stays, but nobody is told of it '
                           'meanwhile.'),
        'alarm_subject_state': _('Since when something watched has been wrong, or right again, while the program waits '
                                 'before it raises or ends an alarm.'),
        'alarm_unmirrored_events': _('Sensor alarm events that have not become an alarm yet.'),
        'alarm_worker_status': _('Whether the part of the program that watches for alarms is running, and when it last '
                                 'looked.'),
        'alarms': _('Every alarm there has been: what was wrong, where, how serious it was and when it began.'),
        # Administration
        'account_mails': _('The e-mails sent for accounts, invitations and password resets: to whom, and whether they '
                           'went out.'),
        'audit_log': _('Who did what to which record, and when. Nobody can edit it. What was changed is read on the '
                       'Activity log page.'),
        'auth_group': _('Roles: a name and the permissions it allows.'),
        'auth_group_permissions': _('Which permissions each role allows.'),
        'auth_permission': _('Every right a role can be given: read, create, edit and delete for each kind of record, '
                             'and a few of their own.'),
        'auth_user': _('The people who can sign in, with their account details. Passwords are stored unreadable and '
                       'never shown.'),
        'auth_user_groups': _('Which roles each user has.'),
        'auth_user_user_permissions': _('Permissions given to one user directly instead of through a role.'),
        'core_access_events': _('Who read which confidential record, when and on which page.'),
        'core_detached_links': _('The links a deletion cut on records that stayed, kept so that a restore can put them '
                                 'back.'),
        'core_kept_tables': _('Which tables keep every earlier version of their rows, and since when.'),
        'core_rev': _('Counters that move when a record changes, so that the program knows which worked-out figures to '
                      'work out again.'),
        'core_row_versions': _('The versions of the rows of the tables that keep their history, each with the time it '
                               'applied.'),
        'core_server_lines': _('What the farm’s server said of itself at its last check: backups, disk and services.'),
        'core_sign_ins': _('Every sign-in, refused try and sign-out: whose account, when and from which browser.'),
        'entry_keys': _('Which record each sent form made, so that the same form sent twice makes only one.'),
        'platform_settings': _('The company’s own rules for the whole program, such as how far back a record may be '
                               'dated. One row.'),
        'profiles': _('The language each person has chosen.'),
    },
    # What the program calls the tables whose models have no name of their own in the person's language. Every page that
    # names their records reads it (core.database.name_models), not this viewer alone.
    names={
        'task_assignees': _('people a task is for'),
        'task_checklist_items': _('task checklist lines'),
        'task_notes': _('task notes'),
        'task_series_assignees': _('people a recurring task is for'),
        'task_series_checklist_items': _('recurring task checklist lines'),
        'account_mails': _('account e-mails'),
        'audit_log': _('activity log'),
        'auth_group': _('roles'),
        'core_detached_links': _('links kept for a restore'),
        'core_rev': _('change counters'),
        'entry_keys': _('sent forms'),
        'profiles': _('chosen languages'),
    },
)
