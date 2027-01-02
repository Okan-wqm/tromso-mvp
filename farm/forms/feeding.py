"""The feeding dialog: one call of the feeding service (farm/feeding/services.py), as the stock's operation
dialogs are of theirs (farm/forms/stock.py: the token, the farm's today, the service's reasons on their
fields, the acknowledgement offered once asked for)."""
import uuid
from dataclasses import replace

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.utils.translation import gettext_lazy as _

from core import asking
from core.crud import DRAFT, BoundedModelForm
from core.widgets import ClockInput, DayInput

from ..feeding import read as feeding_read
from ..feeding import services
from ..feeding.said import fed_said
from ..models import Equipment, Feed, FeedingRecord
from ..models.feeding import MAX_MEALS, FeedTarget, feeders_for
from ..stock import read as stock_read, unusual
from ..stock.dates import earliest, local_today, shown_date
from ..stock.services import GUARD
from ..templatetags.feeding import amount
from ..templatetags.stock import grams
from .equipment import WORKING_FIRST, FeederChoice
from .stock import DATE, DECIMAL, NOTES, Acknowledged, AcknowledgeInput, FiguresAsked, LooksWrong, ServiceErrors


def feed_label(feed):
    """A feed in the list: its name, code and pellet: Smolt 3 (SM-3) · 3 mm."""
    if feed.pellet_size_mm is None:
        return str(feed)
    return _('%(feed)s · %(size)s mm') % {'feed': feed, 'size': amount(feed.pellet_size_mm)}


def suits(feed, species, weight_g):
    """Whether the feed's suitability rows say it suits fish of this species and average weight."""
    return any(row.species_id == species.pk and row.suits(weight_g) for row in feed.suitability.all())


class DaysFish:
    """The fish a feeding of `unit` on `day` is given to (farm.feeding.read.book_on: those there at the start of the day, or
    at its end when there were none), each target's own: whose feed it is, which feeds suit them and how it is split are asked
    of these, never of the fish there now (FED-4: yesterday's feeding of lumpfish culled today was stored as the salmon's).
    The page asks `stock.read.day_shown` for the day first. A page of many units gives the `book` of each and the `batches`
    they name, read once for all of them."""

    def __init__(self, unit, day, book=None, batches=None):
        self.day, self.book = day, book if book is not None else feeding_read.book_on(unit, day)
        if batches is None:
            batches = stock_read.batches_of({*self.book.start, *self.book.end}) if self.book.start or self.book.end else {}
        self.of = {}                # target -> [(batch, its average weight in g)], heaviest first; only those with fish
        for target in FeedTarget.values:
            fish = self.book.of(target)
            if fish.has_fish:
                self.of[target] = [(batches[batch_id], grams / fish.fish[batch_id])
                                   for batch_id, grams in sorted(fish.weights.items(), key=lambda item: -item[1])]

    def species(self, target):
        return self.of[target][0][0].species

    def weight_g(self, target):
        """Their average weight together (g)."""
        fish = self.book.of(target)
        return sum(fish.weights.values()) / sum(fish.fish.values())

    def suiting(self, feeds):
        """{target: {the ids of those of `feeds` that suit its fish: any batch of them (several cleaner species may share a
        cage)}}"""
        return {target: {feed.pk for feed in feeds if any(suits(feed, batch.species, weight_g) for batch, weight_g in fish)}
                for target, fish in self.of.items()}

    def unlisted_said(self, feed, target, suiting):
        """That `feed` is not listed as suitable for the fish of `target` while other active feeds are (`suiting`: theirs); ''
        when it is, when none is, or when there are no such fish. A notice, never a refusal."""
        if feed is None or not suiting or feed.pk in suiting:
            return ''
        return _('%(feed)s is not listed as suitable for %(species)s at %(weight)s (Reference data › Feeds).') % {
            'feed': feed, 'species': self.species(target), 'weight': grams(self.weight_g(target))}


def active_feeds():
    """The feeds a new feeding takes, with what each suits."""
    return Feed.objects.filter(status=Feed.Status.ACTIVE).prefetch_related('suitability')


def feed_choices(feeds, suiting):
    """The choices of `feeds`: those that suit the fish (`suiting`: their ids) first, the others under "Other active feeds" (a
    choice among them is allowed: the page says so)."""
    choices = [('', _('Select a feed'))]
    if not suiting:
        return choices + [(feed.pk, feed_label(feed)) for feed in feeds]
    groups = [(_('Suitable for these fish'), [feed for feed in feeds if feed.pk in suiting]),
              (_('Other active feeds'), [feed for feed in feeds if feed.pk not in suiting])]
    return choices + [(group, [(feed.pk, feed_label(feed)) for feed in members]) for group, members in groups if members]


def high_rate_field():
    return forms.BooleanField(label=_('Feed above the usual rate'), required=False,
                              help_text=_('Tick it only when the amount is right, e.g. for fry that are fed more.'))


def water_field():
    return forms.CharField(label=_('Record the feeding anyway'), required=False, widget=AcknowledgeInput,
                           help_text=_('Going on is stored with what is shown here and logged as critical.'))


class WaterAsked:
    """A dialog or a round's row that records a meal beside what the unit's water says (`water`: farm.feeding.meal_water.MealWater; None:
    a day gone by). While it says do not feed, the box that goes on past it stands there from the start, its value what is critical.
    Goes before `Acknowledged`."""

    water = None

    def read_water(self, water):
        self.water = water
        self.fields['water_ack'].widget.fingerprint = water.key if water is not None else ''

    @property
    def shown_acks(self):
        asked = 'water_ack' in self.errors or self.water is not None and bool(self.water.keys)
        return [*([self['water_ack']] if asked else []), *(each for each in super().shown_acks if each.name != 'water_ack')]


class FeedChoice(forms.ModelChoiceField):
    def label_from_instance(self, feed):
        return feed_label(feed)


class FeedingForm(WaterAsked, LooksWrong, Acknowledged, ServiceErrors, BoundedModelForm):
    """Feed given to the unit: the day (the farm's today), the feed (active feeds, those that suit the
    unit's fish first), the kilos to the gram, and optionally the meals, the time, the feeder (one of
    the unit's site) and notes. What is recorded of its fish on the day stands beside the amount (`say`) and travels
    with the dialog (`shown_mark`), so that a meal somebody else recorded meanwhile is asked about, as a round's row asks."""

    rare = ('meals', 'time', 'feeder', 'notes')

    token = forms.UUIDField(widget=forms.HiddenInput)
    # the day whose feedings the dialog showed, then each of them as "whose fish:its id" (`read_day`)
    shown_mark = forms.CharField(required=False, widget=forms.HiddenInput)
    feed = FeedChoice(label=_('Feed'), queryset=Feed.objects.none())
    feeder = FeederChoice(label=_('Feeder'), queryset=Equipment.objects.none(), required=False,
                          help_text=_('Optional: the feeder that gave it, on the unit’s site.'))
    water_ack = water_field()
    high_rate_ack = high_rate_field()
    target = forms.ChoiceField(
        label=_('Fed to'), required=False,
        help_text=_('The production fish or the cleaner fish beside them: each feed goes to its own fish. Left as '
                    'the feed suits, it is the cleaner fish’s when the feed suits only them.'))

    # The voided record it is entered again in place of (the list's "Enter again"): on its day in its unit it keeps that
    # one's place in the store's book (farm.feeding.services.record_feeding, the coordinator's call after REVIEW-3).
    replaces = forms.ModelChoiceField(queryset=feeding_read.voided(), required=False, widget=forms.HiddenInput)

    ack_fields = ('water_ack', 'unusual_ack', 'high_rate_ack')
    # A change of these draws the dialog again from what was entered, nothing saved: the day's fish decide the feeds that suit,
    # the split and the fast, and the feed's note (`say`) is of the feed and of whom it is for (A6).
    refresh_on = ('date', 'feed', 'target')
    service_fields = {'unit': NON_FIELD_ERRORS, 'replaces': NON_FIELD_ERRORS}

    class Meta:
        model = FeedingRecord
        fields = ['date', 'feed', 'amount_kg', 'meals', 'time', 'feeder', 'notes', 'high_rate_ack']
        widgets = {'date': DATE, 'time': ClockInput(),
                   'amount_kg': forms.TextInput(attrs=DECIMAL), 'notes': NOTES}
        localized_fields = ['amount_kg']
        help_texts = {
            'amount_kg': _('As given, to the gram (0.035 for 35 g).'),
            'meals': _('Optional: how many meals it was given in.'),
            # the last meal's: a fast is counted from it, never overstated (review 3 of core-fixes-2, F1: a record of
            # several meals timed at its first read a fast longer than it was)
            'time': _('Optional: the time of the feeding, or of its last meal: a fast is counted from it.'),
        }

    def __init__(self, *args, unit, reads, stock=None, draft=None, **kwargs):
        """`draft`: what was entered so far (a POST), for the form drawn again and nothing saved. `reads`: whether the person may
        read the feeding records; who may only record them is shown none, and asked about none."""
        if draft is not None:
            kwargs['initial'] = {**draft.dict(), 'unusual_ack': ''}        # a question drawn away is asked again, in its words
        super().__init__(*args, instance=FeedingRecord(unit=unit), **kwargs)
        self.unit, self.draft = unit, draft
        # A new record: its own empty date would win over the field's. The unit's today while it holds fish; no day for
        # a unit that is empty now (`stock` None: the feeding is of a day its fish were there, flow fault S-04). Entered
        # again in a voided one's place (`initial`): on its day.
        if draft is not None:
            self.initial['date'] = self._typed_day(self.initial.get('date'))
        elif not self.initial.get('replaces'):
            self.initial['date'] = local_today(unit) if stock is not None else None
        self.fields['token'].initial = uuid.uuid4()
        self.fields['opened_on'].initial = local_today(unit)
        self.fields['feed'].queryset = active_feeds()
        self.fish, self.suiting, self.suiting_for = None, set(), {}
        self.reads, self.recorded = reads, {}
        if not reads:
            del self.fields['shown_mark']
        if not self.is_bound:                    # what was sent is read on the day it names (`clean_date`)
            self._read_offered_day()
        self.fields['feeder'].queryset = feeders_for(unit).order_by(WORKING_FIRST, 'name')
        self._target = self.fields['target']
        self._target.choices = [('', _('As the feed suits')), *FeedTarget.choices]
        if not (any(share.cleaner for share in stock_read.offered(unit, stock, earliest(unit)))
                or self.data.get(self.add_prefix('target'))):
            # Cleaner fish in the unit now or on a day that may still be dated (D-1, FED-4): the person says whose feed it
            # is, or leaves it to the day's fish and the feed. What was sent is never dropped: the service answers it.
            del self.fields['target']
        for name in self.refresh_on:
            if name in self.fields:
                self.fields[name].widget.attrs['data-refresh'] = DRAFT
        self._offer_last_feed()

    def _offer_last_feed(self):
        """The feed the unit had last, filled in while it is still in use; whether it suits the day's fish is said under it, as of
        one chosen by hand (`say`), and the amount is never filled in. Not of a unit with both production and cleaner fish: there the
        feed says whose it is (`_whose`), which the person is asked, never guessed for, and the day's feedings of both are shown."""
        there = list(self.fish.of) if self.fish is not None else []
        if not self.reads or len(there) != 1:
            return
        last = feeding_read.last_feeds([self.unit.pk]).get((self.unit.pk, there[0]))
        if last is not None and self.fields['feed'].queryset.filter(pk=last).exists():
            asking.suggest(self, 'feed', last)

    def _typed_day(self, typed):
        try:
            return self.fields['date'].to_python(typed)
        except ValidationError:
            return None

    def _read_offered_day(self):
        self.read_day(stock_read.day_shown([self.unit], self.initial['date'], FeedingRecord))

    def read_day(self, day):
        """Read the fish of `day` (DaysFish; None: no day yet, or one the person may not read) and put the feeds that suit
        them first."""
        self.fish = DaysFish(self.unit, day) if day is not None else None
        self.fields['feed'].choices = self._feed_choices()
        self.recorded = feeding_read.recorded_on([self.unit.pk], day) if self.reads and day is not None else {}
        # Drawn again for another feed or other fish, the mark stays what it was when the dialog was opened: what came since is
        # asked about. Another day's feedings are shown for the first time.
        shown = day.isoformat() if day is not None else ''
        if self.initial.get('shown_mark', '').partition(',')[0] != shown:
            self.initial['shown_mark'] = ','.join([shown, *(
                f'{target}:{record.pk}' for (_unit_id, target), records in self.recorded.items() for record in records)])

    def _feed_choices(self):
        """The active feeds (`feed_choices`), those that suit the day's production fish or its cleaner fish first."""
        feeds = list(self.fields['feed'].queryset)
        self.suiting_for = self.fish.suiting(feeds) if self.fish is not None else {}
        self.suiting = set().union(*self.suiting_for.values())
        return feed_choices(feeds, self.suiting)

    def clean_date(self):
        """The day, refused when a feeding of this unit dated then would be hidden from the person looking (the guard of
        every feeding write, asked by the dialog: core-fixes-6 A1), so the dialog reads nothing of that day (its split
        between the batches, its fast)."""
        day = self.cleaned_data['date']
        if stock_read.day_shown([self.unit], day, FeedingRecord) is None:
            raise ValidationError(GUARD)
        self.read_day(day)
        return day

    def clean(self):
        cleaned = super().clean()
        whose = self._whose(cleaned.get('feed'))
        if self.fish is None:
            self._read_offered_day()             # no day to read: shown again as it was offered
        if not cleaned.get('target') and 'target' not in self.errors:
            if whose is not None:
                cleaned['target'] = whose
            elif cleaned.get('feed') is not None and 'feed' not in self.errors:
                self.fields.setdefault('target', self._target)
                self.add_error('target', _('Say whom the feed is for: the production fish or the cleaner fish.'))
        # A feeding of a fast's first day without its time is the feeding service's refusal (fasting.time_needed),
        # shown on the time field (ServiceErrors), so every way in obeys it.
        return cleaned

    def _whose(self, feed):
        """The fish `feed` is for when the person did not say: the only fish there that day (D-1); of both, left to the feed:
        the cleaner fish's when it suits them and not the production fish, the production fish's in the opposite case. None
        for a feed that suits both or neither of them: the person is asked, never guessed for."""
        there = list(self.fish.of) if self.fish is not None else []
        if len(there) < 2:
            return there[0] if len(there) == 1 else FeedTarget.PRODUCTION
        ours, theirs = (feed is not None and feed.pk in self.suiting_for.get(target, ())
                        for target in (FeedTarget.CLEANER_FISH, FeedTarget.PRODUCTION))
        return None if ours == theirs else FeedTarget.CLEANER_FISH if ours else FeedTarget.PRODUCTION

    def unlisted_said(self, feed, target):
        """`DaysFish.unlisted_said` of the day's fish: said at the field before the save (`say`) and after it
        (views.record_feeding)."""
        return self.fish.unlisted_said(feed, target, self.suiting_for.get(target)) if self.fish is not None else ''

    def say(self):
        """What the dialog as it is drawn, with the feed filled in, chosen or sent, says at two of its fields: the feed's own note
        (A6), and beside the amount what is recorded of its fish on the day already: of both kinds while whose feed it is has
        still to be said."""
        chosen = str(self['feed'].value() or '')
        feed = next((each for each in self.fields['feed'].queryset if str(each.pk) == chosen), None)
        target = (str(self['target'].value() or '') if 'target' in self.fields else '') or self._whose(feed)
        asking.remark(self, 'feed', self.unlisted_said(feed, target))
        site, both, already = self.unit.production_department.site, self.fish is not None and len(self.fish.of) > 1, []
        for whose in [target] if target else FeedTarget.values:
            if records := self.recorded.get((self.unit.pk, whose)):
                said = '; '.join(fed_said(record, site) for record in records)
                already.append(_('Recorded already on %(date)s: %(said)s') % {
                    'date': shown_date(self.fish.day), 'said': f'{FeedTarget(whose).label}: {said}' if both else said})
        if already:
            asking.remark(self, 'amount_kg', ' '.join(already))

    @property
    def fed_to(self):
        """The fish the feeding is for: as entered, or the only fish there that day (production fish until it is known)."""
        there = list(self.fish.of) if self.fish is not None else []
        return (getattr(self, 'cleaned_data', self.initial).get('target')
                or (there[0] if len(there) == 1 else FeedTarget.PRODUCTION))

    @property
    def answer(self):
        """What the person says to the service's questions: with the ids of the feedings of these fish the dialog showed of the day
        it is sent for; none of a day it did not show, and None (nothing is asked) from a dialog without the mark."""
        sent, shown = self.data.get(self.add_prefix('shown_mark')) if self.reads else None, None
        if sent is not None:
            day, *recorded = sent.split(',')
            shown = frozenset(each.partition(':')[2] for each in recorded if day == self.cleaned_data['date'].isoformat()
                              and each.partition(':')[0] == self.cleaned_data['target'])
        return replace(super().answer, shown=shown)

    def save(self, user):
        data = self.cleaned_data
        return services.record_feeding(
            user, unit=self.unit, day=data['date'], feed=data['feed'], amount_kg=data['amount_kg'],
            time=data['time'], meals=data['meals'], feeder=data['feeder'], notes=data['notes'],
            ack=data['high_rate_ack'], target=data['target'], token=data['token'],
            withdrawal_ack=data['withdrawal_ack'], replaces=data.get('replaces'), answer=self.answer, water_ack=data['water_ack'])


# ---- the feeding round (farm/feeding/feeding_round.py) --------------------------------------------------------------
class FeedingRoundForm(FiguresAsked, Acknowledged, ServiceErrors, forms.Form):
    """What the rows of a feeding round share: the day, the site's today unless changed, the time of its last meal and the meals
    each amount was given in. `lost`: what was typed on rows that can no longer be drawn."""

    token = forms.UUIDField(widget=forms.HiddenInput)
    opened_on = forms.DateField(required=False, widget=forms.HiddenInput)
    # a changed day draws the rows again, with what is recorded on it
    date = forms.DateField(label=_('Date'), widget=DayInput(attrs={'data-refresh': DRAFT}))
    time = forms.TimeField(label=_('Time of the last meal'), required=False,
                           widget=ClockInput())
    meals = forms.IntegerField(label=_('Meals'), required=False, min_value=1, max_value=MAX_MEALS)

    ack_fields = ('unusual_ack',)

    def __init__(self, *args, today, lost=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.lost = lost
        self.fields['token'].initial = uuid.uuid4()
        self.fields['date'].initial = self.fields['opened_on'].initial = today

    def clean(self):
        if self.lost:
            self.add_error(None, _('Feed was entered on a row that is no longer here (%(amounts)s): its unit was moved or closed since '
                                   'this page was opened. Nothing is saved yet: check that feed, then record the other rows.') % {
                'amounts': ', '.join(self.lost)})
        return super().clean()


class FeedingRowForm(WaterAsked, FiguresAsked, Acknowledged, ServiceErrors, forms.Form):
    """One unit's fish of one target in a feeding round: the feed given, which feed, and a remark, with the questions of its own.
    Its prefix names both (`prefix_of`). `fish`: the day's (DaysFish; None: a day the person may not read); `feeds`: the active
    feeds ({id as text: feed}); `meal`: what Record meal would fill in, whose feed the row is drawn with, never its amount; `usual`:
    the id of the feed they had last, for a row without a next meal (said under it); `recorded`:
    the day's feedings of these fish, whose ids travel with the row (`shown_mark`), so that what somebody else recorded
    meanwhile is asked about."""

    amount_kg = forms.DecimalField(label=_('Feed given (kg)'), max_digits=10, decimal_places=3, min_value=0, required=False,
                                   localize=True, widget=forms.TextInput(attrs=DECIMAL))
    # drawn with the next meal's feed or the last one's: what it was drawn with travels beside it, so only a feed the person chose is an entry
    feed = forms.ChoiceField(label=_('Feed'), required=False, show_hidden_initial=True)
    notes = forms.CharField(label=_('Remark'), max_length=2000, required=False)
    shown_mark = forms.CharField(required=False, widget=forms.HiddenInput)
    water_ack = water_field()
    high_rate_ack = high_rate_field()

    ack_fields = ('water_ack', 'unusual_ack', 'high_rate_ack')
    none_given = False                  # 0 was typed

    def __init__(self, *args, unit, target, fish=None, feeds=None, meal=None, usual=None, recorded=(), **kwargs):
        super().__init__(*args, prefix=self.prefix_of(unit.pk, target), **kwargs)
        self.unit, self.target, self.fish, self.feeds, self.meal = unit, target, fish, feeds or {}, meal
        self.suiting = fish.suiting(self.feeds.values()).get(target, set()) if fish is not None else set()
        self.fields['feed'].choices = feed_choices(self.feeds.values(), self.suiting)
        next_feed = meal['feed'] if meal is not None else None
        if next_feed is not None and str(next_feed.pk) in self.feeds:
            self.fields['feed'].initial = str(next_feed.pk)
        elif str(usual) in self.feeds:
            asking.suggest(self, 'feed', str(usual))
        self.fields['shown_mark'].initial = ','.join(str(record.pk) for record in recorded)

    @staticmethod
    def prefix_of(unit_id, target):
        return f'fed-{unit_id}-{target}'

    def entered(self):
        """Whether the row records anything: a row without an amount, or with 0, is skipped."""
        return bool(self.cleaned_data.get('amount_kg'))

    def clean(self):
        data = super().clean()
        if 'amount_kg' in self.errors:
            return data
        self.none_given = data.get('amount_kg') == 0
        if data.get('amount_kg'):
            if not data.get('feed') and 'feed' not in self.errors:
                self.add_error('feed', self.fields['feed'].error_messages['required'])
        elif data.get('notes') or (data.get('feed') and 'feed' in self.changed_data):
            self.add_error('amount_kg', _('Enter the feed given, or clear the feed and the remark: alone they are not recorded.'))
        else:
            # A skipped row holds nothing: neither its 0 nor the feed it was drawn with, which a round sent twice would
            # otherwise be told was changed (core.already).
            data['amount_kg'], data['feed'] = None, ''
        return data

    def unlisted_said(self):
        """`DaysFish.unlisted_said` of the feed the row is drawn with or was sent with: said in the row, and after the save."""
        return self.fish.unlisted_said(self.feeds.get(self['feed'].value()), self.target, self.suiting) if self.fish is not None else ''

    def row(self):
        """What the service is told of it (services.FedRow)."""
        data = self.cleaned_data
        return services.FedRow(
            self.unit, self.target, self.feeds[data['feed']], data['amount_kg'], data['notes'], ack=data['high_rate_ack'],
            withdrawal_ack=data['withdrawal_ack'], water_ack=data['water_ack'],
            answer=unusual.Answer(data['unusual_ack'], shown=frozenset(filter(None, data['shown_mark'].split(',')))))
