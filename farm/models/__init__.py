"""Farm module models, ported tab by tab from aquaculture_platform's farm-service.

Differences from the source schema (apply to every model here):
- Single tenant: no tenantId column and no row-level security.
- Satellite monitoring (monitoringRadiusM, monitoringArea, monitoringLocationRevision) is not ported.
- jsonb location/address are flat columns; the source also duplicated city and country.
- Uniqueness rules the source only enforced in service code are database constraints here.
"""
from .equipment import Equipment, EquipmentSystem, EquipmentType, FeederCalibration
from .feed import Feed, FeedSuitability
from .feeding import FeedingRecord
from .feeding_protocol import FeedingProtocol, ProtocolAssignment, ProtocolBand, ProtocolRate
from .temperature_profile import TemperatureProfile, TemperatureProfileAssignment, TemperatureProfilePoint
from .handling import HandlingAcknowledgement, HandlingRule, WithdrawalAcknowledgement
from .harvest import HandlingPlanItem, HarvestRecord, ProductionPlan, SlaughterFacility
from .health import ClosingBaseline, ClosingCatchUp, HealthEvent, LiceCount, Medicine, MedicineWithdrawal, Treatment, TreatmentMove, WithdrawalFloor
from .control_rule import HealthControlRule
from .lice_rule import LiceRule
from .mortality_limit import MortalityLimit
from .production_department import ProductionDepartment
from .site import Site, SiteContact
from .species import Species
from .stock import Batch, DeliveryRecord, EscapeRecord, OpeningBalance, StockMovement, StockOperation, UnitRound, WeightSource
from .supplier import Supplier, SupplierContact
from .system import System
from .tank import Tank
from .treatment_effect import TreatmentEffect
from .prescription_copy import PrescriptionCopy
from .withdrawal_case import WithdrawalCase, WithdrawalCaseStep
from .loop_period import SystemParentPeriod, UnitSystemPeriod
from .water import ProbeDay, ProbeDayClosing, WaterFreshness, WaterLimit, WaterMeasurement
from .water_point import SamplingPoint

__all__ = [
    'Batch', 'DeliveryRecord', 'EscapeRecord', 'Equipment', 'EquipmentSystem', 'EquipmentType', 'Feed', 'FeedSuitability', 'FeederCalibration',
    'FeedingProtocol', 'FeedingRecord', 'HandlingAcknowledgement', 'HandlingPlanItem', 'HandlingRule', 'HarvestRecord',
    'HealthControlRule', 'HealthEvent', 'LiceCount', 'LiceRule', 'Medicine', 'MedicineWithdrawal', 'MortalityLimit', 'OpeningBalance', 'ProductionDepartment', 'ProductionPlan', 'ProtocolAssignment',
    'ProtocolBand', 'ProtocolRate', 'SamplingPoint', 'Site', 'SiteContact', 'SlaughterFacility', 'Species', 'StockMovement',
    'StockOperation', 'Supplier', 'SupplierContact', 'System', 'Tank', 'Treatment', 'WaterFreshness', 'WaterLimit',
    'TemperatureProfile', 'TemperatureProfileAssignment', 'TemperatureProfilePoint', 'WaterMeasurement', 'WeightSource',
    'WithdrawalAcknowledgement', 'WithdrawalCase', 'WithdrawalCaseStep', 'ProbeDay', 'ProbeDayClosing', 'TreatmentEffect',
    'PrescriptionCopy', 'TreatmentMove', 'WithdrawalFloor', 'ClosingBaseline', 'ClosingCatchUp', 'UnitRound', 'UnitSystemPeriod',
    'SystemParentPeriod',
]
