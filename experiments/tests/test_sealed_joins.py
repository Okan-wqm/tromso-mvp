"""Counting and asking through a relation into a sealed model (feed-plan REVIEW-4, §4). A join (`Count('weighings')`,
`filter(assignments__...)`) passes no manager, so it reads the rows hidden from the person: a weighing in a sealed tank
counted on the weight sources' list, a pump that serves only a sealed loop missing from "serves no system", a trial's
diet offered on the assignments' filter and counted "in force today". Through the sealed manager (core.sealing.
visible_count, visible_exists) it reads what the person may see. And the mirror: a rule that guards a sealed trial's
data (a protocol's table is fixed while it is assigned) reads as the system, or an outsider could rewrite it.

The reading of "compared with the system's answer" here: each count or existence through a relation into a sealed model,
read by a person from whom X is hidden, equals what that person's own sealed manager gives; and for the relations of the
pages fixed here the system's answer differs in this world, so the comparison proves something."""
from collections import Counter
from datetime import timedelta

from django.apps import apps
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from core import sealing
from core.testing import NoMidnightInside
from experiments import services as experiment_services
from farm.feeding import protocols
from farm.models import (
    Equipment, EquipmentSystem, FeedingProtocol, ProtocolAssignment, StockMovement, StockOperation, Tank,
)
from farm.resources.equipment import EquipmentResource
from farm.resources.feeding_protocol import FeedingProtocolResource, ProtocolAssignmentResource
from farm.resources.weight_source import WeightSourceResource

from . import world
from ..models import Experiment

# The relations whose join the pages fixed here followed: the world must hold a hidden row of each.
FIXED = {('farm.WeightSource', 'weighings'), ('farm.Equipment', 'system_links'), ('farm.FeedingProtocol', 'assignments'),
         ('farm.StockOperation', 'movements')}


def relations_into_sealed_models():
    """[(parent model, relation)] of every reverse foreign key or one-to-one into a model whose seal filters its rows."""
    found = []
    for model in apps.get_models():
        for relation in model._meta.get_fields():
            if (relation.is_relation and (relation.one_to_many or relation.one_to_one) and relation.auto_created
                    and not relation.concrete and relation.related_model):
                seal = sealing.seal_of(relation.related_model)
                if seal is not None and seal.filters:
                    found.append((model, relation))
    return found


class SealedJoinsTests(NoMidnightInside, TestCase):
    # Its set-up reads today (the trial's days) and its tests let the code read it again (a tank released yesterday):
    # a midnight between the two made "yesterday" the day before (run 47690551217).
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        world.build_sealed_extras(cls)
        cls.cook = world.person('cook', 'farm.view_feedingprotocol', 'farm.change_feedingprotocol')

    def request(self, user, **query):
        made = RequestFactory().get('/', query)
        made.user, made.session = user, {}
        return made

    # ---- the class, over every relation ------------------------------------------------------------------------
    def test_every_relation_into_a_sealed_model_counts_and_asks_only_what_the_reader_may_see(self):
        relations = relations_into_sealed_models()
        self.assertGreater(len(relations), 30)
        wrong, differs = [], set()
        for parent, relation in relations:
            child, link = relation.related_model, relation.field.name
            label = (parent._meta.label, relation.name)
            # the student is in no team of X, holds no grant nor Oversee: X is hidden from them
            with sealing.as_viewer(self.student):
                rows = (sealing.unsealed(parent).annotate(guard_count=sealing.visible_count(child, link),
                                                          guard_exists=sealing.visible_exists(child, link))
                        .values_list('pk', 'guard_count', 'guard_exists'))
                read = {pk: (count, exists) for pk, count, exists in rows}
                seen = Counter(child._default_manager.values_list(link, flat=True))
            with sealing.system('the guard: the rows every reader may not see'):
                every = Counter(child._default_manager.values_list(link, flat=True))
            expected = {pk: (seen.get(pk, 0), bool(seen.get(pk, 0))) for pk in read}
            if read != expected:
                wrong.append(f'{label}: {sorted((pk, read[pk], expected[pk]) for pk in read if read[pk] != expected[pk])[:3]}')
            if every != seen:
                differs.add(label)
        self.assertEqual(wrong, [])
        self.assertEqual(FIXED - differs, set(), 'the world holds no hidden row of these: the comparison proves nothing')

    # ---- the pages -----------------------------------------------------------------------------------------------
    def test_a_weighing_in_a_sealed_tank_is_not_counted_on_the_weight_sources_list(self):
        with sealing.as_viewer(self.staff):
            used = {source.pk: source.used for source in WeightSourceResource.list_queryset(self.request(self.staff))}
            seen = StockMovement.objects.filter(weight_source=self.manual, operation__is_deleted=False).count()
        with sealing.system('the guard: every weighing'):
            every = StockMovement.objects.filter(weight_source=self.manual, operation__is_deleted=False).count()
        self.assertEqual((used[self.manual.pk], every), (seen, seen + 1))

    def test_a_pump_that_serves_only_a_sealed_loop_reads_as_serving_no_system(self):
        # Its row shows no system (its link is sealed): it is under "No system", and counted in the notice.
        with sealing.as_viewer(self.staff):
            request = self.request(self.staff, system='none')
            records, context = EquipmentResource.filter_list(request, Equipment.objects.all())
            without = [equipment for equipment in Equipment.objects.all()
                       if not EquipmentSystem.objects.filter(equipment=equipment, system__is_deleted=False).exists()]
        self.assertIn(self.sealed_pump, without)
        self.assertEqual(context['unlinked'], len(without))
        self.assertIn(self.sealed_pump.pk, [record.pk for record in records])

    def test_a_trials_diet_is_neither_offered_nor_counted_in_force_to_an_outsider(self):
        self.client.force_login(self.staff)
        page = world.page_text(self.client.get(reverse(ProtocolAssignmentResource.url_name('list'))))
        self.assertNotIn(world.CANARY, page)
        with sealing.as_viewer(self.staff):
            objects, _context = FeedingProtocolResource.filter_list(self.request(self.staff),
                                                                    FeedingProtocol.objects.all())
            in_force = {protocol.pk: protocol.in_force for protocol in objects}
        self.assertEqual(in_force[self.sealed_diet.pk], 0)

    def test_an_outsider_may_not_rewrite_a_trials_diet(self):
        # The mirror (feed-plan REVIEW-4): the rule that fixes an assigned protocol's table, its fixed fields and its
        # status reads the assignments as the system, so a person who cannot see the trial's cannot rewrite its rations.
        # The refusals say neither where nor how many.
        diet = FeedingProtocol.objects.get(pk=self.sealed_diet.pk)
        with sealing.as_viewer(self.cook):
            self.assertFalse(ProtocolAssignment.objects.filter(protocol=diet).exists())     # they see none
            self.assertTrue(diet.is_assigned())
            with self.assertRaisesMessage(ValidationError, 'The protocol is assigned, so its table is fixed'):
                protocols.save_table(self.cook, diet, [], [], diet.version, str)
            diet.status = 'draft'
            with self.assertRaisesMessage(ValidationError, 'It is assigned: it cannot go back to draft.'):
                diet.full_clean()
            diet.status = 'retired'
            with self.assertRaisesMessage(ValidationError, 'It is assigned for today or later'):
                diet.full_clean()
        self.assertEqual(FeedingProtocol.objects.get(pk=diet.pk).bands.count(), 1)

    def test_a_tanks_history_after_its_cell_lists_no_operation_only_its_sealed_line_put_there(self):
        # X's third tank leaves the trial yesterday: it is visible again, but the line of the open batch moved into it
        # inside the cell stays sealed. The mixed transfer is shown with the open tank's line; in this tank's history
        # it is not listed at all (REVIEW-4, §4 (d)).
        experiment = Experiment.objects.get(pk=self.experiment.pk)
        placement = self.placements[2]
        experiment_services.release_unit(self.boss, placement, self.today - timedelta(days=1), 'The trial no longer '
                                         'needs it', experiment.version)
        tank = self.sealed_tanks[2]
        self.client.force_login(self.staff)
        with sealing.as_viewer(self.staff):
            self.assertTrue(Tank.objects.filter(pk=tank.pk).exists())
            self.assertTrue(StockOperation.objects.filter(pk=self.mixed_transfer.pk).exists())
        response = self.client.get(reverse('farm:production_units'), {'unit': str(tank.pk)})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.mixed_transfer.pk, [entry['operation'].pk for entry in response.context['history']])
