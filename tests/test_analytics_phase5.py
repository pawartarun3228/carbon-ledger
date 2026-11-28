"""Automated Test Suite for Phase 5: Multi-Horizon Forecasting Lab & Prediction Intervals,
Persistent Anomaly Audit Review Workflow, Waste Recommendations, and Scenario Comparison.
"""

import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import init_db, insert_emission_record, get_anomaly_reviews_map, get_all_scenarios
from services.forecasting import generate_synthetic_benchmark_dataset, run_forecasting_experiment
from services.recommendation_engine import generate_recommendations
from services.scenario_engine import simulate_decarbonization_scenario


@pytest.fixture
def analytics_client():
    app.config['TESTING'] = True
    app.config['ENFORCE_TEST_LOGIN'] = False

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    import models.database as db_module
    original_path_fn = db_module.get_db_path
    db_module.get_db_path = lambda: db_path

    with app.test_client() as client:
        with app.app_context():
            init_db()
        yield client

    app.config['ENFORCE_TEST_LOGIN'] = False
    db_module.get_db_path = original_path_fn
    os.close(db_fd)
    if os.path.exists(db_path):
        os.unlink(db_path)


def test_forecasting_horizon_and_uncertainty_intervals(analytics_client):
    """Forecasting Lab supports 3/6/12-month horizons with empirical 95% intervals when justified."""
    synth_records = generate_synthetic_benchmark_dataset(num_months=24)
    exp6 = run_forecasting_experiment(synth_records, dataset_type='Synthetic 24 Mo', horizon=6)
    assert exp6['has_sufficient_data'] is True
    assert exp6['horizon'] == 6
    assert len(exp6['future_forecasts']) == 6
    assert exp6['has_uncertainty_interval'] is True
    assert exp6['performance_explanation']
    first_f = exp6['future_forecasts'][0]
    assert first_f['lower_95'] <= first_f['forecast_co2e'] <= first_f['upper_95']

    # HTTP route with horizon=12 on synthetic benchmark
    res = analytics_client.get('/forecasting?benchmark=synthetic&horizon=12')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert '12-Month Horizon' in html
    assert '95% Prediction Interval' in html


def test_persistent_anomaly_review_workflow(analytics_client):
    """POST /anomalies/review/<id> persists auditor status & note across /anomalies and /api/anomalies."""
    for i in range(9):
        insert_emission_record(
            date=f'2024-{i + 1:02d}',
            category='electricity',
            activity=1000.0 + (i * 10),
            unit='kWh',
            emission_factor=0.716,
            co2e=(1000.0 + (i * 10)) * 0.716,
            scope='Scope 2',
            user_id=1
        )

    # Clear extreme spike to trigger Isolation Forest
    spike_id = insert_emission_record(
        date='2024-10',
        category='electricity',
        activity=15000.0,
        unit='kWh',
        emission_factor=0.716,
        co2e=15000.0 * 0.716,
        scope='Scope 2',
        notes='Possible billing consolidation',
        user_id=1
    )

    api_before = analytics_client.get('/api/anomalies').get_json()
    flagged_ids = [r['record_id'] for r in api_before['flagged_records']]
    assert spike_id in flagged_ids
    assert api_before['open_count'] >= 1

    post_res = analytics_client.post(
        f'/anomalies/review/{spike_id}',
        data={'review_status': 'Verified Normal', 'auditor_note': 'Confirmed summer chiller commissioning test.'},
        follow_redirects=True
    )
    assert post_res.status_code == 200
    html = post_res.get_data(as_text=True)
    assert 'Verified Normal' in html
    assert 'Confirmed summer chiller commissioning test.' in html

    reviews_map = get_anomaly_reviews_map(user_id=1)
    assert reviews_map[spike_id]['status'] == 'Verified Normal'

    api_after = analytics_client.get('/api/anomalies').get_json()
    spike_entry = next(r for r in api_after['flagged_records'] if r['record_id'] == spike_id)
    assert spike_entry['review_status'] == 'Verified Normal'
    assert api_after['resolved_count'] >= 1


def test_recommendations_cover_waste_fleet_and_district_heat():
    """Recommendation engine generates Scope-tagged strategies for waste, fleet, and thermal."""
    recs = generate_recommendations([
        {'date': '2025-01', 'category': 'waste_landfill', 'co2e': 600.0},
        {'date': '2025-01', 'category': 'fleet_car_petrol', 'co2e': 300.0},
        {'date': '2025-01', 'category': 'district_heat', 'co2e': 200.0},
    ])
    groups = {r['category_group']: r for r in recs}
    assert 'waste' in groups
    assert groups['waste']['scope_label'] == 'Scope 3'
    assert 'fuel' in groups
    assert groups['fuel']['scope_label'] == 'Scope 1'
    assert 'electricity' in groups
    assert groups['electricity']['scope_label'] == 'Scope 2'


def test_scenario_engine_and_comparison_chart_with_waste(analytics_client):
    """Net-Zero Scenario Engine & /net-zero persist waste reduction and render comparison chart."""
    sim = simulate_decarbonization_scenario(
        {'electricity': 1000.0, 'fuel': 500.0, 'transportation': 300.0, 'waste': 200.0, 'other': 0.0},
        target_reduction_pct=50.0,
        target_year=2030,
        elec_reduction_pct=50.0,
        fuel_reduction_pct=20.0,
        transport_reduction_pct=50.0,
        waste_reduction_pct=50.0
    )
    assert sim['scenario_total_kg'] == 1150.0
    assert sim['savings_kg'] == 850.0
    assert sim['breakdown']['waste']['scenario'] == 100.0

    res = analytics_client.post(
        '/net-zero',
        data={
            'action': 'save_scenario',
            'scenario_name': 'Circular Campus 2030',
            'scenario_target_year': '2030',
            'sim_electricity': '35',
            'sim_fuel': '20',
            'sim_transport': '25',
            'sim_waste': '60',
            'sim_baseline': '2000'
        },
        follow_redirects=True
    )
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'Circular Campus 2030' in html
    assert 'scenarioComparisonChart' in html
    assert 'sim-waste-slider' in html
    saved = get_all_scenarios(user_id=1)
    assert len(saved) == 1
    assert saved[0]['waste_reduction_pct'] == 60.0
