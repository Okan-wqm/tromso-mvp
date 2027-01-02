"""What the law asks of a site's other cages when some are treated (LAW-15: a cage not counted, or left out; LAW-11: another course
of a chitin synthesis inhibitor within the months) and a confidential trial on the site. The rule is the site's, so it is judged as
stored, whoever records: a trial's cage counts, and one the trial has treated or counted is not asked about. What comes from the
trial is said to a person outside it without its cage, day or medicine, and so in the activity log; its team is told."""
import json
import re
from datetime import timedelta
from decimal import Decimal
from html import unescape

from django.test import Client, TestCase
from django.urls import reverse

from core import audit, sealing
from core.models import AuditLog
from farm import withdrawal_gate
from farm.health import services
from farm.models import LiceCount, Medicine, Site, Species, Treatment
from farm.stock.dates import shown_date
from farm.tests.helpers import brought, brought_data, going_on

from ..models import Member
from . import world

SOME = 'units whose fish you may not see'
SAME_PERIOD = ('A chitin synthesis inhibitor was given in the feed at Bergen in the same period. The days are not shown: you may not '
               'see the fish of all its units.')


class SiteQuestionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        Site.objects.filter(pk=cls.site.pk).update(type=Site.Type.SEA_CAGE, latitude=Decimal('60.1'), longitude=Decimal('5.2'))
        Species.objects.filter(pk=cls.salmon.pk).update(official_code='SAL')
        world.build_sealed(cls, mixed=False)                    # XQZ-1 treated and counted in the trial, XQZ-2 neither
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights, 'core.view_auditlog')
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS, 'core.view_auditlog')
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        cls.releeze = Medicine.objects.create(name='Releeze vet.', kind='lice', administration='in_feed',
                                              active_substance='diflubenzuron', lice_report_code='DIFLUBENZURON')
        cls.other = Medicine.objects.create(name='Ektobann vet.', kind='lice', administration='in_feed',
                                            active_substance='teflubenzuron', lice_report_code='TEFLUBENZURON')
        cls.open_tank = type(cls.open_tank).objects.get(pk=cls.open_tank.pk)

    def asked(self, user, medicine=None):
        medicine = medicine or self.medicine
        said = brought()
        with sealing.as_viewer(user):
            found = services.handling([self.open_tank], self.today, medicine.administration, medicine, 'sea_lice',
                                      said['medicine_source'], said['outside_supplier'], last_day=self.today,
                                      amount=said['amount_value'], prescribed_by=said['prescribed_by'],
                                      prescription_ref=said['prescription_ref'], prescribed_degree_days=said['withdrawal_degree_days'])
            return [warning.message() for warning in found.reported], found.fingerprint

    def treated(self, unit, medicine, first, last, reason='sea_lice'):
        with withdrawal_gate.opened('test fixture: a course inside the trial, straight in the database'):
            course = Treatment.objects.create(method=medicine.administration, medicine=medicine, reason=reason,
                                              start_date=self.today - timedelta(days=first),
                                              end_date=self.today - timedelta(days=last))
            course.units.set([unit])
        return course

    def read(self, entry, user):
        with sealing.as_viewer(user):
            value = AuditLog.objects.get(pk=entry.pk).changes['Warnings acknowledged'][1]
            return audit.said(value) if isinstance(value, dict) else value

    def test_a_trials_cage_is_asked_about_without_its_code_and_not_once_it_is_treated(self):
        (told, tick), (named, same) = self.asked(self.outsider), self.asked(self.member)
        self.assertEqual(tick, same)                                                    # one judgement, whoever asks
        self.assertEqual(len(told), 2)
        self.assertIn(f'No count of the last 7 days: {SOME} (', told[0])
        self.assertIn(f'Not treated: {SOME}, and why is not said.', told[1])
        self.assertNotIn('confidential', ' '.join(told))
        self.assertIn('No count of the last 7 days: XQZ-2 (', named[0])                 # XQZ-1 was counted and treated in the trial
        self.assertIn('Not treated: XQZ-2, and why is not said.', named[1])
        self.treated(self.sealed_tanks[1], self.medicine, 0, 0)
        for user in (self.outsider, self.member):
            with self.subTest(user=user.get_username()):
                self.assertEqual(self.asked(user)[0], [])

    def test_a_cage_of_the_round_treated_on_a_later_day_is_not_left_out_of_one_recorded_late(self):
        self.treated(self.sealed_tanks[1], self.medicine, 0, 0)
        said = brought()
        with sealing.as_viewer(self.outsider):
            found = services.handling([self.open_tank], self.today - timedelta(days=1), 'bath', self.medicine, 'sea_lice',
                                      said['medicine_source'], said['outside_supplier'], last_day=self.today - timedelta(days=1),
                                      amount=said['amount_value'], prescribed_by=said['prescribed_by'],
                                      prescription_ref=said['prescription_ref'], prescribed_degree_days=said['withdrawal_degree_days'])
            self.assertEqual([warning.message() for warning in found.reported], [])

    def test_another_course_in_the_trial_is_said_without_its_day_and_its_medicine(self):
        self.treated(self.sealed_tanks[1], self.releeze, 4, 3)
        LiceCount.objects.create(unit=self.sealed_tanks[1], date=self.today, fish_counted=20, adult_females=0, mobile=0, attached=0)
        (told, tick), (named, same) = self.asked(self.outsider, self.other), self.asked(self.member, self.other)
        self.assertEqual((tick, len(told)), (same, 2))                          # the shrimp field, and the course
        self.assertTrue(told[1].startswith(f'{SAME_PERIOD} A chitin synthesis inhibitor is not used on a site again'), told[1])
        self.assertIn(f'Releeze vet. was given in the feed at Bergen until {shown_date(self.today - timedelta(days=3))}.', named[1])

    def test_the_activity_log_names_none_of_it_to_an_outsider_whoever_recorded(self):
        self.treated(self.sealed_tanks[1], self.releeze, 4, 3, reason='parasites')      # no treatment of the lice round
        for writer in (self.outsider, self.member):
            with self.subTest(writer=writer.get_username()):
                seen = self.asked(writer, self.other)[1]
                with sealing.as_viewer(writer):
                    given = going_on(services.record_treatment, writer, units=[self.open_tank], method='in_feed',
                                     medicine=self.other, reason='sea_lice', start_date=self.today, end_date=self.today,
                                     handling_ack=seen, **brought())
                entry = AuditLog.objects.get(entity_type='treatment', action='create', entity_id=str(given.pk))
                self.assertEqual(entry.severity, 'critical')
                told = self.read(entry, self.outsider)
                self.assertIn(SAME_PERIOD, told)
                self.assertIn(f'Not treated: {SOME}, and why is not said.', told)
                for word in ('XQZ', 'Releeze', shown_date(self.today - timedelta(days=3))):
                    self.assertNotIn(word, told)
                self.assertNotIn('XQZ', json.dumps(entry.changes))                  # a cage of it stands in no stored word
                if writer == self.member:
                    self.assertIn('Releeze vet. was given in the feed', self.read(entry, self.member))
                going_on(services.void_treatment, writer, given, 'The next one records it')

    def test_the_dialog_asks_it_in_both_looks(self):
        self.treated(self.sealed_tanks[1], self.releeze, 4, 3, reason='parasites')
        for look in ('classic', 'next'):
            for user, shown, hidden in ((self.outsider, SOME, 'XQZ'), (self.member, 'XQZ-2', SOME)):
                with self.subTest(look=look, user=user.get_username()):
                    client = Client()
                    client.force_login(user)
                    response = client.post(f"{reverse('farm:treatment_record')}?ui={look}", {
                        'units': [str(self.open_tank.pk)], 'method': 'in_feed', 'medicine': str(self.other.pk), 'reason': 'sea_lice',
                        'start_date': self.today.isoformat(), 'end_date': self.today.isoformat(), **brought_data()})
                    self.assertEqual(response.status_code, 422)
                    text = re.sub(r'\\u([0-9a-f]{4})', lambda found: chr(int(found[1], 16)), unescape(world.page_text(response)))
                    self.assertIn(f'Not treated: {shown}', text)
                    self.assertNotIn(hidden, text)
