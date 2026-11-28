"""Automated Test Suite for Phase 7: Multi-Organization Foundation, RBAC,
Immutable Audit Logs, CSRF Enforcement, and Backup Exports.
"""

import json
import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import (
    init_db, create_user, get_user_by_email, get_organization_by_id, get_audit_logs
)
from services.auth import hash_password


@pytest.fixture
def gov_client():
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


def test_multi_org_creation_and_settings_route(gov_client):
    """Creating a user with a new organization creates an isolated organizations record & /settings works."""
    uid = create_user(
        name='Dr. Lin',
        email='lin@climatecampus.org',
        password_hash=hash_password('StrongPass@2026'),
        organisation_name='Nordic Eco Campus',
        organisation_type='University / Educational Institution',
        role='admin'
    )
    user = get_user_by_email('lin@climatecampus.org')
    assert user['organization_id'] > 1
    org = get_organization_by_id(user['organization_id'])
    assert org['name'] == 'Nordic Eco Campus'

    res = gov_client.get('/settings')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'Workspace Access Control (RBAC)' in html
    assert 'Audit Trail &amp; Data Backup' in html
    assert '/settings/backup' in html


def test_rbac_viewer_analyst_admin_permissions(gov_client):
    """Viewer is blocked from mutations (403); Analyst can log data but cannot clear all or backup (403)."""
    app.config['ENFORCE_TEST_LOGIN'] = True
    try:
        viewer_id = create_user(
            name='Read Viewer',
            email='viewer@example.com',
            password_hash=hash_password('Viewer@2026!'),
            role='viewer',
            organization_id=1
        )
        analyst_id = create_user(
            name='Data Analyst',
            email='analyst@example.com',
            password_hash=hash_password('Analyst@2026!'),
            role='analyst',
            organization_id=1
        )

        # Sign in as viewer
        with gov_client.session_transaction() as sess:
            sess['user_id'] = viewer_id
            sess['user_email'] = 'viewer@example.com'

        assert gov_client.post('/add-data', data={'date': '2025-01', 'category': 'electricity', 'activity': '100', 'unit': 'kWh'}).status_code == 403
        assert gov_client.post('/clear-all-data').status_code == 403
        assert gov_client.get('/settings/backup').status_code == 403
        assert gov_client.get('/dashboard').status_code == 200

        # Sign in as analyst
        with gov_client.session_transaction() as sess:
            sess['user_id'] = analyst_id
            sess['user_email'] = 'analyst@example.com'

        add_res = gov_client.post('/add-data', data={'date': '2025-01', 'category': 'electricity', 'activity': '100', 'unit': 'kWh'})
        assert add_res.status_code == 302
        assert gov_client.post('/clear-all-data').status_code == 403
        assert gov_client.get('/settings/backup').status_code == 403
    finally:
        app.config['ENFORCE_TEST_LOGIN'] = False


def test_admin_invite_role_update_audit_and_backup_export(gov_client):
    """Admin can invite workspace member, update role, generate audit trail, and download JSON backup."""
    res_invite = gov_client.post('/settings', data={
        'action': 'invite_member',
        'member_name': 'Lab Researcher',
        'member_email': 'researcher@example.com',
        'member_role': 'viewer'
    }, follow_redirects=True)
    assert res_invite.status_code == 200
    member = get_user_by_email('researcher@example.com')
    assert member is not None
    assert member['role'] == 'viewer'
    assert member['organization_id'] == 1

    # Promote member to analyst
    gov_client.post('/settings', data={
        'action': 'update_role',
        'target_user_id': str(member['id']),
        'new_role': 'analyst'
    }, follow_redirects=True)
    assert get_user_by_email('researcher@example.com')['role'] == 'analyst'

    # Download sanitized JSON backup
    bak_res = gov_client.get('/settings/backup')
    assert bak_res.status_code == 200
    assert bak_res.mimetype == 'application/json'
    bak_data = json.loads(bak_res.get_data(as_text=True))
    assert bak_data['backup_format'] == 'CarbonLedger-OrgBackup-v1'
    assert 'password_hash' not in bak_res.get_data(as_text=True)

    # Check immutable audit log captured actions
    actions = [log['action'] for log in get_audit_logs(organization_id=1, limit=20)]
    assert 'MEMBER_ADDED' in actions
    assert 'USER_ROLE_UPDATED' in actions
    assert 'BACKUP_EXPORTED' in actions


def test_csrf_protection_enforced_when_enabled(gov_client):
    """When ENFORCE_CSRF=True, state-changing requests require a valid session CSRF token."""
    app.config['ENFORCE_CSRF'] = True
    try:
        # First GET establishes session CSRF token
        settings_res = gov_client.get('/settings')
        assert settings_res.status_code == 200
        with gov_client.session_transaction() as sess:
            token = sess.get('csrf_token')
        assert token

        # POST without token is rejected with 403
        no_tok = gov_client.post('/api/calculate', json={'category': 'electricity', 'activity': 100})
        assert no_tok.status_code == 403

        # POST with header X-CSRFToken succeeds
        with_tok = gov_client.post(
            '/api/calculate',
            json={'category': 'electricity', 'activity': 100},
            headers={'X-CSRFToken': token}
        )
        assert with_tok.status_code == 200
        assert with_tok.get_json()['co2e'] == 71.6
    finally:
        app.config['ENFORCE_CSRF'] = False
