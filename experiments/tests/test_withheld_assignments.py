"""REVIEW-1 L10 (6-G2's edges) and L6: an assignment row is a write into the fish of its unit (a feeding protocol sets
their rations, a temperature profile their growth), so it takes the guard every stock and feeding write takes
(farm.stock.services.refuse_withheld, sealing-hotfix REVIEW-1 M-2): a holder of X's water sees X's tanks, never their
fish, and may not put a protocol on a trial tank, which would change the trial's rations; nor change or delete a row of
one. And the 6-G2 species check never names the fish of such a tank to them: the fish stocked into X's third tank before
X's cell began are on lines they may read, but whose tank's fish data they may not, so the check is not made for them and
the refusal says only that the tank is in confidential work. X's lead assigns as before.

The world: test_partial_shares's (X running, its third tank holding the BQZ batch of salmon stocked before the cell)."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm.feeding import assignments

from farm.models import FeedingProtocol, ProtocolAssignment
from farm.tests.helpers import may_record, make_species

from ..models import ExperimentShare
from . import world
from .test_partial_shares import PartialShareCase

REFUSED = ('A unit of this row is in confidential work whose fish data is not shared with you: you cannot assign it a '
           'feeding protocol or a temperature profile.')
ASSIGNER = ('view_feedingprotocol', 'view_protocolassignment', 'add_protocolassignment', 'change_protocolassignment',
            'delete_protocolassignment')


class WithheldAssignmentTests(PartialShareCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.assigner = world.person('assigner', *world.area_perms(exclude_apps=('reports',)))
        may_record(cls.assigner, *ASSIGNER)
        ExperimentShare.objects.create(experiment=cls.experiment, user=cls.assigner, part='water', reason='Audit',
                                       valid_until=timezone.now() + timedelta(days=5))
        may_record(cls.lead, *ASSIGNER)
        trout = make_species('RBT', 'Rainbow trout', 'Oncorhynchus mykiss', local_name='', saltwater=False)
        cls.salmon_plan = FeedingProtocol.objects.create(name='Salmon plan', species=cls.salmon,
                                                         expected_fcr=Decimal('1.1'), status='active')
        cls.trout_plan = FeedingProtocol.objects.create(name='Trout plan', species=trout, expected_fcr=Decimal('1.1'),
                                                        status='active')

    def assign(self, user, protocol, unit):
        self.client.force_login(user)
        return self.client.post(reverse('farm:protocolassignment_create'), {
            'protocol': str(protocol.pk), 'units': [str(unit.pk)], 'batch': '', 'valid_from': self.today.isoformat(),
            'valid_until': '', 'notes': ''}, headers={'X-Modal': '1'})

    def test_a_holder_of_the_water_may_not_assign_a_protocol_to_a_trial_tank(self):
        response = self.assign(self.assigner, self.salmon_plan, self.tank)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form'].non_field_errors(), [REFUSED])
        self.assertFalse(ProtocolAssignment.all_objects.filter(unit=self.tank).exists())

    def test_the_species_of_a_trial_tanks_fish_is_never_named_to_them(self):
        response = self.assign(self.assigner, self.trout_plan, self.tank)
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual((form.non_field_errors(), form.errors.get('units')), ([REFUSED], None))
        self.assertNotContains(response, 'holds Atlantic salmon')        # (the protocols' list names their species)
        self.assertFalse(ProtocolAssignment.all_objects.filter(unit=self.tank).exists())

    def test_nor_change_or_delete_a_row_of_one(self):
        """A row of the days before X's cell began, which they may read (one on the cell's days is hidden from them)."""
        began = self.today - timedelta(days=world.BEGAN)
        row = ProtocolAssignment.objects.create(protocol=self.salmon_plan, unit=self.tank,
                                                valid_from=began - timedelta(days=2), valid_until=began - timedelta(days=1))
        self.client.force_login(self.assigner)
        for name in ('farm:protocolassignment_edit', 'farm:protocolassignment_delete'):
            with self.subTest(name):
                url = reverse(name, args=[row.pk])
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.assertTrue(ProtocolAssignment.all_objects.filter(pk=row.pk, is_deleted=False).exists())

    def test_the_trials_lead_assigns_as_before(self):
        self.assertEqual(self.assign(self.lead, self.salmon_plan, self.tank).status_code, 204)
        self.assertTrue(ProtocolAssignment.all_objects.filter(unit=self.tank, protocol=self.salmon_plan).exists())
        # and is asked the species as anyone: the tank's salmon are named to the team
        response = self.assign(self.lead, self.trout_plan, self.sealed_tanks[1])
        self.assertIn('holds Atlantic salmon', ' '.join(response.context['form'].errors['units']))

    def test_the_dialog_never_offers_them_a_batch_only_a_trial_tank_holds(self):
        """The BQZ batch, stocked into X's third tank before the cell, is held there alone: its code and name never reach
        a holder of X's water, here neither (test_partial_shares); the open batch is offered."""
        self.client.force_login(self.assigner)
        page = self.client.get(reverse('farm:protocolassignment_create'), headers={'X-Modal': '1'})
        self.assertNotContains(page, 'BQZ')
        self.assertContains(page, self.open_batch.code)

    def test_nor_a_whole_batchs_row_of_a_batch_in_a_trial_tank(self):
        """A whole batch's row reaches every unit holding the batch now: the BQZ batch's would set the rations in X's
        third tank. Refused, whoever builds the row (the write itself asks)."""
        row = ProtocolAssignment(protocol=self.salmon_plan, batch=self.early, valid_from=self.today)
        with sealing.as_viewer(self.assigner), self.assertRaises(ValidationError) as caught:
            assignments.save(self.assigner, [row])
        self.assertEqual(caught.exception.messages, [REFUSED])
        self.assertFalse(ProtocolAssignment.all_objects.filter(batch=self.early).exists())
