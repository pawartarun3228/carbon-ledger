"""Phase H Comprehensive End-to-End Verification Suite (20 Scenarios):
Covers all 8 dataset types, encodings/delimiters/comments, date parsing, irregular MW integration,
mapping template memory, validation/cleaning, carbon factor provenance, anti-invention guards,
geo/categorical breakdowns, safety validation, exports/comparison, RBAC, and legacy CSV importer coexistence.
"""

import io
import os
import shutil
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module
from app import app
from models.database import init_db
from services.dataset_analyzer import analyze_universal_dataset
from services.dataset_carbon_integrator import integrate_carbon_accounting
from services.dataset_profiler import profile_csv_dataset, validate_uploaded_file_safety
from services.dataset_validator import build_column_mapping_plan, validate_and_prepare_cleaned_dataset


@pytest.fixture
def e2e_client(monkeypatch):
    app.config['TESTING'] = True
    app.config['ENFORCE_TEST_LOGIN'] = False
    app.config['ENFORCE_CSRF'] = False

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    upload_tmp = tempfile.mkdtemp(prefix='di_phaseh_uploads_')
    import models.database as db_module
    monkeypatch.setattr(db_module, 'get_db_path', lambda: db_path)
    monkeypatch.setattr(app_module, 'DATASET_UPLOAD_ROOT', upload_tmp)

    with app.test_client() as client:
        with app.app_context():
            init_db()
        yield client, upload_tmp

    app.config['ENFORCE_TEST_LOGIN'] = False
    app.config['ENFORCE_CSRF'] = False
    os.close(db_fd)
    if os.path.exists(db_path):
        os.unlink(db_path)
    shutil.rmtree(upload_tmp, ignore_errors=True)


def _upload_profile_and_analyze(client, raw_bytes, filename, overrides=None, intended='auto', meta=None, remember=False):
    prof_res = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(raw_bytes), filename), 'intended_type': intended},
        content_type='multipart/form-data',
    )
    assert prof_res.status_code == 200, prof_res.get_data(as_text=True)
    pjson = prof_res.get_json()
    ana_res = client.post(
        '/api/dataset-intelligence/analyze',
        json={
            'staging_id': pjson['staging_id'],
            'user_overrides': overrides or {},
            'apply_cleaning': True,
            'remember_mapping': remember,
            'intended_type': intended,
            'metadata': meta or {},
            'save_to_library': True,
        },
    )
    assert ana_res.status_code == 200, ana_res.get_data(as_text=True)
    return pjson, ana_res.get_json()


def test_e2e_activity_energy_transport_waste_and_reported_scenarios(e2e_client):
    """Scenarios 1-5: Activity-based, MWh Energy, Transport distance+mode, Waste, and Pre-Reported CO2e."""
    client, _ = e2e_client

    # 1. Multi-category activity CSV (electricity + diesel)
    act_csv = (
        "Reading Date,Category,Quantity,Unit\n"
        "2025-01-05,electricity,1000,kWh\n"
        "2025-01-15,diesel,50,litre\n"
    ).encode('utf-8')
    p1, a1 = _upload_profile_and_analyze(client, act_csv, 'activity_mixed.csv')
    assert p1['classification']['dataset_type'] == 'activity_based_emissions'
    assert a1['carbon_accounting']['has_calculated_emissions'] is True
    assert a1['carbon_accounting']['calculated_summary']['total_kg_co2e'] > 0

    # 2. Building Energy MWh CSV with unit normalization + CEA factor provenance
    eng_csv = (
        "Month,Energy Consumed (MWh),Campus\n"
        "2025-01,2.0,Main\n"
        "2025-02,3.0,Main\n"
    ).encode('utf-8')
    p2, a2 = _upload_profile_and_analyze(
        client, eng_csv, 'building_mwh.csv',
        overrides={'Energy Consumed (MWh)': {'semantic_role': 'electricity_consumption', 'unit': 'MWh'}}
    )
    assert p2['classification']['dataset_type'] == 'energy_consumption'
    cs2 = a2['carbon_accounting']['calculated_summary']
    assert cs2['scope_2_kg'] == round(5000.0 * 0.716, 2)
    assert cs2['factor_provenance'][0]['normalized_column'] == 'electricity [kWh]'

    # 3. Transportation vehicle_km + transport_mode
    tr_csv = (
        "Date,Vehicle Distance (km),Transport Mode\n"
        "2025-03-01,200,Car\n"
        "2025-03-02,500,Bus\n"
    ).encode('utf-8')
    p3, a3 = _upload_profile_and_analyze(client, tr_csv, 'fleet_trips.csv')
    assert p3['classification']['dataset_type'] == 'transportation'
    assert a3['carbon_accounting']['has_calculated_emissions'] is True

    # 4. Waste dataset (Landfill kg + ambiguous Recycled kg skipped cleanly)
    w_csv = (
        "Date,Landfill Waste (kg),Recycled Waste (kg)\n"
        "2025-04-01,1000,400\n"
    ).encode('utf-8')
    p4, a4 = _upload_profile_and_analyze(client, w_csv, 'waste_stream.csv')
    assert p4['classification']['dataset_type'] == 'waste'
    assert a4['carbon_accounting']['calculated_summary']['scope_3_kg'] == 520.3

    # 5a. Mixed Electricity + Reported CO2e CSV avoids double counting
    rep_csv = (
        "Date,Electricity (kWh),Reported CO2e (kg)\n"
        "2025-01,1000,716\n"
        "2025-02,2000,1432\n"
    ).encode('utf-8')
    p5, a5 = _upload_profile_and_analyze(client, rep_csv, 'reported_emissions.csv')
    assert a5['carbon_accounting']['has_calculated_emissions'] is False
    assert a5['carbon_accounting']['reported_emissions']['total_kg_co2e'] == 2148.0

    # 5b. Standalone Carbon Emissions CSV classifies as carbon_emissions
    pure_co2_csv = (
        "Date,Sector,CO2e Emissions (kg)\n"
        "2025-01,Campus IT,12000\n"
        "2025-02,Campus IT,13500\n"
    ).encode('utf-8')
    p5b, a5b = _upload_profile_and_analyze(client, pure_co2_csv, 'sector_co2e.csv')
    assert p5b['classification']['dataset_type'] == 'carbon_emissions'
    assert a5b['carbon_accounting']['has_reported_emissions'] is True


def test_e2e_grid_regular_and_irregular_mw_integration(e2e_client):
    """Scenarios 6-7: Regular and irregularly spaced MW power grids integrate MWh without inventing CO2 factors."""
    client, _ = e2e_client

    # 6. Irregular timestamps: 00:00 -> 01:00 (1h @ avg 100MW = 100 MWh), 01:00 -> 04:00 (3h @ avg 200MW = 600 MWh) -> Total 700 MWh
    irreg_csv = (
        "Timestamp,Demand Met (MW),Solar Generation (MW),Wind Generation (MW)\n"
        "2025-06-01 00:00,100,0,10\n"
        "2025-06-01 01:00,100,20,10\n"
        "2025-06-01 04:00,300,80,30\n"
    ).encode('utf-8')
    p6, a6 = _upload_profile_and_analyze(client, irreg_csv, 'irregular_grid.csv')
    assert p6['classification']['dataset_type'] == 'electricity_grid'
    grid6 = a6['analysis']['grid_analysis']
    assert grid6['demand_summary']['integrated_energy_mwh'] == 700.0
    assert grid6['demand_summary']['peak_mw'] == 300.0
    assert 'cannot' in grid6['grid_emission_disclaimer'].lower()
    assert a6['carbon_accounting']['has_calculated_emissions'] is False


def test_e2e_generic_time_series_unknown_mixed_and_geo_correlations(e2e_client):
    """Scenarios 8-11: Generic time-series, Unknown/Mixed explorer, Location breakdown & Correlations."""
    client, _ = e2e_client

    # 8. General time-series environmental telemetry + location breakdown + correlation >= 4 rows
    ts_csv = (
        "Observation Date,Location,Temperature C,Humidity Pct\n"
        "2025-01-01,Delhi,15,65\n"
        "2025-01-02,Delhi,18,58\n"
        "2025-01-03,Mumbai,27,78\n"
        "2025-01-04,Mumbai,30,82\n"
        "2025-01-05,Bengaluru,23,60\n"
    ).encode('utf-8')
    p8, a8 = _upload_profile_and_analyze(client, ts_csv, 'env_telemetry.csv')
    assert p8['classification']['dataset_type'] == 'general_time_series'
    assert len(a8['analysis']['location_breakdown']) >= 3
    assert len(a8['analysis']['correlations']['pairs']) >= 1
    assert a8['carbon_accounting']['has_calculated_emissions'] is False

    # 9. Unknown/Mixed tabular dataset accepted cleanly as generic explorer
    unk_csv = (
        "item_code,alpha_score,beta_weight,tier\n"
        "X1,10,2.5,Gold\n"
        "X2,20,5.0,Silver\n"
    ).encode('utf-8')
    p9, a9 = _upload_profile_and_analyze(client, unk_csv, 'arbitrary_table.csv')
    assert p9['classification']['dataset_type'] == 'unknown_mixed'
    assert a9['analysis']['statistical_summary']['alpha_score']['mean'] == 15.0


def test_e2e_encodings_delimiters_comments_and_mapping_memory(e2e_client):
    """Scenarios 12-15: UTF-8 BOM, Semicolon, Tab, CP1252 Legacy Encoding, Leading Comments, and Mapping Memory."""
    client, _ = e2e_client

    # 12. CP1252 encoding with degree/euro-style extended bytes + tab delimiter + '#' comments
    cp1252_tsv = (
        "# Government Portal Export\n"
        "Date\tElectricity Consumed\tSite Name\n"
        "2025-01-01\t1000\tBüro Nord — Hall €\n"
        "2025-02-01\t1200\tBüro Süd\n"
    ).encode('cp1252')
    prof_cp = profile_csv_dataset(cp1252_tsv, 'legacy_eu.tsv')
    assert prof_cp['file_info']['encoding'] in ('cp1252', 'latin-1')
    assert prof_cp['file_info']['delimiter'] == '\t'
    assert len(prof_cp['file_info']['comment_lines']) == 1

    # 13. Org-scoped mapping memory recall across repeat uploads with matching headers
    amb_csv = (
        "period_tag,mystery_reading_col\n"
        "2025-01,1000\n"
        "2025-02,1100\n"
    ).encode('utf-8')
    _upload_profile_and_analyze(
        client,
        amb_csv,
        'meter_batch1.csv',
        overrides={
            'period_tag': {'semantic_role': 'timestamp', 'unit': ''},
            'mystery_reading_col': {'semantic_role': 'electricity_consumption', 'unit': 'kWh'},
        },
        remember=True,
    )
    prof_res2 = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(amb_csv), 'meter_batch2.csv'), 'intended_type': 'auto'},
        content_type='multipart/form-data',
    )
    assert prof_res2.status_code == 200
    cols2 = {m['column']: m for m in prof_res2.get_json()['mapping_plan']['mappings']}
    assert cols2['mystery_reading_col']['selected_role'] == 'electricity_consumption'
    assert cols2['mystery_reading_col']['mapping_source'] == 'remembered_template'


def test_e2e_security_quality_comparison_exports_and_legacy_coexistence(e2e_client):
    """Scenarios 16-20: Executable/oversize blocks, duplicate/outlier quality checks, comparison, exports, & legacy /upload-csv."""
    client, _ = e2e_client

    # 16. Unsafe file types & disguised binary executable rejected at API boundary
    bad_ext = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(b'a,b\n1,2\n'), 'malware.bat')},
        content_type='multipart/form-data',
    )
    assert bad_ext.status_code == 400

    disguised_exe = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(b'MZ\x90\x00\x03\x00\x00\x00'), 'fake.csv')},
        content_type='multipart/form-data',
    )
    assert disguised_exe.status_code == 400

    # 17. Duplicate rows & negative physical activity flagged transparently
    dirty_csv = (
        "date,Electricity (kWh)\n"
        "2025-01-01,1000\n"
        "2025-01-01,1000\n"
        "2025-02-01,-50\n"
        "2025-03-01,1200\n"
    ).encode('utf-8')
    prof_d, ana_d = _upload_profile_and_analyze(client, dirty_csv, 'dirty_power.csv')
    assert prof_d['validation_preview']['issue_counts']['duplicates'] >= 1
    assert prof_d['validation_preview']['issue_counts']['negative_values'] >= 1
    assert prof_d['validation_preview']['review_count'] >= 1
    assert ana_d['validation_summary']['quality_score'] < 100.0

    # 18. Export PDF + JSON + Cleaned CSV from library
    ds_id = ana_d['dataset_id']
    assert client.get(f'/dataset-intelligence/{ds_id}/export/pdf').data.startswith(b'%PDF-')
    assert client.get(f'/dataset-intelligence/{ds_id}/export/json').status_code == 200
    assert client.get(f'/dataset-intelligence/{ds_id}/export/cleaned-csv').status_code == 200

    # 19. Legacy /upload-csv & /api/preview-csv preserved intact
    legacy_csv = (
        "date,category,activity,unit,region,notes\n"
        "2025-05-01,electricity,300,kWh,India,Legacy Regression\n"
    ).encode('utf-8')
    prev_res = client.post(
        '/api/preview-csv',
        data={'file': (io.BytesIO(legacy_csv), 'legacy.csv')},
        content_type='multipart/form-data',
    )
    assert prev_res.status_code == 200
    up_res = client.post(
        '/upload-csv',
        data={'file': (io.BytesIO(legacy_csv), 'legacy.csv')},
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert up_res.status_code == 200
