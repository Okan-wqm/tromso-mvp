"""One unit after another: whoever walks a hall with a phone records the dead, a weight, a meal or a water sample of one unit
and goes to the next. The dialog offers it ("Save, then N-06"): the next unit with fish on the site, as the list of units
stands (department, then code). The last one offers nothing. What is entered is saved unit by unit; a round (farm/rounds.py)
saves them together."""
import uuid
from urllib.parse import urlencode

from django.utils.translation import gettext as _

from core import formprops
from core.crud import done

from .stock import read

NO_BREAK = '\u2011'          # the hyphen of a unit's code in the button: on a phone the words break, never the code


def offer(unit):
    """The save that goes on to the next unit, for the dialog's props (`again`); None at the last one."""
    then = read.next_with_fish(unit)
    if then is None:
        return None
    return formprops.again(_('Save, then %(unit)s') % {'unit': then.code.replace('-', NO_BREAK)}, then.pk)


def answer(request, back, address):
    """After a save: to the next unit's dialog when that was pressed (`address(id)`), which leads back to where the first was
    opened from; else `back`. The unit is the one the button named, even when its fish have left since: its dialog says so."""
    try:
        then = uuid.UUID(request.POST.get(formprops.AGAIN, ''))
    except ValueError:
        return done(request, back)
    url = address(then)
    return done(request, f'{url}{"&" if "?" in url else "?"}{urlencode({"next": back})}', stay=True)
