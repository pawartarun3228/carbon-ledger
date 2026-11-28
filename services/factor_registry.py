"""Emission Factor Registry Service.
Maintains documented, traceable emission factors aligned with CEA, IPCC, and UK DEFRA/DESNZ benchmarks.
Preserves official provenance, organizational boundaries, historical factor versions, and unit compatibility
across Scope 1, Scope 2, and Scope 3.
"""

import json
import os

FACTORS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'data',
    'emission_factors.json',
)

ALLOWED_SCOPES = ('Scope 1', 'Scope 2', 'Scope 3')
DATA_QUALITY_TIERS = ('Measured', 'Estimated', 'Synthetic Demo')

# Compatible unit mapping per activity category
UNIT_COMPATIBILITY = {
    'electricity': ['kWh', 'kwh', 'KWH', 'MWh', 'mwh'],
    'district_heat': ['kWh', 'kwh', 'KWH', 'MWh', 'mwh'],
    'petrol': ['litre', 'litres', 'L', 'l', 'liter', 'liters', 'gallon', 'gal'],
    'diesel': ['litre', 'litres', 'L', 'l', 'liter', 'liters', 'gallon', 'gal'],
    'fleet_car_petrol': ['vehicle-km', 'vkm', 'km', 'KM', 'kilometre', 'kilometres', 'kilometer', 'kilometers', 'miles', 'mi'],
    'fleet_car_diesel': ['vehicle-km', 'vkm', 'km', 'KM', 'kilometre', 'kilometres', 'kilometer', 'kilometers', 'miles', 'mi'],
    'transport_car_petrol': ['vehicle-km', 'vkm', 'km', 'KM', 'kilometre', 'kilometres', 'kilometer', 'kilometers', 'miles', 'mi'],
    'transport_car_diesel': ['vehicle-km', 'vkm', 'km', 'KM', 'kilometre', 'kilometres', 'kilometer', 'kilometers', 'miles', 'mi'],
    'transport_bus': ['passenger-km', 'pkm', 'km', 'KM', 'passenger-kilometre', 'passenger-kilometres', 'passenger-miles', 'pmiles', 'miles', 'mi'],
    'transport_train': ['passenger-km', 'pkm', 'km', 'KM', 'passenger-kilometre', 'passenger-kilometres', 'passenger-miles', 'pmiles', 'miles', 'mi'],
    'transport_motorcycle': ['vehicle-km', 'vkm', 'km', 'KM', 'kilometre', 'kilometres', 'miles', 'mi'],
    'waste_landfill': ['kg', 'kilogram', 'kilograms', 'tonne', 'tonnes', 't', 'metric tonne', 'metric tonnes'],
    'waste_combustion': ['kg', 'kilogram', 'kilograms', 'tonne', 'tonnes', 't', 'metric tonne', 'metric tonnes'],
}


def load_registry_file():
    """Loads emission factors directly from the canonical JSON registry."""
    if not os.path.exists(FACTORS_FILE):
        return {}
    with open(FACTORS_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)


def get_factor_registry():
    """Returns the dictionary of all active emission factors with full metadata."""
    return load_registry_file()


def get_factor_entry(category):
    """Retrieves metadata for a specific activity category.

    Raises:
        ValueError: If category does not exist, factor value is missing, or factor is inactive.
    """
    registry = get_factor_registry()
    if not category or category not in registry:
        raise ValueError(
            f"Missing or unknown emission factor for category '{category}'. "
            f"Valid categories: {list(registry.keys())}"
        )
    entry = registry[category]
    if entry.get('factor') is None:
        raise ValueError(f"Emission factor value is missing for category '{category}'.")
    if entry.get('status', 'Active') not in ('Active', 'Deprecated'):
        raise ValueError(f"Unsupported emission factor status for '{category}'.")
    return entry


def validate_unit_compatibility(category, unit):
    """Checks whether the supplied unit matches the category's expected input unit."""
    if not unit:
        return True, "No unit provided; default applied."

    clean_unit = str(unit).strip().lower()
    allowed_units = [u.lower() for u in UNIT_COMPATIBILITY.get(category, [])]

    if not allowed_units:
        # Unknown category fallback: validate against registry entry unit if present
        registry = get_factor_registry()
        if category in registry and registry[category].get('unit'):
            allowed_units = [registry[category]['unit'].strip().lower()]

    if allowed_units and clean_unit not in allowed_units:
        expected = UNIT_COMPATIBILITY.get(category, ['standard unit'])[0]
        return False, f"Unit mismatch: '{unit}' is incompatible with '{category}'. Expected '{expected}'."
    return True, "Compatible"


def normalize_unit_conversion(category, activity_value, unit):
    """Converts alternate compatible units to the factor's base calculation unit."""
    if not unit:
        registry = get_factor_registry()
        default_unit = registry.get(category, {}).get('unit') or UNIT_COMPATIBILITY.get(category, ['unit'])[0]
        return activity_value, default_unit

    u = str(unit).strip().lower()

    # Electricity & thermal energy (kWh / MWh -> kWh)
    if category in ('electricity', 'district_heat'):
        if u == 'mwh':
            return activity_value * 1000.0, 'kWh'
        return activity_value, 'kWh'

    # Liquid fuel conversions (gallon / litre -> litre)
    if category in ('petrol', 'diesel'):
        if u in ('gallon', 'gal'):
            return activity_value * 3.78541, 'litre'
        return activity_value, 'litre'

    # Passenger transport (bus, train)
    if category in ('transport_bus', 'transport_train'):
        if u in ('passenger-miles', 'pmiles'):
            return activity_value * 1.60934, 'passenger-km'
        if u in ('miles', 'mi'):
            return activity_value * 1.60934, 'km'
        if u in ('pkm', 'passenger-kilometre', 'passenger-kilometres'):
            return activity_value, 'passenger-km'
        return activity_value, u

    # Vehicle transport (owned fleet & employee/business cars, motorcycle)
    if category in (
        'fleet_car_petrol',
        'fleet_car_diesel',
        'transport_car_petrol',
        'transport_car_diesel',
        'transport_motorcycle',
    ):
        if u in ('miles', 'mi'):
            return activity_value * 1.60934, 'km'
        if u in ('vkm', 'vehicle-kilometre', 'vehicle-kilometres'):
            return activity_value, 'vehicle-km'
        return activity_value, u

    # Solid waste conversions (tonne -> kg)
    if category in ('waste_landfill', 'waste_combustion'):
        if u in ('tonne', 'tonnes', 't', 'metric tonne', 'metric tonnes'):
            return activity_value * 1000.0, 'kg'
        return activity_value, 'kg'

    return activity_value, str(unit).strip()


def resolve_activity_scope(category, boundary_override=None):
    """Determines GHG Protocol organizational Scope from the activity's source and operational boundary.

    Args:
        category (str): Emission factor category key.
        boundary_override (str, optional): Explicit operational boundary hint such as
            'owned_fleet' (Scope 1) or 'commuting' / 'business_travel' (Scope 3).

    Returns:
        tuple: (scope_str, boundary_description)
    """
    entry = get_factor_entry(category)
    default_scope = entry.get('scope', 'Scope 1')
    default_boundary = entry.get('boundary', default_scope)

    if boundary_override:
        hint = str(boundary_override).strip().lower()
        if hint in ('owned_fleet', 'direct_control', 'scope 1', 'scope_1'):
            if category in ('petrol', 'diesel', 'fleet_car_petrol', 'fleet_car_diesel',
                            'transport_car_petrol', 'transport_car_diesel', 'transport_motorcycle'):
                return 'Scope 1', 'Scope 1 — Direct Operational Control / Owned Fleet'
        elif hint in ('commuting', 'business_travel', 'scope 3', 'scope_3'):
            if category in ('fleet_car_petrol', 'fleet_car_diesel', 'transport_car_petrol',
                            'transport_car_diesel', 'transport_bus', 'transport_train',
                            'transport_motorcycle', 'waste_landfill', 'waste_combustion'):
                return 'Scope 3', 'Scope 3 — Indirect Value Chain / Commuting & Travel'
        elif hint in ('purchased_energy', 'scope 2', 'scope_2'):
            if category in ('electricity', 'district_heat'):
                return 'Scope 2', default_boundary

    return default_scope, default_boundary


def classify_data_quality(data_source, is_demo=0):
    """Classifies an activity record into Measured, Estimated, or Synthetic Demo."""
    if is_demo or str(data_source).strip().lower() in ('synthetic demo', 'demo', 'synthetic'):
        return 'Synthetic Demo'
    if str(data_source).strip().lower() in ('estimated', 'commute survey'):
        return 'Estimated'
    return 'Measured'


def get_category_display_group(category):
    """Maps a category key to its reporting group via factor registry metadata."""
    if not category:
        return 'other'
    registry = get_factor_registry()
    if category in registry and registry[category].get('group'):
        return registry[category]['group']
    if category == 'electricity':
        return 'electricity'
    if category == 'district_heat':
        return 'thermal'
    if category in ('petrol', 'diesel'):
        return 'fuel'
    if category.startswith('transport_') or category.startswith('fleet_'):
        return 'transportation'
    if category.startswith('waste_'):
        return 'waste'
    return 'other'


def kg_to_tonnes(kg_co2e):
    """Converts kg CO2e to metric tonnes CO2e (1 tonne = 1,000 kg)."""
    if kg_co2e is None:
        return 0.0
    return round(float(kg_co2e) / 1000.0, 4)


def tonnes_to_kg(tonnes_co2e):
    """Converts metric tonnes CO2e to kg CO2e."""
    if tonnes_co2e is None:
        return 0.0
    return round(float(tonnes_co2e) * 1000.0, 2)
