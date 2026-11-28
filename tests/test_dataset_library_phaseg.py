"""Automated Test Suite for Phase G: Multi-Dataset Library Storage, Non-Destructive Archives,
Reopen History, Safe Schema Comparison, Exports (Cleaned CSV, Raw CSV, JSON, PDF), & RBAC/Tenant Isolation.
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
from models.database import create_user, get_uploaded_dataset, init_db
from services.auth import hash_password


@pytest.fixture
def di_phaseg_client(monkeypatch):
    app.config['TESTING'] = True
    app.config['ENFORCE_TEST_LOGIN'] = False
    app.config['ENFORCE_CSRF'] = False

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    upload_tmp = tempfile.mkdtemp(prefix='di_phaseg_uploads_')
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


def _upload_and_analyze(client, csv_bytes, filename, metadata=None, dataset_id=None, apply_cleaning=True):
    prof_res = client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(csv_bytes), filename), 'intended_type': 'auto'},
        content_type='multipart/form-data',
    )
    assert prof_res.status_code == 200, prof_res.get_data(as_text=True)
    staging_id = prof_res.get_json()['staging_id']

    ana_res = client.post(
        '/api/dataset-intelligence/analyze',
        json={
            'staging_id': staging_id,
            'dataset_id': dataset_id,
            'save_to_library': True,
            'apply_cleaning': apply_cleaning,
            'remember_mapping': True,
            'intended_type': 'auto',
            'metadata': metadata or {},
        },
    )
    assert ana_res.status_code == 200, ana_res.get_data(as_text=True)
    return ana_res.get_json()


def test_archive_raw_and_cleaned_csv_reopen_and_exports(di_phaseg_client):
    """Uploading BOM/semicolon CSV archives untouched raw bytes + clean CSV, supports reopen, re-analysis & exports."""
    client, _ = di_phaseg_client
    # Raw bytes include UTF-8 BOM, semicolon delimiter, and a duplicate row
    raw_csv_bytes = (
        "\ufeffDate;Electricity Consumption (kWh);Facility\n"
        "2025-01-01;1000;Plant North\n"
        "2025-01-01;1000;Plant North\n"
        "2025-02-01;1500;Plant North\n"
    ).encode('utf-8-sig')

    meta = {
        'title': 'Plant North Q1 Power',
        'source_org': 'Municipal Utility Portal',
        'source_url': 'https://data.gov.example/utility-q1',
        'geographic_coverage': 'North Zone',
        'reporting_period': 'Q1 2025',
    }
    first = _upload_and_analyze(client, raw_csv_bytes, 'plant_north_q1.csv', metadata=meta, apply_cleaning=True)
    ds_id = first['dataset_id']
    assert ds_id is not None
    assert first['run_id'] is not None

    # Re-analyze once more to verify analysis run history accumulation
    rerun = _upload_and_analyze(client, raw_csv_bytes, 'plant_north_q1.csv', metadata=meta, dataset_id=ds_id, apply_cleaning=False)
    assert rerun['dataset_id'] == ds_id
    assert rerun['run_id'] != first['run_id']

    # Verify library listing & reopen endpoint
    list_res = client.get('/api/dataset-intelligence/datasets')
    assert list_res.status_code == 200
    datasets = list_res.get_json()['datasets']
    assert len(datasets) == 1
    assert datasets[0]['title'] == 'Plant North Q1 Power'
    assert datasets[0]['source_org'] == 'Municipal Utility Portal'

    detail_res = client.get(f'/api/dataset-intelligence/datasets/{ds_id}')
    assert detail_res.status_code == 200
    detail = detail_res.get_json()
    assert detail['dataset']['id'] == ds_id
    assert len(detail['history']) == 2
    assert detail['profile']['shape']['row_count'] == 3
    assert len(detail['mapping_plan']['mappings']) == 3

    # Verify Raw CSV export is byte-for-byte untouched original upload
    raw_dl = client.get(f'/dataset-intelligence/{ds_id}/export/raw-csv')
    assert raw_dl.status_code == 200
    assert raw_dl.data == raw_csv_bytes

    # Verify Cleaned CSV export strips BOM & normalizes comma delimiter
    clean_dl = client.get(f'/dataset-intelligence/{ds_id}/export/cleaned-csv')
    assert clean_dl.status_code == 200
    clean_text = clean_dl.get_data(as_text=True)
    assert 'Electricity Consumption (kWh)' in clean_text
    assert ';' not in clean_text

    # Verify JSON export & PDF report export
    json_dl = client.get(f'/dataset-intelligence/{ds_id}/export/json')
    assert json_dl.status_code == 200
    assert json_dl.get_json()['dataset']['id'] == ds_id

    pdf_dl = client.get(f'/dataset-intelligence/{ds_id}/export/pdf')
    assert pdf_dl.status_code == 200
    assert pdf_dl.data.startswith(b'%PDF-')


def test_cross_dataset_comparison_compatible_and_incompatible_guards(di_phaseg_client):
    """Compare works cleanly for compatible datasets and rejects MW-grid vs kWh-energy or domain mismatch."""
    client, _ = di_phaseg_client

    energy_2024 = (
        "Date,Electricity Consumption (kWh)\n"
        "2024-01-01,1000\n"
        "2024-02-01,1200\n"
        "2024-03-01,1100\n"
    ).encode('utf-8')

    energy_2025 = (
        "Date,Electricity Consumption (kWh)\n"
        "2025-01-01,1500\n"
        "2025-02-01,1600\n"
        "2025-03-01,1700\n"
    ).encode('utf-8')

    grid_mw = (
        "Date & Time,Demand Met (MW),Solar Generation (MW)\n"
        "2025-05-01 00:00,4000,0\n"
        "2025-05-01 01:00,4200,150\n"
        "2025-05-01 02:00,4100,300\n"
    ).encode('utf-8')

    waste_csv = (
        "Date,Waste Quantity (kg),Waste Stream\n"
        "2025-01-01,500,Landfill\n"
        "2025-02-01,450,Landfill\n"
    ).encode('utf-8')

    ds_2024 = _upload_and_analyze(client, energy_2024, 'energy_2024.csv', metadata={'title': '2024 Energy'})['dataset_id']
    ds_2025 = _upload_and_analyze(client, energy_2025, 'energy_2025.csv', metadata={'title': '2025 Energy'})['dataset_id']
    ds_grid = _upload_and_analyze(client, grid_mw, 'grid_mw.csv', metadata={'title': 'Grid Power MW'})['dataset_id']
    ds_waste = _upload_and_analyze(client, waste_csv, 'waste.csv', metadata={'title': 'Waste Log'})['dataset_id']

    # 1. Compatible energy comparison
    cmp_ok = client.post('/api/dataset-intelligence/compare', json={'dataset_id_a': ds_2024, 'dataset_id_b': ds_2025})
    assert cmp_ok.status_code == 200
    body_ok = cmp_ok.get_json()
    assert body_ok['compatible'] is True
    assert len(body_ok['metrics_comparison']) >= 2
    labels = {m['metric']: m for m in body_ok['metrics_comparison']}
    assert 'Total Emissions (kg CO2e)' in labels
    assert labels['Total Emissions (kg CO2e)']['delta'] > 0

    # 2. Incompatible: MW power grid vs kWh energy
    cmp_power = client.post('/api/dataset-intelligence/compare', json={'dataset_id_a': ds_2024, 'dataset_id_b': ds_grid})
    assert cmp_power.status_code == 200
    body_power = cmp_power.get_json()
    assert body_power['compatible'] is False
    assert any('MW' in r or 'category' in r.lower() for r in body_power['incompatibility_reasons'])

    # 3. Incompatible: waste vs grid
    cmp_domain = client.post('/api/dataset-intelligence/compare', json={'dataset_id_a': ds_waste, 'dataset_id_b': ds_grid})
    assert cmp_domain.status_code == 200
    assert cmp_domain.get_json()['compatible'] is False


def test_organization_isolation_rbac_and_delete(di_phaseg_client):
    """Datasets cannot be reopened/exported/deleted by another organization; viewers cannot delete; admin delete cleans disk."""
    client, upload_tmp = di_phaseg_client

    csv_bytes = (
        "Date,Electricity Consumption (kWh)\n"
        "2025-01-01,800\n"
        "2025-02-01,900\n"
    ).encode('utf-8')
    ds_id = _upload_and_analyze(client, csv_bytes, 'org1_power.csv')['dataset_id']

    rec_before = get_uploaded_dataset(ds_id, 1)
    assert rec_before is not None
    detail_before = client.get(f'/api/dataset-intelligence/datasets/{ds_id}').get_json()
    raw_path = os.path.join(upload_tmp, rec_before['stored_rel_path'])
    clean_path = os.path.join(upload_tmp, detail_before['latest_run']['cleaned_csv_rel_path'])
    assert os.path.exists(raw_path)
    assert os.path.exists(clean_path)

    app.config['ENFORCE_TEST_LOGIN'] = True
    try:
        # Org 2 user isolation check
        uid_org2 = create_user(
            name='Org2 Admin',
            email='org2_phaseg@example.org',
            password_hash=hash_password('Strong@2026!'),
            organisation_name='Org Two Ltd',
            role='admin',
            organization_id=2,
        )
        with client.session_transaction() as sess:
            sess['user_id'] = uid_org2

        assert client.get(f'/api/dataset-intelligence/datasets/{ds_id}').status_code == 404
        assert client.get(f'/dataset-intelligence/{ds_id}/export/raw-csv').status_code in (302, 404)
        assert client.get(f'/dataset-intelligence/{ds_id}/export/pdf').status_code in (302, 404)
        assert client.get(f'/dataset-intelligence/{ds_id}/export/json').status_code == 404
        assert client.post(f'/api/dataset-intelligence/datasets/{ds_id}/delete').status_code == 404

        # Org 1 viewer RBAC delete check -> 403
        uid_viewer = create_user(
            name='Org1 Viewer',
            email='viewer_phaseg@example.org',
            password_hash=hash_password('Strong@2026!'),
            organisation_name='Default Organization',
            role='viewer',
            organization_id=1,
        )
        with client.session_transaction() as sess:
            sess['user_id'] = uid_viewer

        assert client.post(f'/api/dataset-intelligence/datasets/{ds_id}/delete').status_code == 403
        assert get_uploaded_dataset(ds_id, 1) is not None

        # Org 1 admin delete -> 200 + DB & disk cleanup
        uid_admin = create_user(
            name='Org1 Admin',
            email='admin_phaseg@example.org',
            password_hash=hash_password('Strong@2026!'),
            organisation_name='Default Organization',
            role='admin',
            organization_id=1,
        )
        with client.session_transaction() as sess:
            sess['user_id'] = uid_admin

        del_res = client.post(f'/api/dataset-intelligence/datasets/{ds_id}/delete')
        assert del_res.status_code == 200
        assert del_res.get_json()['status'] == 'deleted'
        assert get_uploaded_dataset(ds_id, 1) is None
        assert not os.path.exists(raw_path)
        assert not os.path.exists(clean_path)
    finally:
        app.config['ENFORCE_TEST_LOGIN'] = False
