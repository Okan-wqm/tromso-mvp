"""The farm's dates, one rule for every daily record (a stock operation, a feeding, a water sample, a
movement of the store): today is the farm's own day, on the clock of the site (farm.models.site.zone_of),
never the UTC date of a browser; a record may be dated at most the correction window back (the platform owner's
setting, core.platform; 31 days until they set another) and never in the future, and the same window says how old a
record may be voided (owner decisions Q3 and Q-F4). A record
of a unit is on its site's clock; a movement of the store (inventory) on the clocks of the sites of its
storage locations."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from core import elapsed
from core.dates import company_zone
from core.platform import correction_window_days, window_way_out

from farm.models.site import Site, zone_of


def site_today(site):
    """Today on the site's clock, else the company's (a unit's production department may have no site)."""
    return timezone.localdate(timezone=zone_of(site))


def site_earliest(site):
    """The first day a record on the site may be dated (and the oldest one that may be voided)."""
    return site_today(site) - timedelta(days=correction_window_days())


def _site(unit):
    return unit.production_department.site if unit is not None else None


def sites_of(units):
    """The sites whose clocks the records of these units are dated on (None for a unit without a site)."""
    return [_site(unit) for unit in units]


def local_today(unit=None):
    """Today on the farm: on the clock of the unit's site, else the company's."""
    return site_today(_site(unit))


def earliest_today(units):
    """The earliest today among the units' sites, the company's when there are none: the one day the withdrawals of
    fish on sites of several clocks are worked out on (the fish are held the longest so), for a write's guard and for
    a page alike."""
    return min((local_today(unit) for unit in units), default=local_today())


def today_in(zone):
    """Today on the clock of this name (Site.timezone), the company's for None."""
    return timezone.localdate(timezone=ZoneInfo(zone) if zone else company_zone())


def one_today():
    """Today, when it is one day on every site's clock and on the company's; None while they show two."""
    days = {today_in(zone) for zone in [None, *Site.all_objects.order_by().values_list('timezone', flat=True).distinct()]}
    return days.pop() if len(days) == 1 else None


def earliest(unit=None):
    """The first day a record of the unit may be dated (and the oldest one that may be voided)."""
    return site_earliest(_site(unit))


def day_of(moment, unit):
    """The day `moment` falls on, on the clock of the unit's site (the company's for a unit without one)."""
    return moment.astimezone(zone_of(_site(unit))).date()


def start_of(day, unit):
    """The first moment of `day` on the clock of the unit's site (a handling's day starts its fast count; the day
    after a feeding without a time is when that feeding counts)."""
    return datetime.combine(day, time.min, tzinfo=zone_of(_site(unit)))


def end_of(day, unit):
    """The last moment of `day` on the clock of the unit's site: the moment before the next day starts there, in real
    time (core.elapsed), so a day whose clock goes back at its end ends on the second pass of that hour."""
    return elapsed.shifted(start_of(day + timedelta(days=1), unit), -timedelta(microseconds=1))


def shown_date(day):
    return formats.date_format(day, 'DATE_FORMAT')


def too_old(text, also=''):
    """A refusal by the correction window as a person can act on it (flow fault B-07): `text` (what is refused, with
    the days), `also` (another way for this kind of record: an opening balance for fish the farm already had), then
    whose setting the window is and where it is changed (core.platform.window_way_out). Every refusal by the window is
    worded here."""
    return ' '.join(part for part in (text % {'days': correction_window_days()}, also, window_way_out()) if part)


def opening_way_out():
    """Where fish that were on the farm before the window are registered: said when a stocking is refused by it."""
    from core import navigation
    return _('Fish the farm already had before then are registered as an opening balance (%(where)s), by the platform '
             'owner.') % {'where': navigation.trail('farm.view_openingbalance', _('Opening balances'))}


def check_date(day, units, also=''):
    """Refuses a date in the future or before the backdating window of any of the units (`also`: too_old's)."""
    check_site_date(day, sites_of(units), also)


def check_site_date(day, sites, also=''):
    """Refuses a date in the future or before the backdating window on the clock of any of the sites."""
    for site in sites:
        if day > site_today(site):
            raise ValidationError({'date': _('The date cannot be in the future.')})
        if day < site_earliest(site):
            raise ValidationError({'date': too_old(_('Operations can be dated at most %(days)d days back.'), also)})
