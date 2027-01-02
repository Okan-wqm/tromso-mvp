"""What a stock operation says wherever it is listed (a unit's drawer, Stock records in both looks): each line, the facts
of its own record (an escape's, a delivery's, a harvest's, an opening balance's), what the person went on past, who
recorded it and who voided it. One source of the words; the operation is read with `records.with_related`, and a harvest's
or a count correction's lines with their book kilos (farm.harvest.read.add_book)."""
from decimal import Decimal

from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core.people import recorder
from core.templatetags.dates import site_clock

from .. import words
from ..health import courses
from ..models import StockOperation
from ..models.harvest import HarvestPurpose
from ..models.stock import MovementKind, OperationKind
from ..templatetags.harvest import signed_kilos, signed_percent
from ..templatetags.stock import DASH, fish, grams, kilos, percent, signed
from .read import DEAD_DAYS


def lines_of(operation):
    """Its lines the person may read, in the order they were entered."""
    return sorted(operation.movements.all(), key=lambda line: line.pk)


def extras(line):
    """What a line says beside its fish, its average and its reason: the size class, the kilos weighed, the book."""
    said = [line.size_class] if line.size_class else []
    if line.measured_weight_kg:
        said.append(_('%(kilos)s weighed') % {'kilos': kilos(line.measured_weight_kg)})
    book = getattr(line, 'book', None)
    if line.kind == MovementKind.HARVEST and book:
        said.append(_('book %(book)s · %(difference)s (%(percent)s)') % {
            'book': kilos(book.kg), 'difference': signed_kilos(book.difference_kg),
            'percent': signed_percent(book.difference_pct)})
    return said


def line_said(line, unit=None):
    """One line: "TT-02 · B-2026-001: −20 fish · 80 g · Sick", its unit left out on that unit's own page (`unit`)."""
    place = '' if unit is not None and line.unit_id == unit.pk else f'{line.unit.code} · '
    if line.kind == MovementKind.WEIGHING:
        return f'{place}{line.batch.code}: ' + _('average %(weight)s') % {'weight': grams(line.avg_weight_g)}
    size, *rest = extras(line) if line.size_class else ('', *extras(line))
    return f'{place}{line.batch.code}: ' + ' · '.join(filter(None, [
        _('%(fish)s fish') % {'fish': signed(line.count_delta)} if not line.uncounted else '',      # said with its facts
        grams(line.avg_weight_g) if line.avg_weight_g else '', size, str(line.reason_label()) if line.reason else '', *rest]))


def death_said(line, day, site):
    """A mortality's line where the day's dead are listed beside an entry: "3 fish · Unknown · ola 07:40", with the date when
    it was entered on another day than the fish died on."""
    at = site_clock(line.operation.created_at, site)
    return ' · '.join([_('%(fish)s fish') % {'fish': fish(-line.count_delta)}, str(line.reason_label()),
                       f'{_name(line.operation.created_by)} '
                       f'{formats.date_format(at, "TIME_FORMAT" if at.date() == day else "DATETIME_FORMAT")}'])


def _share(of_fish):
    """The dead as a share of the fish, two decimals; one too small for them is said so, never as 0."""
    return _('under %(percent)s') % {'percent': percent(Decimal('0.01'), 2)} if of_fish < Decimal('0.01') else percent(of_fish, 2)


def _days(dead):
    """"40 in 7 days, 0.31 %", of fewer days where the count of the fish began inside them; "none recorded in 7 days"; and when
    somebody looked and found none (farm/stock/looked.py), on how many of the days."""
    days = {'days': len(dead.days)}
    if dead.total is None:
        return ngettext('none recorded in %(days)d day', 'none recorded in %(days)d days', len(dead.days)) % days
    if not dead.total:
        return ngettext('none dead, looked on %(looked)d of %(days)d day', 'none dead, looked on %(looked)d of %(days)d days',
                        len(dead.days)) % {**days, 'looked': sum(count is not None for count in dead.days)}
    return ngettext('%(fish)s in %(days)d day, %(percent)s', '%(fish)s in %(days)d days, %(percent)s', len(dead.days)) % {
        **days, 'fish': fish(dead.total), 'percent': _share(dead.percent)}


def dead_said(dead):
    """(the line, [the lines under it]) of the dead of a unit today and lately (read.deaths_lately; None: nothing to say), one
    source of the words for both looks of Production units. A day without a record is a dash and "none recorded", never 0: 0 is a
    day on which somebody looked and found none (farm/stock/looked.py)."""
    if dead is None:
        return DASH, []
    today = (_('none recorded today') if dead.today is None else _('looked today, none dead') if not dead.today
             else _('%(fish)s today, %(percent)s') % {'fish': fish(dead.today), 'percent': _share(dead.percent_today)})
    if dead.withheld:
        under = [_('%(days)d days: part of these days is in confidential work') % {'days': DEAD_DAYS}]
    elif dead.total is None:
        today, under = _days(dead), []
    else:
        under = [_days(dead)]
        if len(dead.days) > 1:
            under.append(_('day by day: %(counts)s') % {
                'counts': ' · '.join(DASH if count is None else fish(count) for count in dead.days)})
    if dead.cleaner is not None:
        cleaner, rest = dead_said(dead.cleaner)
        under.append(_('Cleaner fish: %(dead)s') % {'dead': ', '.join([cleaner, *rest[:1]])})
    return today, under


def not_for_food(harvest):
    """Where the fish of a harvest went when not to food, and why: ["Destruction, not for food", "Sick"]; [] for food."""
    return [] if harvest.purpose == HarvestPurpose.FOOD else [
        str(part) for part in (harvest.get_purpose_display(), harvest.get_loss_reason_display()) if part]


def facts(operation, lines):
    """The facts of its own record, a sentence each."""
    said = []
    escape, opening = operation.escape, operation.opening
    delivery, harvest = getattr(operation, 'delivery_record', None), getattr(operation, 'harvest_record', None)
    if escape is not None:
        said.append([_('Suspected escape') if escape.suspected else '',
                     _('number of fish not known, none have left the book') if any(line.uncounted for line in lines) else '', escape.cause,
                     _('found %(time)s') % {'time': formats.time_format(escape.found_time)} if escape.found_time else '',
                     escape.health_status,
                     _('%(fish)s recaptured') % {'fish': fish(escape.recaptured)}
                     if escape.recaptured is not None else ''])
    if operation.kind == OperationKind.CULL:
        said.append([operation.get_cull_method_display() or _('how they were killed is not recorded'), operation.cull_medicine or '',
                     _('killed by %(name)s') % {'name': operation.culled_by} if operation.culled_by else ''])
    if opening is not None and lines:
        said.append([_('Taken over: stocked on %(date)s') % {
            'date': formats.date_format(lines[0].batch.input_date, 'DATE_FORMAT')}, opening.document])
    if delivery is not None:
        said.append([_('To %(destination)s') % {'destination': delivery.destination}, delivery.destination_site_number])
    if harvest is not None:
        # fish that did not go to food say so and why, wherever they went: "To Fjord Slakteri" alone reads as food
        said.append([_('To %(facility)s') % {'facility': harvest.facility} if harvest.facility else words.NO_FACILITY,
                     *not_for_food(harvest), harvest.transport.name if harvest.transport else '', harvest.vessel])
    if operation.listed_disease_ack:                    # LAW-3
        said.append([_('Mattilsynet’s permission: %(permission)s') % {'permission': operation.mattilsynet_permission}
                     if operation.mattilsynet_permission else words.NO_PERMISSION_GIVEN])
    said += [[each] for each in courses.told(operation)]
    return [' · '.join(str(part) for part in parts if part) for parts in said]


def escape_notice(operation):
    """What is to be done at once after an escape is recorded: § 38 wants it told straight away, a suspicion as much as a
    certainty, and § 39 the fish caught again."""
    said = [_('Tell Fiskeridirektoratet now: an escape is reported at once, also when it is only suspected '
              '(akvakulturdriftsforskriften § 38). Their form is FD-1019, “Rømt eller mistanke om rømt fisk”, on fiskeridir.no; the '
              'notice is prepared under Production › Reports.')]
    if operation.escape.suspected:
        line = next(iter(operation.movements.all()))
        said.append(_('Count the fish: no fish have left the book. When the number is known, void this record and enter it again '
                      'with it.') if line.uncounted else
                    _('The number is an estimate: when the fish are counted, void this record and enter it again with the count.'))
    else:
        said.append(_('Start catching the fish again at once (§ 39).'))
    return ' '.join(said)


def origin(batch):
    """Where a batch's fish came from: "Smolt AS · 2026-117 · Mowi": the supplier, its batch number and the strain."""
    return ' · '.join(filter(None, [batch.supplier.name if batch.supplier else '', batch.supplier_batch_ref, batch.strain]))


ACCEPTED = ('over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'fallow_ack', 'listed_disease_ack', 'infection_ack')


def accepted(operation):
    """What the person went on past, in the words of the box they ticked."""
    said = [_('Handling warning acknowledged')] if operation.acknowledgements.all() else []
    return said + [str(StockOperation._meta.get_field(name).verbose_name) for name in ACCEPTED if getattr(operation, name)]


def _name(user):
    return recorder(user)


def voided_by(operation):
    return _('voided by %(name)s: %(reason)s') % {'reason': operation.void_reason, 'name': _name(operation.deleted_by)} \
        if operation.is_deleted else ''


def recorded(operation):
    """Who recorded it, their notes, and who voided it and why."""
    return ' · '.join(filter(None, [_('by %(name)s') % {'name': _name(operation.created_by)}, operation.notes,
                                    voided_by(operation)]))
