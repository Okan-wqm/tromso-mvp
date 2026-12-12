"""A viewer with no id (an anonymous visitor; `as_viewer(AnonymousUser())`, which the alarm router reads to know which
alarms lie on a sealed cell) holds no team place and no share: every experiment of a barred audience is hidden from them
for every part (REVIEW-6 F6-1). Django compiles a lookup `user_id = None` to `IS NULL`, which every live share to a role
(its person is NULL) and, through the roles' join, every share to a person matched: such a viewer read every part of
every experiment that held a live share of it, and an alarm on such an experiment's cell was routed as open to all.

X here holds, for every part, a live share to a person, one to a role with a member and one to a role with none."""
import ast
import inspect
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import AnonymousUser, Group
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core import sealing

from .. import sealing as provider
from ..models import Experiment, ExperimentShare
from . import world

# A grant lookup that compiled a missing id as Django does for `= None`: a person's id on the people, the team places,
# the shares or the roles' members (sealing-hotfix REVIEW-1 L-1: the person's own table's id too).
IS_NULL_ID = re.compile(r'"(auth_user|auth_user_groups|experiment_members|experiment_shares)"\."(user_id|id)"\s+IS\s+NULL',
                        re.IGNORECASE)
# A lookup keyword on a person (`user_id=`, `user=`, `group__user=`).
ON_A_PERSON = re.compile(r'(^|__)user(_id)?$')
# The same, wider, for the modules that look people up (REVIEW-1 L-1): `users`, `__pk`, `__id` too.
ON_PEOPLE = re.compile(r'(^|__)(user|users|group__user)(_id|__pk|__id)?$')
# The modules that look a person up for what they may read or are told: the seal, the experiments, the alarms and their
# notifications, the tasks, the messages (their code, not their tests or migrations).
PEOPLE_MODULES = ('core/sealing.py', 'experiments', 'alarms', 'tasks', 'messaging')
# A lookup on a person that may be given a missing id on purpose, with why.
MAY_BE_NULL = {
    'messaging/forms.py:AddMembersForm.__init__': 'the participants without a person (an account removed) are left out '
                                                  'of who may be added: IS NULL on purpose, never a person\'s id',
}


class WithoutIdCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        until = timezone.now() + timedelta(days=5)
        auditors = Group.objects.create(name='Auditors')
        cls.student.groups.add(auditors)
        nobody = Group.objects.create(name='Auditors to come')
        for part in ExperimentShare.Part.values:
            ExperimentShare.objects.create(experiment=cls.experiment, user=cls.student, part=part, reason='Audit',
                                           valid_until=until)
            for role in (auditors, nobody):
                ExperimentShare.objects.create(experiment=cls.experiment, group=role, part=part, reason='Audit',
                                               valid_until=until)

    def rows(self, user):
        """{model label: the pks of its rows `user` reads} of every model whose seal filters its rows."""
        found = {}
        with sealing.as_viewer(user):
            for seal in sealing.registry():
                if seal.filters and not seal.model._meta.auto_created:
                    found[seal.model._meta.label] = set(seal.model._default_manager.values_list('pk', flat=True))
        return found


class ReachTests(WithoutIdCase):
    def test_the_reach_hides_the_work_for_every_part(self):
        with sealing.as_viewer(AnonymousUser()):
            found = sealing.reach()
            key = sealing.reach_key()
        for part in provider.REACH_PARTS:
            with self.subTest(part=part):
                self.assertIn(str(self.experiment.pk), found.hidden.get(part, ()))
        self.assertFalse(found.oversee)
        self.assertNotEqual(key, '')

    def test_the_viewer_holds_no_team_place_and_no_share(self):
        self.assertEqual(provider.load(AnonymousUser()), sealing.NOBODY)


class ManagerTests(WithoutIdCase):
    def test_the_managers_show_none_of_its_rows(self):
        """What the viewer reads of every sealed model is what a person outside X, with no share of it, reads."""
        anonymous = self.rows(AnonymousUser())
        self.assertEqual(anonymous, self.rows(self.staff))
        for label, pks in world.sealed_ids(self).items():
            with self.subTest(model=label):
                self.assertEqual(anonymous[label] & set(pks), set())

    def test_the_seal_never_takes_a_reach_for_a_viewer_with_no_id(self):
        """The core's own guarantee, whatever the provider answers: the Reach of a viewer with no id is never the
        provider's Reach of a person, but the provider's statement of the hidden work read with the id a bound NULL,
        which equals no grant (core.sealing._reach_of_nobody). A provider whose Reach would hide nothing from them opens
        no row."""
        with mock.patch.object(provider.Provider, 'reach', staticmethod(lambda user: sealing.Reach())):
            anonymous = self.rows(AnonymousUser())
        self.assertEqual(anonymous, self.rows(self.staff))


class AlarmTests(WithoutIdCase):
    def test_an_alarm_on_its_cell_is_not_routed_to_someone_outside_it(self):
        """The router reads which alarms lie on a sealed cell as a viewer with no id (alarms.routing.Router._sealed):
        X's alarm goes to its keepers, never to the outsider a rule names."""
        from alarms import routing
        from alarms.models import RecipientRule
        RecipientRule.objects.create(level=0, created_by=self.boss, user=self.researcher)
        router = routing.Router(timezone.now(), [self.alarm])
        self.assertIn(self.alarm.pk, router.sealed)
        found = {user.username for user, _rule in router.recipients(self.alarm, 0)}
        self.assertNotIn('researcher', found)
        self.assertIn('lead', found)


class GrantLookupGuardTests(WithoutIdCase):
    def test_no_grant_lookup_compiles_a_missing_id_to_is_null(self):
        """Every grant lookup of the provider, run for a missing id: none compiles `"user_id" IS NULL`."""
        from alarms import routing
        with CaptureQueriesContext(connection) as captured:
            provider.reach(AnonymousUser())
            provider.load(AnonymousUser())
            list(provider._members(None))
            list(provider._shares(None))
            for part in provider.REACH_PARTS:
                list(Experiment._base_manager.filter(provider._seen(None, part)).values_list('pk', flat=True))
            with sealing.as_viewer(AnonymousUser()):
                for part in provider.REACH_PARTS:
                    list(provider.hidden_work(part))
                sealing.reach()
            routing.Router._sealed([self.alarm.pk])
        statements = [query['sql'] for query in captured]
        self.assertTrue(any('experiment_shares' in sql for sql in statements))
        self.assertEqual([sql for sql in statements if IS_NULL_ID.search(sql)], [])

    def test_every_lookup_on_a_person_compares_their_id_through_person(self):
        """A lookup on a person in experiments/sealing.py (`user_id=`, `group__user=`) is given `_person(...)` (a missing
        id a bound NULL) or `Viewing('user')` (the same, read when the statement runs), never the id itself: a new
        grant lookup that passes a raw id fails here."""
        def wrapped(value):
            called = value.func if isinstance(value, ast.Call) else None
            name = called.id if isinstance(called, ast.Name) else getattr(called, 'attr', '')
            return name in ('_person', 'Viewing')

        bare, through = [], 0
        for node in ast.walk(ast.parse(inspect.getsource(provider))):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, 'attr', '')
            if name not in ('Q', 'filter', 'exclude', 'get'):
                continue
            for keyword in node.keywords:
                if keyword.arg and ON_A_PERSON.search(keyword.arg):
                    if wrapped(keyword.value):
                        through += 1
                    else:
                        bare.append(f'{keyword.arg}={ast.unparse(keyword.value)}')
        self.assertEqual(bare, [])
        self.assertGreaterEqual(through, 3)            # the team places' and the shares' (a person, a role)

    def test_no_lookup_on_a_person_in_the_seal_s_modules_takes_a_missing_id(self):
        """REVIEW-1 L-1: in every module that looks a person up (PEOPLE_MODULES), a lookup on a person (`user=`,
        `user_id=`, `users__pk=`, `group__user=`, as a keyword or as a key of a dict of lookups) is never given None or
        a raw id (`x.pk`, `x.id`, `x.user_id`, `user_id`): only `_person(...)`, `Viewing('user')` or a person (a model
        instance, which Django refuses for an anonymous visitor and an unsaved row), or it is listed in MAY_BE_NULL with
        why. Django compiles a missing id to IS NULL, which matches every row with no person."""
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[2]

        def raw(value):
            if isinstance(value, ast.Constant):
                return value.value is None
            if isinstance(value, ast.Attribute):
                return value.attr in ('pk', 'id') or value.attr.endswith('_id')
            return isinstance(value, ast.Name) and (value.id == 'pk' or value.id.endswith('_id'))

        def wrapped(value):
            called = value.func if isinstance(value, ast.Call) else None
            return (called.id if isinstance(called, ast.Name) else getattr(called, 'attr', '')) in ('_person', 'Viewing')

        def lookups(node):
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, 'attr', '')
                if name in ('Q', 'filter', 'exclude', 'get', 'get_or_create', 'update_or_create'):
                    return [(keyword.arg, keyword.value) for keyword in node.keywords if keyword.arg]
            if isinstance(node, ast.Dict):
                return [(key.value, value) for key, value in zip(node.keys, node.values)
                        if isinstance(key, ast.Constant) and isinstance(key.value, str)]
            return []

        paths = []
        for name in PEOPLE_MODULES:
            path = root / name
            paths += [path] if path.is_file() else sorted(path.rglob('*.py'))
        found, read = [], 0
        for path in paths:
            relative = path.relative_to(root).as_posix()
            if '/tests' in relative or '/migrations/' in relative or path.name.startswith('test'):
                continue
            read += 1

            def walk(node, where):
                for child in ast.iter_child_nodes(node):
                    inner = where
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        inner = f'{where}.{child.name}' if where else child.name
                    for key, value in lookups(child):
                        if ON_PEOPLE.search(key) and raw(value) and not wrapped(value):
                            found.append(f'{relative}:{where or "<module>"}')
                    walk(child, inner)
            walk(ast.parse(path.read_text(encoding='utf-8')), '')
        self.assertGreater(read, 20)
        self.assertEqual(sorted(set(found)), sorted(MAY_BE_NULL))


class ShareTargetTests(WithoutIdCase):
    def test_a_share_names_one_person_or_one_role_before_it_touches_a_row(self):
        """REVIEW-1 L-1: `services.share` with no person and no role revoked every live share of the part given to a role
        (`user=None` is IS NULL) before its insert failed; with both it took the role. It refuses either first, whatever
        a form lets through."""
        from django.core.exceptions import ValidationError
        from .. import services
        until = timezone.now() + timedelta(days=5)
        auditors = Group.objects.get(name='Auditors')
        live = ExperimentShare.objects.filter(revoked_at__isnull=True).count()
        for grantee, group in ((None, None), (self.researcher, auditors)):
            with self.subTest(grantee=grantee, group=group), CaptureQueriesContext(connection) as captured:
                with self.assertRaises(ValidationError):
                    services.share(self.lead, self.experiment, grantee, ['water'], until, 'Audit', group=group)
                self.assertEqual([query['sql'] for query in captured if 'UPDATE "experiment_shares"' in query['sql']],
                                 [])
        self.assertEqual(ExperimentShare.objects.filter(revoked_at__isnull=True).count(), live)
