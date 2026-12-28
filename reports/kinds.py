"""The reports a farm owes the Norwegian authorities: who gets each, on what basis, for what period, by when, and
how a person files it. One place, read by the due list, the pages and the exports (docs/regulatory-reports.md,
section 1, read on lovdata.no, Mattilsynet's reporting API and Altinn's form pages on 2026-11-03; the ways of filing again on
fiskeridir.no and mattilsynet.no on 2026-12-28, each report's by itself)."""
from dataclasses import dataclass
from datetime import date

from django.db import models
from django.utils.translation import gettext_lazy as _

from . import periods


class ReportKind(models.TextChoices):
    SEA_LICE = 'sea_lice', _('Sea lice')
    SMOLT = 'smolt', _('Smolt')
    CLEANER_FISH = 'cleaner_fish', _('Cleaner fish')
    BIOMASS = 'biomass', _('Monthly biomass')
    LAND_STOCK = 'land_stock', _('Yearly stock of a land site')
    SITE_IN_USE = 'site_in_use', _('Site taken into use')
    SITE_EMPTIED = 'site_emptied', _('Site emptied')
    SLAUGHTER_PLANNED = 'slaughter_planned', _('Planned slaughter')
    ESCAPE = 'escape', _('Escape')
    DISEASE = 'disease', _('Disease')
    WELFARE = 'welfare', _('Welfare event')


EVENT = 'event'
SITE, FACILITY = 'site', 'facility'


@dataclass(frozen=True)
class KindInfo:
    authority: str          # who receives it
    basis: str              # the regulation, as the authority cites it
    grain: str              # periods.WEEK, MONTH, YEAR or EVENT
    scope: str              # SITE or FACILITY
    channel: str            # where a person files it
    deadline: object = None  # period -> the deadline date; None for an event ("at once")
    deadline_text: str = ''
    way: str = ''           # the Channel the filing's form starts on ('' while the authority's way is not known)
    no_form_from: date = None  # from this day the authority takes no form for it: filed through one is refused


# From this month on the monthly report gives its losses and its fish per day, in the authorities' new categories
# (Mattilsynet, "Nye krav til rapportering av tap i oppdrett fra januar 2027", reviewed 09.11.2026: the first is January's,
# due 7 February 2027). A fact of the rule, not a setting: a period before it keeps the earlier form.
DAILY_LOSSES_FROM = date(2027, 1, 1)

# Fiskeridirektoratet takes the monthly biomass through its API alone: "I dag leverer innehaverne ... månedlige
# biomasserapporter manuelt via Altinn II. Altinn II avvikles i juni 2026, og etter dette vil det ikke lenger være mulig å sende inn
# biomasserapporter manuelt via skjema" (its Årsrapport 2025); "Rapporteringen foregår via API" (its page Biomasse, read
# 2026-12-28; no biomass form is on its page Skjema). A fact of the rule, not a setting, as the day above is.
BIOMASS_FORM_CLOSED = date(2026, 7, 1)

MATTILSYNET, FISKERIDIREKTORATET = 'Mattilsynet', 'Fiskeridirektoratet'

KINDS = {
    ReportKind.SEA_LICE: KindInfo(
        MATTILSYNET, 'lakselusforskriften § 10', periods.WEEK, SITE,
        _('Altinn: “Ukentlig rapportering av lakselus”, or Mattilsynet’s reporting API'),
        periods.tuesday_after, _('Tuesday of the next week'), way='altinn'),
    ReportKind.SMOLT: KindInfo(
        MATTILSYNET, 'akvakulturdriftsforskriften § 58', periods.MONTH, SITE,
        _('Altinn: “Månedsrapport settefisk”, or Mattilsynet’s reporting API'),
        periods.seventh_after, _('the 7th of the next month'), way='altinn'),
    ReportKind.CLEANER_FISH: KindInfo(
        MATTILSYNET, 'akvakulturdriftsforskriften § 44 jf. § 3 første ledd bokstav h', periods.MONTH, SITE,
        _('Altinn: “Månedlig rapportering for bruk av rensefisk”, or Mattilsynet’s reporting API'),
        periods.seventh_after, _('the 7th of the next month'), way='altinn'),
    ReportKind.BIOMASS: KindInfo(
        FISKERIDIREKTORATET, 'akvakulturdriftsforskriften § 44', periods.MONTH, SITE,
        _('Fiskeridirektoratet’s API only: its form closed in June 2026 and nobody can file it by hand. Have the system or the '
          'service provider that has access to the API send the figures of this report, and record its receipt here'),
        periods.seventh_after, _('the 7th of the next month'), way='api', no_form_from=BIOMASS_FORM_CLOSED),
    ReportKind.LAND_STOCK: KindInfo(
        FISKERIDIREKTORATET, 'akvakulturdriftsforskriften § 44a', periods.YEAR, SITE,
        _('Fiskeridirektoratet; confirm the form with Fiskeridirektoratet'),
        periods.seventh_after, _('7 January')),
    ReportKind.SITE_IN_USE: KindInfo(
        FISKERIDIREKTORATET, 'akvakulturdriftsforskriften § 44a', EVENT, SITE,
        _('Fiskeridirektoratet; confirm the form with Fiskeridirektoratet'), None, _('when it happens')),
    ReportKind.SITE_EMPTIED: KindInfo(
        FISKERIDIREKTORATET, 'akvakulturdriftsforskriften § 44a', EVENT, SITE,
        _('Fiskeridirektoratet; confirm the form with Fiskeridirektoratet'), None, _('when it happens')),
    ReportKind.SLAUGHTER_PLANNED: KindInfo(
        MATTILSYNET, 'restkontrollforskriften § 9a', periods.WEEK, FACILITY,
        _('Altinn: “Planlagt slakting av oppdrettsfisk” (filed by the slaughterhouse), or Mattilsynet’s reporting '
          'API'),
        periods.thursday_before, _('Thursday 24:00 of the week before, or when the fish start fasting if earlier'),
        way='altinn'),
    ReportKind.ESCAPE: KindInfo(
        FISKERIDIREKTORATET, 'akvakulturdriftsforskriften § 38', EVENT, SITE,
        _('Fiskeridirektoratet’s own site, fiskeridir.no › Skjema: “Rømt eller mistanke om rømt fisk - oppdretter” (form '
          'FD-1019, on Min side)'), None, _('at once'), way='form'),
    ReportKind.DISEASE: KindInfo(
        MATTILSYNET, 'dyrehelseforskriften § 7', EVENT, SITE,
        _('Altinn: “Varsel om velferdshendelse og listeført sykdom på oppdrettsfisk”'), None, _('at once'), way='altinn'),
    ReportKind.WELFARE: KindInfo(
        MATTILSYNET, 'akvakulturdriftsforskriften § 14', EVENT, SITE,
        _('Altinn: “Varsel om velferdshendelse og listeført sykdom på oppdrettsfisk”; e-mail to '
          'varsling.akvakultur@mattilsynet.no for an event during transport or at a slaughterhouse'),
        None, _('at once'), way='altinn'),
}

# The tabs of the Reports page in the source platform's order: the urgent notices (at once), then the scheduled reports.
URGENT = (ReportKind.WELFARE, ReportKind.DISEASE, ReportKind.ESCAPE, ReportKind.SITE_IN_USE, ReportKind.SITE_EMPTIED)
SCHEDULED = (ReportKind.SEA_LICE, ReportKind.BIOMASS, ReportKind.SMOLT, ReportKind.CLEANER_FISH,
             ReportKind.SLAUGHTER_PLANNED, ReportKind.LAND_STOCK)
PERIODIC = tuple(kind for kind, info in KINDS.items() if info.grain != EVENT)
EVENTS = tuple(kind for kind, info in KINDS.items() if info.grain == EVENT)
BY_FACILITY = tuple(kind for kind, info in KINDS.items() if info.scope == FACILITY)


def info(kind):
    return KINDS[ReportKind(kind)]
