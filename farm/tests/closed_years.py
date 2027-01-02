"""Years of a farm's closed batches, for the tests that hold what a page or a save reads to the fish it is about: batches
stocked, fed and gone years ago, written straight in the database (their days are far outside the correction
window), as though the farm had recorded them then; and the count of the rows a block of code reads."""
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.db import connection

from .. import withdrawal_gate
from ..models import Batch, Feed, FeedingRecord, Medicine, MedicineWithdrawal, StockMovement, StockOperation, Treatment

FED_DAYS = 40


def close_batches(user, units, species, feed, today, years):
    """A batch a year in each of `units` for each of `years` (1: gone a year ago): 1,000 fish stocked, fed every day
    of FED_DAYS, bathed with a medicine whose withdrawal is counted in days and with one in degree-days (which no age ends
    by itself), given medicated feed no course covers, and all gone at the end. Returns the batches."""
    made, number = [], 900 + Batch.all_objects.count()
    with withdrawal_gate.opened('test fixture: years of closed batches written straight in the database'):
        medicated = Feed.objects.get_or_create(code='OLD-MED', defaults={
            'name': 'Old medicated', 'feed_type': 'medicated', 'pellet_size_mm': 4})[0]
        baths = []
        for name, rule in (('Old bath, days', {'days': 7}), ('Old bath, degree-days', {'degree_days': 100})):
            bath, made_now = Medicine.objects.get_or_create(name=name, defaults={
                'kind': 'lice', 'administration': 'bath', 'active_substance': 'azamethiphos', 'lice_report_code': 'AZAMETHIPHOS'})
            if made_now:
                MedicineWithdrawal.objects.create(medicine=bath, species=None, safety_margin_pct=0, note='', **rule)
            baths.append(bath)
        for year in years:
            for unit in units:
                first = today - timedelta(days=365 * year + FED_DAYS)
                last = first + timedelta(days=FED_DAYS)
                batch = Batch.objects.create(code=f'B-{first.year}-{number + len(made)}', species=species, input_stage='fry',
                                             origin='own_hatchery', provenance='farmed', input_date=first, medicine_before='none', created_by=user)
                for kind, day, count, weight, reason in (
                        ('input', first, 1000, Decimal(50), ''), ('mortality', first + timedelta(days=9), -10, None, 'disease'),
                        ('mortality', last, -990, None, 'disease')):
                    operation = StockOperation.objects.create(kind=kind, date=day, created_by=user)
                    StockMovement.objects.create(operation=operation, batch=batch, unit=unit, kind=kind, count_delta=count,
                                                 avg_weight_g=weight, reason=reason)
                FeedingRecord.objects.bulk_create(
                    FeedingRecord(unit=unit, date=first + timedelta(days=n), feed=feed, amount_kg=Decimal('0.5'), meals=1,
                                  created_by=user) for n in range(FED_DAYS))
                FeedingRecord.objects.create(unit=unit, date=first + timedelta(days=20), feed=medicated, amount_kg=1, meals=1,
                                             created_by=user)
                for days, bath in enumerate(baths, 12):
                    # its effect was said long ago: one still open is meant to be named until somebody says it
                    course = Treatment.objects.create(method='bath', medicine=bath, reason='sea_lice', created_by=user, effect_asked=False,
                                                      start_date=first + timedelta(days=days), end_date=first + timedelta(days=days))
                    course.units.set([unit])
                made.append(batch)
    return made


def _reader():
    """The function of the farm's own code that asks, and the first of another file it asks for: 'farm/stock/read.py:fish_now for
    farm/stock/views.py:production_units'."""
    frame, found = sys._getframe(2), []
    while frame is not None and len(found) < 2:
        path = Path(frame.f_code.co_filename)
        if path.is_relative_to(settings.BASE_DIR) and path.name != 'sealing.py' and path.parent.name != 'tests':
            path = path.relative_to(settings.BASE_DIR)
            if not found or not found[0].startswith(f'{path}:'):
                found.append(f'{path}:{frame.f_code.co_name}')
        frame = frame.f_back
    return ' for '.join(found) or 'the test'


@contextmanager
def rows_read():
    """A Counter of the rows the statements of the block give, by the function that asks for them."""
    found = Counter()

    def counted(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if sql.lstrip().startswith(('SELECT', 'WITH')):
            found[_reader()] += max(context['cursor'].rowcount, 0)
        return result
    with connection.execute_wrapper(counted):
        yield found
