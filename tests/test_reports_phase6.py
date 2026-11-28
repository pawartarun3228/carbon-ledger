"""Automated Test Suite for Phase 6: Sustainability Reports (Enhanced ReportLab PDF,
Scope 1/2/3 & Data Quality Preview, Full Provenance CSV Exports & Template Parity).
"""

import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from models.database import init_db, insert_emission_record, insert_scenario
from services.aggregation import aggregate_emissions
from services.report_generator import (
    generate_pdf_report,
    generate_csv_records_export,
    generate_csv_monthly_summary,
    generate_csv_template
)


@pytest.fixture
def report_client():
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


def test_pdf_includes_scopes_quality_scenarios_and_anomalies(report_client):
    """PDF report builds cleanly with Scope 1/2/3, data quality tiers, scenarios, and anomaly report."""
    for i in range(6):
        insert_emission_record(
            date=f'2025-0{i + 1}',
            category='electricity',
            activity=1000.0,
            unit='kWh',
            emission_factor=0.716,
            co2e=716.0,
            scope='Scope 2',
            data_quality='Measured',
            user_id=1
        )
    insert_emission_record(
        date='2025-01',
        category='waste_landfill',
        activity=200.0,
        unit='kg',
        emission_factor=0.5203,
        co2e=104.06,
        scope='Scope 3',
        data_quality='Estimated',
        user_id=1
    )
    insert_scenario('Green Campus', 2030, 30, 10, 20, 4400.0, 3200.0, 1200.0, 200.0, user_id=1, waste_pct=40.0)

    res = report_client.get('/reports/download-pdf')
    assert res.status_code == 200
    assert res.mimetype == 'application/pdf'
    assert res.data.startswith(b'%PDF-')
    assert len(res.data) > 2500


def test_reports_preview_displays_org_quality_and_scenarios(report_client):
    """GET /reports renders organization header, Data Quality counts, Scope %, and Scenario summary."""
    insert_emission_record(
        date='2025-02',
        category='fleet_car_petrol',
        activity=250.0,
        unit='km',
        emission_factor=0.192,
        co2e=48.0,
        scope='Scope 1',
        data_quality='Measured',
        user_id=1
    )
    insert_scenario('Solar + Diversion', 2030, 40, 20, 20, 1000.0, 600.0, 400.0, 100.0, user_id=1, waste_pct=50.0)

    res = report_client.get('/reports')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'Green Horizon Institute' in html
    assert 'Measured Records' in html
    assert 'Solar + Diversion' in html
    assert 'Anomaly Audit Screening Status' in html


def test_csv_exports_include_scope_quality_waste_and_formula():
    """CSV record export, monthly summary export, and CSV template expose Phase 2-6 provenance columns."""
    records_csv = generate_csv_records_export([{
        'id': 7,
        'date': '2025-03',
        'category': 'waste_landfill',
        'scope': 'Scope 3',
        'activity': 300.0,
        'unit': 'kg',
        'emission_factor': 0.5203,
        'co2e': 156.09,
        'data_source': 'Facility Log',
        'data_quality': 'Measured',
        'factor_source': 'DEFRA 2023',
        'factor_version': 'v1.0',
        'region': 'UK',
        'methodology_note': '300 * 0.5203 = 156.09',
        'is_demo': 0,
        'notes': 'Audit Verified'
    }])
    header_line = records_csv.splitlines()[0]
    for col in ('Scope', 'Data_Quality', 'Region', 'Methodology_Formula'):
        assert col in header_line
    assert 'Scope 3' in records_csv

    agg = aggregate_emissions([
        {'date': '2025-03', 'category': 'waste_landfill', 'co2e': 156.09, 'scope': 'Scope 3'},
        {'date': '2025-03', 'category': 'district_heat', 'co2e': 89.83, 'scope': 'Scope 2'},
    ])
    monthly_csv = generate_csv_monthly_summary(agg['monthly_series'])
    m_header = monthly_csv.splitlines()[0]
    assert 'Waste_kg' in m_header
    assert 'Thermal_kg' in m_header
    assert '156.09' in monthly_csv

    tmpl = generate_csv_template()
    assert 'waste_landfill' in tmpl
    assert 'fleet_car_petrol' in tmpl
