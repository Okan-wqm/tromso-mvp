"""What the data map (core.datamap) cannot read from the code, for the core tables."""
from .datamap import Screen, elsewhere, machine, no, system
from .forms import UserForm
from .resources import UserResource
from .server import server, server_now
from .views import activity_log, set_language

HEARTBEAT = ('written by the farm server\'s heartbeat alone (deploy/scripts/heartbeat.sh), as the database\'s backup role: the '
             'app may not write the table')

SCREENS = {
    'PlatformSettings': Screen(
        unread={'singleton': machine('keeps the table to one row')},
        create=no('the migration makes the one row'),
        delete=no('there is always exactly one row (the database refuses a delete)'),
        note="The platform owner's rules, read by core.platform only.",
    ),
    'AuditLog': Screen(
        create=no('written by the code: every create, change, delete, restore and void of every record logs itself '
                  '(core.audit)'),
        edit=no('append-only: a database trigger refuses UPDATE and DELETE, even for the platform admin'),
        delete=no('append-only: a database trigger refuses UPDATE and DELETE, even for the platform admin'),
        read=(activity_log,),
        note="A record's own rows are also shown on the History tab of its edit page.",
        columns={'*': system('written by core.audit when the change is saved')},
    ),
    'AccessEvent': Screen(
        unread={'reason': elsewhere('the read log’s rows are listed in the database viewer, and an experiment’s on its Who looked tab')},
        create=no('written by the code: a read of a sealed experiment by someone outside its team, of the names of the '
                  'people on site (hr.views.on_site), an export (core.sealing.log_access)'),
        edit=no('append-only: a database trigger refuses UPDATE and DELETE, even for the platform admin'),
        delete=no('append-only: a database trigger refuses UPDATE and DELETE, even for the platform admin'),
        read=('experiments:experiment_detail',),
        note='The read log of confidential records; an experiment’s lead reads its rows on the Who looked tab.',
        columns={'*': system('written by core.sealing.log_access when the record is read')},
    ),
    'DetachedLink': Screen(
        create=no('written by the code: a delete that clears a link its model names (AuditedModel.'
                  'relinked_on_restore: a unit\'s system) keeps it (core.softdelete.execute)'),
        edit=no('a kept link belongs to the delete that cleared it'),
        delete=no('removed by the code: the restore of that delete puts the link back and removes the row '
                  '(core.softdelete.restore)'),
        read=no('read only by the restore of a delete (the admin\'s Restore), to put back what the delete cleared'),
        note='A system\'s delete takes its units out of it; its restore puts them back (behaviour catalogue 2-G9).',
        columns={'*': system('written by core.softdelete.execute when a delete clears the link')},
    ),
    'EntryKey': Screen(
        create=no('written by the code: a new record a form creates stores the form\'s key with it (core.crud, '
                  'F-232)'),
        edit=no('a key belongs to the sending that created its record'),
        delete=no('kept, so a form sent again later still opens the record it created'),
        read=no('read only by the form path, to find the record a key created'),
        note='The same form sent twice creates one record: the second sending finds the first one\'s record here.',
        columns={'*': system('written by core.crud when a form creates a record'),
                 'sent': system('written with the key by a create view: what its form held (core.already)')},
    ),
    'Profile': Screen(
        create=(set_language, UserResource),
        edit=(set_language, UserResource),
        delete=no('a profile goes with its person, and people are deactivated, never deleted'),
        read=(UserResource,),
        note='Today the profile holds the language only: chosen with the language switcher, or on the Users tab.',
        forms=(UserForm,),
        columns={'user': system('the person the profile belongs to')},
    ),
    'AccountMail': Screen(
        create=(UserResource, 'core:user_invite', 'password_reset'),
        edit=no('a row is what became of one mail'),
        delete=no('kept: the users tab shows what became of the last invitation, and the reset form counts an '
                  'account\'s mails of the last hour'),
        read=(UserResource,),
        note='Written when a mail is sent: creating a user and "Send invitation" on the users tab send an invitation, '
             '"Forgot your password?" a reset. Never the link or its token.',
        columns={'*': system('written by core.accountmail when the mail is sent')},
    ),
    'SignIn': Screen(
        create=('login', 'logout'),
        edit=no('a try is written before its password is tried and becomes a sign-in when it was right (core.signin)'),
        delete=no('no page deletes one; the daily job does, after the days Platform settings › Sign-in says'),
        read=(UserResource,),
        note='What the wait after wrong passwords counts; shown on the person\'s page, tab Sign-in, to the platform admin. '
             'Never the text of a name no account has.',
        columns={'*': system('written by core.signin')},
    ),
    'Rev': Screen(
        create=no('written by the database: a trigger of each tracked table moves its revision at commit (core.rev)'),
        edit=no('written by the database; `manage.py core_rev_rebuild` moves every revision after a restore'),
        delete=no('derived data, safe to rebuild: a revision is never deleted'),
        read=no('read by the code that proves a stored figure still valid; the database viewer shows the table'),
        columns={'*': system('moved by the revision triggers (core.operations.TrackRev)')},
    ),
    'RowVersion': Screen(
        create=no('written by the database: a trigger of each kept table opens a version when a row is made or '
                  'changed (core.versions)'),
        edit=no('written by the database: the trigger closes a version when its row is changed or deleted; the app '
                'may not write the table'),
        delete=no('kept: what a row was is never forgotten'),
        read=no('read by the plan from a past start, by the rows\' ids (core.versions.as_of); the database viewer '
                'shows the table with its values masked and without the versions of a row the viewer may not see'),
        columns={'*': system('written by the versions\' triggers (core.operations.version_triggers, each function a '
                             'DefinerTrigger)')},
    ),
    'ServerLine': Screen(
        create=no(HEARTBEAT), edit=no(HEARTBEAT), delete=no(HEARTBEAT), read=(server, server_now),
        note='Each run of the heartbeat replaces every row; an older one is the outside monitor\'s to keep.',
        columns={'*': system('what the server\'s heartbeat found, and when')},
    ),
    'KeptTable': Screen(
        create=no('written by the migration that keeps a table, once its triggers are made: KeepVersions after '
                  'core.operations.version_triggers'),
        edit=no('the moment a table\'s keeping began does not change'),
        delete=no('removed only by that migration going back'),
        read=no('read by the plan from a past start, which says where the rows\' history begins '
                '(core.versions.kept_since)'),
        columns={'*': system('written by the keeping migration')},
    ),
}
