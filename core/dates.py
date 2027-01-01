"""A date typed into a page, the European way in every language (owner rule): dd.mm.yyyy, or ISO (2026-11-06) as an
address carries it, inside one window of dates (01.01.1900 to 31.12.2100). The one reading of a list's date filter
(?from=, ?to=, ?week=: `read_day`) and the rules every form's date and moment field follows (`install`, from core apps):
another shape (11/06/2026, 06-11-2026, a two-digit year) is never reinterpreted, a date outside the window is refused
(never a server error further on), a day the calendar does not have is told so, and a moment needs its time (never a silent
00:00). And the one reading of a time of day, of a time field as of a moment's (`clock_time`): HH:MM, and what can only mean
it (7.30, 0730)."""
import re
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_lazy as _

FIRST, LAST = date(1900, 1, 1), date(2100, 12, 31)
DAY_SHAPE = re.compile(r'^([0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})$')   # ASCII digits only
TIME_SHAPE = re.compile(r'([0-9]{1,2})[:.]([0-9]{2})(?:[:.]([0-9]{2}))?|([0-9]{2})([0-9]{2})')             # ASCII digits only
# A moment as a machine writes it, with its offset or the parts of its second: Django's own parser reads it.
MACHINE_MOMENT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}'
                            r'(?::[0-9]{2}\.[0-9]{1,6}|(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:?[0-9]{2}))')

SHAPE = _('Give the date as dd.mm.yyyy, e.g. 06.11.2026.')
MOMENT_SHAPE = _('Give the date and the time as dd.mm.yyyy HH:MM, e.g. 06.11.2026 09:19.')
OUTSIDE = _('Give a date from 01.01.1900 to 31.12.2100.')
NO_SUCH_DAY = _('There is no %(day)s in the calendar. Give the day first, then the month: dd.mm.yyyy, e.g. 06.11.2026.')
CLOCK_SHAPE = _('Give the time as HH:MM on the 24-hour clock, e.g. 07:30.')
MIDNIGHT = _('24:00 is 00:00 of the next day: give it so. A time is HH:MM on the 24-hour clock, e.g. 07:30.')


def inside(day):
    return day is not None and FIRST <= day <= LAST


def company_zone():
    """The company's time zone (settings.COMPANY_TIME_ZONE, checked when the server starts: farm.checks): the clock of a
    place without a site, never the server's UTC (settings.TIME_ZONE). A site reads its own (farm's zone_of)."""
    return ZoneInfo(settings.COMPANY_TIME_ZONE)


def company_today():
    """Today on the company's clock."""
    return timezone.localdate(timezone=company_zone())


def read_day(text, request=None):
    """The one day parser: the date in `text` (dd.mm.yyyy or ISO in ASCII digits, inside the window), or None. With `request`, a text that is not such a date
    is said back to the person (a list still answers, unfiltered by it)."""
    if not isinstance(text, str):                     # a number, a date object, a list: not a date typed
        return None
    text = text.strip()
    if not text:
        return None
    found = None
    if DAY_SHAPE.match(text):
        for shape in formats.get_format('DATE_INPUT_FORMATS'):
            try:
                found = datetime.strptime(text, shape).date()
                break
            except ValueError:
                continue
    if inside(found):
        return found
    if request is not None and DAY_SHAPE.match(text) and not _in_calendar(text):
        messages.error(request, NO_SUCH_DAY % {'day': text})
    elif request is not None:
        messages.error(request, gettext('“%(text)s” is not a date this page reads: give it as dd.mm.yyyy, e.g. 06.11.2026, '
                                        'from 01.01.1900 to 31.12.2100.') % {'text': text})
    return None


def clock_time(text, seconds=True):
    """The one reader of a time of day a person typed: HH:MM (or HH:MM:SS, as a time field also takes), and what can only
    mean one: 7.30 and 07.30, as a clock is written in Norwegian, and the four digits 0730. ValidationError for anything else,
    with the shape that is wanted; 24:00 (code 'midnight') is told what it is, for the day it ends is not the day it is on.
    Never guessed: one digit of minutes (7:5) may have lost one, and so may three digits (730). `seconds`: whether they may be
    given."""
    found = TIME_SHAPE.fullmatch(text.strip())
    if found is not None and (seconds or found[3] is None):
        hour, minute, second = int(found[1] or found[4]), int(found[2] or found[5]), int(found[3] or 0)
        if (hour, minute, second) == (24, 0, 0):
            raise ValidationError(MIDNIGHT, code='midnight')
        if hour < 24 and minute < 60 and second < 60:
            return time(hour, minute, second)
    raise ValidationError(CLOCK_SHAPE, code='invalid')


def read_time(text, seconds=True):
    """`clock_time` for who asks what the form will read, a dialog's preview (inventory's count dialog): None for what it
    refuses, and for anything that is not text."""
    try:
        return clock_time(text, seconds) if isinstance(text, str) else None
    except ValidationError:
        return None


def read_moment(text):
    """The one moment parser of an address (a chart's ?at=, a replay's start and end): the wall time in `text`, as the
    links write it (2026-11-06T09:19) or the European way (06.11.2026 09:19), its day read by read_day (so inside the
    window of dates) and its time by clock_time, to the minute, naive; None for anything else. The caller reads it on its
    site's clock and refuses a None."""
    day, _gap, clock = text.strip().replace('T', ' ', 1).partition(' ') if isinstance(text, str) else ('', '', '')
    day, at = read_day(day), read_time(clock, seconds=False)
    return None if day is None or at is None else datetime.combine(day, at)


STORED_MOMENT = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?[+-][0-9]{2}:[0-9]{2}$')


def read_iso(value):
    """An address carries a day or a moment as ISO (?date=2026-11-06, a new record opened from a plan): the box shows it
    as every other date (UI-12). A moment without its time stays a day, never 00:00; any other text stays as it is."""
    if isinstance(value, str) and value[:4].isdigit():
        try:
            return (datetime if ':' in value else date).fromisoformat(value.strip())
        except ValueError:
            pass
    return value


def stored_moment(text):
    """An instant the code wrote itself as ISO with its offset (a report's content, `found_at`), aware; None for anything
    else. Never for what a person typed: that is read_moment's, on a site's clock."""
    if not isinstance(text, str) or not STORED_MOMENT.match(text):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if inside(moment.date()) else None


def week_start(year, week):
    """The Monday of an ISO week, by the year the week is numbered in; ValueError for a week that year has not."""
    return date.fromisocalendar(year, week, 1)


PERIOD_KEY = re.compile(r'^([0-9]{4})(?:-W([0-9]{2})|-([0-9]{2}))?$')          # ASCII digits only


def read_period(key):
    """A period's key as an address writes it (2026-W45, 2026-11, 2026): ('week', its Monday), ('month', its first day) or
    ('year', 1 January), inside the window of dates; None for anything else (a week the year has not, month 13, year 1)."""
    found = PERIOD_KEY.match(key) if isinstance(key, str) else None
    if found is None:
        return None
    year, week, month = int(found[1]), found[2], found[3]
    try:
        if week is not None:
            grain, start = 'week', week_start(year, int(week))
        elif month is not None:
            grain, start = 'month', date(year, int(month), 1)
        else:
            grain, start = 'year', date(year, 1, 1)
    except ValueError:
        return None
    return (grain, start) if inside(start) else None


SKIPPED = _('This time does not exist on the site’s clock (the clocks go forward): choose another.')
REPEATED = _('This time happens twice on the site’s clock (the clocks go back): choose another.')


def on_clock(wall, zone):
    """The one check of a wall time on a clock: the aware moment that `wall` (naive) is on `zone`; ValidationError when the
    clocks skip it (code 'skipped', a spring night) or show it twice (code 'repeated', an autumn night)."""
    first, second = wall.replace(fold=0, tzinfo=zone), wall.replace(fold=1, tzinfo=zone)
    # through UTC: astimezone to its own zone changes nothing, so a skipped time would read back as itself
    if timezone.make_naive(first.astimezone(dt_timezone.utc), zone) != wall:     # first: in a gap the folds differ too
        raise ValidationError(SKIPPED, code='skipped')
    if first.utcoffset() != second.utcoffset():
        raise ValidationError(REPEATED, code='repeated')
    return first


def on_clock_or_earlier(wall, zone):
    """`on_clock`, but a wall time the clocks show twice (an autumn night) is the earlier of the two, not refused: for a
    moment that only names a neighbourhood (an alarm's opening in a link, the 12 hours each side of it). A skipped time
    is still refused (ValidationError, code 'skipped')."""
    try:
        return on_clock(wall, zone)
    except ValidationError as error:
        if error.code != 'repeated':
            raise
        return wall.replace(fold=0, tzinfo=zone)


def first_taken(wall, zone):
    """What a person is told of a time they typed that the clocks show twice (`on_clock_or_earlier` read it as the first of
    the two); '' for any other time."""
    try:
        on_clock(wall, zone)
    except ValidationError as error:
        if error.code == 'repeated':
            return gettext('%(moment)s happened twice that night (the clocks go back). The first of the two was taken.') % {
                'moment': formats.date_format(wall, 'DATETIME_FORMAT')}
    return ''


def pass_of(moment, zone):
    """Which of the two passes of a night the clocks go back a moment is on `zone`: 1 or 2; None for a time shown once."""
    local = timezone.localtime(moment, zone)
    if local.replace(fold=0).utcoffset() == local.replace(fold=1).utcoffset():
        return None
    return local.fold + 1


def on_clock_or_later(wall, zone):
    """`on_clock`, never refused, the later instant where there are two: a wall time the clocks show twice (an autumn
    night) is its second pass, and one they skip (a spring night) is read at the offset before the change, as far past
    the change as it was typed past its hour (02:30 is 03:30 summer time). For a moment kept as typed that a span is
    counted from and must never overstate: a feeding's time, from which the fish's fast is counted
    (farm.feeding.read.fed_moment; review 2 of core-fixes-2, L1)."""
    try:
        return on_clock(wall, zone)
    except ValidationError as error:
        return wall.replace(fold=1 if error.code == 'repeated' else 0, tzinfo=zone)


def on_clock_or_sooner(wall, zone):
    """`on_clock`, never refused, the earlier instant where there are two: a wall time the clocks show twice (an autumn
    night) is its first pass, and one they skip (a spring night) is read at the offset after the change, as far before the
    change as it was typed past its hour (02:30 is 01:30 winter time). For a moment kept as typed that a span is counted TO
    and must never overstate: a planned handling's time, to which the fish's fast is counted
    (farm.handling.fasting.handling_moment; REVIEW-06-08 L9)."""
    try:
        return on_clock(wall, zone)
    except ValidationError as error:
        return wall.replace(fold=0 if error.code == 'repeated' else 1, tzinfo=zone)


def on_clock_or_change(wall, zone):
    """`on_clock`, never refused, and never further on than the clock itself: a wall time the clocks show twice (an autumn
    night) is its first pass, and one they skip (a spring night) is the moment of the change, the first there is after it
    (02:30 is 03:00 summer time). For a span between two wall times, a planned shift's: its end is never before its start
    (hr.clock.span)."""
    try:
        return on_clock(wall, zone)
    except ValidationError as error:
        if error.code == 'repeated':
            return wall.replace(fold=0, tzinfo=zone)
    # read at the offset after the change a skipped time lies before it, at the offset before it after it: halved down to it
    before, after = (wall.replace(fold=fold, tzinfo=zone).astimezone(dt_timezone.utc) for fold in (1, 0))
    offset = before.astimezone(zone).utcoffset()
    while after - before > timedelta(seconds=1):
        middle = before + (after - before) // 2
        before, after = (middle, after) if middle.astimezone(zone).utcoffset() == offset else (before, middle)
    return after.replace(microsecond=0).astimezone(zone)


def _in_calendar(text):
    """Whether `text`, in an accepted shape, is a day the calendar has, inside the window or not (31.02.2027 is none)."""
    for shape in formats.get_format('DATE_INPUT_FORMATS'):
        try:
            datetime.strptime(text, shape)
            return True
        except ValueError:
            continue
    return False


def show_day(day):
    """A date as an input shows it: dd.mm.yyyy."""
    return formats.localize_input(day) if day else ''


def day_name(day):
    """A date inside a record's name (a model's `__str__`): dd.mm.yyyy in every language, as the pages and the activity log
    show dates. A name is text, so nothing after it can turn an ISO date round. A date not read back yet may be ISO text."""
    day = date.fromisoformat(day) if isinstance(day, str) else day
    return f'{day:%d.%m.%Y}' if day else ''


def moment_name(at, seconds=False):
    """A moment inside a record's name: dd.mm.yyyy HH:MM on the clock it carries (a site's, a wall clock's); a stored one,
    which carries UTC, on the company's clock."""
    if at is None:
        return ''
    if at.tzinfo is dt_timezone.utc:
        at = at.astimezone(company_zone())
    return f'{at:%d.%m.%Y %H:%M:%S}' if seconds else f'{at:%d.%m.%Y %H:%M}'


# A date or moment as the activity log stores it: the whole of a value, or one part of a label ("Feeding · T-01 · 2026-10-26 ·
# 12 kg"), a treatment's first and last day among them ("2026-10-26–2026-10-30"). Never one inside a person's own words ("Old
# system export 2026-11-01"). In a sentence the product wrote ("lot TL-1 (expires 2026-12-13): counted 475 kg") a date stands
# anywhere, but for the name of a lot, which may look like one.
_IN_A_SENTENCE = re.compile(r'(?<![\w.-])(?<!lot )(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d:\d\d(?::\d\d)?)(?:\.\d+)?([+-]\d\d:\d\d|Z)?)?'
                            r'()()()(?![\w-])')
_LOGGED = re.compile(r'(?:(?<= · )|^)(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d:\d\d(?::\d\d)?)(?:\.\d+)?([+-]\d\d:\d\d|Z)?'
                     r'|–(\d{4})-(\d\d)-(\d\d))?(?= · |$)')


def logged_dates(text, sentence=False):
    """A text of the activity log, stored with ISO dates, as a page shows it: dd.mm.yyyy, the moment with the offset it was
    stored with. `sentence`: the product's own words, a date anywhere in them; else only a date that is the whole of the
    value or a part of a label."""
    def shown(found):
        year, month, day, clock, offset, *last = found.groups()
        if last[0]:
            return f'{day}.{month}.{year}–{last[2]}.{last[1]}.{last[0]}'
        return ' '.join(part for part in (f'{day}.{month}.{year}', clock, offset and offset.replace('Z', '+00:00')) if part)
    return (_IN_A_SENTENCE if sentence else _LOGGED).sub(shown, text) if isinstance(text, str) else text


def weekday_day(day):
    """A day with its weekday, as a week's day header says it: the language's short weekday and dd.mm.yyyy
    ("Mon 23.11.2026", "man 23.11.2026", "Pzt 23.11.2026"). The one shape for a day in a week's columns, the server's and the islands'."""
    return f"{formats.date_format(day, 'D')} {formats.date_format(day, 'DATE_FORMAT')}" if day else ''


def _in_window(value):
    day = value.date() if isinstance(value, datetime) else value
    if day is not None and not inside(day):
        raise ValidationError(OUTSIDE, code='outside')


def install():
    """The rules of every form's date, time and moment field (called once, from core apps): the shared boxes, the shape said
    in the error, the window, a day the calendar does not have told so, the one reading of a time, and a moment's time
    required."""
    from .widgets import DayInput, MomentInput

    forms.DateField.widget = DayInput
    forms.DateTimeField.widget = MomentInput
    for field, shape in ((forms.DateField, SHAPE), (forms.DateTimeField, MOMENT_SHAPE), (forms.TimeField, CLOCK_SHAPE)):
        field.default_error_messages = {**field.default_error_messages, 'invalid': shape}
    forms.DateField.default_validators = [_in_window]
    forms.DateTimeField.default_validators = [_in_window]
    day_to_python, clock_to_python = forms.DateField.to_python, forms.TimeField.to_python
    moment_to_python = forms.DateTimeField.to_python

    def checked(self, text):
        """`text`, a day in an accepted shape that the calendar has; refused in words otherwise."""
        if not DAY_SHAPE.match(text):
            raise ValidationError(self.error_messages['invalid'], code='invalid')
        if not _in_calendar(text):
            raise ValidationError(NO_SUCH_DAY, code='no_such_day', params={'day': text})
        return text

    def day(self, value):
        if isinstance(value, str) and value.strip():
            checked(self, value.strip())
        return day_to_python(self, value)

    def clock(self, value):
        if isinstance(value, str) and value.strip():
            try:
                value = clock_time(value)
            except ValidationError as error:
                if error.code == 'invalid':                                 # the field's own words for what is no time
                    raise ValidationError(self.error_messages['invalid'], code='invalid') from None
                raise
        return clock_to_python(self, value)

    def moment(self, value):
        if isinstance(value, str) and value.strip():
            text = value.strip()
            day_part, _gap, clock_part = text.replace('T', ' ', 1).partition(' ')
            checked(self, day_part)
            if not clock_part.strip():
                raise ValidationError(self.error_messages['invalid'], code='invalid')
            if read_day(day_part) is None:                                  # a real date outside the window: before any
                raise ValidationError(OUTSIDE, code='outside')              # time-zone sum overflows on it
            if not MACHINE_MOMENT.fullmatch(text):
                try:
                    value = datetime.combine(read_day(day_part), clock_time(clock_part))
                except ValidationError as error:
                    if error.code == 'invalid':
                        raise ValidationError(self.error_messages['invalid'], code='invalid') from None
                    raise
        return moment_to_python(self, value)

    forms.DateField.to_python = day
    forms.TimeField.to_python = clock
    forms.DateTimeField.to_python = moment
