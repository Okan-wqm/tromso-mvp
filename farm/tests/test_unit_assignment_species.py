"""6-G2 (behaviour catalogue, chapter 6): an assignment row of a unit alone is compared with the species of the fish in
the unit, as a row with a batch is compared with the batch's species. A salmon protocol given to a trout tank was saved
silently and its trout read "no protocol" from then on. Every day the row covers up to today on which the unit held fish
(today's fish for a row that starts later), fish of the table's species must be among them: cleaner fish beside the
production fish take a table of their own species (a lumpfish table on a salmon cage, D-1), and an empty unit takes any
species' row (a planned stocking). A row is checked when it is made or its table changes, never when a started row is
ended. One rule in the model's clean, so the dialog, the edit form and an experiment's start all ask it, for a protocol
and for a temperature profile alike.

The farm: the feeding tests' 10,000 salmon (Atlantic salmon, SAL) in T-01 since 20 days ago; T-02 empty."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from ..models import ProtocolAssignment, TemperatureProfile, TemperatureProfileAssignment
from ..stock import services
from .helpers import make_facility, role
from .test_cleaner_fish import CleanerFishTestCase
from .test_protocols import PROTOCOL_KEEPER, ProtocolTestCase


def holds(unit, species, day, table='protocol', of='Rainbow trout (RBT)'):
    return f'{unit} holds {species} on {services.shown_date(day)}; the {table} is for {of}.'


class UnitRowSpeciesTests(ProtocolTestCase):
    def setUp(self):
        super().setUp()
        self.salmon_plan = self.make_protocol()
        self.trout_plan = self.make_protocol(name='Trout plan', species=self.trout)

    def post(self, protocol, units, first=None):
        return self.client.post(reverse('farm:protocolassignment_create'), {
            'protocol': str(protocol.pk), 'units': [str(unit.pk) for unit in units], 'batch': '',
            'valid_from': (first or self.today).isoformat(), 'valid_until': '', 'notes': ''}, headers={'X-Modal': '1'})

    def trout_after_salmon(self):
        """T-01's salmon are harvested three days ago; trout are stocked into it yesterday."""
        services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.day(3), count=10000,
                                measured_weight_kg=Decimal(500), facility=make_facility())
        return self.stock(self.t1, count=100, weight='50', days_ago=1, species=self.trout)

    def test_the_dialog_refuses_a_table_of_another_species_for_a_unit_holding_fish(self):
        response = self.post(self.trout_plan, [self.t1])
        self.assertEqual(response.status_code, 200)
        refused = [holds('T-01', 'Atlantic salmon (SAL)', self.today)]
        self.assertEqual(response.context['form'].errors['units'], refused)
        self.assertFalse(ProtocolAssignment.objects.exists())
        # with an empty unit beside it, nothing is written either: the dialog is refused whole
        self.assertEqual(self.post(self.trout_plan, [self.t1, self.t2]).context['form'].errors['units'], refused)
        self.assertFalse(ProtocolAssignment.objects.exists())

    def test_the_tables_own_species_and_an_empty_unit_are_taken(self):
        self.assertEqual(self.post(self.salmon_plan, [self.t1]).status_code, 204)
        self.assertEqual(self.post(self.trout_plan, [self.t2]).status_code, 204)        # a planned stocking
        self.assertEqual(sorted(ProtocolAssignment.objects.values_list('unit__code', 'protocol__name')),
                         [('T-01', 'Salmon grow-out'), ('T-02', 'Trout plan')])

    def test_every_day_of_the_row_up_to_today_counts(self):
        self.trout_after_salmon()
        self.assertEqual(self.post(self.trout_plan, [self.t1], first=self.day(1)).status_code, 204)
        ProtocolAssignment.objects.all().delete()
        # from five days ago the row also covers the salmon's days: its first day is named
        self.assertEqual(self.post(self.trout_plan, [self.t1], first=self.day(5)).context['form'].errors['units'],
                         [holds('T-01', 'Atlantic salmon (SAL)', self.day(5))])
        # a salmon row from five days ago covers the trout's days too
        self.assertEqual(self.post(self.salmon_plan, [self.t1], first=self.day(5)).context['form'].errors['units'],
                         [holds('T-01', 'Rainbow trout (RBT)', self.day(1), of='Atlantic salmon (SAL)')])

    def test_a_row_that_starts_later_is_compared_with_the_fish_there_today(self):
        response = self.post(self.trout_plan, [self.t1], first=self.today + timedelta(days=3))
        self.assertEqual(response.context['form'].errors['units'], [holds('T-01', 'Atlantic salmon (SAL)', self.today)])

    def test_the_model_refuses_it_whoever_writes_the_row(self):
        row = ProtocolAssignment(protocol=self.trout_plan, unit=self.t1, valid_from=self.today)
        with self.assertRaises(ValidationError) as caught:
            row.full_clean()
        self.assertEqual(caught.exception.message_dict['unit'], [holds('T-01', 'Atlantic salmon (SAL)', self.today)])

    def test_a_started_row_that_outlived_its_fish_can_still_be_ended(self):
        row = self.assign(self.salmon_plan, unit=self.t1, days_ago=10)
        self.trout_after_salmon()
        row.refresh_from_db()
        row.valid_until = self.day(1)
        row.full_clean()                         # its table does not change: nothing asked of the fish
        row.protocol = self.trout_plan           # a changed table is asked again
        with self.assertRaises(ValidationError) as caught:
            row.full_clean()
        self.assertIn('unit', caught.exception.message_dict)

    def test_a_row_moved_to_start_earlier_is_asked_the_fish_of_the_days_it_gains(self):
        """REVIEW-1 L10: a row that has not started may have its first day moved, and an earlier first day can cover days
        with fish of another species: those days are asked as a new row's are. A row moved later, or ended sooner, gains
        no day and is asked nothing."""
        self.trout_after_salmon()
        row = ProtocolAssignment.objects.create(protocol=self.trout_plan, unit=self.t1,
                                                valid_from=self.today + timedelta(days=2))
        row.valid_from = self.day(1)                                  # the trout's day: taken
        row.full_clean()
        row.valid_from = self.day(5)                                  # the salmon's days too
        with self.assertRaises(ValidationError) as caught:
            row.full_clean()
        self.assertEqual(caught.exception.message_dict['unit'], [holds('T-01', 'Atlantic salmon (SAL)', self.day(5))])
        row.valid_from = self.today + timedelta(days=4)               # later: nothing gained
        row.full_clean()

    def test_a_row_that_has_not_started_is_asked_todays_fish_when_its_first_day_moves(self):
        """A row that starts later is compared with the fish there today: made while T-01 held salmon, its first day
        moved once trout had come is asked again, though it covers the same day, today's, as it did."""
        row = ProtocolAssignment.objects.create(protocol=self.salmon_plan, unit=self.t1,
                                                valid_from=self.today + timedelta(days=3))
        self.trout_after_salmon()
        row.valid_from = self.today + timedelta(days=1)
        with self.assertRaises(ValidationError) as caught:
            row.full_clean()
        self.assertEqual(caught.exception.message_dict['unit'],
                         [holds('T-01', 'Rainbow trout (RBT)', self.today, of='Atlantic salmon (SAL)')])


class TemperatureProfileRowTests(ProtocolTestCase):
    def test_a_profile_row_is_compared_the_same_way(self):
        profile = TemperatureProfile.objects.create(name='Trout hall', species=self.trout, status='active')
        row = TemperatureProfileAssignment(profile=profile, unit=self.t1, valid_from=self.today)
        with self.assertRaises(ValidationError) as caught:
            row.full_clean()
        self.assertEqual(caught.exception.message_dict['unit'],
                         [holds('T-01', 'Atlantic salmon (SAL)', self.today, table='profile')])


class CleanerFishRowTests(CleanerFishTestCase):
    def test_a_cleaner_fish_table_on_a_cage_with_cleaner_fish_is_theirs(self):
        self.user.groups.add(role('Protocol keeper', *PROTOCOL_KEEPER))
        lumpfish = ProtocolTestCase.make_protocol(self, name='Lumpfish plan', species=self.lump)
        ProtocolAssignment(protocol=lumpfish, unit=self.cage, valid_from=self.today).full_clean()
        trout = ProtocolTestCase.make_protocol(self, name='Trout plan', species=self.trout)
        with self.assertRaises(ValidationError) as caught:
            ProtocolAssignment(protocol=trout, unit=self.cage, valid_from=self.today).full_clean()
        self.assertEqual(caught.exception.message_dict['unit'],
                         [holds('C-01', 'Atlantic salmon (SAL) and Lumpfish (LUM)', self.today)])
