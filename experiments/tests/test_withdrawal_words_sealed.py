"""12c-G2 (the chapter 12c walk, medium): a withdrawal held the fish of an open unit and named the course that holds them,
inside a confidential cell, to a person outside it. X's lead's course (Salmosan vet., a bath of X's first tank, the day
before yesterday and yesterday) holds X's batch; today the platform's administrator moves 50 of those fish out of the
cell into the open tank T-01. A person outside X with every right then opened Production units: the hold on T-01 said
"These fish were treated in a restricted unit." and then the course, "Salmosan vet., bath from … to …".

The withdrawal is worked out as the system and holds the fish for everyone (its batch and its end are said to everyone);
what holds them is said only to whoever may read its source (`farm.health.withdrawal.withheld`, read by `describe`, THE
words of a withdrawal: every registry block is the provider's, and the guard's warnings and the Treatments page call
it). Asked here of every place that says a withdrawal to a person: the registry's blocks, the Production units page in
both looks (its drawer's handling panel), the monitoring card, the handling check, the harvest's refusal for food
(11-G4), the withdrawal guard's question, a medicated feeding's words; X's member reads the course everywhere. The guard
below holds the words to `describe`."""
import ast
import csv
import io
import pathlib
from copy import copy
from datetime import timedelta
from decimal import Decimal

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from core import sealing
from farm.handling import check, withdrawal as registry
from farm.health import services as health_services, withdrawal
from farm.models import Feed, HandlingAcknowledgement
from farm.stock import services as stock_services
from farm.tests.helpers import going_on, stock_fish
from farm.tests.test_stock import make_unit

from ..models import Member
from . import world
from .test_batch_survival_sealed import monitoring_card, page

D = Decimal
WITHHELD = 'What holds them is in confidential work that is not shared with you.'


class MovedOutOfACellTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)                 # X's course: cls.treatment, Salmosan vet., in X's first tank
        cls.cell_tank = cls.sealed_tanks[0]
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        day = cls.today
        going_on(stock_services.record_transfer, cls.boss, source=cls.cell_tank, batch=cls.sealed_batch, day=day,
                 legs=[(cls.open_tank, 50)], reason='density',
                 handling_ack=check.assess('transport', cls.cell_tank, day, cls.sealed_batch).fingerprint)
        cls.fresh_tank = make_unit('T-09', cls.hall)
        cls.fresh = stock_fish(cls.boss, cls.fresh_tank, 100, '50', days_ago=5, species=cls.salmon)

    def blocks(self, user=None):
        if user is None:
            with sealing.system('a test: the blocks as the system works them out'):
                return registry.blocks_of([self.open_tank])[self.open_tank.pk]
        with sealing.as_viewer(user):
            return registry.blocks_of([self.open_tank])[self.open_tank.pk]

    def test_the_block_holds_for_everyone_and_says_its_course_to_whoever_may_read_it(self):
        system = self.blocks()
        self.assertTrue(system)
        self.assertTrue(all(self.medicine.name in block.reason for block in system), [b.reason for b in system])
        outside = self.blocks(self.outsider)
        # the same fish held to the same end for everyone
        self.assertEqual([(b.batch.pk, b.until, b.approximate) for b in outside],
                         [(b.batch.pk, b.until, b.approximate) for b in system])
        for block in outside:
            with self.subTest(batch=block.batch.code):
                self.assertNotIn(self.medicine.name, block.reason)
                self.assertNotIn(self.cell_tank.code, block.reason)
                self.assertIn(WITHHELD, block.reason)
        for block in self.blocks(self.member):
            self.assertIn(self.medicine.name, block.reason)

    def test_production_units_in_both_looks_and_the_monitoring_card(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                html = page(self, self.outsider, 'farm:production_units', unit=self.open_tank.pk, ui=look)
                self.assertNotIn(self.medicine.name, html)
        drawer = page(self, self.outsider, 'farm:production_units', unit=self.open_tank.pk, ui='classic')
        self.assertIn(f'medicine withdrawal of {self.sealed_batch.code}', drawer)
        self.assertIn(WITHHELD, drawer)
        self.assertIn(self.medicine.name, page(self, self.member, 'farm:production_units', unit=self.open_tank.pk,
                                               ui='classic'))
        for look in ('', 'next'):
            with self.subTest(card=look):
                self.assertNotIn(self.medicine.name, monitoring_card(self, self.outsider, self.open_tank, look))

    def test_the_handling_check(self):
        with sealing.as_viewer(self.outsider):
            said = [warning.message() for warning in check.assess('harvest', self.open_tank, self.today).warnings]
        self.assertTrue(any(f'medicine withdrawal of {self.sealed_batch.code}' in text for text in said), said)
        self.assertFalse([text for text in said if self.medicine.name in text], said)
        with sealing.as_viewer(self.member):
            said = [warning.message() for warning in check.assess('harvest', self.open_tank, self.today).warnings]
        self.assertTrue(any(self.medicine.name in text for text in said), said)

    def test_the_harvest_for_food_is_refused_with_the_batch_and_its_end_alone(self):
        with sealing.as_viewer(self.outsider):
            seen = check.assess('harvest', self.open_tank, self.today, self.sealed_batch).fingerprint
            with self.assertRaises(ValidationError) as caught:
                stock_services.record_harvest(self.outsider, unit=self.open_tank, batch=self.sealed_batch,
                                              day=self.today, count=1, measured_weight_kg=D('1'),
                                              facility=self.facility, handling_ack=seen)
        errors = caught.exception.message_dict
        self.assertIn('purpose', errors)
        self.assertIn(f'medicine withdrawal of {self.sealed_batch.code}', errors['purpose'][0])
        self.assertNotIn(self.medicine.name, str(errors))

    def test_the_withdrawal_guards_question(self):
        def asked(user):
            with sealing.as_viewer(user):
                seen = check.assess('transport', self.fresh_tank, self.today, self.fresh).fingerprint
                with self.assertRaises(withdrawal.WithdrawalChanged) as caught:
                    stock_services.record_transfer(user, source=self.fresh_tank, batch=self.fresh, day=self.today,
                                                   legs=[(self.open_tank, 10)], reason='density', handling_ack=seen)
                return caught.exception.change.messages()
        said = asked(self.outsider)
        self.assertTrue(said)
        self.assertTrue(any(self.fresh.code in text for text in said), said)
        self.assertFalse([text for text in said if self.medicine.name in text or self.cell_tank.code in text], said)
        self.assertTrue(any(self.medicine.name in text for text in asked(self.member)))

    def test_a_withdrawal_gone_past_says_its_course_to_whoever_may_read_it_alone(self):
        """The acknowledgement stored of the held fish harvested to be destroyed, read back on Warnings gone past, in its file
        and on Stock records (farm/handling/passed.py)."""
        with sealing.as_viewer(self.outsider):
            seen = check.assess('harvest', self.open_tank, self.today, self.sealed_batch).fingerprint
            going_on(stock_services.record_harvest, self.outsider, unit=self.open_tank, batch=self.sealed_batch, day=self.today,
                     count=1, measured_weight_kg=D('0.04'), facility=self.facility, purpose='destruction', loss_reason='sick',
                     handling_ack=seen)
        [held] = HandlingAcknowledgement.objects.filter(warning='withdrawal', batch=self.sealed_batch, operation__kind='harvest')
        self.assertEqual(held.withdrawal_source, f'treatment:{self.treatment.pk}')
        said = f'medicine withdrawal of {self.sealed_batch.code}'
        places = [(name, look) for name in ('farm:warnings_gone_past', 'farm:stock_records') for look in ('classic', 'next')]
        for name, look in places:
            with self.subTest(name=name, look=look):
                outside = page(self, self.outsider, name, look)
                self.assertIn(said, outside)
                self.assertIn(WITHHELD, outside)
                for hidden in (self.medicine.name, self.cell_tank.code, str(self.treatment.pk)):
                    self.assertNotIn(hidden, outside)
                self.assertIn(f'Given: {self.medicine.name}', page(self, self.member, name, look))
        for user, source, named in ((self.outsider, '', False), (self.member, held.withdrawal_source, True)):
            with self.subTest(file=user.get_username()):
                text = page(self, user, 'farm:warnings_gone_past', 'classic', format='csv')
                [row] = [row for row in csv.DictReader(io.StringIO(text))
                         if row['warning'] == 'withdrawal' and row['batches'] == self.sealed_batch.code]
                self.assertEqual((row['withdrawal_of'], row['shown']), (source, WITHHELD))      # `shown`: as the outsider was asked
                self.assertEqual(str(self.treatment.pk) in text, named)
                self.assertNotIn(self.medicine.name, text)

    def test_a_combined_lot_names_no_unit_it_may_not_see(self):
        with sealing.system('a test: the lots as the system works them out'):
            hold = next(each for each in withdrawal.of_units([self.open_tank])[self.open_tank.pk]
                        if each.batch_id == self.sealed_batch.pk)
        self.assertFalse(hold.shared)
        self.assertEqual(hold.treated_in, (self.cell_tank.code,))
        combined = withdrawal.Combined(batch=self.sealed_batch, unit=self.open_tank, withdrawal=hold)
        with sealing.as_viewer(self.outsider):
            said = combined.message()
        self.assertIn(WITHHELD, said)          # a withheld course's units are not said at all (core-fixes-6a-2 B8)
        self.assertNotIn(self.cell_tank.code, said)
        self.assertNotIn(self.medicine.name, said)
        with sealing.as_viewer(self.member):
            said = combined.message()
        self.assertIn(self.cell_tank.code, said)
        self.assertIn(self.medicine.name, said)

    def test_a_medicated_feeding_it_may_not_read_is_not_said_either(self):
        medicated = Feed(name='XQZ medicated pellet', code='MQ-1', feed_type='medicated', pellet_size_mm=D(4))
        feeding = copy(self.feeding)                 # X's feeding (X's first tank, yesterday), with a medicated feed
        feeding.feed = medicated
        held = withdrawal.Withdrawal(self.sealed_batch.pk, None, True, feeding=feeding,
                                     gives_up=feeding.date + timedelta(days=30))
        with sealing.as_viewer(self.outsider):
            said = withdrawal.describe(held)
        self.assertEqual(said, WITHHELD)
        with sealing.as_viewer(self.member):
            self.assertIn(medicated.name, withdrawal.describe(held))


class ClosedCellCourseTests(TestCase):
    """core-fixes-6a-2 B8 (REVIEW-1 of core-fixes-6a, L5): fish moved out of a CLOSED cell were told where their hidden
    course was given. PastCellWorld: X's third tank was in X's cell until yesterday; X bathed its fish yesterday, inside
    the cell. Today the tank is open (everyone sees its code) and 10 of its fish are moved into T-01, where they hold the
    open batch. The hold on T-01 said "These fish were treated in XQZ-3." beside the withheld words: where a course nobody
    outside X may read was given. When the source is withheld, neither the unit it was given in nor the unit the fish
    shared with it is said; X's member reads both."""

    @classmethod
    def setUpTestData(cls):
        from farm import withdrawal_gate as gate
        from farm.models import Treatment
        from .test_batch_survival_sealed import build_past_cell
        build_past_cell(cls)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        with gate.opened('test fixture: a course inside the cell, straight in the database'):
            course = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice',
                                              start_date=cls.today - timedelta(days=1),
                                              end_date=cls.today - timedelta(days=1), notes='XQZ course inside the cell')
            course.units.set([cls.tank])
        going_on(stock_services.record_transfer, cls.boss, source=cls.tank, batch=cls.open_batch, day=cls.today,
                 legs=[(cls.open_tank, 10)], reason='density',
                 handling_ack=check.assess('transport', cls.tank, cls.today, cls.open_batch).fingerprint)

    def reasons(self, user):
        with sealing.as_viewer(user):
            return ' '.join(block.reason for block in registry.blocks_of([self.open_tank])[self.open_tank.pk])

    def test_the_unit_of_a_withheld_course_is_not_said(self):
        outside = self.reasons(self.outsider)
        self.assertIn(WITHHELD, outside)
        self.assertNotIn(self.tank.code, outside)
        self.assertIn(f'treated in {self.tank.code}', self.reasons(self.member))

    def test_the_sites_sign_does_not_say_that_it_was_an_anaesthetic(self):
        """The sign must stand for everyone; that it was the sedation of a routine count is the course's (farm/health/sign.py).
        The fish are held in open units alone: X's own course, in a unit the outsider may not read, is voided."""
        going_on(health_services.void_treatment, self.boss, self.treatment, 'typed twice')
        type(self.medicine).objects.filter(pk=self.medicine.pk).update(kind='anaesthetic', lice_report_code='')
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                outside, member = (page(self, user, 'farm:site_list', look) for user in (self.outsider, self.member))
                self.assertIn('It must stand beside the site number, seen from the sea and the way in', outside)
                self.assertIn(f'({self.open_tank.code}, {self.tank.code})', outside)
                self.assertNotIn('sedation', outside)
                self.assertIn('Not when it was the sedation of a routine sea-lice count.', member)

    def test_nor_on_a_combined_lot(self):
        with sealing.system('a test: the lots as the system works them out'):
            hold = next(each for each in withdrawal.of_units([self.open_tank])[self.open_tank.pk]
                        if each.batch_id == self.open_batch.pk)
        self.assertEqual(hold.treated_in, (self.tank.code,))
        combined = withdrawal.Combined(batch=self.open_batch, unit=self.open_tank, withdrawal=hold)
        with sealing.as_viewer(self.outsider):
            said = combined.message()
        self.assertIn(WITHHELD, said)
        self.assertNotIn(self.tank.code, said)
        with sealing.as_viewer(self.member):
            self.assertIn(self.tank.code, combined.message())


class WithdrawalWordsGuardTests(SimpleTestCase):
    """The words of a withdrawal are `describe`'s alone (12c-G2): every registry block is built by the health
    provider with `describe`'s words, a course's medicine and method are put into words only by `describe` in the
    withdrawal module, and no other module puts a withdrawal's course into words (a command reads as the system and is
    named)."""

    ROOT = pathlib.Path(settings.BASE_DIR)
    MODULE = 'farm/health/withdrawal.py'
    # A command reads as the system (enter_process_system): its operator is told every course.
    EXEMPT = {'farm/management/commands/withdrawal_ends.py': 'a command, read as the system',
              'farm/management/commands/withdrawal_floors.py': 'a command, read as the system'}

    def sources(self):
        """(path, tree) of every module of the project's apps, but their tests and migrations."""
        root = self.ROOT.resolve()
        for config in apps.get_app_configs():
            folder = pathlib.Path(config.path).resolve()
            if not folder.is_relative_to(root):
                continue
            for path in sorted(folder.rglob('*.py')):
                name = path.relative_to(root).as_posix()
                parts = name.split('/')
                if 'tests' in parts or 'migrations' in parts or parts[-1].startswith('tests') \
                        or parts[-1] in ('test_world.py', 'testing.py'):
                    continue
                yield name, ast.parse(path.read_text(encoding='utf-8'))

    @staticmethod
    def functions(tree):
        """{node: the name of the outermost function it is in}."""
        found = {}
        for top in ast.walk(tree):
            if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(top):
                    found.setdefault(node, top.name)
        return found

    def test_every_block_is_the_providers_with_describes_words(self):
        built = []
        for name, tree in self.sources():
            where = self.functions(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, 'id', getattr(node.func, 'attr', '')) \
                        == 'WithdrawalBlock':
                    built.append((name, where.get(node), node))
        self.assertEqual([(name, function) for name, function, _node in built], [(self.MODULE, 'provider')])
        reason = built[0][2].args[3]
        self.assertEqual(ast.unparse(reason), 'describe(withdrawal, hidden)')

    def test_a_courses_medicine_and_method_are_put_into_words_by_describe_alone(self):
        tree = ast.parse((self.ROOT / self.MODULE).read_text(encoding='utf-8'))
        where = self.functions(tree)
        found = {where.get(node) for node in ast.walk(tree)
                 if isinstance(node, ast.Attribute) and node.attr in ('medicine', 'get_method_display')}
        self.assertEqual(found, {'describe'})

    def test_no_other_module_says_a_withdrawals_course(self):
        found = []
        for name, tree in self.sources():
            if name == self.MODULE or name in self.EXEMPT:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == 'medicine' \
                        and isinstance(node.value, ast.Attribute) and node.value.attr in ('treatment', 'source'):
                    found.append(f'{name}:{node.lineno} {ast.unparse(node)}')
        self.assertEqual(found, [], 'a withdrawal is said by farm.health.withdrawal.describe, which withholds a course '
                                    'the person may not read')
        for name in self.EXEMPT:
            self.assertTrue((self.ROOT / name).exists(), name)
