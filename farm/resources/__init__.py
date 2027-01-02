"""The farm tabs, each declared once on top of core.crud; importing this package declares them all."""
from .equipment import EquipmentResource
from .feed import FeedResource
from .control_rule import HealthControlRuleResource
from .feeding_protocol import FeedingProtocolResource, ProtocolAssignmentResource
from .handling_rule import HandlingRuleResource
from .harvest_plan import HandlingPlanItemResource, ProductionPlanResource
from .health_event import HealthEventResource
from .lice_rule import LiceRuleResource
from .medicine import MedicineResource
from .mortality_limit import MortalityLimitResource
from .production_department import ProductionDepartmentResource
from .site import SiteResource
from .slaughter_facility import SlaughterFacilityResource
from .species import SpeciesResource
from .supplier import SupplierResource
from .system import SystemResource
from .tank import TankResource
from .water_freshness import WaterFreshnessResource
from .water_limit import WaterLimitResource
from .temperature_profile import ProfileAssignmentResource, TemperatureProfileResource
from .water_point import SamplingPointResource
from .weight_source import WeightSourceResource

__all__ = ['EquipmentResource', 'FeedResource', 'FeedingProtocolResource', 'HandlingPlanItemResource',
           'HandlingRuleResource', 'HealthControlRuleResource', 'HealthEventResource', 'LiceRuleResource', 'MedicineResource', 'MortalityLimitResource', 'ProductionDepartmentResource',
           'ProductionPlanResource', 'ProtocolAssignmentResource', 'SamplingPointResource', 'SiteResource', 'SlaughterFacilityResource',
           'SpeciesResource',
           'SupplierResource', 'SystemResource', 'TankResource', 'WaterFreshnessResource',
           'WaterLimitResource', 'WeightSourceResource', 'TemperatureProfileResource', 'ProfileAssignmentResource']
