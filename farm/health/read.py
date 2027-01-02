"""Reading the health records: the days they need fish on (for the stock's own check), the deaths recorded
under a health event, and the sea-lice weeks of a site with their statutory limit. Everything is worked out
from the stored rows on read; nothing here writes.

The site's week (lakselusforskriften Vedlegg 1 point 6): for each unit counted in the ISO week, its latest
live count of that week; per stage, the unit's average is its lice / its fish examined, and the site's
average is the sum of the units' averages divided by the number of units counted, every unit weighing the
same. The limit is the one on file for the site and that week: § 8's for its area, or its own (farm/health/lice.py)."""
from collections import defaultdict
from copy import copy
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.db.models import F, OuterRef, Q, Subquery, Sum, Window
from django.db.models.functions import Coalesce, DenseRank, ExtractIsoYear, ExtractWeek
from django.utils.functional import cached_property
from django.utils.translation import gettext as _

from core import sealing
from core.dates import week_start
from farm.models import HealthEvent, LiceCount, Site, StockMovement, Tank, Treatment, WithdrawalAcknowledgement
from farm.models.health import AmountUnit, MedicineSource
from farm.models.stock import MovementKind
from farm.stock import read as stock_read
from farm.stock.dates import day_of, earliest_today, local_today, shown_date

from . import courses, diseases, late, lice

STAGES = ('adult_females', 'mobile', 'attached')
ZERO = Decimal(0)
RECENT_DAYS = 90       # a unit's treatments the drawer and the cards list


def dated_records(unit_ids, since=None):
    """[(kind, record, unit id, day)] of the live health records that need fish in a unit on a day: a
    treatment on its first day in each of its units, a lice count on its day; `since` leaves out older ones.
    The stock service refuses an operation that would leave one without fish, as it does for a feeding. Not of a course planned for
    a day still to come, which binds nobody who handles the fish before it, nor of the unit its fish were moved out of before it
    began: where it is given instead was said at the move (farm.health.courses)."""
    found = []
    # What fish were given before they came needs no fish here on its day (`before_batch`).
    treatments = (Treatment.objects.filter(units__in=unit_ids, before_batch__isnull=True).distinct()
                  .prefetch_related(*courses.PLACES))
    counts = LiceCount.objects.filter(unit_id__in=unit_ids)
    if since is not None:
        treatments, counts = treatments.filter(start_date__gte=since), counts.filter(date__gte=since)
    wanted = set(unit_ids)
    for treatment in treatments:
        if courses.planned(treatment) or any(move.operation.date < treatment.start_date for move in courses.live_moves(treatment)):
            continue
        found += [('treatment', treatment, unit.pk, treatment.start_date) for unit in treatment.units.all()
                  if unit.pk in wanted]
    found += [('lice_count', count, count.unit_id, count.date) for count in counts]
    return found


def has_fish_for(kind, day):
    """Whether a health record of `kind` ('treatment', 'lice_count') finds the fish it needs in a unit on a day of the
    feeding walk (fold.Day): a sea-lice count, production fish at the start or the end of the day (the lice are counted on
    the salmon, not on the cleaner fish beside them, D-1); a treatment, any fish at any moment of it: a bath in a tank the
    fish entered and left on one day (HLT-10), the rule the withdrawal of that treatment follows (Presence.during)."""
    if kind == 'lice_count':
        return day.production.has_fish
    return day.has_fish or bool(day.came)


def with_deaths(events):
    """The events (a queryset) with `deaths`: the fish that died or were culled under each, from the lines of
    the live mortality and cull operations that name it (0 when none)."""
    lines = (StockMovement.objects.filter(operation__health_event=OuterRef('pk'), operation__is_deleted=False,
                                          kind__in=[MovementKind.MORTALITY, MovementKind.CULL])
             .order_by().values('operation__health_event').annotate(fish=Sum('count_delta')).values('fish'))
    return events.annotate(deaths=Coalesce(-Subquery(lines), 0))


# ---- sea-lice weeks ---------------------------------------------------------------------------------
def iso_week(day):
    year, week, _weekday = day.isocalendar()
    return year, week


@dataclass
class LiceWeek:
    """A site's sea lice in one ISO week: the latest count of each unit counted, the site's averages per
    stage, the limit and the sample asked for (`rules`: farm.health.lice.Rules, read once for all the weeks)."""
    site: object
    year: int
    week: int
    counts: list = field(default_factory=list)    # the latest live count of each unit counted that week
    rules: object = None                           # the limits on file, for every week of the list
    stocked: int = None                            # units of the site with fish that week (`count_stocked`: "3 of 4 counted")

    @property
    def area(self):
        return self.site.lice_area if self.site is not None else ''

    def average(self, stage):
        """The site's average of a stage per fish: the mean of the units' averages (Vedlegg 1 point 6)."""
        if not self.counts:
            return None
        return sum((count.per_fish(stage) for count in self.counts), ZERO) / len(self.counts)

    @property
    def adult_females(self):
        return self.average('adult_females')

    @property
    def mobile(self):
        return self.average('mobile')

    @property
    def attached(self):
        return self.average('attached')

    @cached_property
    def judged(self):
        return self.rules.limit(self.site, self.year, self.week)

    @property
    def limit(self):
        """The regulation's limit of that week, or None: no row on file holds it."""
        return self.judged.value

    @property
    def over_limit(self):
        """Over the regulation's limit."""
        return bool(self.counts) and lice.over(self.adult_females, self.limit)

    @property
    def over_own(self):
        """Over the farm's own stricter limit, and still below the regulation's (F8: the warning before the law's limit)."""
        return bool(self.counts) and not self.over_limit and lice.over(self.adult_females, self.judged.own)

    @property
    def area_unknown(self):
        return self.area not in lice.AREAS

    @property
    def minimum_fish(self):
        """The fewest fish the regulation asks to examine in a cage that week; None when no row on file says it."""
        return self._sample.value

    @cached_property
    def _sample(self):
        return self.rules.sample(self.site, self.year, self.week)

    @property
    def small_samples(self):
        """The counts that examined fewer fish than the regulation asks for that week."""
        return self._below(self.minimum_fish)

    @property
    def own_samples(self):
        """(how many the site itself asks for, the counts that examined fewer): beside `small_samples`, when it asks for more
        than the regulation; (None, []) when it does not."""
        return self._sample.own, self._below(self._sample.own)

    def _below(self, least):
        return [count for count in self.counts if least is not None and count.fish_counted < least]


def lice_weeks(counts, last=None):
    """[LiceWeek] of the live counts given (a queryset), newest week first, sites by name; with `last`, the latest that many
    weeks of counts of each site (chosen in the database: the page never reads a farm's whole history of counts)."""
    counts = counts.filter(is_deleted=False)
    if last is not None:
        counts = counts.annotate(week_from_newest=Window(
            DenseRank(), partition_by=[F('unit__production_department__site')],
            order_by=[ExtractIsoYear('date').desc(), ExtractWeek('date').desc()])).filter(week_from_newest__lte=last)
    latest = {}
    for count in counts.select_related('unit__production_department__site').order_by('date', 'created_at'):
        site = count.unit.production_department.site
        latest[(site.pk if site else None, iso_week(count.date), count.unit_id)] = count
    weeks, rules = {}, lice.Rules.load()
    for (site_id, (year, week), _unit_id), count in latest.items():
        key = (site_id, year, week)
        if key not in weeks:
            weeks[key] = LiceWeek(count.unit.production_department.site, year, week, rules=rules)
        weeks[key].counts.append(count)
    for item in weeks.values():
        item.counts.sort(key=lambda count: count.unit.code)
    return sorted(weeks.values(), key=lambda item: (-item.year, -item.week, item.site.name if item.site else ''))


def lice_over():
    """[LiceWeek] of the sites at sea that hold production fish now and whose last week of counts is over a limit, the regulation's
    or the site's own stricter one: those over the regulation's first (luseforskriften § 8 wants the lice brought down at once).
    A site stays here until a count below the limit, however long ago the last one was: nobody knows better."""
    counts = LiceCount.objects.exclude(unit__production_department__site__in=Site.objects.exclude(type=Site.Type.SEA_CAGE))
    weeks = [week for week in lice_weeks(counts, last=1) if week.site is not None and (week.over_limit or week.over_own)]
    if not weeks:
        return []
    held = {row['unit__production_department__site_id'] for row in stock_read.present(
        'unit__production_department__site_id', unit__production_department__site__in=[week.site.pk for week in weeks],
        batch__species__cleaner_fish_type='')}
    return sorted((week for week in weeks if week.site.pk in held), key=lambda week: (not week.over_limit, week.site.name))


def count_stocked(weeks):
    """Gives each of these LiceWeeks the units of its site that held production fish at any moment of that week, a cage that
    was counted among them (it held fish that day): of these, `counts` were counted. Not the units with fish today, of
    which a week a month ago could have counted "5 of 1" (HLT-5). Three queries whatever the number of weeks."""
    sites = {week.site.pk for week in weeks if week.site is not None}
    units = defaultdict(set)
    for unit_id, site_id in Tank.objects.filter(production_department__site__in=sites).values_list(
            'pk', 'production_department__site'):
        units[site_id].add(unit_id)
    mondays = [week_start(week.year, week.week) for week in weeks if week.site is not None]
    if not mondays:
        return
    first, last = min(mondays), max(mondays) + timedelta(days=6)
    presence = stock_read.Presence.of_units({unit_id for each in units.values() for unit_id in each}, first, last, since=first)
    cleaner = {pk for pk, batch in stock_read.batches_of(presence.units).items() if batch.species.is_cleaner_fish}
    for week in weeks:
        if week.site is None:
            continue
        monday = week_start(week.year, week.week)
        stocked = {unit_id for unit_id in units[week.site.pk]
                   if any(presence.during_between(unit_id, batch_id, monday, monday + timedelta(days=6))
                          for batch_id in presence.batches.get(unit_id, set()) - cleaner)}
        week.stocked = len(stocked | {count.unit_id for count in week.counts})


def latest_counts(unit_ids):
    """{unit id: its latest live lice count}: one row per unit, the newest by date, then by entry."""
    rows = (LiceCount.objects.filter(unit_id__in=unit_ids).order_by('unit_id', '-date', '-created_at')
            .distinct('unit_id'))
    return {count.unit_id: count for count in rows}


def recent_treatments(units, days=RECENT_DAYS):
    """{unit id: [Treatment]} of every unit given: its live treatments that ended no longer than `days` before the
    unit's own today (a course still running too), newest first, with the medicine, of those the person looking may
    read (the treatments' own sealed manager: a course inside a confidential cell is never listed to someone outside it,
    its medicine and days included; found by core-fixes-6's 11-G4 test: the many-to-many rows were read past the seal).
    A course given in another unit whose fish were moved here before its last day is one of them, with `brought`: when they came and
    whether it goes on here (farm.health.courses). A few queries for all the units."""
    since = {unit.pk: local_today(unit) - timedelta(days=days) for unit in units}
    found = {unit_id: [] for unit_id in since}
    if not since:
        return found
    rows = (Treatment.units.through.objects
            .filter(tank_id__in=since, treatment__is_deleted=False, treatment__end_date__gte=min(since.values()),
                    treatment_id__in=Treatment.objects.values('pk'))
            .select_related('treatment__medicine'))
    for row in rows:
        if row.treatment.end_date >= since[row.tank_id]:
            row.treatment.brought = None                # given in the unit itself, not brought with its fish
            found[row.tank_id].append(row.treatment)
    for unit_id, came in courses.brought(units, since).items():
        for each in came:
            treatment = copy(each.treatment)            # one of it for each unit: what is said of it is the unit's own
            treatment.brought = each
            found[unit_id].append(treatment)
    for treatments in found.values():
        treatments.sort(key=lambda treatment: (treatment.start_date, treatment.created_at), reverse=True)
    return found


# ---- which health events concern a unit -------------------------------------------------------------------------------
# THE rule (the data-layering audit, L-9): an event concerns a unit when it is of the unit's site and names the unit or
# names no unit (the whole site). `concerns` says it of one event and one unit, `concerning` as a query; every list of
# events for a unit (its drawer, a mortality's or a cull's choice, a treatment's choice) is one of these.
def concerns(named_unit_ids, unit_id):
    """Whether an event of the unit's site that names `named_unit_ids` concerns the unit."""
    return not named_unit_ids or unit_id in named_unit_ids


def concerning(unit_ids, closed_since=None, named=None):
    """The live health events that concern any of the units (`unit_ids`: ids, or a query of them), open ones, and with
    `closed_since` those closed on or after that day too: a queryset, one row per event, in one query. `named`: the id of an
    event taken along whatever became of it (the one a record being corrected names)."""
    sites = Tank.all_objects.filter(pk__in=unit_ids).values('production_department__site_id')
    still = Q(closed_on__isnull=True) if closed_since is None else Q(closed_on__isnull=True) | Q(
        closed_on__gte=closed_since)
    found = Q(site_id__in=sites) & still & (Q(units__in=unit_ids) | Q(units__isnull=True))
    return HealthEvent.objects.filter(found if named is None else found | Q(pk=named)).distinct()


def open_events(units):
    """{unit id: [HealthEvent]} of every unit given: the open health events that concern it (`concerns`), in the
    events' own order. Two queries for all the units."""
    found = {unit.pk: [] for unit in units}
    by_site = defaultdict(list)
    for unit in units:
        if unit.production_department.site_id is not None:
            by_site[unit.production_department.site_id].append(unit)
    if not by_site:
        return found
    for event in HealthEvent.objects.filter(site_id__in=by_site, closed_on__isnull=True).prefetch_related('units'):
        named = {unit.pk for unit in event.units.all()}
        for unit in by_site[event.site_id]:
            if concerns(named, unit.pk):
                found[unit.pk].append(event)
    return found


def unanswered(user):
    """[HealthEvent] the observations somebody else than `user` reported and nobody has looked into: open, without a diagnosis, an
    assessment or a recommendation, and last written by whoever reported them; the oldest first."""
    return list(HealthEvent.objects.filter(
        Q(updated_by__isnull=True) | Q(updated_by=F('created_by')), kind=HealthEvent.Kind.OBSERVATION, closed_on__isnull=True,
        diagnosis='', recommendations='', assessed_on__isnull=True).exclude(created_by=user)
        .select_related('site').prefetch_related('units').order_by('date', 'created_at'))


def stopping_movements(site_ids, day):
    """[HealthEvent] of the sites whose fish stay where they are on `day` (LAW-3; dyrehelseforskriften § 9 and § 12): the
    live events of a disease that stops movements (diseases.STOPS_MOVEMENTS), suspected or confirmed on that day or
    before and not closed by it. THE one reader of it, for every write that takes fish into a site or out of one: read
    as the system, since such a disease binds whoever moves the fish (`movement_warning` says it as they may read it).
    The whole site, whichever units the event names (whether § 9 means the units alone is Mattilsynet's to say)."""
    if not site_ids:
        return []
    with sealing.system('a listed disease at a site stops its fish, whoever moves them'):
        return list(HealthEvent.objects.filter(site_id__in=site_ids, diagnosis__in=diseases.STOPS_MOVEMENTS, date__lte=day)
                    .filter(Q(closed_on__isnull=True) | Q(closed_on__gt=day)).select_related('site')
                    .order_by('site__name', 'date', 'pk'))


def movement_warnings(units, user):
    """[what `movement_warning` says] of the sites of `units` today, as `user` may read them: what a dialog that moves fish
    says before anybody has moved them. Each site by its own day, so a query per day the sites are on (one, as a rule)."""
    by_day = defaultdict(set)
    for unit in units:
        if unit.production_department.site_id is not None:
            by_day[local_today(unit)].add(unit.production_department.site_id)
    with sealing.as_viewer(user):
        return [movement_warning(event) for day, sites in sorted(by_day.items()) for event in stopping_movements(sites, day)]


def movement_warning(event):
    """What such an event says to who moves the fish; of one they may not read, the site and the rule alone (the
    sentences of a store of words: core.audit.sealed names the event)."""
    sealing.name(HealthEvent, [event.pk])
    params = {'site': event.site.name, 'date': shown_date(event.date)}
    if event.pk in sealing.hidden_among(HealthEvent, [event.pk]):
        what = _('A listed disease is suspected or confirmed at %(site)s.') % params
    elif event.confirmation == HealthEvent.Confirmation.CONFIRMED:
        what = _('%(disease)s is confirmed at %(site)s (health event of %(date)s).') % {
            **params, 'disease': event.get_diagnosis_display()}
    else:
        what = _('%(disease)s is suspected at %(site)s (health event of %(date)s).') % {
            **params, 'disease': event.get_diagnosis_display()}
    return f'{what} ' + _('No fish may be taken out of the site or into it, nor slaughtered, until Mattilsynet has ruled the '
                          'disease out or allowed it (dyrehelseforskriften § 9 and § 12).')


def ever_given(medicine):
    """Whether any treatment names this medicine, a voided one too, as stored whoever asks: a trial's treatment the person
    may not read was given with it all the same (the rule that keeps a used medicine what it was: Medicine.FIXED)."""
    with sealing.system('the rule that fixes a used medicine: the treatments that name it, wherever they are'):
        return Treatment.all_objects.filter(medicine=medicine).exists()


def running(treatment):
    """Whether a live treatment has days still to come: its last day is after today on the clock of its units' site."""
    return not treatment.is_deleted and treatment.end_date > earliest_today(treatment.units.all())


def never_said_given(treatment):
    """Whether a live course was planned before its first day, which has come, and nobody has said that it was given (`last_day_open`
    asks it from its last day on)."""
    units = list(treatment.units.all())
    return (not treatment.is_deleted and treatment.before_batch_id is None and treatment.end_confirmed_at is None
            and late.recorded_day(treatment) < treatment.start_date <= earliest_today(units))


def begins_by(day):
    """The courses still to begin (`courses.planned`) whose first day is no later than `day`, among those the person looking may see,
    the first to begin first."""
    found = (Treatment.objects.filter(before_batch__isnull=True, start_date__gte=local_today() - timedelta(days=1), start_date__lte=day)
             .select_related('medicine').prefetch_related('units__production_department__site').order_by('start_date', 'created_at'))
    return [treatment for treatment in found if courses.planned(treatment)]


def last_day_open(treatment):
    """Whether it is still to be said that a course was given as planned (the suggestions, A8): live, given here, its last day
    come on the clock of its units' site, planned ahead when it was recorded, and confirmed by nobody (`change_last_day`
    keeps the answer). Its withdrawal counts from the planned day all the while."""
    if treatment.is_deleted or treatment.before_batch_id is not None or treatment.end_confirmed_at is not None:
        return False
    units = list(treatment.units.all())
    recorded = max((day_of(treatment.created_at, unit) for unit in units), default=day_of(treatment.created_at, None))
    return recorded < treatment.end_date <= earliest_today(units)


def last_days_open(since=None):
    """The treatments the person looking may see whose last day is still to be confirmed (`last_day_open`), oldest first: what
    waits for a person with Treatments: Edit. Hidden ones are neither listed nor counted (core.sealing). `since`: only those
    whose last day is no older (a page that says how many wait never reads those of every year there was)."""
    asked = (Treatment.objects.filter(before_batch__isnull=True, end_confirmed_at__isnull=True,
                                      end_date__gte=F('created_at__date'), end_date__lte=local_today() + timedelta(days=1))
             .select_related('medicine').prefetch_related('units__production_department__site')
             .order_by('end_date', 'created_at'))              # a day to spare either way: a site's clock is not the company's
    if since is not None:
        asked = asked.filter(end_date__gte=since)
    return [treatment for treatment in asked if last_day_open(treatment)]


def enterable_again():
    """The treatments that may be entered again corrected, live or voided ones the person looking may see: given here, and not
    entered again yet (`record_treatment`'s `replaces`, once). The service judges the day and the fish once more."""
    return Treatment.all_objects.filter(before_batch__isnull=True).exclude(pk__in=entered_again())


def entered_again(pks=None):
    """The ids of the treatments that are entered again already, among `pks` when given: a query, as stored (whatever became of
    the new one, and whoever may read it: a treatment is entered again once)."""
    named = Q(replaces__isnull=False) if pks is None else Q(replaces__in=list(pks))
    return Treatment._base_manager.filter(named).values_list('replaces', flat=True)


def treatments_on(unit, first, last):
    """The live treatments of `unit` on any day from `first` to `last` (one with no last day still runs), first day
    first: the treatments a unit's water history marks (Tank › Water), one that goes on in it since its fish were moved there too
    (from that day: farm.health.courses.places), never one given before the fish came."""
    return [treatment for treatment in Treatment.objects.filter(
                courses.given_in([unit.pk]), start_date__lte=last, before_batch__isnull=True)
            .filter(Q(end_date__isnull=True) | Q(end_date__gte=first)).prefetch_related(*courses.PLACES).order_by('start_date')
            if courses.places(treatment).get(unit.pk, last + timedelta(days=1)) <= last]


def lice_counts(unit_ids, first, last):
    """The live sea-lice counts of these units from `first` to `last` (both included), as recorded (an experiment's raw
    data, experiments/rawdata.py), read through the sealed manager."""
    return LiceCount.objects.filter(unit__in=unit_ids, date__range=(first, last))


def event_sites():
    """The sites of the health events the person looking may see (a subquery for a list's choices: core.sealing)."""
    return HealthEvent.objects.values('site')


# ---- where a treatment's medicine came from (plan/medicine-stock/SPEC.md 4.1, 4.5, 4.7) -----------------------------
def event_of(pk, lock=False):
    """The health event `pk` with its site and its units, as the person looking may read it, or None; `lock`: locked for a write that
    rests on it, in the caller's transaction."""
    events = HealthEvent.objects.select_related('site').prefetch_related('units')
    return (events.select_for_update(of=('self',), no_key=True) if lock else events).filter(pk=pk).first()


def treatment_of(pk, lock=False):
    """A treatment by its id as the person looking may see it, voided ones too; None when it is hidden from them or
    gone. `lock`: its row locked (through all_objects, L8): where a taking meets its treatment's void and last day
    (plan/medicine-stock/SPEC.md 4.6)."""
    rows = Treatment.all_objects.filter(pk=pk).select_related('medicine')
    if lock:
        rows = rows.select_for_update(of=('self',))
    return rows.first()


def named(pks):
    """{str(treatment id): Treatment, with its medicine and its units} of these courses, voided ones too, as whoever is
    looking may read them: for a record that names a course."""
    return {str(each.pk): each for each in Treatment.all_objects.filter(pk__in=list(pks)).select_related(
        'medicine').prefetch_related('units')}


def guard_warnings():
    """What writes did to withdrawals and were gone past (WithdrawalAcknowledgement), as whoever is looking may read them."""
    return WithdrawalAcknowledgement.objects.all()


def treatment_works(pks):
    """{str(treatment id): the confidential works its records lie in} (core.sealing.works_of), as the caller reads (the
    store's Enter again asks it as the system: a taking is entered again within its work only, M2)."""
    from core import sealing
    return sealing.works_of(Treatment, list(pks))


def missing_details(medicine, source, supplier, amount=None, prescribed_by='', prescription_ref='',
                    prescribed_withdrawal=False, over=True):
    """What the medicine record of a treatment lacks of what the law asks of it, by field name; none without a medicine:
    where the medicine came from, or who supplied one brought for it; the amount used, once the course is `over` (nobody
    knows it before; a store treatment's is what is taken from the store, marked by itself); who prescribed a
    prescription-only medicine, the prescription's number and the withdrawal it gives, in degree-days or in days (one name for
    both: 'withdrawal_degree_days') (regulation (EU) 2019/6 Art. 108(2), akvakulturdriftsforskriften
    § 41 f, restkontrollforskriften § 8: LAW-6). THE rule of the paperwork warning (H1: gone past, never refused) and of the
    treatment's marker, which Complete the paperwork takes away."""
    if medicine is None:
        return []
    missing = []
    if not source:
        missing.append('medicine_source')
    elif source == MedicineSource.OUTSIDE and supplier is None:
        missing.append('outside_supplier')
    if over and amount is None and source != MedicineSource.STORE:
        missing.append('amount_value')
    if medicine.prescription_only:
        missing += [name for name, value in (('prescribed_by', prescribed_by), ('prescription_ref', prescription_ref))
                    if not (value or '').strip()]
        if not prescribed_withdrawal:
            missing.append('withdrawal_degree_days')
    return missing


def missing_paperwork(treatment):
    """missing_details of a stored treatment: what its marker says is missing today; nothing of one given before the
    fish came (its record is the supplier's)."""
    if treatment.before_batch_id is not None:
        return []
    return missing_details(treatment.medicine, treatment.medicine_source, treatment.outside_supplier_id,
                           treatment.amount_value, treatment.prescribed_by, treatment.prescription_ref,
                           treatment.prescribed_withdrawal, over=not running(treatment))


@dataclass(frozen=True)
class AmountUsed:
    """A treatment's amount used (plan/medicine-stock/SPEC.md 4.3): `how` says where it comes from: 'taken' (a store
    treatment's live takings, summed), 'not_taken' (a store treatment that took nothing yet: no value) or 'recorded'
    (typed on a treatment whose medicine was brought, came in medicated feed, or whose source is not recorded)."""
    value: Decimal = None
    unit: str = ''                  # an AmountUnit value, the lice report's
    how: str = 'recorded'


# The store counts a medicine in kg or L (inventory.models.Unit); the lice report's units of the same.
STORE_UNITS = {'kg': AmountUnit.KILO, 'l': AmountUnit.LITRE}


def amount_used(treatments):
    """{treatment id: AmountUsed}: a store treatment's amount is what its live takings took (the store hook, read as
    the caller reads: the lice report's system block counts a confidential taking too, L6), never typed; every other
    treatment's is as typed. Raises store.StoreUnavailable when a store treatment is asked and no store is registered."""
    from . import store
    stored = [treatment.pk for treatment in treatments if treatment.medicine_source == MedicineSource.STORE]
    taken = store.provider().taken(stored) if stored else {}
    found = {}
    for treatment in treatments:
        if treatment.medicine_source != MedicineSource.STORE:
            found[treatment.pk] = AmountUsed(treatment.amount_value, treatment.amount_unit, 'recorded')
        elif treatment.pk in taken:
            value, unit = taken[treatment.pk]
            found[treatment.pk] = AmountUsed(value, STORE_UNITS[unit], 'taken')
        else:
            found[treatment.pk] = AmountUsed(None, '', 'not_taken')
    return found


def treatment_units(pks):
    """{treatment id: [its units' codes]} of these treatments, as the person looking may see them (the store's lot page
    names a taking's treatment by its medicine and units: SPEC 6.1)."""
    found = defaultdict(list)
    for treatment_id, code in (Treatment.units.through.objects.filter(treatment_id__in=list(pks))
                               .order_by('tank__code').values_list('treatment_id', 'tank__code')):
        found[treatment_id].append(code)
    return dict(found)


def store_treatments_covering(medicine_id, day):
    """The live treatments of `medicine_id` whose medicine comes from the store and whose course covers `day`, as the
    person looking may see them, the newest first: what a voided taking whose treatment was voided may be entered again
    for (the one recorded in its place; the store's Enter again, SPEC 4.4, M2)."""
    return list(Treatment.objects.filter(medicine=medicine_id, medicine_source=MedicineSource.STORE,
                                         start_date__lte=day, end_date__gte=day).order_by('-created_at'))


def waiting_for_store(today):
    """The live store treatments that have taken nothing from the store yet and whose course has begun by `today`
    (the store's Overview: they wait for their medicine; SPEC 4.3, 8.3), as the person looking may see them, oldest
    first. The store's takings are followed by name (`draws`, the store's link to a treatment), never imported."""
    return list(Treatment.objects.filter(medicine_source=MedicineSource.STORE, start_date__lte=today)
                .exclude(draws__operation__is_deleted=False).select_related('medicine')
                .prefetch_related('units').order_by('start_date', 'created_at'))
