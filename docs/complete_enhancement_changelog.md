# Carbon Ledger — Complete Full-Stack Enhancement & Change Log

This document records **every change made across Phases 1 through 8 plus live browser inspection fixes** in the `carbon-emission-platform` repository — from database schema migrations, security controls, accounting calculations, ML pipelines, and UI/motion components down to minor CSS/HTML bug fixes.

- **Repository Root:** `carbon-emission-platform/`
- **Total Files Touched:** 30 modified tracked files + 8 newly created files (plus this changelog)
- **Live Database Verification (`database.db`):** All pre-existing records preserved cleanly (`74` `emission_records`, `1` `organizations` workspace, `13` active `emission_factors`, `13` historical `emission_factor_versions`)
- **Automated Test Verification (`pytest`):** **155 passed in 89.99s** (0 failed, 0 skipped across 10 test suites)
- **Live Local Server Verification:** Verified on `http://127.0.0.1:5055` via automated browser walkthrough with 0 console/JS errors

---

## Table of Contents
1. [Phase 1 — Repository Audit & Implementation Architecture](#phase-1--repository-audit--implementation-architecture)
2. [Phase 2 — Scientific Carbon Accounting Engine & Scope 1/2/3](#phase-2--scientific-carbon-accounting-engine--scope-123)
3. [Phase 3 — Premium Climate-Tech SaaS UI/UX & Motion Design](#phase-3--premium-climate-tech-saas-uiux--motion-design)
4. [Phase 4 — Activity Management, CSV Preview & Emission Factor Registry UI](#phase-4--activity-management-csv-preview--emission-factor-registry-ui)
5. [Phase 5 — Multi-Horizon Forecasting Lab, Persistent Anomaly Review, Recommendations & Net-Zero Scenario Comparison](#phase-5--multi-horizon-forecasting-lab-persistent-anomaly-review-recommendations--net-zero-scenario-comparison)
6. [Phase 6 — Enhanced Sustainability PDF & Provenance CSV Exports](#phase-6--enhanced-sustainability-pdf--provenance-csv-exports)
7. [Phase 7 — Multi-Organization Foundation, RBAC, Audit Logs, CSRF & Backup Exports](#phase-7--multi-organization-foundation-rbac-audit-logs-csrf--backup-exports)
8. [Phase 8 — Readiness Probe, Security Headers, Documentation Sync & Final Smoke Checks](#phase-8--readiness-probe-security-headers-documentation-sync--final-smoke-checks)
9. [Post-Phase Live Browser QA Fixes](#post-phase-live-browser-qa-fixes)
10. [Complete File-by-File Inventory](#complete-file-by-file-inventory)

---

## Phase 1 — Repository Audit & Implementation Architecture

Before modifying code, a full read-only audit of the existing Flask + SQLite3 application (`app.py`, `models/database.py`, `services/*`, `templates/*`, `static/*`, `data/*`, `tests/*`, and live `database.db`) identified concrete gaps:
- Preserved stack: Python 3.14, Flask 3.1.3, SQLite3, Pandas, NumPy, Scikit-learn, Bootstrap 5.3.3, Chart.js 4.4.4, ReportLab, Pytest.
- Identified missing Scope 2 thermal (`district_heat`), Scope 1 owned fleet (`fleet_car_*`), and Scope 3 waste factors (`waste_landfill`, `waste_combustion`).
- Identified unauthenticated JSON API endpoints (`/api/monthly-emissions`, `/api/category-emissions`, `/api/inventory-summary`, `/api/anomalies`), broken `stats['scopes']` reference in `/api/inventory-summary`, user-unscoped duplicate checks, light editorial styling without a collapsible SaaS sidebar, non-persistent anomaly review state, fixed 3-month forecast horizons without prediction intervals, and missing multi-org RBAC / CSRF / audit logging.
- Preserved all 74 existing `emission_records` (`80,053.356 kg CO2e`) and seeded Demo User (`id = 1`).

---

## Phase 2 — Scientific Carbon Accounting Engine & Scope 1/2/3

### 1. Emission Factor Registry Expansion (`data/emission_factors.json`, `data/emission_factors.csv`)
Expanded from **8** to **13** documented, source-backed factors adding metadata keys `group`, `boundary`, `effective_date`:
- **Scope 1 (Direct Fuels & Owned Fleet):**
  - `petrol` (`2.31 kg CO2e/litre`, IPCC 2006 Vol 2 Ch 3, `group: fuel`)
  - `diesel` (`2.68 kg CO2e/litre`, IPCC 2006 Vol 2 Ch 3, `group: fuel`)
  - **`fleet_car_petrol` (NEW):** `0.192 kg CO2e/vehicle-km` (UK DEFRA/DESNZ 2023, `group: transportation`, Scope 1 owned/leased fleet)
  - **`fleet_car_diesel` (NEW):** `0.171 kg CO2e/vehicle-km` (UK DEFRA/DESNZ 2023, `group: transportation`, Scope 1 owned/leased fleet)
- **Scope 2 (Purchased Energy):**
  - `electricity` (`0.716 kg CO2e/kWh`, CEA India CO2 Baseline Database v19.0 Dec 2023 Table 1, `effective_date: 2023-12-01`)
  - **`district_heat` (NEW):** `0.17965 kg CO2e/kWh` (UK DEFRA/DESNZ 2023 District heat & steam, `group: thermal`)
- **Scope 3 (Value Chain Mobility & Solid Waste):**
  - `transport_car_petrol` (`0.192`), `transport_car_diesel` (`0.171`), `transport_bus` (`0.089`), `transport_train` (`0.041`), `transport_motorcycle` (`0.113`)
  - **`waste_landfill` (NEW):** `0.5203 kg CO2e/kg` (UK DEFRA/DESNZ 2023 Category 5 Waste, `group: waste`)
  - **`waste_combustion` (NEW):** `0.0213 kg CO2e/kg` (UK DEFRA/DESNZ 2023 Category 5 Waste EfW, `group: waste`)
- Synced all 13 rows and 14 columns (`category,name,factor,unit,factor_unit,scope,group,boundary,source,region,year,effective_date,version,status`) in `data/emission_factors.csv`.

### 2. Calculation Engine & Unit Compatibility (`services/factor_registry.py`, `services/emission_calculator.py`)
- Added `ALLOWED_SCOPES = ('Scope 1', 'Scope 2', 'Scope 3')` and `DATA_QUALITY_TIERS = ('Measured', 'Estimated', 'Synthetic Demo')`.
- Extended `UNIT_COMPATIBILITY` and `normalize_unit_conversion()` to handle:
  - `district_heat` (`kWh`, `MWh -> ×1000 kWh`)
  - `fleet_car_petrol` / `fleet_car_diesel` (`km`, `vkm`, `miles -> ×1.60934 km`)
  - `waste_landfill` / `waste_combustion` (`kg`, `tonne/t -> ×1000 kg`)
  - Incompatible unit rejection raising `ValueError`.
- Added `resolve_activity_scope(category, boundary_override=None)` supporting operational control overrides (`owned_fleet` -> Scope 1, `commuting`/`business_travel` -> Scope 3, `purchased_energy` -> Scope 2).
- Added `classify_data_quality(data_source, is_demo=0)` returning `Measured`, `Estimated`, or `Synthetic Demo`.
- Extended `get_category_display_group(category)` to return `'thermal'` and `'waste'` cleanly via registry metadata.
- Updated `calculate_emission(...)` to accept `data_source`, `is_demo`, `boundary_override`, and return `scope`, `boundary`, `group`, `normalized_activity`, `calc_unit`, `factor_unit`, `region`, `year`, `effective_date`, `data_quality`, and human-readable `methodology_formula`.
- Updated `get_available_categories()` to expose `group`, `boundary`, `factor`, and `factor_unit` to templates.

### 3. Validation & Aggregation (`services/data_validation.py`, `services/aggregation.py`)
- Updated `validate_activity_entry(...)` and `validate_csv_content(...)` to pass `user_id` into `check_duplicate_record(date_val, category, activity_val, user_id=user_id)` so duplicate detection never leaks across users, and return resolved `data_quality`.
- Expanded `aggregate_emissions(records)` with:
  - `groups`: added `'waste'` and `'thermal'` buckets alongside `'electricity'`, `'fuel'`, `'transportation'`, `'other'`
  - `scope_percentages`: exact percentage shares for `Scope 1`, `Scope 2`, `Scope 3`
  - `data_quality_totals` & `data_quality_counts`: CO2e sums and record counts across `Measured`, `Estimated`, `Synthetic Demo`
  - `monthly_series`: added `'waste_kg'` and `'thermal_kg'` per month.

### 4. Database Schema Migrations & Factor Versioning (`models/database.py`)
- Guarded `ALTER TABLE` migrations on `emission_records` adding: `scope`, `factor_unit`, `region`, `factor_year`, `data_quality`, `methodology_note`.
- Guarded `ALTER TABLE` migrations on `emission_factors` adding: `group_name`, `boundary`, `effective_date`.
- Created new table `emission_factor_versions` (`UNIQUE(category, version)`) and seeded all 13 catalog snapshots + added `get_factor_versions(category=None)` and `record_factor_version(category, factor_dict, is_active=1)`.
- Added safe SQL backfill inside `init_db()` populating blank `scope`, `factor_unit`, `region`, `factor_year`, `factor_source`, `factor_version`, and `data_quality` on pre-existing rows without altering values.
- Extended `insert_emission_record`, `update_emission_record`, `load_demo_data`, and `check_duplicate_record` (scoped by `user_id`) + added `scope` and `data_quality` filters to `get_all_emissions()`.

### 5. Route Hardening & UI Form Controls (`app.py`, `templates/add_data.html`)
- Added `@login_required` to `/api/emissions`, `/api/inventory-summary`, `/api/anomalies`, `/api/monthly-emissions`, `/api/category-emissions`, `/api/load-demo-data`, `/api/clear-demo-data`.
- Fixed `NameError`/`KeyError` bug in `/api/inventory-summary` (switched to `aggregate_emissions(records)` returning real Scope 1/2/3 totals, `scope_percentages`, and `data_quality_*`).
- Updated `/add-data`, `/edit-data/<id>`, `/upload-csv` to compute & persist all accounting metadata including `boundary_override` support.
- Added Organizational Control Boundary `<select name="boundary_override">` and live `#preview-formula-val` display to `templates/add_data.html`.

### 6. Phase 2 Tests (`tests/test_accounting_phase2.py`)
- **13 tests** validating waste/thermal/fleet calculations, unit conversions, incompatible unit rejections, scope boundary overrides, formula generation, data quality classification, factor version seeding/updates, DB persistence/filtering, user-isolated duplicate detection, and JSON API auth/filters.

---

## Phase 3 — Premium Climate-Tech SaaS UI/UX & Motion Design

### 1. Climate-Tech Design System (`static/css/style.css`)
- Replaced legacy light theme variables with Charcoal + Emerald SaaS tokens:
  - Sidebar/Hero dark surfaces: `--cl-charcoal-deep: #0b1215`, `--cl-charcoal: #111b21`
  - Emerald/Forest accents: `--cl-emerald: #059669`, `--cl-emerald-bright: #10b981`, `--cl-forest: #064e3b`, `--cl-emerald-soft: #ecfdf5`
  - Canvas & Cards: `--cl-canvas: #f4f7f6`, `--cl-surface: #ffffff`, `--cl-border: #e2e8f0`
  - Typography: `Plus Jakarta Sans` headings, `Inter` body, `JetBrains Mono` monospace numerals (`tabular-nums`)
  - Backwards-compatible CSS custom property aliases (`--un-blue`, `--navy-primary`, `--teal-accent`) preserved so existing widgets keep styling consistency.
- Added styles for `.cl-shell`, collapsible `.cl-sidebar` (`264px` -> `76px`), `.cl-topbar`, `.cl-workspace-main`, `.cl-ambient-grid` background grid overlay, `.cl-skeleton` shimmer loader, `.cl-page-enter`, `.cl-stagger` staggered animations, Scope badges (`.badge-scope-1/2/3`), `.kpi-card` hover elevation, toast notifications, and `@media (prefers-reduced-motion: reduce)` disabling animations/transforms completely.

### 2. Dual-Chrome Layout Shell (`templates/base.html`)
- Switched dynamically between **Public Chrome** (top dark navbar + footer for `/`, `/login`, `/register`, `/forgot-password`, `/reset-password`) and **Workspace App Shell** (for authenticated routes).
- Built the **9-Item Collapsible Sidebar** under *Platform Modules*:
  1. Dashboard (`/dashboard`)
  2. Activity Records (`/history`)
  3. Emission Factor Registry (`/emission-factors`)
  4. Forecasting Lab (`/forecasting`)
  5. Anomaly Detection (`/anomalies`)
  6. Recommendations (`/recommendations`)
  7. Net-Zero Planner (`/net-zero`)
  8. Sustainability Reports (`/reports`)
  9. Settings (`/profile` / `/settings`)
- Plus Documentation links (`Methodology`, `Overview Page`), sidebar user pill footer, mobile toggle/backdrop (`#mobileSidebarToggle`, `#sidebarBackdrop`), and `#clToastContainer`.

### 3. Dedicated Anomaly Screening View (`app.py`, `templates/anomalies.html`)
- Added `@app.route('/anomalies')` (`@login_required`) in `app.py` and created `templates/anomalies.html` displaying Isolation Forest disclaimer banner, 3 KPI cards (Records Screened, Items Flagged, Model Spec), insufficient-data empty state, and flagged audit investigation table with links to inspect/edit records.

### 4. Upgraded Dashboard (`app.py`, `templates/dashboard.html`) & Public Overview (`templates/index.html`)
- Enriched `/dashboard` context with `scope_1_emissions`, `scope_2_emissions`, `scope_3_emissions`, `scope_percentages`, `data_quality_counts`, `date_range`, `top_recommendations`, `forecast_preview`, and `anomaly_count`.
- Upgraded `templates/dashboard.html` to 5 animated KPI cards (`data-count-to` counters), 4 Chart.js canvases with `.cl-skeleton` placeholders (`monthlyChart`, `categoryChart`, `scopeChart`, `dashboardForecastChart`), Reporting Period & Data Quality card, Top Recommendations preview card, and Recent Activities table.
- Updated `templates/index.html` dark hero, 3-step SaaS pillars, and fixed demo dataset copy (`18 records` in one-click DB seed vs `72 records` in `data/sample_activities.csv`).

### 5. Hardware-Friendly JS Motion & Chart Engine (`static/js/dashboard.js`)
- Implemented `localStorage` collapsible sidebar persistence (`cl_sidebar_collapsed`) and mobile drawer toggle.
- Implemented `requestAnimationFrame` KPI number counters honoring `window.matchMedia('(prefers-reduced-motion: reduce)')`.
- Implemented `window.showCarbonToast(message, variant)` Bootstrap toast helper.
- Upgraded `/api/calculate` live preview handler (`updateLiveCalculation`) with `AbortController`, `boundary_override`, `data_source`, and `#preview-formula-val`.
- Added Chart.js initialization for `categoryChart`, `monthlyChart`, `scopeChart`, and `dashboardForecastChart` with automatic skeleton removal and `pagehide` cleanup (cancelling animation frames, destroying charts, and aborting listeners/fetches cleanly).

### 6. Phase 3 Tests (`tests/test_ui_phase3.py`)
- **5 tests** verifying all 9 sidebar navigation items across workspace pages, `/anomalies` auth enforcement, public/auth layout isolation, dashboard KPIs/charts/data-quality rendering, and `@media (prefers-reduced-motion: reduce)` CSS/JS compliance.

---

## Phase 4 — Activity Management, CSV Preview & Emission Factor Registry UI

### 1. Activity Search, Quality Filter, Pagination & New-Row Highlighting (`models/database.py`, `app.py`, `templates/history.html`)
- Added `search_query` parameter to `get_all_emissions(...)` filtering `category`, `notes`, `data_source`, `date`, `scope`, and `factor_source` using parameterized case-insensitive `LIKE`.
- Updated `/history` (`/activities`) route to support:
  - Keyword search (`?q=`)
  - `data_quality` filter (`Measured`, `Estimated`, `Synthetic Demo`)
  - Server-side pagination (`15` records per page, clamping `page` bounds) while calculating `total_co2e`, `total_tonnes`, and `anomaly_report` over the complete filtered recordset
  - Query-string preserved pagination bar in `templates/history.html`
  - `?highlight=<id>` and `?highlights=<id1,id2,...>` parameters passed on redirect from `/add-data`, `/edit-data/<id>`, and `/upload-csv` -> renders `.cl-row-highlight` animation + `New` badge + inline `methodology_note` formula under CO2e.

### 2. Interactive CSV Validation Preview & Genuine XHR Progress (`app.py`, `templates/history.html`, `static/js/dashboard.js`)
- Added `POST /api/preview-csv` (`@login_required`) returning JSON `{valid_count, error_count, warning_count, total_preview_co2e, errors, warnings, rows, truncated}` without writing to SQLite.
- Added CSV validation & preview UI (`#clCsvPreviewBtn`, `#clCsvPreviewPanel`, `#clCsvErrorsBox`, `#clCsvWarningsBox`, `#clCsvPreviewTableWrap`, `#clCsvConfirmBtn`, `#clCsvProgressWrap`, `#clCsvProgressBar`) using DOM `textContent` construction (XSS-safe) and real `XMLHttpRequest.upload.onprogress` byte percentages (with JSON response support on `POST /upload-csv` when `X-Requested-With: XMLHttpRequest` is set, keeping standard form POST redirects 100% compatible).

### 3. Add & Edit Form Parity (`templates/add_data.html`, `templates/edit_data.html`)
- Added `data-loading-form` feedback on submit for both templates.
- Added Operational Control Boundary (`boundary_override`) selector and live `#preview-formula-val` box to `templates/edit_data.html`.

### 4. Searchable & Expandable Emission Factor Registry (`app.py`, `templates/emission_factors.html`, `static/js/dashboard.js`, `static/css/style.css`)
- Grouped `factor_versions` by category (`versions_by_cat`) and passed unique `groups` in `/emission-factors`.
- Built client-side filter bar (`#clFactorSearch`, `[data-scope-filter]` pills for `All`/`Scope 1`/`Scope 2`/`Scope 3`, and `#clFactorGroupFilter`) dynamically updating visible factor count (`#clFactorCountBadge`).
- Added expandable `.cl-factor-detail-row` panels per factor displaying `CO2e (kg) = Activity × Factor`, boundary rules, notes, reference link, and factor-specific version rows, plus a full **Historical Emission Factor Version Log** table below.
- Added `.cl-row-highlight`, `.cl-progress-track/.cl-progress-fill`, `.cl-filter-pill`, `.cl-factor-detail-row/.cl-factor-detail-card` CSS rules in `static/css/style.css`.

### 5. Phase 4 Tests (`tests/test_data_phase4.py`)
- **5 tests** verifying `/api/preview-csv` auth/extension/validation/no-DB-write, XHR `/upload-csv` JSON redirect + DB persistence, `/history` search/quality/pagination/highlight, `/emission-factors` search/scope/group/detail/version UI, and `/edit-data/<id>` boundary controls.

---

## Phase 5 — Multi-Horizon Forecasting Lab, Persistent Anomaly Review, Recommendations & Net-Zero Scenario Comparison

### 1. Multi-Horizon Forecasting & 95% Prediction Intervals (`services/forecasting.py`, `app.py`, `templates/prediction.html`)
- Updated `run_forecasting_experiment(records, dataset_type='Historical Records', test_months=3, horizon=3)` and `/forecasting` (`/prediction`) to support selectable `?horizon=3|6|12`.
- Calculated out-of-sample rolling residual dispersion (`residual_std`, `has_uncertainty_interval = len >= 3 and std > 0`) and generated widening 95% empirical prediction intervals (`lower_95`, `upper_95` scaled by `1.96 * residual_std * sqrt(step)`) when statistically justified.
- Added `performance_explanation` comparing the winning model's chronological RMSE improvement against the Naive Persistence baseline.
- Upgraded `templates/prediction.html` with **3 Mo / 6 Mo / 12 Mo Horizon** selector buttons, Chronological Validation Summary banner, Chart.js shaded **95% Prediction Interval** envelope, and `95% PI` ranges on forecast cards.

### 2. Persistent Anomaly Audit Review Workflow (`models/database.py`, `services/anomaly_detector.py`, `app.py`, `templates/anomalies.html`)
- Created `anomaly_reviews` SQLite table (`UNIQUE(user_id, record_id)`) with statuses `'Open'`, `'Verified Normal'`, `'Confirmed Error'`, `'Dismissed'` and `auditor_note` + `reviewed_at`.
- Added `upsert_anomaly_review()` and `get_anomaly_reviews_map()`.
- Extended `detect_activity_anomalies(records, contamination=0.08, reviews_map=None)` to attach `review_status`, `auditor_note`, `reviewed_at` per flagged record and aggregate `open_count` / `resolved_count`.
- Added `POST /anomalies/review/<int:record_id>` (with ownership verification) and updated `templates/anomalies.html` with Open/Reviewed counters, status filter pills, and inline auditor decision forms.

### 3. Cross-Scope Recommendation Engine (`services/recommendation_engine.py`, `templates/recommendations.html`)
- Updated category grouping in `generate_recommendations()` to cover:
  - `'electricity'`: `electricity` + `district_heat` (`scope_label: Scope 2`)
  - `'fuel'`: `petrol`, `diesel`, `fleet_car_petrol`, `fleet_car_diesel` (`scope_label: Scope 1`)
  - `'transportation'`: `transport_*` (`scope_label: Scope 3`)
  - **`'waste'` (NEW):** `waste_landfill`, `waste_combustion` (`scope_label: Scope 3`, circular diversion/composting/recycling milestones & tips)
- Updated `templates/recommendations.html` to display `scope_label` badges and direct **Model reduction lever in Net-Zero Planner** links.

### 4. Net-Zero Scenario Engine with Waste Diversion & Comparison Chart (`models/database.py`, `services/scenario_engine.py`, `app.py`, `templates/net_zero.html`, `static/js/dashboard.js`)
- Added guarded column `waste_reduction_pct REAL NOT NULL DEFAULT 0.0` to `scenarios` and updated `insert_scenario(..., waste_pct=0.0)`.
- Extended `simulate_decarbonization_scenario(..., waste_reduction_pct=0.0)` and `breakdown['waste']`.
- Updated `/net-zero` & `/api/simulate-scenario` to categorize electricity/heat (`electricity`), fuel/fleet (`fuel`), commuting (`transportation`), and waste (`waste`) accurately.
- Added `#sim-waste-slider` + `#save-sim-waste`, Waste `%` column in Saved Scenarios table, **Saved Decarbonization Scenarios Comparison** Chart.js bar chart (`#scenarioComparisonChart`), and consolidated all live slider fetch logic + trajectory chart updates into `static/js/dashboard.js` (removing duplicate JS calculation code from `templates/net_zero.html`).

### 5. Phase 5 Tests (`tests/test_analytics_phase5.py`)
- **4 tests** verifying 6/12-month forecast horizons & prediction intervals, persistent `/anomalies/review/<id>` DB/API workflow, waste/fleet/heat recommendations, and waste scenario simulation + comparison chart rendering.

---

## Phase 6 — Enhanced Sustainability PDF & Provenance CSV Exports

### 1. Publication-Grade ReportLab PDF (`services/report_generator.py`, `app.py`)
- Updated ReportLab palette to Charcoal (`#0b1215`) + Emerald (`#059669`).
- Fixed empty-inventory `NoneType` subscript crash on `highest_category` (`agg.get('highest_category') or 'None'`).
- Replaced Executive KPI strip with explicit **Total Inventory**, **Scope 1 (Direct)**, **Scope 2 (Energy)**, and **Scope 3 (Value Chain)** cards including percentage shares.
- Added **Data Quality Provenance Table** (`Measured`, `Estimated`, `Synthetic Demo` record counts and CO2e totals).
- Expanded **Emission Factor Registry & Traceability** table to show all documented factors rather than slicing to 6 rows.
- Added **Saved Decarbonization Scenarios** comparison table (Levers `E/F/T/W %`, projected emissions, savings, remaining gap).
- Added **Section 6: Statistical Anomaly Screening & Auditor Verification** table showing screened counts, open/reviewed tallies, and auditor verification notes.
- Wired `/reports` and `/reports/download-pdf` in `app.py` to pass actual signed-in `organisation_name`, `email`, and persistent `anomaly_report`.

### 2. Full-Provenance CSV Exports, Template & Web Preview (`services/report_generator.py`, `templates/reports.html`)
- Extended `generate_csv_records_export()` appending `Scope`, `Data_Quality`, `Region`, `Methodology_Formula` after `Notes` (keeping legacy prefix columns intact).
- Extended `generate_csv_monthly_summary()` appending `Waste_kg`, `Thermal_kg` after `Other_kg`.
- Added `fleet_car_petrol` and `waste_landfill` sample rows to `generate_csv_template()`.
- Upgraded `templates/reports.html` web preview to display organization name, Scope `%` shares, Data Quality counts, Saved Scenarios table, and Anomaly Screening status.

### 3. Phase 6 Tests (`tests/test_reports_phase6.py`)
- **3 tests** validating enhanced PDF generation with Scopes/quality/scenarios/anomalies, web `/reports` preview content, and full-provenance CSV/template exports.

---

## Phase 7 — Multi-Organization Foundation, RBAC, Audit Logs, CSRF & Backup Exports

### 1. Multi-Organization Workspaces & Audit Logs (`models/database.py`)
- Created `organizations` table (`id, name, org_type, country, sector, reporting_period, created_at`) and seeded Organization `#1` (`Green Horizon Institute`).
- Created `audit_logs` table (`id, organization_id, user_id, actor_email, action, resource_type, resource_id, details, ip_address, created_at`).
- Added guarded columns `role TEXT DEFAULT 'admin'` and `organization_id INTEGER DEFAULT 1` to `users`.
- Updated `create_user(..., role='admin', organization_id=None)` to auto-provision isolated `organizations` workspaces when creating new organizations.
- Added `get_organization_by_id()`, `get_organization_members()`, `update_user_role()`, `log_audit_event()`, `get_audit_logs()`, and `export_organization_backup()` (sanitized JSON excluding `password_hash`).

### 2. Per-Session Timing-Safe CSRF & Role-Based Access Control (`services/auth.py`, `app.py`, `templates/base.html`, `static/js/dashboard.js`)
- Implemented `get_or_create_csrf_token()` (`secrets.token_urlsafe(32)`) and `validate_csrf_token()` (`hmac.compare_digest`) in `services/auth.py`, plus `app.jinja_env.globals['csrf_token']`.
- Added `@app.before_request` `enforce_csrf_protection()` in `app.py` enforcing CSRF tokens on `POST`/`PUT`/`PATCH`/`DELETE` when `not TESTING` or `ENFORCE_CSRF=True`.
- Added `<meta name="csrf-token">` in `templates/base.html` and global POST form / `fetch` / `XMLHttpRequest` CSRF token injection in `static/js/dashboard.js`.
- Implemented `@role_required(*allowed_roles)` (`'admin'`, `'analyst'`, `'viewer'`) in `services/auth.py` and applied it across routes:
  - `'admin', 'analyst'`: `/add-data`, `/edit-data/<id>`, `/delete-data/<id>`, `/upload-csv`, `/anomalies/review/<record_id>`
  - `'admin'`: `/clear-all-data`, `/api/clear-all-data`, `/settings/backup`, and member/role management (`invite_member`, `update_role`).

### 3. Settings Workspace, RBAC UI, Audit Trail & Backups (`app.py`, `templates/profile.html`, `templates/base.html`)
- Added `/settings` route alias alongside `/profile` (both active in sidebar).
- Upgraded `templates/profile.html` with RBAC role & workspace ID badges, **Workspace Access Control (RBAC)** member table + role editor + member invite form, **Audit Trail** viewer table, and **Export Workspace Backup (JSON)** (`/settings/backup`) button.
- Added `_audit(...)` helper in `app.py` recording `ACTIVITY_CREATED`, `ACTIVITY_UPDATED`, `ACTIVITY_DELETED`, `CSV_IMPORTED`, `RECORDS_CLEARED`, `ANOMALY_REVIEWED`, `PROFILE_UPDATED`, `PASSWORD_CHANGED`, `MEMBER_ADDED`, `USER_ROLE_UPDATED`, and `BACKUP_EXPORTED`.

### 4. Phase 7 Tests (`tests/test_governance_phase7.py`)
- **4 tests** validating isolated multi-org provisioning + `/settings`, `viewer` / `analyst` / `admin` RBAC enforcement (`403` vs `200`/`302`), member invite + role change + JSON backup sanitization + audit logs, and strict `ENFORCE_CSRF=True` rejection/acceptance.

---

## Phase 8 — Readiness Probe, Security Headers, Documentation Sync & Final Smoke Checks

### 1. Health Endpoint, Security Headers & 404 Handler (`app.py`)
- Added `@app.route('/health', methods=['GET'])` returning JSON readiness status and loaded factor count (`13`).
- Added `@app.after_request` `add_security_headers()` setting `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, and `Referrer-Policy: strict-origin-when-cross-origin`.
- Added `@app.errorhandler(404)` returning JSON `404` for `/api/*` endpoints and safe redirects for HTML paths.

### 2. Documentation Alignment (`README.md`, `templates/methodology.html`)
- Updated `templates/methodology.html` Scope 1/2/3 definitions and sidebar standards to include `fleet_car_*`, `district_heat`, and `waste_*` factors plus platform version (`v3.0 Climate-Tech SaaS Edition`).
- Updated `README.md` architecture, visual palette documentation, 13-factor inventory, workflow descriptions, and `tests/` directory listing (`test_accounting_phase2.py` through `test_final_phase8.py`).

### 3. Phase 8 Tests (`tests/test_final_phase8.py`)
- **3 tests** verifying `/health`, HTTP security headers, `/api/` & HTML `404` behavior, `/favicon.ico` + missing static asset responses, and `200 OK` route sweep across all 17 primary application endpoints.

---

## Post-Phase Live Browser QA Fixes

After starting the live application on `http://127.0.0.1:5055` (chosen because port `5000` threw Windows `WinError 10013` socket permission restriction), an interactive headless browser check across all pages uncovered 4 visual/UX bugs that were immediately resolved and re-verified:

1. **Fixed Recurring `"Requested page could not be found."` Flash Banner (`app.py`, `templates/base.html`, `tests/test_final_phase8.py`):**
   - *Cause:* Browser requests to `/favicon.ico` hit the generic `@app.errorhandler(404)`, queueing a warning flash into the session on every page navigation.
   - *Fix:* Added `@app.route('/favicon.ico')` serving an inline emerald leaf SVG (`200 OK`, `image/svg+xml`), added `<link rel="icon" type="image/svg+xml" href="/favicon.ico">` to `templates/base.html`, and excluded static asset paths (`.ico`, `.png`, `.css`, `.js`, `.map`, `.woff2`, `/.well-known/`) from triggering session flash warnings in `@app.errorhandler(404)`.
2. **Removed Navbar-to-Hero Gap on Public Pages (`templates/base.html`):**
   - *Cause:* Empty `.cl-flash-region` wrappers carried unconditional `mt-3` / `pt-3` padding even when zero flash messages existed.
   - *Fix:* Moved both flash `div` wrappers inside `{% if messages %}` guards so `.hero-editorial` connects flush to the dark navbar (`gapPx: 0.34`).
3. **Fixed Scope Filter Pill Wrapping (`templates/emission_factors.html`):**
   - *Cause:* `Scope 3` pill wrapped onto a second line around medium tablet/container widths.
   - *Fix:* Switched grid columns to `col-lg-4` / `col-lg-5` / `col-lg-3` and added `text-nowrap` to `.cl-filter-pill` buttons.
4. **Added `Escape` Key Close for Mobile Sidebar Drawer (`static/js/dashboard.js`):**
   - *Fix:* Added `keydown` listener (`{ signal }`) closing `.mobile-sidebar-open` on `Escape`.

---

## Complete File-by-File Inventory

### Modified Files (30)
| File | Summary of Changes |
| :--- | :--- |
| `README.md` | Updated UI theme docs, 13-factor inventory, RBAC/CSRF/backup features, test suite list |
| `app.py` | Added `/anomalies`, `/anomalies/review/<id>`, `/api/preview-csv`, `/settings`, `/settings/backup`, `/health`, `/favicon.ico`; RBAC, CSRF hook, security headers, 404 handler, audit logging, multi-horizon forecasting, org report metadata |
| `data/emission_factors.csv` | Expanded from 8 to 13 factors with `group`, `boundary`, `effective_date` columns |
| `data/emission_factors.json` | Expanded from 8 to 13 factors (`district_heat`, `fleet_car_petrol`, `fleet_car_diesel`, `waste_landfill`, `waste_combustion`) + version/boundary metadata |
| `models/database.py` | Added `emission_factor_versions`, `anomaly_reviews`, `organizations`, `audit_logs` tables; guarded `ALTER TABLE` columns across `emission_records`, `emission_factors`, `scenarios`, `users`; added search/scope/quality filters, RBAC/audit/backup helpers |
| `services/aggregation.py` | Added `waste` & `thermal` groups, `scope_percentages`, `data_quality_totals` & `data_quality_counts` |
| `services/anomaly_detector.py` | Integrated `reviews_map` review state merging (`open_count`, `resolved_count`) |
| `services/auth.py` | Added `get_or_create_csrf_token()`, `validate_csrf_token()`, and `@role_required` RBAC decorator |
| `services/data_validation.py` | User-scoped duplicate detection (`user_id`) and `data_quality` classification in entry & CSV validation |
| `services/emission_calculator.py` | Boundary-aware scope assignment, unit conversion propagation, `methodology_formula`, `data_quality` outputs |
| `services/factor_registry.py` | Added `UNIT_COMPATIBILITY`, `normalize_unit_conversion()`, `resolve_activity_scope()`, `classify_data_quality()` |
| `services/forecasting.py` | Selectable `horizon` (3/6/12), empirical 95% prediction intervals (`lower_95`, `upper_95`), `performance_explanation` |
| `services/recommendation_engine.py` | Added `waste`, `fleet_car_*`, `district_heat` grouping, waste abatement tips/actions, and `scope_label` |
| `services/report_generator.py` | Charcoal+Emerald ReportLab branding, Scope 1/2/3 KPIs, Data Quality table, full 13-factor appendix, scenarios & anomaly tables, `None` safeguard, extended CSV columns & template |
| `services/scenario_engine.py` | Added `waste_reduction_pct` simulation parameter and `'waste'` baseline breakdown |
| `static/css/style.css` | Complete Climate-Tech Charcoal & Emerald design system, sidebar shell, skeleton loaders, row highlights, filter pills, progress bars, strict `prefers-reduced-motion` |
| `static/js/dashboard.js` | Sidebar state + `Escape` close, `requestAnimationFrame` KPI counters, 4 dashboard charts, toast helper, CSV preview + real XHR upload progress, factor search/filter/toggles, unified 4-slider scenario simulator, global CSRF injection, `pagehide` cleanup |
| `templates/add_data.html` | Added `boundary_override` selector, `#preview-formula-val`, `data-loading-form` |
| `templates/base.html` | Dual public/9-item sidebar shell, `<meta name="csrf-token">`, `/favicon.ico` link, conditional `.cl-flash-region`, toast container |
| `templates/dashboard.html` | 5 animated KPI cards (Scopes 1-3 + Net-Zero), 4 Chart.js canvases with skeletons, Data Quality & Recommendations preview cards |
| `templates/edit_data.html` | Added `boundary_override`, `#preview-formula-val`, `data-loading-form` |
| `templates/emission_factors.html` | Live search, `text-nowrap` Scope filter pills, group select, expandable detail rows, Historical Version Log table |
| `templates/history.html` | CSV validation preview & XHR progress bar, keyword search (`q`), `data_quality` filter, 15/page pagination, `.cl-row-highlight` + formula provenance |
| `templates/index.html` | Dark hero, Climate-Tech pillars, accurate 18-record demo copy |
| `templates/methodology.html` | Updated Scope 1/2/3 rules for fleet, district heat, waste & v3.0 architecture details |
| `templates/net_zero.html` | Circular waste slider, `scenarioComparisonChart`, removed duplicate inline slider JS |
| `templates/prediction.html` | 3/6/12-month horizon buttons, Validation Summary card, 95% PI chart band & card intervals |
| `templates/profile.html` | RBAC role/workspace badges, team RBAC management table + invite form, audit log viewer, JSON backup export |
| `templates/recommendations.html` | Scope badges (`scope_label`) & Net-Zero Planner action links |
| `templates/reports.html` | Org header, Scope % shares, Data Quality tier counts, scenarios table & anomaly status preview |

### Newly Created Files (9)
| File | Purpose |
| :--- | :--- |
| `templates/anomalies.html` | Dedicated Anomaly Detection & Persistent Auditor Review UI |
| `tests/test_accounting_phase2.py` | 13 Phase 2 accounting, scope, quality & version tests |
| `tests/test_ui_phase3.py` | 5 Phase 3 sidebar, `/anomalies`, dashboard & reduced-motion tests |
| `tests/test_data_phase4.py` | 5 Phase 4 CSV preview, XHR upload, search, pagination & factor UI tests |
| `tests/test_analytics_phase5.py` | 4 Phase 5 multi-horizon, persistent review, waste recommendations & scenario tests |
| `tests/test_reports_phase6.py` | 3 Phase 6 ReportLab PDF, `/reports` preview & CSV export tests |
| `tests/test_governance_phase7.py` | 4 Phase 7 multi-org, RBAC, audit logs, CSRF & JSON backup tests |
| `tests/test_final_phase8.py` | 3 Phase 8 `/health`, `/favicon.ico`, security headers, 404 & 17-route sweep tests |
| `docs/complete_enhancement_changelog.md` | This comprehensive changelog file |
