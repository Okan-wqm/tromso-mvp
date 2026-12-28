"""The Places tab of a draft one of whose tanks another confidential work holds today (EXP-8): the form cannot offer that
tank, and saving what the form showed took it out of the draft with "Places saved" and no word."""
from datetime import timedelta

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from core import sealing
from farm.models import Tank

from .. import read, services
from ..models import Experiment, ExperimentGroup, Member, Replicate, ReplicateSystem, ReplicateUnit
from . import world


class DraftOnAHiddenTankTests(TestCase):
    """My draft holds XQZ-1 from day +100 and T-01; the sealed trial X, which I am outside, has XQZ-1 today."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        cls.me = world.person('me', *world.EXPERIMENT_RIGHTS, 'farm.view_tank', 'farm.view_system')
        cls.first = cls.today + timedelta(days=100)
        cls.last = cls.first + timedelta(days=20)
        cls.mine = Experiment.objects.create(
            code='E-2000-001', name='Mine', site=cls.site, species=cls.salmon, duration_days=20, starts_on=cls.first,
            hypothesis='h', primary_endpoint='bfcr', allocation_method='manual', allocation_note='Two free tanks')
        Member.objects.create(experiment=cls.mine, user=cls.me, role='lead')
        group = ExperimentGroup.objects.create(experiment=cls.mine, name='A')
        cls.slots = [Replicate.objects.create(group=group, number=number) for number in (1, 2)]
        for slot, tank in zip(cls.slots, (cls.sealed_tanks[0], cls.open_tank)):
            ReplicateUnit.objects.create(replicate=slot, unit=tank, from_on=cls.first, until_on=cls.last)

    def setUp(self):
        self.client.force_login(self.me)
        self.kept = (f'XQZ-1 stays in A R1 from {self.first:%d.%m.%Y} to {self.last:%d.%m.%Y}: it is not shown to you now, so '
                     'it cannot be changed here.')

    def stored(self):
        with sealing.system('the test reads the places as stored'):
            return {(cell.unit.code, cell.first, cell.last) for cell in read.cells(self.mine)}

    def posted(self, *tanks, **fields):
        """The grid as the browser sends it: the options it was offered, `tanks` a row's choice."""
        data = {'version': str(Experiment.objects.get(pk=self.mine.pk).version), 'seed': '1', 'note': 'as shown',
                'places-TOTAL_FORMS': '2', 'places-INITIAL_FORMS': '2', 'places-MIN_NUM_FORMS': '0',
                'places-MAX_NUM_FORMS': '1000', 'action': 'save', **fields}
        for index, (slot, chosen) in enumerate(zip(self.slots, tanks)):
            data.update({f'places-{index}-replicate': str(slot.pk), f'places-{index}-tanks': [str(tank.pk) for tank in chosen],
                         f'places-{index}-system': '', f'places-{index}-first': '', f'places-{index}-last': ''})
        return self.client.post(reverse('experiments:experiment_places', args=[self.mine.pk]), data)

    def test_the_tab_lists_the_tank_as_kept_in_both_looks(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look), translation.override('en'):
                page = self.client.get(reverse('experiments:experiment_edit', args=[self.mine.pk]), {'ui': look})
                self.assertContains(page, self.kept)

    def test_saving_what_the_form_shows_keeps_it(self):
        self.assertEqual(self.posted([], [self.open_tank]).status_code, 302)
        self.assertEqual(self.stored(), {('XQZ-1', self.first, self.last), ('T-01', self.first, self.last)})

    def test_the_rest_of_the_draft_is_changed_and_it_stays(self):
        self.assertEqual(self.posted([], []).status_code, 302)
        self.assertEqual(self.stored(), {('XQZ-1', self.first, self.last)})

    def test_a_hidden_system_booked_whole_stays_with_its_tanks(self):
        with sealing.system('the test books the loop X holds today, for later'):
            booking = ReplicateSystem.objects.create(replicate=self.slots[0], system=self.sealed_system, from_on=self.first,
                                                     until_on=self.last)
            ReplicateUnit.objects.filter(replicate=self.slots[0]).update(booking=booking)
            ReplicateUnit.objects.create(replicate=self.slots[0], unit=self.sealed_tanks[1], from_on=self.first,
                                         until_on=self.last, booking=booking)
        self.assertEqual(self.posted([], [self.open_tank]).status_code, 302)
        self.assertEqual({code for code, _first, _last in self.stored()}, {'XQZ-1', 'XQZ-2', 'T-01'})
        with sealing.system('the test reads the bookings as stored'):
            self.assertEqual(ReplicateSystem.objects.filter(replicate=self.slots[0]).get().pk, booking.pk)
            self.assertEqual(ReplicateUnit.objects.filter(booking=booking).count(), 2)

    def test_a_deal_would_take_it_out_and_is_refused_by_name(self):
        with world.as_person(self.me):
            pool = [Tank.objects.get(pk=self.open_tank.pk), world.make_unit('T-02', self.hall)]
            mine = Experiment.objects.get(pk=self.mine.pk)
            with self.assertRaises(ValidationError) as caught:
                services.randomise(self.me, mine, pool, 7, mine.version)
        self.assertEqual(caught.exception.message_dict[NON_FIELD_ERRORS], [
            'A deal places every tank anew, and these are not shown to you now: XQZ-1. Place the others by hand, or deal when '
            'they are shown again.'])
        self.assertEqual(self.stored(), {('XQZ-1', self.first, self.last), ('T-01', self.first, self.last)})
