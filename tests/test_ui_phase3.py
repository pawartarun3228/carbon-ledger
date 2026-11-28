"""Automated Test Suite for Phase 3: Climate-Tech SaaS UI/UX, 9-Item Sidebar,
Advanced Dashboard & Motion Design Accessibility.
"""

import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import init_db, insert_emission_record


@pytest.fixture
def ui_client():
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


class TestSidebarAndNavigation:
    SIDEBAR_ITEMS = [
        b'Dashboard',
        b'Activity Records',
        b'Emission Factor Registry',
        b'Forecasting Lab',
        b'Anomaly Detection',
        b'Recommendations',
        b'Net-Zero Planner',
        b'Sustainability Reports',
        b'Settings',
    ]

    def test_workspace_pages_render_all_9_sidebar_items(self, ui_client):
        for route in ['/dashboard', '/history', '/emission-factors', '/forecasting',
                      '/anomalies', '/recommendations', '/net-zero', '/reports', '/profile']:
            res = ui_client.get(route)
            assert res.status_code == 200, f"Route {route} failed with {res.status_code}"
            assert b'id="clSidebar"' in res.data
            for item in self.SIDEBAR_ITEMS:
                assert item in res.data, f"Sidebar item {item} missing on {route}"

    def test_anomalies_route_requires_login_when_enforced(self, ui_client):
        app.config['ENFORCE_TEST_LOGIN'] = True
        with ui_client.session_transaction() as sess:
            sess.clear()
        res = ui_client.get('/anomalies', follow_redirects=False)
        assert res.status_code == 302
        assert '/login' in res.headers['Location']

    def test_public_and_auth_pages_render_cleanly(self, ui_client):
        app.config['ENFORCE_TEST_LOGIN'] = True
        with ui_client.session_transaction() as sess:
            sess.clear()
        for route in ['/', '/login', '/register', '/forgot-password']:
            res = ui_client.get(route)
            assert res.status_code == 200
            assert b'cl-public-navbar' in res.data


class TestAdvancedDashboardAndMotion:
    def test_dashboard_renders_all_kpis_charts_and_data_quality(self, ui_client):
        insert_emission_record('2024-01', 'electricity', 400, 'kWh', 0.716, 286.4, data_source='Utility Bill', user_id=1)
        insert_emission_record('2024-02', 'petrol', 50, 'litre', 2.31, 115.5, data_source='Fuel Receipt', user_id=1)
        insert_emission_record('2024-03', 'waste_landfill', 100, 'kg', 0.5203, 52.03, data_source='Estimated', user_id=1)
        insert_emission_record('2024-04', 'electricity', 450, 'kWh', 0.716, 322.2, data_source='Utility Bill', user_id=1)

        res = ui_client.get('/dashboard')
        assert res.status_code == 200
        assert b'Scope 1 (Direct)' in res.data
        assert b'Scope 2 (Purchased Energy)' in res.data
        assert b'Scope 3 (Value Chain)' in res.data
        assert b'data-count-to=' in res.data
        assert b'id="monthlyChart"' in res.data
        assert b'id="categoryChart"' in res.data
        assert b'id="scopeChart"' in res.data
        assert b'id="dashboardForecastChart"' in res.data
        assert b'Measured Records:' in res.data
        assert b'Estimated Records:' in res.data

    def test_css_and_js_motion_and_reduced_motion_rules(self, ui_client):
        css_res = ui_client.get('/static/css/style.css')
        assert css_res.status_code == 200
        assert b'prefers-reduced-motion: reduce' in css_res.data
        assert b'.cl-sidebar' in css_res.data
        assert b'.cl-stagger' in css_res.data
        assert b'.cl-skeleton' in css_res.data

        js_res = ui_client.get('/static/js/dashboard.js')
        assert js_res.status_code == 200
        assert b'prefers-reduced-motion' in js_res.data
        assert b'requestAnimationFrame' in js_res.data
        assert b'pagehide' in js_res.data
        assert b'AbortController' in js_res.data
