"""A unit's own feeding dialogs, Record meal and Record feeding, and two people (the suggestions, C2): what is recorded of its fish
on the day stands beside the amount, and what somebody recorded or voided after the dialog was opened is asked about, as a
round's row asks it (farm.feeding.services._not_as_shown), so that one meal is not entered by both. Posted through the pages as
the browser sends them."""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.test import Client

from core.crud import DRAFT
from core.models import AuditLog

from ..feeding import services
from ..models import FeedingRecord, FeedSuitability
from ..models.feeding import FeedTarget
from ..stock import services as stock_services
from .helpers import role
from .test_feeding_round import RoundCase

D = Decimal
PRODUCTION, CLEANER = FeedTarget.PRODUCTION, FeedTarget.CLEANER_FISH


class DialogCase(RoundCase):
    def opened(self, unit=None, query='', client=None):
        page = (client or self.client).get(self.url(unit) + query)
        self.assertEqual(page.status_code, 200)
        return page

    def url(self, unit=None):
        return f'/operations/units/{(unit or self.t1).pk}/feeding/?unit={(unit or self.t1).pk}'

    @staticmethod
    def sent(page, **typed):
        """What the dialog sends: each of its fields as it is drawn, a box only when it is ticked, and what was typed."""
        form, text = page.context['form'], lambda value: '' if value is None else (
            value.isoformat() if isinstance(value, date) else str(value))
        return {**{field.html_name: text(field.value()) for field in form if field.name not in (*form.ack_fields, 'withdrawal_ack')},
                **{name: str(getattr(value, 'pk', value)) for name, value in typed.items()}}

    def post(self, data, unit=None, query='', client=None):
        return (client or self.client).post(self.url(unit) + query, data)

    def asked(self, answer, recorded):
        """The questions of a dialog that was refused for nothing else, with nothing written."""
        self.assertEqual((answer.status_code, FeedingRecord.objects.count()), (422, recorded), getattr(answer, 'url', ''))
        self.assertEqual(list(answer.context['form'].errors), ['unusual_ack'])
        return list(answer.context['form'].errors['unusual_ack'])

    def taken(self, data, **kwargs):
        """That it is recorded, asked nothing; and undone."""
        with transaction.atomic():
            self.assertEqual(self.post(data, **kwargs).status_code, 302)
            transaction.set_rollback(True)

    def ticked(self, answer):
        return {'unusual_ack': answer.context['form'].fields['unusual_ack'].widget.fingerprint}

    def amount_says(self, page):
        form = page.context['form']
        self.assertContains(page, 'As given, to the gram', status_code=page.status_code)
        return str(form['amount_kg'].help_text).removeprefix('As given, to the gram (0.035 for 35 g).').strip()

    def by_kari(self, kilos, days_ago=0, unit=None, **fields):
        return services.record_feeding(self.other, **{'unit': unit or self.t1, 'day': self.day(days_ago), 'feed': self.feed,
                                                      'amount_kg': D(kilos), **fields})


class TwoPeopleTests(DialogCase):
    def test_two_people_record_the_same_meal(self):
        """Both pressed Record meal at 07:40. The second is asked; told that it was another meal, it is recorded, and the log says so."""
        self.ration()
        kari = Client()
        kari.force_login(self.other)
        hers, mine = self.opened(query='&meal=next', client=kari), self.opened(query='&meal=next')
        self.assertEqual((mine.context['form'].initial['amount_kg'], self.amount_says(mine)), (D('1.25'), ''))
        self.assertEqual(self.post(self.sent(hers), query='&meal=next', client=kari).status_code, 302)
        answer = self.post(self.sent(mine), query='&meal=next')
        [asked] = self.asked(answer, recorded=1)
        self.assertRegex(asked, r'^What is recorded as fed in T-01 on \d\d\.\d\d\.\d{4} is no longer what this page showed you\. Recorded '
                                r'now: 1\.25 kg GR-4 · 1 meal · fed \d\d:\d\d · kari \d\d:\d\d\. Enter only feed that is not among them\.$')
        self.assertContains(answer, 'The figures are right', status_code=422)
        self.assertRegex(self.amount_says(answer), r'^Recorded already on \d\d\.\d\d\.\d{4}: 1\.25 kg GR-4 · 1 meal · fed .* · kari ')
        self.assertEqual(self.post({**self.sent(answer), **self.ticked(answer)}, query='&meal=next').status_code, 302)
        entry = AuditLog.objects.get(severity='critical', entity_type='feeding record')
        self.assertIn('Recorded now: 1.25 kg GR-4', entry.changes['Unusual figures confirmed'][1])

    def test_a_tick_answers_what_was_shown_and_not_what_came_after_it(self):
        page = self.opened()
        self.by_kari('1')
        typed = {'amount_kg': '2', 'feed': self.feed}
        answer = self.post(self.sent(page, **typed))
        self.by_kari('3')
        [asked] = self.asked(self.post({**self.sent(answer), **self.ticked(answer)}), recorded=2)
        self.assertRegex(asked, r'1 kg GR-4 · kari \d\d:\d\d; 3 kg GR-4 · kari')

    def test_what_was_shown_is_not_asked_about_and_what_was_voided_since_is(self):
        shown = self.by_kari('2')
        for look in ('classic', 'next'):
            page = self.opened(query=f'&ui={look}')
            self.assertContains(page, 'Recorded already on')
            self.assertRegex(self.amount_says(page), r': 2 kg GR-4 · kari \d\d:\d\d$')
        data = self.sent(page, amount_kg='2', feed=self.feed)
        self.taken(data)                                                    # a second meal of the same size is ordinary work
        services.void_feeding(self.other, shown, 'the wrong unit')
        self.assertIn('Recorded now: nothing.', self.asked(self.post(data), recorded=0)[0])

    def test_a_dialog_without_the_fields_is_asked_nothing(self):
        """One opened before this was there, or a caller that is no page."""
        page = self.opened()
        self.by_kari('1')
        data = self.sent(page, amount_kg='2', feed=self.feed)
        self.asked(self.post(data), recorded=1)
        self.taken({name: value for name, value in data.items() if name not in ('shown_mark', 'opened_on')})

    def test_sent_twice_it_is_one_record_and_asks_nothing(self):
        """The answer was lost: the first sending's own record is none of those the dialog showed."""
        data = self.sent(self.opened(), amount_kg='2', feed=self.feed)
        for _time in range(2):
            self.assertEqual(self.post(data).status_code, 302)
        self.assertEqual(FeedingRecord.objects.count(), 1)

    def test_who_may_not_read_the_feedings_is_shown_none_and_asked_about_none(self):
        self.user.groups.set([role('Feeds only', 'add_feedingrecord')])
        before = self.by_kari('1')
        page = self.opened()
        self.assertEqual(self.amount_says(page), '')
        self.assertNotContains(page, str(before.pk))
        self.by_kari('3')
        self.taken({**self.sent(page, amount_kg='2', feed=self.feed), 'shown_mark': self.today.isoformat()})


class TheDaysTests(DialogCase):
    def drawn_again(self, page, changed, unit=None, **typed):
        answer = self.post({**self.sent(page, **typed), DRAFT: changed}, unit=unit)
        self.assertEqual(answer.status_code, 200)
        return answer

    def test_another_day_shows_its_own_feedings_and_is_asked_about_those(self):
        self.by_kari('1')
        self.by_kari('5', days_ago=1)
        typed = {'amount_kg': '2', 'feed': self.feed, 'date': self.day(1)}
        page = self.drawn_again(self.opened(), 'date', **typed)
        self.assertRegex(self.amount_says(page), r': 5 kg GR-4 · kari')
        self.by_kari('1')                                                   # today's are not those of the day chosen
        self.taken(self.sent(page))
        self.by_kari('6', days_ago=1)
        self.assertIn('; 6 kg GR-4', self.asked(self.post(self.sent(page)), recorded=4)[0])

    def test_a_day_sent_before_the_dialog_was_drawn_again_is_one_it_did_not_show(self):
        self.by_kari('1')
        page = self.opened()
        self.taken(self.sent(page, amount_kg='2', feed=self.feed, date=self.day(2)))            # nothing was fed then
        self.by_kari('5', days_ago=2)
        self.assertIn('Recorded now: 5 kg', self.asked(
            self.post(self.sent(page, amount_kg='2', feed=self.feed, date=self.day(2))), recorded=2)[0])

    def test_drawn_again_for_another_feed_what_came_since_is_still_asked_about(self):
        page = self.opened()
        self.by_kari('1')
        again = self.drawn_again(page, 'feed', amount_kg='2', feed=self.feed)
        self.assertIn('1 kg GR-4', self.amount_says(again))                                     # shown, and asked about at the save
        answer = self.post(self.sent(again))
        self.asked(answer, recorded=1)
        # a tick is not carried past a redrawing, which takes its question away
        drawn = self.drawn_again(answer, 'feed', **self.ticked(answer))
        self.assertEqual(drawn.context['form'].shown_acks, [])

    def test_a_dialog_left_open_over_night_is_asked_about_once(self):
        left = {'amount_kg': '2', 'feed': self.feed, 'opened_on': self.day(1)}
        page = self.drawn_again(self.opened(), 'date', date=self.day(1), **left)                # as it was drawn yesterday
        self.assertEqual(page.context['form']['opened_on'].value(), self.day(1).isoformat())
        self.by_kari('1', days_ago=1)
        asked = self.asked(answer := self.post(self.sent(page)), recorded=1)
        self.assertEqual([said.split(' ', 3)[:3] for said in asked], [['This', 'was', 'opened'], ['What', 'is', 'recorded']])
        self.taken(self.sent(page, date=self.today))                                            # the day put right
        late = self.drawn_again(self.opened(), 'date', date=self.day(1), amount_kg='2', feed=self.feed)
        self.taken(self.sent(late))                                                             # opened today, of yesterday: a late entry
        self.assertEqual(self.post({**self.sent(answer), **self.ticked(answer)}).status_code, 302)
        self.assertIn('is still dated that day', AuditLog.objects.get(
            severity='critical', entity_type='feeding record').changes['Unusual figures confirmed'][1])

    def test_an_empty_unit_has_no_day_until_one_is_chosen(self):
        self.stock(self.t3, count=100, days_ago=3)
        self.by_kari('0.1', days_ago=2, unit=self.t3)
        batch = self.cage_stock(self.t3).batches[0]
        stock_services.record_mortality(self.user, unit=self.t3, batch=batch, day=self.day(1), count=100, cause='disease')
        page = self.opened(self.t3)
        self.assertEqual((page.context['form']['date'].value(), self.amount_says(page)), (None, ''))
        again = self.drawn_again(page, 'date', unit=self.t3, date=self.day(2), amount_kg='0.1', feed=self.feed)
        self.assertRegex(self.amount_says(again), r': 0\.1 kg GR-4')
        self.taken(self.sent(again), unit=self.t3)


class WhoseFeedTests(DialogCase):
    """C-01 holds salmon and lumpfish: a feeding is compared with those of the fish it is for."""

    def setUp(self):
        super().setUp()
        FeedSuitability.objects.create(feed=self.block, species=self.lump, growth_stage='all')
        FeedSuitability.objects.create(feed=self.feed, species=self.salmon, growth_stage='all')

    def test_a_feeding_of_the_other_fish_is_not_asked_about(self):
        page = self.opened(self.cage)
        self.by_kari('1', unit=self.cage, target=PRODUCTION)
        ours, theirs = (self.sent(page, amount_kg='2', feed=feed, target=target)
                        for feed, target in ((self.feed, PRODUCTION), (self.block, CLEANER)))
        self.taken(theirs, unit=self.cage)
        self.assertIn('1 kg GR-4', self.asked(self.post(ours, self.cage), recorded=1)[0])
        # left as the feed suits, it is for the fish the feed suits
        self.taken({**theirs, 'target': ''}, unit=self.cage)
        self.asked(self.post({**ours, 'target': ''}, self.cage), recorded=1)

    def test_both_are_shown_until_it_is_said_whose_it_is(self):
        self.by_kari('1', unit=self.cage, target=PRODUCTION)
        self.by_kari('2', unit=self.cage, target=CLEANER, feed=self.block)
        page = self.opened(self.cage)
        self.assertRegex(self.amount_says(page), r'^Recorded already on [\d.]+: Production fish: 1 kg GR-4 · kari [\d:]+ '
                                                 r'Recorded already on [\d.]+: Cleaner fish: 2 kg LB · kari [\d:]+$')
        for typed, fish in (({'feed': self.block}, 'Cleaner fish: 2 kg LB'), ({'target': PRODUCTION}, 'Production fish: 1 kg GR-4')):
            with self.subTest(fish=fish):
                again = self.post({**self.sent(page, **typed), DRAFT: 'target'}, self.cage)
                self.assertRegex(self.amount_says(again), rf'^Recorded already on [\d.]+: {fish} · kari [\d:]+$')
                self.taken({**self.sent(again), 'amount_kg': '2', 'feed': str(self.feed.pk), 'target': PRODUCTION}, unit=self.cage)


class EnteredAgainTests(DialogCase):
    def test_the_voided_one_is_not_among_those_shown_and_nothing_is_asked(self):
        wrong = self.by_kari('20')
        self.by_kari('1')
        services.void_feeding(self.other, wrong, 'a zero too many')
        page = self.opened(query=f'&replaces={wrong.pk}')
        self.assertRegex(self.amount_says(page), r': 1 kg GR-4 · kari [\d:]+$')
        data = self.sent(page, amount_kg='2')
        self.assertEqual(data['replaces'], str(wrong.pk))
        self.taken(data)
        self.by_kari('3')
        self.assertIn('; 3 kg', self.asked(self.post(data), recorded=2)[0])
