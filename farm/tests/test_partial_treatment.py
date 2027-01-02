"""Sea lice treated in some of a site's cages (LAW-15; lakselusforskriften, Vedlegg 1 point 7 and § 9): the lice are counted in
every cage first, and a medicine is given in every cage unless the farm can document why not. Neither was asked."""
from core.models import AuditLog
from django.urls import reverse

from ..health import services
from ..models import LiceCount, Site, Treatment
from .helpers import brought, not_asked_again, role
from .test_health import HealthTestCase
from .test_stock import make_species, make_unit


class PartialTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(not_asked_again())
        self.salmon.official_code = 'SAL'
        self.salmon.save()
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.SEA_CAGE, lice_area='south', latitude=60, longitude=5)
        self.bergen.refresh_from_db()
        self.t1, self.t2 = (type(unit).objects.get(pk=unit.pk) for unit in (self.t1, self.t2))
        self.stock(unit=self.t2, count=100)

    def counted(self, unit, days_ago):
        return LiceCount.objects.create(unit=unit, date=self.day(days_ago), fish_counted=20, adult_females=1, mobile=0,
                                        attached=0, created_by=self.user)

    def asked(self, medicine=None, units=None, reason='sea_lice', why=''):
        said = brought()
        method = medicine.administration if medicine else 'thermal'
        return services.handling(units or [self.t1], self.day(0), method, medicine, reason, said['medicine_source'],
                                 said['outside_supplier'], last_day=self.day(0), amount=said['amount_value'],
                                 prescribed_by=said['prescribed_by'], prescription_ref=said['prescription_ref'],
                                 partial_reason=why, prescribed_degree_days=said['withdrawal_degree_days'])

    NOT_COUNTED = ('Before only some units of Bergen are treated for sea lice, the lice are counted in every unit. No count of the '
                   'last 7 days: %s (lakselusforskriften, Vedlegg 1 point 7).')
    LEFT_OUT = ('Not treated: T-02, and why is not said. A medicine against sea lice is given in every unit of the site unless it '
                'can be documented that this is obviously unnecessary (lakselusforskriften § 9).')

    def test_the_cages_not_counted_and_the_cages_left_out_are_asked_about(self):
        bath = self.medicine(days=7)
        self.assertEqual(self.asked(bath).messages(), [self.NOT_COUNTED % 'T-01, T-02', self.LEFT_OUT])
        self.assertEqual(self.asked().messages(), [self.NOT_COUNTED % 'T-01, T-02'])        # without a medicine: the count only
        self.counted(self.t1, 1)
        self.counted(self.t2, 7)                                                            # a week ago: not of the last 7 days
        self.assertEqual(self.asked(bath, why='Vaccinated last week').messages(), [self.NOT_COUNTED % 'T-02'])
        self.counted(self.t2, 6)
        self.assertEqual(self.asked(bath, why='T-02 has no lice').messages(), [])

    def test_nothing_is_asked_of_every_cage_of_another_reason_on_land_or_of_other_fish(self):
        bath = self.medicine(days=7, lice_report_code='', kind='antiparasitic')
        self.assertEqual(self.asked(bath, units=[self.t1, self.t2]).messages(), [])
        self.assertEqual(self.asked(bath, reason='parasites').messages(), [])
        cod = make_species('COD', 'Atlantic cod', 'Gadus morhua', official_code='COD')
        third = make_unit('T-03', self.hall)
        self.stock(unit=third, count=100, species=cod)
        self.assertEqual(self.asked(bath, units=[self.t1, self.t2]).messages(), [])
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.LAND_BASED)
        self.assertEqual(self.asked(bath, units=[type(self.t1).objects.get(pk=self.t1.pk)]).messages(), [])

    def test_a_cage_treated_in_the_same_round_is_not_left_out(self):
        bath = self.medicine(days=7)
        self.treat(bath, 3, 3, units=[self.t2], handling_ack=self.first_round(bath))
        self.assertEqual(self.asked(bath).messages(), [])

    def first_round(self, bath):
        said = brought()
        return services.handling([self.t2], self.day(3), 'bath', bath, 'sea_lice', said['medicine_source'],
                                 said['outside_supplier'], last_day=self.day(3), amount=said['amount_value'],
                                 prescribed_by=said['prescribed_by'], prescription_ref=said['prescription_ref'],
                                 prescribed_degree_days=said['withdrawal_degree_days']).fingerprint

    def test_the_reason_is_stored_logged_and_shown_with_the_treatment_in_both_looks(self):
        for unit in (self.t1, self.t2):
            self.counted(unit, 1)
        bath = self.medicine(days=7)
        self.assertIn('handling_ack', self.refused(self.treat, bath, 0, 0))
        self.treat(bath, 0, 0, partial_reason=' T-02 has no lice ')
        self.assertEqual(Treatment.objects.get().partial_reason, 'T-02 has no lice')
        entry = AuditLog.objects.get(entity_type='treatment', action='create')
        self.assertEqual(entry.changes['Why not every unit of the site'][1], 'T-02 has no lice')
        self.user.groups.add(role('Treats', 'add_treatment'))
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.client.get(reverse('farm:treatments'), {'ui': look}), 'Not every unit: T-02 has no lice')
                self.assertContains(self.client.get(reverse('farm:treatment_record'), {'ui': look}), 'partial_reason')
