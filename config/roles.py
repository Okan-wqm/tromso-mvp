from django.utils.translation import gettext_lazy as _, gettext_noop

from core.roles import Preset
from experiments.roles import PRESETS as RESEARCH
from hr.roles import PRESETS as PRODUCTION


def rights(actions, models):
    """The names of some rights on some models: rights('view add', 'farm.stockoperation farm.licecount')."""
    named = [name.split('.') for name in models.split()]
    return tuple(f'{app}.{action}_{model}' for action in actions.split() for app, model in named)


# Where the fish are and what is read beside them on every farm page. Read alone.
PLACES = 'farm.site farm.productiondepartment farm.system farm.equipment farm.equipmenttype farm.tank'
# What the figures are judged by. Read alone: a limit, a medicine or a rule is changed by the platform admin, or by the
# person the platform admin gives that right to.
LIMITS = ('farm.species farm.waterlimit farm.waterfreshness farm.medicine farm.handlingrule farm.licerule '
          'farm.healthcontrolrule farm.mortalitylimit')
FEEDING_TABLES = ('farm.feed farm.feedingprotocol farm.protocolassignment farm.temperatureprofile '
                  'farm.temperatureprofileassignment')
# The farm facts of a confidential experiment's tanks, never the experiment itself: every role that records on the fish has
# it (owner decision C2.3, experiments 0005), so no fish is left unseen by who keeps it alive.
OVERSEE = rights('oversee', 'experiments.experiment')
# Reading them is using them: writing in one's own conversations, starting and completing one's own tasks.
TOGETHER = rights('view', 'tasks.task messaging.conversation')

# The ready roles the platform admin may start from (core.roles; README, Roles and users). A proposal: each is on the side of
# less, so an administrator adds what a farm wants more, knowingly. A record is corrected by a void and a new entry (who, when
# and why, logged; asked about where it would lift a withdrawal), so a wrong figure must not wait for the platform admin: the
# site manager voids what the daily round and the store type, fish health its own records, and nobody else voids. None of
# those below deletes anything else, changes the setup (HR its own), or gives a right on roles, users, the activity log or the
# platform's settings; HR alone reads people.
READY_ROLES = (
    Preset(gettext_noop('Site manager'), (
        *rights('view', PLACES), *rights('view', LIMITS), *rights('view', FEEDING_TABLES),
        *rights('view', 'inventory.storagelocation monitoring.monitorboard farm.samplingpoint farm.weightsource '
                        'farm.slaughterfacility farm.supplier farm.harvestrecord farm.treatment tasks.taskseries '
                        'alarms.alarm sensors.reading knowledge.document knowledge.knowledgeentry'),
        *rights('view add delete', 'farm.stockoperation farm.feedingrecord farm.watermeasurement farm.licecount '
                                   'farm.healthevent inventory.inventoryoperation'),
        *rights('view add change', 'farm.handlingplanitem farm.productionplan'),
        *rights('change', 'alarms.alarm'), *rights('add change', 'tasks.task'),
        'reports.notify_report',
        *TOGETHER, *OVERSEE),
        can=_('Runs the farm from day to day: records what happens to the fish, feedings, water samples, sea-lice counts, '
              'health events and the store’s movements, and takes a wrong one back, whoever typed it (Void, with the '
              'reason; it is logged). Records that Mattilsynet was told of a health event. Plans harvests and production, '
              'gives out tasks and acknowledges alarms. Reads the setup, the limits, the treatments and the library. Sees the fish in '
              'the tanks of confidential experiments, never the experiment.'),
        cannot=_('Cannot record or void a treatment, delete a plan or a task, or change the setup, the limits or the feeding '
                 'tables. It opens nothing of the people’s shifts and leave, and no regulatory report.')),
    Preset(gettext_noop('Fish keeper'), (
        *rights('view', 'farm.site farm.tank farm.feed farm.species farm.feedingprotocol farm.treatment alarms.alarm'),
        *rights('view add', 'farm.stockoperation farm.feedingrecord farm.watermeasurement farm.licecount farm.healthevent'),
        *TOGETHER, *OVERSEE),
        can=_('Does the daily round: records deaths, weighings, moves and harvests, feedings, water samples and sea-lice '
              'counts, and reports what is seen on the fish (gasping, wounds, not feeding). Reads the health events with what '
              'the vet recommends, the treatments and the alarms, and does their own tasks. Sees the fish in the tanks of '
              'confidential experiments, never the experiment.'),
        cannot=_('Cannot take a wrong record back: the site manager does (Void, with the reason). Cannot change a health event '
                 'or record a treatment, plan, or open the store, the setup’s limits, the reports or the people’s shifts and '
                 'leave.')),
    Preset(gettext_noop('Fish health'), (
        *rights('view', PLACES), *rights('view', LIMITS), *rights('view', FEEDING_TABLES),
        *rights('view', 'farm.samplingpoint farm.stockoperation farm.feedingrecord farm.watermeasurement farm.harvestrecord '
                        'farm.handlingplanitem alarms.alarm sensors.reading knowledge.document knowledge.knowledgeentry'),
        *rights('view add change delete', 'farm.treatment farm.healthevent'),
        *rights('view add delete', 'farm.licecount'),
        'reports.notify_report',
        *TOGETHER, *OVERSEE),
        can=_('For the vet or the fish-health biologist: records and changes treatments and health events, records sea-lice '
              'counts, and takes a wrong one of these back, whoever typed it (Void, with the reason; it is logged). Records '
              'that Mattilsynet was told of a health event. Reads '
              'the fish, their feeding, their water, the harvests and their plan, the medicines, the limits, the alarms and '
              'the library. Sees the fish in the tanks of confidential experiments, never the experiment.'),
        cannot=_('Cannot record or void a death, a feeding or a water sample: the site manager does. Cannot void a treatment '
                 'while medicine taken from the store for it stands: the site manager voids that first. Cannot change a '
                 'medicine or a limit. It opens nothing of the store, the people’s shifts and leave, and no regulatory '
                 'report.')),
    Preset(gettext_noop('Store keeper'), (
        *rights('view', 'inventory.storagelocation farm.feed farm.medicine farm.supplier'),
        *rights('view add', 'inventory.inventoryoperation'),
        *TOGETHER),
        can=_('Records what comes into the store, what leaves it, moves, write-offs and counts, and reads the feed plan, the '
              'storage locations, the feeds, the medicines and the suppliers. Does their own tasks.'),
        cannot=_('Cannot take a wrong entry back: the site manager does (Void, with the reason). Cannot record a feeding, or '
                 'change a feed, a medicine, a storage location or a supplier. It opens no page of the fish, their water or '
                 'their health; the feed plan names the batches and their feed.')),
    Preset(gettext_noop('HR'), (
        *rights('view add change', 'hr.employee hr.officedepartment hr.shift hr.leaverequest hr.leavetype hr.leaveallowance '
                                   'hr.holiday hr.workingtimegroup'),
        *rights('view change', 'hr.schedulingsettings'),
        *rights('view', 'hr.shiftassignment hr.attendancerecord messaging.conversation'),
        *rights('all', 'hr.employee')),
        can=_('Keeps the register of everyone who works here, the office’s departments, the shifts, the holidays, the leave '
              'types and the working-time settings, and decides leave requests. Reads everybody’s shifts, attendance and '
              'leave with its reason, sick leave among it, and the name of everyone on site, for an evacuation.'),
        cannot=_('Cannot delete anything, plan a shift, or enter or correct attendance. It opens no page of the fish, and '
                 'makes no account and no role.')),
    Preset(gettext_noop('Visitor, read only'), (
        *rights('view', PLACES),
        *rights('view', 'farm.species farm.feed farm.stockoperation farm.feedingrecord farm.watermeasurement '
                        'farm.harvestrecord')),
        can=_('For a student, an auditor or a partner with an account of their own: reads the sites, the tanks and their '
              'equipment, the fish in them, their feeding, their water and the harvests.'),
        cannot=_('Cannot record, change or delete anything. It opens no page of treatments and health events, the store, the '
                 'alarms, the reports, the library or the people, and does not see the fish of confidential experiments.')),
    *PRODUCTION,
    *RESEARCH,
)

# The areas no ready role opens, decided one by one: the platform admin ticks them on a role of the farm's own. An area that is
# neither here nor in a ready role fails core.tests_ready_roles: whoever adds an area decides.
LEFT_OUT = (
    # What the authority is told: Read alone shows figures of every tank, confidential ones too (Area.note). Of the reports
    # themselves Fish health and Site manager have Notify alone, which opens none of them (reports/notice.py).
    'reports.OpenQuestion', 'reports.LossCategory', 'reports.LossPlacement',
    # Where live values come from, and how a card is drawn: set up once, by who knows the plant.
    'sensors.Connection', 'sensors.PayloadFormat', 'sensors.Device', 'sensors.Channel', 'sensors.Binding',
    'sensors.DeadLetter', 'sensors.Credential',
    'monitoring.CardTemplate', 'monitoring.CardTemplateAssignment', 'monitoring.PhWindowScale',
    # When an alarm is raised, who hears of it and who may silence it.
    'sensors.AlarmRule', 'sensors.AlarmEvent', 'alarms.AlarmShelve', 'alarms.RecipientRule', 'alarms.SeverityPolicy',
    'alarms.ParameterDeadband',
    # The platform owner's own, and the server's health, for whoever runs it.
    'core.PlatformSettings', 'farm.OpeningBalance', 'core.AuditLog', 'core.ServerLine',
)
