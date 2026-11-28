"""Regression Test Suite for OWID Historical Carbon Emissions Dataset,
50 MB Configurable Upload Limits, HTTP 413 JSON Handling, Quality Classification,
and Historical Macro Carbon Analytics.
"""

import io
import os
import shutil
import sys
import tempfile
import time
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module
from app import app
from models.database import init_db, list_uploaded_datasets
from services.dataset_profiler import MAX_DATASET_FILE_BYTES, MAX_DATASET_FILE_MB


@pytest.fixture
def owid_client(monkeypatch):
    app.config['TESTING'] = True
    app.config['ENFORCE_TEST_LOGIN'] = False
    app.config['ENFORCE_CSRF'] = False

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    upload_tmp = tempfile.mkdtemp(prefix='di_owid_uploads_')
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


def _build_synthetic_owid_csv(target_bytes: int = 21 * 1024 * 1024) -> bytes:
    """Builds a realistic ~21 MB OWID CO2 CSV (>= 17,214 rows x 13 cols) with historical gaps & World rows."""
    header = "country,year,iso_code,population,gdp,co2,co2_per_capita,co2_per_gdp,coal_co2,oil_co2,gas_co2,cement_co2,share_global_co2\n"
    sample_countries = [
        ("World", "", "7.9e9", "", "37150.2", "4.7", "", "15100.4", "11800.1", "7800.5", "1600.2", "100.0"),
        ("China", "CHN", "1412000000", "2.5e13", "11400.5", "8.07", "0.45", "7900.1", "1650.2", "740.0", "850.1", "30.68"),
        ("United States", "USA", "338000000", "2.3e13", "5057.3", "14.96", "0.22", "980.4", "2250.3", "1680.1", "41.2", "13.61"),
        ("India", "IND", "1417000000", "1.1e13", "2830.1", "2.00", "0.26", "1850.2", "680.4", "135.2", "149.0", "7.62"),
        ("Germany", "DEU", "83000000", "4.5e12", "665.6", "8.02", "0.15", "220.1", "260.4", "155.3", "13.1", "1.79"),
    ]
    # Add an early-1800s partial historical row with missing GDP & missing cement_co2 (realistic OWID sparsity)
    early_row_template = "United Kingdom,{yr},GBR,21000000,,120.5,5.74,,115.2,0.0,0.0,,45.0\n"

    buf = io.StringIO()
    buf.write(header)
    row_num = 0
    while buf.tell() < target_bytes:
        batch_id = row_num // 600
        yr_offset = (row_num // 6) % 100
        idx = row_num % 6
        if idx < len(sample_countries):
            c, iso, pop, gdp, co2, pc, pgdp, coal, oil, gas, cem, share = sample_countries[idx]
            cur_yr = 1920 + yr_offset
            country_name = c if (c == 'World' and batch_id == 0) else f"{c}_{batch_id}"
            gdp_val = "" if (row_num % 12 == 0) else gdp
            buf.write(f"{country_name},{cur_yr},{iso},{pop},{gdp_val},{co2},{pc},{pgdp},{coal},{oil},{gas},{cem},{share}\n")
        else:
            cur_yr = 1800 + yr_offset
            buf.write(early_row_template.format(yr=cur_yr).replace("United Kingdom", f"UK_Hist_{batch_id}", 1))
        row_num += 1
    return buf.getvalue().encode('utf-8')


def test_50mb_limit_configuration_and_oversized_413_handling(owid_client, monkeypatch):
    """Unified upload limit is >= 50 MB; > limit rejects cleanly with structured JSON 413 & zero partial DB rows."""
    client, _ = owid_client
    assert MAX_DATASET_FILE_MB >= 50
    assert app.config['MAX_CONTENT_LENGTH'] == MAX_DATASET_FILE_BYTES

    page_html = client.get('/dataset-intelligence').get_data(as_text=True)
    assert f'data-max-upload-mb="{MAX_DATASET_FILE_MB}"' in page_html
    assert f'Max {MAX_DATASET_FILE_MB} MB' in page_html

    # Test > configured limit with a realistic tight test override to avoid allocating > 51 MB in CI RAM unnecessarily
    monkeypatch.setitem(app.config, 'MAX_CONTENT_LENGTH', 1024 * 1024)  # 1 MB override for boundary test
    over_limit_bytes = b"country,year,co2\n" + (b"India,2022,2830.1\n" * 65000)  # ~1.17 MB > 1 MB
    res_413 = client.post(
        '/api/dataset-intelligence/profile',
        headers={'X-Requested-With': 'XMLHttpRequest'},
        data={'file': (io.BytesIO(over_limit_bytes), 'too_large.csv')},
        content_type='multipart/form-data',
    )
    assert res_413.status_code == 413
    body = res_413.get_json()
    assert body is not None and 'error' in body
    assert 'upload limit' in body['error'].lower()
    assert list_uploaded_datasets(1) == []  # No incomplete DB record created


def test_large_21mb_owid_co2_profiling_classification_quality_and_analysis(owid_client):
    """~21 MB OWID CO2 CSV (between 15-50 MB) profiles fast, classifies as Historical Carbon Emissions,
    preserves valid rows despite optional missing GDP/ISO, and analyzes global/country/per-capita trends."""
    client, _ = owid_client

    owid_bytes = _build_synthetic_owid_csv(target_bytes=21 * 1024 * 1024)
    assert len(owid_bytes) > 20 * 1024 * 1024
    assert len(owid_bytes) < MAX_DATASET_FILE_BYTES

    t0 = time.perf_counter()
    prof_res = client.post(
        '/api/dataset-intelligence/profile',
        headers={'X-Requested-With': 'XMLHttpRequest'},
        data={'file': (io.BytesIO(owid_bytes), 'owid_co2.csv'), 'intended_type': 'auto'},
        content_type='multipart/form-data',
    )
    elapsed = time.perf_counter() - t0
    assert prof_res.status_code == 200, prof_res.get_data(as_text=True)
    assert elapsed < 90.0, f"21 MB profiling took too long: {elapsed:.2f}s"

    pj = prof_res.get_json()
    assert pj['profile']['shape']['column_count'] == 13
    assert pj['profile']['shape']['row_count'] > 200000
    assert pj['classification']['dataset_type'] == 'historical_carbon_emissions'
    assert pj['classification']['dataset_type_label'] == 'Historical Carbon Emissions Dataset'

    # Data quality: optional blanks (GDP / ISO on World) must NOT trigger review on valid country-year emissions rows
    val_prev = pj['validation_preview']
    assert val_prev['rejected_count'] == 0
    assert val_prev['valid_count'] > val_prev['review_count']

    # Run compact OWID subset analysis through /analyze to verify historical analytics & non-recalculation
    compact_owid = (
        "country,year,iso_code,population,gdp,co2,co2_per_capita,co2_per_gdp,coal_co2\n"
        "World,2020,,7800000000,,35000,4.49,,14000\n"
        "World,2021,,7900000000,,37150,4.70,,15100\n"
        "China,2020,CHN,1411000000,2.4e13,10950,7.76,0.46,7600\n"
        "China,2021,CHN,1412000000,2.5e13,11400,8.07,0.45,7900\n"
        "United States,2021,USA,338000000,2.3e13,5057,14.96,0.22,980\n"
        "India,2021,IND,1417000000,1.1e13,2830,2.00,0.26,1850\n"
        "Unknown Island,2021,ISL,100000,,,,,,\n"  # All metrics blank -> properly flagged for review
    ).encode('utf-8')

    p_compact = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(compact_owid), 'owid_compact.csv'), 'intended_type': 'auto'},
        content_type='multipart/form-data',
    ).get_json()
    assert p_compact['classification']['dataset_type'] == 'historical_carbon_emissions'
    assert p_compact['validation_preview']['valid_count'] == 6
    assert p_compact['validation_preview']['review_count'] == 1

    ana_res = client.post(
        '/api/dataset-intelligence/analyze',
        json={'staging_id': p_compact['staging_id'], 'apply_cleaning': True, 'save_to_library': True},
    )
    assert ana_res.status_code == 200
    aj = ana_res.get_json()

    # Must NEVER recalculate CO2 emissions using factors
    assert aj['carbon_accounting']['has_calculated_emissions'] is False
    assert aj['carbon_accounting']['has_reported_emissions'] is True

    hist = aj['analysis']['historical_analysis']
    assert hist['country_wise_top'][0]['country'] == 'China'
    assert hist['country_wise_top'][0]['latest_co2'] == 11400.0
    assert hist['per_capita_top'][0]['country'] == 'United States'
    # Global trend uses 'World' aggregate rather than double-counting World + China + US + India
    assert 'World' in hist['aggregation_basis']
    assert hist['global_trend'][-1] == {'year': '2021', 'co2': 37150.0}
    assert any(m['column'] == 'gdp' and m['missing_count'] > 0 for m in hist['missing_value_analysis'])


def test_regression_unicode_subscripts_encodings_activity_and_grid_preserved(owid_client):
    """Unicode subscript CO2 headers, CP1252/BOM encodings, activity-based CSVs, and MW grids remain accurate."""
    client, _ = owid_client

    # 1. OWID compact CSV with Unicode subscript 'CO₂' & CP1252/UTF-8 BOM
    unicode_co2 = (
        "\ufeffEntity;Code;Year;Annual CO₂ emissions;GDP\n"
        "India;IND;1850;12.5;\n"
        "India;IND;2022;2830.1;11000000000000\n"
    ).encode('utf-8-sig')
    p_uni = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(unicode_co2), 'owid_subscripts.csv')},
        content_type='multipart/form-data',
    )
    assert p_uni.status_code == 200
    assert p_uni.get_json()['classification']['dataset_type'] == 'historical_carbon_emissions'

    # 2. Corporate Activity-Based Emission dataset preserved
    act_csv = b"date,category,activity,unit\n2025-01,electricity,1000,kWh\n2025-01,diesel,50,litre\n"
    p_act = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(act_csv), 'activity.csv')},
        content_type='multipart/form-data',
    ).get_json()
    assert p_act['classification']['dataset_type'] == 'activity_based_emissions'

    # 3. MW Electricity Grid dataset preserved
    grid_csv = b"Date & Time,Demand Met (MW),Solar Generation (MW)\n2025-05-01 00:00,4000,0\n2025-05-01 01:00,4200,100\n"
    p_grid = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(grid_csv), 'grid_mw.csv')},
        content_type='multipart/form-data',
    ).get_json()
    assert p_grid['classification']['dataset_type'] == 'electricity_grid'
