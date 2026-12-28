"""The feeding dialog: one call of the feeding service (farm/feeding/services.py), as the stock's operation
dialogs are of theirs (farm/forms/stock.py: the token, the farm's today, the service's reasons on their
fields, the acknowledgement offered once asked for)."""
import uuid

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db.models import Case, When
from django.utils.translation import gettext_lazy as _

from core.crud import BoundedModelForm

from ..feeding import read as feeding_read
from ..feeding import services
from ..models import Equipment, Feed, FeedingRecord
from ..models.feeding import FeedTarget, feeders_for
from ..stock import read as stock_read
from ..stock.dates import earliest, local_today
from ..stock.services import GUARD
from ..templatetags.feeding import amount
from .stock import DATE, DECIMAL, NOTES, Acknowledged, ServiceErrors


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
    The page asks `stock.read.day_shown` for the day first."""

    def __init__(self, unit, day):
        self.day, self.book = day, feeding_read.book_on(unit, day)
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


class FeederChoice(forms.ModelChoiceField):
    """The site's feeders, those in operation first, any other with its status: one taken out of use since may have given a
    feeding entered late, so it is offered, and named for what it is (D-2 of the facility audit)."""

    def label_from_instance(self, feeder):
        return str(feeder) if feeder.status == Equipment.Status.OPERATIONAL else f'{feeder} · {feeder.get_status_display()}'


class FeedChoice(forms.ModelChoiceField):
    def label_from_instance(self, feed):
        return feed_label(feed)


class FeedingForm(Acknowledged, ServiceErrors, BoundedModelForm):
    """Feed given to the unit: the day (the farm's today), the feed (active feeds, those that suit the
    unit's fish first), the kilos to the gram, and optionally the meals, the time, the feeder (one of
    the unit's site) and notes."""

    token = forms.UUIDField(widget=forms.HiddenInput)
    feed = FeedChoice(label=_('Feed'), queryset=Feed.objects.none())
    feeder = FeederChoice(label=_('Feeder'), queryset=Equipment.objects.none(), required=False,
                          help_text=_('Optional: the feeder that gave it, on the unit’s site.'))
    high_rate_ack = forms.BooleanField(
        label=_('Feed above the usual rate'), required=False,
        help_text=_('Tick it only when the amount is right, e.g. for fry that are fed more.'))
    target = forms.ChoiceField(
        label=_('Fed to'), required=False,
        help_text=_('The production fish or the cleaner fish beside them: each feed goes to its own fish. Left as '
                    'the feed suits, it is the cleaner fish’s when the feed suits only them.'))

    # The voided record it is entered again in place of (the list's "Enter again"): on its day in its unit it keeps that
    # one's place in the store's book (farm.feeding.services.record_feeding, the coordinator's call after REVIEW-3).
    replaces = forms.ModelChoiceField(queryset=feeding_read.voided(), required=False, widget=forms.HiddenInput)

    ack_fields = ('high_rate_ack',)
    service_fields = {'unit': NON_FIELD_ERRORS, 'replaces': NON_FIELD_ERRORS}

    class Meta:
        model = FeedingRecord
        fields = ['date', 'feed', 'amount_kg', 'meals', 'time', 'feeder', 'notes', 'high_rate_ack']
        widgets = {'date': DATE, 'time': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
                   'amount_kg': forms.TextInput(attrs=DECIMAL), 'notes': NOTES}
        localized_fields = ['amount_kg']
        help_texts = {
            'amount_kg': _('As given, to the gram (0.035 for 35 g).'),
            'meals': _('Optional: how many meals it was given in.'),
            # the last meal's: a fast is counted from it, never overstated (review 3 of core-fixes-2, F1: a record of
            # several meals timed at its first read a fast longer than it was)
            'time': _('Optional: the time of the feeding, or of its last meal: a fast is counted from it.'),
        }

    def __init__(self, *args, unit, stock=None, **kwargs):
        super().__init__(*args, instance=FeedingRecord(unit=unit), **kwargs)
        self.unit = unit
        # A new record: its own empty date would win over the field's. The unit's today while it holds fish; no day for
        # a unit that is empty now (`stock` None: the feeding is of a day its fish were there, flow fault S-04). Entered
        # again in a voided one's place (`initial`): on its day.
        self.initial['date'] = (self.initial.get('date') if self.initial.get('replaces')
                                else local_today(unit) if stock is not None else None)
        self.fields['token'].initial = uuid.uuid4()
        self.fields['feed'].queryset = Feed.objects.filter(status=Feed.Status.ACTIVE).prefetch_related('suitability')
        self.fish, self.suiting, self.suiting_for = None, set(), {}
        if not self.is_bound:                    # what was sent is read on the day it names (`clean_date`)
            self._read_offered_day()
        self.fields['feeder'].queryset = feeders_for(unit).order_by(
            Case(When(status=Equipment.Status.OPERATIONAL, then=0), default=1), 'name')
        self._target = self.fields['target']
        self._target.choices = [('', _('As the feed suits')), *FeedTarget.choices]
        if not (any(share.cleaner for share in stock_read.offered(unit, stock, earliest(unit)))
                or self.data.get(self.add_prefix('target'))):
            # Cleaner fish in the unit now or on a day that may still be dated (D-1, FED-4): the person says whose feed it
            # is, or leaves it to the day's fish and the feed. What was sent is never dropped: the service answers it.
            del self.fields['target']

    def _read_offered_day(self):
        self.read_day(stock_read.day_shown([self.unit], self.initial['date'], FeedingRecord))

    def read_day(self, day):
        """Read the fish of `day` (DaysFish; None: no day yet, or one the person may not read) and put the feeds that suit
        them first."""
        self.fish = DaysFish(self.unit, day) if day is not None else None
        self.fields['feed'].choices = self._feed_choices()

    def _feed_choices(self):
        """The active feeds; when the unit held fish on the day, those that suit their species and average weight
        first (of its production fish and of its cleaner fish), the others under "Other active feeds" (a choice
        among them is allowed: the page says so)."""
        feeds = list(self.fields['feed'].queryset)
        # target -> the feeds that suit those fish: any batch of them (several cleaner species may share a cage)
        self.suiting_for = {target: {feed.pk for feed in feeds if any(suits(feed, batch.species, weight_g)
                                                                      for batch, weight_g in fish)}
                            for target, fish in (self.fish.of if self.fish is not None else {}).items()}
        self.suiting = set().union(*self.suiting_for.values())
        choices = [('', '---------')]
        if not self.suiting:
            return choices + [(feed.pk, feed_label(feed)) for feed in feeds]
        groups = [(_('Suitable for these fish'), [feed for feed in feeds if feed.pk in self.suiting]),
                  (_('Other active feeds'), [feed for feed in feeds if feed.pk not in self.suiting])]
        return choices + [(group, [(feed.pk, feed_label(feed)) for feed in members]) for group, members in groups
                          if members]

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
        there = list(self.fish.of) if self.fish is not None else []
        if self.fish is None:
            self._read_offered_day()             # no day to read: shown again as it was offered
        if not cleaned.get('target') and 'target' not in self.errors:
            # Not said: the only fish there that day (D-1); of both, left to the feed: the cleaner fish's when it suits
            # them and not the production fish, the production fish's in the opposite case. A feed that suits both or
            # neither of them says nothing: the person is asked, never guessed for.
            feed = cleaned.get('feed')
            ours = feed is not None and feed.pk in self.suiting_for.get(FeedTarget.CLEANER_FISH, ())
            theirs = feed is not None and feed.pk in self.suiting_for.get(FeedTarget.PRODUCTION, ())
            if len(there) < 2:
                cleaned['target'] = there[0] if len(there) == 1 else FeedTarget.PRODUCTION
            elif ours != theirs:
                cleaned['target'] = FeedTarget.CLEANER_FISH if ours else FeedTarget.PRODUCTION
            elif feed is not None and 'feed' not in self.errors:
                self.fields.setdefault('target', self._target)
                self.add_error('target', _('Say whom the feed is for: the production fish or the cleaner fish.'))
        # A feeding of a fast's first day without its time is the feeding service's refusal (fasting.time_needed),
        # shown on the time field (ServiceErrors), so every way in obeys it.
        return cleaned

    @property
    def fed_to(self):
        """The fish the feeding is for: as entered, or the only fish there that day (production fish until it is known)."""
        there = list(self.fish.of) if self.fish is not None else []
        return (getattr(self, 'cleaned_data', self.initial).get('target')
                or (there[0] if len(there) == 1 else FeedTarget.PRODUCTION))

    def save(self, user):
        data = self.cleaned_data
        return services.record_feeding(
            user, unit=self.unit, day=data['date'], feed=data['feed'], amount_kg=data['amount_kg'],
            time=data['time'], meals=data['meals'], feeder=data['feeder'], notes=data['notes'],
            ack=data['high_rate_ack'], target=data['target'], token=data['token'],
            withdrawal_ack=data['withdrawal_ack'], replaces=data.get('replaces'))
