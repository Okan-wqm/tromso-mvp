"""Golden cards: what every card of a fixed twenty-unit farm says, on the page and the fragment, in simple, detailed and a
board's mixed mode, flipped, for a person who may read everything and for two who may not, compared with the recording in
golden_cards.json (monitoring/tests/golden.py says what is compared and how). Recorded before card templates; the
built-in templates must keep it green, value for value."""
import re
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils.timezone import now as real_now

from farm.handling.withdrawal import WithdrawalBlock
from farm.models import Batch, HealthEvent, LiceCount, Tank, Treatment
from farm.tests.helpers import stock_fish
from farm.tests.test_stock import make_unit
from monitoring.models import MonitorBoard, MonitorBoardUnit
from tasks.models import Task

from . import golden
from .golden import Normaliser, cards_say, multiset_missing
from . import TEMPLATE, MonitoringCase
from ..cards.builtin import DETAILED
from farm import withdrawal_gate

PAGE, CARDS = reverse('monitoring:monitor'), reverse('monitoring:cards')
# The units with fish the recording says grey "no recent data" for a missing or old oxygen (T-01: no water; G-03: its
# water 30 h old; G-04: never sampled): red since the owner's decision of 2026-11-23 (`GoldenFarm.setUp`).
RECORDED_GREY = frozenset({'T-01', 'G-03', 'G-04'})
# Texts the recording holds that a card no longer says by an owner's decision, not by a template: a ration without a
# measured temperature reads the temperature profile, the species' optimum or the default temperature for rations (the
# owner, 2026-12-01; farm/feeding/ration.py StandIn), so G-04's batch, never sampled, reads the default 10.0 °C, which
# its table (12–14 °C) does not hold: its card says that, and how to give it a ration, instead of this. Each
# entry: (the card, the text), and the text the card says in its place, which the test asserts (REVIEW-4 P4-5): a text is
# retired only by an owner's decision, cited here.
RETIRED = {('G-04', '<batch-6>: No temperature recorded here yet: record one.'):
           '<batch-6>: 10.0 °C, the default setting, is outside this table (12.0–14.0 °C): record a temperature, or set '
           'the species’ optimum temperature (Setup › Reference data › Species).',
           # 7-G12 (core-fixes-5, H1 of its REVIEW-1): the biomass and density a card prints are the estimate's (below)
           ('T-02', '1,020 kg · 10.2 kg/m³'): '1,170 kg · 11.7 kg/m³',
           ('T-02', 'Atlantic salmon · 12,000 fish · 1,020 kg · 10.2 kg/m³'):
           'Atlantic salmon · 12,000 fish · 1,170 kg · 11.7 kg/m³',
           ('T-02', '10.2 kg/m³ ·'): '11.7 kg/m³ ·', ('T-02', '20 %'): '23 %',         # its density · capacity line
           # a record's name writes its day as every page does, never as ISO (core.dates.day_name; 28.12.2026)
           ('G-10', '<day-1> · Observation · <iso-1>'): '<day-1> · Observation · <day-1>'}
# A note under the pointer that says more since: a harvest that was destroyed or sent to ensilage is not sold fish, so the
# economic feed conversion does not credit it (farm.feeding.read.wasted_of; farm.tests.test_feed_conversion_wasted); fish
# taken as samples are culled fish there, and are left out of the survival (farm.stock.survival).
RETITLED = {'Economic feed conversion ratio: the feed given per kg of fish kept, harvested or moved on; dead, culled and lost '
            'fish are not credited':
            'Economic feed conversion ratio: the feed given per kg of fish kept, harvested or moved on; dead, culled and lost '
            'fish, fish taken as samples too, and a harvest destroyed or sent to ensilage, are not credited'}
# Labelled figures a decision changed since the recording, each cited (a figure is changed only by an owner's decision or a
# catalogued bug, never by a template): the recorded pairs are read as the decisions say them before they are compared.
# - 7-G2 (core-fixes-4): the survival a card showed is the stay's; it is named so ("Survival here"), and the batch's since
#   its stocking ("Batch survival") is said beside it on a card of one batch. Every batch of this farm is in the unit it
#   was stocked into, so the two figures are the same here.
# - 7-G3 (core-fixes-4): a stocking's mean weight is the batch's first measured weight: "Last weighed" says the day of
#   the stocking ("as stocked <day>") where it said "as stocked" with no day.
# - 7-G12 (core-fixes-5, H1 of its REVIEW-1; the coordinator's call of 2026-12-12): density, capacity and the biomass
#   printed beside them are the estimate's where feed was credited since the measured point, and the average weight
#   beside it says it is the measured one ("85.0 g weighed <day>"). T-02, the worked example (12,000 fish weighed at
#   85.0 g 15 days ago, 10 kg a day since, within the ration), is the farm's one such unit: 1,170 kg, 11.7 kg/m³.
# Words every card that had them says differently since (1.1.2027):
# - a species has one name for a reader, its common name in English (Species.shown_name); the cards said its local one;
# - "no treatment" was untrue for who may not read a trial's: what there is to show is said, the same to everyone;
# - no value is one mark everywhere, "–" (core.tests_templates, PagePartsTests); the cards had a longer dash.
NO_VALUE = (re.compile('^—$'), '–')
REWORDED = [NO_VALUE,
            (re.compile(r'^Laks(?= ·|$)'), 'Atlantic salmon'),
            (re.compile(r'^No treatment in this unit in the last (.*)$'), r'No treatment in this unit to show from the last \1')]
AS_STOCKED = re.compile(r'as stocked <day-\d+>')
MEASURED = re.compile(r'(weighed|as stocked) <day-\d+>')
ESTIMATED_BIOMASS = {'1,020 kg': '1,170 kg'}


def decided(recorded, now):
    """The recorded pairs as the decisions above say them, sorted as a card's pairs are; `now`, what the card says now,
    gives the stocking's day the recording did not have."""
    found = []
    recorded_biomass = next((value for label, value in recorded if label == 'Biomass'), None)
    estimated = [['Biomass', ESTIMATED_BIOMASS.get(recorded_biomass)]] == [pair for pair in now if pair[0] == 'Biomass']
    for label, value in recorded:
        value = NO_VALUE[0].sub(NO_VALUE[1], value)
        if estimated and label == 'Biomass':
            found.append([label, ESTIMATED_BIOMASS[value]])
        elif estimated and label == 'Avg. weight':
            found.append([label, next((said for each, said in now if each == label and said.startswith(f'{value} ')
                                       and MEASURED.fullmatch(said[len(value) + 1:])), value)])
        elif label == 'Survival':
            found += [['Survival here', value], ['Batch survival', value]]
        elif label == 'Last weighed' and value == 'as stocked':
            found.append([label, next((said for each, said in now if each == label and AS_STOCKED.fullmatch(said)),
                                      value)])
        else:
            found.append([label, value])
    return sorted(found)


def reworded(text):
    for was, now in REWORDED:
        text = was.sub(now, text)
    return text


class GoldenFarm(MonitoringCase):
    """T-01 (no water: no recent data), T-02 (the worked example's ration) and P-01 (an empty pond in maintenance), and
    eighteen more units G-00 to G-17, each in a state of its own (below). Every value but G-17's nitrite has a limit."""

    @withdrawal_gate.opened('test fixture: withdrawal inputs written straight in the database')
    def setUp(self):
        # The clock is pinned to 18:00 UTC yesterday, so what the cards say does not depend on the time of day the suite
        # runs (second cross review, finding 10: G-03's sample, 30 h old, fell on the day before yesterday in the early
        # hours); yesterday, so no value is ever in the database server's future.
        pinned = datetime.combine(real_now().date() - timedelta(days=1), time(18), tzinfo=dt_timezone.utc)
        clock = mock.patch('django.utils.timezone.now', return_value=pinned)
        clock.start()
        self.addCleanup(clock.stop)
        # The recording characterises the cards before card templates, when a missing or old oxygen was grey "no recent
        # data"; the owner's decision of 2026-11-23 (a unit with fish whose oxygen has no fresh value is critical) is
        # held by monitoring/tests/test_silent_oxygen.py. It stands aside here for the three units recorded grey alone
        # (RECORDED_GREY: their water is read as if they held no fish, which only the silence asks), so every other card
        # is read through the production path of the decision (review 6, m3).
        from farm.models import Tank as Unit
        from farm.water import read as water_read
        real_holds = water_read.Context.holds_fish

        def holds_unless_recorded_grey(context, place, day):
            unit = place if isinstance(place, Unit) else (place.unit if place.unit_id else None)
            return real_holds(context, place, day) and (unit is None or unit.code not in RECORDED_GREY)

        silence = mock.patch.object(water_read.Context, 'holds_fish', holds_unless_recorded_grey)
        silence.start()
        self.addCleanup(silence.stop)
        super().setUp()
        self.limit('oxygen_mg_l', critical_low=6, warning_low=7)
        self.limit('ph', warning_low='6.5', warning_high='8.5')
        self.limit('co2_mg_l', warning_high=15, critical_high=20)
        self.limit('temperature_c', warning_high=15, critical_high=18)
        self.sample(self.t2, hours=1, temperature_c='13.2', oxygen_mg_l='8.1', ph='7.2')
        self.g = []
        for number in range(18):
            unit = make_unit(f'G-{number:02d}', self.hall)
            count = 120000 if number == 5 else 500 + 100 * number           # G-05 is over its capacity
            stock_fish(self.user, unit, count, str(60 + number), 5 + number, species=self.salmon, ack=number == 5)
            self.g.append(unit)
            if number != 13:                                                    # G-13 has no protocol
                self.assign(self.protocol, unit=unit)
        fresh = dict(temperature_c='13', oxygen_mg_l='9', ph='7.2')
        water = {0: fresh, 1: dict(temperature_c='13', oxygen_mg_l='5'),           # critical oxygen
                 2: dict(temperature_c='13', oxygen_mg_l='6.5'),                   # warning oxygen
                 3: None,                                                           # stale (below)
                 4: None,                                                           # never sampled
                 9: dict(temperature_c='13.1', oxygen_saturation_pct='95'),         # the saturation, not mg/L
                 12: dict(temperature_c='16', oxygen_mg_l='8.4', co2_mg_l='12'),    # a warm warning
                 17: dict(temperature_c='13', oxygen_mg_l='9', nitrite_n_mg_l='0.05'),   # no limit for the nitrite
                 }
        for number, unit in enumerate(self.g):
            values = water.get(number, fresh)
            if values:
                self.sample(unit, hours=1, **values)
        self.sample(self.g[3], hours=30, temperature_c='9.1', oxygen_mg_l='8.8')
        # G-06 tasks: one overdue, one due today
        for days in (-2, 0):
            task = Task(title='Clean the drum filter', due_date=self.today + timedelta(days=days))
            task.set_place(self.g[6])
            task.save()
        LiceCount.objects.create(unit=self.g[7], date=self.day(2), fish_counted=20, adult_females=3, mobile=8,
                                 attached=5)
        treatment = Treatment.objects.create(method='thermal', reason='sea_lice', start_date=self.day(4),
                                             end_date=self.day(3))
        treatment.units.set([self.g[8]])
        event = HealthEvent.objects.create(site=self.bergen, date=self.day(1), kind='observation')
        event.units.set([self.g[10]])
        withheld = Batch.objects.filter(movements__unit=self.g[11]).first()
        self.block = WithdrawalBlock(withheld, self.today + timedelta(days=5), False, 'Treated.', None)
        provider = mock.patch('farm.handling.withdrawal._providers',
                              [lambda units, day: {unit.pk: [self.block] for unit in units if unit.pk == self.g[11].pk}])
        provider.start()
        self.addCleanup(provider.stop)
        # a board as migration 0004 leaves one: its modes and the built-ins that draw them
        board = MonitorBoard.objects.create(name='Hall A wall', default_mode='detailed', default_template_id=DETAILED)
        for unit, mode in ((self.t1, ''), (self.t2, 'simple'), (self.g[1], ''), (self.g[6], 'simple'),
                           (self.g[7], 'detailed'), (self.g[11], '')):
            MonitorBoardUnit.objects.create(board=board, unit=unit, mode=mode, template_id=TEMPLATE.get(mode))
        self.board = board
        units = list(Tank.objects.all())
        self.norm = Normaliser(units, [batch.code for batch in Batch.objects.all()], self.today,
                               others=[(board.pk, '<board>')])

    def says(self, url, query=None):
        response = self.client.get(url, {**(query or {}), **({'full': '1'} if url == PAGE else {})})
        self.assertEqual(response.status_code, 200)
        return cards_say(response.content.decode(), self.norm)

    def scenarios(self):
        """{name: what each card of that screen says}."""
        found = {}
        found['simple'] = self.says(PAGE)
        found['detailed'] = self.says(PAGE, {'mode': 'detailed'})
        found['all-simple'] = self.says(PAGE, {'occupancy': 'all'})
        found['flipped'] = self.says(PAGE, {'flip': f'{self.t2.pk},{self.g[7].pk}'})
        found['board'] = self.says(PAGE, {'board': str(self.board.pk)})
        found['fragment-detailed'] = self.says(CARDS, {'mode': 'detailed'})
        # the Small card (recorded 2026-11-14, when it was made): every unit, the fragment, a card flipped to Detailed
        found['small'] = self.says(PAGE, {'mode': 'small', 'occupancy': 'all'})
        found['fragment-small'] = self.says(CARDS, {'mode': 'small'})
        found['small-flipped'] = self.says(PAGE, {'mode': 'small', 'flip': str(self.g[1].pk)})
        # the Big card (recorded 2026-11-16, when it was made): every unit close, and at full scale
        found['big'] = self.says(PAGE, {'mode': 'big', 'occupancy': 'all'})
        found['big-full'] = self.says(CARDS, {'mode': 'big', 'chart': 'full'})
        self.as_person('stock-only', 'view_stockoperation')
        found['stock-only-detailed'] = self.says(PAGE, {'mode': 'detailed', 'occupancy': 'all'})
        found['stock-only-small'] = self.says(PAGE, {'mode': 'small', 'occupancy': 'all'})
        self.as_person('stock-water', 'view_stockoperation', 'view_watermeasurement')
        found['stock-water-simple'] = self.says(PAGE)
        return found


class GoldenTests(GoldenFarm):
    def test_every_card_says_what_it_said_before_card_templates(self):
        found = self.scenarios()
        if golden.WRITE:
            golden.save(found)
        recorded = golden.load()
        self.assertEqual(sorted(found), sorted(recorded), 'the scenarios')
        for scenario, cards in recorded.items():
            self.assertEqual(list(found[scenario]), list(cards), f'{scenario}: the cards and their order')
            for code, was in cards.items():
                now = found[scenario][code]
                where = f'{scenario} {code}'
                with self.subTest(card=where):
                    self.assertEqual(now['state'], was['state'], f'{where}: state word')
                    self.assertEqual(now['reasons'], was['reasons'], f'{where}: reasons')
                    self.assertEqual(now['pairs'], decided(was['pairs'], now['pairs']), f'{where}: the labelled figures')
                    self.assertEqual(now['links'], was['links'], f'{where}: the links')
                    gone = multiset_missing([reworded(text) for text in was['texts']], now['texts'])
                    self.assertEqual([text for text in gone if (code, text) not in RETIRED], [],
                                     f'{where}: texts that are gone')
                    for text in gone:
                        if (code, text) in RETIRED:
                            self.assertIn(RETIRED[(code, text)], now['texts'], f'{where}: what took its place')
                    titles = [RETITLED.get(title, title) for title in was['titles']]
                    self.assertEqual(multiset_missing(titles, now['titles']), [], f'{where}: titles that are gone')

    def test_the_farm_has_every_state_a_card_can_be_in(self):
        states = {card['state'] for card in self.scenarios()['all-simple'].values()}
        self.assertEqual(states, {'Critical', 'Warning', 'No recent data', 'Not all judged', 'Note', 'OK', 'Empty'})


class NormaliserTests(SimpleTestCase):
    def test_an_age_in_seconds_or_minutes_is_one_mark_so_a_slow_run_says_the_same(self):
        """Cross review: the recording held "just now" and "10 s ago", which a slow host turns into "40 s ago"."""
        norm = Normaliser([], [], date(2026, 11, 7))
        said = {norm(f'Meter or test kit · {age}') for age in ('just now', '10 s ago', '50 s ago', '3 min ago',
                                                                 '59 min ago')}
        self.assertEqual(said, {'Meter or test kit · <recent>'})
        self.assertEqual(norm('Meter or test kit · 1 h ago'), 'Meter or test kit · 1 h ago')   # the sample's hour stays
