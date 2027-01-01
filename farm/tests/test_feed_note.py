"""A feed not listed for the day's fish is said at the field before the save (FeedingForm.say_feed; the suggestions, A6): the
dialog is drawn again as the day, the feed or whom it is for changes, and nothing is saved. The notice after the save stays."""
from pathlib import Path

from django.contrib.messages import get_messages
from django.test import override_settings

from core.crud import DRAFT
from core.island_props import props_of

from ..models import Feed, FeedingRecord, FeedSuitability
from ..models.feeding import FeedTarget
from .test_cleaner_fish import CleanerFishTestCase

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


class FeedNoteTests(CleanerFishTestCase):
    """T-01: salmon of 50 g. Grower 4 is listed for salmon of 20 to 100 g, the lumpfish block for lumpfish, Starter 1 for none."""

    def setUp(self):
        super().setUp()
        self.starter = Feed.objects.create(name='Starter 1', code='ST-1', feed_type='starter')
        FeedSuitability.objects.create(feed=self.feed, species=self.salmon, growth_stage='all', min_weight_g=20,
                                       max_weight_g=100)

    def draft(self, unit=None, query='', **fields):
        """The dialog as it is drawn again after a field changed."""
        answer = self.client.post(self.url(unit) + query, {**self.data(), DRAFT: 'feed', **fields})
        self.assertEqual(answer.status_code, 200)
        self.assertFalse(FeedingRecord.all_objects.exists())
        return answer

    def note(self, answer):
        form = answer.context['form']
        said = str(form['feed'].help_text)
        self.assertEqual(said, str(form.fields['feed'].help_text))
        if said:
            self.assertContains(answer, said, status_code=answer.status_code)
        return said

    SAID = 'Starter 1 (ST-1) is not listed as suitable for Atlantic salmon (SAL) at 50.0 g (Reference data › Feeds).'

    def test_it_is_said_when_the_feed_is_chosen_and_again_after_the_save(self):
        self.assertEqual(self.note(self.client.get(self.url())), '')
        self.assertEqual(self.note(self.draft(feed=str(self.starter.pk))), self.SAID)
        self.assertEqual(self.note(self.draft(feed=str(self.feed.pk))), '')
        self.assertEqual(self.note(self.draft(feed='')), '')
        saved = self.client.post(self.url(), self.data(feed=str(self.starter.pk)))         # never refused, never asked
        self.assertEqual(saved.status_code, 302)
        self.assertIn(self.SAID, [str(each) for each in get_messages(saved.wsgi_request)])

    def test_with_no_feed_listed_for_these_fish_nothing_is_said(self):
        FeedSuitability.objects.all().delete()
        self.assertEqual(self.note(self.draft(feed=str(self.starter.pk))), '')

    def test_what_was_typed_stays_and_the_days_fish_decide(self):
        self.stock(self.t2, count=500, weight='250', days_ago=2)
        FeedSuitability.objects.create(feed=self.starter, species=self.salmon, growth_stage='all', min_weight_g=200)
        typed = self.data(feed=str(self.feed.pk), amount_kg='0,75', time='07:20', notes='After the storm',
                          date=self.day(0).isoformat())
        form = self.draft(self.t2, **typed).context['form']
        self.assertEqual([str(form[name].value()) for name in ('token', 'feed', 'amount_kg', 'meals', 'time', 'notes')],
                         [typed[name] for name in ('token', 'feed', 'amount_kg', 'meals', 'time', 'notes')])
        self.assertEqual(form['date'].value(), self.today)
        self.assertIn('at 250 g', str(form['feed'].help_text))
        # five days ago the unit held no fish: no feed suits, and none is unlisted
        before = self.draft(self.t2, **{**typed, 'date': self.day(5).isoformat()})
        self.assertEqual((self.note(before), before.context['form']['date'].value()), ('', self.day(5)))
        self.assertEqual(self.note(self.draft(self.t2, **{**typed, 'date': ''})), '')       # a day cleared: no fish to say it of

    def test_beside_cleaner_fish_it_waits_for_whom_the_feed_is(self):
        FeedSuitability.objects.create(feed=self.block, species=self.lump, growth_stage='all')
        FeedSuitability.objects.filter(feed=self.feed).update(max_weight_g=200)
        starter = {'feed': str(self.starter.pk), 'date': self.day(0).isoformat()}
        self.assertEqual(self.note(self.draft(self.cage, **starter, target='')), '')
        self.assertIn('Lumpfish', self.note(self.draft(self.cage, **starter, target=FeedTarget.CLEANER_FISH)))
        self.assertIn('Atlantic salmon', self.note(self.draft(self.cage, **starter, target=FeedTarget.PRODUCTION)))
        # listed for the lumpfish alone, it is theirs unless said otherwise
        block = {**starter, 'feed': str(self.block.pk)}
        self.assertEqual(self.note(self.draft(self.cage, **block, target='')), '')
        self.assertIn('Lumpfish block', self.note(self.draft(self.cage, **block, target=FeedTarget.PRODUCTION)))

    def test_a_refused_form_says_it_too(self):
        answer = self.client.post(self.url(), self.data(feed=str(self.starter.pk), amount_kg=''))
        self.assertEqual((answer.status_code, self.note(answer)), (422, self.SAID))

    @override_settings(ISLANDS_MANIFEST=MANIFEST)
    def test_the_new_look_draws_it_and_asks_again_on_the_same_fields(self):
        answer = self.draft(query='&ui=next', feed=str(self.starter.pk))
        props = props_of(answer.content.decode(), 'record-form')
        fields = {field['name']: field for tab in props['form']['tabs'] for group in tab['fieldsets'] for field in group['fields']}
        self.assertIn(self.SAID, str(fields['feed']))
        self.assertEqual({name for name, field in fields.items() if DRAFT in str(field)}, {'date', 'feed'})
