"""Chitin synthesis inhibitors against sea lice (LAW-11; akvakulturdriftsforskriften § 15a, read on lovdata.no on 2026-11-03): one
given in the feed is not used on the same site again before six months have passed since the last course, whichever of them it
was, and none is used on a site nearer than 1000 m to a shrimp field. Both are said in the treatment's dialog and gone past with
its box, never refused: the months are the platform owner's (`core.platform.chitin_months`), the distance is one only a person
can read on Fiskeridirektoratet's map."""
from dataclasses import dataclass

from django.utils.translation import gettext as _, ngettext

from core import platform, sealing
from farm.models import Medicine, Treatment
from farm.models.health import LiceSubstance, TreatmentMethod
from farm.stock.at_sea import months_after
from farm.stock.dates import shown_date

from . import withdrawal

SUBSTANCES = (LiceSubstance.DIFLUBENZURON, LiceSubstance.TEFLUBENZURON)


@dataclass(frozen=True)
class TooSoon:
    """A course within the months of another on the site: the nearest one, said without its day and its medicine to who may not
    read it (it counts all the same: the rule is of the site)."""
    site: object
    course: Treatment
    months: int
    later: bool = False                      # the other course is after this one, which is recorded late

    warning = ''                             # not a handling warning: nothing is stored but the log entry
    critical = True

    def key(self):
        return f'chitin:{self.course.pk}:{self.course.start_date}:{self.course.end_date}'

    def message(self):
        sealing.name(Treatment, [self.course.pk])        # words kept in the log are judged by the course they name
        if withdrawal.hidden_rows(Treatment, [self.course.pk]):
            said = _('A chitin synthesis inhibitor was given in the feed at %(site)s in the same period. The days are not '
                     'shown: you may not see the fish of all its units.') % {'site': self.site.name}
        elif self.later:
            said = _('%(medicine)s was given in the feed at %(site)s from %(date)s.') % {
                'medicine': self.course.medicine, 'site': self.site.name, 'date': shown_date(self.course.start_date)}
        else:
            said = _('%(medicine)s was given in the feed at %(site)s until %(date)s.') % {
                'medicine': self.course.medicine, 'site': self.site.name, 'date': shown_date(self.course.end_date)}
        return said + ' ' + ngettext(
            'A chitin synthesis inhibitor is not used on a site again before %(months)s month has passed, whichever of them '
            'it was (akvakulturdriftsforskriften § 15a).',
            'A chitin synthesis inhibitor is not used on a site again before %(months)s months have passed, whichever of them '
            'it was (akvakulturdriftsforskriften § 15a).', self.months) % {'months': self.months}


@dataclass(frozen=True)
class ShrimpFields:
    """The distance nobody but a person can say: confirmed with the dialog's box."""
    site: object
    medicine: Medicine

    warning, critical = '', False

    def key(self):
        return f'shrimp:{self.site.pk}:{self.medicine.pk}'

    def message(self):
        return _('Is %(site)s at least 1000 m from the nearest shrimp field on Fiskeridirektoratet’s map? %(medicine)s is not '
                 'used nearer than that (akvakulturdriftsforskriften § 15a).') % {
            'site': self.site.name, 'medicine': self.medicine}


def asked(units, first, last, medicine, without=None):
    """What a course of `medicine` in `units` from `first` to `last` asks: [ShrimpFields, TooSoon] of its site, or nothing when it
    is no chitin synthesis inhibitor. Courses that share a day with it are the same round, given cage by cage.
    `without`: the id of a treatment this one is entered in place of, which counts no more."""
    if medicine is None or medicine.lice_report_code not in SUBSTANCES or not units:
        return []
    site = units[0].production_department.site
    if site is None:
        return []
    found = [ShrimpFields(site, medicine)]
    if first is None or medicine.administration != TreatmentMethod.IN_FEED:
        return found
    months, last = platform.chitin_months(), max(first, last or first)
    with sealing.system('the courses of a chitin synthesis inhibitor on a site: every one counts'):
        rows = list(Treatment.objects.filter(
            method=TreatmentMethod.IN_FEED, medicine__lice_report_code__in=SUBSTANCES,
            units__production_department__site=site, end_date__gt=months_after(first, -months),
            start_date__lt=months_after(last, months)).exclude(start_date__lte=last, end_date__gte=first).exclude(pk=without)
            .select_related('medicine').order_by('end_date', 'pk').distinct())
    if not rows:
        return found
    before = [row for row in rows if row.end_date < first]
    return [*found, TooSoon(site, before[-1] if before else rows[0], months, later=not before)]
