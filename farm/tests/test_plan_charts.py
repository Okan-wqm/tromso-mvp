"""The growth plan drawn, and a feeding table's values over the weight drawn (the owner's question of 2026-11-30: "why
are the growth, the mortality and the feed not drawn in the production plan?"; F:/dev/balik-notes/plan/production-plan/
SPEC.md decisions 5, 10, 12, 14, 17 and 18), through the real pages:

  - one source: every series of the growth plan's charts is a column of the plan's file, day for day, figure for figure,
    on the site's clock; both looks draw the same charts;
  - the measured weights with their source and sample, the target as a line, the day it is reached and today marked, the
    plan ahead drawn apart from the past;
  - the plan re-anchored at each measured point: from each weighing to the next, what the plan from that weighing says
    (`?from=`), and never from the chosen start itself;
  - the fasting days tinted, the uneaten feed between the feed given and the feed eaten;
  - the temperature's source a line each, its change marked;
  - a plan that cannot run says why in words on the charts of the days, its measured weights still drawn;
  - the page costs the same queries whatever the number of measured points (the segments' temperatures read at once);
  - a feeding table's curves are its table's rows, the entered values marked, a step where the protocol steps.

The props of the pages are kept for the browser test (frontend/test/prodrest.pages.ts), which draws them in a real
browser at 1440 and 390 px and keeps the screenshots."""
from datetime import date
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import formats

from core import chartprops
from core.island_props import keep, props_of

from ..feeding.read import tables
from ..models import HandlingPlanItem, TemperatureProfileAssignment
from ..models.site import zone_of
from ..stock import services as stock_services
from .test_production_plan import PlanTestCase

D = Decimal


def shown(day):
    return formats.date_format(day, 'DATE_FORMAT')


def figure(text):
    return float(text) if text else None


class ChartsTestCase(PlanTestCase):
    def at(self, day):
        if isinstance(day, str):
            day = date.fromisoformat(day)
        return chartprops.moment(day, zone_of(self.t1.production_department.site))

    def props(self, look='next', unit=None, batch=None, **query):
        response = self.client.get(self.growth_url(unit, batch), {**query, 'ui': look})
        self.assertEqual(response.status_code, 200)
        if look == 'next':
            return props_of(response.content.decode(), 'list-page')
        return response.context['props']

    def charts(self, **query):
        return {chart['key']: chart for chart in self.props(**query)['charts']['charts']}

    @staticmethod
    def series(chart, key):
        found = next(each for each in chart['series'] if each['key'] == key)
        return [(chart['times'][index], value) for index, value in zip(found['at'], found['values'])]

    def column(self, rows, name, first=0):
        index = rows[0].index(name)
        return [(self.at(row[0]), figure(row[index])) for row in rows[1 + first:]]


class GrowthChartsTests(ChartsTestCase):
    def test_every_series_is_a_column_of_the_file_day_for_day(self):
        # The one source: the charts draw the rows the file writes (plan_charts.days), so they cannot differ. The target
        # 63.5 g is reached on the sixth day ahead (test_production_plan: 0.8 % a day from 60.8 g).
        self.set_target('63.5')
        rows = self.file()
        charts = self.charts()
        self.assertEqual(list(charts), ['growth', 'fish', 'biomass', 'feed', 'feed-to-date', 'fcr', 'temperature'])
        for chart, series, name, first in (
                ('growth', 'plan', 'average_weight_g', 0), ('fish', 'plan', 'fish', 0),
                ('biomass', 'plan', 'biomass_kg', 0), ('feed', 'given', 'feed_kg', 1), ('feed', 'eaten', 'eaten_kg', 1),
                ('feed-to-date', 'to-date', 'feed_to_date_kg', 0), ('fcr', 'fcr', 'fcr', 0),
                ('fcr', 'fcr-given', 'fcr_on_feed_given', 0), ('temperature', 'held', 'temperature_c', 0)):
            with self.subTest(chart=chart, series=series):
                self.assertEqual(self.series(charts[chart], series), self.column(rows, name, first))
        self.assertEqual(len(rows), 1 + 1 + 6)                            # the heading, the start, six days
        # the figures are written as the table writes them: grams in g with a decimal under 100 g, kg, °C, FCR
        self.assertEqual([(charts[key]['unit'], charts[key]['pattern'], charts[key]['decimals']) for key in charts], [
            ('g', '{} g', 1), ('Fish', '{}', 0), ('kg', '{} kg', 0), ('kg', '{} kg', 2), ('kg', '{} kg', 2),
            ('FCR', '{}', 2), ('°C', '{} °C', 1)])
        # every chart of the days on the site's clock, on one time axis: from the stocking to the last day planned
        for chart in charts.values():
            self.assertEqual(chart['axis'], {'kind': 'time', 'zone': self.t1.production_department.site.timezone,
                                             'daily': True})
            self.assertEqual(chart['range'], [self.at(self.day(20)), self.at(self.day(-6))])
            self.assertEqual(chart['ahead'], self.at(self.today))
            self.assertTrue(chart['label'].endswith(f' · T-01 · {self.batch.code}'), chart['label'])

    def test_both_looks_draw_the_same_charts_and_the_classic_page_mounts_them(self):
        self.set_target('62')
        classic = self.client.get(self.growth_url(), {'ui': 'classic'})
        self.assertEqual(classic.context['props']['charts'], self.props()['charts'])
        self.assertEqual(props_of(classic.content.decode(), 'charts'), classic.context['props']['charts'])

    def test_the_measured_weights_the_target_and_its_day_and_today(self):
        # Decisions 10 and 11: the measured weights as points, how each was measured said on the pointer; the target
        # 62 g as a line and the day it is reached (the third day ahead) marked; today marked for the pointer only.
        self.set_target('62')
        growth = self.charts()['growth']
        self.assertEqual(self.series(growth, 'measured'), [(self.at(self.day(20)), 50.0), (self.at(self.day(10)), 60.0)])
        measured = next(each for each in growth['series'] if each['key'] == 'measured')
        self.assertEqual((measured['style'], measured['notes']), ('points', [
            f'Stocked {shown(self.day(20))}', f'Weighed {shown(self.day(10))}, Manual sample, 50 fish weighed, 3.00 kg']))
        self.assertEqual(growth['guides'], [{'value': 62.0, 'label': 'Target 62.0 g'}])
        self.assertEqual(growth['markers'], [
            {'at': self.at(self.today), 'label': f'Today, {shown(self.today)}', 'listed': True},
            {'at': self.at(self.day(-3)), 'label': f'Target reached on {shown(self.day(-3))}', 'listed': False}])
        self.assertEqual([(key['label'], key['colour'], key['style']) for key in growth['keys']],
                         [('Planned', 1, 'line'), ('Measured', 2, 'points')])
        said = dict(growth['said'])
        self.assertEqual(said['Target'], f'Target 62.0 g · Target reached on {shown(self.day(-3))}')
        self.assertEqual(said['Measured'], f'Stocked {shown(self.day(20))}: 50.0 g; Weighed {shown(self.day(10))}: 60.0 g')
        self.assertIn(f'Dashed: the plan ahead of today ({shown(self.today)}).', growth['caption'])
        # the fish and the biomass beside what was measured: the count, and the biomass it gives (worked out: hollow)
        charts = self.charts()
        self.assertEqual(self.series(charts['fish'], 'measured'),
                         [(self.at(self.day(20)), 10000.0), (self.at(self.day(10)), 10000.0)])
        self.assertEqual(self.series(charts['biomass'], 'measured'),
                         [(self.at(self.day(20)), 500.0), (self.at(self.day(10)), 600.0)])
        self.assertEqual(next(each['style'] for each in charts['biomass']['series'] if each['key'] == 'measured'), 'hollow')

    def test_the_fasting_days_are_tinted_and_the_uneaten_feed_lies_between_given_and_eaten(self):
        # A transport five days ahead fasts days 4 and 5 (test_production_plan): no feed, no FCR, no temperature read.
        self.set_target('63.5')
        HandlingPlanItem.objects.create(kind='transport', date=self.day(-5), unit=self.t1, batch=self.batch)
        charts = self.charts()
        span = [{'from': self.at(self.day(-4)) - 43200, 'to': self.at(self.day(-5)) + 43200, 'label': 'Fasting'}]
        for key in ('growth', 'feed', 'fcr', 'temperature'):
            self.assertEqual(charts[key]['spans'], span, key)
        for key in ('fish', 'biomass', 'feed-to-date'):
            self.assertEqual(charts[key]['spans'], [], key)
        feed = charts['feed']
        self.assertEqual(dict(self.series(feed, 'given'))[self.at(self.day(-4))], 0.0)
        self.assertIsNone(dict(self.series(charts['fcr'], 'fcr'))[self.at(self.day(-4))])
        self.assertIsNone(dict(self.series(charts['temperature'], 'held'))[self.at(self.day(-4))])
        self.assertEqual(feed['band'], {'low': 'eaten', 'high': 'given', 'colour': 3, 'label': 'Uneaten'})
        self.assertEqual([(key['label'], key['style']) for key in feed['keys']],
                         [('Feed given', 'line'), ('Eaten', 'line'), ('Uneaten', 'band')])
        self.assertIn(['Fasting', f'{shown(self.day(-4))}, {shown(self.day(-5))}'], feed['said'])

    def test_a_change_of_the_temperatures_source_is_a_line_of_its_own_and_marked(self):
        # Decisions 17 and 18: a profile in force up to tomorrow, then the unit's measured temperature held.
        profile = self.profile_through_its_pages('Hall at 12', [('0', '12'), ('1000', '12')])
        TemperatureProfileAssignment.objects.create(profile=profile, unit=self.t1, valid_from=self.day(15),
                                                    valid_until=self.day(-1))
        self.set_target('63')
        temperature = self.charts()['temperature']
        lines = {each['key']: each for each in temperature['series']}
        self.assertEqual(list(lines), [f'profile-{profile.pk}', 'held'])
        self.assertEqual([lines[key]['label'] for key in lines],
                         ['Temperature profile Hall at 12', 'Measured temperature, held'])
        self.assertEqual(dict(self.series(temperature, f'profile-{profile.pk}'))[self.at(self.day(-1))], 12.0)
        self.assertEqual(dict(self.series(temperature, 'held'))[self.at(self.day(-2))], 10.0)
        self.assertIn({'at': self.at(self.day(-2)), 'label': f'From {shown(self.day(-2))}: Measured temperature, held',
                       'listed': False}, temperature['markers'])
        self.assertEqual([(key['label'], key['colour']) for key in temperature['keys']],
                         [('Temperature profile Hall at 12', 1), ('Measured temperature, held', 2)])

    def test_charts_in_three_languages(self):
        self.set_target('62')
        for language, title, pattern in (('nb', 'Snittvekt', '{} g'), ('tr', 'Ortalama ağırlık', '{} g')):
            with self.subTest(language=language):
                from core.language import save_account_language
                save_account_language(self.user, language)
                self.client.cookies['django_language'] = language
                props = self.props()
                growth = props['charts']['charts'][0]
                self.assertEqual((growth['title'], growth['pattern'], props['charts']['locale']),
                                 (title, pattern, language))


class PlanAgainstMeasuredChartsTests(ChartsTestCase):
    """Decisions 10 and 12, drawn. Beside the base case: 5 kg fed seven days ago, a second weighing five days ago at 62 g,
    the unit's temperature profile at 10 °C (as test_production_plan.PlannedAgainstActualTests)."""

    def setUp(self):
        super().setUp()
        self.record(kilos='5', days_ago=7)
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(5), avg_weight_g=D(62))
        self.assign_profile(self.profile_through_its_pages('Hall at 10', [('0', '10'), ('1000', '10')]), unit=self.t1)
        self.recorded_back(16)

    def anchored(self, growth):
        return {key: self.series(growth, key) for key in (each['key'] for each in growth['series'])
                if key.startswith('from-')}

    def test_the_plan_is_re_anchored_at_each_measured_point_up_to_the_next(self):
        # From the weighing ten days ago (60 g) to the one five days ago, and from that one (62 g) to today: what the
        # plan from each says over those days (its file, `?from=`). From the stocking none: no protocol was assigned
        # then, so its plan has no day (test_production_plan).
        self.set_target('70')
        growth = self.charts()['growth']
        from_ten, from_five = self.file(**{'from': self.day(10).isoformat()}), self.file(**{'from': self.day(5).isoformat()})
        self.assertEqual(self.anchored(growth), {
            f'from-{self.day(10).isoformat()}': self.column(from_ten, 'average_weight_g')[:6],
            f'from-{self.day(5).isoformat()}': self.column(from_five, 'average_weight_g')[:6],
        })
        lines = [each for each in growth['series'] if each['key'].startswith('from-')]
        self.assertEqual({(each['style'], each['colour'], each['label']) for each in lines},
                         {('thin', 3, 'Plan from each measured point')})
        self.assertIn(('Plan from each measured point', 3, 'thin'),
                      [(key['label'], key['colour'], key['style']) for key in growth['keys']])
        # the plan from a weighing: no segment from its own start; its line starts there and runs past today
        chosen = self.charts(**{'from': self.day(10).isoformat()})['growth']
        self.assertEqual(list(self.anchored(chosen)), [f'from-{self.day(5).isoformat()}'])
        plan = self.series(chosen, 'plan')
        self.assertEqual(plan[0], (self.at(self.day(10)), 60.0))
        self.assertGreater(plan[-1][0], self.at(self.today))
        self.assertEqual(chosen['ahead'], self.at(self.today))

    def test_a_plan_that_cannot_run_says_why_and_still_draws_what_was_measured(self):
        # From the stocking: no protocol then, so no day is planned. The charts of the days say so; the weights measured
        # are drawn.
        props = self.props(**{'from': self.day(20).isoformat()})
        charts = {chart['key']: chart for chart in props['charts']['charts']}
        for key in ('fish', 'biomass', 'feed', 'feed-to-date', 'fcr', 'temperature'):
            self.assertEqual(charts[key]['empty'], 'No day is planned. No protocol is assigned to these fish.', key)
        for key in ('feed', 'feed-to-date', 'fcr', 'temperature'):
            self.assertFalse(chartprops.drawn(charts[key]), key)
        self.assertTrue(chartprops.drawn(charts['growth']))
        self.assertNotIn('plan', [each['key'] for each in charts['growth']['series']])
        keep('harvest-growth-plan-stopped-en', {'island': 'list-page', 'props': props})

    def test_the_pages_are_kept_for_the_browser(self):
        # The browser test (frontend/test/prodrest.pages.ts) draws these: the new look in three languages, the classic
        # look's charts island (both at 1440 and 390 px).
        self.set_target('70')
        HandlingPlanItem.objects.create(kind='transport', date=self.day(-12), unit=self.t1, batch=self.batch)
        from core.language import save_account_language
        for language in ('en', 'nb', 'tr'):
            save_account_language(self.user, language)
            self.client.cookies['django_language'] = language
            props = self.props()
            self.assertTrue(all(chartprops.drawn(chart) for chart in props['charts']['charts']))
            keep(f'harvest-growth-plan-charts-{language}', {'island': 'list-page', 'props': props})
        save_account_language(self.user, 'en')
        self.client.cookies['django_language'] = 'en'
        classic = self.client.get(self.growth_url(), {'ui': 'classic'})
        keep('harvest-growth-plan-classic-en', {'island': 'charts', 'look': 'classic',
                                                'props': props_of(classic.content.decode(), 'charts')})


class ChartsCostTests(ChartsTestCase):
    def test_the_page_costs_the_same_with_two_measured_points_and_with_six(self):
        # Each measured point is a segment of the growth chart: their temperatures are read at once, so the page does not
        # cost a query more per weighing (as farm/tests/test_production_plans_reads.py holds the page without them).
        self.set_target('70')

        def cost():
            self.client.get(self.growth_url())
            with CaptureQueriesContext(connection) as log:
                self.client.get(self.growth_url())
            return len(log)

        before = cost()
        for days_ago in (8, 6, 4, 3):
            stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(days_ago),
                                           avg_weight_g=D(60 + days_ago))
        self.assertEqual(len(self.charts()['growth']['series'][-1]['at']) > 0, True)
        self.assertEqual(cost(), before)


class ProtocolCurvesTests(ChartsTestCase):
    """Decision 14, drawn: the protocol of two bands of test_production_plan.BetweenBandsTests."""

    def two_bands(self, **rules):
        made = self.protocol_through_its_pages(name='Two bands', uneaten_pct='', rows=[
            self.band(max_weight_g='100', expected_fcr='1.00'),
            self.band(min_weight_g='100', max_weight_g='200', expected_fcr='1.50', sfr_100='2', sfr_120='2')], **rules)
        return made

    def curves(self, made, look='next'):
        response = self.client.get(reverse('farm:feedingprotocol_edit', args=[made.pk]), {'ui': look})
        if look == 'classic':
            return response
        props = props_of(response.content.decode(), 'record-form')
        blocks = [block for panel in props['panels'] for block in panel['blocks'] if block['kind'] == 'charts']
        self.assertEqual(len(blocks), 1)
        return props, blocks[0]

    def test_each_curve_is_its_tables_rows_the_entered_values_marked(self):
        made = self.two_bands()
        props, block = self.curves(made)
        used = tables([made.pk])[made.pk].used()
        charts = {chart['key']: chart for chart in block['charts']}
        self.assertEqual(list(charts), ['fcr', 'uneaten', 'sfr'])
        weights = [float(each.weight_g) for each in used]
        self.assertEqual(weights, [0.0, 50.0, 100.0, 150.0])
        anchors = [float(each.weight_g) for each in used if each.anchor]
        for key, series, value_of in (('fcr', 'fcr', lambda each: each.fcr), ('uneaten', 'uneaten', lambda each: each.uneaten_pct),
                                      ('sfr', 'sfr-0', lambda each: each.sfr[0]), ('sfr', 'sfr-1', lambda each: each.sfr[1])):
            with self.subTest(chart=key, series=series):
                chart = charts[key]
                self.assertEqual(self.series(chart, series), [(w, float(value_of(each))) for w, each in zip(weights, used)])
                self.assertEqual(self.series(chart, f'{series}-entered'),
                                 [(float(each.weight_g), float(value_of(each))) for each in used if each.anchor])
                self.assertEqual([x for x, _value in self.series(chart, f'{series}-entered')], anchors)
                self.assertEqual(chart['axis'], {'kind': 'quantity', 'unit': 'g', 'pattern': '{} g', 'decimals': 1,
                                                 'scale': 'asinh'})
                line = next(each for each in chart['series'] if each['key'] == series)
                self.assertFalse(line['step'])                                     # smooth, a new protocol's rule
        entered = next(each for each in charts['fcr']['series'] if each['key'] == 'fcr-entered')
        self.assertEqual(entered['notes'], ['0–100 g: 1.00', '100–200 g: 1.50'])
        self.assertEqual([key['label'] for key in charts['sfr']['keys']],
                         ['SFR at 10.0 °C', 'SFR at 12.0 °C', 'Entered, at the band’s anchor weight'])
        self.assertIn(['Between the bands', 'Smooth between bands'], charts['fcr']['said'])
        keep('feeding-protocol-curves-en', {'island': 'record-form', 'props': props})

    def test_a_step_rule_draws_a_step(self):
        made = self.two_bands(fcr_between='step', uneaten_between='smooth', sfr_between='step')
        _props, block = self.curves(made)
        steps = {chart['key']: {each['key']: each['step'] for each in chart['series']} for chart in block['charts']}
        self.assertEqual(steps['fcr']['fcr'], True)
        self.assertEqual(steps['uneaten']['uneaten'], False)
        self.assertEqual((steps['sfr']['sfr-0'], steps['sfr']['sfr-1']), (True, True))

    def test_the_classic_look_keeps_its_table_and_draws_no_island_in_its_dialog(self):
        # The classic look opens a protocol in a dialog (its content set as HTML, so no script of it runs): the table of
        # the values used is its view of them; no island root is left there to wait for ever.
        made = self.two_bands()
        page = self.curves(made, look='classic')
        self.assertContains(page, 'Values used over the fish’s weight')
        self.assertNotContains(page, 'data-island=')


class BatchPlanTests(ChartsTestCase):
    """The owner's request of 2026-11-30, narrowed the same day: a batch chosen, every tank it is in, each planned by its
    own protocol, and the feed it will consume up to the target by feed product, per tank and for the batch. Beside the
    base case: 4,000 of the fish moved into T-02 three days ago, T-02 fed by its own protocol of two bands at 1 % a day,
    FCR 1.00, nothing uneaten: Grower 4 under 61 g, Grower 6 from 61 g; the water there at 10 °C; target 63 g."""

    def setUp(self):
        super().setUp()
        from ..handling import check
        from ..models import Feed
        from .test_protocols import ProtocolTestCase
        day = self.day(3)
        stock_services.record_transfer(self.user, source=self.t1, batch=self.batch, day=day, legs=[(self.t2, 4000)],
                                       reason='density',
                                       handling_ack=check.assess('transport', self.t1, day, self.batch).fingerprint)
        self.grower6 = Feed.objects.create(name='Grower 6', code='GR-6', feed_type='grower', pellet_size_mm=D(6))
        two = ProtocolTestCase.make_protocol(self, name='Two feeds', bands=((0, 61, None), (61, None, None)),
                                             columns=('10', '12'), sfr=(('1.00', '1.00'), ('1.00', '1.00')),
                                             between='step')
        two.bands.filter(min_weight_g=61).update(feed=self.grower6)
        ProtocolTestCase.assign(self, two, unit=self.t2, days_ago=15)
        ProtocolTestCase.water(self, '10', unit=self.t2)
        self.set_target('63')

    def page(self, look='next', **query):
        response = self.client.get(reverse('farm:batch_plan'), {**query, 'ui': look})
        self.assertEqual(response.status_code, 200)
        return response

    def props(self, **query):
        return props_of(self.page(**query).content.decode(), 'list-page')

    def test_every_tank_the_batch_is_in_with_its_own_plan_target_day_and_links(self):
        from ..harvest import forecast
        props = self.props(batch=self.batch.pk)
        rows = props['table']['rows']
        self.assertEqual([row['cells']['unit']['text'] for row in rows], ['T-01', 'T-02'])
        for row, unit in zip(rows, (self.t1, self.t2)):
            with self.subTest(unit=unit.code):
                planned = forecast.plan_of(type(unit).objects.select_related('production_department__site')
                                           .get(pk=unit.pk), self.batch.pk).forecast
                self.assertTrue(planned.reached)
                self.assertEqual(row['cells']['reached']['text'], shown(planned.day))
                self.assertEqual(row['cells']['fish']['text'], {'T-01': '6,000', 'T-02': '4,000'}[unit.code])
                hrefs = [action['href'] for action in row['actions']]
                self.assertEqual(hrefs[0], self.growth_url(unit))
                self.assertTrue(hrefs[1].startswith(reverse('farm:handlingplanitem_create')), hrefs)
                self.assertIn(f'date={planned.day.isoformat()}', hrefs[1])
        # T-02: 60 g × 1.01⁵ = 63.06 g on the fifth day ahead
        self.assertEqual(rows[1]['cells']['reached']['text'], shown(self.day(-5)))
        self.assertIn('Target 63.0 g: reached in 2 of 2 units', ' '.join(props['lines']))

    def test_the_feed_to_the_target_by_feed_product_per_tank_and_for_the_batch(self):
        # From each unit's file: a day's feed is the band's at the weight the fish start the day with (the row before).
        files = {unit.code: self.file(unit) for unit in (self.t1, self.t2)}
        expected = {'Grower 4': D(0), 'Grower 6': D(0)}
        for code, rows in files.items():
            body = rows[1:]
            for before, row in zip(body, body[1:]):
                feed = 'Grower 6' if code == 'T-02' and D(before[1]) >= 61 else 'Grower 4'
                expected[feed] += D(row[4])
        self.assertTrue(expected['Grower 6'] > 0)
        props = self.props(batch=self.batch.pk)
        section = next(each for each in props['sections'] if each['key'] == 'feeds')
        said = {row['cells']['feed']['text']: D(row['cells']['kg']['text'].removesuffix(' kg').replace(',', ''))
                for row in section['rows']}
        self.assertEqual(list(said), list(expected))
        for name, kilos in expected.items():         # the file rounds each day to the gram, the page the sum: 0.01 kg
            self.assertLessEqual(abs(said[name] - kilos), D('0.01'), name)
        t2 = props['table']['rows'][1]['cells']['feed']
        self.assertEqual([line.split(':')[0] for line in t2['sub']], ['Grower 4', 'Grower 6'])
        # the batch's feed a day by feed, and to date, drawn: the sums of the units' days
        charts = {chart['key']: chart for chart in props['charts']['charts']}
        self.assertEqual(sorted(charts), sorted(['units', 'batch-feed', 'batch-feed-to-date',
                                                 f'growth-{self.t1.pk}', f'growth-{self.t2.pk}']))
        by_feed = {each['label']: sum(D(str(value)) for value in each['values']) for each in charts['batch-feed']['series']}
        self.assertEqual(list(by_feed), list(expected))
        for name, kilos in expected.items():
            self.assertLessEqual(abs(by_feed[name] - kilos), D('0.01'), name)
        self.assertAlmostEqual(self.series(charts['batch-feed-to-date'], 'to-date')[-1][1],
                               float(sum(expected.values())), delta=0.01)
        # every unit's average weight on one chart, each its file's column
        for unit in (self.t1, self.t2):
            self.assertEqual(self.series(charts['units'], f'unit-{unit.pk}'),
                             self.column(files[unit.code], 'average_weight_g'))
        self.assertEqual(charts['units']['guides'], [{'value': 63.0, 'label': 'Target 63.0 g'}])

    def test_no_batch_chosen_says_choose_and_both_looks_say_the_same(self):
        from core.pagesays import unsaid
        empty = self.props()
        self.assertEqual((empty['empty']['title'], empty['table']['rows']), ('Choose a batch', []))
        self.assertNotIn('charts', empty)
        keep('harvest-batch-plan-empty-en', {'island': 'list-page', 'props': empty})
        self.assertEqual(self.props(batch='nonsense')['empty']['title'], 'Choose a batch')
        from core.testing import one_moment
        with one_moment():                    # the two looks rendered on one moment (core.pagesays.clock_held)
            old = self.page('classic', batch=self.batch.pk).content.decode().replace('ui%3Dclassic', 'ui%3Dnext') \
                .replace('ui=classic', 'ui=next')
            new = self.page(batch=self.batch.pk).content.decode()
            self.assertEqual(unsaid(old, props_of(new, 'list-page'), new_html=new), [])

    def test_the_page_costs_the_same_with_two_tanks_and_with_three(self):
        def cost():
            query = {'batch': self.batch.pk}
            self.client.get(reverse('farm:batch_plan'), query)
            with CaptureQueriesContext(connection) as log:
                self.client.get(reverse('farm:batch_plan'), query)
            return len(log)

        before = cost()
        from ..handling import check
        from .test_stock import make_unit
        t3 = make_unit('T-03', self.t1.production_department)
        stock_services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(2), legs=[(t3, 1000)],
                                       reason='density',
                                       handling_ack=check.assess('transport', self.t1, self.day(2), self.batch).fingerprint)
        self.assertEqual(len(self.props(batch=self.batch.pk)['table']['rows']), 3)
        self.assertEqual(cost(), before)

    def test_the_production_plans_list_filters_by_unit_and_by_batch_in_the_address(self):
        url = reverse('farm:productionplan_list')
        plan_url = f"{reverse('farm:batch_plan')}?batch={self.batch.pk}"
        new = props_of(self.client.get(url, {'unit': str(self.t2.pk), 'ui': 'next'}).content.decode(), 'list-page')
        self.assertEqual([row['cells']['unit']['text'] for row in new['table']['rows']], ['T-02'])
        filters = {each['name']: each['value'] for each in new['toolbar']['filters']}
        self.assertEqual((filters['unit'], filters['batch']), (str(self.t2.pk), ''))
        self.assertIn(plan_url, [action['href'] for action in new['table']['rows'][0]['actions']])
        classic = self.client.get(url, {'unit': str(self.t2.pk), 'ui': 'classic'})
        self.assertEqual([row['unit'].code for row in classic.context['objects']], ['T-02'])
        self.assertContains(classic, plan_url)
        by_batch = props_of(self.client.get(url, {'batch': str(self.batch.pk), 'ui': 'next'}).content.decode(),
                            'list-page')
        self.assertEqual(len(by_batch['table']['rows']), 2)
        stale = props_of(self.client.get(url, {'unit': 'nonsense', 'ui': 'next'}).content.decode(), 'list-page')
        self.assertEqual({each['name']: each['value'] for each in stale['toolbar']['filters']}['unit'], '')

    def test_the_pages_are_kept_for_the_browser(self):
        from core.language import save_account_language
        for language in ('en', 'nb', 'tr'):
            save_account_language(self.user, language)
            self.client.cookies['django_language'] = language
            keep(f'harvest-batch-plan-{language}', {'island': 'list-page', 'props': self.props(batch=self.batch.pk)})
        save_account_language(self.user, 'en')
        self.client.cookies['django_language'] = 'en'
        classic = self.page('classic', batch=self.batch.pk).content.decode()
        keep('harvest-batch-plan-classic-en', {'island': 'charts', 'look': 'classic', 'props': props_of(classic, 'charts')})
