"""The Control centre and Deleted records (core.control, core.deleted) tell nobody outside a confidential trial that it is there: the
pages are the same before it and after it and its deletions, and a record of it opens for nobody outside it."""
from dataclasses import replace
from unittest import mock

from django.core.cache import cache
from django.db import connection, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from config import control as words
from core import database, dbgrid, sealing, softdelete
from core.testing import one_moment
from farm import withdrawal_gate
from farm.models import FeedingRecord, Tank, WaterMeasurement
from farm.tests.test_stock import make_unit
from tasks.models import Task

from ..models import Experiment
from . import world


class ControlSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)

    def setUp(self):
        cache.clear()           # what needs a look is kept for a minute (alarms.read.snapshot), another test's farm with it

    def build(self):
        """X as its lead keeps it from everybody else, the platform admin too."""
        world.build_sealed(self, mixed=False)
        Experiment.objects.filter(pk=self.experiment.pk).update(audience='private')

    def read(self):
        """What the pages say to the platform admin, who is in no team of X and holds no Oversee."""
        self.client.force_login(self.boss)
        found = {}
        for url in (reverse('core:control_board'), reverse('core:deleted'), reverse('core:control') + '?q=feeding',
                    *(reverse('core:control_area', args=[key]) for key in ('facility', 'fish', 'water', 'feeding', 'health', 'tasks', 'research'))):
            answer = self.client.get(url)
            self.assertEqual(answer.status_code, 200, url)
            found[url] = world.page_text(answer)
        return found

    def test_a_hidden_trial_and_its_deletions_make_no_difference(self):
        """But for what the store needs: its book counts every feeding, whoever looks (test_confidential.STOCK_FIGURES, a decision)."""
        areas = tuple(replace(area, signs=lambda user: []) if area.key == 'storage' else area for area in words.AREAS)
        with one_moment(), mock.patch.object(words, 'AREAS', areas):
            before = self.read()
            self.build()
            task = Task(title='Weigh the fish of XQZ', due_date=self.today)
            task.set_place(self.sealed_tanks[0])
            task.save()
            with sealing.system('test fixture: a deletion inside X'), transaction.atomic():
                softdelete.execute(softdelete.plan_delete(task), self.lead)
            after = self.read()
        for url, said in before.items():
            with self.subTest(url=url):
                self.assertEqual(after[url], said)

    def test_a_deleted_record_of_the_trial_opens_for_its_team_s_eyes_only(self):
        self.build()
        with sealing.system('test fixture: a deletion inside X'), withdrawal_gate.opened('test fixture: a deletion inside X'):
            feeding = FeedingRecord.objects.filter(unit__in=self.sealed_tanks).first()
            FeedingRecord.all_objects.filter(pk=feeding.pk).update(is_deleted=True, void_reason='Entered twice', deleted_at=timezone.now())
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(reverse('core:deleted_record', args=['feeding_records', feeding.pk])).status_code, 404)
        with sealing.as_viewer(self.boss):
            self.assertFalse(Tank.all_objects.filter(pk=self.sealed_tanks[0].pk).exists())

    def delete(self, record, user):
        with sealing.system('test fixture: a deletion'), transaction.atomic():
            softdelete.execute(softdelete.plan_delete(record), user)
        return type(record).all_objects.get(pk=record.pk)

    def page(self, record, **given):
        self.client.force_login(self.boss)
        url = reverse('core:deleted_record', args=[record._meta.db_table, record.pk])
        return self.client.post(url, given, follow=True) if given else self.client.get(url)

    def test_a_parent_the_person_may_not_see_is_not_named(self):
        """A deleted record whose deleted parent is hidden from the person: refused without a name, on the page and by the restore."""
        self.build()
        task = Task(title='Clean the filter', due_date=self.today)
        task.set_place(self.open_tank)
        task.save()
        task = self.delete(task, self.lead)
        tank = self.sealed_tanks[0]
        with mock.patch.object(softdelete, 'missing_parents', lambda records: iter([(Task._meta.get_field('unit'), tank)])):
            page, answer = self.page(task), self.page(task, go='1')
        self.assertEqual(page.context['stopped'], [softdelete.reaches_hidden()])
        for shown in (page, answer):
            self.assertNotIn(tank.code, world.page_text(shown))
        self.assertContains(answer, 'ask the experiment’s lead')
        self.assertTrue(Task.all_objects.get(pk=task.pk).is_deleted)

    def test_what_went_along_and_is_hidden_is_not_left_behind_unsaid(self):
        """The shared probe went with the trial's channel on it: brought back by one who does not see the channel, the probe stood
        again and the trial's channel stayed deleted, and nobody was told."""
        self.build()
        device = self.delete(self.device, self.lead)
        page = self.page(device)
        self.assertEqual(page.context['stopped'], [softdelete.reaches_hidden()])
        self.assertNotIn(self.sealed_channel.name, world.page_text(page))
        self.assertContains(self.page(device, go='1'), 'ask the experiment’s lead')
        self.assertTrue(type(device).all_objects.get(pk=device.pk).is_deleted)
        with sealing.as_viewer(self.lead), transaction.atomic():
            softdelete.restore(device, self.lead)
        with sealing.system('the test reads what came back'):
            self.assertTrue(type(self.sealed_channel).objects.filter(pk=self.sealed_channel.pk).exists())

    def test_a_code_a_hidden_unit_took_can_be_changed(self):
        """Said as it is when a unit is added with that code, and no more: the record was refused and its page asked for nothing."""
        self.build()
        unit = self.delete(make_unit('SPARE-1', self.open_tank.production_department), self.boss)
        with sealing.system('test fixture: the code is taken by a tank of X'):
            Tank.objects.filter(pk=self.sealed_tanks[0].pk).update(code='SPARE-1')
        page = self.page(unit)
        [asked] = page.context['taken']
        self.assertEqual(asked['value'], 'SPARE-1')
        self.page(unit, **{asked['name']: 'SPARE-2'})
        self.assertEqual(Tank.objects.get(pk=unit.pk).code, 'SPARE-2')

    def test_the_estimate_of_a_big_table_is_not_said_beside_rows_hidden_from_the_person(self):
        """The database's estimate knows every row: beside the count the person's own page says, it would say that some are hidden."""
        table = database.find('feeding_records')
        with mock.patch.object(database, 'estimates', lambda: {'feeding_records': 1_234_567}):
            with sealing.as_viewer(self.boss):
                self.assertTrue(table.counts(quick=True)['estimated'])
            self.build()
            with sealing.as_viewer(self.boss):
                self.assertEqual(table.counts(quick=True), table.counts())

    def test_the_samples_of_a_hidden_trial_are_not_in_the_count_of_their_table(self):
        """Review 2, V4: the samples' table is a hypertable, and the database's estimate of it was said before the seal was asked."""
        self.build()
        with connection.cursor() as cursor:
            cursor.execute('ANALYZE water_measurements')
        self.client.force_login(self.boss)
        page = self.client.get(reverse('core:database_table', args=['water_measurements'])).context
        self.assertEqual(page['counts']['rows'], page['grid'].page.paginator.count)
        with sealing.system('test: every sample'):
            self.assertGreater(WaterMeasurement.all_objects.count(), page['counts']['rows'])

    def test_a_voided_sample_is_counted_among_the_deleted_of_the_water(self):
        """Review 2, V3: the board said none, and the list showed it."""
        with sealing.system('fixture'), withdrawal_gate.opened('test fixture: a sample voided'):
            WaterMeasurement.all_objects.filter(pk=WaterMeasurement.objects.first().pk).update(
                is_deleted=True, deleted_at=timezone.now(), deleted_by=self.boss, void_reason='Entered twice')
        self.client.force_login(self.boss)
        listed = self.client.get(reverse('core:deleted'), {'area': 'water'}).context['rows']
        line = next(line for line in self.client.get(reverse('core:control_board')).context['lines'] if line['area'].key == 'water')
        self.assertEqual((line['deleted'], len(listed)), (1, 1))

    def test_a_person_from_whom_something_is_hidden_is_counted_their_own_rows_as_far_as_a_page_may_ask(self):
        """Each row of a big table is asked whether it is theirs: as far as the number said, and the page says that there are more."""
        for code in ('SPARE-1', 'SPARE-2'):
            make_unit(code, self.open_tank.production_department)
        self.build()
        table = database.find('tanks')
        with sealing.as_viewer(self.boss):
            own = table.counts()
        self.assertGreater(own['rows'], 1)
        self.client.force_login(self.boss)
        with mock.patch.object(database, 'QUICK_FROM', own['rows'] - 1), mock.patch.object(dbgrid, 'QUICK_FROM', own['rows'] - 1):
            with sealing.as_viewer(self.boss):
                self.assertEqual(table.counts(), {'rows': own['rows'] - 1, 'deleted': own['deleted'], 'estimated': False, 'more': True})
            page = self.client.get(reverse('core:database_table', args=['tanks']))
            self.assertContains(page, f"These pages hold the first {own['rows'] - 1} row")
            self.assertEqual(len(page.context['grid'].rows), own['rows'] - 1)
            self.assertContains(self.client.get(reverse('core:control_area', args=['facility'])), f"&gt; {own['rows'] - 1}")
        with mock.patch.object(database, 'QUICK_FROM', own['rows']), mock.patch.object(dbgrid, 'QUICK_FROM', own['rows']):
            self.assertNotContains(self.client.get(reverse('core:database_table', args=['tanks'])), 'These pages hold')
