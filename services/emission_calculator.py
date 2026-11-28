"""Emission Calculation Engine.
Calculates greenhouse gas emissions based on activity data and compatible emission factors.
Formula: Emissions (kg CO2e) = Activity Quantity × Compatible Emission Factor
Preserves source provenance, organizational scope, versions, geographic boundaries,
data quality tier, and step-by-step calculation methodology.
"""

import math
from services.factor_registry import (
    get_factor_registry,
    get_factor_entry,
    validate_unit_compatibility,
    normalize_unit_conversion,
    resolve_activity_scope,
    classify_data_quality,
    get_category_display_group,
    kg_to_tonnes,
)


def load_emission_factors():
    """Returns all emission factors from the registry file."""
    return get_factor_registry()


def calculate_emission(category, activity_value, unit=None, data_source='Manual Entry', is_demo=0, boundary_override=None):
    """Calculates CO2e for a given activity and category.

    Args:
        category (str): Category key (e.g. 'electricity', 'petrol', 'waste_landfill')
        activity_value (float/int): Quantity of activity
        unit (str, optional): Unit of activity. If provided, unit compatibility is verified.
        data_source (str, optional): Origin of activity data.
        is_demo (int, optional): Synthetic demonstration flag.
        boundary_override (str, optional): Organizational control boundary hint.

    Returns:
        dict: Calculation results including kg CO2e, tonnes CO2e, factor, scope, boundary,
              data_quality, methodology_formula, and source provenance.

    Raises:
        ValueError: If input is invalid, non-finite, non-positive, unit-incompatible,
                    or category/factor is missing.
    """
    if category is None:
        raise ValueError("Category cannot be None.")

    # Check numeric validity
    try:
        activity_float = float(activity_value)
    except (TypeError, ValueError):
        raise ValueError(f"Activity value must be a valid number, got '{activity_value}'.")

    if math.isnan(activity_float) or math.isinf(activity_float):
        raise ValueError(f"Activity value must be finite, got '{activity_value}'.")

    if activity_float <= 0:
        raise ValueError("Activity value must be a positive number")

    factors = load_emission_factors()
    if category not in factors:
        raise ValueError(f"Invalid category: {category}")

    factor_data = get_factor_entry(category)
    factor_value = factor_data['factor']
    expected_unit = factor_data.get('unit', '')

    # Unit compatibility check and conversion
    if unit:
        is_compat, msg = validate_unit_compatibility(category, unit)
        if not is_compat:
            raise ValueError(msg)
        norm_activity, calc_unit = normalize_unit_conversion(category, activity_float, unit)
    else:
        norm_activity = activity_float
        calc_unit = expected_unit

    co2e_kg = round(norm_activity * factor_value, 4)
    co2e_t = kg_to_tonnes(co2e_kg)
    scope, boundary = resolve_activity_scope(category, boundary_override=boundary_override)
    data_quality = classify_data_quality(data_source, is_demo=is_demo)
    factor_unit = factor_data.get('factor_unit', 'kg CO2e/unit')

    if unit and str(unit).strip().lower() != expected_unit.lower() and norm_activity != activity_float:
        methodology_formula = (
            f"{activity_float:g} {unit} → {norm_activity:,.4f} {calc_unit} × "
            f"{factor_value} {factor_unit} = {co2e_kg:,.4f} kg CO2e"
        )
    else:
        methodology_formula = (
            f"{norm_activity:g} {calc_unit} × {factor_value} {factor_unit} = {co2e_kg:,.4f} kg CO2e"
        )

    return {
        'category': category,
        'category_name': factor_data.get('name', category),
        'activity': activity_float,
        'unit': unit if unit else expected_unit,
        'normalized_activity': round(norm_activity, 4),
        'calc_unit': calc_unit,
        'emission_factor': factor_value,
        'factor_unit': factor_unit,
        'co2e': co2e_kg,
        'co2e_tonnes': co2e_t,
        'scope': scope,
        'boundary': boundary,
        'group': factor_data.get('group', get_category_display_group(category)),
        'source': factor_data.get('source', 'Unknown Source'),
        'source_url': factor_data.get('source_url', ''),
        'version': factor_data.get('version', 'v1.0'),
        'region': factor_data.get('region', 'Global'),
        'year': factor_data.get('year', ''),
        'effective_date': factor_data.get('effective_date', ''),
        'data_quality': data_quality,
        'methodology_formula': methodology_formula,
        'notes': factor_data.get('notes', '')
    }


def get_available_categories():
    """Returns list of categories formatted for forms and dropdowns."""
    factors = load_emission_factors()
    return [
        {
            'key': k,
            'name': v['name'],
            'unit': v['unit'],
            'scope': v.get('scope', 'Scope 1'),
            'group': v.get('group', 'other'),
            'boundary': v.get('boundary', ''),
            'factor': v.get('factor', 0.0),
            'factor_unit': v.get('factor_unit', ''),
        }
        for k, v in factors.items()
    ]
