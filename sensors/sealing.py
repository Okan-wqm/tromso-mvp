"""How the sensors are sealed (core.sealing). What a probe is bound to is a standing fact of its place, like the feeding table
of a tank: while the place is in confidential work, its binding does not exist for someone not granted, and neither does
the channel it holds (it is hidden with the tank); on every other day, before and after, the binding, the channel and its
alarm rules are the farm's as if there were no such work, a start or an end inside it said in words (Binding.said). A
binding that lies wholly inside is the work's own, and a channel with no other stays hidden with it.

What is a record of its moment stays the work's for ever: a calibration and an alarm event by where the channel was then,
and the readings, which no manager returns: every read of them is cut at those times (sensors/withheld.py). A device is
plant, like a piece of equipment."""
from core.sealing import ABOUT, EXEMPT, declare


def declare_all():
    from . import models as m, withheld
    declare(m.Binding, part='water', unit='point__unit', system=('system', 'point__system'),
            day=('valid_from', 'valid_to'), standing=True)
    declare(m.Channel, part='water', held_by=('sensors.Binding', 'channel'))
    declare(m.Calibration, part='water', via=('channel',), lay=('sensors.Binding', 'channel', 'channel', 'valid_from'))
    declare(m.AlarmRule, part='water', via=('channel',))
    # By the place its channel was bound to when it opened, and its day (landing review 2, N1): a default rule of a
    # quantity has no channel to be sealed through, and a channel's history never seals an event about an open place
    # (the coordinator's decision, N3).
    declare(m.AlarmEvent, part='water', unit='binding__point__unit', system=('binding__system', 'binding__point__system'),
            day='opened_at')
    # A timer of the check, in the database viewer only: "past since" tells of every value from then on, "last found inside"
    # of those up to then, so it is hidden for good once its binding has met such work.
    declare(m.AlarmRuleWatch, part='water', unit='binding__point__unit',
            system=('binding__system', 'binding__point__system'), day=('past_since', 'clear_at'))
    # It names its channel by its number; the database viewer alone shows its rows as they are (every page: withheld.states).
    declare(m.ChannelState, part='water', mode=ABOUT, rows=withheld.told)
    declare(m.Device, mode=EXEMPT, reason='A device is plant on a site (a probe, a controller); what it measures where '
                                          'is its channels\' bindings, which are sealed.')
