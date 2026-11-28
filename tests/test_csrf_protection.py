"""Comprehensive CSRF Protection & Regression Test Suite.
Tests full application CSRF enforcement (ENFORCE_CSRF=True, ENFORCE_TEST_LOGIN=True)
across Login, Activity CRUD, CSV Preview/Upload (HTML & XHR), Dataset Intelligence XHR,
Net-Zero, Anomaly Review, Settings/Role Management, Duplicate-Header Rejection, & Safe Logging.
"""

import io
import logging
import os
import re
import shutil
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module
from app import app
from models.database import create_user, get_all_emissions, get_user_by_id, init_db
from services.auth import hash_password


def _extract_meta_csrf(html: str) -> str:
    m = re.search(r'<meta\s+name=["\']csrf-token["\']\s+content=["\']([^"\']+)["\']', html, re.I)
    assert m, "Missing <meta name='csrf-token'> in HTML response"
    return m.group(1)


def _extract_form_csrf(html: str) -> str:
    m = re.search(r'<input[^>]*name=["\']csrf_token["\'][^>]*value=["\']([^"\']+)["\']', html, re.I)
    assert m, "Missing hidden csrf_token input in HTML form"
    return m.group(1)


@pytest.fixture
def csrf_client(monkeypatch):
    app.config['TESTING'] = True
    app.config['ENFORCE_TEST_LOGIN'] = True
    app.config['ENFORCE_CSRF'] = True

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    upload_tmp = tempfile.mkdtemp(prefix='di_csrf_uploads_')
    import models.database as db_module
    monkeypatch.setattr(db_module, 'get_db_path', lambda: db_path)
    monkeypatch.setattr(app_module, 'DATASET_UPLOAD_ROOT', upload_tmp)

    with app.test_client() as client:
        with app.app_context():
            init_db()
            uid = create_user(
                name='CSRF Test Admin',
                email='csrf_admin@example.org',
                password_hash=hash_password('StrongPass@2026!'),
                organisation_name='CSRF Org',
                role='admin',
                organization_id=1,
            )
            member_uid = create_user(
                name='CSRF Member',
                email='csrf_member@example.org',
                password_hash=hash_password('StrongPass@2026!'),
                organisation_name='CSRF Org',
                role='viewer',
                organization_id=1,
            )
        yield client, uid, member_uid

    app.config['ENFORCE_TEST_LOGIN'] = False
    app.config['ENFORCE_CSRF'] = False
    os.close(db_fd)
    if os.path.exists(db_path):
        os.unlink(db_path)
    shutil.rmtree(upload_tmp, ignore_errors=True)


def test_login_csrf_enforcement_token_rotation_and_no_cache_headers(csrf_client):
    """1. Login requires valid CSRF token, rotates session token upon auth, and sets Cache-Control: no-store."""
    client, _, _ = csrf_client

    # GET login page & verify no-store cache headers + matching form/meta CSRF tokens
    get_res = client.get('/login')
    assert get_res.status_code == 200
    assert 'no-store' in get_res.headers.get('Cache-Control', '')
    html = get_res.get_data(as_text=True)
    meta_tok = _extract_meta_csrf(html)
    form_tok = _extract_form_csrf(html)
    assert meta_tok == form_tok

    # Missing CSRF token on login POST -> 403
    bad_res = client.post('/login', data={'email': 'csrf_admin@example.org', 'password': 'StrongPass@2026!'})
    assert bad_res.status_code == 403

    # Valid CSRF token on login POST -> 302 to /dashboard and rotates token
    ok_res = client.post(
        '/login',
        data={'email': 'csrf_admin@example.org', 'password': 'StrongPass@2026!', 'csrf_token': form_tok},
    )
    assert ok_res.status_code == 302
    assert '/dashboard' in ok_res.location

    dash_html = client.get('/dashboard').get_data(as_text=True)
    new_tok = _extract_meta_csrf(dash_html)
    assert new_tok != form_tok


def test_activity_add_edit_delete_csrf(csrf_client):
    """2-4. Add, Edit, and Delete activity records require valid form or header CSRF token."""
    client, uid, _ = csrf_client
    login_html = client.get('/login').get_data(as_text=True)
    tok = _extract_form_csrf(login_html)
    client.post('/login', data={'email': 'csrf_admin@example.org', 'password': 'StrongPass@2026!', 'csrf_token': tok})

    # Add page HTML has hidden csrf_token
    add_html = client.get('/add-data').get_data(as_text=True)
    csrf_tok = _extract_form_csrf(add_html)

    # Blocked without token
    assert client.post('/add-data', data={'date': '2025-05', 'category': 'electricity', 'activity': '100', 'unit': 'kWh'}).status_code == 403

    # Succeeds with token
    add_res = client.post(
        '/add-data',
        data={
            'csrf_token': csrf_tok,
            'date': '2025-05',
            'category': 'electricity',
            'activity': '250',
            'unit': 'kWh',
            'data_source': 'Utility Bill',
        },
        follow_redirects=False,
    )
    assert add_res.status_code == 302
    recs = get_all_emissions(user_id=uid)
    assert len(recs) == 1
    rec_id = recs[0]['id']

    # Edit page HTML has hidden csrf_token
    edit_html = client.get(f'/edit-data/{rec_id}').get_data(as_text=True)
    edit_tok = _extract_form_csrf(edit_html)
    assert client.post(f'/edit-data/{rec_id}', data={'date': '2025-05', 'category': 'electricity', 'activity': '300', 'unit': 'kWh'}).status_code == 403
    edit_res = client.post(
        f'/edit-data/{rec_id}',
        data={'csrf_token': edit_tok, 'date': '2025-05', 'category': 'electricity', 'activity': '300', 'unit': 'kWh'},
    )
    assert edit_res.status_code == 302
    assert get_all_emissions(user_id=uid)[0]['activity'] == 300.0

    # Delete blocked without token, succeeds with token
    assert client.post(f'/delete-data/{rec_id}').status_code == 403
    del_res = client.post(f'/delete-data/{rec_id}', data={'csrf_token': edit_tok})
    assert del_res.status_code == 302
    assert get_all_emissions(user_id=uid) == []


def test_csv_preview_xhr_upload_html_form_upload_and_duplicate_header_regression(csrf_client, caplog):
    """5-7. CSV preview, XHR upload (/upload-csv & Dataset Intelligence), HTML form upload, and double-header regression."""
    client, uid, _ = csrf_client
    login_tok = _extract_form_csrf(client.get('/login').get_data(as_text=True))
    client.post('/login', data={'email': 'csrf_admin@example.org', 'password': 'StrongPass@2026!', 'csrf_token': login_tok})

    hist_html = client.get('/history').get_data(as_text=True)
    tok = _extract_meta_csrf(hist_html)

    sample_csv = b"date,category,activity,unit,notes\n2025-05-01,electricity,500,kWh,CSRF Test\n"

    # 5. CSV Preview (fetch POST with X-CSRFToken)
    prev_ok = client.post(
        '/api/preview-csv',
        headers={'X-CSRFToken': tok},
        data={'file': (io.BytesIO(sample_csv), 'preview.csv')},
        content_type='multipart/form-data',
    )
    assert prev_ok.status_code == 200
    assert prev_ok.get_json()['valid_count'] == 1

    # 6a. Legacy CSV upload via XMLHttpRequest with single X-CSRFToken header
    xhr_ok = client.post(
        '/upload-csv',
        headers={'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': tok},
        data={'file': (io.BytesIO(sample_csv), 'xhr_upload.csv')},
        content_type='multipart/form-data',
    )
    assert xhr_ok.status_code == 200
    assert xhr_ok.get_json()['status'] == 'ok'

    # 6b. Dataset Intelligence XHR profile upload with single X-CSRFToken header (the exact reported failure path)
    di_tok = _extract_meta_csrf(client.get('/dataset-intelligence').get_data(as_text=True))
    grid_csv = b"Date & Time,Demand Met (MW),Solar Generation (MW)\n2025-05-01 00:00,4100,0\n2025-05-01 01:00,4200,150\n"
    di_ok = client.post(
        '/api/dataset-intelligence/profile',
        headers={'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': di_tok},
        data={'file': (io.BytesIO(grid_csv), 'grid.csv'), 'intended_type': 'auto'},
        content_type='multipart/form-data',
    )
    assert di_ok.status_code == 200
    staging_id = di_ok.get_json()['staging_id']

    di_ana = client.post(
        '/api/dataset-intelligence/analyze',
        headers={'X-CSRFToken': di_tok},
        json={'staging_id': staging_id, 'apply_cleaning': True},
    )
    assert di_ana.status_code == 200

    # Regression check: comma-concatenated double X-CSRFToken header MUST be rejected safely AND never leak tokens to logs
    with caplog.at_level(logging.WARNING):
        dup_res = client.post(
            '/api/dataset-intelligence/profile',
            headers={'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': f'{di_tok}, {di_tok}'},
            data={'file': (io.BytesIO(grid_csv), 'grid.csv')},
            content_type='multipart/form-data',
        )
    assert dup_res.status_code == 403
    assert 'Invalid or missing CSRF token' in dup_res.get_json()['error']
    assert 'multi_header=True' in caplog.text
    assert di_tok not in caplog.text  # Never log raw secret tokens

    # 7. Standard HTML <form> POST upload (csrf_token hidden field, no AJAX header)
    html_up = client.post(
        '/upload-csv',
        data={'csrf_token': di_tok, 'file': (io.BytesIO(b"date,category,activity,unit\n2025-06-01,diesel,25,litre\n"), 'form.csv')},
        content_type='multipart/form-data',
    )
    assert html_up.status_code == 302
    assert len(get_all_emissions(user_id=uid)) == 2


def test_net_zero_anomaly_review_and_settings_role_management_csrf(csrf_client):
    """8-10. Net-Zero scenario save, Anomaly review submission, and Settings/Role management enforce CSRF."""
    client, uid, member_uid = csrf_client
    login_tok = _extract_form_csrf(client.get('/login').get_data(as_text=True))
    client.post('/login', data={'email': 'csrf_admin@example.org', 'password': 'StrongPass@2026!', 'csrf_token': login_tok})

    # Seed one record so anomaly review exists in DB
    tok = _extract_meta_csrf(client.get('/net-zero').get_data(as_text=True))
    client.post('/add-data', data={'csrf_token': tok, 'date': '2025-05', 'category': 'electricity', 'activity': '400', 'unit': 'kWh'})
    rec_id = get_all_emissions(user_id=uid)[0]['id']

    # 8. Net-Zero scenario saving
    assert client.post('/net-zero', data={'action': 'save_scenario', 'scenario_name': 'NoToken'}).status_code == 403
    nz_res = client.post(
        '/net-zero',
        data={
            'csrf_token': tok,
            'action': 'save_scenario',
            'scenario_name': 'Solar Campus Plan',
            'sim_electricity': '25',
            'sim_fuel': '15',
            'sim_transport': '10',
            'sim_waste': '20',
            'sim_baseline': '5000',
            'scenario_target_year': '2035',
        },
    )
    assert nz_res.status_code == 302

    # 9. Anomaly review submission
    assert client.post(f'/anomalies/review/{rec_id}', data={'review_status': 'Verified Normal'}).status_code == 403
    anom_res = client.post(
        f'/anomalies/review/{rec_id}',
        data={'csrf_token': tok, 'review_status': 'Verified Normal', 'auditor_note': 'CSRF verified'},
    )
    assert anom_res.status_code == 302

    # 10. Settings profile update & RBAC role management
    assert client.post('/settings', data={'action': 'update_role', 'target_user_id': str(member_uid), 'new_role': 'analyst'}).status_code == 403
    role_res = client.post(
        '/settings',
        data={'csrf_token': tok, 'action': 'update_role', 'target_user_id': str(member_uid), 'new_role': 'analyst'},
    )
    assert role_res.status_code == 302
    assert get_user_by_id(member_uid)['role'] == 'analyst'
