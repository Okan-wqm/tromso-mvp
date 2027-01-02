"""The platform owner's settings as the rest of the code reads them (core.models.PlatformSettings): the one place each is
read, so a rule that depends on one cannot read it its own way.

- `correction_window_days()`: how far back a daily record may be dated and how old a record may be voided (farm/stock/
  dates.py applies it; every message that names the days reads it here), and `window_way_out()`, the sentence every
  refusal by the window ends with: whose setting it is and where it is changed;
- `plan_horizon_days()`: how many days ahead a production plan walks a batch's growth;
- `feed_plan_rules()`: the feed plan's margin after a target, its days for a batch without a target, its warning days,
  its order margin and the days an order is to cover (inventory/feed_plan.py);
- `feeding_ack_percent()`: above which share of the biomass a day's feed is asked again (farm/feeding/services.py), and
  `ration_ack_factor()`: above how many times the day's ration, of fish with a feeding table;
  `weigh_days()`: when an estimated weight is old enough to say "weigh soon" and "weigh now" (farm/feeding/read.py);
- `capacity_high_percent()`: above which share of its capacity a unit is nearly full (farm/stock/read.py);
- `ration_default_temperature_c()`: the temperature a ration is read at without a measured one, a profile or the
  species' optimum; `ration_temperature_max_age_hours()`: how long a measured one gives the ration before a profile
  does;
- `clock_tolerance_seconds()`: how far ahead a water value may be stamped and still count as fresh;
- `report_weighing_days()`, `duty_soon_days()`: the reports' (reports/compute/biomass.py, reports/duties.py);
  `task_ahead_days()`: how far ahead a repeating task's tasks are made (tasks/services.py); `share_ending_days()`: how long
  before it ends the lead of an experiment is told of a share's end (experiments/read.py); `oxygen_tolerance()`: the
  share an oxygen's two units may differ by (farm/water/read.py); `salted_rules()`: when a unit marked fresh water looks
  salted (alarms/sources.py); `device_offline_intervals()`: when a device is offline, and
  `calibration_soon_days()`: how long before its day a probe's calibration is said (sensors/read.py);
  `least_weighed_fish()`, `weight_spread_percent()`: the fewest fish a weighing is not asked about, and how far the weights of
  a unit's fish spread (farm/stock/sampled.py); `least_feed_per_growth()`: the least feed that can give a kilo of growth
  (farm/stock/unusual.py);
  `round_by_hour()`, `round_named_until_hour()`: by which hour of a site's day its daily round is done, and until which hour of the
  next day a forgotten one is named (farm/stock/looked.py);
  `server_silent_minutes()`: when the farm's server counts as silent (core/server.py);
- `sea_unit_max_fish()`, `cage_max_density()`, `fallow_months()`: the fish one unit at sea may hold, the density of salmon and
  rainbow trout in an open cage and the fallow of a site at sea, all the law's figures until the owner sets another
  (farm/stock/at_sea.py); `chitin_months()`: the months between two courses of a chitin synthesis inhibitor in the feed on a
  site (farm/health/chitin.py);
- `plan_batch_cells()`: how many days of the shift schedule one paint may plan (hr.services.plan_shifts);
- `second_approval_required(kind)`: whether an acknowledgement of that kind waits for a second person (the kinds are
  APPROVALS); the hook of the withdrawal acknowledgement calls it with 'withdrawal';

- `in_force()` and `as_they_were(kept)`: every setting as it is now, kept with what was decided by them (a filed report:
  reports.models.ReportSnapshot.rules), and what is worked out again read by those, not by a setting changed since.

Inside a request the row is read once (PlatformSettingsMiddleware opens the memo, saving the row drops it): a page asks
for the window once per row it lists, and its queries must not grow with its rows. Outside a request (a command, the
alarm loop) every call reads the row."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from datetime import timedelta
from decimal import Decimal

# The acknowledgements a second person may be asked to approve: {kind: the setting's column}.
APPROVALS = {'withdrawal': 'second_approval_withdrawal'}

_memo = ContextVar('platform_settings', default=None)


def current():
    """The settings row; inside a request, the one read first in it."""
    from .models import PlatformSettings
    held = _memo.get()
    if held is None:
        return PlatformSettings.get()
    if 'row' not in held:
        held['row'] = PlatformSettings.get()
    return held['row']


def open_memo():
    """Starts a request's memo; returns the token `close_memo` takes."""
    return _memo.set({})


def close_memo(token):
    _memo.reset(token)


def forget():
    """Drops the memo's row (it was just saved): the next read in this request reads it again."""
    held = _memo.get()
    if held is not None:
        held.pop('row', None)


def _settings():
    """The fields of the row that are settings: neither its key and bookkeeping nor what no one edits."""
    from .models import AuditedModel, PlatformSettings
    kept = {field.name for field in AuditedModel._meta.fields}
    return [field for field in PlatformSettings._meta.concrete_fields
            if field.editable and not field.primary_key and field.name not in kept]


def in_force():
    """{setting: value} of every setting as it is now, as JSON holds it (a decimal as its digits)."""
    row = current()
    values = {field.name: getattr(row, field.name) for field in _settings()}
    return {name: str(value) if isinstance(value, Decimal) else value for name, value in values.items()}


@contextmanager
def as_they_were(kept):
    """What is worked out inside reads the settings `kept` holds (`in_force()`, taken then). One it does not name, made
    since, is read as it is now."""
    row = copy(current())
    for field in _settings():
        if field.name in kept:
            setattr(row, field.name, field.to_python(kept[field.name]))
    token = _memo.set({'row': row})
    try:
        yield
    finally:
        _memo.reset(token)


def correction_window_days():
    """How many days back a daily record may be dated, and how old a record may be voided."""
    return current().correction_window_days


def clock_tolerance_seconds():
    """How far ahead of the server's clock a water value may be stamped and still count as fresh (farm/water/freshness.py)."""
    return current().clock_tolerance_seconds


def report_weighing_days():
    """How many days before a month's end a weighing still counts as the month's biomass (reports/compute/biomass.py)."""
    return current().report_weighing_days


def duty_soon_days():
    """How many days before its deadline a yearly duty is due soon (reports/duties.py)."""
    return current().duty_soon_days


def task_ahead_days():
    """How many days ahead a repeating task's tasks are made (tasks/services.py)."""
    return current().task_ahead_days


def share_ending_days():
    """How many days before a share of an experiment ends its lead is told so (experiments/read.py, `shares_ending`)."""
    return current().share_ending_days


def oxygen_tolerance():
    """The share (0.10 for 10 %) an oxygen typed in mg/L and in % may differ by before neither is trusted
    (farm/water/read.py)."""
    return Decimal(current().oxygen_tolerance_pct) / 100


def calculated_co2_counts():
    """Whether a CO₂ nobody measured, worked out past the critical limit, is critical as a measured one is; else it is a warning
    (farm/water/worked_co2.py)."""
    return current().calculated_co2_counts


def salted_rules():
    """(the window, the least time between its first and last proof) of a unit marked fresh water that looks salted
    (alarms/sources.py; the owner's decision of 2026-12-02), as timedeltas."""
    row = current()
    return timedelta(days=row.salted_window_days), timedelta(hours=row.salted_spread_hours)


def device_offline_intervals():
    """How many of its expected intervals a device may miss before it is offline (sensors/read.py)."""
    return current().device_offline_intervals


def calibration_soon_days():
    """How many days before its calibration day a probe is said to be due (sensors/read.py calibration_days)."""
    return current().calibration_soon_days


def round_by_hour():
    """The hour of a site's day from which a unit with fish and no look for dead fish that day is said (farm/stock/looked.py)."""
    return current().round_by_hour


def round_named_until_hour():
    """The hour of a site's day until which yesterday's forgotten round is still said (farm/stock/looked.py)."""
    return current().round_named_until_hour


def server_silent_minutes():
    """How many minutes after the server's heartbeat last spoke it counts as silent (core/server.py)."""
    return current().server_silent_minutes


def sea_unit_max_fish():
    """The most production fish one unit at sea holds without a question (farm/stock/at_sea.py; akvakulturdriftsforskriften
    § 47a: 200 000)."""
    return current().sea_unit_max_fish


def cage_max_density():
    """The most kilos of salmon or rainbow trout a cubic metre of an open cage holds without a question
    (farm/stock/at_sea.py; akvakulturdriftsforskriften § 25 second paragraph: 25)."""
    return current().cage_max_density


def fallow_months():
    """How many months a site at sea stands without production fish after a production cycle (farm/stock/at_sea.py;
    akvakulturdriftsforskriften § 40 fifth paragraph: at least two)."""
    return current().fallow_months


def chitin_months():
    """How many months pass on a site from the end of one course of a chitin synthesis inhibitor in the feed to the next,
    whichever of them was given (farm/health/chitin.py; akvakulturdriftsforskriften § 15a: at least six)."""
    return current().chitin_months


def plan_batch_cells():
    """How many days of the shift schedule may be planned in one go (one request's bound)."""
    return current().plan_batch_cells


def unknown_withdrawal_days():
    """How many days after a course's last day a medicine withdrawal whose end is unknown holds fish, at least."""
    return current().unknown_withdrawal_days


def minimum_withdrawal_degree_days():
    """The least degree-days a withdrawal holds that no product text gives: one the vet has set, and one whose end is
    unknown (LAW-4; restkontrollforskriften § 9b: 500; 0: the farm has none)."""
    return current().minimum_withdrawal_degree_days


def unknown_withdrawal_rules():
    """(the days, the degree-days) an unknown withdrawal end holds, whichever is later, in one read of the row."""
    row = current()
    return row.unknown_withdrawal_days, row.minimum_withdrawal_degree_days


def off_text_withdrawal():
    """(how many times the product text's withdrawal one given in a larger dose or for another length counts, the least
    degree-days of one whose text says none), in one read of the row ((EU) 2019/6 art. 115: 1.5 and 25)."""
    row = current()
    return row.off_text_withdrawal_factor, row.off_text_withdrawal_degree_days


def same_substance_days():
    """Within how many days the same substance given to the same fish again is asked about (farm/health/repeated.py)."""
    return current().same_substance_days


def treatment_effect_days():
    """How many days after its last day a treatment's effect is an open item while nobody has said it (farm/health/effect.py)."""
    return current().treatment_effect_days


def plan_horizon_days():
    """How many days ahead a production plan looks (farm/harvest/forecast.py)."""
    return current().plan_horizon_days


def feed_plan_rules():
    """The feed plan's rules (inventory/feed_plan.py) in one read of the row: (the days a batch is fed on after its target
    weight is reached, the days a batch without a target is counted over, how many days before an order-by day the plan
    warns, the days before the stock runs out a delivery should arrive, the days from its arrival an order is to cover)."""
    row = current()
    return (row.feed_plan_margin_days, row.feed_plan_default_days, row.feed_plan_warning_days,
            row.feed_plan_order_margin_days, row.feed_plan_cover_days)


def feeding_ack_percent():
    """Above which share (%) of the fish's biomass, estimated at the start of the day, the day's feed is asked again."""
    return current().feeding_ack_percent


def ration_ack_factor():
    """Above how many times the ration its feeding table gives the fish a day's feed is asked again."""
    return current().ration_ack_factor


def capacity_high_percent():
    """Above which share (%) of its capacity a unit is nearly full: its bar on a card is ticked there and amber above it."""
    return current().capacity_high_percent


def weigh_days():
    """(the days since the last measured weight after which a page says "weigh soon", and "weigh now")."""
    row = current()
    return row.weigh_soon_days, row.weigh_now_days


def expiry_warning_days():
    """How many days before a lot's expiry the Storage overview lists it as expiring (inventory/read.py)."""
    return current().expiry_warning_days


def signin_wait():
    """(wrong passwords before a wait, the first wait in seconds, the longest in seconds) of core/signin.py."""
    row = current()
    return row.signin_tries, row.signin_wait_seconds, row.signin_wait_max_minutes * 60


def signin_log_days():
    """For how many days the record of sign-ins is kept (core/signin.py)."""
    return current().signin_log_days


def unusual_loss_percent():
    """Above how many percent of a batch's fish in a unit a loss, or a recount, is asked about (farm/stock/unusual.py)."""
    return current().unusual_loss_percent


def unusual_weight_percent():
    """How many percent from the estimate a weight entered is asked about (farm/stock/unusual.py)."""
    return current().unusual_weight_percent


def least_weighed_fish():
    """A weighing of fewer fish than these is asked about, and said wherever its weight is used (farm/stock/sampled.py)."""
    return current().least_weighed_fish


def weight_spread_percent():
    """How far the weights of the fish of one unit spread: their coefficient of variation in % (farm/stock/sampled.py)."""
    return current().weight_spread_percent


def least_feed_per_growth():
    """The least feed (kg) that can give a kilo of growth: a weight that would need less is asked about (farm/stock/unusual.py)."""
    return current().least_feed_per_growth


def unusual_dose_percent():
    """How many percent from what its dose gives an amount of medicine is asked about (farm/health/dose.py)."""
    return current().unusual_dose_percent


def unusual_bath_percent():
    """How many percent above its dose the medicine of a bath is asked about (farm/health/dose.py)."""
    return current().unusual_bath_percent


def ration_default_temperature_c():
    """The temperature (°C) a ration is read at without a measured one, a temperature profile or the species' optimum
    (farm/feeding/ration.py StandIn; the owner, 2026-12-01)."""
    return current().ration_default_temperature_c


def ration_temperature_max_age_hours():
    """How many hours a measured temperature gives a ration before a temperature profile in force gives it instead
    (farm/feeding/ration.py Policy; REVIEW-06-08 L8)."""
    return current().ration_temperature_max_age_hours


def degree_day_rules():
    """The degree-days' rules as farm/water/degree_days.py reads them, in one read of the row: (the hours of a day that
    must hold a good reading before a probe's day counts, the seconds one reading stands for the water, the measured
    days before a gap that cap an assumed temperature, the °C a probe's day and the day's samples may differ before it
    is said)."""
    row = current()
    return row.sensor_day_hours, row.sensor_hold_seconds, row.assumption_cap_days, row.probe_sample_tolerance_c


def window_way_out():
    """What to do about a record older than the correction window, said with every refusal by the window (flow fault
    B-07: "Operations can be dated at most 31 days back." was a dead end): whose setting the window is and where it is
    changed, by the menu's own names, so the sentence follows the menu."""
    from django.utils.translation import gettext as _

    from . import navigation
    return _('The correction window is the platform owner’s setting: it is changed in %(where)s.') % {
        'where': navigation.trail('core.view_platformsettings', _('Platform settings'))}


def second_approval_required(kind):
    """Whether an acknowledgement of `kind` (one of APPROVALS) must be approved by a second person before what it was
    given for counts. An unknown kind is a programming error, never a quiet no."""
    if kind not in APPROVALS:
        raise ValueError(f'No second-approval setting for {kind!r}: one of {sorted(APPROVALS)}.')
    return getattr(current(), APPROVALS[kind])

