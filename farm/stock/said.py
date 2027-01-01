"""What a stock operation says wherever it is listed (a unit's drawer, Stock records in both looks): each line, the facts
of its own record (an escape's, a delivery's, a harvest's, an opening balance's), what the person went on past, who
recorded it and who voided it. One source of the words; the operation is read with `records.with_related`, and a harvest's
or a count correction's lines with their book kilos (farm.harvest.read.add_book)."""
from django.utils import formats
from django.utils.translation import gettext as _

from core.templatetags.dates import site_clock

from .. import words
from ..models import StockOperation
from ..models.stock import MovementKind
from ..templatetags.harvest import signed_kilos, signed_percent
from ..templatetags.stock import fish, grams, kilos, signed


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
        _('%(fish)s fish') % {'fish': signed(line.count_delta)},
        grams(line.avg_weight_g) if line.avg_weight_g else '', size, str(line.reason_label()) if line.reason else '', *rest]))


def death_said(line, day, site):
    """A mortality's line where the day's dead are listed beside an entry: "3 fish · Unknown · ola 07:40", with the date when
    it was entered on another day than the fish died on."""
    at = site_clock(line.operation.created_at, site)
    return ' · '.join([_('%(fish)s fish') % {'fish': fish(-line.count_delta)}, str(line.reason_label()),
                       f'{_name(line.operation.created_by)} '
                       f'{formats.date_format(at, "TIME_FORMAT" if at.date() == day else "DATETIME_FORMAT")}'])


def facts(operation, lines):
    """The facts of its own record, a sentence each."""
    said = []
    escape, opening = operation.escape, operation.opening
    delivery, harvest = getattr(operation, 'delivery_record', None), getattr(operation, 'harvest_record', None)
    if escape is not None:
        said.append([_('Suspected escape') if escape.suspected else '', escape.cause,
                     _('found %(time)s') % {'time': formats.time_format(escape.found_time)} if escape.found_time else '',
                     escape.health_status,
                     _('%(fish)s recaptured') % {'fish': fish(escape.recaptured)}
                     if escape.recaptured is not None else ''])
    if opening is not None and lines:
        said.append([_('Taken over: stocked on %(date)s') % {
            'date': formats.date_format(lines[0].batch.input_date, 'DATE_FORMAT')}, opening.document])
    if delivery is not None:
        said.append([_('To %(destination)s') % {'destination': delivery.destination}, delivery.destination_site_number])
    if harvest is not None:
        said.append([*([_('To %(facility)s') % {'facility': harvest.facility}] if harvest.facility else
                       [words.NO_FACILITY, harvest.get_purpose_display()]),
                     harvest.transport.name if harvest.transport else '', harvest.vessel])
    if operation.listed_disease_ack:                    # LAW-3
        said.append([_('Mattilsynet’s permission: %(permission)s') % {'permission': operation.mattilsynet_permission}
                     if operation.mattilsynet_permission else words.NO_PERMISSION_GIVEN])
    return [' · '.join(str(part) for part in parts if part) for parts in said]


def origin(batch):
    """Where a batch's fish came from: "Smolt AS · 2026-117 · Mowi": the supplier, its batch number and the strain."""
    return ' · '.join(filter(None, [batch.supplier.name if batch.supplier else '', batch.supplier_batch_ref, batch.strain]))


ACCEPTED = ('over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'fallow_ack', 'listed_disease_ack')


def accepted(operation):
    """What the person went on past, in the words of the box they ticked."""
    said = [_('Handling warning acknowledged')] if operation.acknowledgements.all() else []
    return said + [str(StockOperation._meta.get_field(name).verbose_name) for name in ACCEPTED if getattr(operation, name)]


def _name(user):
    return user.get_username() if user else 'system'


def voided_by(operation):
    return _('voided by %(name)s: %(reason)s') % {'reason': operation.void_reason, 'name': _name(operation.deleted_by)} \
        if operation.is_deleted else ''


def recorded(operation):
    """Who recorded it, their notes, and who voided it and why."""
    return ' · '.join(filter(None, [_('by %(name)s') % {'name': _name(operation.created_by)}, operation.notes,
                                    voided_by(operation)]))
