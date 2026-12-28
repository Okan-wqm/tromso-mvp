"""What the data map (core.datamap) cannot read from the code, for the farm tables that are not tabs: the dialogs that
write them through the stock, feeding, water and health services, and the pages that show them. A tab, a row list a
tab saves and a many-to-many link of a tab's form come from the code and need nothing here, unless something about
them is not in the code (a column no form has, a form field that is not a column)."""
from core.datamap import Screen, computed, dynamic, elsewhere, gap, given, information, machine, no, system

from .feeding import views as feeding
from .forms import stock as stock_forms
from .forms.feeding_protocol import BandRowForm, ProtocolTableForm
from .forms.health import LastDayForm
from .forms.water import MEASURED, RoundForm, RoundRowForm, SampleVoidForm, WaterSampleForm
from .models.water import BASIS_COLUMNS, BASIS_SAMPLE
from .harvest import views as harvest
from .health import views as health
from .resources.feeding_protocol import FeedingProtocolResource
from .resources.system import SystemResource
from .resources.tank import TankResource
from .stock import opening, records, views as stock
from .water import views as water

TOKEN = "the form's one-time token: the same form sent twice records once"
VOIDED = system('the reason typed in the void dialog')
LEDGER = 'a ledger is never edited: a mistake is voided and recorded again'
PROTOCOL_TABLE = 'farm:feedingprotocol_table'

# The dialogs of the stock: each is a form of its own, and the stock service writes the operation and its lines.
STOCK_DIALOGS = (stock_forms.MortalityForm, stock_forms.CullForm, stock_forms.WeighingForm, stock_forms.TransferForm,
                 stock_forms.LegForm, stock_forms.GradingForm, stock_forms.OutputForm, stock_forms.HarvestForm,
                 stock_forms.DeliveryForm, stock_forms.EscapeForm, stock_forms.CountCorrectionForm,
                 stock_forms.InputLineForm)
STOCK_WRITE = (stock.stock_input, stock.record_operation)

# Columns that came with the source's tables and stay in the database, off the pages: nothing stored is dropped.
KEPT_AS_IT_CAME = ('facilities', 'settings', 'metadata')
NO_MEANING = 'has no meaning in this program: nothing writes or reads it. What came with the source is kept'
SITE_STATUS = 'yes for every site: its Status says whether it is in use. What came with the source is kept'
ITS_NOTES = 'its Notes hold what there is to say. What came with the source is kept'

# How a changed system or parent was entered (farm/forms/loop.py): asked on the form, kept as the periods.
MOVED = {'loop_moved_at': 'when a changed system or parent took effect: written to the periods (farm/loops.py)',
         'loop_corrected': 'a changed system or parent was entered wrongly: written to the periods (farm/loops.py)'}

SCREENS = {
    'SiteContact': Screen(
        unread={'is_primary': elsewhere('the contacts stand in this order, the primary one first (farm/models/contact.py)')},
    ),
    'Species': Screen(
        unread={name: given('XCK-3: stocking will ask whether the species lives in the unit’s water')
                for name in ('freshwater', 'brackish', 'saltwater')},
    ),
    'Feed': Screen(
        unread={name: information('the feed’s analysis from its label: no ration and no growth figure uses it')
                for name in ('nfe_pct', 'fibre_pct', 'ash_pct', 'moisture_pct', 'phosphorus_pct')},
    ),
    # --- tabs with something the code does not say ---
    'Equipment': Screen(
        unread={'purchase_date': information('when it was bought'),
                'warranty_end_date': information('until when the seller repairs it: no task or warning follows it'),
                'installation_date': information('when it was put in')},
        columns={'specifications': dynamic('the fields of the chosen equipment type, on the Technical specifications '
                                           'tab (core.schema)')},
        extra_fields={'category': 'narrows the list of types; it is not stored'},
    ),
    'Site': Screen(
        unread={**{name: information('where the site lies, for people and maps') for name in ('latitude', 'longitude')},
                'water_capacity_m3': information('all the water the site can hold; what its units hold is worked out from them'),
                'established_date': information('since when the farm uses the site'),
                **{name: machine(NO_MEANING) for name in KEPT_AS_IT_CAME if name != 'settings'}},     # a word many files say
        columns={'is_active': system(SITE_STATUS), **{name: system(NO_MEANING) for name in KEPT_AS_IT_CAME}}),
    'ProductionDepartment': Screen(unread={'description': machine(ITS_NOTES)}, columns={'description': system(ITS_NOTES)}),
    'Tank': Screen(
        unread={name: information('what the unit is made of, for people: a mesh is not compared with the smallest fish')
                for name in ('material', 'water_source', 'liner_type', 'liner_thickness_mm', 'frame_type',
                             'net_material', 'mesh_size_mm', 'installation_date')},
        extra_fields={'freeboard': 'shown, never typed: calculated from the dimensions', **MOVED}),
    'System': Screen(
        unread={'total_volume_m3': information('as typed: the units’ water is worked out from the units')},
        extra_fields=MOVED),
    'EquipmentSystem': Screen(unread={name: information('how a system depends on it, for people')
                                      for name in ('role', 'criticality')}),
    'SamplingPoint': Screen(
        unread={'flow_m3_h': information('typed, not measured: for a mass balance that is not built')},
        extra_fields={'owner_type': 'says which of unit, system or equipment owns the point'}),
    'HandlingRule': Screen(extra_fields={
        'fasting_amount': 'typed with its unit and stored as hours (min_fasting_hours)',
        'fasting_unit': 'typed with the amount and stored as hours (min_fasting_hours)'}),
    'ProtocolAssignment': Screen(extra_fields={'units': 'a row is written for each unit chosen (the unit column)'}),
    'TemperatureProfileAssignment': Screen(extra_fields={'units': 'a row is written for each unit chosen (the unit column)'}),
    'HealthEvent': Screen(
        delete=(health.void_event,),
        note='A health event is voided with a reason, not deleted.',
        columns={'void_reason': VOIDED},
    ),

    # --- reference data ---
    'EquipmentType': Screen(
        unread={'description': machine('what the type is, in the catalogue’s own words: the choice shows its name')},
        create=no('reference data: written by migrations from farm/equipment_types.py, as the source has no screen '
                  'for it'),
        edit=no('reference data written by migrations'),
        delete=no('reference data written by migrations; a type no longer offered is made inactive'),
        read=gap('no page lists the equipment catalogue: a type only shows as the choice on the Equipment form'),
        note="The Equipment form offers the active types and shows the chosen type's specification fields.",
        columns={'*': system("reference data from the migrations; the form shows the type's name and its fields")},
    ),

    # --- the stock: one write path (farm/stock/services.py), shown on Production units ---
    'Batch': Screen(
        unread={name: given('XCK-6: the dialog Batch details will show and correct it')
                for name in ('supplier', 'strain', 'supplier_batch_ref')},
        unseen={name: given('XCK-6: the dialog Batch details will show and correct it')
                for name in ('supplier', 'strain', 'supplier_batch_ref')},
        create=(stock.stock_input, opening.opening_balance_create),
        edit=(stock.batch_details,),
        delete=(stock.void_operation,),
        read=(stock.production_units, records.stock_records, harvest.harvests),
        note='Voiding a stocking voids its batch. Its origin, species, stage and stocking date are the stocking’s; the rest, and '
             'whether the fish were given medicine before they came, is corrected on Batch details.',
        extra_fields={'token': TOKEN, 'count': 'the fish stocked: a line of the stocking operation',
                      'avg_weight_g': 'the average weight stocked: a line of the stocking operation',
                      'over_capacity_ack': "the person's acknowledgement of a unit or a system over capacity: stored on the "
                                           'stocking operation',
                      'size_mix_ack': "the person's acknowledgement of batches of very different sizes in a unit: "
                                      'stored on the stocking operation',
                      'water_type_ack': "the person's acknowledgement of water the species is not marked for: stored on the "
                                        'stocking operation',
                      'listed_disease_ack': "the person's going on although a listed disease is suspected or confirmed "
                                            'at the site: stored on the stocking operation',
                      'mattilsynet_permission': "Mattilsynet's permission for it: stored on the stocking operation",
                      'day': "an opening balance's takeover day: the date of its stocking operation",
                      'document': "an opening balance's source document: stored on its OpeningBalance",
                      'medicine_given': 'the medicine given before the fish came: a Treatment of its own '
                                        '(before_batch)',
                      'medicine_last_day': 'its last day: the days of that Treatment',
                      'medicine_prescription': 'its prescription number: on that Treatment'},
    ),
    'WaterFreshness': Screen(create=no('migration 0037 makes one row per water parameter'),
                             delete=no('there is always one row per water parameter (the database refuses a delete)')),
    'StockOperation': Screen(
        unseen={name: given('XCK-7: the page Warnings gone past will show it')
                for name in ('over_capacity_ack', 'size_mix_ack')},
        create=STOCK_WRITE,
        edit=no(LEDGER),
        delete=(stock.void_operation,),
        read=(stock.production_units, records.stock_records, harvest.harvests),
        forms=STOCK_DIALOGS + (stock_forms.StockVoidForm,),
        fills={'StockVoidForm.reason': 'void_reason'},
        columns={'kind': computed('which dialog was used: stocking, mortality, cull, weighing, transfer, grading, '
                                  'harvest, delivery, escape or count correction')},
    ),
    'StockMovement': Screen(
        part_of='farm.StockOperation',
        read=(stock.production_units, records.stock_records, harvest.harvests),
        forms=STOCK_DIALOGS,
        fills={'count': 'count_delta'},
        columns={
            'operation': system('the operation the line belongs to'),
            'kind': computed('the kind of operation the line is part of'),
            'pair': system('ties the out line and the in line of a transfer'),
            'status_before': computed('the status the operation moved its unit from, which a void puts back'),
            'status_reason_before': computed('the reason of that status, put back with it'),
        },
    ),
    'EscapeRecord': Screen(part_of='farm.StockOperation', create=('farm:stock_escape',),
                           read=(stock.production_units, records.stock_records), forms=(stock_forms.EscapeForm,)),
    'OpeningBalance': Screen(part_of='farm.StockOperation', create=('farm:opening_balance_create',),
                             read=(opening.opening_balances, stock.production_units),
                             forms=(stock_forms.OpeningBalanceForm,)),
    'DeliveryRecord': Screen(part_of='farm.StockOperation', create=('farm:stock_delivery',),
                             read=(stock.production_units,), forms=(stock_forms.DeliveryForm,)),
    'HarvestRecord': Screen(
        **{part: {'vessel': elsewhere('under the transport of a harvest: Harvests and the unit’s drawer (record.vessel)')}
           for part in ('unread', 'unseen')},
        part_of='farm.StockOperation', create=('farm:stock_harvest',),
        read=(stock.production_units, harvest.harvests), forms=(stock_forms.HarvestForm,),
        fills={'everything': 'emptied'}),
    'HandlingAcknowledgement': Screen(
        create=('farm:stock_harvest', 'farm:stock_transfer', 'farm:stock_grading', 'farm:treatment_record'),
        edit=no('never edited: what the person was shown stays as it was'),
        delete=no('voiding the operation or the treatment leaves them as history'),
        read=(stock.production_units, harvest.harvests, health.treatments),
        note='One row for each warning the person went on past, written with the operation or the treatment it was '
             'given for. The pages show that a warning was acknowledged (its kind in a tooltip on Harvested), not the '
             'values it kept.',
        columns={'*': computed('what the person was shown when they acknowledged the warning: the handling check '
                               '(farm/handling/check.py) works it out and the service stores it')},
    ),
    'WithdrawalAcknowledgement': Screen(
        unread={'record_id': given('XCK-7: the page Warnings gone past will show it')},
        create=('farm:treatment_record', 'farm:treatment_last_day', 'farm:treatment_void', 'farm:feeding_record',
                'farm:feeding_void', 'farm:water_record', 'farm:water_round', 'farm:water_void', 'farm:stock_harvest',
                'farm:stock_transfer', 'farm:stock_void', 'farm:medicine_withdrawals'),
        edit=no('append-only (a database trigger): what the person went on past stays as it was'),
        delete=no('append-only (a database trigger): voiding the write leaves them as history'),
        read=gap('no page lists them yet: check_withdrawal reads them, and the write\'s critical log entry says what was '
                 'acknowledged'),
        note='One row for each warning of the withdrawal guard (farm.health.withdrawal.guarded) the person went on past: '
             'a harvest or a live delivery already recorded brought inside a withdrawal, fish held today freed by the '
             'write, or fish held again by a longer ceiling.',
        columns={'*': computed('what the withdrawal guard found and the person was shown, stored when they went on')},
    ),
    'WithdrawalFloor': Screen(
        unread={name: given('XCK-7: the treatment’s withdrawal will list its floors')
                for name in ('lifted_by', 'lift_reason')},
        create=no('never entered: set by the daily closing of probe days and by a landing (manage.py withdrawal_ends) '
                  'for a withdrawal whose end would move earlier with nobody there to be asked'),
        edit=no('never edited: a floor is lifted, and set again if needed'),
        delete=gap('no page lifts a floor yet: manage.py withdrawal_floors lifts one through the withdrawal guard; a '
                   'floor whose day has passed holds nobody'),
        read=gap('no page lists them yet: the withdrawal\'s own text says the floor that holds it, and manage.py '
                 'withdrawal_floors lists them'),
        note='A day before which one batch\'s withdrawal from one treatment does not end, whatever the days add up to: '
             'a recorded decision, not a stored end.',
        columns={'*': computed('the end the withdrawal had when the floor was set, why, and who lifted it and why')},
    ),
    'ClosingBaseline': Screen(
        create=no('never entered: written by the closing of probe days with the first step of a catch-up that leaves '
                  'days to close'),
        edit=no('never changed'),
        delete=no('never deleted by hand: the step that closes the last day of the catch-up removes it'),
        read=no('never shown on a page: the closing reads it, to judge the floors of a catch-up in steps as at '
                'once, and the withdrawals, which hold the fish while their catch-up is under way'),
        note='A withdrawal as it stood when a catch-up of probe days began, until the catch-up has closed every day.',
        columns={'*': computed('the end the withdrawal had, the days it had counted and the temperature the rest were '
                               'projected at, when the catch-up began')},
    ),
    'ClosingCatchUp': Screen(
        create=no('never entered: written by the closing of probe days with the first step of a catch-up that leaves '
                  'days to close'),
        edit=no('never changed'),
        delete=no('never deleted by hand: the step that closes the last day of the catch-up removes it'),
        read=gap('no page shows it: the heartbeat says a catch-up under way (deploy/scripts/heartbeat.sh)'),
        note='The days a catch-up of probe days began with on one clock, until it has closed them.',
        columns={'*': computed('the clock and the last day that was over and not closed when the catch-up began')},
    ),
    'ProbeDay': Screen(
        unread={name: given('XCK-7: the page of the temperature days used for withdrawal will show it')
                for name in ('covered_seconds', 'hours_needed', 'hold_seconds', 'voided_by', 'void_reason')},
        create=no('never entered: closed by the daily job (manage.py close_probe_days) from the probe\'s readings, or '
                  'backfilled by a person through the withdrawal guard (manage.py probe_days)'),
        edit=no('never edited: a correction voids the row and writes a new one'),
        delete=gap('no page corrects a probe day yet: manage.py probe_days correct does, through the withdrawal guard'),
        read=gap('no page lists them yet: a withdrawal\'s text says how many days came from the sensors, and manage.py '
                 'probe_days list shows a unit\'s'),
        note='One closed day of one temperature probe at one place: what the degree-days read of the sensors.',
        columns={'*': computed('what the probe\'s good readings of the day gave when it was closed, and the hours and '
                               'the hold it was closed with')},
    ),
    'UnitSystemPeriod': Screen(
        create=no('never entered on its own: written as a unit gets its system (farm/loops.py, and the database for any '
                  'other write)'),
        edit=no('never edited on its own: "It was entered wrongly" on the unit\'s form corrects the last one'),
        delete=no('never deleted by hand: it is the unit\'s history'),
        read=(TankResource,),
        note='The system a unit was in from when until when: what its water of a past day is read by.',
        columns={'*': computed('kept with the unit\'s system: "Moved on" on the unit\'s form says from when')},
    ),
    'SystemParentPeriod': Screen(
        create=no('never entered on its own: written as a system gets its parent (farm/loops.py, and the database for '
                  'any other write)'),
        edit=no('never edited on its own: "It was entered wrongly" on the system\'s form corrects the last one'),
        delete=no('never deleted by hand: it is the system\'s history'),
        read=(SystemResource,),
        note='The system a system was nested in from when until when: what the water of a past day is read by.',
        columns={'*': computed('kept with the system\'s parent: "Moved on" on the system\'s form says from when')},
    ),
    'ProbeDayClosing': Screen(
        unread={name: given('XCK-7: the page of the temperature days used for withdrawal will show it')
                for name in ('hours_needed', 'hold_seconds')},
        create=no('never entered: written by the daily job with the probe days of the day'),
        edit=no('never changed'), delete=no('never deleted: a closed day stays closed'),
        read=gap('no page shows the days closed yet: manage.py close_probe_days says them as it closes them'),
        note='A day the daily job has closed for every place on one clock.',
        columns={'*': computed('the clock, the day and the settings it was closed with')},
    ),

    # --- feeding ---
    'FeedingRecord': Screen(
        unread={'void_reason': elsewhere('beside the voided record: the feeding records and the unit’s drawer (record.void_reason)')},
        create=(feeding.record_feeding,),
        edit=no(LEDGER),
        delete=(feeding.void_feeding,),
        read=(feeding.feeding_records, feeding.meal_board, stock.production_units),
        extra_fields={'token': TOKEN},
        columns={'void_reason': VOIDED, 'unit': system('the unit whose drawer or list row opened the dialog')},
    ),
    'ProtocolBand': Screen(
        part_of='farm.FeedingProtocol',
        create=(PROTOCOL_TABLE,), edit=(PROTOCOL_TABLE,), delete=(PROTOCOL_TABLE,),
        read=(FeedingProtocolResource,),
        note="The feeding table is a grid on the protocol's Feeding table tab, saved as a whole.",
        forms=(BandRowForm,),
        columns={'protocol': system('the protocol whose table it is')},
    ),
    'ProtocolRate': Screen(
        part_of='farm.FeedingProtocol',
        create=(PROTOCOL_TABLE,), edit=(PROTOCOL_TABLE,), delete=(PROTOCOL_TABLE,),
        read=(FeedingProtocolResource,),
        forms=(ProtocolTableForm,),
        fills={'temperatures': 'temperature_c'},
        columns={'band': system('the band the cell belongs to'),
                 'sfr_pct': dynamic('one cell for each band and temperature column of the grid')},
    ),

    # --- water ---
    'WaterMeasurement': Screen(
        unread={name: elsewhere('the oxygen’s conversion reads each by its parameter’s name (farm/water/read.py)')
                for name in (*BASIS_COLUMNS, *BASIS_SAMPLE.values())},
        create=(water.record_sample, water.record_round),
        edit=no('a sample is voided and recorded again'),
        delete=(water.void_sample,),
        read=(water.water_page, stock.production_units),
        forms=(WaterSampleForm, RoundForm, RoundRowForm, SampleVoidForm),
        fills={'SampleVoidForm.reason': 'void_reason'},
        columns={**{parameter.code: dynamic('one field for each water parameter (farm.forms.water.MEASURED)')
                    for parameter in MEASURED},
                 **{column: computed('what an oxygen without its own temperature or salinity is worked out with, found '
                                     'by the server at the sample’s point and time (farm/water/read.oxygen_basis)')
                    for column in (*BASIS_COLUMNS, *BASIS_SAMPLE.values())},
                 **{column: computed('a pH measured on another scale than NBS: what was measured and the formula the '
                                     'server put it on the NBS scale by, with the scale chosen on the form '
                                     '(farm/water/services.on_nbs)')
                    for column in ('ph_as_measured', 'ph_converted_formula')},
                 'phosphate_as_measured': computed('a phosphate entered as PO₄: what was entered, kept beside the '
                                                   'phosphorus the server stores, with the unit chosen on the form '
                                                   '(farm/water/services.as_p)')},
    ),

    # --- health ---
    'Treatment': Screen(
        create=(health.record_treatment, stock.stock_input, opening.opening_balance_create, stock.batch_details),
        edit=(health.change_last_day,),
        delete=(health.void_treatment,),
        read=(health.treatments, stock.production_units),
        note='Only the last day of a course can be changed; anything else is a void and a new treatment.',
        forms=(LastDayForm,),
        extra_fields={'token': TOKEN},
        columns={'void_reason': VOIDED,
                 'before_batch': system("the batch whose stocking, opening balance or details said that it was given "
                                        "medicine before it came")},
    ),
    'Treatment_units': Screen(
        edit=no('the units are chosen when the treatment is recorded; only its last day can be changed'),
        delete=no('the rows stay with the treatment, voided with it'),
        read=(health.treatments,),
    ),
    'LiceCount': Screen(
        create=(health.record_lice_count,),
        edit=no('a correction is a void and a new count, never an overwrite (HLT-19)'),
        delete=(health.void_lice_count,),
        read=(health.lice_counts, stock.production_units),
        extra_fields={'token': TOKEN},
        columns={'void_reason': VOIDED},
    ),
}
