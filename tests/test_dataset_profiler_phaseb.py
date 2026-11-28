"""Automated Test Suite for Phase B: Smart CSV Profiling, Format Detection,
Encoding/Delimiter Handling, Date Parsing, Safety Checks, and Semantic Column Recognition.
"""

import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.dataset_profiler import (
    MAX_DATASET_FILE_BYTES,
    parse_flexible_datetime,
    profile_csv_dataset,
    validate_uploaded_file_safety,
)


def test_file_safety_rejects_executables_empty_and_oversized():
    """Rejects PE/ZIP/binary signatures, wrong extensions, empty files, and >15MB payloads."""
    with pytest.raises(ValueError, match="Unsupported file extension"):
        validate_uploaded_file_safety(b"a,b\n1,2\n", "payload.exe")

    with pytest.raises(ValueError, match="empty"):
        validate_uploaded_file_safety(b"   \r\n", "empty.csv")

    with pytest.raises(ValueError, match="binary"):
        validate_uploaded_file_safety(b"MZ\x90\x00\x03\x00", "sneaky.csv")

    with pytest.raises(ValueError, match="binary"):
        validate_uploaded_file_safety(b"PK\x03\x04fakezip", "archive.csv")

    with pytest.raises(ValueError, match="maximum allowed size"):
        validate_uploaded_file_safety(b"a,b\n" + (b"1,2\n" * (MAX_DATASET_FILE_BYTES // 3)), "huge.csv")


def test_utf8_bom_semicolon_tab_and_leading_comments():
    """Detects UTF-8 BOM, semicolon/tab delimiters, and leading '#' comment lines cleanly."""
    bom_semi = "\ufeffreading_date;Electricity (kWh);Notes\n2025-01;3200;North Wing\n2025-02;3450;North Wing\n".encode("utf-8-sig")
    prof = profile_csv_dataset(bom_semi, "semi_bom.csv")
    assert prof["file_info"]["has_bom"] is True
    assert prof["file_info"]["encoding"] == "utf-8-sig"
    assert prof["file_info"]["delimiter"] == ";"
    assert prof["shape"]["row_count"] == 2
    assert prof["shape"]["column_count"] == 3

    tsv_comments = (
        "# Source: Open Energy Portal\n"
        "# Region: IN\n"
        "timestamp\tdemand_mw\tsolar_mw\n"
        "2025-05-01 00:00\t1200\t0\n"
        "2025-05-01 01:00\t1150\t0\n"
        "2025-05-01 02:00\t1100\t0\n"
    ).encode("utf-8")
    prof_tsv = profile_csv_dataset(tsv_comments, "grid.tsv")
    assert prof_tsv["file_info"]["delimiter"] == "\t"
    assert len(prof_tsv["file_info"]["comment_lines"]) == 2
    assert prof_tsv["date_range"]["interval_hint"] == "hourly"


def test_flexible_date_parsing_variants():
    """Parses varied real-world timestamp/date formats cleanly without breaking numbers."""
    assert parse_flexible_datetime("2024-05").strftime("%Y-%m-%d") == "2024-05-01"
    assert parse_flexible_datetime("15/08/2024").strftime("%Y-%m-%d") == "2024-08-15"
    assert parse_flexible_datetime("2024-08-15 14:30:00").hour == 14
    assert parse_flexible_datetime("2024-08-15T09:15:00Z").minute == 15
    assert parse_flexible_datetime("12345.67") is None
    assert parse_flexible_datetime("NA") is None


def test_semantic_recognition_grid_mw_and_disambiguation():
    """Identifies MW demand/solar/wind separately from kWh electricity and flags ambiguous headers."""
    grid_csv = (
        "Date & Time,Demand Met (MW),Solar Generation (MW),Wind Generation (MW),mystery_metric\n"
        "2025-01-01 00:00,4500,0,620,11\n"
        "2025-01-01 01:00,4320,0,590,12\n"
        "2025-01-01 02:00,4180,0,575,13\n"
        "2025-01-01 03:00,4100,0,580,14\n"
        "2025-01-01 04:00,4250,0,610,15\n"
    ).encode("utf-8")
    prof = profile_csv_dataset(grid_csv, "grid_load.csv")
    mappings = {m["column"]: m for m in prof["semantic_mappings"]}

    assert mappings["Date & Time"]["semantic_role"] == "timestamp"
    assert mappings["Date & Time"]["confidence_level"] == "High"

    assert mappings["Demand Met (MW)"]["semantic_role"] == "electricity_demand"
    assert mappings["Demand Met (MW)"]["detected_unit"] == "MW"
    assert mappings["Demand Met (MW)"]["confidence_level"] == "High"

    assert mappings["Solar Generation (MW)"]["semantic_role"] == "solar_generation"
    assert mappings["Wind Generation (MW)"]["semantic_role"] == "wind_generation"

    assert mappings["mystery_metric"]["semantic_role"] == "unrecognized"
    assert mappings["mystery_metric"]["needs_confirmation"] is True

    # Unit-based disambiguation of generic header "Consumption"
    elec_generic = (
        "period,Consumption (kWh)\n"
        "2025-01,3100\n"
        "2025-02,3200\n"
    ).encode("utf-8")
    elec_prof = profile_csv_dataset(elec_generic, "elec_cons.csv")
    elec_map = {m["column"]: m for m in elec_prof["semantic_mappings"]}
    assert elec_map["Consumption (kWh)"]["semantic_role"] == "electricity_consumption"


def test_statistical_profiling_missing_duplicates_and_outliers():
    """Calculates missing count, duplicates, IQR outliers, negative counts, and preview limit."""
    rows = ["date,electricity_kwh,facility"]
    for i in range(1, 16):
        rows.append(f"2025-01-{i:02d},100,Block A")
    # Duplicate row + missing row + extreme high outlier
    rows.append("2025-01-01,100,Block A")
    rows.append("2025-01-16,,Block B")
    rows.append("2025-01-17,9500,Block A")

    csv_bytes = ("\n".join(rows) + "\n").encode("utf-8")
    prof = profile_csv_dataset(csv_bytes, "stats.csv", preview_limit=12)

    assert prof["shape"]["row_count"] == 18
    assert prof["shape"]["duplicate_row_count"] >= 1
    assert len(prof["preview_rows"]) == 12

    kwh_col = next(c for c in prof["columns"] if c["original_name"] == "electricity_kwh")
    assert kwh_col["missing_count"] == 1
    assert kwh_col["stats"]["iqr_outlier_count"] >= 1
    assert prof["date_range"]["interval_hint"] == "daily"
