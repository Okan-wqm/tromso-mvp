"""Figures that look typed wrong are asked about where they can be seen, and saved once the person says they are right (audit
STK-12 and the field's list, point 6; farm/stock/unusual.py): a sample of more fish than the unit holds, a weight far from
the estimate, a loss of a large part of the fish, the same fish recorded by two people, a dialog left open since yesterday.
Never refused; the tick answers the questions shown and no other; what was gone past is in the activity log, critical."""
from decimal import Decimal

from django.urls import reverse

from core.models import AuditLog, PlatformSettings

from ..feeding.services import record_feeding
from ..models import Feed
from ..stock import read, services
from .helpers import make_facility, no_rise_judged, role, rows_data
from .test_stock_at_once import AtOnceCase
from .test_stock_typed_wrong import MODAL, TypedWrongCase


class UnusualCase(TypedWrongCase):
    """1000 fish of 100 g in T-01 since ten days, never fed: the estimate is the weight as stocked."""

    def asked(self, kind, **fields):
        """The questions of a dialog that saved nothing, and the post that answers them."""
        before = self.recorded().count()
        data = self.data(**fields)
        url = reverse(f'farm:stock_{kind}', args=[self.t1.pk])
        answer = self.client.post(url, data, headers=MODAL)
        self.assertEqual((answer.status_code, self.recorded().count()), (422, before))
        form = answer.context['form']
        self.assertEqual(list(form.errors), ['unusual_ack'], form.errors)
        self.assertContains(answer, 'The figures are right', status_code=422)
        self.assertContains(answer, form.fields['unusual_ack'].widget.fingerprint, status_code=422)
        for name, value in fields.items():                       # nothing typed is lost
            if name in form.fields:
                self.assertEqual(str(form[name].value()), str(value))
        return form.errors['unusual_ack'], url, {**data, 'unusual_ack': form.fields['unusual_ack'].widget.fingerprint}

    def assertGoesOn(self, url, data, *said):
        before = self.recorded().count()
        self.assertEqual(self.client.post(url, data, headers=MODAL).status_code, 204)
        self.assertEqual(self.recorded().count(), before + 1)
        entry = AuditLog.objects.filter(entity_type='stock operation', action='create').latest('created_at')
        self.assertEqual(entry.severity, 'critical')
        for text in said:
            self.assertIn(text, entry.changes['Unusual figures confirmed'][1])

    def assertSaved(self, kind, **fields):
        before = self.recorded().count()
        answer = self.post(kind, **fields)
        self.assertEqual((answer.status_code, self.recorded().count()), (204, before + 1),
                         answer.context and answer.context['form'].errors)
        entry = AuditLog.objects.filter(entity_type='stock operation', action='create').latest('created_at')
        self.assertNotIn('Unusual figures confirmed', entry.changes)


class SampleAndWeightTests(UnusualCase):
    def setUp(self):
        super().setUp()
        no_rise_judged()

    def test_a_sample_of_more_fish_than_the_unit_holds_is_asked_about(self):
        """STK-12: 10,000 fish and 1,000 kg of a unit of 1,000 fish was taken without a word."""
        said, url, data = self.asked('weighing', sample_count='10000', sample_weight_kg='1000')
        self.assertEqual(said, [f'A sample of 10,000 fish is more than the 1,000 fish of {self.batch.code} in T-01 on '
                                f'{services.shown_date(self.day(1))}. Check the number of fish weighed and the unit.'])
        self.assertGoesOn(url, data, 'A sample of 10,000 fish')

    def test_a_weight_a_zero_off_is_asked_about_and_one_that_grew_is_not(self):
        [said], url, data = self.asked('weighing', avg_weight_g='1100')
        self.assertIn('An average of 1,100.0 g is 1,000 % above the 100.0 g estimated for', said)
        self.assertGoesOn(url, data, '1,000 % above')
        self.assertEqual(read.stock_of([self.t1])[self.t1.pk].biomass_kg, Decimal(1100))

    def test_the_limit_is_the_farms(self):
        feed = Feed.objects.create(name='Grower 9', code='GR-9', feed_type='grower', pellet_size_mm=Decimal(9))
        self.user.groups.add(role('Feeds', 'view_feedingrecord', 'add_feedingrecord', 'view_feed'))
        record_feeding(self.user, unit=self.t1, day=self.day(4), feed=feed, amount_kg=Decimal(50), ack=True)       # grown on feed
        self.assertSaved('weighing', avg_weight_g='150', date=self.day(3).isoformat())            # 50 %: at the limit
        [said], *_rest = self.asked('weighing', avg_weight_g='74', date=self.day(2).isoformat())  # of 150 g
        self.assertIn('An average of 74.0 g is 51 % below the 150.0 g estimated for', said)
        PlatformSettings.objects.update(unusual_weight_percent=60)
        self.assertSaved('weighing', avg_weight_g='74', date=self.day(2).isoformat())

    def test_the_kilos_of_a_harvest_a_delivery_and_dead_fish_are_compared_too(self):
        facility = make_facility()
        [said], *_rest = self.asked('harvest', count='100', measured_weight_kg='100', facility=facility.pk)
        self.assertIn('An average of 1,000.0 g is 900 % above', said)
        [said], *_rest = self.asked('delivery', count='100', measured_weight_kg='1', destination='A farm')
        self.assertIn('An average of 10.0 g is 90 % below', said)
        [said], *_rest = self.asked('mortality', count='10', cause='disease', measured_weight_kg='10')
        self.assertIn('An average of 1,000.0 g is 900 % above', said)
        self.assertSaved('mortality', count='10', cause='disease', measured_weight_kg='0.2')   # the dead are the small ones

    def test_the_lots_of_a_grading_are_compared_together_and_a_light_one_alone(self):
        lots = self.rows({'unit': self.t2.pk, 'count': '300', 'avg_weight_g': '1400'},
                         {'unit': self.t3.pk, 'count': '300', 'avg_weight_g': '100'})
        said, *_rest = self.asked('grading', remainder_avg_weight_g='7', **lots)
        self.assertEqual(len(said), 2, said)
        self.assertIn('The graded fish and those that stay average 452.8 g together, 353 % above', said[0])
        self.assertIn('An average of 7.0 g is 93 % below', said[1])

    def test_the_large_lot_of_a_grading_is_no_question_when_the_lots_add_up(self):
        lots = self.rows({'unit': self.t2.pk, 'count': '250', 'avg_weight_g': '180'})
        self.assertSaved('grading', remainder_avg_weight_g='75', **lots)

    def test_a_small_lot_of_a_grading_typed_ten_times_too_heavy_is_asked_about(self):
        """Twenty of a thousand fish at 1,800 g for 180 move the average of all to 132 g only: under the limit together. The
        largest 2 % of fish whose weights spread by the farm's 50 % average 2.42 spreads above the mean."""
        lots = self.rows({'unit': self.t2.pk, 'count': '20', 'avg_weight_g': '1800'})
        [said], url, data = self.asked('grading', remainder_avg_weight_g='98', **lots)
        self.assertIn(f'A lot of 20 fish of {self.batch.code} was entered at 1,800.0 g. The largest 20 of 1,000 fish that '
                      'average 132.0 g would average 291.9 g at most, where weights spread by 50 %.', said)
        self.assertGoesOn(url, data, 'A lot of 20 fish')

    def test_the_few_largest_of_a_grading_are_no_question(self):
        lots = self.rows({'unit': self.t2.pk, 'count': '20', 'avg_weight_g': '200'})      # 2.4 spreads of 40 %
        self.assertSaved('grading', remainder_avg_weight_g='98', **lots)

    def test_a_batch_put_together_of_two_sizes_is_sorted_apart_without_a_question(self):
        """The large class of an earlier grading, moved back in with the small one, is sorted out again: its own weight."""
        services.record_grading(self.user, source=self.t1, batch=self.batch, day=self.day(4),
                                outputs=[(self.t2, 40, Decimal(900), 'Large')], remainder_avg_weight_g=Decimal(60),
                                ack=True, size_mix_ack=True)
        services.record_transfer(self.user, source=self.t2, batch=self.batch, day=self.day(3), legs=[(self.t1, 40)],
                                 reason='maintenance', ack=True, size_mix_ack=True)
        self.assertSaved('grading', remainder_avg_weight_g='60',
                         **self.rows({'unit': self.t2.pk, 'count': '40', 'avg_weight_g': '900'}))


class LossTests(UnusualCase):
    def setUp(self):
        super().setUp()
        no_rise_judged()

    def test_a_zero_too_many_is_asked_about_in_every_loss(self):
        cases = [('mortality', {'cause': 'disease'}), ('cull', {'reason': 'injured', 'method': 'blow_bled'}), ('escape', {'cause': 'A hole'}),
                 ('count', {'direction': 'fewer', 'reason': 'Counted'})]
        for number, (kind, fields) in enumerate(cases):
            with self.subTest(kind=kind):
                day = self.day(5 - number).isoformat()
                held = read.share_on(self.t1.pk, self.batch.pk, self.day(5 - number)).count
                self.assertSaved(kind, count='11', date=day, **fields)
                [said], url, data = self.asked(kind, count='500', date=day, **fields)
                self.assertRegex(said, rf'^500 fish is \d+ % of the {held - 11} fish of {self.batch.code} in T-01 on .* '
                                       r'\(asked above 10 %\)\. Check the number and the unit\.$')
        self.assertGoesOn(url, data, '500 fish is')

    def test_one_fish_and_all_of_them_are_not_a_zero_too_many(self):
        self.stock(self.t2, count=5, weight='100', days_ago=10)
        batch = read.stock_of([self.t2])[self.t2.pk].shares[0].batch
        url = reverse('farm:stock_mortality', args=[self.t2.pk])
        for count in ('1', '4'):
            data = {**self.data(count=count, cause='disease'), 'batch': str(batch.pk)}
            self.assertEqual(self.client.post(url, data, headers=MODAL).status_code, 204)

    def test_the_share_is_the_farms(self):
        PlatformSettings.objects.update(unusual_loss_percent=60)
        self.assertSaved('mortality', count='500', cause='disease')

    def test_a_tick_answers_the_questions_shown_and_no_other(self):
        _said, url, data = self.asked('mortality', count='200', cause='disease')
        answer = self.client.post(url, {**data, 'count': '900'}, headers=MODAL)       # changed after the tick
        self.assertEqual((answer.status_code, self.recorded().count()), (422, 0))
        self.assertIn('900 fish is 90 %', answer.context['form'].errors['unusual_ack'][0])
        self.assertNotIn(' checked', str(answer.context['form']['unusual_ack']))

    def test_a_write_with_no_person_at_a_page_is_asked_nothing(self):
        self.mortality(self.batch, 900)


class YesterdayTests(UnusualCase):
    def test_a_dialog_left_open_overnight_asks_about_its_date(self):
        opened = self.client.get(reverse('farm:stock_mortality', args=[self.t1.pk]), headers=MODAL).context['form']
        self.assertEqual(str(opened['opened_on'].value()), self.today.isoformat())
        yesterday = {'count': '3', 'cause': 'disease', 'date': self.day(1).isoformat()}
        [said], url, data = self.asked('mortality', opened_on=self.day(1).isoformat(), **yesterday)
        self.assertEqual(said, f'This was opened on {services.shown_date(self.day(1))} and is still dated that day; today '
                               f'is {services.shown_date(self.today)}. Change the date if it happened today.')
        self.assertEqual(self.client.post(url, {**data, 'date': self.today.isoformat()}, headers=MODAL).status_code, 204)
        # yesterday chosen today is meant
        self.assertSaved('mortality', opened_on=self.today.isoformat(), **{**yesterday, 'count': '4'})

    def test_a_new_batch_is_asked_too(self):
        data = {'token': '5c3f5a54-0c1e-4f7b-9d0e-6a8f1d2b3c4d', 'species': self.salmon.pk, 'input_stage': 'fry',
                'origin': 'own_hatchery',
                'medicine_before': 'none', 'input_date': self.day(1).isoformat(), 'opened_on': self.day(1).isoformat(),
                'count': '10', 'avg_weight_g': '5', **rows_data('units', [{'unit': self.t2.pk, 'count': '10'}])}
        url = reverse('farm:stock_input')
        answer = self.client.post(url, data, headers=MODAL)
        self.assertEqual(answer.status_code, 422)
        self.assertIn('is still dated that day', answer.context['form'].errors['unusual_ack'][0])
        ack = answer.context['form'].fields['unusual_ack'].widget.fingerprint
        self.assertEqual(self.client.post(url, {**data, 'unusual_ack': ack}, headers=MODAL).status_code, 204)


class RecordedTwiceTests(AtOnceCase, UnusualCase):
    """STK-V4: the same ten dead fish, recorded by the one who counted them and by the one who carried them, were twenty."""

    def setUp(self):
        super().setUp()
        no_rise_judged()

    def test_the_second_person_is_told_who_recorded_it_and_when(self):
        services.record_mortality(self.other, unit=self.t1, batch=self.batch, day=self.day(1), count=10, cause='disease')
        [said], url, data = self.asked('mortality', count='10', cause='unknown')
        self.assertRegex(said, rf'^The same is recorded already: Mortality of {services.shown_date(self.day(1))}, 10 fish, '
                               r'T-01, by kari .+\. If these are the same fish, do not save this\.$')
        self.assertSaved('mortality', count='11', cause='disease')
        self.assertSaved('mortality', count='10', cause='disease', date=self.day(2).isoformat())
        self.assertSaved('cull', count='10', reason='injured', method='blow_bled')
        self.assertGoesOn(url, data, 'by kari')
        self.assertEqual(self.fish(self.t1), 1000 - 10 - 11 - 10 - 10 - 10)

    def test_as_many_dead_of_another_cause_by_the_same_person_are_not_the_same_fish(self):
        """The day's dead sorted by cause, five of each: the authority wants them so, and each was asked about."""
        for cause in ('infection', 'egg_fry', 'injury'):
            self.assertSaved('mortality', count='5', cause=cause)
        said, *_rest = self.asked('mortality', count='5', cause='injury')
        self.assertIn('The same is recorded already: Mortality', said[0])

    def test_a_voided_one_and_a_weighing_are_not_asked_about(self):
        dead = services.record_mortality(self.other, unit=self.t1, batch=self.batch, day=self.day(1), count=10,
                                         cause='disease')
        services.void(self.other, dead, 'the wrong day')
        self.assertSaved('mortality', count='10', cause='disease')
        self.assertSaved('weighing', avg_weight_g='101')
        self.assertSaved('weighing', avg_weight_g='101')

    def test_an_escape_is_not_a_recount(self):
        services.record_escape(self.other, unit=self.t1, batch=self.batch, day=self.day(1), count=10, cause='A hole')
        self.assertSaved('count', count='10', direction='fewer', reason='Counted')

    def test_the_same_delivery_of_fish_stocked_twice_is_asked_about(self):
        """Two people stock the same lorry: two batches, twice the fish, and nothing said."""
        services.record_input(self.other, species=self.salmon, input_stage='fry', origin='own_hatchery', day=self.day(1),
                              lines=[(self.t2, 10, Decimal(5))])
        data = {'token': '5c3f5a54-0c1e-4f7b-9d0e-6a8f1d2b3c4d', 'species': self.salmon.pk, 'input_stage': 'fry',
                'origin': 'own_hatchery',
                'medicine_before': 'none', 'input_date': self.day(1).isoformat(), 'count': '10', 'avg_weight_g': '5',
                **rows_data('units', [{'unit': self.t2.pk, 'count': '10'}])}
        answer = self.client.post(reverse('farm:stock_input'), data, headers=MODAL)
        self.assertEqual(answer.status_code, 422)
        [said] = answer.context['form'].errors['unusual_ack']
        self.assertTrue(said.startswith('The same is recorded already: Stocking of '), said)
        self.assertEqual(self.fish(self.t2), 10)

    def test_a_move_recorded_twice_is_asked_about(self):
        services.record_transfer(self.other, source=self.t1, batch=self.batch, day=self.day(1), legs=[(self.t2, 100)],
                                 reason='density')
        said, *_rest = self.asked('transfer', reason='density', **self.rows({'unit': self.t2.pk, 'count': '100'}))
        self.assertIn('100 fish, T-01, T-02, by kari', said[0])


class SettingTests(TypedWrongCase):
    def test_the_two_limits_are_on_the_platform_settings_form(self):
        from core.forms import PlatformSettingsForm
        attrs = {name: PlatformSettingsForm().fields[name].widget.attrs for name in ('unusual_loss_percent',
                                                                                   'unusual_weight_percent')}
        self.assertEqual({name: (str(each['min']), str(each['max'])) for name, each in attrs.items()},
                         {'unusual_loss_percent': ('1', '100'), 'unusual_weight_percent': ('5', '1000')})
