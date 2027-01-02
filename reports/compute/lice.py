"""The weekly sea-lice report (Mattilsynet, lakselusforskriften § 10; docs/regulatory-reports.md 1.2, 2.2): the sea
temperature, the lice counted per stage (the site's average is the mean of the cages' averages, Vedlegg 1 point 6),
the treatments of the week with their substances and amounts, and the answers of the person: whether a treatment was
given before the count, which treatments were given together, the suspicions of resistance and the sensitivity tests.

Read from the health records through their own reads (farm/health/read.py `lice_weeks`) and the stock ledger. The
report also compares the cages counted with the cages that held salmonids that week and does not call itself ready
while one that was due a count has none ("Snitt fra telling i alle merder"): a cage is due when 7 days have passed
since its last count, or since its fish came when they were never counted (14 below 4 °C; none for broodstock below 4 °C,
nor when every fish of the site is planned for slaughter within 14 days of the day it fell due, § 6; the rule is
farm/health/lice_due.py, which the Sea-lice counts page reads too). A count is of the fish that were in the cage: a cage emptied
and restocked starts again. A week in which no count fell due is filed without
counts."""
from datetime import timedelta

from django.db.models import Q
from django.utils.translation import gettext as _

from farm.health import lice as health_lice, lice_due, read as health_read
from farm.models import HandlingPlanItem, LiceCount, Medicine, StockOperation, Treatment
from farm.models.harvest import PlanKind
from farm.models.health import MEDICINAL, MedicineKind, TreatmentMethod, TreatmentReason
from farm.models.site import zone_of
from farm.stock import read
from farm.stock.dates import shown_date

from ..periods import OSLO
from . import stock
from .common import Result, identity, note, text, unit_number

STAGES = ('adult_females', 'mobile', 'attached')

# How the farm's treatment methods are the report's types (the mapping of the medicinal ones is unverified).
MEDICINAL_TYPE = {TreatmentMethod.IN_FEED: 'FORBEHANDLING', TreatmentMethod.BATH: 'BADEBEHANDLING',
                  TreatmentMethod.DIP: 'BADEBEHANDLING', TreatmentMethod.INJECTION: 'ANNEN_BEHANDLING'}
NON_MEDICINAL_TYPE = {TreatmentMethod.THERMAL: 'TERMISK_BEHANDLING', TreatmentMethod.MECHANICAL: 'MEKANISK_BEHANDLING',
                      TreatmentMethod.FRESHWATER: 'FERSKVANNSBEHANDLING', TreatmentMethod.OTHER: 'ANNEN_BEHANDLING'}
OTHER_SUBSTANCE = 'ANNET_VIRKESTOFF'


def week_treatments(site, period):
    """The sea-lice treatments of the site given on any day of the week: a treatment that spans two weeks is in both."""
    return (Treatment.objects.filter(reason=TreatmentReason.SEA_LICE, units__production_department__site=site,
                                     start_date__lte=period.end, end_date__gte=period.start)
            .select_related('medicine').prefetch_related('units__production_department').distinct()
            .order_by('start_date', 'created_at'))


def left_out(site, period):
    """The treatments of the site in the week with a sea-lice medicine given for another reason, which the report leaves
    out (farm.health.lice.left_out_of_lice_report): it says so, so that a reason chosen wrongly is caught before filing
    (audit F-083, F-239). What fish were given before they came is not this site's treatment."""
    found = (Treatment.objects.filter(medicine__kind=MedicineKind.LICE, before_batch__isnull=True, units__production_department__site=site,
                                      start_date__lte=period.end, end_date__gte=period.start)
             .exclude(reason=TreatmentReason.SEA_LICE).select_related('medicine')
             .prefetch_related('units__production_department').distinct().order_by('start_date', 'created_at'))
    return [treatment for treatment in found if health_lice.left_out_of_lice_report(treatment.medicine, treatment.reason)]


def _left_out_warnings(site, period, warnings):
    for treatment in left_out(site, period):
        units = sorted(unit.code for unit in treatment.units.all() if unit.production_department.site_id == site.pk)
        warnings.append(_('The treatment with %(medicine)s in %(units)s from %(start)s to %(end)s was recorded for '
                          '“%(reason)s”, not for sea lice, so it is not in this report: if it was given against sea '
                          'lice, void it and record it again with the reason “%(sea_lice)s”.') % {
            'medicine': treatment.medicine, 'units': ', '.join(units), 'start': shown_date(treatment.start_date),
            'end': shown_date(treatment.end_date), 'reason': treatment.get_reason_display(),
            'sea_lice': TreatmentReason.SEA_LICE.label})


def depth_samples(site, period):
    """The samples of the week's sea temperature (farm.health.lice_due.depth_samples)."""
    return lice_due.depth_samples(site, period.start, period.end)


def sea_temperature(site, period, problems):
    """(°C, the ids of the samples it is the mean of): the week's temperature at 3 m depth, which § 6 asks for
    (farm.health.lice_due.sea_temperature). With none, the report says which sample to take rather than take a typed number."""
    temperature, samples = lice_due.sea_temperature(site, period.start, period.end)
    if temperature is None:
        note(problems, _('%(site)s has no sea temperature at 3 m depth for the week: record a water sample at a depth '
                         'point of 3 m (Operations › Water chemistry).') % {'site': site})
    return temperature, samples


def compute(site, period, report):
    problems, warnings = [], []
    units = stock.site_units(site)
    salmonids = lice_due.salmonid_ids()
    held = lice_due.held(units, period.start, period.end, salmonids)
    if not held:
        problems.append(_('No unit of the site held salmonids in the week: the report has nothing to file.'))
    temperature, samples = sea_temperature(site, period, problems)
    if zone_of(site) != OSLO:
        warnings.append(_('%(site)s keeps another clock than Oslo’s: the week and its samples are the site’s, the '
                          'authority’s week is Oslo’s.') % {'site': site})
    counts = _counts(site, units, period, problems, warnings)
    due = lice_due.of_site(site, units, held, period.start, period.end, temperature, salmonids)
    _coverage(units, due, counts, problems, warnings)
    treatments = _treatments(site, units, report, counts, problems, warnings, period, salmonids)
    _left_out_warnings(site, period, warnings)
    content = {
        'kind': 'sea_lice', 'period': period.key, 'identity': identity(site, problems),
        'temperature_c': text(temperature, 1), 'samples': samples, 'counts': counts['content'],
        'treatments': treatments,
        'resistance_suspicions': [
            {'substance': row.substance, 'other_substance': row.other_substance or None, 'cause': row.cause,
             'other_cause': row.other_cause or None} for row in report.resistance_suspicions.all()],
        'sensitivity_tests': [
            {'tested_on': row.tested_on.isoformat(), 'laboratory': row.laboratory, 'substance': row.substance,
             'other_substance': row.other_substance or None, 'result': row.result}
            for row in report.sensitivity_tests.all()],
    }
    return Result(content, problems, warnings, scope(site, period, units), _questions(content['treatments']))


def _questions(treatments):
    """The open questions the week's treatments rest on: the amount of a medicinal treatment is the product's, and the
    authority asks for the active substance's (Q1, R03); a medicated feed and an injection are given the types the
    authority has not defined (Q2, R04)."""
    found = []
    if any(row['medicinal'] for row in treatments):
        found.append('Q1')
    if any(row['type'] == 'FORBEHANDLING' or row['description'] == 'Injeksjon' for row in treatments):
        found.append('Q2')
    return found


# The version of the rows scope() reads (reports.compute.SCOPE_VERSIONS): 2 adds the earlier counts and the harvest plans
# and their harvests (F-206) and the lice medicines given for another reason (F-239).
SCOPE_VERSION = 2


def scope(site, period, units=None, version=SCOPE_VERSION):
    """The rows the week's figures are read from (for the fingerprint), without computing them; of `version` 1 for a
    report filed before version 2 (reports.compute.SCOPE_VERSIONS)."""
    units = units if units is not None else stock.site_units(site)
    if version == 1:
        return stock.scope_rows(units, period.end) + [
            ('lice_counts', LiceCount.all_objects.filter(unit__in=units, date__gte=period.start, date__lte=period.end)),
            ('treatments', Treatment.all_objects.filter(reason=TreatmentReason.SEA_LICE,
                                                        units__production_department__site=site,
                                                        start_date__lte=period.end, end_date__gte=period.start)
             .distinct()),
            ('medicines', Medicine.all_objects.filter(treatments__in=week_treatments(site, period)).distinct()),
            ('water_samples', depth_samples(site, period)),
        ]
    plans = HandlingPlanItem.all_objects.filter(kind=PlanKind.HARVEST, unit__in=units,
                                                date__lte=period.end + timedelta(days=lice_due.SLAUGHTER_DAYS))
    return stock.scope_rows(units, period.end) + [
        ('lice_counts', LiceCount.all_objects.filter(unit__in=units, date__gte=period.start, date__lte=period.end)),
        # What decides whether a cage was due a count: its earlier counts and the harvest plans of § 6 (F-206).
        ('earlier_lice_counts', LiceCount.all_objects.filter(unit__in=units, date__lt=period.start)),
        # Only plans the § 6 exception can read: dated up to SLAUGHTER_DAYS after the week (a later plan cannot cover a
        # count due in it), with the harvests they were recorded as (a harvest voided after filing reopens its plan).
        ('harvest_plans', plans),
        ('harvest_plan_operations', StockOperation.all_objects.filter(plan_items__in=plans).distinct()),
        # The treatments for sea lice, and those with a sea-lice medicine the report leaves out and says so (F-239).
        ('treatments', Treatment.all_objects.filter(
            Q(reason=TreatmentReason.SEA_LICE) | Q(medicine__kind=MedicineKind.LICE), before_batch__isnull=True,
            units__production_department__site=site, start_date__lte=period.end, end_date__gte=period.start).distinct()),
        ('medicines', Medicine.all_objects.filter(treatments__in=week_treatments(site, period)).distinct()),
        ('water_samples', depth_samples(site, period)),
    ]


# ---- the counts ---------------------------------------------------------------------------------------------
def _counts(site, units, period, problems, warnings):
    """The week's counts (farm/health/read.py): the latest of each cage counted, the site's average per stage."""
    found = LiceCount.objects.filter(unit__in=units, date__gte=period.start, date__lte=period.end)
    year, week = period.iso
    the_week = next((item for item in health_read.lice_weeks(found) if (item.year, item.week) == (year, week)), None)
    if the_week is None:
        return {'content': None, 'units': set(), 'week': None}
    for count in the_week.small_samples:
        warnings.append(_('%(unit)s: %(fish)d fish counted on %(date)s, where the regulation asks for %(least)d in '
                          'this week.') % {'unit': count.unit.code, 'fish': count.fish_counted,
                                           'date': shown_date(count.date), 'least': the_week.minimum_fish})
    if the_week.area_unknown:
        warnings.append(_('%(site)s has no sea-lice limit area (Facility › Sites): the stricter limit and the larger '
                          'sample are applied.') % {'site': site})
    if the_week.over_limit:
        warnings.append(_('The site’s average of adult female lice, %(average)s, is not below the limit of '
                          '%(limit)s (lakselusforskriften § 8).') % {'average': text(the_week.adult_females, 3),
                                                                    'limit': f'{the_week.limit.normalize():f}'})
    content = {
        'cages': [{'number': unit_number(count.unit), 'date': count.date.isoformat(), 'fish': count.fish_counted,
                   'count': str(count.pk), **{stage: text(count.per_fish(stage), 3) for stage in STAGES}}
                  for count in the_week.counts],
        **{stage: text(the_week.average(stage), 3) for stage in STAGES},
    }
    return {'content': content, 'units': {count.unit_id for count in the_week.counts}, 'week': the_week}


def _coverage(units, due, counts, problems, warnings):
    """A cage that held salmonids and was due a count has one, unless an exception of § 6 holds: `due`, as
    farm/health/lice_due.py works it out for the Sea-lice counts page too."""
    names = {unit.pk: unit for unit in units}
    for kind, unit_id, day, before in due.remarks:
        if kind == lice_due.GAP:
            warnings.append(_('%(unit)s was counted on %(date)s and before that on %(last)s: the regulation asks for '
                              'a count at least every %(days)d days (§ 6).') % {
                'unit': names[unit_id].code, 'date': shown_date(day), 'last': shown_date(before),
                'days': due.interval.days})
        else:
            warnings.append(lice_due.taken_over(names[unit_id], day))
    if not due.on:
        if counts['content'] is None:
            warnings.append(_('By the records here no count fell due in the week: it is filed with the temperature and '
                              'without counts.') if due.unknown else
                            _('No count fell due in the week: it is filed with the temperature and without counts.'))
        return
    if due.exception:
        if due.exception == lice_due.SLAUGHTER:
            warnings.append(due.excepted())
        return                                  # broodstock below 4 °C is not counted
    for unit_id in sorted(due.on, key=lambda pk: names[pk].code):
        problems.append(_('%(unit)s held salmonids and was due a count by %(date)s: count it, or the site’s average '
                          'is not of every cage.') % {'unit': names[unit_id].code, 'date': shown_date(due.on[unit_id])})


# ---- the treatments -----------------------------------------------------------------------------------------
def _treatments(site, units, report, counts, problems, warnings, period, salmonids):
    answers = {answer.treatment_id: answer for answer in report.treatment_answers.all()}
    by_unit_day = {}
    if counts['week'] is not None:
        by_unit_day = {count.unit_id: count.date for count in counts['week'].counts}
    cages_of = _Cages(units, salmonids)
    rows = []
    treatments = list(week_treatments(site, period))
    # a store treatment's amount is what it took from the store (plan/medicine-stock/SPEC.md 4.3), read in this
    # report's system block, a confidential taking too (L6)
    amounts = health_read.amount_used(treatments)
    for treatment in treatments:
        treated = {unit.pk for unit in treatment.units.all() if unit.production_department.site_id == site.pk}
        first_day = max(treatment.start_date, period.start)
        whole, cages = cages_of.treated(treated, first_day)
        if cages == 0:
            note(problems, _('The treatment of %(date)s was of no unit that held salmonids: the report cannot say how many '
                             'cages were treated.') % {'date': shown_date(treatment.start_date)})
        answer = answers.get(treatment.pk)
        before, ambiguous = _before_count(treatment, treated, by_unit_day)
        if answer is not None:
            before = answer.done_before_count
        elif ambiguous:
            problems.append(_('Say whether the treatment of %(date)s was given before the count (the Treatments tab): '
                              'the count was taken on the day it ended.') % {'date': shown_date(treatment.start_date)})
        if health_read.never_said_given(treatment):
            warnings.append(_('The treatment of %(date)s was planned before that day, and nobody has said that it was given: say it on '
                              'Treatments, or void it if it was not.') % {'date': shown_date(treatment.start_date)})
        row = {'treatment': str(treatment.pk), 'start': treatment.start_date.isoformat(),
               'end': treatment.end_date.isoformat(), 'whole_site': whole, 'cages': cages,
               'before_count': before, 'combination': answer.combination if answer is not None else None}
        row.update(_kind(treatment, problems, amounts[treatment.pk]))
        rows.append(row)
    if any(row['medicinal'] for row in rows):
        # § 10 c asks for the amount of active substance; the amount recorded is the product's (unverified which is meant).
        warnings.append(_('The amount of a medicinal treatment is the amount used of the product; Mattilsynet asks for the '
                          'amount of the active substance: confirm which it wants.'))
    groups = {}
    for row in rows:
        if row['combination'] is not None:
            groups.setdefault(row['combination'], []).append(row)
    for number, members in sorted(groups.items()):
        if len(members) < 2:
            problems.append(_('Combination %(number)d is of one treatment: a combination is of at least two.') % {
                'number': number})
    return rows


class _Cages:
    """Which cages of the site held salmonids on a day, and how many of them a treatment was of: a treatment is recorded by its
    day alone, and the fish may have been moved on that day, before it or after it (HRP-4)."""

    def __init__(self, units, salmonids):
        self.units, self.salmonids, self.presence = {unit.pk for unit in units}, salmonids, None

    def _read(self):
        here = read.Presence.of_units(self.units)
        self.batches = lice_due.of_species({batch_id for _unit_id, batch_id in here.timelines}, self.salmonids)
        self.presence = read.Presence.of_batches(self.batches, moves=True)

    def _at_end(self, day):
        return {unit_id for unit_id in self.units
                if any(self.presence.count_at_end(unit_id, batch_id, day) > 0 for batch_id in self.batches)}

    def treated(self, treated, day):
        """(whether the whole site was treated, the number of cages treated or None for the whole site) of a treatment of the units
        `treated` on `day`. The cages: those treated that held salmonids at any moment of the day. The whole site: every cage
        that held them at the day's start was treated, and so was every one that holds them at its end, or its fish came
        that day from treated cages."""
        if self.presence is None:
            self._read()
        held = {unit_id for unit_id in self.units if self.presence.batches_during(unit_id, day) & self.batches}
        cages = len(held & treated)
        start, end = self._at_end(day - timedelta(days=1)), self._at_end(day)
        whole = cages > 0 and start <= treated and all(
            self._from(treated, unit_id, day) for unit_id in end - treated)
        return whole, None if whole else cages

    def _from(self, treated, unit_id, day):
        """Whether every salmonid of the unit, empty at the day's start, came that day from units of `treated`."""
        for batch_id in self.presence.batches_during(unit_id, day) & self.batches:
            sources = {left for left, entered, batch in self.presence.moves[day] if entered == unit_id and batch == batch_id}
            if not sources or not sources <= treated:
                return False
        return True


def _before_count(treatment, treated, count_days):
    """(whether the treatment was given before the count, whether that cannot be told): before when it ended before
    every count of its cages that week; ambiguous when one was taken on its last day (the records carry no times)."""
    days = [day for unit_id, day in count_days.items() if unit_id in treated]
    if not days:
        return False, False
    if any(day == treatment.end_date for day in days):
        return False, True
    return all(day > treatment.end_date for day in days), False


def _kind(treatment, problems, amount):
    """The treatment's type in the report, and for a medicinal one its substance, strength and amount (`amount`:
    farm.health.read.AmountUsed, what a store treatment took or what was typed)."""
    if treatment.method not in MEDICINAL:
        if treatment.method == TreatmentMethod.OTHER and not treatment.notes.strip():
            note(problems, _('Describe the treatment of %(date)s (Operations › Health): “other” is described in the '
                             'report.') % {'date': shown_date(treatment.start_date)})
        return {'medicinal': False, 'type': NON_MEDICINAL_TYPE[treatment.method], 'description': (
            treatment.notes if treatment.method == TreatmentMethod.OTHER else None), 'substance': None}
    medicine = treatment.medicine
    kind = MEDICINAL_TYPE[treatment.method]
    when = shown_date(treatment.start_date)
    code = medicine.lice_report_code
    if not code:
        note(problems, _('%(medicine)s has no substance in the lice report (Reference data › Medicines): the treatment '
                         'of %(date)s cannot be reported.') % {'medicine': medicine, 'date': when})
    if medicine.strength_value is None:
        note(problems, _('%(medicine)s has no strength (Reference data › Medicines).') % {'medicine': medicine})
    if amount.how == 'not_taken':
        note(problems, _('The treatment of %(date)s has taken nothing from the store yet (Operations › Health): the '
                         'report asks for the amount used.') % {'date': when})
    elif amount.value is None:
        note(problems, _('The treatment of %(date)s has no amount used (Operations › Health): the report asks for it.')
             % {'date': when})
    return {
        'medicinal': True, 'type': kind,
        'description': 'Injeksjon' if treatment.method == TreatmentMethod.INJECTION else None,
        'substance': {
            'type': code or None, 'other': medicine.active_substance if code == OTHER_SUBSTANCE else None,
            'strength': {'value': text(medicine.strength_value, 3), 'unit': medicine.strength_unit or None},
            'amount': {'value': text(amount.value, 3), 'unit': amount.unit or None},
        },
    }
