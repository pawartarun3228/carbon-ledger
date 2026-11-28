"""Automated Test Suite for Phase 4: Activity Search/Pagination/Highlight,
Interactive CSV Preview + XHR Upload, and Emission Factor Registry Search/Details/Versions.
"""

import io
import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import init_db, insert_emission_record, get_all_emissions


@pytest.fixture
def data_client():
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


def test_csv_preview_auth_and_validation(data_client):
    """POST /api/preview-csv requires auth when enforced and validates CSV without DB writes."""
    app.config['ENFORCE_TEST_LOGIN'] = True
    try:
        res_unauth = data_client.post('/api/preview-csv')
        assert res_unauth.status_code == 401
    finally:
        app.config['ENFORCE_TEST_LOGIN'] = False

    # Reject non-CSV extension
    bad_ext = data_client.post(
        '/api/preview-csv',
        data={'file': (io.BytesIO(b'abc'), 'bad.txt')},
        content_type='multipart/form-data'
    )
    assert bad_ext.status_code == 400

    # Valid CSV returns preview without mutating DB
    csv_bytes = (
        "date,category,activity,unit,data_source,notes\n"
        "2025-01,electricity,1000,kWh,Utility Bill,Main meter\n"
        "2025-01,waste_landfill,500,kg,Facility Log,Campus landfill\n"
    ).encode('utf-8')
    before_count = len(get_all_emissions(user_id=1))
    res = data_client.post(
        '/api/preview-csv',
        data={'file': (io.BytesIO(csv_bytes), 'preview_ok.csv')},
        content_type='multipart/form-data'
    )
    assert res.status_code == 200
    payload = res.get_json()
    assert payload['valid_count'] == 2
    assert payload['error_count'] == 0
    assert payload['rows'][0]['scope'] == 'Scope 2'
    assert payload['rows'][1]['scope'] == 'Scope 3'
    assert payload['total_preview_co2e'] == round(1000 * 0.716 + 500 * 0.5203, 2)
    assert len(get_all_emissions(user_id=1)) == before_count

    # Row-level invalid CSV surfaces errors clearly
    invalid_csv = (
        "date,category,activity,unit,data_source,notes\n"
        "2025-01,electricity,-50,kWh,Utility Bill,Negative qty\n"
        "2025-01,unknown_cat,10,kWh,Manual Entry,Unknown\n"
    ).encode('utf-8')
    res_err = data_client.post(
        '/api/preview-csv',
        data={'file': (io.BytesIO(invalid_csv), 'preview_err.csv')},
        content_type='multipart/form-data'
    )
    assert res_err.status_code == 200
    err_payload = res_err.get_json()
    assert err_payload['valid_count'] == 0
    assert err_payload['error_count'] == 2


def test_csv_xhr_upload_and_highlight_redirect(data_client):
    """XHR upload to /upload-csv commits rows and returns JSON redirect with highlights."""
    csv_bytes = (
        "date,category,activity,unit,data_source,notes\n"
        "2025-02,diesel,100,litre,Meter Reading,Backup generator\n"
    ).encode('utf-8')
    res = data_client.post(
        '/upload-csv',
        data={'file': (io.BytesIO(csv_bytes), 'xhr_import.csv')},
        headers={'X-Requested-With': 'XMLHttpRequest'},
        content_type='multipart/form-data'
    )
    assert res.status_code == 200
    body = res.get_json()
    assert body['status'] == 'ok'
    assert body['inserted_count'] == 1
    assert 'highlights=' in body['redirect_url']

    records = get_all_emissions(user_id=1)
    assert len(records) == 1
    assert records[0]['scope'] == 'Scope 1'


def test_history_search_quality_filter_pagination_and_highlight(data_client):
    """GET /history filters by q, data_quality, paginates >15 rows, and highlights new records."""
    inserted_ids = []
    for i in range(18):
        is_demo = 1 if i == 0 else 0
        src = 'Demo Generator' if is_demo else ('Energy Audit Estimate' if i % 2 == 0 else 'Utility Bill')
        rec_id = insert_emission_record(
            date=f'2024-{(i % 12) + 1:02d}',
            category='electricity',
            activity=100 + i,
            unit='kWh',
            emission_factor=0.716,
            co2e=(100 + i) * 0.716,
            data_source=src,
            notes=f'Campus Meter #{i}' + (' SpecialTag' if i == 17 else ''),
            scope='Scope 2',
            data_quality='Synthetic Demo' if is_demo else ('Estimated' if i % 2 == 0 else 'Measured'),
            is_demo=is_demo,
            user_id=1
        )
        inserted_ids.append(rec_id)

    # Page 1 and Page 2 pagination check (15 per page -> 18 total -> 2 pages)
    p1 = data_client.get('/history?page=1')
    assert p1.status_code == 200
    html1 = p1.get_data(as_text=True)
    assert 'Displaying <strong>15</strong> of <strong>18</strong> matching records (Page 1 of 2)' in html1

    p2 = data_client.get('/history?page=2')
    assert p2.status_code == 200
    html2 = p2.get_data(as_text=True)
    assert 'Displaying <strong>3</strong> of <strong>18</strong> matching records (Page 2 of 2)' in html2

    # Keyword search ?q=SpecialTag
    q_res = data_client.get('/history?q=SpecialTag')
    assert q_res.status_code == 200
    q_html = q_res.get_data(as_text=True)
    assert 'Campus Meter #17 SpecialTag' in q_html
    assert 'Displaying <strong>1</strong> of <strong>1</strong>' in q_html

    # Data quality filter
    dq_res = data_client.get('/history?data_quality=Measured')
    assert dq_res.status_code == 200
    dq_html = dq_res.get_data(as_text=True)
    assert 'Displaying <strong>9</strong> of <strong>9</strong>' in dq_html

    # Highlight parameter marks newly added record
    hl_res = data_client.get(f'/history?highlight={inserted_ids[-1]}')
    assert hl_res.status_code == 200
    hl_html = hl_res.get_data(as_text=True)
    assert 'cl-row-highlight' in hl_html
    assert '>New<' in hl_html


def test_emission_factors_registry_ui_and_versions(data_client):
    """GET /emission-factors exposes search, scope/group filters, detail panels, and historical version log."""
    res = data_client.get('/emission-factors')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'id="clFactorSearch"' in html
    assert 'data-scope-filter="Scope 1"' in html
    assert 'id="clFactorGroupFilter"' in html
    assert 'detail-electricity' in html
    assert 'detail-waste_landfill' in html
    assert 'Historical Emission Factor Version Log' in html
    assert 'v19.0 (Verified Official)' in html


def test_edit_data_boundary_and_formula_ui(data_client):
    """GET /edit-data/<id> includes boundary override and methodology preview."""
    rec_id = insert_emission_record(
        date='2025-03',
        category='fleet_car_petrol',
        activity=100,
        unit='km',
        emission_factor=0.192,
        co2e=19.2,
        data_source='Fuel Card',
        notes='Pool sedan',
        scope='Scope 1',
        data_quality='Measured',
        methodology_note='100.0 km * 0.192 kg CO2e/vkm = 19.2 kg CO2e',
        user_id=1
    )
    res = data_client.get(f'/edit-data/{rec_id}')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'name="boundary_override"' in html
    assert 'id="preview-formula-val"' in html
