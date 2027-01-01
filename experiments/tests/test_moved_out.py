"""An entry of the log carries the works of every sealed record it names, before the change and after it (SEC-1), whoever
writes it and however. A record taken out of a sealed place ("Location: XQZ-1 -> T-01") was stamped with what it lay in after
the change (core.audit.before_a_save), and a device or a piece of equipment, which no seal hides, not at all ("Placed at:
XQZ-1"; core.audit.source_language): everyone who reads the log read the trial's tank."""
import html
from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, sealing
from core.crud import Resource
from core.models import AuditLog
from core.testing import rewriting
from farm.models import Equipment, EquipmentType, HandlingPlanItem, System
from farm.tests.helpers import point_of
from farm.tests.test_equipment import equipment_data
from monitoring.models import MonitorBoard
from monitoring.resources import BoardUnits, MonitorBoardResource
from reports.models import Report
from reports.resources import ReportResource, UnitAnswers
from sensors import bindings
from sensors.models import Binding, Channel, Device
from tasks import places
from tasks.models import Task
from tasks.tests import form_data
from tasks.tests.test_series import series_data

from .. import preflight
from . import world
from .test_tasks_out_of_sight import SealedPlaceTestCase

LOOKS = ('classic', 'next')
CANARY = 'XQZ'


class MovedOutTests(SealedPlaceTestCase):
    """`researcher` reads the log and is in no team; `lead` is the sealed trial's; `editor` may change the farm's records and
    is in no team either."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.editor = world.person('editor', *world.area_perms(('view', 'change')), 'core.view_auditlog')

    def stored(self, record):
        """The newest entry of a change to `record`, as it lies in the table."""
        with sealing.system('the test reads what was stored'):
            return AuditLog.objects.filter(entity_id=str(record.pk), action='update').first()

    def read_by(self, user, record):
        """What `user` is told of the changes to `record`."""
        with world.as_person(user):
            return [str(entry.changes) for entry in audit.readable(user).filter(entity_id=str(record.pk), action='update')]

    def log_of(self, record):
        """The log's page asked for the record."""
        return f'/activity/?record={audit.entity_type_of(type(record))}:{record.pk}'

    def assertNamedToNobodyOutside(self, user, addresses):
        """`user` opens each page, in both looks, and reads no name of the trial's."""
        self.client.force_login(user)
        for look in LOOKS:
            for address in addresses:
                answer = self.client.get(address, {'ui': look}, follow=True)
                with self.subTest(look=look, address=address):
                    self.assertEqual(answer.status_code, 200)
                    text = html.unescape(world.page_text(answer))
                    self.assertNotIn(CANARY, text, text[max(text.find(CANARY) - 300, 0):text.find(CANARY) + 80])

    def assertKeptWithTheTrial(self, record):
        entry = self.stored(record)
        self.assertIn(CANARY, str(entry.changes))                  # the entry names what was sealed
        self.assertEqual(entry.works, [str(self.experiment.pk)])
        self.assertNotIn(str(entry.changes), self.read_by(self.researcher, record))
        with world.as_person(self.lead):
            self.assertIn(CANARY, str(AuditLog.objects.get(pk=entry.pk).changes))

    def test_a_task_moved_out_and_its_next_change_is_everybodys(self):
        self.save(self.lead, reverse('tasks:task_edit', args=[self.task.pk]), form_data(
            site=places.site_key(self.open_tank), location=places.token(self.open_tank), title='Weigh fish',
            due_date=self.today.isoformat(), assignees=[self.lead.pk], version=str(self.task.version)))
        self.assertKeptWithTheTrial(self.task)
        self.assertNamedToNobodyOutside(self.researcher, ['/activity/', self.log_of(self.task)])
        with sealing.system('the test reads what was stored'):
            task = Task.objects.get(pk=self.task.pk)
        self.save(self.lead, reverse('tasks:task_edit', args=[task.pk]), form_data(
            site=places.site_key(self.open_tank), location=places.token(self.open_tank), title='Weigh the fish of T-01',
            due_date=self.today.isoformat(), assignees=[self.lead.pk], version=str(task.version)))
        self.assertEqual(self.stored(task).works, [])              # said of an open place alone
        self.assertEqual(len(self.read_by(self.researcher, task)), 1)

    def test_a_task_whose_day_leaves_the_trial(self):
        """The place stays, the day goes to after the trial's last: the record comes into sight, its entry does not."""
        after = self.today + timedelta(days=400)
        self.save(self.lead, reverse('tasks:task_edit', args=[self.task.pk]), form_data(
            site=places.site_key(self.sealed_tanks[0]), location=places.token(self.sealed_tanks[0]), title='Weigh fish',
            due_date=after.isoformat(), assignees=[self.lead.pk], version=str(self.task.version)))
        self.assertKeptWithTheTrial(self.task)

    def test_a_recurring_task_moved_out(self):
        _page, series = self.add_series(self.lead, self.sealed_tank, [self.lead], title='Night round')
        self.save(self.lead, reverse('tasks:taskseries_edit', args=[series.pk]), series_data(
            self.open_tank, title='Night round', starts_on=self.today.isoformat(), assignees=[self.lead.pk],
            version=str(series.version)))
        self.assertKeptWithTheTrial(series)
        self.assertNamedToNobodyOutside(self.researcher, [
            self.log_of(series), reverse('tasks:taskseries_detail', args=[series.pk])])

    def test_a_health_event_whose_units_become_others(self):
        """Its units lie in a table of their own, written after the event."""
        self.client.force_login(self.boss)
        address = reverse('farm:healthevent_edit', args=[self.event.pk])
        page = self.client.get(address)
        answer = self.client.post(address, world.sent(page.context['form'], units=[str(self.open_tank.pk)]))
        self.assertEqual(answer.status_code, 302, answer.context and answer.context['form'].errors)
        self.assertKeptWithTheTrial(self.event)
        self.assertNamedToNobodyOutside(self.researcher, [self.log_of(self.event)])

    def test_a_planned_handling_put_on_another_unit(self):
        with sealing.system('the test'):
            item = HandlingPlanItem.objects.create(kind='transport', date=self.today, unit=self.sealed_tanks[0],
                                                   batch=self.sealed_batch, created_by=self.boss)
            with transaction.atomic(), audit.source_language():
                before = audit.snapshot(item, ['unit', 'batch'])
                item.unit, item.batch = self.open_tank, self.open_batch
                item.save()
                audit.record_update(self.boss, item, before, audit.snapshot(item, ['unit', 'batch']))
        self.assertKeptWithTheTrial(item)

    def test_a_writer_that_takes_no_snapshot_and_one_that_updates_the_row_alone(self):
        """No caller has to think of it: an entry written by hand after a plain save, and a link cleared by a delete."""
        with sealing.system('the test'):
            task = Task.objects.get(pk=self.task.pk)
            with transaction.atomic():
                task.set_place(self.open_tank)
                task.save()
                audit.record(self.boss, AuditLog.Action.UPDATE, task, {'Location': ['XQZ-1', 'T-01']})
            other = Task(title='Grade the fish', due_date=self.today, batch=self.sealed_batch)
            other.set_place(self.open_tank)
            other.save()
            with transaction.atomic():
                other.detach('batch', self.boss)
                audit.record(self.boss, AuditLog.Action.UPDATE, other, {'Batch': ['XQZ batch', None]})
        self.assertKeptWithTheTrial(task)
        self.assertKeptWithTheTrial(other)

    def test_a_channel_whose_place_was_corrected(self):
        """A channel is sealed with its bindings: one moved or removed changes what the channel lies in."""
        with sealing.system('the test'), transaction.atomic():
            binding = Binding.objects.get(pk=self.binding.pk)
            binding.point = point_of(self.open_tank)
            with rewriting(Binding):
                binding.save()
            audit.record(self.boss, AuditLog.Action.UPDATE, self.sealed_channel, {'Bound to': ['XQZ-1', 'T-01']})
        self.assertKeptWithTheTrial(self.sealed_channel)

    def test_one_transactions_places_are_not_the_nexts(self):
        with sealing.system('the test'):
            task = Task.objects.get(pk=self.task.pk)
            with transaction.atomic():
                task.set_place(self.open_tank)
                task.save()
            with transaction.atomic():
                audit.record(self.boss, AuditLog.Action.UPDATE, task, {'Title': ['a', 'b']})
        self.assertEqual(self.stored(task).works, [])

    # ---- records no seal hides: what their entries name -------------------------------------------------------------
    def place_the_device(self, target, minutes):
        with world.as_person(self.boss):
            bindings.move_device(self.boss, self.device, timezone.now() - timedelta(minutes=minutes), target)

    def test_a_device_placed_in_a_sealed_tank_moved_in_it_and_taken_out(self):
        pages = [reverse('sensors:device_list'), reverse('sensors:device_detail', args=[self.device.pk]),
                 reverse('sensors:device_edit', args=[self.device.pk]), self.log_of(self.device)]
        self.place_the_device(self.sealed_point, 30)
        self.assertKeptWithTheTrial(self.device)
        self.assertNamedToNobodyOutside(self.editor, pages)
        self.place_the_device(point_of(self.sealed_tanks[1]), 20)
        self.assertKeptWithTheTrial(self.device)
        self.place_the_device(point_of(self.open_tank), 10)
        self.assertKeptWithTheTrial(self.device)
        # the channel is the open tank's from now on and read by who reads that tank, its name with it: the trial's tanks are
        # what stays unnamed (the channel's own name holds the canary)
        with sealing.as_viewer(self.editor):
            self.assertTrue(Channel.objects.filter(pk=self.sealed_channel.pk).exists())
            self.assertEqual(list(self.sealed_channel.bindings.values_list('point', flat=True)), [point_of(self.open_tank).pk])
        with sealing.system('the test'):
            Channel.objects.filter(pk=self.sealed_channel.pk).update(name='Oxygen')
        self.assertNamedToNobodyOutside(self.editor, pages)

    def test_a_device_moved_between_open_places_is_everybodys(self):
        with sealing.system('the test'):
            Channel.objects.filter(pk=self.sealed_channel.pk).delete()
        self.place_the_device(point_of(self.open_tank), 10)
        self.assertEqual(self.stored(self.device).works, [])
        self.assertEqual(len(self.read_by(self.researcher, self.device)), 1)

    def link(self, *systems):
        """The boss saves the pump with these systems on its page."""
        with sealing.system('the test reads what was stored'):
            pump = Equipment.objects.get(pk=self.pump.pk)
        self.client.force_login(self.boss)
        answer = self.client.post(reverse('farm:equipment_edit', args=[pump.pk]), equipment_data(
            pump.equipment_type, self.hall, [(system, number == 0, '', 3) for number, system in enumerate(systems)],
            {'flowRate': '10'}, version=str(pump.version), code='P-7', name='Pump 7'))
        self.assertEqual(answer.status_code, 302, answer.context and answer.context['form'].errors)
        return pump

    def test_a_pump_linked_to_a_sealed_system_and_taken_off_it(self):
        kind = EquipmentType.objects.filter(code='pump').first() or EquipmentType.objects.first()
        self.pump = Equipment.objects.create(production_department=self.hall, equipment_type=kind, code='P-7', name='Pump 7')
        pages = [reverse('farm:equipment_list'), reverse('farm:equipment_detail', args=[self.pump.pk]),
                 reverse('farm:equipment_edit', args=[self.pump.pk]), self.log_of(self.pump)]
        self.link(self.open_system)
        self.assertEqual(self.stored(self.pump).works, [])
        for systems in ([self.sealed_system, self.open_system], [self.open_system]):
            self.link(*systems)
            self.assertKeptWithTheTrial(self.pump)
            self.assertNamedToNobodyOutside(self.editor, pages)

    def test_an_open_system_under_a_sealed_one(self):
        """The system itself is everybody's; the entry that names its parent is the trial's."""
        with sealing.system('the test'), transaction.atomic():
            system = System.objects.get(pk=self.open_system.pk)
            with audit.source_language():
                before = audit.snapshot(system, ['parent'])
                system.parent = self.sealed_system
                audit.record_update(self.boss, system, before, audit.snapshot(system, ['parent']))
        self.assertKeptWithTheTrial(system)

    def test_who_oversees_reads_an_entry_about_plant(self):
        """A holder of Oversee is shown the farm's facts on a trial's cells, so where a device stands too."""
        overseer = world.person('overseer', *world.area_perms(), 'core.view_auditlog', 'experiments.oversee_experiment')
        self.place_the_device(self.sealed_point, 30)
        self.assertEqual(len(self.read_by(overseer, self.device)), 1)

    def test_only_the_words_an_entry_holds_count(self):
        """Two entries of one transaction: the one that names the trial's system is the trial's, the other everybody's."""
        with sealing.system('the test'), transaction.atomic(), audit.source_language():
            named = audit.record(self.boss, AuditLog.Action.UPDATE, self.open_tank, {'System': [None, str(self.sealed_system)]})
            other = audit.record(self.boss, AuditLog.Action.UPDATE, self.open_tank, {'Name': ['XQZ', 'XQZ loops']})
        self.assertEqual((named.works, other.works), ([str(self.experiment.pk)], []))

    def test_a_wall_with_a_card_of_a_sealed_tank(self):
        """A list's rows are said by a unit's code alone (core.crud.RowList): the entry is on the board, which is everybody's."""
        with world.as_person(self.boss):
            board = MonitorBoard.objects.create(name='Hall A', created_by=self.boss)
            for unit in (self.sealed_tanks[0], self.open_tank):
                BoardUnits.save(self.boss, board, [{'unit': unit, 'template': None}], MonitorBoardResource.entity_type())
                self.assertKeptWithTheTrial(board)                 # put on it, and taken off it
            BoardUnits.save(self.boss, board, [], MonitorBoardResource.entity_type())
        self.assertEqual(self.stored(board).works, [])
        self.assertNamedToNobodyOutside(self.editor, [
            reverse(f'monitoring:monitorboard_{page}', args=[board.pk]) for page in ('detail', 'edit')])

    def test_a_report_about_a_sealed_health_event(self):
        """Who may read reports reads the report itself (owner amendment C1); its entry in the log is the trial's."""
        with sealing.system('the test'), transaction.atomic():
            report = Report.objects.create(kind='disease', site=self.site, health_event=self.event, occurred_on=self.event.date,
                                           created_by=self.boss)
            named = audit.record_create(self.boss, report, ReportResource.recorded(report))
            row = report.unit_answers.model(report=report, unit=self.sealed_tanks[0], reduced_capacity=True)
            with audit.source_language():
                listed = audit.record(self.boss, AuditLog.Action.UPDATE, report,
                                      {'Units': [None, audit.names(row, UnitAnswers.describe(row))]})
        for entry, words in ((named, str(self.event)), (listed, CANARY)):
            self.assertIn(words, str(entry.changes))
            self.assertEqual(entry.works, [str(self.experiment.pk)])

    def test_the_tabs_of_plant_that_name_a_sealed_record_are_the_ones_tested_here(self):
        """A record no seal hides whose form or list lets a person choose a sealed one: its entries name it. A new one is named
        here with a test that its entry stays with the trial."""
        def chooses(form):
            for field in form.base_fields.values():
                seal = sealing.seal_of(field.queryset.model) if getattr(field, 'queryset', None) is not None else None
                if seal is not None and seal.filters:
                    return True
            return False

        found = set()
        for resource in Resource.registry:
            seal = sealing.seal_of(resource.model)
            forms = [resource.form_class, *(rows.formset.form for rows in resource.row_lists)]
            if (seal is None or not seal.filters) and any(chooses(form) for form in forms if form is not None):
                found.add(resource.model._meta.label)
        self.assertEqual(sorted(found), ['farm.Equipment', 'monitoring.MonitorBoard', 'reports.Report'])

    def test_the_entries_of_before_are_counted_and_left_as_they_are(self):
        """The log is append-only: the owner is told how many entries name a trial's place to everyone (the preflight report)."""
        self.assertNotIn('The activity log', '\n'.join(preflight.report()))
        entry = AuditLog(user_name='root', action='update', entity_type=audit.entity_type_of(Device), entity_id=str(self.device.pk),
                         entity_label='Probe 1', changes={'Placed at (T)': [None, 'XQZ-1 › Middle (Primary)']})
        AuditLog._base_manager.bulk_create([entry])                     # as it was written then: without its works
        self.place_the_device(self.sealed_point, 30)                     # and one of now, which is not counted
        said = '\n'.join(preflight.report())
        self.assertIn(f'everyone who opens the log: 1 ({audit.entity_type_of(Device)} 1)', said)
