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
    # One line per table where the model's docstring does not say it in the project's words.
    descriptions={
        'employees': _('The people of the company for HR: number, name (or the account that names them), type and the '
                       'first and last day. No pay, bank or identity number is kept.'),
        'shifts': _('The shift patterns of the roster: a start and an end on the wall clock of the site, a break and a grace.'),
        'holidays': _('Days that are not working days, for every site or for one.'),
        'scheduling_settings': _('The one row of scheduling limits and defaults (rest, breaks, daily and weekly hours, days in '
                                 'a row, working weekdays, punch window).'),
        'working_time_groups': _('The ordinary working time of a kind of work (its week, over how many weeks it is averaged, '
                                 'its longest day), for the people who do not have the standard week.'),
        'shift_assignments': _('One person’s plan for one day: the shift they start that day, or none for planned off.'),
        'leave_types': _('The kinds of leave the company grants (annual, sick, parental), with the days a year and whether a request needs approval.'),
        'leave_allowances': _('Extra days of leave for one person, type and year (carried over, or given on top), with why.'),
        'leave_requests': _('A person’s request to be away from a first to a last day, and how it was decided; its reason and note are masked.'),
        'attendance_records': _('One stretch of a person’s presence: from a clock-in to a clock-out, by the person or entered by hand; its note is masked.'),
        'clock_out_proposals': _('When a person says they left, for a clock-out they forgot: read by who closes the stretch.'),
        'postings': _('Where each person works from a day: one department, production or office, and the title.'),
        'office_departments': _('The company’s office departments (finance, administration), nested under one another.'),
        'auth_user': _('People who can sign in: account details and a hash of the password.'),
        'auth_group': _('Roles: a name and the permissions it allows.'),
        'auth_permission': _('Every permission that exists: view, add, change and delete of each model, and the custom ones.'),
        'auth_group_permissions': _('Which permissions each role allows.'),
        'auth_user_groups': _('Which roles each user has.'),
        'auth_user_user_permissions': _('Permissions given to one user directly instead of through a role.'),
        'supplier_sites': _('Which sites each supplier delivers to or works at.'),
        'water_sampling_points': _('Where a water sample is taken: a named place on one unit, one system’s loop or one '
                                   'piece of equipment, of a kind that says whether it sees the stream in, the water '
                                   'within or the stream out.'),
        'monitor_boards': _('The named wall screens of Monitoring: a name, the template its cards are drawn with by default, '
                            'how wide its cards are and how often its screens ask.'),
        'monitor_board_units': _('The cards of each monitoring board: a unit and, when it differs from the board, the '
                                 'template its card is drawn with.'),
        'monitor_card_templates': _('The monitoring card templates: a name, the widgets of the card as a layout and the '
                                    'template its flip link shows. Three are built in and never change.'),
        'monitor_card_assignments': _('Which template a unit’s card gets: a rule for one unit, system, system type, species '
                                      'or kind of unit, or the one rule for every unit.'),
        'treatment_units': _('Which units each treatment was given in.'),
        'health_event_units': _('Which units each health event concerns; none for the whole site.'),
        'document_species': _('Which species each library document is about.'),
        'knowledge_entry_species': _('Which species each knowledge entry holds for.'),
        'slaughter_facility_species': _('Which species each slaughter facility takes.'),
        'sensors_channel_state': _('What the ingest service remembers of each sensor channel: its last value, the last stored '
                                   'value the deadband is measured from and the values not stored since.'),
        'sensors_device_state': _('What the ingest service has seen of each sensor device: its last message and how many '
                                  'it took, took late, could not store or ignored.'),
        'sensors_device_listening': _('Until when somebody listens to a sensor device, and its newest message meanwhile; '
                                      'removed a day after.'),
        'sensors_ingest_status': _('The ingest service’s heartbeat per broker connection: connected or not, messages '
                                   'waiting, its last commit, and the messages it alone held: waiting or lost.'),
        'sensors_dead_letter': _('Messages the ingest service could not store, kept as evidence and counted.'),
        'sensors_contract': _('The one row both Django and the ingest service read: the contract’s version, the '
                              'configuration’s epoch and the time limits.'),
        'sensors_quality_flag': _('The bits of a sensor reading’s quality and which of them make a reading bad.'),
    },
)
