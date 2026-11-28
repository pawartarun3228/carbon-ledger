"""Universal Dataset Classification & Statistical/Time-Series/Grid Analysis Engine.

Phase D capabilities:
1. Classify cleaned datasets into 8 explicit scientific categories:
   - activity_based_emissions, energy_consumption, electricity_grid,
     carbon_emissions, transportation, waste, general_time_series, unknown_mixed.
2. Perform structure-appropriate analysis strictly on cleaned analytical rows:
   - Numeric summaries (mean, median, min, max, std, sum).
   - Time-series rollups (monthly trends, daily trends, yearly comparisons, period changes).
   - Category & geographic/location summaries when mapped.
   - Meaningful Pearson correlation pairs (requires >= 4 finite pairs & non-zero variance).
3. Specialized Electricity Grid (MW) Power Integration:
   - Integrates regular and irregularly spaced MW readings over interval duration (hours)
     via trapezoidal integration (`MWh = sum(((P_i + P_{i+1}) / 2) * dt_hours)`).
   - Explicitly refuses to multiply MW directly by kgCO2e/kWh or invent grid carbon intensity.
4. Auto-select meaningful Chart.js specifications (time-series line, category bar, proportion
   doughnut, histogram distribution bins, and scatter plot X/Y defaults).
"""

import math
from collections import defaultdict

import numpy as np

from services.dataset_profiler import parse_flexible_datetime
from services.dataset_validator import NON_NEGATIVE_ROLES

DATASET_TYPES = {
    'activity_based_emissions': 'Activity-Based Emission Dataset',
    'energy_consumption': 'Energy Consumption Dataset',
    'electricity_grid': 'Electricity Grid & Power Demand Dataset',
    'historical_carbon_emissions': 'Historical Carbon Emissions Dataset',
    'carbon_emissions': 'Carbon Emissions Dataset',
    'transportation': 'Transportation & Mobility Dataset',
    'waste': 'Waste & Circularity Dataset',
    'general_time_series': 'General Time-Series Dataset',
    'unknown_mixed': 'Unknown / Mixed Dataset',
}

_MACRO_AGGREGATE_ENTITIES = {
    'world', 'africa', 'asia', 'europe', 'north america', 'south america',
    'oceania', 'antarctica', 'international transport', 'international aviation',
    'international shipping', 'non-oecd (gcp)', 'oecd (gcp)', 'european union (27)',
    'european union (28)', 'high-income countries', 'low-income countries',
    'lower-middle-income countries', 'upper-middle-income countries',
}


def classify_dataset_type(profile: dict, mapping_plan: dict, intended_type: str = 'auto') -> dict:
    """Classifies a profiled & mapped dataset using multi-signal structural & semantic evidence."""
    mappings = mapping_plan.get('mappings', [])
    roles = [m['selected_role'] for m in mappings if m['selected_role'] != 'unrecognized']
    role_set = set(roles)
    units_lower = {str(m.get('selected_unit', '')).strip().lower() for m in mappings if m.get('selected_unit')}

    reasons = []
    warnings = []

    has_grid_roles = bool(role_set & {
        'electricity_demand', 'solar_generation', 'wind_generation',
        'thermal_generation', 'renewable_generation', 'power_generation'
    })
    has_power_mw = any(u in ('mw', 'kw') for u in units_lower)

    has_macro_identifiers = bool(role_set & {'country_entity', 'iso_code'}) or (
        'location' in role_set and 'year' in role_set
    )
    has_macro_emissions = bool(role_set & {'emissions_co2e', 'co2_per_capita', 'emission_intensity_metric'})
    has_macro_econ = bool(role_set & {'population', 'gdp'})
    has_temporal_year = bool(role_set & {'year', 'timestamp'})

    confidence_score = 0.72

    if has_grid_roles or (has_power_mw and has_temporal_year):
        detected_key = 'electricity_grid'
        confidence_score = 0.94
        reasons.append("Detected power/demand/generation columns (MW/kW scale).")
    elif has_macro_emissions and has_temporal_year and (has_macro_identifiers or has_macro_econ) and not (
        'category_activity' in role_set and 'activity_quantity' in role_set
    ):
        detected_key = 'historical_carbon_emissions'
        signals = []
        if role_set & {'country_entity', 'iso_code'}:
            signals.append('Country/Entity & ISO identifiers')
        if 'year' in role_set:
            signals.append('Year timeline')
        if 'emissions_co2e' in role_set:
            signals.append('reported CO2 emissions')
        if 'co2_per_capita' in role_set:
            signals.append('per-capita CO2')
        if has_macro_econ:
            signals.append('Population/GDP macro indicators')
        confidence_score = min(0.99, 0.78 + 0.05 * len(signals))
        reasons.append(f"Matched macro emissions structure ({', '.join(signals)}); preserved as reported emissions without activity recalculation.")
    elif 'emissions_co2e' in role_set and not (role_set & {'electricity_consumption', 'fuel_petrol', 'fuel_diesel', 'fuel_generic', 'waste_landfill', 'waste_quantity'}):
        detected_key = 'carbon_emissions'
        confidence_score = 0.88
        reasons.append("Primary quantitative measurements represent CO2/CO2e emissions.")
    elif 'category_activity' in role_set and 'activity_quantity' in role_set:
        detected_key = 'activity_based_emissions'
        confidence_score = 0.92
        reasons.append("Detected multi-category activity ledger columns (category + quantity).")
    elif len(role_set & {'electricity_consumption', 'district_heat', 'fuel_petrol', 'fuel_diesel', 'fuel_generic', 'transport_distance', 'waste_landfill', 'waste_quantity'}) >= 2:
        if role_set & {'fuel_petrol', 'fuel_diesel', 'fuel_generic', 'transport_distance', 'waste_landfill', 'waste_quantity'}:
            detected_key = 'activity_based_emissions'
            confidence_score = 0.86
            reasons.append("Detected multiple distinct carbon-emitting activity streams.")
        else:
            detected_key = 'energy_consumption'
            confidence_score = 0.86
            reasons.append("Detected electricity and thermal energy consumption measurements.")
    elif role_set & {'electricity_consumption', 'district_heat'}:
        detected_key = 'energy_consumption'
        confidence_score = 0.88
        reasons.append("Detected electricity or district heat consumption readings.")
    elif role_set & {'transport_distance', 'transport_mode'}:
        detected_key = 'transportation'
        confidence_score = 0.87
        reasons.append("Detected transportation distance or modal transit columns.")
    elif role_set & {'waste_landfill', 'waste_recycled', 'waste_quantity'}:
        detected_key = 'waste'
        confidence_score = 0.87
        reasons.append("Detected waste generation, recycling, or landfill stream columns.")
    elif 'fuel_petrol' in role_set or 'fuel_diesel' in role_set or 'fuel_generic' in role_set:
        detected_key = 'activity_based_emissions'
        confidence_score = 0.84
        reasons.append("Detected direct fuel combustion volumes.")
    elif 'emissions_co2e' in role_set:
        detected_key = 'carbon_emissions'
        confidence_score = 0.82
        reasons.append("Detected reported emissions series.")
    elif has_temporal_year and any(m['inferred_type'] == 'numeric' for m in mappings):
        detected_key = 'general_time_series'
        confidence_score = 0.78
        reasons.append("Detected timestamped numerical series without domain-specific carbon tags.")
    else:
        detected_key = 'unknown_mixed'
        confidence_score = 0.55
        reasons.append("No specific energy/carbon/mobility/time-series signature matched; routed to generic dataset explorer.")

    final_key = detected_key
    if intended_type and intended_type != 'auto' and intended_type in DATASET_TYPES:
        if intended_type != detected_key:
            if has_power_mw and intended_type in ('activity_based_emissions', 'energy_consumption'):
                warnings.append(
                    "Selected analysis type differs from detected MW grid power structure; "
                    "keeping Electricity Grid classification to prevent invalid MW×kWh calculations."
                )
            else:
                final_key = intended_type
                reasons.append(f"Applied user-selected analysis mode '{DATASET_TYPES[intended_type]}'.")

    conf_level = 'High' if confidence_score >= 0.85 else ('Medium' if confidence_score >= 0.65 else 'Low')
    return {
        'dataset_type': final_key,
        'dataset_type_label': DATASET_TYPES[final_key],
        'auto_detected_type': detected_key,
        'confidence_score': round(confidence_score, 2),
        'confidence_level': conf_level,
        'reasons': reasons,
        'classification_warnings': warnings,
    }


def _extract_numeric_series(cleaned_rows: list, col: str) -> list:
    vals = []
    for row in cleaned_rows:
        v = row.get(col)
        if isinstance(v, (int, float)) and not (math.isnan(v) or math.isinf(v)):
            vals.append(float(v))
    return vals


def _compute_numeric_stats(cleaned_rows: list, numeric_cols: list) -> dict:
    summaries = {}
    for col in numeric_cols:
        vals = _extract_numeric_series(cleaned_rows, col)
        if not vals:
            continue
        arr = np.array(vals, dtype=float)
        summaries[col] = {
            'count': int(len(arr)),
            'sum': round(float(np.sum(arr)), 4),
            'mean': round(float(np.mean(arr)), 4),
            'median': round(float(np.median(arr)), 4),
            'min': round(float(np.min(arr)), 4),
            'max': round(float(np.max(arr)), 4),
            'std': round(float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0, 4),
        }
    return summaries


def _compute_histogram(vals: list, bins: int = 10) -> dict:
    if len(vals) < 3:
        return {}
    arr = np.array(vals, dtype=float)
    if float(np.ptp(arr)) == 0.0:
        return {}
    counts, edges = np.histogram(arr, bins=min(bins, max(4, len(set(vals)))))
    labels = [f"{edges[i]:,.1f}–{edges[i + 1]:,.1f}" for i in range(len(counts))]
    return {'labels': labels, 'counts': [int(c) for c in counts]}


def _compute_correlations(cleaned_rows: list, numeric_cols: list, excluded_cols: set) -> dict:
    eligible = [c for c in numeric_cols if c not in excluded_cols]
    if len(eligible) < 2:
        return {'pairs': [], 'strong_pairs': []}

    pairs = []
    for i in range(len(eligible)):
        for j in range(i + 1, len(eligible)):
            c1, c2 = eligible[i], eligible[j]
            xy = [
                (float(r[c1]), float(r[c2]))
                for r in cleaned_rows
                if isinstance(r.get(c1), (int, float)) and isinstance(r.get(c2), (int, float))
            ]
            if len(xy) < 4:
                continue
            arr = np.array(xy, dtype=float)
            x, y = arr[:, 0], arr[:, 1]
            if float(np.std(x)) == 0.0 or float(np.std(y)) == 0.0:
                continue
            r_val = float(np.corrcoef(x, y)[0, 1])
            if math.isnan(r_val) or math.isinf(r_val):
                continue
            pairs.append({
                'col_x': c1,
                'col_y': c2,
                'pearson_r': round(r_val, 3),
                'n': len(xy),
            })

    pairs.sort(key=lambda p: abs(p['pearson_r']), reverse=True)
    strong = [p for p in pairs if abs(p['pearson_r']) >= 0.65]
    return {'pairs': pairs[:12], 'strong_pairs': strong[:6]}


def _compute_time_series(cleaned_rows: list, dt_col: str, numeric_cols: list) -> dict:
    dated_rows = []
    for row in cleaned_rows:
        dt = parse_flexible_datetime(row.get(dt_col))
        if dt is not None:
            dated_rows.append((dt, row))
    if not dated_rows:
        return {}

    dated_rows.sort(key=lambda pair: pair[0])

    def _bucket_agg(key_fn):
        buckets = defaultdict(lambda: defaultdict(list))
        for dt, row in dated_rows:
            k = key_fn(dt)
            for col in numeric_cols:
                v = row.get(col)
                if isinstance(v, (int, float)):
                    buckets[k][col].append(float(v))
        series = []
        for k in sorted(buckets.keys()):
            entry = {'period': k}
            for col in numeric_cols:
                vals = buckets[k].get(col, [])
                entry[col] = round(sum(vals), 4) if vals else None
                entry[f"{col}__avg"] = round(float(np.mean(vals)), 4) if vals else None
            series.append(entry)
        return series

    monthly = _bucket_agg(lambda dt: dt.strftime('%Y-%m'))
    daily = _bucket_agg(lambda dt: dt.strftime('%Y-%m-%d')) if len({dt.date() for dt, _ in dated_rows}) > 1 else []
    yearly = _bucket_agg(lambda dt: dt.strftime('%Y'))

    # Period-over-period % changes for first primary numeric column across monthly points
    changes = []
    primary_col = numeric_cols[0] if numeric_cols else None
    if primary_col and len(monthly) >= 2:
        for i in range(1, len(monthly)):
            prev_v = monthly[i - 1].get(primary_col)
            curr_v = monthly[i].get(primary_col)
            if prev_v and curr_v is not None and prev_v > 0:
                pct = round(((curr_v - prev_v) / prev_v) * 100.0, 2)
                changes.append({'period': monthly[i]['period'], 'change_pct': pct})

    return {
        'timestamp_column': dt_col,
        'primary_metric': primary_col,
        'monthly': monthly,
        'daily': daily[-90:] if len(daily) > 90 else daily,
        'yearly': yearly,
        'period_changes': changes,
    }


def _compute_group_summaries(cleaned_rows: list, group_col: str, numeric_cols: list) -> list:
    if not group_col or not numeric_cols:
        return []
    primary_col = numeric_cols[0]
    grouped = defaultdict(list)
    for row in cleaned_rows:
        g_val = str(row.get(group_col, '')).strip() or '(Blank)'
        v = row.get(primary_col)
        if isinstance(v, (int, float)):
            grouped[g_val].append(float(v))
    if not grouped:
        return []
    grand_total = sum(sum(vals) for vals in grouped.values())
    results = []
    for k, vals in grouped.items():
        s = sum(vals)
        results.append({
            'group': k,
            'count': len(vals),
            'sum': round(s, 4),
            'mean': round(float(np.mean(vals)), 4),
            'share_pct': round((s / grand_total) * 100.0, 1) if grand_total > 0 else 0.0,
        })
    results.sort(key=lambda item: item['sum'], reverse=True)
    return results[:15]


def _analyze_electricity_grid(cleaned_rows: list, mappings: list) -> dict:
    """Specialized scientific analysis for electricity grid MW power & generation time-series.

    Uses timestamp-based trapezoidal energy integration (`Energy MWh = avg MW * dt_hours`).
    Never multiplies MW directly by kg CO2e/kWh or invents missing carbon intensity factors.
    """
    dt_col = next((m['column'] for m in mappings if m['selected_role'] == 'timestamp'), None)
    demand_cols = [m['column'] for m in mappings if m['selected_role'] == 'electricity_demand']
    gen_roles = {'solar_generation', 'wind_generation', 'thermal_generation', 'renewable_generation', 'power_generation'}
    gen_cols = [m for m in mappings if m['selected_role'] in gen_roles]
    ef_col = next((m['column'] for m in mappings if m['selected_role'] == 'emission_factor'), None)

    power_cols = demand_cols + [g['column'] for g in gen_cols if g['column'] not in demand_cols]
    if not power_cols:
        return {}

    dated_rows = []
    for row in cleaned_rows:
        dt = parse_flexible_datetime(row.get(dt_col)) if dt_col else None
        if dt is not None:
            dated_rows.append((dt, row))
    dated_rows.sort(key=lambda p: p[0])

    # Compute interval-based energy (MWh) via trapezoidal timestamp integration
    energy_mwh_by_col = {col: 0.0 for col in power_cols}
    unusual_demand_periods = []
    total_span_hours = 0.0
    interval_hours_list = []

    power_meta = {m['column']: m for m in mappings if m['column'] in power_cols}
    if len(dated_rows) >= 2:
        for i in range(len(dated_rows) - 1):
            dt1, r1 = dated_rows[i]
            dt2, r2 = dated_rows[i + 1]
            dt_h = max(0.0, (dt2 - dt1).total_seconds() / 3600.0)
            if dt_h <= 0:
                continue
            total_span_hours += dt_h
            interval_hours_list.append(dt_h)
            for col in power_cols:
                v1, v2 = r1.get(col), r2.get(col)
                if isinstance(v1, (int, float)) and isinstance(v2, (int, float)):
                    col_unit = str(power_meta.get(col, {}).get('selected_unit', '')).strip().lower()
                    scale_to_mw = 0.001 if col_unit == 'kw' else 1.0
                    energy_mwh_by_col[col] += (((float(v1) + float(v2)) / 2.0) * scale_to_mw) * dt_h

    demand_summary = {}
    primary_demand = demand_cols[0] if demand_cols else power_cols[0]
    demand_points = [
        (dt, float(row[primary_demand]))
        for dt, row in dated_rows
        if isinstance(row.get(primary_demand), (int, float))
    ]
    if not demand_points:
        demand_points = [
            (None, float(row[primary_demand]))
            for row in cleaned_rows
            if isinstance(row.get(primary_demand), (int, float))
        ]

    if demand_points:
        vals_arr = np.array([p[1] for p in demand_points], dtype=float)
        avg_mw = float(np.mean(vals_arr))
        std_mw = float(np.std(vals_arr, ddof=1)) if len(vals_arr) > 1 else 0.0
        peak_idx = int(np.argmax(vals_arr))
        peak_dt, peak_mw = demand_points[peak_idx]
        min_idx = int(np.argmin(vals_arr))
        min_dt, min_mw = demand_points[min_idx]

        # Unusual demand fluctuations (> mean + 2*std or < mean - 2*std)
        if std_mw > 0:
            for dt_val, mw_val in demand_points:
                z = (mw_val - avg_mw) / std_mw
                if abs(z) >= 2.0:
                    unusual_demand_periods.append({
                        'timestamp': dt_val.isoformat(sep=' ') if dt_val else 'N/A',
                        'mw': round(mw_val, 2),
                        'z_score': round(z, 2),
                        'type': 'High Demand Spike' if z > 0 else 'Low Demand Drop',
                    })

        demand_summary = {
            'column': primary_demand,
            'average_mw': round(avg_mw, 2),
            'peak_mw': round(peak_mw, 2),
            'peak_timestamp': peak_dt.isoformat(sep=' ') if peak_dt else None,
            'min_mw': round(min_mw, 2),
            'min_timestamp': min_dt.isoformat(sep=' ') if min_dt else None,
            'load_factor_pct': round((avg_mw / peak_mw) * 100.0, 1) if peak_mw > 0 else 0.0,
            'volatility_std_mw': round(std_mw, 2),
            'integrated_energy_mwh': round(energy_mwh_by_col.get(primary_demand, 0.0), 2),
        }

    generation_mix = []
    solar_wind_mwh = 0.0
    total_gen_mwh = 0.0
    for g in gen_cols:
        col = g['column']
        role = g['selected_role']
        mwh = round(energy_mwh_by_col.get(col, 0.0), 2)
        vals = _extract_numeric_series(cleaned_rows, col)
        avg_g = round(float(np.mean(vals)), 2) if vals else 0.0
        max_g = round(float(np.max(vals)), 2) if vals else 0.0
        generation_mix.append({
            'column': col,
            'role': role,
            'average_mw': avg_g,
            'peak_mw': max_g,
            'integrated_mwh': mwh,
        })
        if role in ('solar_generation', 'wind_generation', 'renewable_generation'):
            solar_wind_mwh += mwh
        if role != 'power_generation':
            total_gen_mwh += mwh

    # Renewable share relative to explicit generation mix (or demand if gen mix unavailable)
    denom_mwh = total_gen_mwh if total_gen_mwh > 0 else demand_summary.get('integrated_energy_mwh', 0.0)
    renewable_share_pct = round((solar_wind_mwh / denom_mwh) * 100.0, 1) if denom_mwh > 0 else None

    has_carbon_intensity = ef_col is not None
    grid_disclaimer = (
        "Carbon emissions cannot be accurately estimated from MW power demand data alone without "
        "a time- and region-compatible grid carbon intensity factor (kg CO2e/MWh). "
        "Showing integrated MWh energy, demand load, and generation mix without fabricated emission factors."
        if not has_carbon_intensity else
        f"Carbon intensity column '{ef_col}' detected alongside grid power observations."
    )

    return {
        'has_timestamp_integration': len(dated_rows) >= 2 and total_span_hours > 0,
        'observation_span_hours': round(total_span_hours, 2),
        'median_interval_hours': round(float(np.median(interval_hours_list)), 3) if interval_hours_list else None,
        'demand_summary': demand_summary,
        'generation_mix': generation_mix,
        'renewable_share_pct': renewable_share_pct,
        'unusual_demand_periods': unusual_demand_periods[:15],
        'can_estimate_emissions': has_carbon_intensity,
        'carbon_intensity_column': ef_col,
        'grid_emission_disclaimer': grid_disclaimer,
    }


def _analyze_historical_emissions(cleaned_rows: list, profile: dict, mappings: list) -> dict:
    """Specialized analytical breakdown for Historical Carbon Emissions datasets (e.g., OWID CO2).

    Produces country-wise summaries, valid global trends (avoiding double-counting World + countries),
    per-capita & intensity separation, country comparison, and missing-value diagnostics.
    """
    entity_col = next((m['column'] for m in mappings if m['selected_role'] in ('country_entity', 'location')), None)
    year_col = next((m['column'] for m in mappings if m['selected_role'] in ('year', 'timestamp')), None)
    iso_col = next((m['column'] for m in mappings if m['selected_role'] == 'iso_code'), None)

    reported_cols = [m['column'] for m in mappings if m['selected_role'] == 'emissions_co2e']
    per_cap_cols = [m['column'] for m in mappings if m['selected_role'] == 'co2_per_capita']
    intensity_cols = [m['column'] for m in mappings if m['selected_role'] == 'emission_intensity_metric']
    econ_cols = [m['column'] for m in mappings if m['selected_role'] in ('population', 'gdp')]

    # Prefer total 'co2' / 'annual_co2_emissions' first if present among reported_cols
    primary_co2 = None
    for candidate in reported_cols:
        norm_c = candidate.strip().lower()
        if norm_c in ('co2', 'annual_co2_emissions', 'co2_emissions', 'co2e', 'total_ghg'):
            primary_co2 = candidate
            break
    if not primary_co2 and reported_cols:
        primary_co2 = reported_cols[0]
    elif not primary_co2 and per_cap_cols:
        primary_co2 = per_cap_cols[0]

    primary_pc = per_cap_cols[0] if per_cap_cols else None
    primary_int = intensity_cols[0] if intensity_cols else None
    pop_col = next((m['column'] for m in mappings if m['selected_role'] == 'population'), None)
    gdp_col = next((m['column'] for m in mappings if m['selected_role'] == 'gdp'), None)

    country_agg = defaultdict(lambda: {'vals': [], 'pc_vals': [], 'latest_yr': -1, 'latest_co2': None, 'latest_pc': None, 'latest_int': None, 'latest_pop': None, 'latest_gdp': None, 'is_aggregate': False})
    world_yearly = defaultdict(float)
    non_agg_yearly = defaultdict(float)
    world_present = False

    for row in cleaned_rows:
        ent = str(row.get(entity_col, '')).strip() if entity_col else 'Global / Unsplit'
        if not ent:
            continue
        ent_lower = ent.lower()
        iso_val = str(row.get(iso_col, '')).strip() if iso_col else ''
        is_agg = (ent_lower in _MACRO_AGGREGATE_ENTITIES) or (iso_col and not iso_val) or ent_lower.startswith('owid_')

        yr_val = -1
        if year_col and row.get(year_col) is not None:
            dt = parse_flexible_datetime(row.get(year_col))
            yr_val = dt.year if dt else -1

        c_val = row.get(primary_co2) if primary_co2 else None
        pc_val = row.get(primary_pc) if primary_pc else None
        int_val = row.get(primary_int) if primary_int else None
        p_val = row.get(pop_col) if pop_col else None
        g_val = row.get(gdp_col) if gdp_col else None

        ca = country_agg[ent]
        ca['is_aggregate'] = is_agg
        if isinstance(c_val, (int, float)):
            ca['vals'].append(float(c_val))
            if yr_val > 0:
                if ent_lower == 'world':
                    world_present = True
                    world_yearly[yr_val] += float(c_val)
                elif not is_agg:
                    non_agg_yearly[yr_val] += float(c_val)
        if isinstance(pc_val, (int, float)):
            ca['pc_vals'].append(float(pc_val))

        if yr_val >= ca['latest_yr'] and (isinstance(c_val, (int, float)) or isinstance(pc_val, (int, float))):
            ca['latest_yr'] = yr_val
            if isinstance(c_val, (int, float)):
                ca['latest_co2'] = round(float(c_val), 4)
            if isinstance(pc_val, (int, float)):
                ca['latest_pc'] = round(float(pc_val), 4)
            if isinstance(int_val, (int, float)):
                ca['latest_int'] = round(float(int_val), 4)
            if isinstance(p_val, (int, float)):
                ca['latest_pop'] = round(float(p_val), 2)
            if isinstance(g_val, (int, float)):
                ca['latest_gdp'] = round(float(g_val), 2)

    country_wise = []
    per_capita_top = []
    for ent, d in country_agg.items():
        if not d['is_aggregate'] and d['vals']:
            country_wise.append({
                'country': ent,
                'latest_year': d['latest_yr'] if d['latest_yr'] > 0 else None,
                'latest_co2': d['latest_co2'],
                'total_co2': round(sum(d['vals']), 4),
                'mean_co2': round(float(np.mean(d['vals'])), 4),
                'latest_per_capita': d['latest_pc'],
                'latest_intensity': d['latest_int'],
                'latest_population': d['latest_pop'],
                'latest_gdp': d['latest_gdp'],
            })
        if not d['is_aggregate'] and d['latest_pc'] is not None:
            per_capita_top.append({
                'country': ent,
                'latest_year': d['latest_yr'] if d['latest_yr'] > 0 else None,
                'latest_per_capita': d['latest_pc'],
                'mean_per_capita': round(float(np.mean(d['pc_vals'])), 4) if d['pc_vals'] else None,
            })

    country_wise.sort(key=lambda item: (item['latest_co2'] if item['latest_co2'] is not None else item['total_co2']), reverse=True)
    per_capita_top.sort(key=lambda item: item['latest_per_capita'], reverse=True)

    # Fallback if dataset only contained region rows marked as aggregate
    if not country_wise:
        for ent, d in country_agg.items():
            if d['vals']:
                country_wise.append({
                    'country': ent,
                    'latest_year': d['latest_yr'] if d['latest_yr'] > 0 else None,
                    'latest_co2': d['latest_co2'],
                    'total_co2': round(sum(d['vals']), 4),
                    'mean_co2': round(float(np.mean(d['vals'])), 4),
                    'latest_per_capita': d['latest_pc'],
                    'latest_intensity': d['latest_int'],
                    'latest_population': d['latest_pop'],
                    'latest_gdp': d['latest_gdp'],
                })
        country_wise.sort(key=lambda item: item['total_co2'], reverse=True)

    trend_dict = world_yearly if world_present else non_agg_yearly
    aggregation_basis = (
        "Direct 'World' Aggregate Benchmark (excludes sub-entity double counting)"
        if world_present
        else "Sum Across Sovereign Country Entities (regional aggregates excluded)"
    )
    global_trend = [
        {'year': str(yr), 'co2': round(trend_dict[yr], 4)}
        for yr in sorted(trend_dict.keys())
    ]

    missing_analysis = sorted(
        [
            {
                'column': c['original_name'],
                'role': next((m['role_label'] for m in mappings if m['column'] == c['original_name']), 'Field'),
                'missing_count': c['missing_count'],
                'missing_pct': c['missing_pct'],
            }
            for c in profile.get('columns', [])
        ],
        key=lambda x: x['missing_pct'],
        reverse=True,
    )

    return {
        'primary_emissions_column': primary_co2,
        'primary_per_capita_column': primary_pc,
        'primary_intensity_column': primary_int,
        'entity_column': entity_col,
        'year_column': year_col,
        'aggregation_basis': aggregation_basis,
        'global_trend': global_trend[-80:],
        'country_wise_top': country_wise[:15],
        'country_comparison': country_wise[:5],
        'per_capita_top': per_capita_top[:10],
        'missing_value_analysis': missing_analysis,
        'accounting_distinction': {
            'reported_emissions_columns': reported_cols,
            'per_capita_columns': per_cap_cols,
            'intensity_columns': intensity_cols,
            'indicator_columns': econ_cols,
            'calculated_emissions_columns': [],
            'non_recalculation_note': (
                "Reported CO2, per-capita CO2, and emission intensity columns are analyzed directly "
                "from the source dataset and are strictly NOT multiplied by emission factors."
            ),
        },
    }


def analyze_universal_dataset(
    profile: dict,
    mapping_plan: dict,
    validation_result: dict,
    intended_type: str = 'auto',
) -> dict:
    """Runs adaptive statistical, time-series, categorical, correlation, grid, and historical analysis."""
    classification = classify_dataset_type(profile, mapping_plan, intended_type=intended_type)
    ds_type = classification['dataset_type']
    cleaned_rows = validation_result.get('cleaned_rows', [])
    mappings = mapping_plan.get('mappings', [])

    dt_col = next((m['column'] for m in mappings if m['selected_role'] in ('timestamp', 'year')), None)
    cat_col = next(
        (m['column'] for m in mappings if m['selected_role'] in ('category_activity', 'transport_mode', 'generic_category')),
        None
    )
    loc_col = next((m['column'] for m in mappings if m['selected_role'] in ('location', 'country_entity')), None)

    numeric_cols = [
        m['column'] for m in mappings
        if m['selected_role'] not in ('timestamp', 'year', 'ignored')
        and (m['inferred_type'] == 'numeric' or m['selected_role'] in NON_NEGATIVE_ROLES or m['selected_role'] == 'generic_numeric')
    ]
    if not numeric_cols:
        numeric_cols = [c for c in profile.get('numerical_columns', []) if c != dt_col]

    stat_summaries = _compute_numeric_stats(cleaned_rows, numeric_cols)

    # Time-series analysis (for annual historical datasets, also compute dedicated non-double-counted global trend)
    historical_analysis = _analyze_historical_emissions(cleaned_rows, profile, mappings) if ds_type == 'historical_carbon_emissions' else {}
    time_series = _compute_time_series(cleaned_rows, dt_col, numeric_cols) if (dt_col and numeric_cols) else {}
    if historical_analysis and historical_analysis.get('global_trend') and historical_analysis.get('primary_emissions_column'):
        p_co2 = historical_analysis['primary_emissions_column']
        time_series['monthly'] = [
            {'period': pt['year'], p_co2: pt['co2']}
            for pt in historical_analysis['global_trend']
        ]
        time_series['annual_mode'] = True
        time_series['aggregation_basis'] = historical_analysis['aggregation_basis']

    # Category & Location / Country breakdowns
    category_breakdown = _compute_group_summaries(cleaned_rows, cat_col, numeric_cols) if cat_col else []
    location_breakdown = _compute_group_summaries(cleaned_rows, loc_col, numeric_cols) if loc_col else []

    # Correlation analysis (skip single-constant/uninformative fields)
    correlations = _compute_correlations(cleaned_rows, numeric_cols, excluded_cols={dt_col} if dt_col else set())

    # Electricity grid integration when classified as grid or MW columns exist
    grid_analysis = _analyze_electricity_grid(cleaned_rows, mappings) if ds_type == 'electricity_grid' else {}

    # Histogram for primary metric
    primary_metric = (historical_analysis.get('primary_emissions_column') if historical_analysis else None) or (numeric_cols[0] if numeric_cols else None)
    histogram = _compute_histogram(_extract_numeric_series(cleaned_rows, primary_metric)) if primary_metric else {}

    # Recommended Charts Selector (only meaningful charts)
    recommended_charts = []
    if time_series and time_series.get('monthly'):
        recommended_charts.append({
            'id': 'time_series_line',
            'type': 'line',
            'title': (
                f"Global Historical CO2 Trend ({primary_metric})"
                if historical_analysis
                else f"Chronological Trend ({', '.join(numeric_cols[:3])})"
            ),
        })
    if historical_analysis and historical_analysis.get('country_wise_top'):
        recommended_charts.append({
            'id': 'category_bar',
            'type': 'bar',
            'title': f"Top Countries Comparison ({primary_metric})",
        })
    elif category_breakdown and len(category_breakdown) >= 2:
        recommended_charts.append({
            'id': 'category_bar',
            'type': 'bar',
            'title': f"Category Comparison ({cat_col})",
        })
        if all(item['sum'] >= 0 for item in category_breakdown):
            recommended_charts.append({
                'id': 'category_doughnut',
                'type': 'doughnut',
                'title': f"Proportional Share ({cat_col})",
            })
    elif grid_analysis and grid_analysis.get('generation_mix'):
        recommended_charts.append({
            'id': 'generation_mix_bar',
            'type': 'bar',
            'title': "Power & Generation Mix Comparison (Average MW / MWh)",
        })
    if histogram:
        recommended_charts.append({
            'id': 'distribution_histogram',
            'type': 'bar',
            'title': f"Distribution Histogram ({primary_metric})",
        })
    if len(numeric_cols) >= 2:
        default_pair = correlations['pairs'][0] if correlations['pairs'] else {'col_x': numeric_cols[0], 'col_y': numeric_cols[1]}
        recommended_charts.append({
            'id': 'xy_scatter',
            'type': 'scatter',
            'title': f"Relationship Explorer ({default_pair['col_x']} vs {default_pair['col_y']})",
            'default_x': default_pair['col_x'],
            'default_y': default_pair['col_y'],
        })

    # Important human-readable findings synthesized strictly from observed numbers
    findings = []
    findings.append(
        f"Classified as {classification['dataset_type_label']} ({classification['confidence_level']} confidence) with "
        f"{len(cleaned_rows)} analyzable rows (Data Quality Score: {validation_result.get('quality_score', 100)}%)."
    )
    if historical_analysis:
        top_countries = historical_analysis.get('country_wise_top', [])
        if top_countries:
            c0 = top_countries[0]
            findings.append(
                f"Top emitting country in latest reporting ({c0.get('latest_year') or 'latest'}): "
                f"{c0['country']} ({(c0['latest_co2'] if c0['latest_co2'] is not None else c0['total_co2']):,.2f})."
            )
        findings.append(f"Global trend basis: {historical_analysis['aggregation_basis']}.")
        findings.append(historical_analysis['accounting_distinction']['non_recalculation_note'])
    elif grid_analysis and grid_analysis.get('demand_summary'):
        ds_sum = grid_analysis['demand_summary']
        findings.append(
            f"Peak grid demand reached {ds_sum['peak_mw']:,.1f} MW "
            f"(average {ds_sum['average_mw']:,.1f} MW, load factor {ds_sum['load_factor_pct']}%, "
            f"integrated energy {ds_sum['integrated_energy_mwh']:,.1f} MWh)."
        )
        if grid_analysis.get('renewable_share_pct') is not None:
            findings.append(f"Tracked solar/wind/renewable generation represents {grid_analysis['renewable_share_pct']}% of integrated generation energy.")
        findings.append(grid_analysis['grid_emission_disclaimer'])
    elif primary_metric and primary_metric in stat_summaries:
        ps = stat_summaries[primary_metric]
        findings.append(
            f"Primary metric '{primary_metric}' totals {ps['sum']:,.2f} across {ps['count']} values "
            f"(mean {ps['mean']:,.2f}, median {ps['median']:,.2f}, range {ps['min']:,.2f} to {ps['max']:,.2f})."
        )

    if category_breakdown:
        top_cat = category_breakdown[0]
        findings.append(
            f"Top category '{top_cat['group']}' accounts for {top_cat['share_pct']}% "
            f"({top_cat['sum']:,.2f}) across {top_cat['count']} entries."
        )
    if correlations.get('strong_pairs'):
        sp = correlations['strong_pairs'][0]
        findings.append(
            f"Strong numerical correlation observed between '{sp['col_x']}' and '{sp['col_y']}' (r = {sp['pearson_r']}, n = {sp['n']})."
        )
    if validation_result.get('rejected_count', 0) > 0:
        findings.append(f"{validation_result['rejected_count']} invalid row(s) excluded cleanly from analytics.")

    return {
        'classification': classification,
        'overview': {
            'total_records': validation_result.get('total_rows', len(cleaned_rows)),
            'analyzed_records': len(cleaned_rows),
            'rejected_records': validation_result.get('rejected_count', 0),
            'review_records': validation_result.get('review_count', 0),
            'duplicate_count': validation_result.get('issue_counts', {}).get('duplicates', 0),
            'missing_pct': round(100.0 - profile.get('shape', {}).get('completeness_pct', 100.0), 2),
            'outlier_count': validation_result.get('issue_counts', {}).get('outliers', 0),
            'date_range': profile.get('date_range', {}),
            'quality_score': validation_result.get('quality_score', 100.0),
        },
        'numeric_columns': numeric_cols,
        'statistical_summary': stat_summaries,
        'time_series': time_series,
        'category_breakdown': category_breakdown,
        'category_column': cat_col,
        'location_breakdown': location_breakdown,
        'location_column': loc_col,
        'correlations': correlations,
        'histogram': histogram,
        'histogram_column': primary_metric,
        'grid_analysis': grid_analysis,
        'historical_analysis': historical_analysis,
        'recommended_charts': recommended_charts,
        'important_findings': findings,
    }
