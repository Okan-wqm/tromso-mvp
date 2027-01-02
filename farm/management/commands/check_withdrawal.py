from django.core.management.base import BaseCommand, CommandError
from django.utils import translation

from farm.health import cases, withdrawal
from farm.handling.withdrawal import harvest_from, leave_from
from farm.models import Batch, Tank
from farm.stock import read


def _end(until, approximate=False, delivery=False):
    """A withdrawal's end in the one wording of every page (harvest_from; a live delivery's own, leave_from), the day
    written as this command writes days: harvest from 2026-11-25, harvest from about 2026-11-25, end unknown; the fish
    may leave the farm from 2026-11-25."""
    return (leave_from if delivery else harvest_from)(until, approximate, shown=lambda day: day.isoformat())


class Command(BaseCommand):
    help = ('Works out the medicine withdrawal of the fish in every unit from scratch (the treatments, the stock '
            'ledger and the water samples) and lists the fish a withdrawal holds today, unit by unit, with the end and '
            'why (the fish that were exposed, where they were moved, and the fish that shared a unit with them); then '
            'every harvest and every live delivery already recorded inside a withdrawal (medicated fish that may have '
            'gone to food; fish destroyed or sent to ensilage are said to be), however it came to, and whether someone '
            'acknowledged it.')

    def add_arguments(self, parser):
        parser.add_argument('--listing', action='store_true', help=(
            'Write the same two lists as stable, sorted, tab-separated lines and nothing else: "held" (unit, batch, '
            'end, about, the withdrawal\'s source, why) and "inside" (the harvest\'s or live delivery\'s day, unit, '
            'batch, kind, fish, the batch the withdrawal is of, end, about, source). Made to be compared with a diff: '
            'run it before and '
            'after a change of the rule (a landing) on the same data and keep both files with the landing.'))
        parser.add_argument('--check', action='store_true', help=(
            'Fail (exit 1) when fish that may have gone to food left inside a withdrawal and nobody has acknowledged it: '
            'what the server asks once a day.'))
        parser.add_argument('--open-cases', action='store_true', help=(
            'Open a case for each of them that has none (farm/health/cases.py): it then stands on the harvest, both overviews and the '
            'Control centre until somebody has written who was told and what became of the fish. The one thing this command writes.'))

    def handle(self, *args, **options):
        with translation.override('en'):
            if options['listing']:
                return self.listing()
            self.held_now()
            self.unresolved()
            found = self.harvested_inside()
            if options['open_cases']:
                opened = cases.open_found(found)
                self.stdout.write(f'{opened} new case{"" if opened == 1 else "s"} opened of harvests and deliveries inside a withdrawal.')
            open_ones = withdrawal.unacknowledged(found) if options['check'] else []
        if open_ones:
            raise CommandError(
                f'{len(open_ones)} of them went to food, or may have, and nobody has acknowledged it. Decide with the vet and '
                'the responsible manager what is to be done about the fish, then say so: manage.py withdrawal_acknowledge '
                '--by <user name> --reason "<what was decided, and by whom>".')

    def unresolved(self):
        """The old courses whose end is unknown and which hold nobody any more (withdrawal rule 8)."""
        found = withdrawal.unresolved(ever=True)
        for batch, held in found:
            self.stdout.write(self.style.WARNING(f'Unresolved old course · {withdrawal.unresolved_text(batch, held)}'))
        if found:
            self.stdout.write(self.style.WARNING(
                f'{len(found)} unresolved old course{"" if len(found) == 1 else "s"}: the end is unknown and the '
                'fish are no longer held (Platform settings: an unknown withdrawal end holds for a number of days). '
                'Give each an end.'))

    def listing(self):
        """The two lists as lines that say the same for the same facts whatever the wording of the pages: ids are not
        written (codes and days are), the lines are sorted, and only what both the batch rule and the lots rule
        have is read (`of_units`, `harvests_inside`), so this file runs unchanged on a checkout of the rule before
        S-03 for the "before" listing."""
        units = list(Tank.objects.select_related('production_department__site').order_by('code'))
        stock = read.stock_of(units)                     # one fold for every unit
        stocked = [unit for unit in units if unit.pk in stock]
        held = withdrawal.of_units(stocked)
        codes = dict(Batch.all_objects.values_list('pk', 'code'))

        def end(until):
            return until.isoformat() if until is not None else 'unknown'

        def source(item):
            found = item.source
            day = found.start_date if hasattr(found, 'start_date') else found.date
            return f'{found._meta.model_name} of {day.isoformat()}'

        lines = [('held', unit.code, codes[item.batch_id], end(item.until), 'about' if item.estimated else '',
                  source(item), withdrawal.describe(item))
                 for unit in stocked for item in held.get(unit.pk, [])]
        # A line's kind (harvest, delivery) is read from the ledger, which every checkout has: a checkout before the
        # owner's decision 13 lists harvests only, so the "after" listing shows the deliveries it adds.
        lines += [('inside', each.line.operation.date.isoformat(), each.line.unit.code, each.line.batch.code,
                   str(each.line.kind), str(each.fish), each.batch.code, end(each.until),
                   'about' if each.approximate else '',
                   source(each.withdrawal))
                  for each in withdrawal.harvests_inside()]
        # The old courses of unknown end that hold nobody any more (rule 8): on a checkout that has them.
        lines += [('unresolved', codes[held.batch_id], source(held), withdrawal.describe(held))
                  for _batch, held in getattr(withdrawal, 'unresolved', lambda: [])()]
        for line in sorted(lines):
            self.stdout.write('\t'.join(line))

    def held_now(self):
        units = list(Tank.objects.select_related('production_department__site').order_by('code'))
        stock = read.stock_of(units)                     # one fold for every unit
        stocked = [unit for unit in units if unit.pk in stock]
        held = withdrawal.of_units(stocked)
        batches = Batch.all_objects.in_bulk({item.batch_id for items in held.values() for item in items})
        for unit in stocked:
            for item in held.get(unit.pk, []):
                self.stdout.write(f'{unit.code} · {batches[item.batch_id].code}: {_end(item.until, item.estimated)}. '
                                  f'{withdrawal.describe(item)}')
        self.stdout.write(self.style.SUCCESS(f'{len(held)} of {len(stocked)} units with fish are under a '
                                             f'medicine withdrawal.'))

    def harvested_inside(self):
        """Every harvest and every live delivery (the owner's decision 13 of 19.11.2026: a live delivery is a harvest
        also after the fact) that lies inside a withdrawal, each in its own words, and whether it was acknowledged."""
        found = withdrawal.harvests_inside()
        delivered = {each.operation_id for each in found if each.delivery}
        for each, rows in zip(found, withdrawal.acknowledgements(found)):
            line = each.line
            delivery = each.delivery
            acknowledged = self.acknowledged(rows, each.until, delivery)
            if each.own:
                whose = ''
            elif each.beside:
                whose = f' of {each.batch.code}, in the same unit'
            else:                # the fish harvested met it, or fish held with it, in another unit before (S-03)
                whose = f' of {each.batch.code}, through {each.hold.via_unit} shared with {each.hold.via_batch}'
            what = 'Live delivery' if delivery else 'Harvest'
            end = _end(each.until, each.approximate, delivery)
            recorded = f'It is recorded as “{each.not_for_food}”. ' if each.not_for_food else ''
            self.stdout.write(self.style.ERROR(
                f'{what} of {line.operation.date.isoformat()} from {line.unit.code} · {line.batch.code} '
                f'({each.fish} fish to {each.taken_to}) lies inside a withdrawal{whose} ({end}): '
                f'{withdrawal.describe(each.withdrawal)} {recorded}{acknowledged}'))
        harvests = len({each.same_harvest() for each in found if each.operation_id not in delivered})
        deliveries = len({each.same_harvest() for each in found if each.operation_id in delivered})
        # One count line of each, also when it is none: a run that says nothing of deliveries never reads as "none".
        if harvests:
            self.stdout.write(self.style.ERROR(f'{harvests} harvest{" lies" if harvests == 1 else "s lie"} inside a '
                                               'medicine withdrawal.'))
        else:
            self.stdout.write(self.style.SUCCESS('No harvest lies inside a medicine withdrawal.'))
        if deliveries:
            self.stdout.write(self.style.ERROR(
                f'{deliveries} live deliver{"y lies" if deliveries == 1 else "ies lie"} inside a medicine withdrawal.'))
        else:
            self.stdout.write(self.style.SUCCESS('No live delivery lies inside a medicine withdrawal.'))
        return found

    @staticmethod
    def acknowledged(rows, until, delivery=False):
        """How a harvest (a live delivery) inside a withdrawal ending `until` (None: unknown) was acknowledged: by the
        acknowledgement that covers that end (given for an end as late or later), else not, with the end the latest one
        was given for."""
        covering = withdrawal.covering(rows, until)
        if covering:
            return f'Acknowledged when {covering[0][0]}.'
        if rows:
            latest = max((given for _what, given in rows), key=lambda day: day.toordinal())
            return (f'Not acknowledged (acknowledged for {_end(latest, delivery=delivery)}; now '
                    f'{_end(until, delivery=delivery)}).')
        return 'Not acknowledged.'
