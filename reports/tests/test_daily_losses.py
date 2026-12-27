"""LAW-1 step 3: the monthly report from January 2027 (Mattilsynet, "Nye krav til rapportering av tap i oppdrett fra januar
2027", reviewed 09.11.2026): per day, unit and cohort the fish and the losses, each loss under the authority's category of its
recorded cause. The figures below are counted by hand; the random histories hold every day against the ledger's own reading
of that day (farm.stock.read.stock_on), and every loss against the lines a person recorded."""
import random
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from farm.models import StockMovement
from farm.stock import read, services as stock_services
from farm.tests.helpers import make_species

from .. import compute, services
from ..compute import stock
from ..models import LossCategory, LossPlacement, OpenQuestion, Report
from ..periods import MONTH, Period
from .helpers import ReportTestCase, previewed

DECEMBER, JANUARY = Period(MONTH, date(2026, 12, 1)), Period(MONTH, date(2027, 1, 1))


def jan(number):
    return date(2027, 1, number)


def categories():
    return {str(category): str(category.pk) for category in LossCategory.objects.all()}


class JanuaryTestCase(ReportTestCase):
    NOW = datetime(2027, 2, 3, 12, 0, tzinfo=dt_timezone.utc)

    def stocked(self, unit, count, weight, on, year_class=2026, **fields):
        operation = stock_services.record_input(
            self.user, species=fields.pop('species', self.salmon), input_stage='smolt', origin='own_hatchery', day=on,
            lines=[(unit, count, Decimal(weight))], year_class=year_class, **fields)
        return operation.movements.get().batch

    def die(self, batch, count, on, cause, unit=None, **fields):
        return stock_services.record_mortality(self.user, unit=unit or self.m1, batch=batch, day=on, count=count,
                                               cause=cause, **fields)

    def cull(self, batch, count, on, reason, unit=None, **fields):
        return stock_services.record_cull(self.user, unit=unit or self.m1, batch=batch, day=on, count=count,
                                          reason=reason, **fields)

    def january(self, site=None, period=JANUARY):
        """The report as computed now: one draft per site and month, computed again when the records changed."""
        site = site or self.sea
        kept = Report.objects.filter(kind=Report.Kind.BIOMASS, site=site, period_start=period.start).first()
        return compute.compute(kept or self.report(Report.Kind.BIOMASS, period, site=site))

    def cohorts(self, result, on, unit=None):
        """{cohort: its row} of a unit on a day; {} when the unit is not in the day."""
        held = result.content['days'].get(on.isoformat(), {'units': {}})['units'].get(str((unit or self.m1).pk))
        return held['cohorts'] if held else {}


class ByHandTests(JanuaryTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stocked(self.m1, 1000, '500', date(2026, 12, 20))

    def test_every_day_has_its_fish_its_weight_and_its_losses_by_category(self):
        self.die(self.batch, 10, jan(5), 'infection')
        self.die(self.batch, 4, jan(5), 'oxygen')
        self.die(self.batch, 1, jan(5), 'temperature')                         # with the oxygen's: one category
        self.cull(self.batch, 20, jan(5), 'infection_control')
        stock_services.record_escape(self.user, unit=self.m1, batch=self.batch, day=jan(9), count=65, cause='A torn net')
        stock_services.record_weighing(self.user, unit=self.m1, batch=self.batch, day=jan(20), avg_weight_g=Decimal('612.5'))
        result = self.january()
        self.assertEqual(result.problems, [])
        self.assertEqual(list(result.content['days']), [jan(number).isoformat() for number in range(1, 32)])
        key = categories()
        same = {'species': 'SAL', 'year_class': 2026, 'method': 'book'}
        self.assertEqual(self.cohorts(result, jan(4)), {'SAL 2026': {**same, 'fish': 1000, 'avg_weight_g': 500}})
        self.assertEqual(self.cohorts(result, jan(5)), {'SAL 2026': {**same, 'fish': 965, 'avg_weight_g': 500, 'lost': {
            key['Dødelighet: Infeksjonssykdommer']: 10, key['Dødelighet: Miljøforhold']: 5,
            key['Avliving: Smitteforebygging']: 20}}})
        self.assertEqual(self.cohorts(result, jan(9)), {'SAL 2026': {**same, 'fish': 900, 'avg_weight_g': 500, 'lost': {
            key['Rømming']: 65}}})
        self.assertEqual(self.cohorts(result, jan(19))['SAL 2026']['avg_weight_g'], 500)
        self.assertEqual(self.cohorts(result, jan(20))['SAL 2026']['avg_weight_g'], 613)        # whole grams, half up
        self.assertEqual(result.content['categories'][key['Rømming']], {'category': 'Rømming', 'official_code': None})
        self.assertEqual(result.questions, [])
        # the month's stock, harvest and feed stay as the form before gave them; its losses are the days'
        row, = result.content['units'].values()
        self.assertNotIn('losses', row)
        self.assertEqual([(item['fish'], item['biomass_kg']) for item in row['stock']], [(900, '551.3')])
        self.assertIn('Dødelighet: Infeksjonssykdommer', ' '.join(result.warnings))             # no code entered yet

    def test_a_cause_without_a_category_keeps_the_report_from_being_ready_and_is_never_guessed(self):
        self.die(self.batch, 7, jan(12), 'unknown')
        self.die(self.batch, 2, jan(13), 'unknown')
        self.die(self.batch, 3, jan(13), 'stress')
        result = self.january()
        self.assertEqual(self.cohorts(result, jan(13))['SAL 2026']['unplaced'], {'mortality unknown': 2, 'mortality stress': 3})
        self.assertEqual(sorted(result.problems), [
            'Lost in 1 (12.01.2027, 13.01.2027): 9 fish with the cause “Died: Unknown”, which has no category of the '
            'authority. Give the cause its category under Reports › Causes of loss, or correct the records.',
            'Lost in 1 (13.01.2027): 3 fish with the cause “Died: Stress”, which has no category of the authority. Give the '
            'cause its category under Reports › Causes of loss, or correct the records.'])
        # once a person has placed them, the same records are reported there, and the report is ready
        other = LossCategory.objects.get(kind='mortality', name='Andre årsaker')
        LossPlacement.objects.filter(kind='mortality', cause__in=('unknown', 'stress')).update(category=other)
        result = self.january()
        self.assertEqual(result.problems, [])
        self.assertEqual(self.cohorts(result, jan(13))['SAL 2026']['lost'], {str(other.pk): 5})

    def test_a_count_adjustment_is_in_the_days_fish_and_in_no_loss(self):
        for on, delta in ((jan(7), -20), (jan(8), 5)):
            stock_services.record_count_correction(self.user, unit=self.m1, batch=self.batch, day=on, count_delta=delta,
                                                   reason='Counted at the vaccination')
        result = self.january()
        self.assertEqual(result.problems, [])
        rows = [self.cohorts(result, jan(number))['SAL 2026'] for number in (6, 7, 8)]
        self.assertEqual([(row['fish'], row.get('adjusted'), 'lost' in row) for row in rows],
                         [(1000, None, False), (980, -20, False), (985, 5, False)])
        self.assertEqual(result.questions, ['T2'])                             # confirmed by hand before it is recorded
        self.assertTrue(any(warning.startswith('Count adjustments are in the days’ fish') for warning in result.warnings))
        with self.subTest('the authority answers: missing fish are a loss of a category; fish found never are'):
            other = LossCategory.objects.get(kind='mortality', name='Andre årsaker')
            LossPlacement.objects.filter(kind='adjustment', cause='count_correction').update(category=other)
            result = self.january()
            self.assertEqual(self.cohorts(result, jan(7))['SAL 2026']['lost'], {str(other.pk): 20})
            self.assertEqual(self.cohorts(result, jan(8))['SAL 2026']['adjusted'], 5)

    def test_batches_of_one_species_and_year_class_are_one_cohort(self):
        self.stocked(self.m1, 500, '800', jan(3))
        self.stocked(self.m1, 100, '520', jan(3), year_class=2025, size_mix_ack=True)
        found = self.cohorts(self.january(), jan(3))
        self.assertEqual({key: (row['fish'], row['avg_weight_g']) for key, row in found.items()},
                         {'SAL 2026': (1500, 600), 'SAL 2025': (100, 520)})        # (1000 × 500 + 500 × 800) ÷ 1500

    def test_a_unit_emptied_on_a_day_is_in_that_day_without_fish_and_in_no_later_one(self):
        self.die(self.batch, 1000, jan(15), 'infection')
        result = self.january()
        self.assertEqual({name: value for name, value in self.cohorts(result, jan(15))['SAL 2026'].items() if name != 'lost'},
                         {'species': 'SAL', 'year_class': 2026, 'fish': 0, 'avg_weight_g': 0})
        self.assertEqual(self.cohorts(result, jan(16)), {})
        self.assertNotIn(jan(16).isoformat(), result.content['days'])
        self.assertEqual(result.content['fallow_since'], '2027-01-15')

    def test_cleaner_fish_have_their_own_report(self):
        lump = make_species('LUM', 'Lumpfish', 'Cyclopterus lumpus', official_code='LUM', cleaner_fish_type='lumpfish')
        fish = self.stocked(self.m1, 300, '40', jan(2), species=lump, provenance='farmed')
        self.cull(fish, 30, jan(6), 'sick')
        result = self.january()
        self.assertEqual(result.problems, [])
        self.assertEqual(set(self.cohorts(result, jan(6))), {'SAL 2026'})
        self.assertNotIn('lost', self.cohorts(result, jan(6))['SAL 2026'])

    def test_a_weight_nobody_has_measured_for_a_month_is_said_once(self):
        result = self.january()                                               # weighed at the stocking, 20.12: 30 days
        self.assertEqual([self.cohorts(result, jan(number))['SAL 2026']['method'] for number in (19, 20)],
                         ['book', 'book_stale'])
        self.assertEqual([warning for warning in result.warnings if warning.startswith('Days of the month')], [
            f'Days of the month with an old average weight of {self.batch.code} in unit 1: 12. It was last measured on '
            f'20.12.2026 and cannot be projected from its feeding.'])

    def test_a_month_that_is_not_over_is_not_ready(self):
        february = Period(MONTH, date(2027, 2, 1))
        result = self.january(period=february)
        self.assertEqual(list(result.content['days']), ['2027-02-01', '2027-02-02', '2027-02-03'])
        self.assertIn('The month is not over: the days after 03.02.2027 are not in the report yet.', result.problems)


class EarlierPeriodsTests(JanuaryTestCase):
    def test_december_2026_keeps_the_form_it_had_and_a_filed_one_stays_as_filed(self):
        batch = self.stocked(self.m1, 1000, '500', date(2026, 12, 2))
        self.die(batch, 10, date(2026, 12, 5), 'unknown')
        self.cull(batch, 3, date(2026, 12, 6), 'sampling')
        report = self.report(Report.Kind.BIOMASS, DECEMBER, site=self.sea)
        result = compute.compute(report)
        self.assertEqual(result.problems, [])                                  # no category is asked before January
        self.assertNotIn('days', result.content)
        row, = result.content['units'].values()
        self.assertEqual([(loss['cause'], loss['fish']) for loss in row['losses']], [('dead', 10), ('dead', 3)])
        services.submit(self.user, report, submitted_at=timezone.now(), channel='altinn', reference='AR-1',
                        version=report.version, content_sha256=previewed(report))
        report.refresh_from_db()
        frozen = report.snapshot.content
        LossPlacement.objects.filter(kind='mortality', cause='unknown').update(
            category=LossCategory.objects.get(kind='mortality', name='Andre årsaker'))
        found = services.differences(report)
        self.assertEqual((found['figures'], found['identity'], found['sources']), ([], [], []))
        self.assertEqual(frozen, result.content)


class PagesAndFilesTests(JanuaryTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stocked(self.m1, 1000, '500', date(2026, 12, 20))
        self.die(self.batch, 10, jan(5), 'infection')
        self.die(self.batch, 7, jan(12), 'stress')
        stock_services.record_count_correction(self.user, unit=self.m1, batch=self.batch, day=jan(8), count_delta=-20,
                                               reason='Counted')
        self.kept = self.report(Report.Kind.BIOMASS, JANUARY, site=self.sea)

    def test_the_page_and_the_print_page_show_the_days_in_both_looks(self):
        for look in ('classic', 'next'):
            for page in ('report_detail', 'report_print'):
                shown = self.client.get(reverse(f'reports:{page}', args=[self.kept.pk]), {'ui': look})
                for text in ('Losses of the month by the authority’s category', 'Dødelighet: Infeksjonssykdommer',
                             'Died: Stress', '05.01.2027', '31.01.2027', 'Count adjusted: -20', 'Last weighing, none recent'):
                    self.assertContains(shown, text, msg_prefix=f'{look} {page}')
                self.assertNotContains(shown, '(unnamed figure)')

    def test_the_csv_names_every_figure_as_the_authority_does(self):
        LossCategory.objects.filter(kind='mortality', name='Infeksjonssykdommer').update(official_code='X1')
        text = self.client.get(reverse('reports:report_export', args=[self.kept.pk, 'csv'])).content.decode()
        for line in ('tap,[0].dato,2027-01-05', 'tap,[0].tapPerEnhet[0].enhetId,1',
                     'tap,[0].tapPerEnhet[0].tapPerKohort[0].kohort.fiskeart,SAL',
                     'tap,[0].tapPerEnhet[0].tapPerKohort[0].kohort.aarsklasse,2026',
                     'tap,[0].tapPerEnhet[0].tapPerKohort[0].tap[0].tapskategoriKode,X1',
                     'tap,[0].tapPerEnhet[0].tapPerKohort[0].tap[0].antall,10',
                     'beholdning,[4].dato,2027-01-05', 'beholdning,[4].beholdningPerEnhet[0].enhetId,1',
                     'beholdning,[4].beholdningPerEnhet[0].beholdningPerKohort[0].utgaaendeBeholdning,990',
                     'beholdning,[4].beholdningPerEnhet[0].beholdningPerKohort[0].snittvekt,500'):
            self.assertIn(line + '\n', text)
        self.assertNotIn('\ndays,', text)
        # no file is offered as the interface's: it would be refused (its codes are behind a login)
        self.assertEqual(self.client.get(reverse('reports:report_export', args=[self.kept.pk, 'json'])).status_code, 404)

    def test_it_is_filed_only_when_every_loss_is_placed_and_the_open_question_is_confirmed(self):
        def file(**fields):
            self.kept.refresh_from_db()
            return services.submit(self.user, self.kept, submitted_at=timezone.now(), channel='altinn', reference='AR-1',
                                   version=self.kept.version, content_sha256=previewed(self.kept), **fields)
        with self.assertRaises(ValidationError) as caught:
            file()
        self.assertIn('Died: Stress', str(caught.exception))
        row = LossPlacement.objects.get(kind='mortality', cause='stress')
        LossPlacement.objects.filter(pk=row.pk).update(category=LossCategory.objects.get(kind='mortality', name='Miljøforhold'))
        with self.assertRaises(ValidationError) as caught:
            file()
        self.assertIn('acknowledged', caught.exception.message_dict)
        file(acknowledged=['T2'])
        self.kept.refresh_from_db()
        self.assertEqual(services.differences(self.kept)['figures'], [])
        # another category later: the page says a setting changed, by its name, and nothing filed moves
        frozen = self.kept.snapshot.content
        LossPlacement.objects.filter(pk=row.pk).update(category=LossCategory.objects.get(kind='mortality', name='Andre årsaker'))
        found = services.differences(self.kept)
        self.assertTrue(found['rule_changed'])
        named = set(found['labels'].values())
        self.assertIn('12.01.2027 · Unit 1 · SAL 2026 · Lost · Dødelighet: Miljøforhold', named)
        self.assertIn('12.01.2027 · Unit 1 · SAL 2026 · Lost · Dødelighet: Andre årsaker', named)
        self.assertFalse([words for words in named if 'unnamed' in words])
        self.kept.snapshot.refresh_from_db()
        self.assertEqual(self.kept.snapshot.content, frozen)
        self.assertContains(self.client.get(reverse('reports:report_detail', args=[self.kept.pk])),
                            'the figures differ because a setting or a rule they are computed by changed')

    def test_the_questions_the_new_form_leaves_open_are_in_the_register(self):
        self.assertEqual(set(OpenQuestion.objects.filter(code__startswith='T').values_list('code', 'status')),
                         {(f'T{number}', 'open') for number in range(1, 7)})


class RandomHistoryTests(JanuaryTestCase):
    """Histories nobody thought of: stocking, deaths, culls, moves, escapes, recounts, weighings and voids on random days of
    December and January, two units of one site and one of another."""

    def history(self, seed, steps=45):
        rng = random.Random(seed)
        units = [self.k1, self.k2, self.m1]
        batches = [self.stocked(unit, rng.randint(400, 3000), str(rng.randint(80, 120)), date(2026, 12, rng.randint(5, 25)),
                                year_class=rng.choice((2025, 2026)), ack=True, size_mix_ack=True) for unit in units]
        done = []
        for _step in range(steps):
            unit, batch = rng.choice(units), rng.choice(batches)
            on = date(2026, 12, 26) + timedelta(days=rng.randint(0, 36))
            fish = rng.randint(1, 60)
            act = rng.choice(('die', 'die', 'die', 'cull', 'cull', 'move', 'escape', 'recount', 'weigh', 'void', 'empty'))
            try:
                if act == 'die':
                    done.append(self.die(batch, fish, on, rng.choice(('infection', 'oxygen', 'unknown', 'injury')), unit))
                elif act == 'cull':
                    done.append(self.cull(batch, fish, on, rng.choice(('sampling', 'grading', 'injured')), unit))
                elif act == 'move':
                    other = rng.choice([each for each in units if each != unit])
                    done.append(stock_services.record_transfer(self.user, source=unit, batch=batch, day=on,
                                                               legs=[(other, fish * 5)], reason='density', ack=True,
                                                               size_mix_ack=True))
                elif act == 'escape':
                    done.append(stock_services.record_escape(self.user, unit=unit, batch=batch, day=on, count=fish,
                                                             cause='A hole'))
                elif act == 'recount':
                    done.append(stock_services.record_count_correction(
                        self.user, unit=unit, batch=batch, day=on, count_delta=rng.choice((-1, 1)) * fish, reason='Counted',
                        ack=True, size_mix_ack=True, large_count_ack=True))
                elif act == 'weigh':
                    done.append(stock_services.record_weighing(self.user, unit=unit, batch=batch, day=on,
                                                               avg_weight_g=Decimal(rng.randint(800, 1500)) / 10))
                elif act == 'void' and done:
                    stock_services.void(self.user, done.pop(rng.randrange(len(done))), 'Recorded twice', ack=True,
                                        size_mix_ack=True)
                elif act == 'empty' and on > jan(20):
                    held = {share.batch.pk: share.count for share in read.stock_on([unit], on)[unit.pk].shares}
                    done.append(self.die(batch, held[batch.pk], on, 'infection', unit))
            except (ValidationError, KeyError):
                continue                    # the book of that day does not allow it: not a history
        return units

    def test_every_day_is_the_ledgers_day_and_every_fish_lost_is_there_once(self):
        for seed in (1, 2, 3, 4):
            with self.subTest(seed=seed):
                self.history(seed)
                recorded = 0
                for site, units in ((self.hatchery, [self.k1, self.k2]), (self.sea, [self.m1])):
                    result = self.january(site=site)
                    days = stock.each_day(stock.site_units(site), JANUARY.start - timedelta(days=1), JANUARY.end)
                    for number in range(32):
                        on = JANUARY.start + timedelta(days=number - 1)
                        booked = read.stock_on(units, on)
                        self.assertEqual({unit_id: {share.batch.pk: (share.count, share.grams, share.since, share.last_weighed)
                                                    for share in shares} for unit_id, shares in days[on].items()},
                                         {unit_id: {share.batch.pk: (share.count, share.grams, share.since, share.last_weighed)
                                                    for share in found.shares} for unit_id, found in booked.items()}, on)
                        if on < JANUARY.start:
                            continue
                        shown = {}
                        for unit in units:
                            for row in self.cohorts(result, on, unit).values():
                                shown[unit.pk] = shown.get(unit.pk, 0) + row['fish']
                                recorded += sum(row.get('lost', {}).values()) + sum(row.get('unplaced', {}).values())
                        self.assertEqual({key: fish for key, fish in shown.items() if fish},
                                         {key: found.count for key, found in booked.items()}, on)
                    # the last day's fish and weight are the month-end stock's
                    for unit in units:
                        end = self.cohorts(result, JANUARY.end, unit)
                        month = result.content['units'].get(str(unit.pk), {'stock': []})['stock']
                        self.assertEqual(sum(row['fish'] for row in end.values()), sum(row['fish'] for row in month))
                        self.assertAlmostEqual(sum(row['fish'] * row['avg_weight_g'] for row in end.values()) / 1000,
                                               float(sum(Decimal(row['biomass_kg']) for row in month)),
                                               delta=1 + sum(row['fish'] for row in end.values()) * 0.0005)
                lines = StockMovement.objects.filter(operation__is_deleted=False, operation__date__range=(
                    JANUARY.start, JANUARY.end))
                lost = lines.filter(kind__in=('mortality', 'cull')) | lines.filter(kind='adjustment', reason='escape')
                self.assertEqual(recorded, -sum(lost.values_list('count_delta', flat=True)))
                self.assertGreater(recorded, 0)
