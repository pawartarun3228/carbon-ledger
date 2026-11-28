"""Universal Dataset Column Mapping, Data Quality Validation & Cleaning Preview Service.

Phase C capabilities:
1. Build editable column-mapping plans combining Phase B semantic inference,
   remembered organization schema mappings, and explicit user overrides.
2. Validate every row non-destructively into Valid, Requires Review, and Rejected buckets:
   - Invalid/unparseable dates, wrong numeric types, incompatible units -> Rejected.
   - Missing values, duplicate rows, negative quantities on physical volumes, statistical
     outliers, unconfirmed ambiguous fields -> Requires Review.
3. Generate transparent data quality indicators/scores and non-destructive cleaning previews
   keeping original uploaded data strictly separated from cleaned analytical rows.
"""

import csv
import hashlib
import io
from collections import Counter

from services.dataset_profiler import (
    SEMANTIC_ROLE_DEFINITIONS,
    _MISSING_TOKENS,
    _try_parse_numeric,
    parse_flexible_datetime,
)
from services.factor_registry import validate_unit_compatibility

NON_NEGATIVE_ROLES = {
    'electricity_consumption',
    'district_heat',
    'electricity_demand',
    'solar_generation',
    'wind_generation',
    'thermal_generation',
    'renewable_generation',
    'power_generation',
    'fuel_petrol',
    'fuel_diesel',
    'fuel_generic',
    'transport_distance',
    'waste_landfill',
    'waste_recycled',
    'waste_quantity',
    'emissions_co2e',
    'co2_per_capita',
    'emission_intensity_metric',
    'population',
    'gdp',
    'emission_factor',
    'activity_quantity',
}

# Roles that strictly disallow negative values physically (macro growth deltas/LULUCF net CO2 can be negative)
STRICTLY_NON_NEGATIVE_ROLES = {
    'electricity_consumption',
    'district_heat',
    'electricity_demand',
    'solar_generation',
    'wind_generation',
    'thermal_generation',
    'renewable_generation',
    'power_generation',
    'fuel_petrol',
    'fuel_diesel',
    'fuel_generic',
    'transport_distance',
    'waste_landfill',
    'waste_recycled',
    'waste_quantity',
    'population',
    'gdp',
    'co2_per_capita',
    'emission_factor',
    'activity_quantity',
}

# Semantic role -> canonical Carbon Ledger factor category key (where direct mapping applies)
ROLE_TO_CARBON_CATEGORY = {
    'electricity_consumption': 'electricity',
    'district_heat': 'district_heat',
    'fuel_petrol': 'petrol',
    'fuel_diesel': 'diesel',
    'waste_landfill': 'waste_landfill',
    'waste_quantity': 'waste_landfill',
}

ALL_MAPPING_ROLE_CHOICES = [
    {'role': 'unrecognized', 'label': 'Ignore / Unmapped Generic Column'}
] + [
    {'role': role, 'label': info[0]}
    for role, info in SEMANTIC_ROLE_DEFINITIONS.items()
] + [
    {'role': 'generic_numeric', 'label': 'Generic Numeric Metric'},
    {'role': 'generic_category', 'label': 'Generic Category / Dimension'},
]

ROLE_LABELS = {item['role']: item['label'] for item in ALL_MAPPING_ROLE_CHOICES}


def compute_schema_signature(headers) -> str:
    """Computes a deterministic hash signature of dataset column structure for template recall."""
    norm_sorted = sorted(str(h).strip().lower() for h in (headers or []) if str(h).strip())
    return hashlib.sha256('|'.join(norm_sorted).encode('utf-8')).hexdigest()[:32]


def build_column_mapping_plan(profile: dict, user_overrides: dict = None, saved_mapping: dict = None) -> dict:
    """Constructs the user-editable column mapping plan for a profiled CSV dataset.

    Args:
        profile (dict): Output from `profile_csv_dataset`.
        user_overrides (dict, optional): `{col_name: {'semantic_role': ..., 'unit': ...}}`
        saved_mapping (dict, optional): Stored schema mapping from DB for similar CSV structures.
    """
    user_overrides = user_overrides or {}
    saved_mapping = saved_mapping or {}
    schema_signature = compute_schema_signature(profile.get('headers', []))

    mappings = []
    unrecognized_fields = []
    ambiguous_warnings = []
    matched_remembered = False

    for entry in profile.get('semantic_mappings', []):
        col = entry['column']
        auto_role = entry['semantic_role']
        auto_unit = entry.get('detected_unit', '')

        saved_col = saved_mapping.get(col) if isinstance(saved_mapping.get(col), dict) else None
        override_col = user_overrides.get(col) if isinstance(user_overrides.get(col), dict) else None

        if override_col:
            selected_role = override_col.get('semantic_role', auto_role) or 'unrecognized'
            selected_unit = override_col.get('unit', auto_unit) or ''
            source_of_mapping = 'user_override'
            confidence_level = 'Confirmed'
            needs_confirm = False
        elif saved_col:
            selected_role = saved_col.get('semantic_role', auto_role) or 'unrecognized'
            selected_unit = saved_col.get('unit', auto_unit) or ''
            source_of_mapping = 'remembered_template'
            confidence_level = 'Confirmed'
            needs_confirm = False
            matched_remembered = True
        else:
            selected_role = auto_role
            selected_unit = auto_unit
            source_of_mapping = 'auto_detected'
            confidence_level = entry.get('confidence_level', 'Low')
            needs_confirm = bool(entry.get('needs_confirmation', False))

        if selected_role == 'unrecognized':
            unrecognized_fields.append(col)

        # Ambiguous unit warning when an energy/fuel/transport/waste role lacks explicit unit and has no sibling unit column
        has_unit_col = any(
            m['semantic_role'] == 'unit'
            for m in profile.get('semantic_mappings', [])
        )
        if selected_role in NON_NEGATIVE_ROLES and selected_role != 'emission_factor' and not selected_unit and not has_unit_col:
            ambiguous_warnings.append(
                f"Column '{col}' (mapped to '{ROLE_LABELS.get(selected_role, selected_role)}') has no detected measurement unit; confirm unit before carbon calculations."
            )

        mappings.append({
            'column': col,
            'inferred_type': entry['inferred_type'],
            'auto_role': auto_role,
            'selected_role': selected_role,
            'role_label': ROLE_LABELS.get(selected_role, selected_role),
            'detected_unit': auto_unit,
            'selected_unit': selected_unit,
            'confidence_score': entry.get('confidence_score', 0.0),
            'confidence_level': confidence_level,
            'needs_confirmation': needs_confirm,
            'mapping_source': source_of_mapping,
            'reasons': entry.get('reasons', []),
        })

    # Detect missing recommended fields appropriately for temporal/historical/activity datasets
    selected_roles_set = {m['selected_role'] for m in mappings}
    missing_recommended = []
    if not (selected_roles_set & {'timestamp', 'year'}):
        missing_recommended.append('Timestamp / Year (time-series trends will be unavailable unless mapped)')
    if 'activity_quantity' in selected_roles_set and 'category_activity' not in selected_roles_set:
        missing_recommended.append('Activity Category (needed to match generic quantity rows to emission factors)')

    return {
        'schema_signature': schema_signature,
        'matched_remembered_template': matched_remembered,
        'mappings': mappings,
        'role_choices': ALL_MAPPING_ROLE_CHOICES,
        'unrecognized_fields': unrecognized_fields,
        'missing_recommended_fields': missing_recommended,
        'ambiguous_warnings': ambiguous_warnings,
    }


def _parse_rows_from_profile(profile: dict) -> list:
    clean_text = profile.get('clean_csv_text', '')
    delim = profile.get('file_info', {}).get('delimiter', ',')
    headers = profile.get('headers', [])
    if not clean_text or not headers:
        return []

    reader = csv.reader(io.StringIO(clean_text), delimiter=delim)
    all_rows = [row for row in reader if any(str(c).strip() != '' for c in row)]
    data_rows = all_rows[1:] if len(all_rows) > 1 else []
    n_cols = len(headers)

    records = []
    for idx, row in enumerate(data_rows, start=1):
        padded = (row + [''] * n_cols)[:n_cols]
        rec = {'_raw_row_num': idx}
        for col, val in zip(headers, padded):
            rec[col] = val.strip() if isinstance(val, str) else val
        records.append(rec)
    return records


def validate_and_prepare_cleaned_dataset(profile: dict, mapping_plan: dict, apply_cleaning: bool = False) -> dict:
    """Validates every dataset row non-destructively against the confirmed column mapping.

    Separates original raw records from Valid, Requires Review, and Rejected sets,
    and returns proposed cleaning actions plus an optional cleaned analytical dataset.
    """
    raw_records = _parse_rows_from_profile(profile)
    headers = profile.get('headers', [])
    mappings = mapping_plan.get('mappings', [])
    col_stats_map = {c['original_name']: c.get('stats', {}) for c in profile.get('columns', [])}

    role_by_col = {m['column']: m for m in mappings}
    selected_roles_set = {m['selected_role'] for m in mappings}
    timestamp_cols = [m['column'] for m in mappings if m['selected_role'] in ('timestamp', 'year')]
    entity_cols = [m['column'] for m in mappings if m['selected_role'] == 'country_entity']
    optional_text_roles = {'iso_code', 'notes', 'data_source'}
    optional_macro_numeric_roles = {'population', 'gdp', 'co2_per_capita', 'emission_intensity_metric', 'generic_numeric'}
    core_emission_roles = {'emissions_co2e', 'co2_per_capita'}

    is_historical_macro = bool(
        (selected_roles_set & {'country_entity', 'iso_code', 'population', 'gdp'})
        and (selected_roles_set & {'emissions_co2e', 'co2_per_capita', 'emission_intensity_metric'})
        and not (selected_roles_set & {'category_activity', 'activity_quantity'})
    )

    unit_cols = [m['column'] for m in mappings if m['selected_role'] == 'unit']
    cat_cols = [m['column'] for m in mappings if m['selected_role'] == 'category_activity']
    numeric_mapped_cols = [
        m['column'] for m in mappings
        if m['selected_role'] in NON_NEGATIVE_ROLES or m['selected_role'] == 'generic_numeric' or m['inferred_type'] == 'numeric'
    ]
    core_macro_cols = [m['column'] for m in mappings if m['selected_role'] in core_emission_roles]

    valid_count = 0
    review_count = 0
    rejected_count = 0
    valid_preview = []
    review_preview = []
    rejected_preview = []
    cleaned_rows = []

    seen_signatures = set()
    duplicate_indices = set()

    # Exact duplicate scan (country_entity + year if historical macro else all headers)
    dedup_cols = (entity_cols + timestamp_cols) if (is_historical_macro and entity_cols and timestamp_cols) else headers
    for rec in raw_records:
        sig = tuple(str(rec.get(h, '')).strip() for h in dedup_cols)
        if sig in seen_signatures:
            duplicate_indices.add(rec['_raw_row_num'])
        else:
            seen_signatures.add(sig)

    counters = Counter()
    review_reason_counts = Counter()
    problems_summary = []

    for rec in raw_records:
        row_num = rec['_raw_row_num']
        row_errors = []
        row_warnings = []
        row_has_negative = False
        normalized_rec = {'_raw_row_num': row_num}

        # 1. Validate mapped timestamp / year identifier columns
        for dt_col in timestamp_cols:
            raw_dt = rec.get(dt_col, '')
            if str(raw_dt).strip().lower() in _MISSING_TOKENS:
                row_warnings.append(f"Missing date/year in '{dt_col}'")
                review_reason_counts["Missing date/year identifier"] += 1
                counters['missing_cells'] += 1
                normalized_rec[dt_col] = None
            else:
                parsed_dt = parse_flexible_datetime(raw_dt)
                if parsed_dt is None:
                    row_errors.append(f"Invalid date '{raw_dt}' in '{dt_col}'")
                    counters['invalid_dates'] += 1
                else:
                    if role_by_col.get(dt_col, {}).get('selected_role') == 'year':
                        normalized_rec[dt_col] = str(parsed_dt.year)
                    else:
                        normalized_rec[dt_col] = parsed_dt.isoformat(sep=' ')

        # 2. Validate numeric mapped columns & physical bounds independently
        valid_macro_numeric_in_row = 0
        valid_core_emission_in_row = 0
        for num_col in numeric_mapped_cols:
            raw_val = rec.get(num_col, '')
            m_info = role_by_col.get(num_col, {})
            role = m_info.get('selected_role', 'generic_numeric')

            if str(raw_val).strip().lower() in _MISSING_TOKENS:
                counters['missing_cells'] += 1
                normalized_rec[num_col] = None
                if not is_historical_macro:
                    row_warnings.append(f"Missing value in '{num_col}'")
                    review_reason_counts[f"Missing required value in '{num_col}'"] += 1
                continue

            parsed_num = _try_parse_numeric(raw_val)
            if parsed_num is None:
                row_errors.append(f"Non-numeric value '{raw_val}' in '{num_col}'")
                counters['invalid_numerics'] += 1
                continue

            valid_macro_numeric_in_row += 1
            if num_col in core_macro_cols:
                valid_core_emission_in_row += 1

            # Strictly non-negative physical quantities (allows LULUCF sinks/growth rates to be negative)
            if role in STRICTLY_NON_NEGATIVE_ROLES and parsed_num < 0:
                row_warnings.append(f"Negative value ({parsed_num}) in physical metric '{num_col}'")
                review_reason_counts[f"Negative physical metric in '{num_col}'"] += 1
                counters['negative_values'] += 1
                row_has_negative = True
            elif not is_historical_macro and role in NON_NEGATIVE_ROLES and parsed_num < 0:
                row_warnings.append(f"Negative value ({parsed_num}) in physical metric '{num_col}'")
                review_reason_counts[f"Negative value in '{num_col}'"] += 1
                counters['negative_values'] += 1
                row_has_negative = True

            # Column-level outlier tracking; skip per-row macro panel scale warnings across countries
            c_stats = col_stats_map.get(num_col, {})
            q1, q3 = c_stats.get('q1'), c_stats.get('q3')
            if q1 is not None and q3 is not None and (q3 - q1) > 0:
                iqr = q3 - q1
                if parsed_num < q1 - 1.5 * iqr or parsed_num > q3 + 1.5 * iqr:
                    counters['outliers'] += 1
                    if not is_historical_macro:
                        row_warnings.append(f"Statistical outlier ({parsed_num}) in '{num_col}'")
                        review_reason_counts["Statistical IQR outlier"] += 1

            normalized_rec[num_col] = parsed_num

        if is_historical_macro and numeric_mapped_cols and valid_macro_numeric_in_row == 0:
            row_warnings.append("No reported emissions or macro numeric indicators populated in this row")
            review_reason_counts["All emissions & indicator fields blank in row"] += 1
        elif is_historical_macro and core_macro_cols and valid_core_emission_in_row == 0 and valid_macro_numeric_in_row > 0:
            row_warnings.append("Only auxiliary demographic/GDP indicators populated (primary CO2 missing)")
            review_reason_counts["Missing primary CO2 value (only Population/GDP present)"] += 1

        # 3. Validate categorical / identifier columns + unit compatibility
        for col in headers:
            if col not in timestamp_cols and col not in numeric_mapped_cols:
                raw_text = str(rec.get(col, '')).strip()
                col_role = role_by_col.get(col, {}).get('selected_role', 'unrecognized')
                if raw_text.lower() in _MISSING_TOKENS:
                    counters['missing_cells'] += 1
                    normalized_rec[col] = ''
                    if not (is_historical_macro and (col_role in optional_text_roles or col_role == 'unrecognized')):
                        if not is_historical_macro or col_role == 'country_entity':
                            row_warnings.append(f"Missing identifier/text in '{col}'")
                            review_reason_counts[f"Missing identifier in '{col}'"] += 1
                else:
                    normalized_rec[col] = raw_text

        # Unit compatibility check for mapped direct categories or long-format activity rows
        row_unit = rec.get(unit_cols[0], '').strip() if unit_cols else ''
        row_cat = rec.get(cat_cols[0], '').strip().lower() if cat_cols else ''
        if row_cat and row_unit:
            compat_ok, compat_msg = validate_unit_compatibility(row_cat, row_unit)
            if not compat_ok:
                row_errors.append(compat_msg)
                counters['incompatible_units'] += 1
        elif not is_historical_macro:
            for col, m_info in role_by_col.items():
                carbon_cat = ROLE_TO_CARBON_CATEGORY.get(m_info['selected_role'])
                sel_unit = m_info.get('selected_unit', '').strip()
                if carbon_cat and sel_unit:
                    compat_ok, compat_msg = validate_unit_compatibility(carbon_cat, sel_unit)
                    if not compat_ok:
                        row_errors.append(f"{col}: {compat_msg}")
                        counters['incompatible_units'] += 1

        # 4. Duplicate row check
        is_duplicate = row_num in duplicate_indices
        if is_duplicate:
            row_warnings.append("Exact duplicate record")
            review_reason_counts["Duplicate entity/period or row"] += 1
            counters['duplicates'] += 1

        # 5. Classify row disposition cleanly without retaining duplicate raw dict copies for 50k rows
        if row_errors:
            rejected_count += 1
            if len(rejected_preview) < 25:
                rejected_preview.append({
                    'row_num': row_num,
                    'status': 'Rejected',
                    'reasons': row_errors,
                    'raw': {k: v for k, v in rec.items() if k != '_raw_row_num'},
                })
            if len(problems_summary) < 40:
                problems_summary.append(f"Row {row_num} rejected: {'; '.join(row_errors)}")
        elif row_warnings:
            review_count += 1
            if len(review_preview) < 25:
                review_preview.append({
                    'row_num': row_num,
                    'status': 'Requires Review',
                    'reasons': row_warnings,
                    'raw': {k: v for k, v in rec.items() if k != '_raw_row_num'},
                })
            if len(problems_summary) < 30:
                problems_summary.append(f"Row {row_num} needs review: {'; '.join(row_warnings)}")
            if not apply_cleaning or (not is_duplicate and not row_has_negative):
                cleaned_rows.append(normalized_rec)
        else:
            valid_count += 1
            if len(valid_preview) < 20:
                valid_preview.append({
                    'row_num': row_num,
                    'status': 'Valid',
                    'reasons': [],
                    'raw': {k: v for k, v in rec.items() if k != '_raw_row_num'},
                })
            cleaned_rows.append(normalized_rec)

    total_rows = max(1, len(raw_records))
    valid_pct = valid_count / total_rows
    non_rejected_pct = (len(raw_records) - rejected_count) / total_rows
    non_dup_pct = (len(raw_records) - counters['duplicates']) / total_rows
    completeness_pct = profile.get('shape', {}).get('completeness_pct', 100.0) / 100.0

    quality_score = round(
        (0.35 * completeness_pct + 0.30 * non_rejected_pct + 0.20 * valid_pct + 0.15 * non_dup_pct) * 100.0,
        1
    )

    proposed_actions = []
    if counters['duplicates'] > 0:
        proposed_actions.append(f"Deduplicate {counters['duplicates']} duplicate row(s), preserving first occurrence.")
    if rejected_count > 0:
        proposed_actions.append(f"Exclude {rejected_count} rejected row(s) with unparseable dates, wrong types, or incompatible units from calculations.")
    if counters['negative_values'] > 0:
        proposed_actions.append(f"Flag {counters['negative_values']} negative value(s) in physical quantities for auditor confirmation.")
    if counters['missing_cells'] > 0:
        if is_historical_macro:
            proposed_actions.append(
                f"Preserve {counters['missing_cells']} blank optional cells (e.g., historical GDP/ISO/sub-sectors) as explicit nulls while keeping valid country-year rows."
            )
        else:
            proposed_actions.append(f"Keep {counters['missing_cells']} blank cell(s) as explicit nulls (never fabricated as zero).")
    if review_reason_counts:
        top_reasons = ', '.join(f"{reason} ({cnt})" for reason, cnt in review_reason_counts.most_common(4))
        proposed_actions.append(f"Review breakdown: {top_reasons}.")
    if not proposed_actions:
        proposed_actions.append("All rows passed schema, type, and consistency validation cleanly.")

    return {
        'total_rows': len(raw_records),
        'valid_count': valid_count,
        'review_count': review_count,
        'rejected_count': rejected_count,
        'cleaned_count': len(cleaned_rows),
        'quality_score': quality_score,
        'quality_formula': '0.35*Completeness + 0.30*TypeValidity + 0.20*CleanRowRate + 0.15*Uniqueness',
        'issue_counts': dict(counters),
        'review_reason_summary': dict(review_reason_counts.most_common(10)),
        'ambiguous_warnings': mapping_plan.get('ambiguous_warnings', []),
        'problems_summary': problems_summary[:40],
        'proposed_cleaning_actions': proposed_actions,
        'valid_rows_preview': valid_preview[:15],
        'review_rows_preview': review_preview[:20],
        'rejected_rows_preview': rejected_preview[:20],
        'cleaned_rows': cleaned_rows,
        'original_rows_preview': profile.get('preview_rows', []),
    }
