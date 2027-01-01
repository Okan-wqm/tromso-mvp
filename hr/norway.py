"""Norway's public holidays of a year, worked out from the calendar's rules and never stored here: the days of the Act on
public holidays (24 February 1995 no. 12, section 2) and of the Act on 1 and 17 May (26 April 1947 no. 1). The eves (Christmas
Eve, New Year's Eve, the Saturdays before Easter and Whitsun) are no public holidays. HR ticks the days to add to the
Holidays (hr.resources.scheduling.NorwayHolidaysView); nothing else reads this: what is a day off is what is stored there."""
from datetime import date, timedelta

from django.utils.translation import gettext_lazy as _

# (month, day) or the days after Easter Sunday
FIXED = (((1, 1), _('New Year’s Day')), ((5, 1), _('Labour Day')), ((5, 17), _('Constitution Day')),
         ((12, 25), _('Christmas Day')), ((12, 26), _('Second Day of Christmas')))
BY_EASTER = ((-3, _('Maundy Thursday')), (-2, _('Good Friday')), (0, _('Easter Sunday')), (1, _('Easter Monday')),
             (39, _('Ascension Day')), (49, _('Whit Sunday')), (50, _('Whit Monday')))


def easter(year):
    """Easter Sunday of the Gregorian calendar: the Sunday after the first full moon of the church's tables on or after
    21 March (the Meeus/Jones/Butcher form of the rule)."""
    golden, century, of_century = year % 19, year // 100, year % 100
    moon = (19 * golden + century - century // 4 - (century - (century + 8) // 25 + 1) // 3 + 15) % 30
    week = (32 + 2 * (century % 4) + 2 * (of_century // 4) - moon - of_century % 4) % 7
    late = (golden + 11 * moon + 22 * week) // 451
    month, day = divmod(moon + week - 7 * late + 114, 31)
    return date(year, month, day + 1)


def names():
    """Every name a year's list gives a day, two days' names together where they can fall on one (the years of this century)."""
    return tuple({name: None for year in range(2000, 2100) for _day, name in public_holidays(year)})


def public_holidays(year):
    """[(day, name)] in day order, one row a day: two that fall on one day (Whit Monday on 17 May 2027) share the row, since
    a day is a holiday once."""
    sunday, found = easter(year), {}
    for day, name in sorted([(date(year, *on), name) for on, name in FIXED]
                            + [(sunday + timedelta(days=after), name) for after, name in BY_EASTER], key=lambda each: each[0]):
        found.setdefault(day, []).append(str(name))
    return [(day, ', '.join(names)) for day, names in found.items()]
