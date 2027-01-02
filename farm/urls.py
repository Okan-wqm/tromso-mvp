from django.urls import path

from core.crud import Resource

from . import equipment_types_page
from .feeding import feeding_round, views as feeding
from .health import views as health
from .handling import gone_past
from .harvest import views as harvest
from .stock import mortality_round, opening, records, views as stock
from .water import days_page, system_page, views as water

app_name = 'farm'

# The tabs' routes come from the tabs (core.crud.Resource): their list, form and delete pages and their
# row lists (Feeding › Protocols and Assignments are tabs, under /operations/feeding/; Harvest › Harvest plan and
# Production plans are tabs too, and Health events, whose void is here). Operations › Production units, Feeding ›
# Meal board and Records, Stock records, Water chemistry, Harvest › Harvested, Treatments and Sea-lice counts are read pages
# with dialogs, not tabs: their routes are here, each under its menu entry's address so the menu marks it while
# a dialog is open as a page (a unit's feeding dialog belongs to Production units, where its drawer offers it).
urlpatterns = [route for tab in Resource.registry if tab.model._meta.app_label == app_name for route in tab.urls()]
urlpatterns += [
    path('operations/units/', stock.production_units, name='production_units'),
    path('operations/units/records/', records.stock_records, name='stock_records'),
    path('operations/units/new-batch/', stock.stock_input, name='stock_input'),
    path('operations/units/round/', mortality_round.mortality_round, name='mortality_round'),
    *(path(f'operations/units/<uuid:pk>/{kind}/', stock.record_operation, {'kind': kind}, name=f'stock_{kind}')
      for kind in stock.OPERATIONS),
    path('operations/units/void/<uuid:pk>/', stock.void_operation, name='stock_void'),
    path('operations/units/round/void/<uuid:pk>/', stock.void_round, name='unit_round_void'),
    path('operations/units/batch/<uuid:pk>/', stock.batch_details, name='stock_batch'),
    # Setup › Reference data › Equipment types: a catalogue the migrations write, so a read page and no tab.
    path('equipment-types/', equipment_types_page.equipment_types, name='equipment_types'),
    # Company › Administration › Opening balances: the fish the farm had when it started (the platform owner's).
    path('administration/opening-balances/', opening.opening_balances, name='opening_balances'),
    path('administration/opening-balances/new/', opening.opening_balance_create, name='opening_balance_create'),
    path('operations/units/<uuid:pk>/feeding/', feeding.record_feeding, name='feeding_record'),
    path('operations/feeding/', feeding.feeding_records, name='feeding_records'),
    path('operations/feeding/board/', feeding.meal_board, name='meal_board'),
    path('operations/feeding/board/round/', feeding_round.feeding_round, name='feeding_round'),
    path('operations/feeding/new/', feeding.choose_unit, name='feeding_new'),
    path('operations/feeding/void/<uuid:pk>/', feeding.void_feeding, name='feeding_void'),
    path('operations/water/', water.water_page, name='water'),
    path('operations/water/calculator/', water.calculator, name='water_calculator'),
    path('operations/water/calculator/results/', water.calculator_results, name='water_calculator_results'),
    path('operations/water/calculator/report/', water.calculator_report, name='water_calculator_report'),
    path('operations/units/<uuid:pk>/water/', water.tank_water, name='tank_water'),
    path('operations/systems/<uuid:pk>/water/', system_page.system_water, name='system_water'),
    path('operations/water/units/<uuid:pk>/chart/', water.unit_chart, name='water_unit_chart'),
    path('operations/water/record/', water.record_sample, name='water_record'),
    path('operations/water/round/', water.record_round, name='water_round'),
    path('operations/water/void/<uuid:pk>/', water.void_sample, name='water_void'),
    path('operations/water/temperature-days/', days_page.temperature_days, name='temperature_days'),
    path('operations/water/temperature-days/<int:pk>/again/', days_page.work_out_again, name='temperature_day_again'),
    path('operations/harvests/', harvest.harvests, name='harvests'),
    path('operations/production-plans/batch/', harvest.batch_plan, name='batch_plan'),
    path('operations/production-plans/growth/<uuid:unit_pk>/<uuid:batch_pk>/', harvest.production_plan,
         name='production_plan'),
    path('operations/health/treatments/', health.treatments, name='treatments'),
    path('operations/health/treatments/new/', health.record_treatment, name='treatment_record'),
    path('operations/health/treatments/<uuid:pk>/last-day/', health.change_last_day, name='treatment_last_day'),
    path('operations/health/treatments/<uuid:pk>/void/', health.void_treatment, name='treatment_void'),
    path('operations/health/treatments/<uuid:pk>/prescription/', health.treatment_copy, name='treatment_copy'),
    path('operations/health/prescriptions/<int:pk>/', health.prescription_file, name='prescription_file'),
    path('operations/health/treatments/<uuid:pk>/effect/', health.treatment_effect, name='treatment_effect'),
    path('operations/health/withdrawal-cases/<uuid:pk>/', health.withdrawal_case, name='withdrawal_case'),
    path('operations/health/treatments/floors/<int:pk>/lift/', health.lift_floor, name='floor_lift'),
    path('operations/health/treatments/<uuid:pk>/paperwork/', health.complete_paperwork, name='treatment_paperwork'),
    path('operations/health/events/<uuid:pk>/void/', health.void_event, name='healthevent_void'),
    path('operations/health/lice/', health.lice_counts, name='lice_counts'),
    path('operations/health/warnings/', gone_past.warnings_gone_past, name='warnings_gone_past'),
    path('operations/health/lice/new/', health.record_lice_count, name='lice_record'),
    path('operations/health/lice/<uuid:pk>/void/', health.void_lice_count, name='lice_void'),
]
