"""The feed plan's amount to order and its days left without what expires before it is eaten (inventory/feed_plan.py
`Line.to_order`, `Line.usable_runs_out`), worked by hand on the farm of test_feed_plan.py (its module's docstring has the
need of every day). D0 is today; the mill delivers in 2 days, Start 2 in its own 5.

Bergen, Grower 4, an order covering 3 days: 40 kg on hand, a reorder level of 30 kg, eaten on D2 18.15, D3 19.965 and D4
14.641 kg, then no more (the batch is at its target and its margin). Ordered today it arrives on D2 and covers D2 to D4. The
stock gives D2 (21.85 left) and D3 (1.885 left), and 1.885 of D4's 14.641: 12.756 kg missing. With the 30 kg of the reorder
level, 42.756 kg: 43 kg."""
import csv
import io
import json
import random
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.island_props import props_of, render_next
from core.models import PlatformSettings
from core.testing import platform_settings_data
from farm.models import Feed, FeedingProtocol, ProductionPlan, ProtocolAssignment
from farm.stock import services as stock_services
from farm.tests.helpers import role
from farm.tests.test_stock import make_unit

from .. import feed_plan, services
from ..models import InventoryItem, ReorderLevel
from .plain_store import planned
from .test_feed_plan import MANIFEST, ConfidentialWorld, FeedPlanWorld, shown

D = Decimal
DAY = timedelta(days=1)


class OrderWorld(FeedPlanWorld):
    def setUp(self):
        super().setUp()
        PlatformSettings.objects.update(feed_plan_cover_days=3)

    def lot(self, kilos, expiry, location, number):
        services.receive(self.user, supplier=self.mill, day=self.day(1),
                         lines=[(self.f2, number, expiry, location, D(kilos), None, '')])

    def of(self, site, feed):
        return self.line(feed_plan.plan(), site, feed)


class AmountTests(OrderWorld, TestCase):
    def test_the_amount_covers_the_days_from_its_arrival_and_the_reorder_level(self):
        order = self.of(self.bergen, self.f2).to_order
        self.assertEqual((order.kg, order.arrives, order.until, order.missing_kg, order.why),
                         (D(43), self.ahead(2), self.ahead(4), D(0), ''))
        # two days: D2 and D3 are on hand, 1.885 kg left of them, so 28.115 kg to the level
        PlatformSettings.objects.update(feed_plan_cover_days=2)
        order = self.of(self.bergen, self.f2).to_order
        self.assertEqual((order.kg, order.until), (D(29), self.ahead(3)))
        # without a level, nothing is missing on those two days
        ReorderLevel.objects.all().delete()
        self.assertEqual(self.of(self.bergen, self.f2).to_order.kg, D(0))

    def test_what_is_missing_before_it_arrives_is_said_and_not_ordered(self):
        # Tromso's Grower 6, none on hand: 11 kg on D1, before an order arrives; 12.087721 + 13.283000 on D2 and D3
        PlatformSettings.objects.update(feed_plan_cover_days=2)
        order = self.of(self.tromso, self.f3).to_order
        self.assertEqual((order.kg, order.missing_kg, order.arrives, order.until), (D(26), D(11), self.ahead(2), self.ahead(3)))
        # Bergen's Start 2 (5 days to arrive) is 1.5 kg short on D1 and eaten no more after it: an order would come too late
        order = self.of(self.bergen, self.f1).to_order
        self.assertEqual((order.kg, order.missing_kg, order.arrives), (D(0), D('1.5'), self.ahead(5)))

    def test_the_lots_are_eaten_first_expiring_first_and_none_after_its_expiry(self):
        # 100 kg more at Bergen: 60 kg expired yesterday (none of it is eaten) and 40 kg good to D2, which gives D2's 18.15.
        # D3 and D4 eat 34.606 kg of the 40 kg without an expiry: 5.394 kg left, 24.606 kg to the level
        self.lot(60, self.day(1), self.bergen_store, 'OLD')
        self.lot(40, self.ahead(2), self.bergen_store, 'SOON')
        line = self.of(self.bergen, self.f2)
        self.assertEqual((line.on_hand, line.to_order.kg), (D(140), D(25)))
        # a lot that expires on the last day covered is no stock the morning after
        ReorderLevel.objects.update(level=D(10))
        self.lot(50, self.ahead(4), self.bergen_store, 'LAST')
        self.assertEqual(self.of(self.bergen, self.f2).to_order.kg, D(0))       # the 40 kg without an expiry are above it
        ReorderLevel.objects.update(level=D(41))
        self.assertEqual(self.of(self.bergen, self.f2).to_order.kg, D(1))       # and the 50 kg are not

    def test_no_amount_without_a_delivery_time(self):
        nameless = Feed.objects.create(name='No mill', code='NM', feed_type='grower')
        line = feed_plan.Line(self.bergen, nameless, self.today, D(5), True, lots=((None, D(5)),), days=(
            feed_plan.Day(self.today, D(1), D(4)), feed_plan.Day(self.ahead(1), D(6), D(-2))))
        self.assertEqual((line.to_order.kg, line.to_order.why), (None, feed_plan.NO_DELIVERY_TIME))

    def test_no_amount_past_the_day_a_batch_that_eats_on_is_counted_to(self):
        # batch B has no target: counted over 4 days, to D3, eating Grower 6 by then. An order of 3 days covers D4 too.
        line = self.of(self.tromso, self.f3)
        self.assertEqual((line.to_order.kg, line.to_order.why, line.to_order.until, line.counted_to),
                         (None, feed_plan.NOT_COUNTED, self.ahead(4), self.ahead(3)))
        # Grower 4 it ate today only; batch C eats it to its target and margin: the amount is known (33.8439 kg left)
        line = self.of(self.tromso, self.f2)
        self.assertEqual((line.counted_to, line.to_order.kg), (None, D(0)))
        # counted over one day more, it covers them: D2 12.087721, D3 13.283000, D4 14.596300 (14.641 × s³): 39.967 kg
        PlatformSettings.objects.update(feed_plan_default_days=5)
        self.assertEqual(self.of(self.tromso, self.f3).to_order.kg, D(40))

    def test_no_amount_where_a_batch_has_no_protocol(self):
        ProtocolAssignment.objects.filter(unit=self.t3).delete()
        for feed in (self.f2, self.f1):                     # it eats nothing the plan knows of: every row of its site
            line = self.of(self.tromso, feed)
            self.assertEqual((line.to_order.kg, line.to_order.why, line.counted_to), (None, feed_plan.NOT_COUNTED, self.today))
        self.assertEqual(self.of(self.bergen, self.f2).to_order.kg, D(43))        # and no row of another

    def test_a_target_the_plans_do_not_reach_is_no_end_of_eating(self):
        ProductionPlan.objects.filter(batch=self.c).update(target_weight_g=D(5000))
        PlatformSettings.objects.update(plan_horizon_days=7)
        PlatformSettings.objects.update(feed_plan_cover_days=6)                   # D2 to D7; the plans end on D6
        line = self.of(self.tromso, self.f2)
        self.assertEqual((line.counted_to, line.to_order.why), (self.ahead(6), feed_plan.NOT_COUNTED))

    def test_a_feed_nobody_eats_is_ordered_to_its_reorder_level_alone(self):
        line = self.of(self.tromso, self.f1)                                       # 10 kg on hand, no level
        self.assertEqual((line.to_order.kg, line.to_order.why), (None, feed_plan.NOT_NEEDED))
        ReorderLevel.objects.create(location=self.tromso_store, item=InventoryItem.objects.get(feed=self.f1),
                                    level=D('12.5'))
        self.assertEqual(self.of(self.tromso, self.f1).to_order.kg, D(3))

    def test_an_ordinary_farm_is_told_of_no_confidential_work_by_the_last_digits_of_a_sum(self):
        # three batches more eat Grower 6 over days that each have 28 digits (the mortality): added by day and by batch, the
        # two sums are not the same to the last digit
        for number, (count, grams) in enumerate(((1700, '61'), (900, '57.7'), (1234, '70.3'))):
            unit = make_unit(f'T-2{number}', self.t3.production_department)
            ProtocolAssignment.objects.create(protocol=FeedingProtocol.objects.get(name='Trout'), unit=unit, valid_from=self.day(10))
            self.water(unit)
            self.stock([(unit, count, grams)], self.trout)
        PlatformSettings.objects.update(feed_plan_default_days=12)
        line = self.of(self.tromso, self.f3)
        self.assertEqual(len(line.eaters), 4)
        self.assertEqual((line.hidden_kg, line.to_order.why), (D(0), ''))

    def test_the_last_digits_of_a_sum_are_no_kilo_more(self):
        line = feed_plan.Line(self.bergen, self.f2, self.today, D(10), True, lots=((None, D(10)),), cover_days=3, days=tuple(
            feed_plan.Day(self.ahead(day), kg, D(0)) for day, kg in ((0, D(5)), (1, D(0)), (2, D('5.0000000000001')))))
        self.assertEqual(line.to_order.kg, D(0))
        self.assertEqual(feed_plan.Line(self.bergen, self.f2, self.today, D(10), True, lots=((None, D(10)),), cover_days=3, days=tuple(
            feed_plan.Day(self.ahead(day), kg, D(0)) for day, kg in ((0, D(5)), (1, D(0)), (2, D('5.001'))))).to_order.kg, D(1))


class DaysLeftTests(OrderWorld, TestCase):
    def test_the_days_left_without_what_expires_stand_beside_the_first(self):
        # Bergen's Grower 4 with 30 kg more that expire tonight: 70 kg on hand last past D4 (52.756 kg eaten); without them
        # the 40 kg run out on D4, as before
        self.lot(30, self.today, self.bergen_store, 'TONIGHT')
        line = self.of(self.bergen, self.f2)
        self.assertEqual((line.runs_out, line.days_left, line.usable_runs_out, line.usable_days_left),
                         (None, None, self.ahead(4), 4))
        with override_settings(ISLANDS_MANIFEST=MANIFEST):
            for look in ('classic', 'next'):
                html = self.client.get(reverse('inventory:feed_plan'), {'ui': look}).content.decode()
                said = html if look == 'classic' else json.dumps(props_of(html, 'list-page'), ensure_ascii=False)
                self.assertIn('more than 4 days', said, look)
                self.assertIn('4 days without expiring lots', said, look)
                self.assertEqual(said.count('without expiring lots'), 1, look)      # only where some expire

    def test_where_nothing_expires_uneaten_the_two_are_one(self):
        for line in feed_plan.plan().lines:
            self.assertEqual((line.usable_runs_out, line.expires_uneaten), (line.runs_out, False), (line.site.name, line.feed.name))


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class PageTests(OrderWorld, TestCase):
    url = reverse('inventory:feed_plan')

    def cells(self, key, **query):
        props = self.client.get(self.url, {'ui': 'next', **query}).context['props']
        self.assertEqual([column['key'] for column in props['table']['columns']][-3:], ['order_by', 'order', 'status'])
        return {row['key']: row['cells'] for row in props['table']['rows']}[key]['order']

    def test_an_amount_is_never_said_without_its_words(self):
        bergen, drill = f'{self.bergen.pk}-{self.f2.pk}', reverse('inventory:feed_plan_line', args=[self.bergen.pk, self.f2.pk])
        cell = self.cells(bergen)
        self.assertEqual(cell['text'], '43\xa0kg')
        self.assertEqual(cell['sub'], [f'to cover until {shown(self.ahead(4))}', 'and 30\xa0kg on hand after it',
                                       'Orders under way are not known here.'])
        for url in (self.url, drill):
            for look in ('classic', 'next'):
                html = self.client.get(url, {'ui': look}).content.decode()
                said = html if look == 'classic' else json.dumps(props_of(html, 'list-page'), ensure_ascii=False)
                for text in (*cell['sub'], 'What the fish here eat over 3 days from the day an order placed today would arrive'):
                    self.assertIn(text, said, (url, look))
        start = self.cells(f'{self.bergen.pk}-{self.f1.pk}')
        self.assertEqual((start['text'], start['sub']), ('0\xa0kg', [
            f'an order would arrive on {shown(self.ahead(5))}, after it is last eaten here',
            f'1.5 kg too little before an order arrives ({shown(self.ahead(5))})']))
        self.assertEqual(self.cells(f'{self.tromso.pk}-{self.f2.pk}')['sub'], [f'enough on hand until {shown(self.ahead(4))}'])
        nobody = self.cells(f'{self.tromso.pk}-{self.f1.pk}')
        self.assertEqual((nobody['text'], nobody['sub']), ('–', []))

    def test_no_amount_says_why(self):
        cell = self.cells(f'{self.tromso.pk}-{self.f3.pk}')
        self.assertEqual((cell['text'], cell['sub']), ('–', [
            f'No amount: an order is to cover until {shown(self.ahead(4))}, and a batch here is counted to '
            f'{shown(self.ahead(3))} only.']))
        Feed.objects.filter(pk__in=(self.f2.pk, self.f3.pk)).update(manufacturer=None)
        self.assertEqual(self.cells(f'{self.tromso.pk}-{self.f3.pk}')['sub'], [
            'No amount without a delivery time'])
        [said] = [column['help'] for column in self.client.get(self.url, {'ui': 'next'}).context['props']['table']['columns'] if column['key'] == 'order_by']
        self.assertIn('entered on the feed’s page, Price and notes › Delivery time (days).', said)

    def test_the_days_left_and_the_delivery_time_stand_under_their_days(self):
        rows = self.client.get(self.url, {'ui': 'next'}).context['props']['table']
        self.assertEqual([column['label'] for column in rows['columns']], [
            'Feed', 'On hand', 'Need today', 'Need ahead', 'Runs out on', 'Order by', 'To order', 'Status'])
        said = {row['key']: {name: [cell['text'], *cell['sub']] for name, cell in row['cells'].items()} for row in rows['rows']}
        grower = said[f'{self.bergen.pk}-{self.f2.pk}']
        self.assertEqual((grower['feed'], grower['runs_out'], grower['order_by']), (
            ['Grower\xa04', 'Bergen', 'GR-4'],
            [shown(self.ahead(4)), '4 days left', f'Below the reorder level on {shown(self.ahead(2))}'],
            [shown(self.ahead(1)), 'Delivery time: 2 days, supplier']))
        start = said[f'{self.bergen.pk}-{self.f1.pk}']
        self.assertEqual((start['runs_out'], start['order_by']), (
            [shown(self.ahead(1)), '1 day left'], [shown(self.ahead(-5)), 'Delivery time: 5 days, this feed']))
        enough = said[f'{self.tromso.pk}-{self.f2.pk}']
        self.assertEqual((enough['runs_out'][:2], enough['order_by']), (
            ['Enough for the days planned', 'more than 3 days left'], ['–', 'Delivery time: 2 days, supplier']))
        nobody = said[f'{self.tromso.pk}-{self.f1.pk}']
        self.assertEqual((nobody['runs_out'], nobody['order_by']), (['Not needed'], ['–', 'Delivery time: 5 days, this feed']))

    def test_who_may_edit_the_feed_is_led_to_its_delivery_time(self):
        Feed.objects.filter(pk__in=(self.f1.pk, self.f2.pk, self.f3.pk)).update(manufacturer=None, lead_time_days=None)
        edit = reverse('farm:feed_edit', args=[self.f2.pk])

        def order_by(site, feed):
            self.client.force_login(get_user_model().objects.get(pk=self.user.pk))
            for look in ('classic', 'next'):
                props = self.client.get(self.url, {'ui': look}).context['props']
            cell = {row['key']: row['cells'] for row in props['table']['rows']}[f'{site.pk}-{feed.pk}']['order_by']
            return cell['text'], cell['href'], cell['sub']
        self.assertEqual(order_by(self.bergen, self.f2), ('–', None, ['Delivery time: not set']))       # no right to the feed's form
        self.user.groups.add(role('Feed editor', 'view_feed', 'change_feed'))
        self.assertEqual(order_by(self.bergen, self.f2), ('Set the delivery time', edit, ['Delivery time: not set']))
        self.assertIn(f'<a href="{edit}">Set the delivery time</a>', self.client.get(self.url, {'ui': 'classic'}).content.decode())
        form = self.client.get(edit)
        self.assertEqual(form.status_code, 200)
        self.assertEqual(form.context['form'].tab_of('lead_time_days'), 'price')                         # as the amount's words say
        self.assertEqual(dict((key, str(label)) for key, label, _names in form.context['form'].tabs)['price'], 'Price and notes')
        # nobody eats it and it has no reorder level: no date and no amount is missing, so nothing is asked for
        self.assertEqual(order_by(self.tromso, self.f1), ('–', None, ['Delivery time: not set']))
        Feed.objects.filter(pk=self.f2.pk).update(is_deleted=True)                                       # a deleted feed has no form
        self.assertEqual(order_by(self.bergen, self.f2), ('–', None, ['Delivery time: not set']))

    def test_every_figure_s_sum_is_said_by_the_name_of_its_column(self):
        for language in ('en', 'nb', 'tr'):
            props = props_of(render_next(self.client, self.url, language=language), 'list-page')
            columns = {column['key']: column for column in props['table']['columns']}
            said = {part['title']: part['text'] for part in props['how']['parts']}
            for key in ('on_hand', 'today', 'need', 'runs_out', 'order_by', 'order'):
                self.assertEqual(said[columns[key]['label']], columns[key]['help'], (language, key))

    def test_the_file_says_it_beside_every_day(self):
        rows = list(csv.DictReader(io.StringIO(self.client.get(self.url, {'format': 'csv'}).content.decode())))
        found = {(row['site'], row['feed_code']): [row[name] for name in (
            'runs_out_without_expiring_lots_on', 'order_kg', 'order_arrives_on', 'order_covers_to', 'missing_before_it_arrives_kg',
            'order_note')] for row in rows}
        day = lambda days: self.ahead(days).isoformat()   # noqa: E731
        self.assertEqual(found, {
            ('Bergen', 'GR-4'): [day(4), '43.000', day(2), day(4), '0.000', 'orders_under_way_not_known'],
            ('Bergen', 'ST-2'): [day(1), '0.000', day(5), day(7), '1.500', 'orders_under_way_not_known'],
            ('Tromso', 'GR-6'): [day(1), '', '', '', '', 'not_counted_that_far'],
            ('Tromso', 'GR-4'): ['', '0.000', day(2), day(4), '0.000', 'orders_under_way_not_known'],
            ('Tromso', 'ST-2'): ['', '', '', '', '', 'not_needed']})

    def test_the_days_an_order_covers_are_the_farms_to_set(self):
        self.user.groups.add(role('Admin of settings', 'view_platformsettings', 'change_platformsettings'))
        self.client.force_login(get_user_model().objects.get(pk=self.user.pk))
        self.assertEqual(PlatformSettings._meta.get_field('feed_plan_cover_days').default, 30)
        url = reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk])
        self.assertEqual(self.client.post(url, platform_settings_data(feed_plan_cover_days=2)).status_code, 302)
        self.assertEqual(self.of(self.bergen, self.f2).to_order.kg, D(29))
        for days in (0, 366):
            refused = self.client.post(url, platform_settings_data(feed_plan_cover_days=days))
            self.assertIn('feed_plan_cover_days', refused.context['form'].errors, days)
            with self.assertRaises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute('UPDATE platform_settings SET feed_plan_cover_days = %s', [days])


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class ConfidentialOrderTests(ConfidentialWorld, TestCase):
    """T-04 (batch C), which eats Tromso's Grower 4, is in a sealed experiment; its lead is in the team, the planner is not."""

    def setUp(self):
        super().setUp()
        PlatformSettings.objects.update(feed_plan_cover_days=3)

    def order(self, user, feed):
        self.client.force_login(user)
        rows = self.client.get(reverse('inventory:feed_plan'), {'ui': 'next'}).context['props']['table']['rows']
        cell = {row['key']: row['cells'] for row in rows}[f'{self.tromso.pk}-{feed.pk}']['order']
        return cell['text'], cell['sub']

    def test_an_outsider_reads_no_amount_where_the_work_eats_and_the_team_reads_it(self):
        self.assertEqual(self.order(self.user, self.f2), ('–', ['No amount: difference from confidential work.']))
        self.assertEqual(self.order(self.lead, self.f2), ('0\xa0kg', [f'enough on hand until {shown(self.ahead(4))}']))
        for url in (reverse('inventory:feed_plan'), self.drill):
            self.client.force_login(self.user)
            body = self.client.get(url, {'format': 'csv'}).content.decode()
            notes = {(row['order_kg'], row['order_arrives_on'], row['order_covers_to'],
                      row['missing_before_it_arrives_kg'], row['order_note'])
                     for row in csv.DictReader(io.StringIO(body)) if (row['site'], row['feed_code']) == ('Tromso', 'GR-4')}
            self.assertEqual(notes, {('', '', '', '', 'confidential_work')}, url)

    def test_a_batch_of_the_work_that_eats_nothing_is_told_by_no_word(self):
        # stocked in the work's T-07 without a protocol: the team reads that no amount can be said, the planner what they
        # read before (Tromso's Start 2, which nobody eats)
        before = self.order(self.user, self.f1)
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'eski-sifre-123')
        stock_services.record_input(boss, species=self.salmon, input_stage='smolt', origin='own_hatchery', day=self.day(2),
                                    lines=[(self.t7, 500, D(121))])
        self.assertEqual(self.order(self.user, self.f1), before)
        self.assertEqual(before, ('–', []))
        self.assertIn('No amount: an order is to cover until', self.order(self.lead, self.f1)[1][0])

    def test_what_the_persons_own_reading_leaves_open_is_said_before_the_work_is(self):
        # batch B (no target) eats on after its last day counted, with and without the work's batch: the same words
        unit = make_unit('T-08', self.t3.production_department)
        ProtocolAssignment.objects.create(protocol=FeedingProtocol.objects.get(name='Salmon'), unit=unit, valid_from=self.day(10))
        self.water(unit)
        self.stock([(unit, 100, '121')], self.salmon)
        self.assertIn('No amount: an order is to cover until', self.order(self.user, self.f2)[1][0])


class WalkTests(SimpleTestCase):
    def test_the_days_eaten_out_of_the_lots_are_the_lots_eaten_over_the_days(self):
        """On made-up lots, against the plain reading (plain_store.py `planned`), which fills the days from one lot after the other."""
        rng = random.Random('D6')
        today = date(2026, 12, 7)
        for number in range(400):
            lots = [(None if rng.random() < .25 else today + DAY * rng.randint(-4, 14), D(rng.randint(0, 900)) / 10)
                    for _lot in range(rng.randint(0, 5))]
            need = [D(rng.choice((0, rng.randint(1, 400)))) / 10 for _day in range(rng.randint(1, 15))] + [D(1)]
            level, lead, cover = rng.choice((None, D(rng.randint(1, 80)))), rng.randint(0, 6), rng.randint(1, 12)
            line = feed_plan.Line(None, Feed(lead_time_days=lead), today, sum((kg for _expiry, kg in lots), D(0)), True, level,
                                  tuple(feed_plan.Day(today + DAY * index, kg, D(0)) for index, kg in enumerate(need)),
                                  lots=tuple(lots), cover_days=cover)
            order = line.to_order
            with self.subTest(number=number, lots=lots, need=need, level=level, lead=lead, cover=cover):
                self.assertEqual((line.usable_runs_out, order.kg, order.missing_kg), planned(today, need, lots, level, lead, cover))
                self.assertEqual((order.arrives, order.until), (today + DAY * lead, today + DAY * (lead + cover - 1)))
