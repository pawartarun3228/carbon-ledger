"""Automated Test Suite for Phase E: Integration of Universal Datasets
with the Carbon Accounting Engine (Unit Conversions, Provenance,
Pre-Reported CO2e Non-Recalculation, MW Grid Guard, & Transport Mode Resolution).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.dataset_analyzer import analyze_universal_dataset
from services.dataset_carbon_integrator import integrate_carbon_accounting
from services.dataset_profiler import profile_csv_dataset
from services.dataset_validator import build_column_mapping_plan, validate_and_prepare_cleaned_dataset


def _run_full_carbon_pipeline(csv_text: str, filename: str = "data.csv", overrides=None):
    prof = profile_csv_dataset(csv_text.encode('utf-8'), filename)
    plan = build_column_mapping_plan(prof, user_overrides=overrides)
    val = validate_and_prepare_cleaned_dataset(prof, plan, apply_cleaning=True)
    analysis = analyze_universal_dataset(prof, plan, val)
    return integrate_carbon_accounting(prof, plan, val, analysis)


def test_wide_energy_and_waste_with_unit_conversions_and_provenance():
    """Calculates CO2e for MWh electricity and tonne waste using official registry factors and conversions."""
    csv_text = (
        "date,Energy Used (MWh),Landfill Waste (tonnes)\n"
        "2025-01,2.5,1.0\n"
    )
    res = _run_full_carbon_pipeline(
        csv_text,
        "wide_energy_waste.csv",
        overrides={
            'Energy Used (MWh)': {'semantic_role': 'electricity_consumption', 'unit': 'MWh'},
            'Landfill Waste (tonnes)': {'semantic_role': 'waste_landfill', 'unit': 'tonne'},
        }
    )
    assert res['carbon_status'] == 'calculated'
    assert res['has_calculated_emissions'] is True
    assert res['has_reported_emissions'] is False

    cs = res['calculated_summary']
    # 2.5 MWh -> 2500 kWh * 0.716 = 1790.0 kg; 1.0 tonne -> 1000 kg * 0.5203 = 520.3 kg
    assert cs['scope_2_kg'] == 1790.0
    assert cs['scope_3_kg'] == 520.3
    assert cs['total_kg_co2e'] == 2310.3

    provs = {p['original_column']: p for p in cs['factor_provenance']}
    assert provs['Energy Used (MWh)']['normalized_column'] == 'electricity [kWh]'
    assert provs['Energy Used (MWh)']['conversions_applied'] is True
    assert 'CEA CO2 Baseline' in provs['Energy Used (MWh)']['source']
    assert provs['Landfill Waste (tonnes)']['normalized_column'] == 'waste_landfill [kg]'


def test_pre_reported_co2e_is_not_recalculated():
    """Datasets containing reported CO2e columns (e.g., BDG2 co2e_kg) preserve reported emissions without recalculation."""
    csv_text = (
        "month,electricity_kwh,emission_factor,co2e_kg\n"
        "2025-01,1000,0.716,716.0\n"
        "2025-02,2000,0.716,1432.0\n"
    )
    res = _run_full_carbon_pipeline(csv_text, "reported_bdg2.csv")
    assert res['carbon_status'] == 'reported_only'
    assert res['has_reported_emissions'] is True
    assert res['has_calculated_emissions'] is False
    assert res['reported_emissions']['total_kg_co2e'] == 2148.0
    assert 'without recalculation' in res['reported_emissions']['note']


def test_grid_mw_and_missing_unit_or_generic_fuel_never_invent_factors():
    """MW grid demand, unitless activity, and generic fuel skip carbon calculation transparently."""
    grid_res = _run_full_carbon_pipeline(
        "Date & Time,Demand Met (MW),Solar Generation (MW)\n"
        "2025-01-01 00:00,4000,0\n2025-01-01 01:00,4200,100\n",
        "grid_mw.csv"
    )
    assert grid_res['carbon_status'] == 'not_applicable'
    assert grid_res['has_calculated_emissions'] is False
    assert len(grid_res['skipped_or_uncalculated_notes']) >= 1

    fuel_generic_res = _run_full_carbon_pipeline(
        "date,fuel_consumption\n2025-01,100\n",
        "generic_fuel.csv"
    )
    assert fuel_generic_res['carbon_status'] == 'not_applicable'
    assert any('Petrol or Diesel' in n for n in fuel_generic_res['skipped_or_uncalculated_notes'])


def test_transport_mode_wide_resolution_calculates_scope3():
    """Resolves transport distance + transport mode ('Bus', 'Train') cleanly into DEFRA Scope 3 emissions."""
    csv_text = (
        "date,distance_km,transport_mode\n"
        "2025-01,1000,Bus\n"
        "2025-02,1000,Rail Train\n"
    )
    res = _run_full_carbon_pipeline(csv_text, "commute_modes.csv")
    assert res['carbon_status'] == 'calculated'
    cs = res['calculated_summary']
    # Bus: 1000 * 0.089 = 89.0; Train: 1000 * 0.041 = 41.0 => total 130.0 kg CO2e Scope 3
    assert cs['scope_3_kg'] == 130.0
    assert cs['total_kg_co2e'] == 130.0
