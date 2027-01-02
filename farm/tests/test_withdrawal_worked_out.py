"""A temperature measured today lets a withdrawal be worked out whose end nobody knew (decision of 02.01.2027, the Norwegian reader's
finding 1). The fish are held as before, to a day that is known now: nobody was let go, so nothing is asked and no acknowledgement
stands in the name of whoever read the thermometer. It is said after the save and is an ordinary line of the log. Where the day it is
worked out to has passed, the fish would be free today: that is asked, in those words; and an end that was known and would move
earlier is asked as it always was."""
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from core.testing import one_moment

from ..handling import passed
from ..health import withdrawal
from ..models import Treatment, WaterMeasurement, WithdrawalAcknowledgement
from ..models.site import zone_of
from ..stock.services import shown_date
from ..water import services as water_services
from .helpers import logged, may_record, minimum_withdrawal, point_of
from .test_harvest_inside_withdrawal import HarvestInsideTestCase


class WorkedOutTests(HarvestInsideTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(minimum_withdrawal(0))
        may_record(self.user, 'view_watermeasurement', 'add_watermeasurement')
        self.assertIsNone(self.salmon.withdrawal_temperature_c)

    def ends(self, unit=None):
        return [held.until for held in self.held(unit or self.t1)]

    def sample(self, value='10', unit=None, moment=None, **fields):
        return water_services.record(self.user, point=point_of(unit or self.t1), source='manual', measured_at=moment or timezone.now(),
                                     values={'temperature_c': Decimal(value)}, **fields)

    def lines(self):
        return [entry for entry in AuditLog.objects.filter(entity_type='water sample') if 'Withdrawal worked out' in entry.changes]

    def test_an_end_it_makes_known_is_said_and_logged_and_asked_by_nobody(self):
        self.treat(self.medicine(degree_days=200), 2, 2)
        self.assertEqual(self.ends(), [None])
        sample = self.sample()
        [until] = self.ends()
        self.assertGreater(until, self.today)
        said = (f'With this temperature the medicine withdrawal of {self.batch.code} in T-01 can be worked out: harvest from about '
                f'{shown_date(until)}.')
        self.assertEqual(sample.withdrawals_worked_out, [said])
        self.assertFalse(WithdrawalAcknowledgement.objects.exists())
        [line] = self.lines()
        self.assertEqual((logged(line, 'Withdrawal worked out'), line.severity, line.entity_id), (said, 'normal', str(sample.pk)))
        self.assertFalse(AuditLog.objects.filter(entity_type='water sample', severity='critical').exists())
        self.assertEqual(self.sample('11').withdrawals_worked_out, ())                     # known by now

    def test_the_units_of_one_batch_are_one_sentence_and_the_page_says_it(self):
        self.treat(self.medicine(degree_days=200), 2, 2)
        with one_moment():
            answer = self.client.post(f"{reverse('farm:water_record')}?unit={self.t1.pk}", {
                'point': str(point_of(self.t1).pk), 'source': 'manual', 'temperature_c': '10', 'token': str(uuid.uuid4()),
                'measured_at': timezone.now().astimezone(zone_of(self.t1.production_department.site)).strftime('%Y-%m-%dT%H:%M')})
        self.assertEqual(answer.status_code, 302, answer.content[:2000])
        [message] = [str(each) for each in get_messages(answer.wsgi_request)]
        self.assertIn(f'With this temperature the medicine withdrawal of {self.batch.code} in T-01 can be worked out: ', message)

    def test_a_round_says_it_too(self):
        self.treat(self.medicine(degree_days=200), 2, 2)
        [sample] = water_services.record_round(self.user, measured_at=timezone.now(), source='manual', rows=[
            (point_of(self.t1), {'temperature_c': Decimal(10)}, '')])
        self.assertEqual(len(sample.withdrawals_worked_out), 1)
        self.assertFalse(WithdrawalAcknowledgement.objects.exists())

    def test_an_end_that_has_passed_is_asked_in_true_words(self):
        """A bath of 8 degree-days six days ago; 10 °C measured five days ago is entered today: it was over the day after."""
        self.treat(self.medicine(degree_days=8), 6, 6)
        self.assertEqual(self.ends(), [None])
        moment = timezone.now() - timedelta(days=5)
        change = self.change_of(self.sample, moment=moment)
        [message] = change.messages()
        self.assertIn(f'{self.batch.code} in T-01 is held today (', message)
        self.assertRegex(message, r'Its end was not known until now: as this lets it be worked out it was over on \d\d\.\d\d\.\d{4}, '
                                  r'and the fish could go to food\.$')
        self.assertFalse(WaterMeasurement.objects.exists())
        self.sample(moment=moment, withdrawal_ack=change.fingerprint)
        self.assertEqual(self.ends(), [])
        [row] = WithdrawalAcknowledgement.objects.all()
        self.assertEqual((row.warning, row.until), ('released', None))
        self.assertIn('were held by a medicine withdrawal whose end was not known: the change gave it an end, or ended it.',
                      passed.facts([row])[0])

    def test_a_known_end_that_moves_earlier_is_asked_as_before(self):
        self.treat(self.medicine(degree_days=200), 2, 2)
        self.sample('5')
        change = self.change_of(self.sample, '15')
        self.assertIn('after this change its withdrawal would end earlier', change.messages()[0])
        self.assertEqual(change.worked_out, [])

    def test_a_known_hold_that_ends_earlier_beside_it_is_still_asked(self):
        """A temperature may make one withdrawal known and another, known one shorter: the shorter one is asked."""
        prior = [_hold(1, None), _hold(2, self.day(-40))]
        for now, only in (([_hold(1, self.day(-50)), _hold(2, self.day(-40))], True),
                          ([_hold(1, self.day(-10)), _hold(2, self.day(-30))], False),
                          ([_hold(2, self.day(-40))], False)):                              # the unknown one is gone: a void
            self.assertIs(withdrawal._only_worked_out(prior, now), only)
        self.assertIs(withdrawal._only_worked_out([_hold(1, None, rule=None)], [_hold(1, self.day(-50))]), False)


def _hold(source, until, rule='a rule'):
    return SimpleNamespace(source=Treatment(pk=source), withdrawal=SimpleNamespace(batch_id=source), until=until, rule=rule)
