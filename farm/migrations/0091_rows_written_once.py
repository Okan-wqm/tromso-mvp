# Written by hand: triggers on tables that are there; no column changes and no row is written.
"""The rows the stock, water and withdrawal models call "never edited" are held so by the database (SEC-6): until now by the
code's word alone, while from these rows the farm works out when fish that had a medicine may go to food. A correction stays
what it was: the operation, the sample or the probe day is voided and entered again.

A water sample's pH measured on another scale is put on the NBS scale again after a change of the formula, by `manage.py
rederive_ph` only, which logs each: its `ph` and `ph_converted_formula` may change, what was measured never."""
from django.db import migrations

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0090_last_day_confirmed'),
    ]

    operations = [
        WrittenOnce('stock_movements'),
        WrittenOnce('harvest_records'),
        WrittenOnce('escape_records'),
        WrittenOnce('delivery_records'),
        WrittenOnce('opening_balances'),
        WrittenOnce('handling_acknowledgements'),
        WrittenOnce('water_measurements', once=('is_deleted', 'deleted_at', 'deleted_by_id', 'void_reason'),
                    may_change=('ph', 'ph_converted_formula', 'version', 'updated_at', 'updated_by_id'),
                    people=('created_by_id', 'deleted_by_id')),
        WrittenOnce('probe_days', once=('voided_at', 'voided_by_id', 'void_reason')),
        WrittenOnce('probe_day_closings'),
        # the two notes of a catch-up in steps go with its last step
        WrittenOnce('probe_day_baselines', removable=True),
        WrittenOnce('probe_day_catch_ups', removable=True),
        WrittenOnce('withdrawal_floors', once=('lifted_at', 'lifted_by_id', 'lift_reason')),
    ]
