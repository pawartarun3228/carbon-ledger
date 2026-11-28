"""Smart CSV Profiling, Format Detection & Semantic Column Recognition Engine.

Phase B core capabilities:
1. Safe upload validation (size limits, extension checks, binary/executable signature rejection).
2. Automatic encoding detection (UTF-8 BOM, UTF-8, CP1252, Latin-1), leading '#' comment
   extraction, and delimiter detection (comma, semicolon, tab, pipe).
3. Non-destructive normalization & structural profiling (data types, missing values,
   duplicates, unique counts, date ranges, interval inference, numeric IQR outliers).
4. Multi-signal semantic column recognition combining header synonyms, embedded/sibling units,
   data types, and value ranges with calibrated confidence levels ('High', 'Medium', 'Low').
"""

import csv
import io
import math
import os
import re
from collections import Counter
from datetime import datetime

import numpy as np
import pandas as pd

MAX_DATASET_FILE_MB = max(15, int((os.environ.get('MAX_DATASET_FILE_MB') or '50').strip()))
MAX_DATASET_FILE_BYTES = MAX_DATASET_FILE_MB * 1024 * 1024  # Default 50 MB safeguard
ALLOWED_DATASET_EXTENSIONS = ('.csv', '.tsv', '.txt')

_BINARY_SIGNATURES = (
    b'MZ',              # Windows PE executable / DLL
    b'\x7fELF',         # Linux ELF binary
    b'PK\x03\x04',      # ZIP / XLSX / JAR archive
    b'%PDF-',           # PDF document
    b'\xca\xfe\xba\xbe',
)

_MISSING_TOKENS = {'', 'na', 'n/a', 'nan', 'null', 'none', 'nil', '-', '--', 'missing'}

_DATE_FORMATS = (
    '%Y-%m-%d %H:%M:%S',
    '%Y-%m-%d %H:%M',
    '%Y-%m-%dT%H:%M:%S',
    '%Y-%m-%dT%H:%M:%SZ',
    '%Y-%m-%d',
    '%Y/%m/%d %H:%M:%S',
    '%Y/%m/%d',
    '%Y-%m',
    '%d/%m/%Y %H:%M:%S',
    '%d/%m/%Y %H:%M',
    '%d/%m/%Y',
    '%d-%m-%Y %H:%M:%S',
    '%d-%m-%Y',
    '%m/%d/%Y %H:%M:%S',
    '%m/%d/%Y',
    '%d %b %Y',
    '%d %B %Y',
    '%b %Y',
    '%Y',
)

_HEADER_UNIT_PATTERNS = [
    (re.compile(r'\(([^()]{1,24})\)\s*$'), 'paren'),
    (re.compile(r'\[([^\[\]]{1,24})\]\s*$'), 'bracket'),
]

_SUFFIX_UNITS = {
    'kwh': 'kWh',
    'mwh': 'MWh',
    'gwh': 'GWh',
    'mw': 'MW',
    'kw': 'kW',
    'kg': 'kg',
    'co2e_kg': 'kg CO2e',
    'kg_co2e': 'kg CO2e',
    't': 'tonne',
    'tonne': 'tonne',
    'tonnes': 'tonne',
    'km': 'km',
    'vkm': 'vehicle-km',
    'pkm': 'passenger-km',
    'l': 'litre',
    'litre': 'litre',
    'litres': 'litre',
    'liter': 'litre',
    'liters': 'litre',
    'gal': 'gallon',
    'gallon': 'gallon',
    'pct': '%',
    'percent': '%',
}

# Table-driven semantic rules:
# role -> (human_label, expected_types, exact_synonyms, partial_tokens, unit_hints)
SEMANTIC_ROLE_DEFINITIONS = {
    'timestamp': (
        'Timestamp / Date',
        ('datetime',),
        {'date', 'timestamp', 'datetime', 'date_time', 'reading_date', 'observation_time',
         'month', 'period', 'reporting_period', 'billing_month', 'time'},
        {'date', 'time', 'month', 'period', 'timestamp'},
        set(),
    ),
    'electricity_consumption': (
        'Electricity Consumption',
        ('numeric',),
        {'electricity', 'electricity_kwh', 'electricity_consumption', 'power_consumption',
         'energy_consumed', 'kwh', 'mwh', 'elec_kwh', 'grid_electricity'},
        {'electricity', 'elec', 'kwh', 'energy_consum'},
        {'kwh', 'mwh'},
    ),
    'district_heat': (
        'District Heat / Steam',
        ('numeric',),
        {'district_heat', 'steam', 'heating_kwh', 'thermal_energy'},
        {'district_heat', 'steam', 'chilled'},
        {'kwh', 'mwh'},
    ),
    'electricity_demand': (
        'Electricity Demand / Load (MW)',
        ('numeric',),
        {'demand', 'demand_met', 'power_demand', 'grid_demand', 'load', 'peak_demand',
         'demand_mw', 'net_demand'},
        {'demand', 'grid_load', 'peak_load'},
        {'mw', 'kw'},
    ),
    'solar_generation': (
        'Solar Generation',
        ('numeric',),
        {'solar', 'solar_generation', 'solar_mw', 'pv_generation', 'solar_output'},
        {'solar', 'pv_gen'},
        {'mw', 'kw', 'mwh', 'kwh'},
    ),
    'wind_generation': (
        'Wind Generation',
        ('numeric',),
        {'wind', 'wind_generation', 'wind_mw', 'wind_output'},
        {'wind'},
        {'mw', 'kw', 'mwh', 'kwh'},
    ),
    'thermal_generation': (
        'Thermal Generation',
        ('numeric',),
        {'thermal', 'thermal_generation', 'thermal_mw', 'fossil_generation', 'coal_generation', 'gas_generation'},
        {'thermal', 'coal_gen', 'gas_gen'},
        {'mw', 'kw', 'mwh', 'kwh'},
    ),
    'renewable_generation': (
        'Renewable / Hydro Generation',
        ('numeric',),
        {'renewable', 'renewable_generation', 'renewables', 'hydro_generation', 'hydro'},
        {'renewable', 'hydro'},
        {'mw', 'kw', 'mwh', 'kwh'},
    ),
    'power_generation': (
        'Total Power Generation',
        ('numeric',),
        {'generation', 'total_generation', 'generation_mw', 'power_generation'},
        {'generation'},
        {'mw', 'kw', 'mwh', 'kwh'},
    ),
    'fuel_petrol': (
        'Petrol / Gasoline Fuel',
        ('numeric',),
        {'petrol', 'gasoline', 'motor_gasoline', 'petrol_litres', 'petrol_liters'},
        {'petrol', 'gasoline'},
        {'litre', 'gallon'},
    ),
    'fuel_diesel': (
        'Diesel Fuel',
        ('numeric',),
        {'diesel', 'gas_oil', 'diesel_litres', 'diesel_liters'},
        {'diesel'},
        {'litre', 'gallon'},
    ),
    'fuel_generic': (
        'Fuel Consumption',
        ('numeric',),
        {'fuel', 'fuel_consumption', 'fuel_used', 'fuel_volume'},
        {'fuel'},
        {'litre', 'gallon'},
    ),
    'transport_distance': (
        'Transportation Distance',
        ('numeric',),
        {'vehicle_km', 'vkm', 'passenger_km', 'pkm', 'distance', 'distance_km', 'mileage', 'trip_distance'},
        {'distance', 'mileage', 'vkm', 'pkm'},
        {'km', 'vehicle-km', 'passenger-km', 'miles'},
    ),
    'transport_mode': (
        'Transportation Mode',
        ('categorical',),
        {'transport_mode', 'travel_mode', 'mode', 'vehicle_type'},
        {'mode', 'vehicle_type'},
        set(),
    ),
    'waste_landfill': (
        'Landfilled Waste',
        ('numeric',),
        {'waste_landfill', 'landfill', 'landfilled', 'landfill_kg', 'landfill_tonnes'},
        {'landfill'},
        {'kg', 'tonne'},
    ),
    'waste_recycled': (
        'Recycled / Composted Waste',
        ('numeric',),
        {'recycled', 'waste_recycled', 'recycling', 'composted', 'diverted_waste'},
        {'recycl', 'compost', 'divert'},
        {'kg', 'tonne'},
    ),
    'waste_quantity': (
        'Waste Quantity Generated',
        ('numeric',),
        {'waste', 'waste_quantity', 'waste_generated', 'waste_kg', 'waste_tonnes', 'solid_waste', 'waste_treatment'},
        {'waste'},
        {'kg', 'tonne'},
    ),
    'year': (
        'Reporting Year',
        ('datetime', 'numeric'),
        {'year', 'yr', 'reporting_year', 'calendar_year'},
        {'year'},
        set(),
    ),
    'country_entity': (
        'Country / Entity / Territory',
        ('categorical',),
        {'country', 'entity', 'nation', 'territory', 'country_name', 'area'},
        {'country', 'entity', 'nation'},
        set(),
    ),
    'iso_code': (
        'ISO Country Code',
        ('categorical',),
        {'iso_code', 'iso', 'iso3', 'country_code', 'alpha3', 'code'},
        {'iso_code', 'iso3'},
        set(),
    ),
    'population': (
        'Population',
        ('numeric',),
        {'population', 'total_population', 'pop'},
        {'population'},
        set(),
    ),
    'gdp': (
        'GDP (Macroeconomic Output)',
        ('numeric',),
        {'gdp', 'gross_domestic_product', 'gdp_ppp'},
        {'gdp'},
        set(),
    ),
    'co2_per_capita': (
        'CO2 / GHG Emissions per Capita',
        ('numeric',),
        {'co2_per_capita', 'co2e_per_capita', 'per_capita_co2', 'emissions_per_capita',
         'co2_including_luc_per_capita', 'consumption_co2_per_capita', 'annual_co2_emissions_per_capita'},
        {'per_capita'},
        {'tonne co2e/person', 't/capita'},
    ),
    'emission_intensity_metric': (
        'CO2 / Emission Intensity Indicator',
        ('numeric',),
        {'co2_per_gdp', 'co2_per_unit_energy', 'energy_per_gdp', 'co2_including_luc_per_gdp',
         'co2_including_luc_per_unit_energy', 'consumption_co2_per_gdp'},
        {'per_gdp', 'per_unit_energy'},
        set(),
    ),
    'emissions_co2e': (
        'CO2 / CO2e Emissions (Reported)',
        ('numeric',),
        {'co2', 'co2e', 'co2_kg', 'co2e_kg', 'carbon_emissions', 'emissions_kg',
         'co2_tonnes', 'co2e_tonnes', 'total_emissions', 'ghg_emissions',
         'annual_co2_emissions', 'coal_co2', 'oil_co2', 'gas_co2', 'cement_co2',
         'flaring_co2', 'other_industry_co2', 'consumption_co2', 'co2_including_luc',
         'cumulative_co2', 'total_ghg', 'methane', 'nitrous_oxide', 'share_global_co2',
         'co2_growth_abs', 'co2_growth_prct', 'land_use_change_co2'},
        {'co2', 'emission', 'ghg', 'methane', 'nitrous_oxide'},
        {'kg co2e', 'kg', 'tonne', 'million tonnes'},
    ),
    'emission_factor': (
        'Emission Factor / Carbon Intensity',
        ('numeric',),
        {'emission_factor', 'factor', 'carbon_intensity', 'grid_intensity', 'ef'},
        {'emission_factor', 'intensity'},
        {'kg co2e/kwh', 'kg co2e/unit'},
    ),
    'category_activity': (
        'Activity Category',
        ('categorical',),
        {'category', 'activity_type', 'emission_category', 'activity_category', 'scope_category'},
        {'category'},
        set(),
    ),
    'activity_quantity': (
        'Activity Quantity',
        ('numeric',),
        {'activity', 'activity_quantity', 'quantity', 'consumption', 'usage', 'amount', 'volume'},
        {'activity', 'quantity', 'usage'},
        {'kwh', 'mwh', 'litre', 'km', 'kg', 'tonne'},
    ),
    'unit': (
        'Measurement Unit',
        ('categorical',),
        {'unit', 'units', 'uom', 'measurement_unit'},
        {'unit'},
        set(),
    ),
    'data_source': (
        'Data Source / Origin',
        ('categorical',),
        {'data_source', 'source', 'verification', 'origin'},
        {'source'},
        set(),
    ),
    'location': (
        'Location / Facility / Region',
        ('categorical',),
        {'location', 'site', 'facility', 'region', 'state', 'campus', 'building', 'city'},
        {'location', 'facility', 'region', 'campus', 'building'},
        set(),
    ),
    'notes': (
        'Notes / Description',
        ('categorical',),
        {'notes', 'note', 'description', 'comments', 'remarks'},
        {'note', 'remark', 'comment'},
        set(),
    ),
}


def validate_uploaded_file_safety(raw_bytes: bytes, filename: str, max_bytes: int | None = None) -> None:
    """Validates extension, file size, non-emptiness, and absence of binary/executable signatures."""
    if not filename or not str(filename).strip():
        raise ValueError("Uploaded file must have a valid filename.")

    clean_name = os.path.basename(str(filename).strip())
    lower_name = clean_name.lower()
    if not any(lower_name.endswith(ext) for ext in ALLOWED_DATASET_EXTENSIONS):
        raise ValueError("Unsupported file extension. Only .csv, .tsv, or UTF-8 delimited .txt datasets are allowed.")

    if not raw_bytes or len(raw_bytes.strip()) == 0:
        raise ValueError("Uploaded CSV file is empty.")

    limit_bytes = int(max_bytes) if max_bytes else MAX_DATASET_FILE_BYTES
    if len(raw_bytes) > limit_bytes:
        mb_limit = round(limit_bytes / (1024 * 1024), 1)
        actual_mb = round(len(raw_bytes) / (1024 * 1024), 2)
        raise ValueError(f"File '{clean_name}' ({actual_mb} MB) exceeds maximum allowed size of {mb_limit:g} MB.")

    head = raw_bytes[:8192]
    for sig in _BINARY_SIGNATURES:
        if raw_bytes.startswith(sig):
            raise ValueError("Unsafe or binary file content rejected; please upload plain-text CSV data.")
    if b'\x00' in head:
        raise ValueError("Binary content (NULL bytes) detected; file is not a valid text CSV.")


def _format_size_human(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024.0:.1f} KB"
    return f"{num_bytes / (1024.0 * 1024.0):.2f} MB"


def decode_csv_bytes(raw_bytes: bytes):
    """Decodes raw CSV bytes across UTF-8 BOM, UTF-8, CP1252, and Latin-1."""
    has_bom = raw_bytes.startswith(b'\xef\xbb\xbf')
    if has_bom:
        try:
            return raw_bytes.decode('utf-8-sig'), 'utf-8-sig', True
        except UnicodeDecodeError:
            pass

    for enc in ('utf-8', 'cp1252', 'latin-1'):
        try:
            return raw_bytes.decode(enc), enc, has_bom
        except UnicodeDecodeError:
            continue

    return raw_bytes.decode('utf-8', errors='replace'), 'utf-8 (lossy)', has_bom


def extract_metadata_and_header(text: str):
    """Strips leading '#' comment metadata lines without mutating the source text."""
    lines = text.splitlines()
    comment_lines = []
    data_start_idx = 0

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            if idx == data_start_idx:
                data_start_idx += 1
            continue
        if stripped.startswith('#'):
            comment_lines.append(stripped.lstrip('#').strip())
            data_start_idx = idx + 1
        else:
            break

    clean_lines = [ln for ln in lines[data_start_idx:] if ln.strip()]
    return '\n'.join(clean_lines), comment_lines


def detect_delimiter(clean_text: str) -> str:
    """Detects CSV delimiter accurately across comma, semicolon, tab, and pipe."""
    sample_lines = clean_text.splitlines()[:15]
    sample_text = '\n'.join(sample_lines)
    candidates = [',', ';', '\t', '|']

    # Fast structural consistency check across non-empty sample rows
    scores = {}
    for delim in candidates:
        counts = [len(next(csv.reader([ln], delimiter=delim))) for ln in sample_lines if ln.strip()]
        if counts and counts[0] > 1:
            mode_count = Counter(counts).most_common(1)[0][0]
            consistency = sum(1 for c in counts if c == mode_count) / len(counts)
            scores[delim] = (consistency, mode_count)

    if scores:
        best_delim = max(scores.items(), key=lambda item: (item[1][0], item[1][1]))[0]
        return best_delim

    try:
        dialect = csv.Sniffer().sniff(sample_text, delimiters=',;\t|')
        return dialect.delimiter
    except csv.Error:
        return ','


_SUBSCRIPT_MAP = str.maketrans('₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹', '01234567890123456789')
_YEAR_4DIGIT_RE = re.compile(r'^(1[5-9]\d{2}|20\d{2}|21\d{2})(?:\.0+)?$')
_PLAIN_NUM_RE = re.compile(r'^[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?$')


def parse_flexible_datetime(value):
    """Parses diverse real-world date/timestamp formats cleanly; returns datetime or None."""
    if value is None:
        return None
    s = str(value).strip()
    if s.lower() in _MISSING_TOKENS:
        return None

    # 4-digit reporting years (e.g. 1750..2199, including "1990.0") resolve in O(1)
    ym = _YEAR_4DIGIT_RE.match(s)
    if ym:
        return datetime(int(ym.group(1)), 1, 1)

    # Pure plain numbers that aren't 4-digit years are numeric values, not dates
    if _PLAIN_NUM_RE.match(s):
        return None

    # Strip fractional seconds or timezone offset suffixes like +05:30 if ISO formatted
    iso_clean = re.sub(r'\.\d+', '', s)
    iso_clean = re.sub(r'([+-]\d{2}:\d{2})$', '', iso_clean).strip()

    for candidate in (s, iso_clean):
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(candidate, fmt)
            except ValueError:
                continue

    try:
        return datetime.fromisoformat(iso_clean)
    except ValueError:
        return None


def normalize_header_key(name: str) -> str:
    """Normalizes headers with spaces, punctuation, subscripts (CO2), brackets, or camelCase."""
    text = str(name).strip().translate(_SUBSCRIPT_MAP)
    for pat, _ in _HEADER_UNIT_PATTERNS:
        text = pat.sub('', text)
    text = text.replace('&', ' and ')
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', text)
    text = re.sub(r'[^a-zA-Z0-9]+', '_', text).strip('_').lower()
    return text or 'column'


def extract_unit_from_header_or_values(header_name: str, non_null_values):
    """Extracts physical measurement units from header brackets/suffixes or unit column values."""
    raw_header = str(header_name).strip()

    for pat, _ in _HEADER_UNIT_PATTERNS:
        match = pat.search(raw_header)
        if match:
            unit_raw = match.group(1).strip()
            canonical = _SUFFIX_UNITS.get(unit_raw.lower(), unit_raw)
            return canonical

    norm = normalize_header_key(raw_header)
    for token in norm.split('_'):
        if token in _SUFFIX_UNITS:
            return _SUFFIX_UNITS[token]

    # Check common combined suffix patterns like co2e_kg / emissions_kg
    if 'co2' in norm and 'kg' in norm:
        return 'kg CO2e'
    if 'co2' in norm and ('tonne' in norm or 'tonnes' in norm):
        return 'tonne CO2e'

    # Value-based unit suffix check (e.g. "320 kWh", "45 L")
    suffix_hits = []
    for v in non_null_values[:25]:
        m = re.fullmatch(r'\s*[-+]?\d+(?:[.,]\d+)?\s*([a-zA-Z/%-]+)\s*', str(v))
        if m:
            u_tok = m.group(1).lower()
            if u_tok in _SUFFIX_UNITS:
                suffix_hits.append(_SUFFIX_UNITS[u_tok])
    if suffix_hits and len(suffix_hits) >= max(2, len(non_null_values[:25]) // 2):
        return Counter(suffix_hits).most_common(1)[0][0]

    return ''


def _try_parse_numeric(val):
    if val is None:
        return None
    s = str(val).strip()
    if s.lower() in _MISSING_TOKENS:
        return None
    # Remove thousands commas inside valid numeric literals like "1,250.4"
    s_clean = s.replace(',', '') if re.fullmatch(r'[-+]?\d{1,3}(,\d{3})+(\.\d+)?', s) else s
    # Strip trailing recognized unit string like "350 kWh" and support scientific notation
    m = re.fullmatch(r'([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(?:kwh|mwh|mw|kw|kg|km|vkm|pkm|l|litre|litres|%)?', s_clean, re.IGNORECASE)
    if not m:
        return None
    try:
        num = float(m.group(1))
        return None if (math.isnan(num) or math.isinf(num)) else num
    except ValueError:
        return None


def _infer_interval_hint(sorted_dts) -> str:
    if len(sorted_dts) < 2:
        return 'unknown'
    diffs_hours = [
        (sorted_dts[i] - sorted_dts[i - 1]).total_seconds() / 3600.0
        for i in range(1, min(len(sorted_dts), 200))
        if sorted_dts[i] > sorted_dts[i - 1]
    ]
    if not diffs_hours:
        return 'unknown'
    median_h = float(np.median(diffs_hours))
    if median_h < 0.9:
        return 'sub-hourly'
    if 0.9 <= median_h <= 1.1:
        return 'hourly'
    if 20.0 <= median_h <= 28.0:
        return 'daily'
    if 150.0 <= median_h <= 185.0:
        return 'weekly'
    if 650.0 <= median_h <= 760.0:
        return 'monthly'
    if median_h >= 8000.0:
        return 'annual'
    return 'irregular'


def _identify_column_semantics(col_profile, sibling_unit_values):
    """Assigns semantic meaning, confidence score/level, and rationale using multiple signals."""
    raw_name = col_profile['original_name']
    norm_name = col_profile['normalized_name']
    inferred_type = col_profile['inferred_type']
    unit = col_profile['detected_unit']
    unit_lower = unit.lower() if unit else ''
    sample_vals = [str(v).strip().lower() for v in col_profile.get('sample_values', [])]
    is_emissions_domain_col = any(
        tok in norm_name for tok in ('co2', 'ghg', 'emission', 'per_capita', 'per_gdp', 'methane', 'nitrous')
    )

    candidates = []

    for role, (label, expected_types, exact_syns, partial_tokens, unit_hints) in SEMANTIC_ROLE_DEFINITIONS.items():
        score = 0.0
        reasons = []

        if is_emissions_domain_col and role in ('activity_quantity', 'electricity_consumption', 'fuel_petrol', 'fuel_diesel', 'fuel_generic'):
            continue

        # Signal 1: Data type compatibility (prerequisite weight)
        if inferred_type in expected_types:
            score += 0.20
            reasons.append(f"compatible {inferred_type} type")
        elif inferred_type == 'categorical' and role in ('category_activity', 'unit', 'transport_mode', 'data_source', 'location', 'country_entity', 'iso_code', 'notes'):
            score += 0.20
        else:
            # Avoid forcing text into numeric roles or vice-versa
            continue

        # Signal 2: Exact normalized header synonym match
        if norm_name in exact_syns:
            score += 0.55
            reasons.append(f"header matches synonym '{norm_name}'")
        else:
            # Partial token match
            token_hits = [tok for tok in partial_tokens if tok in norm_name]
            if token_hits:
                score += 0.36
                reasons.append(f"header token '{token_hits[0]}'")

        # Signal 3: Detected measurement unit alignment
        if unit_lower and unit_hints:
            if unit_lower in unit_hints:
                score += 0.25
                reasons.append(f"unit '{unit}' matches role")
            else:
                score -= 0.15

        # Signal 4: Content/value-distribution checks
        if role == 'unit' and any(v in _SUFFIX_UNITS for v in sample_vals):
            score += 0.25
            reasons.append("sample values contain recognized units")
        elif role == 'iso_code' and sample_vals:
            iso_hits = sum(1 for v in sample_vals if re.fullmatch(r'[a-z]{3}', v))
            if iso_hits >= max(1, len(sample_vals) // 2):
                score += 0.25
                reasons.append("values match 3-letter ISO country codes")
        elif role == 'year' and sample_vals:
            yr_hits = sum(1 for v in sample_vals if _YEAR_4DIGIT_RE.match(v))
            if yr_hits >= max(1, len(sample_vals) // 2):
                score += 0.28
                reasons.append("values represent 4-digit historical calendar years")
        elif role == 'co2_per_capita' and ('per_capita' in norm_name or 'capita' in norm_name):
            score += 0.25
            reasons.append("per-capita emissions denominator distinguishes from total emissions")
        elif role == 'emission_intensity_metric' and ('per_gdp' in norm_name or 'per_unit_energy' in norm_name):
            score += 0.25
            reasons.append("macro intensity ratio distinguishes from absolute emissions")
        elif role == 'category_activity' and any(
            v in ('electricity', 'petrol', 'diesel', 'transport_bus', 'transport_train',
                  'transport_car_petrol', 'waste_landfill', 'district_heat')
            for v in sample_vals
        ):
            score += 0.30
            reasons.append("sample values match Carbon Ledger categories")
        elif role == 'activity_quantity' and sibling_unit_values:
            if any(u.lower() in _SUFFIX_UNITS for u in sibling_unit_values):
                score += 0.15
                reasons.append("paired with unit column")

        # Value range heuristics for timestamp & percentage checks
        if role == 'timestamp' and inferred_type == 'datetime':
            score += 0.20
            reasons.append("parses cleanly as dates/timestamps")

        if score > 0.25:
            candidates.append((min(0.99, round(score, 2)), role, label, reasons))

    if not candidates:
        return {
            'semantic_role': 'unrecognized',
            'semantic_label': 'Unrecognized Field',
            'confidence_score': 0.0,
            'confidence_level': 'Low',
            'needs_confirmation': True,
            'reasons': [f"No semantic match for '{raw_name}' ({inferred_type})"],
        }

    candidates.sort(key=lambda item: item[0], reverse=True)
    best_score, best_role, best_label, best_reasons = candidates[0]

    # Disambiguate generic 'consumption'/'usage' when electricity unit present vs fuel unit
    if best_role == 'activity_quantity' and unit_lower in ('kwh', 'mwh'):
        best_role = 'electricity_consumption'
        best_label = SEMANTIC_ROLE_DEFINITIONS['electricity_consumption'][0]
        best_score = min(0.95, best_score + 0.15)
        best_reasons.append(f"unit '{unit}' specifies electricity consumption")
    elif best_role == 'activity_quantity' and unit_lower in ('litre', 'gallon'):
        best_role = 'fuel_generic'
        best_label = SEMANTIC_ROLE_DEFINITIONS['fuel_generic'][0]
        best_score = min(0.95, best_score + 0.15)
        best_reasons.append(f"unit '{unit}' specifies liquid fuel")
    elif best_role == 'electricity_consumption' and unit_lower in ('mw', 'kw') and 'demand' not in norm_name:
        best_role = 'power_generation'
        best_label = SEMANTIC_ROLE_DEFINITIONS['power_generation'][0]
        best_reasons.append(f"power unit '{unit}' distinguishes demand/generation from kWh energy")

    if best_score >= 0.75:
        conf_level = 'High'
        needs_confirm = False
    elif best_score >= 0.50:
        conf_level = 'Medium'
        needs_confirm = False
    else:
        conf_level = 'Low'
        needs_confirm = True

    return {
        'semantic_role': best_role,
        'semantic_label': best_label,
        'confidence_score': best_score,
        'confidence_level': conf_level,
        'needs_confirmation': needs_confirm,
        'reasons': best_reasons,
    }


def profile_csv_dataset(
    raw_bytes: bytes,
    filename: str = 'dataset.csv',
    preview_limit: int = 20,
    max_bytes: int | None = None,
) -> dict:
    """Profiles an arbitrary CSV dataset without modifying the original raw data.

    Returns structural metadata, 10-20 preview rows, statistical summaries,
    date ranges, outlier counts, and confidence-scored semantic column identifications.
    """
    validate_uploaded_file_safety(raw_bytes, filename, max_bytes=max_bytes)
    text, encoding, has_bom = decode_csv_bytes(raw_bytes)
    clean_text, comment_lines = extract_metadata_and_header(text)

    if not clean_text.strip():
        raise ValueError("CSV contains no tabular header or data rows.")

    delimiter = detect_delimiter(clean_text)
    reader = csv.reader(io.StringIO(clean_text), delimiter=delimiter)
    all_rows = [row for row in reader if any(str(cell).strip() != '' for cell in row)]

    if len(all_rows) < 1:
        raise ValueError("CSV header row could not be parsed.")

    raw_headers = [str(h).strip() for h in all_rows[0]]
    if len(raw_headers) < 1 or all(h == '' for h in raw_headers):
        raise ValueError("CSV header names are blank or malformed.")

    # Handle duplicate header names deterministically
    seen_headers = {}
    headers = []
    for h in raw_headers:
        base_h = h if h else 'unnamed_col'
        cnt = seen_headers.get(base_h, 0)
        seen_headers[base_h] = cnt + 1
        headers.append(base_h if cnt == 0 else f"{base_h}_{cnt + 1}")

    data_rows = all_rows[1:]
    if len(data_rows) == 0:
        raise ValueError("CSV contains header columns only and zero data rows.")

    col_count = len(headers)
    normalized_rows = []
    malformed_row_count = 0
    for row in data_rows:
        if len(row) != col_count:
            malformed_row_count += 1
        padded = (row + [''] * col_count)[:col_count]
        normalized_rows.append(padded)

    df_raw = pd.DataFrame(normalized_rows, columns=headers)
    duplicate_row_count = int(df_raw.duplicated().sum())

    # First pass: column type inference, missing/unique counts, date & numeric statistics
    per_column = []
    datetime_columns = []
    numerical_columns = []
    categorical_columns = []
    parsed_dates_by_col = {}
    unit_column_samples = []

    for col in headers:
        series_raw = df_raw[col].astype(str).str.strip()
        non_empty = [v for v in series_raw.tolist() if v.lower() not in _MISSING_TOKENS]
        missing_count = len(series_raw) - len(non_empty)
        missing_pct = round((missing_count / max(1, len(series_raw))) * 100.0, 2)
        unique_count = len(set(non_empty))

        norm_col = normalize_header_key(col)
        detected_unit = extract_unit_from_header_or_values(col, non_empty)

        # Fast numeric check first; only run date parsing when column resembles dates/years
        parsed_nums = [_try_parse_numeric(v) for v in non_empty]
        valid_nums = [n for n in parsed_nums if n is not None]
        num_ratio = (len(valid_nums) / len(non_empty)) if non_empty else 0.0

        header_looks_temporal = any(tok in norm_col for tok in ('year', 'date', 'time', 'period', 'month'))
        sample_slice = non_empty[:200]
        might_be_dates = bool(
            sample_slice and (
                header_looks_temporal
                or (num_ratio < 0.8 and sum(1 for v in sample_slice if parse_flexible_datetime(v) is not None) >= max(1, int(0.6 * len(sample_slice))))
            )
        )
        if might_be_dates:
            parsed_dts = [parse_flexible_datetime(v) for v in non_empty]
            valid_dts = [d for d in parsed_dts if d is not None]
            dt_ratio = (len(valid_dts) / len(non_empty)) if non_empty else 0.0
        else:
            valid_dts = []
            dt_ratio = 0.0

        if non_empty and dt_ratio >= 0.8 and not (
            _PLAIN_NUM_RE.match(non_empty[0]) and 'year' not in norm_col
        ):
            inferred_type = 'datetime'
            datetime_columns.append(col)
            parsed_dates_by_col[col] = sorted(valid_dts)
        elif non_empty and num_ratio >= 0.8:
            inferred_type = 'numeric'
            numerical_columns.append(col)
        else:
            inferred_type = 'categorical'
            categorical_columns.append(col)
            if norm_col in ('unit', 'units', 'uom', 'measurement_unit'):
                unit_column_samples.extend(non_empty[:20])

        stats = {}
        if inferred_type == 'numeric' and valid_nums:
            arr = np.array(valid_nums, dtype=float)
            q1 = float(np.percentile(arr, 25))
            q3 = float(np.percentile(arr, 75))
            iqr = q3 - q1
            std_val = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
            if iqr > 0:
                outliers = int(np.sum((arr < q1 - 1.5 * iqr) | (arr > q3 + 1.5 * iqr)))
            elif std_val > 0 and len(arr) >= 4:
                med_val = float(np.median(arr))
                mad = float(np.median(np.abs(arr - med_val)))
                if mad > 0:
                    outliers = int(np.sum(0.6745 * np.abs(arr - med_val) / mad > 3.5))
                else:
                    outliers = int(np.sum(np.abs(arr - float(np.mean(arr))) > 3.0 * std_val))
            else:
                outliers = 0
            stats = {
                'min': round(float(np.min(arr)), 4),
                'max': round(float(np.max(arr)), 4),
                'mean': round(float(np.mean(arr)), 4),
                'median': round(float(np.median(arr)), 4),
                'std': round(float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0, 4),
                'q1': round(q1, 4),
                'q3': round(q3, 4),
                'iqr_outlier_count': outliers,
                'negative_count': int(np.sum(arr < 0)),
                'zero_count': int(np.sum(arr == 0)),
            }
        elif inferred_type == 'datetime' and valid_dts:
            stats = {
                'min_date': min(valid_dts).isoformat(sep=' '),
                'max_date': max(valid_dts).isoformat(sep=' '),
                'interval_hint': _infer_interval_hint(sorted(valid_dts)),
            }
        else:
            top_counts = Counter(non_empty).most_common(5)
            stats = {
                'top_values': [{'value': val, 'count': cnt} for val, cnt in top_counts],
            }

        per_column.append({
            'original_name': col,
            'normalized_name': norm_col,
            'inferred_type': inferred_type,
            'detected_unit': detected_unit,
            'missing_count': missing_count,
            'missing_pct': missing_pct,
            'unique_count': unique_count,
            'sample_values': non_empty[:5],
            'stats': stats,
        })

    # Second pass: semantic identification using sibling unit context
    semantic_mappings = []
    for col_prof in per_column:
        sem = _identify_column_semantics(col_prof, unit_column_samples)
        col_prof['semantic'] = sem
        semantic_mappings.append({
            'column': col_prof['original_name'],
            'normalized_name': col_prof['normalized_name'],
            'inferred_type': col_prof['inferred_type'],
            'detected_unit': col_prof['detected_unit'],
            **sem,
        })

    # Overall date range from primary datetime column
    date_range = {
        'primary_date_column': None,
        'min_date': None,
        'max_date': None,
        'interval_hint': 'unknown',
    }
    if datetime_columns:
        primary_dt_col = datetime_columns[0]
        dts = parsed_dates_by_col.get(primary_dt_col, [])
        if dts:
            date_range = {
                'primary_date_column': primary_dt_col,
                'min_date': dts[0].isoformat(sep=' '),
                'max_date': dts[-1].isoformat(sep=' '),
                'interval_hint': _infer_interval_hint(dts),
            }

    delim_labels = {',': 'comma', ';': 'semicolon', '\t': 'tab', '|': 'pipe'}
    preview_rows = df_raw.head(max(1, min(preview_limit, 50))).to_dict(orient='records')

    total_cells = len(df_raw) * col_count
    total_missing = sum(c['missing_count'] for c in per_column)
    completeness_pct = round((1.0 - (total_missing / max(1, total_cells))) * 100.0, 2)

    return {
        'file_info': {
            'filename': filename,
            'size_bytes': len(raw_bytes),
            'size_human': _format_size_human(len(raw_bytes)),
            'encoding': encoding,
            'has_bom': has_bom,
            'delimiter': delimiter,
            'delimiter_name': delim_labels.get(delimiter, repr(delimiter)),
            'comment_lines': comment_lines,
        },
        'shape': {
            'row_count': len(df_raw),
            'column_count': col_count,
            'duplicate_row_count': duplicate_row_count,
            'malformed_row_count': malformed_row_count,
            'completeness_pct': completeness_pct,
        },
        'headers': headers,
        'numerical_columns': numerical_columns,
        'categorical_columns': categorical_columns,
        'datetime_columns': datetime_columns,
        'date_range': date_range,
        'columns': per_column,
        'semantic_mappings': semantic_mappings,
        'preview_rows': preview_rows,
        'clean_csv_text': clean_text,
    }
