"""Carbon Accounting Engine Integration for Universal Datasets.

Phase E capabilities:
- Safely connects validated & mapped CSV datasets to Carbon Ledger's core calculation
  engine (`calculate_emission` + `factor_registry`), reusing official emission factors,
  unit conversions, Scope 1/2/3 classification, and full factor provenance.
- Distinguishes directly reported CO2/CO2e columns from newly calculated emissions and
  strictly prevents double-counting or recalculation of already-reported emissions.
- Refuses to invent emission factors when essential units, fuel subtypes, or time/region
  grid carbon intensities are unavailable.
- Tracks exact lineage: original uploaded column -> normalized column -> factor source/year/version.
"""

from collections import defaultdict

from services.dataset_profiler import parse_flexible_datetime
from services.emission_calculator import calculate_emission, load_emission_factors
from services.factor_registry import kg_to_tonnes

WIDE_ROLE_TO_CATEGORY = {
    'electricity_consumption': 'electricity',
    'district_heat': 'district_heat',
    'fuel_petrol': 'petrol',
    'fuel_diesel': 'diesel',
    'waste_landfill': 'waste_landfill',
    'waste_quantity': 'waste_landfill',
}


def _resolve_transport_category_from_mode(mode_str: str, unit_str: str) -> str:
    m = str(mode_str or '').strip().lower()
    u = str(unit_str or '').strip().lower()
    if any(tok in m for tok in ('bus', 'coach', 'shuttle', 'transit')):
        return 'transport_bus'
    if any(tok in m for tok in ('train', 'rail', 'metro', 'subway')):
        return 'transport_train'
    if any(tok in m for tok in ('motor', 'bike', 'scooter', 'two-wheeler')):
        return 'transport_motorcycle'
    if 'diesel' in m and ('car' in m or 'sedan' in m or 'suv' in m):
        return 'transport_car_diesel'
    if 'car' in m or 'petrol' in m or 'gasoline' in m or 'auto' in m:
        return 'transport_car_petrol'
    if u in ('passenger-km', 'pkm', 'passenger-miles', 'pmiles'):
        return 'transport_bus'
    return ''


def _normalize_date_for_record(dt_val) -> str:
    if not dt_val:
        return ''
    parsed = parse_flexible_datetime(dt_val)
    if parsed is None:
        return str(dt_val)[:10]
    # Keep YYYY-MM if input was month-level else YYYY-MM-DD
    raw_str = str(dt_val).strip()
    if len(raw_str) == 7 and raw_str[4] == '-':
        return parsed.strftime('%Y-%m')
    return parsed.strftime('%Y-%m-%d')


def integrate_carbon_accounting(profile: dict, mapping_plan: dict, validation_result: dict, analysis_result: dict) -> dict:
    """Computes traceable carbon emissions where compatible activity data & factors exist.

    Never fabricates factors, never computes CO2e from raw MW grid demand alone, and
    never recalculates already-reported CO2/CO2e columns.
    """
    mappings = mapping_plan.get('mappings', [])
    cleaned_rows = validation_result.get('cleaned_rows', [])
    ds_type = analysis_result.get('classification', {}).get('dataset_type', 'unknown_mixed')
    registry = load_emission_factors()

    dt_col = next((m['column'] for m in mappings if m['selected_role'] == 'timestamp'), None)
    unit_col = next((m['column'] for m in mappings if m['selected_role'] == 'unit'), None)
    cat_col = next((m['column'] for m in mappings if m['selected_role'] == 'category_activity'), None)
    qty_col = next((m['column'] for m in mappings if m['selected_role'] == 'activity_quantity'), None)
    src_col = next((m['column'] for m in mappings if m['selected_role'] == 'data_source'), None)
    notes_col = next((m['column'] for m in mappings if m['selected_role'] == 'notes'), None)
    mode_col = next((m['column'] for m in mappings if m['selected_role'] == 'transport_mode'), None)

    reported_cols = [m for m in mappings if m['selected_role'] == 'emissions_co2e']
    per_capita_cols = [m['column'] for m in mappings if m['selected_role'] == 'co2_per_capita']
    intensity_cols = [m['column'] for m in mappings if m['selected_role'] == 'emission_intensity_metric']
    skipped_notes = []

    # 1. Inspect directly reported CO2 / CO2e columns (avoid recalculation)
    reported_summary = None
    if reported_cols:
        # Prefer primary aggregate column ('co2' / 'annual_co2_emissions') when multiple CO2 columns exist
        rep_meta = next(
            (m for m in reported_cols if m['column'].strip().lower() in ('co2', 'annual_co2_emissions', 'co2_emissions', 'co2e', 'total_ghg')),
            reported_cols[0]
        )
        rep_col = rep_meta['column']
        rep_unit = str(rep_meta.get('selected_unit', '') or 'reported source unit')
        is_tonne = 'tonne' in rep_unit.lower() or rep_unit.strip().lower() == 't'
        rep_vals = []
        for row in cleaned_rows:
            v = row.get(rep_col)
            if isinstance(v, (int, float)) and v >= 0:
                rep_vals.append(float(v) * (1000.0 if is_tonne else 1.0))

        if rep_vals:
            total_rep_kg = round(sum(rep_vals), 4)
            reported_summary = {
                'original_column': rep_col,
                'original_unit': rep_unit,
                'total_kg_co2e': total_rep_kg,
                'total_tonnes': kg_to_tonnes(total_rep_kg),
                'row_count': len(rep_vals),
                'per_capita_columns': per_capita_cols,
                'intensity_columns': intensity_cols,
                'attribution': 'Directly Reported in Uploaded CSV (Not Recalculated)',
                'note': (
                    f"Detected pre-reported emissions column '{rep_col}' ({rep_unit}). "
                    "Carbon Ledger preserves reported values without recalculation to prevent double-counting."
                ),
            }

    if ds_type == 'historical_carbon_emissions':
        skipped_notes.append(
            "Historical Carbon Emissions dataset already reports emissions/per-capita/intensity metrics; emission-factor multiplication is disabled."
        )
        return {
            'carbon_status': 'reported_only' if reported_summary else 'not_applicable',
            'has_calculated_emissions': False,
            'has_reported_emissions': reported_summary is not None,
            'reported_emissions': reported_summary,
            'calculated_summary': None,
            'calculated_rows_preview': [],
            'all_calculated_records': [],
            'skipped_or_uncalculated_notes': skipped_notes,
        }

    # 2. Grid MW demand guard: do not multiply MW directly by kWh factor or invent carbon intensity
    if ds_type == 'electricity_grid':
        grid_info = analysis_result.get('grid_analysis', {})
        if not grid_info.get('can_estimate_emissions'):
            skipped_notes.append(
                grid_info.get('grid_emission_disclaimer')
                or "Electricity grid MW demand observations cannot be converted directly into emissions without time-specific grid intensity factors."
            )
            status = 'reported_only' if reported_summary else 'not_applicable'
            return {
                'carbon_status': status,
                'has_calculated_emissions': False,
                'has_reported_emissions': reported_summary is not None,
                'reported_emissions': reported_summary,
                'calculated_summary': None,
                'calculated_rows_preview': [],
                'all_calculated_records': [],
                'skipped_or_uncalculated_notes': skipped_notes,
            }

    # Check if fuel_generic or waste_recycled columns lack explicit sub-type factor
    for m in mappings:
        if m['selected_role'] == 'fuel_generic':
            skipped_notes.append(
                f"Column '{m['column']}' mapped as generic Fuel Consumption was not calculated; remap to Petrol or Diesel to apply IPCC fuel factors."
            )
        elif m['selected_role'] == 'waste_recycled':
            skipped_notes.append(
                f"Column '{m['column']}' mapped as Recycled/Composted Waste has no active factor in the current landfill/EfW registry; excluded rather than guessing."
            )

    # 3. Skip activity calculation if dataset is purely pre-reported CO2e emissions (no double counting)
    calculated_records = []
    provenance_map = {}

    if not reported_summary:
        # Case 3A: Long-format activity table (category + activity)
        if cat_col and qty_col:
            for row in cleaned_rows:
                raw_cat = str(row.get(cat_col, '')).strip().lower()
                raw_qty = row.get(qty_col)
                if raw_cat not in registry:
                    if raw_cat:
                        skipped_notes.append(f"Row {row.get('_raw_row_num')}: category '{raw_cat}' has no matching registry factor.")
                    continue
                if not isinstance(raw_qty, (int, float)) or raw_qty <= 0:
                    continue

                row_unit = str(row.get(unit_col, '')).strip() if unit_col else registry[raw_cat].get('unit', '')
                row_src = str(row.get(src_col, '')).strip() if src_col else 'Manual Entry'
                row_notes = str(row.get(notes_col, '')).strip() if notes_col else f"Imported column '{qty_col}'"
                row_date = _normalize_date_for_record(row.get(dt_col) if dt_col else '2025-01')

                try:
                    calc = calculate_emission(
                        raw_cat,
                        float(raw_qty),
                        unit=row_unit or None,
                        data_source=row_src or 'Manual Entry',
                    )
                except ValueError as exc:
                    skipped_notes.append(f"Row {row.get('_raw_row_num')}: {exc}")
                    continue

                unit_converted = (
                    row_unit.strip().lower() != calc['calc_unit'].strip().lower()
                    or round(calc['normalized_activity'], 4) != round(float(raw_qty), 4)
                )
                norm_col = f"{raw_cat} [{calc['calc_unit']}]"
                rec_entry = {
                    'raw_row_num': row.get('_raw_row_num'),
                    'date': row_date or '2025-01',
                    'original_column': qty_col,
                    'normalized_column': norm_col,
                    'category': raw_cat,
                    'category_name': calc['category_name'],
                    'original_activity': round(float(raw_qty), 4),
                    'original_unit': row_unit or calc['calc_unit'],
                    'normalized_activity': calc['normalized_activity'],
                    'calc_unit': calc['calc_unit'],
                    'unit_converted': unit_converted,
                    'emission_factor': calc['emission_factor'],
                    'factor_unit': calc['factor_unit'],
                    'co2e_kg': calc['co2e'],
                    'co2e_tonnes': calc['co2e_tonnes'],
                    'scope': calc['scope'],
                    'data_quality': calc['data_quality'],
                    'data_source': row_src or 'Manual Entry',
                    'factor_source': calc['source'],
                    'factor_year': calc['year'],
                    'factor_version': calc['version'],
                    'region': calc['region'],
                    'methodology_formula': calc['methodology_formula'],
                    'notes': row_notes,
                }
                calculated_records.append(rec_entry)
                prov_key = (qty_col, raw_cat, calc['calc_unit'])
                if prov_key not in provenance_map:
                    provenance_map[prov_key] = {
                        'original_column': qty_col,
                        'normalized_column': norm_col,
                        'category': raw_cat,
                        'scope': calc['scope'],
                        'factor': calc['emission_factor'],
                        'factor_unit': calc['factor_unit'],
                        'source': calc['source'],
                        'year': calc['year'],
                        'version': calc['version'],
                        'conversions_applied': unit_converted,
                    }
                elif unit_converted:
                    provenance_map[prov_key]['conversions_applied'] = True

        # Case 3B: Wide-column activity datasets (Electricity (MWh), Petrol, Diesel, Waste, Transport)
        else:
            wide_activity_cols = [
                m for m in mappings
                if m['selected_role'] in WIDE_ROLE_TO_CATEGORY or m['selected_role'] == 'transport_distance'
            ]
            for m in wide_activity_cols:
                col_name = m['column']
                role = m['selected_role']
                col_unit = str(m.get('selected_unit', '')).strip()

                if role != 'transport_distance' and not col_unit and not unit_col:
                    skipped_notes.append(
                        f"Column '{col_name}' lacked a verified measurement unit; skipped calculation instead of assuming unit."
                    )
                    continue

                for row in cleaned_rows:
                    val = row.get(col_name)
                    if not isinstance(val, (int, float)) or val <= 0:
                        continue

                    row_unit = str(row.get(unit_col, '')).strip() if unit_col else col_unit
                    if role == 'transport_distance':
                        mode_val = row.get(mode_col, '') if mode_col else ''
                        cat_key = _resolve_transport_category_from_mode(mode_val, row_unit)
                        if not cat_key:
                            skipped_notes.append(
                                f"Column '{col_name}' row {row.get('_raw_row_num')}: transport mode unknown; cannot select emission factor without ambiguity."
                            )
                            continue
                        if not row_unit:
                            row_unit = registry[cat_key]['unit']
                    else:
                        cat_key = WIDE_ROLE_TO_CATEGORY[role]

                    row_src = str(row.get(src_col, '')).strip() if src_col else f"Dataset ({profile.get('file_info', {}).get('filename', 'CSV')})"
                    row_date = _normalize_date_for_record(row.get(dt_col) if dt_col else '2025-01')

                    try:
                        calc = calculate_emission(cat_key, float(val), unit=row_unit, data_source=row_src)
                    except ValueError as exc:
                        skipped_notes.append(f"Column '{col_name}' row {row.get('_raw_row_num')}: {exc}")
                        continue

                    unit_converted = (
                        row_unit.strip().lower() != calc['calc_unit'].strip().lower()
                        or round(calc['normalized_activity'], 4) != round(float(val), 4)
                    )
                    norm_col = f"{cat_key} [{calc['calc_unit']}]"
                    rec_entry = {
                        'raw_row_num': row.get('_raw_row_num'),
                        'date': row_date or '2025-01',
                        'original_column': col_name,
                        'normalized_column': norm_col,
                        'category': cat_key,
                        'category_name': calc['category_name'],
                        'original_activity': round(float(val), 4),
                        'original_unit': row_unit,
                        'normalized_activity': calc['normalized_activity'],
                        'calc_unit': calc['calc_unit'],
                        'unit_converted': unit_converted,
                        'emission_factor': calc['emission_factor'],
                        'factor_unit': calc['factor_unit'],
                        'co2e_kg': calc['co2e'],
                        'co2e_tonnes': calc['co2e_tonnes'],
                        'scope': calc['scope'],
                        'data_quality': calc['data_quality'],
                        'data_source': row_src,
                        'factor_source': calc['source'],
                        'factor_year': calc['year'],
                        'factor_version': calc['version'],
                        'region': calc['region'],
                        'methodology_formula': calc['methodology_formula'],
                        'notes': f"Derived from column '{col_name}'",
                    }
                    calculated_records.append(rec_entry)
                    prov_key = (col_name, cat_key, calc['calc_unit'])
                    if prov_key not in provenance_map:
                        provenance_map[prov_key] = {
                            'original_column': col_name,
                            'normalized_column': norm_col,
                            'category': cat_key,
                            'scope': calc['scope'],
                            'factor': calc['emission_factor'],
                            'factor_unit': calc['factor_unit'],
                            'source': calc['source'],
                            'year': calc['year'],
                            'version': calc['version'],
                            'conversions_applied': unit_converted,
                        }
                    elif unit_converted:
                        provenance_map[prov_key]['conversions_applied'] = True

    # Deduplicate skipped notes preserving order
    unique_skipped = list(dict.fromkeys(skipped_notes))[:20]

    calculated_summary = None
    if calculated_records:
        total_calc_kg = round(sum(r['co2e_kg'] for r in calculated_records), 4)
        scope_totals = defaultdict(float)
        by_category = defaultdict(lambda: {'count': 0, 'co2e_kg': 0.0, 'scope': ''})
        for r in calculated_records:
            scope_totals[r['scope']] += r['co2e_kg']
            by_category[r['category']]['count'] += 1
            by_category[r['category']]['co2e_kg'] += r['co2e_kg']
            by_category[r['category']]['scope'] = r['scope']

        formatted_cats = {
            k: {
                'count': v['count'],
                'co2e_kg': round(v['co2e_kg'], 2),
                'scope': v['scope'],
                'share_pct': round((v['co2e_kg'] / total_calc_kg) * 100.0, 1) if total_calc_kg > 0 else 0.0,
            }
            for k, v in by_category.items()
        }
        calculated_summary = {
            'total_kg_co2e': total_calc_kg,
            'total_tonnes': kg_to_tonnes(total_calc_kg),
            'record_count': len(calculated_records),
            'scope_1_kg': round(scope_totals.get('Scope 1', 0.0), 2),
            'scope_2_kg': round(scope_totals.get('Scope 2', 0.0), 2),
            'scope_3_kg': round(scope_totals.get('Scope 3', 0.0), 2),
            'by_category': formatted_cats,
            'factor_provenance': list(provenance_map.values()),
            'attribution': 'Calculated by Carbon Ledger Engine (CO2e = Activity × Factor)',
        }

    if calculated_summary and reported_summary:
        carbon_status = 'mixed_reported_and_calculated'
    elif calculated_summary:
        carbon_status = 'calculated'
    elif reported_summary:
        carbon_status = 'reported_only'
    else:
        carbon_status = 'not_applicable'

    return {
        'carbon_status': carbon_status,
        'has_calculated_emissions': calculated_summary is not None,
        'has_reported_emissions': reported_summary is not None,
        'reported_emissions': reported_summary,
        'calculated_summary': calculated_summary,
        'calculated_rows_preview': calculated_records[:25],
        'all_calculated_records': calculated_records,
        'skipped_or_uncalculated_notes': unique_skipped,
    }
