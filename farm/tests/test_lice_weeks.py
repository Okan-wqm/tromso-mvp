"""The sea-lice page's weekly table (Operations › Sea-lice counts): which weeks and units it shows and how it writes a
figure beside its limit (HLT-5), and a site that is not at sea (10-G5): in no average, said, and never refused."""
import uuid
from datetime import date
from decimal import Decimal

from django.urls import reverse

from core.island_props import props_of
from ..health import read as health_read, services
from ..models import LiceCount, Site
from ..models.health import TreatmentReason
from ..templatetags.health import lice as written
from .test_health import HealthTestCase
from .test_stock import make_species, make_unit


class LiceWeeksTestCase(HealthTestCase):
    def setUp(self):
        super().setUp()
        Site.objects.filter(pk__in=[self.bergen.pk, self.tromso.pk]).update(
            type=Site.Type.SEA_CAGE, lice_area='south', latitude=Decimal('60.1'), longitude=Decimal('5.2'))
        self.north_cage = make_unit('M-01', self.sea)
        self.t3 = make_unit('T-03', self.hall)

    def counted(self, unit, days_ago, females=2, fish=20):
        return LiceCount.objects.create(unit=unit, date=self.day(days_ago), fish_counted=fish, adult_females=females,
                                        mobile=0, attached=0, created_by=self.user)

    def page(self, **params):
        return self.client.get(reverse('farm:lice_counts'), params)

    def weeks(self, **params):
        return self.page(**params).context['weeks']


class LiceWeeksTests(LiceWeeksTestCase):
    def test_each_site_keeps_its_twelve_latest_weeks_of_counts(self):
        for week in range(14):
            self.counted(self.t1, 7 * week + 1)
        for week in (20, 21):
            self.counted(self.north_cage, 7 * week + 1)
        weeks = self.weeks()
        self.assertEqual([sum(week.site == site for week in weeks) for site in (self.bergen, self.tromso)], [12, 2])
        newest = self.day(1).isocalendar()[:2]
        self.assertEqual((weeks[0].year, weeks[0].week), newest)

    def test_the_latest_week_is_the_iso_week_over_a_new_year(self):
        # Monday 29.12.2025 and Friday 02.01.2026 are both of week 1 of 2026; Sunday 28.12.2025 is of week 52 of 2025
        for unit, on in ((self.t1, date(2025, 12, 28)), (self.t1, date(2025, 12, 29)), (self.t2, date(2026, 1, 2))):
            LiceCount.objects.create(unit=unit, date=on, fish_counted=20, adult_females=2, mobile=0, attached=0,
                                     created_by=self.user)
        [week] = health_read.lice_weeks(LiceCount.objects.all(), last=1)
        self.assertEqual((week.year, week.week, len(week.counts)), (2026, 1, 2))

    def test_the_units_are_those_with_fish_that_week_not_those_with_fish_today(self):
        gone = self.stock(unit=self.t2, count=100, days_ago=25)
        self.stock(unit=self.t3, count=100, days_ago=25)
        for unit in (self.t2, self.t3):
            self.counted(unit, 22)
        self.mortality(gone, 100, days_ago=3, unit=self.t2)
        [week] = self.weeks()
        self.assertEqual((len(week.counts), week.stocked), (2, 2))     # T-01 was stocked 10 days ago: not that week, whatever day today is
        self.assertContains(self.page(ui='classic'), '2 of 2 units with fish that week')
        cell = props_of(self.page(ui='next').content.decode(), 'list-page')['sections'][0]['rows'][0]['cells']['units']
        self.assertIn('2 of 2 units with fish that week', str(cell))

    def test_a_cage_not_counted_is_seen(self):
        self.stock(unit=self.t2, count=100, days_ago=25)
        self.stock(unit=self.t3, count=100, days_ago=25)
        self.counted(self.t2, 22)
        [week] = self.weeks()
        self.assertEqual((len(week.counts), week.stocked), (1, 2))

    def test_cleaner_fish_alone_are_no_unit_to_count(self):
        self.stock(unit=self.t2, count=100, days_ago=25)
        type(self.t3).objects.filter(pk=self.t3.pk).update(water_type='saltwater')         # lumpfish are stocked in the sea
        self.stock(unit=self.t3, count=100, days_ago=25, species=self.cleaner_species())
        self.counted(self.t2, 22)
        [week] = self.weeks()
        self.assertEqual(week.stocked, 1)

    def cleaner_species(self):
        species = type(self.salmon).objects.exclude(cleaner_fish_type='').first()
        if species is None:
            species = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', freshwater=False,
                                   cleaner_fish_type='lumpfish')
        return species

    def test_an_average_just_under_the_limit_is_not_written_as_the_limit(self):
        self.counted(self.t1, 1, females=124, fish=250)                         # 0.496 per fish
        for look in ('classic', 'next'):
            self.assertContains(self.page(ui=look), '0.496')
        self.assertEqual([written(Decimal(value)) for value in ('0.496', '0.5', '0.18', '0.1996', '0')],
                         ['0.496', '0.50', '0.18', '0.20', '0.00'])             # a third decimal only where it says something


class NotAtSeaTests(LiceWeeksTestCase):
    """10-G5: the average and its limit are of the salmonids at sea."""
    NOT_IN = {'classic': 'Not in these averages, as they are not at sea: Bergen.',
              'next': 'Bergen: not at sea. Their counts are in the list of counts.'}

    def setUp(self):
        super().setUp()
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.LAND_BASED, lice_area='')
        self.said = 'Bergen is not a sea site (Land-based facility): sea lice live in sea water'

    def test_a_site_on_land_is_in_no_average_and_is_said(self):
        self.counted(self.t1, 1, females=40)
        self.counted(self.north_cage, 1)
        for look in ('classic', 'next'):
            answer = self.page(ui=look)
            self.assertEqual([week.site for week in answer.context['weeks']], [self.tromso])
            self.assertContains(answer, self.NOT_IN[look])
            self.assertEqual(len(answer.context['rows']), 2)                      # its counts are listed all the same
        LiceCount.objects.filter(unit=self.north_cage).delete()
        for look in ('classic', 'next'):                                         # and with no average at all
            self.assertContains(self.page(ui=look), self.NOT_IN[look])

    def test_a_count_on_land_is_kept_and_asked_about(self):
        answer = self.client.post(reverse('farm:lice_record'), {
            'token': str(uuid.uuid4()), 'unit': str(self.t1.pk), 'date': self.day(1).isoformat(), 'fish_counted': '20',
            'adult_females': '1', 'mobile': '0', 'attached': '0', 'notes': ''}, follow=True)
        self.assertEqual(LiceCount.objects.count(), 1)
        self.assertIn(self.said, ' '.join(map(str, answer.context['messages'])))

    def test_a_treatment_for_sea_lice_on_land_says_so_and_is_recorded(self):
        medicine = self.medicine(degree_days=10)
        found = services.handling([self.t1], self.day(1), 'bath', medicine, TreatmentReason.SEA_LICE, 'own_stock')
        self.assertTrue(any(note.startswith(self.said) for note in found.notes))
        before = services.handling([self.t1], self.day(1), 'bath', medicine, TreatmentReason.BACTERIAL, 'own_stock')
        self.assertFalse(any('sea site' in str(note) for note in before.notes))
        treatment = self.treat(medicine, 1, 1)
        self.assertEqual(treatment.reason, TreatmentReason.SEA_LICE)

    def test_a_sea_site_is_told_nothing(self):
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.SEA_CAGE)
        self.t1.refresh_from_db()
        found = services.handling([type(self.t1).objects.get(pk=self.t1.pk)], self.day(1), 'bath', None,
                                  TreatmentReason.SEA_LICE)
        self.assertFalse(any('sea site' in str(note) for note in found.notes))
