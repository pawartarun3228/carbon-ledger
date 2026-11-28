"""Automated Test Suite for Phase 2: Scientific Carbon Accounting & Scope 1/2/3.
Validates:
- Waste (landfill, combustion) & District Heat calculations and unit conversions
- Scope 1 owned fleet vs Scope 3 commuting boundary differentiation
- Historical emission factor versions table & factor provenance preservation
- Data quality tier classification (Measured, Estimated, Synthetic Demo)
- Scope-based filtering & aggregation metrics
- API security (@login_required returning 401 when unauthenticated)
- User-scoped duplicate detection isolation
"""

import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import (
    init_db, get_db, insert_emission_record, get_all_emissions,
    get_emission_stats, get_factor_versions, record_factor_version,
    create_user
)
from services.emission_calculator import calculate_emission
from services.factor_registry import (
    get_factor_registry, validate_unit_compatibility, normalize_unit_conversion,
    resolve_activity_scope, classify_data_quality, get_category_display_group
)
from services.data_validation import validate_activity_entry
from services.aggregation import aggregate_emissions
from services.auth import hash_password


@pytest.fixture
def phase2_client():
    """Provides test client connected to a fresh isolated temporary SQLite DB."""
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


class TestWasteDistrictHeatAndFleetCalculations:
    def test_waste_landfill_kg_and_tonne_conversion(self):
        res_kg = calculate_emission('waste_landfill', 1000, unit='kg')
        res_t = calculate_emission('waste_landfill', 1, unit='tonne')
        assert res_kg['co2e'] == 520.3
        assert res_t['co2e'] == 520.3
        assert res_t['calc_unit'] == 'kg'
        assert res_t['scope'] == 'Scope 3'
        assert res_t['group'] == 'waste'

    def test_waste_combustion_calculation(self):
        res = calculate_emission('waste_combustion', 2, unit='tonnes')
        assert res['co2e'] == round(2000 * 0.0213, 4)
        assert res['scope'] == 'Scope 3'
        assert 'DEFRA' in res['source']

    def test_district_heat_scope_2_and_mwh(self):
        res = calculate_emission('district_heat', 2, unit='MWh')
        assert res['normalized_activity'] == 2000.0
        assert res['co2e'] == round(2000.0 * 0.17965, 4)
        assert res['scope'] == 'Scope 2'
        assert res['group'] == 'thermal'

    def test_incompatible_units_for_new_categories(self):
        ok1, _ = validate_unit_compatibility('waste_landfill', 'kWh')
        assert ok1 is False
        ok2, _ = validate_unit_compatibility('district_heat', 'litre')
        assert ok2 is False
        with pytest.raises(ValueError, match="Unit mismatch"):
            calculate_emission('waste_landfill', 100, unit='kWh')

    def test_scope_boundary_fleet_vs_commute(self):
        fleet_res = calculate_emission('fleet_car_petrol', 100)
        commute_res = calculate_emission('transport_car_petrol', 100)
        assert fleet_res['scope'] == 'Scope 1'
        assert commute_res['scope'] == 'Scope 3'
        assert fleet_res['co2e'] == commute_res['co2e'] == 19.2

        # Explicit organizational control override
        override_res = calculate_emission('transport_car_petrol', 100, boundary_override='owned_fleet')
        assert override_res['scope'] == 'Scope 1'

    def test_methodology_formula_generated(self):
        res = calculate_emission('electricity', 2, unit='MWh', data_source='Utility Bill')
        assert '2,000' in res['methodology_formula']
        assert '0.716' in res['methodology_formula']
        assert res['data_quality'] == 'Measured'


class TestDataQualityAndVersioning:
    def test_data_quality_classification(self):
        assert classify_data_quality('Utility Bill', is_demo=0) == 'Measured'
        assert classify_data_quality('Estimated', is_demo=0) == 'Estimated'
        assert classify_data_quality('Commute Survey', is_demo=0) == 'Estimated'
        assert classify_data_quality('Utility Bill', is_demo=1) == 'Synthetic Demo'

    def test_historical_factor_versions_seeded_and_updatable(self, phase2_client):
        versions = get_factor_versions('electricity')
        assert len(versions) >= 1
        assert versions[0]['is_active'] == 1

        # Record a newer custom version snapshot without losing prior version
        record_factor_version('electricity', {
            'name': 'Grid Electricity (Updated Test)',
            'factor': 0.705,
            'unit': 'kWh',
            'factor_unit': 'kg CO2e/kWh',
            'scope': 'Scope 2',
            'group': 'electricity',
            'source': 'Test Update',
            'version': 'v20.0-test',
            'effective_date': '2025-01-01'
        }, is_active=1)

        all_elec_versions = get_factor_versions('electricity')
        assert len(all_elec_versions) == 2
        active_versions = [v for v in all_elec_versions if v['is_active'] == 1]
        archived_versions = [v for v in all_elec_versions if v['is_active'] == 0]
        assert len(active_versions) == 1
        assert active_versions[0]['version'] == 'v20.0-test'
        assert len(archived_versions) == 1


class TestDatabasePersistenceAndIsolation:
    def test_scope_and_data_quality_persisted_and_filtered(self, phase2_client):
        insert_emission_record('2024-03', 'fleet_car_petrol', 100, 'vehicle-km', 0.192, 19.2, data_source='Travel Log', user_id=1)
        insert_emission_record('2024-03', 'waste_landfill', 100, 'kg', 0.5203, 52.03, data_source='Estimated', user_id=1)

        s1 = get_all_emissions(user_id=1, scope='Scope 1')
        s3 = get_all_emissions(user_id=1, scope='Scope 3')
        est = get_all_emissions(user_id=1, data_quality='Estimated')

        assert len(s1) == 1
        assert s1[0]['category'] == 'fleet_car_petrol'
        assert len(s3) == 1
        assert s3[0]['category'] == 'waste_landfill'
        assert len(est) == 1
        assert est[0]['data_quality'] == 'Estimated'

        agg = aggregate_emissions(get_all_emissions(user_id=1))
        assert agg['scopes']['Scope 1'] == 19.2
        assert agg['scopes']['Scope 3'] == 52.03
        assert agg['groups']['waste'] == 52.03
        assert agg['data_quality_counts']['Measured'] == 1
        assert agg['data_quality_counts']['Estimated'] == 1

    def test_duplicate_detection_isolated_by_user(self, phase2_client):
        u2 = create_user('User Two', 'u2@example.org', hash_password('Pass123!'))
        insert_emission_record('2024-04', 'electricity', 500, 'kWh', 0.716, 358.0, user_id=1)

        # User 2 submitting exact same parameters should NOT see User 1's record as duplicate
        ok_u2, res_u2, _ = validate_activity_entry('2024-04', 'electricity', '500', 'kWh', user_id=u2)
        assert ok_u2 is True
        assert res_u2['duplicate_warning'] is None

        # User 1 submitting same parameters SHOULD see duplicate warning
        ok_u1, res_u1, _ = validate_activity_entry('2024-04', 'electricity', '500', 'kWh', user_id=1)
        assert ok_u1 is True
        assert res_u1['duplicate_warning'] is not None


class TestPhase2RoutesAndAPIs:
    def test_inventory_summary_api_returns_real_scopes_and_driver(self, phase2_client):
        insert_emission_record('2024-05', 'district_heat', 500, 'kWh', 0.17965, 89.825, user_id=1)
        insert_emission_record('2024-05', 'waste_landfill', 200, 'kg', 0.5203, 104.06, user_id=1)

        res = phase2_client.get('/api/inventory-summary')
        assert res.status_code == 200
        data = res.get_json()
        assert data['scopes']['scope_2_kg'] == 89.83
        assert data['scopes']['scope_3_kg'] == 104.06
        assert data['highest_emitting_category'] != 'None'
        assert 'Waste' in data['highest_emitting_category']

    def test_apis_require_authentication_when_enforced(self, phase2_client):
        app.config['ENFORCE_TEST_LOGIN'] = True
        with phase2_client.session_transaction() as sess:
            sess.clear()

        for ep in ['/api/emissions', '/api/inventory-summary', '/api/anomalies', '/api/monthly-emissions', '/api/category-emissions']:
            r = phase2_client.get(ep)
            assert r.status_code == 401

    def test_history_scope_filter_route(self, phase2_client):
        insert_emission_record('2024-05', 'fleet_car_petrol', 100, 'vehicle-km', 0.192, 19.2, user_id=1)
        insert_emission_record('2024-05', 'waste_landfill', 100, 'kg', 0.5203, 52.03, user_id=1)

        res = phase2_client.get('/history?scope=Scope+1')
        assert res.status_code == 200
        assert b'fleet car petrol' in res.data
        assert b'waste landfill' not in res.data
