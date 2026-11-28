"""Automated Test Suite for Phase F: Dataset Intelligence Frontend Studio,
9-Step Sidebar & UI Controls, Profile/Analyze API Workflow, and Org Staging Isolation.
"""

import io
import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import create_user, init_db
from services.auth import hash_password


@pytest.fixture
def di_client():
    app.config['TESTING'] = True
    app.config['ENFORCE_TEST_LOGIN'] = False
    app.config['ENFORCE_CSRF'] = False

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    import models.database as db_module
    original_path_fn = db_module.get_db_path
    db_module.get_db_path = lambda: db_path

    with app.test_client() as client:
        with app.app_context():
            init_db()
        yield client

    app.config['ENFORCE_TEST_LOGIN'] = False
    app.config['ENFORCE_CSRF'] = False
    db_module.get_db_path = original_path_fn
    os.close(db_fd)
    if os.path.exists(db_path):
        os.unlink(db_path)


def test_dataset_intelligence_page_and_sidebar(di_client):
    """GET /dataset-intelligence requires login when enforced and renders 9-step UI + sidebar link."""
    app.config['ENFORCE_TEST_LOGIN'] = True
    try:
        assert di_client.get('/dataset-intelligence').status_code == 302
    finally:
        app.config['ENFORCE_TEST_LOGIN'] = False

    res = di_client.get('/dataset-intelligence')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'Dataset Intelligence' in html
    assert 'Smart CSV Intelligence Studio' in html
    assert 'id="diDropzone"' in html
    assert 'id="diMappingTbody"' in html
    assert 'id="diScatterX"' in html
    assert 'dataset_intelligence.js' in html


def test_profile_and_analyze_api_flow_and_org_isolation(di_client):
    """Profile -> Map Override -> Analyze APIs work end-to-end and isolate staged files per organization."""
    grid_csv = (
        "Date & Time,Demand Met (MW),Solar Generation (MW),Wind Generation (MW)\n"
        "2025-05-01 00:00,4000,0,500\n"
        "2025-05-01 01:00,4200,100,550\n"
        "2025-05-01 02:00,4100,250,600\n"
        "2025-05-01 03:00,4300,450,580\n"
    ).encode('utf-8')

    prof_res = di_client.post(
        '/api/dataset-intelligence/profile',
        data={'file': (io.BytesIO(grid_csv), 'state_grid.csv'), 'intended_type': 'auto'},
        content_type='multipart/form-data'
    )
    assert prof_res.status_code == 200
    prof_json = prof_res.get_json()
    staging_id = prof_json['staging_id']
    assert prof_json['classification']['dataset_type'] == 'electricity_grid'
    assert prof_json['profile']['shape']['row_count'] == 4

    # Analyze staged dataset as Org #1
    ana_res = di_client.post(
        '/api/dataset-intelligence/analyze',
        json={'staging_id': staging_id, 'apply_cleaning': True, 'remember_mapping': False}
    )
    assert ana_res.status_code == 200
    ana_json = ana_res.get_json()
    assert ana_json['analysis']['grid_analysis']['demand_summary']['peak_mw'] == 4300.0
    assert ana_json['carbon_accounting']['has_calculated_emissions'] is False
    assert len(ana_json['scatter_rows']) == 4

    # Cross-organization isolation check: Org #2 user cannot analyze Org #1's staging_id
    app.config['ENFORCE_TEST_LOGIN'] = True
    try:
        uid2 = create_user(
            name='Org Two Admin',
            email='org2@example.org',
            password_hash=hash_password('OrgTwo@2026!'),
            organisation_name='Org Two Research',
            role='admin'
        )
        with di_client.session_transaction() as sess:
            sess['user_id'] = uid2
            sess['user_email'] = 'org2@example.org'

        cross_res = di_client.post(
            '/api/dataset-intelligence/analyze',
            json={'staging_id': staging_id, 'apply_cleaning': True}
        )
        assert cross_res.status_code == 404
    finally:
        app.config['ENFORCE_TEST_LOGIN'] = False
