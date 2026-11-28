"""Automated Test Suite for Phase C: User-Controlled Column Mapping,
Remembered Organization Mapping Templates, Row-Level Data Quality Validation,
and Non-Destructive Cleaning Preview.
"""

import os
import sys
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.database import (
    get_confirmed_mapping_template,
    init_db,
    save_confirmed_mapping_template,
)
from services.dataset_profiler import profile_csv_dataset
from services.dataset_validator import (
    build_column_mapping_plan,
    validate_and_prepare_cleaned_dataset,
)


@pytest.fixture
def temp_validator_db():
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    import models.database as db_module
    orig_fn = db_module.get_db_path
    db_module.get_db_path = lambda: db_path
    init_db()
    yield
    db_module.get_db_path = orig_fn
    os.close(db_fd)
    if os.path.exists(db_path):
        os.unlink(db_path)


def test_column_mapping_overrides_and_remembered_template(temp_validator_db):
    """User mapping overrides resolve unrecognized fields and recall cleanly for matching schemas."""
    raw = (
        "obs_dt,x_val,dept_name\n"
        "2025-01,420,CS Dept\n"
        "2025-02,460,Physics Dept\n"
    ).encode('utf-8')

    prof = profile_csv_dataset(raw, "custom_energy.csv")
    initial_plan = build_column_mapping_plan(prof)
    assert 'x_val' in initial_plan['unrecognized_fields']

    # Apply explicit override for x_val -> electricity_consumption (kWh) and dept_name -> location
    overrides = {
        'x_val': {'semantic_role': 'electricity_consumption', 'unit': 'kWh'},
        'dept_name': {'semantic_role': 'location', 'unit': ''},
    }
    overridden_plan = build_column_mapping_plan(prof, user_overrides=overrides)
    x_map = next(m for m in overridden_plan['mappings'] if m['column'] == 'x_val')
    assert x_map['selected_role'] == 'electricity_consumption'
    assert x_map['selected_unit'] == 'kWh'
    assert x_map['mapping_source'] == 'user_override'
    assert 'x_val' not in overridden_plan['unrecognized_fields']

    # Save confirmed template under Org #1 and verify recall on a new CSV with identical headers
    save_confirmed_mapping_template(1, 1, overridden_plan['schema_signature'], overrides)
    saved = get_confirmed_mapping_template(1, overridden_plan['schema_signature'])
    recalled_plan = build_column_mapping_plan(prof, saved_mapping=saved)
    assert recalled_plan['matched_remembered_template'] is True
    x_recalled = next(m for m in recalled_plan['mappings'] if m['column'] == 'x_val')
    assert x_recalled['selected_role'] == 'electricity_consumption'
    assert x_recalled['mapping_source'] == 'remembered_template'

    # Organization #2 stays isolated
    assert get_confirmed_mapping_template(2, overridden_plan['schema_signature']) == {}


def test_row_validation_valid_review_rejected_and_cleaning_preview():
    """Classifies Valid, Requires Review, and Rejected rows and keeps raw data separate from cleaned output."""
    raw = (
        "date,category,activity,unit\n"
        "2025-01,electricity,300,kWh\n"
        "2025-02,electricity,320,kWh\n"
        "2025-02,electricity,320,kWh\n"       # Exact duplicate -> Requires Review
        "2025-03,electricity,-45,kWh\n"       # Negative physical quantity -> Requires Review
        "2025-04,electricity,,kWh\n"          # Missing cell -> Requires Review
        "bad-date,electricity,200,kWh\n"      # Invalid date -> Rejected
        "2025-05,electricity,abc,kWh\n"       # Non-numeric -> Rejected
        "2025-06,electricity,500,litres\n"    # Incompatible unit -> Rejected
    ).encode('utf-8')

    prof = profile_csv_dataset(raw, "mixed_quality.csv")
    plan = build_column_mapping_plan(prof)

    # Preview without applying cleaning
    preview_res = validate_and_prepare_cleaned_dataset(prof, plan, apply_cleaning=False)
    assert preview_res['total_rows'] == 8
    assert preview_res['valid_count'] == 2
    assert preview_res['review_count'] == 3
    assert preview_res['rejected_count'] == 3
    assert preview_res['issue_counts']['duplicates'] == 1
    assert preview_res['issue_counts']['negative_values'] == 1
    assert preview_res['issue_counts']['invalid_dates'] == 1
    assert preview_res['issue_counts']['invalid_numerics'] == 1
    assert preview_res['issue_counts']['incompatible_units'] == 1
    assert len(preview_res['original_rows_preview']) == 8
    assert preview_res['cleaned_count'] == 5  # valid + review (excluding rejected)

    # Apply cleaning: excludes duplicates & negative physical violations without touching original preview
    cleaned_res = validate_and_prepare_cleaned_dataset(prof, plan, apply_cleaning=True)
    assert cleaned_res['cleaned_count'] == 3  # 2 valid + 1 missing-cell row; duplicate, negative & rejected excluded
    assert len(cleaned_res['original_rows_preview']) == 8


def test_ambiguous_measurement_triggers_warning():
    """Generic numeric quantity mapped to electricity without units triggers explicit warning."""
    raw = (
        "period,power_val\n"
        "2025-01,1200\n"
        "2025-02,1300\n"
    ).encode('utf-8')
    prof = profile_csv_dataset(raw, "no_unit.csv")
    plan = build_column_mapping_plan(prof, user_overrides={
        'power_val': {'semantic_role': 'electricity_consumption', 'unit': ''}
    })
    assert len(plan['ambiguous_warnings']) == 1
    assert 'no detected measurement unit' in plan['ambiguous_warnings'][0]
