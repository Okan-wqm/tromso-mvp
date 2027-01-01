"""H1 of REVIEW-1 of core-fixes-5, closed on sealing-hotfix (main 8b8c4fa0): a tank whose fish data the person may not
read today (core.sealing, `farm.stock.read.withheld`) gets no estimate and no room: it is not in their stock at all, and
a dialog's list of units says it is in confidential work, never "empty, N kg max" (which tells the holder of its water
or its systems that nothing is in it, and how much room). And the count correction's question "No fish of … in … on …"
is asked only after the guard of withheld units (`refuse_withheld`, the first thing a stock write does): else its answer
would tell whether a batch was in the tank on a day of the cell.

The world: X's third tank holds an early batch stocked before X's cell (experiments/tests/test_partial_shares.py); the
recorder holds X's water and may record stock."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from core import sealing
from farm.feeding import read as feeding_read
from farm.models import Tank
from farm.stock import read as stock_read, services as stock_services
from farm.stock.views import state_now

from .test_partial_shares import SEALED, PartialShareCase


class WithheldEstimateTests(PartialShareCase):
    def test_a_withheld_tank_gets_no_estimate(self):
        for holder in (*self.holders, self.recorder):
            with self.subTest(holder=holder.username), sealing.as_viewer(holder):
                stock = feeding_read.with_estimates(stock_read.stock_of(list(Tank.objects.all())))
                self.assertNotIn(self.tank.pk, stock)
                self.assertIn(self.open_tank.pk, stock)
                self.assertIsNotNone(stock[self.open_tank.pk].estimate)

    def test_a_dialogs_list_says_it_is_in_confidential_work_with_no_room(self):
        client = Client()
        client.force_login(self.recorder)
        page = client.get(reverse('farm:stock_input'), headers={'X-Modal': '1'}).content.decode()
        tank = Tank.all_objects.get(pk=self.tank.pk)            # its name as the world renamed it
        self.assertIn(f'{tank.code} · {tank.name} — {SEALED}', page)
        self.assertNotIn(f'{tank.code} · {tank.name} — empty', page)

    def test_the_sentence_after_a_save_says_nothing_of_it(self):
        """A9: the recorder may record a sample of the withheld tank's water; what the tank holds is not said, nor why."""
        with sealing.as_viewer(self.recorder):
            self.assertEqual(state_now(self.recorder, self.tank), '')
            self.assertIn(f'{self.open_tank.code} now: ', state_now(self.recorder, self.open_tank))

    def test_the_guard_answers_before_the_count_corrections_question(self):
        """A batch that was never in the tank and the one that is: the same refusal, the guard's, whatever the tank held
        on the day (never "No fish of … are in …")."""
        for batch in (self.open_batch, self.early):
            with self.subTest(batch=batch.code):
                with self.assertRaises(ValidationError) as caught:
                    stock_services.record_count_correction(
                        self.recorder, unit=self.tank, batch=batch, day=self.today - timedelta(days=1), count_delta=5,
                        reason='Recount')
                said = ' '.join(message for messages in caught.exception.message_dict.values() for message in messages)
                self.assertIn('confidential work', said)
                self.assertNotIn('No fish of', said)
