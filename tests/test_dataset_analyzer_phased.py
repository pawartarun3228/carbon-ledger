"""Automated Test Suite for Phase D: All 8 Dataset Classifications,
Universal Statistical/Time-Series/Correlation Analysis, Category & Location Breakdowns,
and Scientific Electricity Grid (MW -> MWh) Interval Integration.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.dataset_analyzer import DATASET_TYPES, analyze_universal_dataset, classify_dataset_type
from services.dataset_profiler import profile_csv_dataset
from services.dataset_validator import build_column_mapping_plan, validate_and_prepare_cleaned_dataset


def _run_pipeline(csv_text: str, filename: str = "test.csv", overrides=None, intended='auto'):
    prof = profile_csv_dataset(csv_text.encode('utf-8'), filename)
    plan = build_column_mapping_plan(prof, user_overrides=overrides)
    val = validate_and_prepare_cleaned_dataset(prof, plan, apply_cleaning=True)
    return analyze_universal_dataset(prof, plan, val, intended_type=intended)


def test_all_eight_dataset_classifications():
    """Classifies all 8 distinct CSV structures cleanly."""
    # A. Activity-based emission dataset (long multi-category)
    act_res = _run_pipeline(
        "date,category,activity,unit\n2025-01,electricity,500,kWh\n2025-01,petrol,40,litre\n",
        "activities.csv"
    )
    assert act_res['classification']['dataset_type'] == 'activity_based_emissions'

    # B. Energy consumption dataset
    eng_res = _run_pipeline(
        "month,electricity_kwh,campus\n2025-01,3200,North\n2025-02,3400,North\n",
        "energy.csv"
    )
    assert eng_res['classification']['dataset_type'] == 'energy_consumption'

    # C. Electricity grid dataset (MW)
    grid_res = _run_pipeline(
        "Date & Time,Demand Met (MW),Solar Generation (MW)\n2025-01-01 00:00,4000,0\n2025-01-01 01:00,4200,0\n",
        "grid.csv"
    )
    assert grid_res['classification']['dataset_type'] == 'electricity_grid'

    # D. Carbon emissions dataset
    co2_res = _run_pipeline(
        "date,co2e_kg,sector\n2024-01,12500,Campus IT\n2024-02,13000,Campus IT\n",
        "emissions.csv"
    )
    assert co2_res['classification']['dataset_type'] == 'carbon_emissions'

    # E. Transportation dataset
    trans_res = _run_pipeline(
        "date,vehicle_km,transport_mode\n2025-01,850,Bus\n2025-02,910,Rail\n",
        "transport.csv"
    )
    assert trans_res['classification']['dataset_type'] == 'transportation'

    # F. Waste dataset
    waste_res = _run_pipeline(
        "date,waste_landfill_kg,recycled_kg\n2025-01,420,180\n2025-02,390,220\n",
        "waste.csv"
    )
    assert waste_res['classification']['dataset_type'] == 'waste'

    # G. General time-series dataset
    ts_res = _run_pipeline(
        "observation_date,ambient_temp_c\n2025-01-01,22.5\n2025-01-02,24.0\n",
        "weather.csv"
    )
    assert ts_res['classification']['dataset_type'] == 'general_time_series'

    # H. Unknown / mixed dataset
    unk_res = _run_pipeline(
        "alpha_code,beta_metric,gamma_label\nA1,10,X\nB2,20,Y\n",
        "generic.csv"
    )
    assert unk_res['classification']['dataset_type'] == 'unknown_mixed'
    assert unk_res['statistical_summary']['beta_metric']['mean'] == 15.0
    assert {
        'activity_based_emissions', 'energy_consumption', 'electricity_grid',
        'historical_carbon_emissions', 'carbon_emissions', 'transportation', 'waste',
        'general_time_series', 'unknown_mixed'
    }.issubset(set(DATASET_TYPES.keys()))


def test_electricity_grid_trapezoidal_integration_and_disclaimer():
    """Integrates regular and irregular MW readings over Δt hours to MWh and blocks MW emission invention."""
    grid_csv = (
        "Date & Time,Demand Met (MW),Solar Generation (MW),Wind Generation (MW),Thermal Generation (MW)\n"
        "2025-05-01 00:00,4000,0,500,3500\n"
        "2025-05-01 01:00,5000,200,600,4200\n"    # 1.0 hr step -> avg demand 4500 MW => 4500 MWh
        "2025-05-01 03:00,3000,800,400,1800\n"    # 2.0 hr irregular step -> avg demand 4000 MW * 2h => 8000 MWh
    )
    res = _run_pipeline(grid_csv, "grid_irregular.csv", intended='energy_consumption')

    # Must safeguard against invalid MW -> kWh user override
    assert res['classification']['dataset_type'] == 'electricity_grid'
    assert len(res['classification']['classification_warnings']) == 1

    grid = res['grid_analysis']
    assert grid['has_timestamp_integration'] is True
    assert grid['observation_span_hours'] == 3.0
    assert grid['demand_summary']['average_mw'] == 4000.0
    assert grid['demand_summary']['peak_mw'] == 5000.0
    assert grid['demand_summary']['integrated_energy_mwh'] == 12500.0  # 4500 + 8000
    assert grid['can_estimate_emissions'] is False
    assert 'cannot be accurately estimated from MW power demand' in grid['grid_emission_disclaimer']
    assert grid['renewable_share_pct'] > 0


def test_universal_stats_correlations_location_and_charts():
    """Produces monthly trends, Pearson correlations, location totals, histogram bins & recommended charts."""
    rows = ["date,electricity_kwh,cooling_tons,facility,category"]
    for m in range(1, 7):
        elec = 1000 * m
        cool = 100 * m  # Perfect positive correlation r = 1.0
        fac = "Engineering Wing" if m % 2 == 0 else "Science Hall"
        rows.append(f"2025-{m:02d},{elec},{cool},{fac},electricity")
    csv_text = "\n".join(rows) + "\n"

    res = _run_pipeline(csv_text, "campus_panel.csv")
    assert res['statistical_summary']['electricity_kwh']['mean'] == 3500.0
    assert len(res['time_series']['monthly']) == 6
    assert len(res['time_series']['period_changes']) == 5
    assert res['location_breakdown'][0]['group'] == 'Engineering Wing'
    assert len(res['correlations']['strong_pairs']) >= 1
    assert res['correlations']['strong_pairs'][0]['pearson_r'] == 1.0
    chart_ids = [c['id'] for c in res['recommended_charts']]
    assert 'time_series_line' in chart_ids
    assert 'xy_scatter' in chart_ids
    assert 'distribution_histogram' in chart_ids
