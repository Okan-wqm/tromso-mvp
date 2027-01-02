"""A chitin synthesis inhibitor (diflubenzuron, teflubenzuron) given in the feed is not used on the same site again within six
months, whichever of the two it was, and none is used within 1000 m of a shrimp field (LAW-11; akvakulturdriftsforskriften
§ 15a): both were taken without a word."""
from core.models import AuditLog, PlatformSettings

from ..health import services
from ..stock.dates import shown_date
from .helpers import brought, correction_window, not_asked_again
from .test_health import HealthTestCase


@correction_window(days=365)
class ChitinTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(not_asked_again())
        self.batch = self.stock(unit=self.t2, days_ago=300)
        self.releeze = self.inhibitor('Releeze vet.', 'DIFLUBENZURON')
        self.ektobann = self.inhibitor('Ektobann vet.', 'TEFLUBENZURON')

    def inhibitor(self, name, substance):
        return self.medicine(name=name, days=0, administration='in_feed', active_substance=substance.lower(),
                             lice_report_code=substance)

    def asked(self, medicine, start_ago, end_ago, units=None):
        said = brought()
        return services.handling(units or [self.t2], self.day(start_ago), medicine.administration, medicine, 'sea_lice',
                                 said['medicine_source'], said['outside_supplier'], last_day=self.day(end_ago),
                                 amount=said['amount_value'], prescribed_by=said['prescribed_by'], prescribed_degree_days=said['withdrawal_degree_days'],
                                 prescription_ref=said['prescription_ref'])

    def given(self, medicine, start_ago, end_ago, units=None):
        return self.treat(medicine, start_ago, end_ago, units=units or [self.t2],
                          handling_ack=self.asked(medicine, start_ago, end_ago, units).fingerprint)

    def test_the_shrimp_field_is_asked_of_every_course_and_nothing_of_another_medicine(self):
        [said] = self.asked(self.releeze, 0, 0).messages()
        self.assertEqual(said, 'Is Bergen at least 1000 m from the nearest shrimp field on Fiskeridirektoratet’s map? Releeze '
                               'vet. is not used nearer than that (akvakulturdriftsforskriften § 15a).')
        other = self.medicine(name='Slice vet.', days=0, administration='in_feed', lice_report_code='EMAMECTIN_BENZOAT')
        self.assertEqual(self.asked(other, 0, 0).messages(), [])

    def test_the_other_one_within_the_months_is_asked_about_with_the_last_day_and_logged_as_critical(self):
        self.given(self.releeze, 107, 100)
        checked = self.asked(self.ektobann, 0, 0, [self.t1])                     # another unit of the site
        said = (f'Releeze vet. was given in the feed at Bergen until {shown_date(self.day(100))}. A chitin synthesis inhibitor '
                'is not used on a site again before 6 months have passed, whichever of them it was '
                '(akvakulturdriftsforskriften § 15a).')
        self.assertEqual(checked.messages()[1:], [said])
        self.assertIn('handling_ack', self.refused(self.treat, self.ektobann, 0, 0))
        self.given(self.ektobann, 0, 0, [self.t1])
        entry = AuditLog.objects.filter(entity_type='treatment', action='create').latest('created_at')
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertIn(said, entry.changes['Warnings acknowledged'][1]['words'])

    def test_after_the_months_in_the_same_round_or_voided_nothing_is_asked_of_it(self):
        self.given(self.releeze, 207, 200)
        self.assertEqual(len(self.asked(self.releeze, 0, 0).messages()), 1)       # more than six months ago
        PlatformSettings.objects.update(chitin_months=9)
        self.assertEqual(len(self.asked(self.releeze, 0, 0).messages()), 2)       # the farm's own, longer
        PlatformSettings.objects.update(chitin_months=6)
        now = self.given(self.releeze, 5, 0)
        self.assertEqual(len(self.asked(self.releeze, 3, 0, [self.t1]).messages()), 1)       # the next cage of the round
        self.going_on(services.void_treatment, self.user, now, 'typed twice')
        self.assertEqual(len(self.asked(self.releeze, 1, 1).messages()), 1)

    def test_a_course_recorded_late_is_asked_about_the_one_after_it(self):
        self.given(self.releeze, 5, 3)
        self.assertIn(f'Releeze vet. was given in the feed at Bergen from {shown_date(self.day(5))}.',
                      self.asked(self.ektobann, 40, 35).messages()[1])
