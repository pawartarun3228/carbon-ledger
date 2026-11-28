"""Final Verification Suite for Phase 8: Readiness Probe, HTTP Security Headers,
Graceful Error Handling, and Full Workspace Route Health Check.
"""

import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import init_db


@pytest.fixture
def final_client():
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


def test_health_endpoint_and_security_headers(final_client):
    """GET /health returns 200 readiness payload with documented security headers."""
    res = final_client.get('/health')
    assert res.status_code == 200
    body = res.get_json()
    assert body['status'] == 'ok'
    assert body['factors_loaded'] >= 13

    assert res.headers.get('X-Content-Type-Options') == 'nosniff'
    assert res.headers.get('X-Frame-Options') == 'SAMEORIGIN'
    assert res.headers.get('Referrer-Policy') == 'strict-origin-when-cross-origin'


def test_not_found_handlers_api_and_web(final_client):
    """Unknown /api/ route returns JSON 404; /favicon.ico returns SVG 200; unknown HTML route cleanly redirects."""
    fav_res = final_client.get('/favicon.ico')
    assert fav_res.status_code == 200
    assert 'svg' in fav_res.mimetype

    asset_404 = final_client.get('/missing-icon.png')
    assert asset_404.status_code == 404

    api_res = final_client.get('/api/does-not-exist')
    assert api_res.status_code == 404
    assert 'error' in api_res.get_json()

    web_res = final_client.get('/nonexistent-workspace-page')
    assert web_res.status_code == 302


def test_all_primary_routes_return_200(final_client):
    """End-to-end route sweep across all public and authenticated SaaS modules."""
    routes = [
        '/', '/login', '/register', '/forgot-password',
        '/dashboard', '/history', '/activities', '/add-data',
        '/emission-factors', '/forecasting', '/anomalies',
        '/recommendations', '/net-zero', '/reports',
        '/methodology', '/profile', '/settings'
    ]
    for route in routes:
        res = final_client.get(route)
        assert res.status_code == 200, f"Expected 200 on {route}, got {res.status_code}"
