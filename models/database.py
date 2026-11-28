import sqlite3
import os
import json
from services.auth import hash_password

def get_db_path():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'database.db')

def get_db():
    conn = sqlite3.connect(get_db_path(), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000;")
    except sqlite3.OperationalError:
        pass
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    
    # 1. Users Table with Authentication & Organisation Profile Fields
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT,
        role TEXT DEFAULT 'admin',
        organization_id INTEGER DEFAULT 1,
        organisation_name TEXT DEFAULT '',
        organisation_type TEXT DEFAULT '',
        country TEXT DEFAULT '',
        sector TEXT DEFAULT '',
        org_size TEXT DEFAULT '',
        reporting_period TEXT DEFAULT '',
        electricity_source TEXT DEFAULT '',
        is_active INTEGER DEFAULT 1,
        last_login TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    ''')

    # Safe Schema Migration for users table
    cursor.execute("PRAGMA table_info(users)")
    existing_user_cols = [row[1] for row in cursor.fetchall()]
    user_migration_cols = [
        ('password_hash', "TEXT DEFAULT ''"),
        ('role', "TEXT DEFAULT 'admin'"),
        ('organization_id', "INTEGER DEFAULT 1"),
        ('organisation_name', "TEXT DEFAULT ''"),
        ('organisation_type', "TEXT DEFAULT ''"),
        ('country', "TEXT DEFAULT ''"),
        ('sector', "TEXT DEFAULT ''"),
        ('org_size', "TEXT DEFAULT ''"),
        ('reporting_period', "TEXT DEFAULT ''"),
        ('electricity_source', "TEXT DEFAULT ''"),
        ('is_active', "INTEGER DEFAULT 1"),
        ('last_login', "TIMESTAMP")
    ]
    for col_name, col_def in user_migration_cols:
        if col_name not in existing_user_cols:
            try:
                cursor.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")
            except sqlite3.OperationalError:
                pass

    # 1b. Multi-Organization Workspaces & Audit Logs
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS organizations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        org_type TEXT DEFAULT '',
        country TEXT DEFAULT '',
        sector TEXT DEFAULT '',
        reporting_period TEXT DEFAULT 'Calendar Year (Jan-Dec)',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        organization_id INTEGER DEFAULT 1,
        user_id INTEGER,
        actor_email TEXT DEFAULT '',
        action TEXT NOT NULL,
        resource_type TEXT NOT NULL,
        resource_id TEXT DEFAULT '',
        details TEXT DEFAULT '',
        ip_address TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    ''')

    # 2. Password Reset Tokens Table (Single-use, time-limited)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS password_resets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        token_hash TEXT NOT NULL,
        expires_at TIMESTAMP NOT NULL,
        used INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    );
    ''')

    # 3. Emission Records Table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS emission_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER DEFAULT 1,
        date TEXT NOT NULL,
        category TEXT NOT NULL,
        activity REAL NOT NULL,
        unit TEXT NOT NULL,
        emission_factor REAL NOT NULL,
        co2e REAL NOT NULL,
        scope TEXT DEFAULT 'Scope 1',
        factor_unit TEXT DEFAULT '',
        region TEXT DEFAULT '',
        factor_year TEXT DEFAULT '',
        data_quality TEXT DEFAULT 'Measured',
        methodology_note TEXT DEFAULT '',
        data_source TEXT DEFAULT 'Manual Entry',
        notes TEXT DEFAULT '',
        factor_source TEXT DEFAULT '',
        factor_version TEXT DEFAULT '',
        is_demo INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    );
    ''')

    # Safely migrate existing databases if new columns are missing
    cursor.execute("PRAGMA table_info(emission_records)")
    columns = [row[1] for row in cursor.fetchall()]
    new_cols = [
        ('user_id', "INTEGER DEFAULT 1"),
        ('scope', "TEXT DEFAULT ''"),
        ('factor_unit', "TEXT DEFAULT ''"),
        ('region', "TEXT DEFAULT ''"),
        ('factor_year', "TEXT DEFAULT ''"),
        ('data_quality', "TEXT DEFAULT ''"),
        ('methodology_note', "TEXT DEFAULT ''"),
        ('data_source', "TEXT DEFAULT 'Manual Entry'"),
        ('notes', "TEXT DEFAULT ''"),
        ('factor_source', "TEXT DEFAULT ''"),
        ('factor_version', "TEXT DEFAULT ''")
    ]
    for col_name, col_def in new_cols:
        if col_name not in columns:
            try:
                cursor.execute(f"ALTER TABLE emission_records ADD COLUMN {col_name} {col_def}")
            except sqlite3.OperationalError:
                pass

    # 4. Net Zero Targets Table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS net_zero_targets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER DEFAULT 1,
        baseline_emission REAL NOT NULL,
        target_emission REAL NOT NULL,
        target_reduction_percentage REAL NOT NULL,
        target_year INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    );
    ''')

    cursor.execute("PRAGMA table_info(net_zero_targets)")
    nzt_cols = [row[1] for row in cursor.fetchall()]
    if 'user_id' not in nzt_cols:
        try:
            cursor.execute("ALTER TABLE net_zero_targets ADD COLUMN user_id INTEGER DEFAULT 1")
        except sqlite3.OperationalError:
            pass

    # 5. Emission Factors Catalog Table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS emission_factors (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        factor REAL NOT NULL,
        unit TEXT NOT NULL,
        factor_unit TEXT NOT NULL,
        scope TEXT NOT NULL,
        group_name TEXT DEFAULT 'other',
        boundary TEXT DEFAULT '',
        source TEXT NOT NULL,
        source_url TEXT,
        region TEXT,
        year TEXT,
        effective_date TEXT DEFAULT '',
        version TEXT,
        status TEXT DEFAULT 'Active',
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    ''')

    cursor.execute("PRAGMA table_info(emission_factors)")
    ef_cols = [row[1] for row in cursor.fetchall()]
    for col_name, col_def in [
        ('group_name', "TEXT DEFAULT 'other'"),
        ('boundary', "TEXT DEFAULT ''"),
        ('effective_date', "TEXT DEFAULT ''"),
    ]:
        if col_name not in ef_cols:
            try:
                cursor.execute(f"ALTER TABLE emission_factors ADD COLUMN {col_name} {col_def}")
            except sqlite3.OperationalError:
                pass

    # 5b. Historical Emission Factor Versions Table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS emission_factor_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,
        name TEXT NOT NULL,
        factor REAL NOT NULL,
        unit TEXT NOT NULL,
        factor_unit TEXT NOT NULL,
        scope TEXT NOT NULL,
        group_name TEXT DEFAULT 'other',
        boundary TEXT DEFAULT '',
        source TEXT NOT NULL,
        source_url TEXT,
        region TEXT,
        year TEXT,
        effective_date TEXT DEFAULT '',
        version TEXT NOT NULL,
        is_active INTEGER DEFAULT 1,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(category, version)
    );
    ''')

    # 6. Scenarios Table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS scenarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER DEFAULT 1,
        name TEXT NOT NULL,
        target_year INTEGER NOT NULL,
        electricity_reduction_pct REAL NOT NULL DEFAULT 0.0,
        fuel_reduction_pct REAL NOT NULL DEFAULT 0.0,
        transport_reduction_pct REAL NOT NULL DEFAULT 0.0,
        baseline_co2e REAL NOT NULL,
        scenario_co2e REAL NOT NULL,
        annual_savings_co2e REAL NOT NULL,
        target_gap_co2e REAL NOT NULL,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    );
    ''')

    cursor.execute("PRAGMA table_info(scenarios)")
    scen_cols = [row[1] for row in cursor.fetchall()]
    for col_name, col_def in [
        ('user_id', "INTEGER DEFAULT 1"),
        ('waste_reduction_pct', "REAL NOT NULL DEFAULT 0.0")
    ]:
        if col_name not in scen_cols:
            try:
                cursor.execute(f"ALTER TABLE scenarios ADD COLUMN {col_name} {col_def}")
            except sqlite3.OperationalError:
                pass

    # 6b. Persistent Anomaly Review Workflow Table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS anomaly_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL DEFAULT 1,
        record_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'Open',
        auditor_note TEXT DEFAULT '',
        reviewed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, record_id),
        FOREIGN KEY (user_id) REFERENCES users(id)
    );
    ''')

    # 7. Forecast Experiments Table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS forecast_experiments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        dataset_type TEXT DEFAULT 'Historical Records',
        data_points INTEGER NOT NULL,
        train_points INTEGER NOT NULL,
        test_points INTEGER NOT NULL,
        split_cutoff TEXT NOT NULL,
        model_name TEXT NOT NULL,
        features TEXT NOT NULL,
        mae REAL NOT NULL,
        rmse REAL NOT NULL,
        r2 REAL,
        is_best INTEGER DEFAULT 0,
        evaluation_criterion TEXT DEFAULT 'Lowest RMSE',
        notes TEXT
    );
    ''')

    # 8. Confirmed Column Mapping Templates for Dataset Intelligence
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS dataset_mapping_templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        organization_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL DEFAULT 1,
        schema_signature TEXT NOT NULL,
        mappings_json TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(organization_id, schema_signature),
        FOREIGN KEY (organization_id) REFERENCES organizations(id)
    );
    ''')

    # 9. Universal Dataset Intelligence Library & Analysis History
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS uploaded_datasets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        organization_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL DEFAULT 1,
        title TEXT NOT NULL,
        description TEXT DEFAULT '',
        original_filename TEXT NOT NULL,
        stored_rel_path TEXT NOT NULL,
        size_bytes INTEGER DEFAULT 0,
        encoding TEXT DEFAULT 'utf-8',
        delimiter TEXT DEFAULT ',',
        row_count INTEGER DEFAULT 0,
        column_count INTEGER DEFAULT 0,
        dataset_type TEXT DEFAULT 'unknown_mixed',
        dataset_type_label TEXT DEFAULT 'Unknown / Mixed Dataset',
        source_org TEXT DEFAULT '',
        source_url TEXT DEFAULT '',
        download_date TEXT DEFAULT '',
        geographic_coverage TEXT DEFAULT '',
        reporting_period TEXT DEFAULT '',
        license_notes TEXT DEFAULT '',
        processing_status TEXT DEFAULT 'Analyzed',
        quality_score REAL DEFAULT 100.0,
        schema_signature TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (organization_id) REFERENCES organizations(id)
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS dataset_column_mappings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dataset_id INTEGER NOT NULL,
        column_name TEXT NOT NULL,
        inferred_type TEXT DEFAULT 'categorical',
        detected_unit TEXT DEFAULT '',
        selected_role TEXT DEFAULT 'unrecognized',
        selected_unit TEXT DEFAULT '',
        confidence_level TEXT DEFAULT 'Low',
        mapping_source TEXT DEFAULT 'auto_detected',
        FOREIGN KEY (dataset_id) REFERENCES uploaded_datasets(id) ON DELETE CASCADE
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS dataset_analysis_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dataset_id INTEGER NOT NULL,
        organization_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL DEFAULT 1,
        apply_cleaning INTEGER DEFAULT 1,
        valid_count INTEGER DEFAULT 0,
        review_count INTEGER DEFAULT 0,
        rejected_count INTEGER DEFAULT 0,
        quality_score REAL DEFAULT 100.0,
        quality_report_json TEXT DEFAULT '{}',
        analysis_summary_json TEXT DEFAULT '{}',
        carbon_summary_json TEXT DEFAULT '{}',
        cleaned_csv_rel_path TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (dataset_id) REFERENCES uploaded_datasets(id) ON DELETE CASCADE
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS dataset_processing_jobs (
        job_id TEXT PRIMARY KEY,
        organization_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL DEFAULT 1,
        job_type TEXT NOT NULL,
        staging_id TEXT DEFAULT '',
        dataset_id INTEGER,
        original_filename TEXT DEFAULT '',
        file_size_bytes INTEGER DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'queued',
        current_stage TEXT DEFAULT 'Queued for processing',
        stage_index INTEGER DEFAULT 0,
        total_stages INTEGER DEFAULT 7,
        progress_pct INTEGER DEFAULT 0,
        is_indeterminate INTEGER DEFAULT 0,
        error_message TEXT DEFAULT '',
        performance_json TEXT DEFAULT '{}',
        request_payload_json TEXT DEFAULT '{}',
        result_json TEXT DEFAULT '{}',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMP,
        FOREIGN KEY (organization_id) REFERENCES organizations(id)
    );
    ''')

    # Seed Organization #1 and Demo User (id = 1)
    cursor.execute("SELECT id FROM organizations WHERE id = 1")
    if not cursor.fetchone():
        cursor.execute('''
            INSERT INTO organizations (id, name, org_type, country, sector, reporting_period)
            VALUES (1, 'Green Horizon Institute', 'University / Educational Institution', 'India', 'Higher Education', 'Calendar Year (Jan-Dec)')
        ''')

    cursor.execute('SELECT * FROM users WHERE id = 1')
    demo_user = cursor.fetchone()
    demo_pw_hash = hash_password('Demo@1234')
    if not demo_user:
        cursor.execute('''
            INSERT INTO users (id, name, email, password_hash, role, organization_id, organisation_name, organisation_type, country, sector, org_size, reporting_period, electricity_source) 
            VALUES (1, 'Demo User', 'demo@example.com', ?, 'admin', 1, 'Green Horizon Institute', 'University / Educational Institution', 'India', 'Higher Education', '201-1000', 'Calendar Year (Jan-Dec)', 'Grid & Solar On-site')
        ''', (demo_pw_hash,))
    else:
        cursor.execute('''
            UPDATE users SET
                role = COALESCE(NULLIF(role, ''), 'admin'),
                organization_id = COALESCE(organization_id, 1)
            WHERE id = 1
        ''')
        if not demo_user['password_hash']:
            cursor.execute('''
                UPDATE users SET 
                    password_hash = ?,
                    organisation_name = COALESCE(NULLIF(organisation_name, ''), 'Green Horizon Institute'),
                    organisation_type = COALESCE(NULLIF(organisation_type, ''), 'University / Educational Institution'),
                    country = COALESCE(NULLIF(country, ''), 'India'),
                    sector = COALESCE(NULLIF(sector, ''), 'Higher Education'),
                    org_size = COALESCE(NULLIF(org_size, ''), '201-1000'),
                    reporting_period = COALESCE(NULLIF(reporting_period, ''), 'Calendar Year (Jan-Dec)'),
                    electricity_source = COALESCE(NULLIF(electricity_source, ''), 'Grid & Solar On-site')
                WHERE id = 1
            ''', (demo_pw_hash,))

    # Sync emission factors and historical versions from canonical JSON catalog
    json_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'emission_factors.json')
    factor_data = {}
    if os.path.exists(json_path):
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                factor_data = json.load(f)
                for cat, info in factor_data.items():
                    cursor.execute('''
                    INSERT OR IGNORE INTO emission_factors 
                    (category, name, factor, unit, factor_unit, scope, group_name, boundary, source, source_url, region, year, effective_date, version, status, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        cat,
                        info.get('name', cat),
                        info.get('factor', 0.0),
                        info.get('unit', ''),
                        info.get('factor_unit', ''),
                        info.get('scope', 'Scope 1'),
                        info.get('group', 'other'),
                        info.get('boundary', ''),
                        info.get('source', ''),
                        info.get('source_url', ''),
                        info.get('region', ''),
                        info.get('year', ''),
                        info.get('effective_date', ''),
                        info.get('version', 'v1.0'),
                        info.get('status', 'Active'),
                        info.get('notes', '')
                    ))
                    # Ensure metadata columns added during migration are populated on existing factor rows
                    cursor.execute('''
                    UPDATE emission_factors SET
                        group_name = COALESCE(NULLIF(group_name, ''), ?),
                        boundary = COALESCE(NULLIF(boundary, ''), ?),
                        effective_date = COALESCE(NULLIF(effective_date, ''), ?)
                    WHERE category = ?
                    ''', (
                        info.get('group', 'other'),
                        info.get('boundary', ''),
                        info.get('effective_date', ''),
                        cat
                    ))
                    # Record active version snapshot in historical factor versions table
                    cursor.execute('''
                    INSERT OR IGNORE INTO emission_factor_versions
                    (category, name, factor, unit, factor_unit, scope, group_name, boundary, source, source_url, region, year, effective_date, version, is_active, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    ''', (
                        cat,
                        info.get('name', cat),
                        info.get('factor', 0.0),
                        info.get('unit', ''),
                        info.get('factor_unit', ''),
                        info.get('scope', 'Scope 1'),
                        info.get('group', 'other'),
                        info.get('boundary', ''),
                        info.get('source', ''),
                        info.get('source_url', ''),
                        info.get('region', ''),
                        info.get('year', ''),
                        info.get('effective_date', ''),
                        info.get('version', 'v1.0'),
                        info.get('notes', '')
                    ))
        except Exception:
            pass

    # Backfill scope, factor provenance, and data_quality on pre-existing emission_records safely
    if factor_data:
        for cat, info in factor_data.items():
            cursor.execute('''
            UPDATE emission_records SET
                scope = COALESCE(NULLIF(scope, ''), ?),
                factor_unit = COALESCE(NULLIF(factor_unit, ''), ?),
                region = COALESCE(NULLIF(region, ''), ?),
                factor_year = COALESCE(NULLIF(factor_year, ''), ?),
                factor_source = COALESCE(NULLIF(factor_source, ''), ?),
                factor_version = COALESCE(NULLIF(factor_version, ''), ?)
            WHERE category = ?
            ''', (
                info.get('scope', 'Scope 1'),
                info.get('factor_unit', ''),
                info.get('region', ''),
                info.get('year', ''),
                info.get('source', ''),
                info.get('version', ''),
                cat
            ))
    cursor.execute('''
    UPDATE emission_records SET
        data_quality = CASE
            WHEN is_demo = 1 OR LOWER(COALESCE(data_source, '')) IN ('synthetic demo', 'demo', 'synthetic') THEN 'Synthetic Demo'
            WHEN LOWER(COALESCE(data_source, '')) IN ('estimated', 'commute survey') THEN 'Estimated'
            ELSE 'Measured'
        END
    WHERE data_quality IS NULL OR data_quality = ''
    ''')

    conn.commit()
    conn.close()

def close_db(conn):
    if conn:
        conn.close()

# ----------------------------------------------------
# User Management & Authentication Queries
# ----------------------------------------------------

def create_user(name: str, email: str, password_hash: str, 
                organisation_name: str = '', organisation_type: str = '',
                country: str = '', sector: str = '', org_size: str = '',
                reporting_period: str = '', electricity_source: str = '',
                role: str = 'admin', organization_id: int = None) -> int:
    """Creates a new registered user and provisions an organization workspace if needed."""
    conn = get_db()
    cursor = conn.cursor()
    clean_org_name = organisation_name.strip()
    if organization_id is None:
        if clean_org_name:
            cursor.execute('''
                INSERT INTO organizations (name, org_type, country, sector, reporting_period)
                VALUES (?, ?, ?, ?, ?)
            ''', (
                clean_org_name,
                organisation_type.strip(),
                country.strip(),
                sector.strip(),
                reporting_period.strip() or 'Calendar Year (Jan-Dec)'
            ))
            org_id = cursor.lastrowid
        else:
            org_id = 1
    else:
        org_id = organization_id

    clean_role = role if role in ('admin', 'analyst', 'viewer') else 'analyst'
    cursor.execute('''
        INSERT INTO users (
            name, email, password_hash, role, organization_id, organisation_name, organisation_type,
            country, sector, org_size, reporting_period, electricity_source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        name.strip(), email.strip().lower(), password_hash,
        clean_role, org_id,
        clean_org_name, organisation_type.strip(),
        country.strip(), sector.strip(), org_size.strip(),
        reporting_period.strip(), electricity_source.strip()
    ))
    user_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return user_id

def get_user_by_email(email: str):
    """Retrieve user dictionary by case-insensitive email."""
    if not email:
        return None
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_user_by_id(user_id: int):
    """Retrieve user dictionary by integer ID."""
    if not user_id:
        return None
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def update_user_profile(user_id: int, profile_data: dict):
    """Updates organisation details and name for a user."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE users SET
            name = COALESCE(?, name),
            organisation_name = COALESCE(?, organisation_name),
            organisation_type = COALESCE(?, organisation_type),
            country = COALESCE(?, country),
            sector = COALESCE(?, sector),
            org_size = COALESCE(?, org_size),
            reporting_period = COALESCE(?, reporting_period),
            electricity_source = COALESCE(?, electricity_source)
        WHERE id = ?
    ''', (
        profile_data.get('name'),
        profile_data.get('organisation_name'),
        profile_data.get('organisation_type'),
        profile_data.get('country'),
        profile_data.get('sector'),
        profile_data.get('org_size'),
        profile_data.get('reporting_period'),
        profile_data.get('electricity_source'),
        user_id
    ))
    conn.commit()
    conn.close()

def update_user_password(user_id: int, new_password_hash: str):
    """Updates user password hash."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_password_hash, user_id))
    conn.commit()
    conn.close()

def update_user_last_login(user_id: int):
    """Records the timestamp of successful authentication."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()

def get_organization_by_id(org_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM organizations WHERE id = ?", (org_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_organization_members(org_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, name, email, role, organisation_name, is_active, last_login, created_at FROM users WHERE organization_id = ? ORDER BY id ASC",
        (org_id,)
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows

def update_user_role(target_user_id: int, new_role: str, org_id: int = None):
    """Updates RBAC role ('admin', 'analyst', 'viewer') safely scoped to an organization."""
    if new_role not in ('admin', 'analyst', 'viewer'):
        return False
    conn = get_db()
    cursor = conn.cursor()
    query = "UPDATE users SET role = ? WHERE id = ?"
    params = [new_role, int(target_user_id)]
    if org_id is not None:
        query += " AND organization_id = ?"
        params.append(int(org_id))
    cursor.execute(query, params)
    changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return changed

def log_audit_event(user_id, actor_email, action, resource_type, resource_id='', details='', ip_address='', organization_id=1):
    """Appends an immutable security/activity audit entry."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO audit_logs (organization_id, user_id, actor_email, action, resource_type, resource_id, details, ip_address)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        organization_id or 1,
        user_id,
        (actor_email or '').strip(),
        action,
        resource_type,
        str(resource_id or ''),
        (details or '').strip(),
        (ip_address or '').strip()
    ))
    conn.commit()
    conn.close()

def get_audit_logs(organization_id=None, user_id=None, limit=50):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT * FROM audit_logs WHERE 1=1"
    params = []
    if organization_id is not None:
        query += " AND organization_id = ?"
        params.append(int(organization_id))
    if user_id is not None:
        query += " AND user_id = ?"
        params.append(int(user_id))
    query += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows

def export_organization_backup(user_id: int, organization_id: int = 1):
    """Exports sanitized JSON backup of user/organization sustainability data (no secrets)."""
    conn = get_db()
    cursor = conn.cursor()
    org = get_organization_by_id(organization_id)
    cursor.execute("SELECT * FROM emission_records WHERE user_id = ? ORDER BY date ASC, id ASC", (user_id,))
    emissions = [dict(r) for r in cursor.fetchall()]
    cursor.execute("SELECT * FROM net_zero_targets WHERE user_id = ? ORDER BY id DESC", (user_id,))
    targets = [dict(r) for r in cursor.fetchall()]
    cursor.execute("SELECT * FROM scenarios WHERE user_id = ? ORDER BY id DESC", (user_id,))
    scenarios = [dict(r) for r in cursor.fetchall()]
    cursor.execute("SELECT * FROM anomaly_reviews WHERE user_id = ? ORDER BY id DESC", (user_id,))
    reviews = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return {
        'backup_format': 'CarbonLedger-OrgBackup-v1',
        'organization': org,
        'emission_records': emissions,
        'net_zero_targets': targets,
        'scenarios': scenarios,
        'anomaly_reviews': reviews
    }

def save_confirmed_mapping_template(organization_id: int, user_id: int, schema_signature: str, mappings_dict: dict):
    """Stores or updates confirmed column mappings keyed by schema signature & organization."""
    if not schema_signature:
        return
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO dataset_mapping_templates (organization_id, user_id, schema_signature, mappings_json, updated_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(organization_id, schema_signature) DO UPDATE SET
            user_id = excluded.user_id,
            mappings_json = excluded.mappings_json,
            updated_at = CURRENT_TIMESTAMP
    ''', (int(organization_id or 1), int(user_id or 1), schema_signature, json.dumps(mappings_dict)))
    conn.commit()
    conn.close()

def get_confirmed_mapping_template(organization_id: int, schema_signature: str):
    """Retrieves previously confirmed column mappings for a matching schema signature."""
    if not schema_signature:
        return {}
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT mappings_json FROM dataset_mapping_templates WHERE organization_id = ? AND schema_signature = ?",
        (int(organization_id or 1), schema_signature)
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return {}
    try:
        return json.loads(row['mappings_json']) or {}
    except Exception:
        return {}

# ----------------------------------------------------
# Universal Dataset Library CRUD (Organization-Isolated)
# ----------------------------------------------------

def create_uploaded_dataset(meta: dict, mappings_list: list) -> int:
    """Stores metadata and column mappings for an uploaded CSV dataset."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO uploaded_datasets (
            organization_id, user_id, title, description, original_filename,
            stored_rel_path, size_bytes, encoding, delimiter, row_count, column_count,
            dataset_type, dataset_type_label, source_org, source_url, download_date,
            geographic_coverage, reporting_period, license_notes, processing_status,
            quality_score, schema_signature
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        int(meta.get('organization_id') or 1),
        int(meta.get('user_id') or 1),
        meta.get('title') or meta.get('original_filename') or 'Untitled Dataset',
        meta.get('description', ''),
        meta.get('original_filename', 'dataset.csv'),
        meta.get('stored_rel_path', ''),
        int(meta.get('size_bytes', 0)),
        meta.get('encoding', 'utf-8'),
        meta.get('delimiter', ','),
        int(meta.get('row_count', 0)),
        int(meta.get('column_count', 0)),
        meta.get('dataset_type', 'unknown_mixed'),
        meta.get('dataset_type_label', 'Unknown / Mixed Dataset'),
        meta.get('source_org', ''),
        meta.get('source_url', ''),
        meta.get('download_date', ''),
        meta.get('geographic_coverage', ''),
        meta.get('reporting_period', ''),
        meta.get('license_notes', ''),
        meta.get('processing_status', 'Analyzed'),
        float(meta.get('quality_score', 100.0)),
        meta.get('schema_signature', ''),
    ))
    dataset_id = cursor.lastrowid
    for m in mappings_list or []:
        cursor.execute('''
            INSERT INTO dataset_column_mappings (
                dataset_id, column_name, inferred_type, detected_unit,
                selected_role, selected_unit, confidence_level, mapping_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            dataset_id,
            m.get('column', ''),
            m.get('inferred_type', 'categorical'),
            m.get('detected_unit', ''),
            m.get('selected_role', 'unrecognized'),
            m.get('selected_unit', ''),
            m.get('confidence_level', 'Low'),
            m.get('mapping_source', 'auto_detected'),
        ))
    conn.commit()
    conn.close()
    return dataset_id

def list_uploaded_datasets(organization_id: int) -> list:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM uploaded_datasets WHERE organization_id = ? ORDER BY updated_at DESC, id DESC",
        (int(organization_id or 1),)
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows

def get_uploaded_dataset(dataset_id: int, organization_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM uploaded_datasets WHERE id = ? AND organization_id = ?",
        (int(dataset_id), int(organization_id or 1))
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None
    ds = dict(row)
    cursor.execute(
        "SELECT * FROM dataset_column_mappings WHERE dataset_id = ? ORDER BY id ASC",
        (int(dataset_id),)
    )
    ds['mappings'] = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return ds

def insert_dataset_analysis_run(dataset_id: int, organization_id: int, user_id: int, run_data: dict, mappings_list: list = None) -> int:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO dataset_analysis_runs (
            dataset_id, organization_id, user_id, apply_cleaning,
            valid_count, review_count, rejected_count, quality_score,
            quality_report_json, analysis_summary_json, carbon_summary_json,
            cleaned_csv_rel_path
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        int(dataset_id),
        int(organization_id or 1),
        int(user_id or 1),
        1 if run_data.get('apply_cleaning', True) else 0,
        int(run_data.get('valid_count', 0)),
        int(run_data.get('review_count', 0)),
        int(run_data.get('rejected_count', 0)),
        float(run_data.get('quality_score', 100.0)),
        json.dumps(run_data.get('quality_report', {})),
        json.dumps(run_data.get('analysis_summary', {})),
        json.dumps(run_data.get('carbon_summary', {})),
        run_data.get('cleaned_csv_rel_path', ''),
    ))
    run_id = cursor.lastrowid
    cursor.execute('''
        UPDATE uploaded_datasets SET
            dataset_type = COALESCE(?, dataset_type),
            dataset_type_label = COALESCE(?, dataset_type_label),
            quality_score = ?,
            processing_status = 'Analyzed',
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND organization_id = ?
    ''', (
        run_data.get('dataset_type'),
        run_data.get('dataset_type_label'),
        float(run_data.get('quality_score', 100.0)),
        int(dataset_id),
        int(organization_id or 1),
    ))
    if mappings_list is not None:
        cursor.execute("DELETE FROM dataset_column_mappings WHERE dataset_id = ?", (int(dataset_id),))
        for m in mappings_list:
            cursor.execute('''
                INSERT INTO dataset_column_mappings (
                    dataset_id, column_name, inferred_type, detected_unit,
                    selected_role, selected_unit, confidence_level, mapping_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                int(dataset_id),
                m.get('column', ''),
                m.get('inferred_type', 'categorical'),
                m.get('detected_unit', ''),
                m.get('selected_role', 'unrecognized'),
                m.get('selected_unit', ''),
                m.get('confidence_level', 'Low'),
                m.get('mapping_source', 'auto_detected'),
            ))
    conn.commit()
    conn.close()
    return run_id

def get_latest_dataset_analysis_run(dataset_id: int, organization_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT * FROM dataset_analysis_runs
        WHERE dataset_id = ? AND organization_id = ?
        ORDER BY id DESC LIMIT 1
    ''', (int(dataset_id), int(organization_id or 1)))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    for k, target in [
        ('quality_report_json', 'quality_report'),
        ('analysis_summary_json', 'analysis_summary'),
        ('carbon_summary_json', 'carbon_summary'),
    ]:
        try:
            d[target] = json.loads(d.get(k) or '{}')
        except Exception:
            d[target] = {}
    return d

def get_dataset_analysis_history(dataset_id: int, organization_id: int) -> list:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, apply_cleaning, valid_count, review_count, rejected_count, quality_score, cleaned_csv_rel_path, created_at
        FROM dataset_analysis_runs
        WHERE dataset_id = ? AND organization_id = ?
        ORDER BY id DESC LIMIT 20
    ''', (int(dataset_id), int(organization_id or 1)))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows

def delete_uploaded_dataset(dataset_id: int, organization_id: int):
    """Deletes dataset metadata & runs scoped by organization_id and returns relative file paths for cleanup."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT stored_rel_path FROM uploaded_datasets WHERE id = ? AND organization_id = ?",
        (int(dataset_id), int(organization_id or 1))
    )
    ds_row = cursor.fetchone()
    if not ds_row:
        conn.close()
        return None

    cursor.execute(
        "SELECT cleaned_csv_rel_path FROM dataset_analysis_runs WHERE dataset_id = ? AND organization_id = ?",
        (int(dataset_id), int(organization_id or 1))
    )
    cleaned_paths = [r['cleaned_csv_rel_path'] for r in cursor.fetchall() if r['cleaned_csv_rel_path']]

    cursor.execute("DELETE FROM dataset_column_mappings WHERE dataset_id = ?", (int(dataset_id),))
    cursor.execute("DELETE FROM dataset_analysis_runs WHERE dataset_id = ? AND organization_id = ?", (int(dataset_id), int(organization_id or 1)))
    cursor.execute("DELETE FROM uploaded_datasets WHERE id = ? AND organization_id = ?", (int(dataset_id), int(organization_id or 1)))
    conn.commit()
    conn.close()
    return {
        'stored_rel_path': ds_row['stored_rel_path'],
        'cleaned_paths': cleaned_paths,
    }


# ----------------------------------------------------
# Dataset Background Processing Job Tracking (Org-Isolated)
# ----------------------------------------------------

def create_dataset_job(job_data: dict) -> str:
    """Persists a new queued dataset profiling or analysis background job."""
    conn = get_db()
    cursor = conn.cursor()
    job_id = str(job_data['job_id'])
    cursor.execute('''
        INSERT INTO dataset_processing_jobs (
            job_id, organization_id, user_id, job_type, staging_id, dataset_id,
            original_filename, file_size_bytes, status, current_stage, stage_index,
            total_stages, progress_pct, is_indeterminate, request_payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        job_id,
        int(job_data.get('organization_id') or 1),
        int(job_data.get('user_id') or 1),
        str(job_data.get('job_type') or 'profile'),
        str(job_data.get('staging_id') or ''),
        job_data.get('dataset_id'),
        str(job_data.get('original_filename') or ''),
        int(job_data.get('file_size_bytes') or 0),
        str(job_data.get('status') or 'queued'),
        str(job_data.get('current_stage') or 'Queued for processing'),
        int(job_data.get('stage_index') or 0),
        int(job_data.get('total_stages') or 7),
        int(job_data.get('progress_pct') or 0),
        1 if job_data.get('is_indeterminate') else 0,
        json.dumps(job_data.get('request_payload') or {}),
    ))
    conn.commit()
    conn.close()
    return job_id


def update_dataset_job(job_id: str, **fields) -> None:
    """Updates job status, stage, progress percentage, performance metrics, error, or result."""
    if not fields:
        return
    allowed = {
        'status', 'current_stage', 'stage_index', 'total_stages', 'progress_pct',
        'is_indeterminate', 'error_message', 'dataset_id', 'staging_id', 'completed_at',
    }
    sets = ["updated_at = CURRENT_TIMESTAMP"]
    vals = []
    for k, v in fields.items():
        if k == 'performance':
            sets.append("performance_json = ?")
            vals.append(json.dumps(v or {}))
        elif k == 'result':
            sets.append("result_json = ?")
            vals.append(json.dumps(v or {}))
        elif k in allowed:
            if k == 'progress_pct' and v is not None:
                v = max(0, min(100, int(v)))
            if k == 'is_indeterminate':
                v = 1 if v else 0
            sets.append(f"{k} = ?")
            vals.append(v)
    vals.append(str(job_id))
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(f"UPDATE dataset_processing_jobs SET {', '.join(sets)} WHERE job_id = ?", tuple(vals))
    conn.commit()
    conn.close()


def get_dataset_job(job_id: str, organization_id: int, include_result: bool = True):
    """Fetches a dataset processing job strictly scoped by organization_id."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM dataset_processing_jobs WHERE job_id = ? AND organization_id = ?",
        (str(job_id), int(organization_id or 1))
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    for src, dst in [('performance_json', 'performance'), ('request_payload_json', 'request_payload')]:
        try:
            d[dst] = json.loads(d.get(src) or '{}')
        except Exception:
            d[dst] = {}
    if include_result:
        try:
            d['result'] = json.loads(d.get('result_json') or '{}')
        except Exception:
            d['result'] = {}
    else:
        d['result'] = None
    return d


def find_active_dataset_job(organization_id: int, staging_id: str, job_type: str):
    """Checks for an already queued/processing job to prevent duplicate submissions."""
    if not staging_id:
        return None
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT job_id, status, current_stage, progress_pct
        FROM dataset_processing_jobs
        WHERE organization_id = ? AND staging_id = ? AND job_type = ? AND status IN ('queued', 'processing')
        ORDER BY created_at DESC LIMIT 1
    ''', (int(organization_id or 1), str(staging_id), str(job_type)))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def fail_interrupted_dataset_jobs() -> int:
    """Marks stale queued/processing jobs from interrupted server restarts cleanly as failed/retryable."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE dataset_processing_jobs
        SET status = 'failed',
            current_stage = 'Interrupted',
            error_message = 'Processing was interrupted (e.g., server restart). Click Retry to resume cleanly.',
            progress_pct = 0,
            updated_at = CURRENT_TIMESTAMP
        WHERE status IN ('queued', 'processing')
    ''')
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    return affected

def create_password_reset(user_id: int, token_hash: str, expires_at: str):
    """Stores a single-use password reset token hash."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO password_resets (user_id, token_hash, expires_at, used) VALUES (?, ?, ?, 0)",
        (user_id, token_hash, expires_at)
    )
    conn.commit()
    conn.close()

def get_password_reset(token_hash: str):
    """Finds an unused, active password reset token by its hash."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM password_resets WHERE token_hash = ? AND used = 0",
        (token_hash,)
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def mark_password_reset_used(token_hash: str):
    """Marks a password reset token as redeemed."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE password_resets SET used = 1 WHERE token_hash = ?", (token_hash,))
    conn.commit()
    conn.close()

# ----------------------------------------------------
# Emission Records Queries (Multi-User Aware)
# ----------------------------------------------------

def insert_emission_record(date, category, activity, unit, emission_factor, co2e, is_demo=0, 
                           data_source='Manual Entry', notes='', factor_source='', factor_version='', user_id=1,
                           scope=None, factor_unit='', region='', factor_year='', data_quality=None, methodology_note=''):
    from services.factor_registry import get_factor_registry, classify_data_quality
    registry = get_factor_registry()
    f_info = registry.get(category, {})

    resolved_scope = scope or f_info.get('scope', 'Scope 1')
    resolved_funit = factor_unit or f_info.get('factor_unit', '')
    resolved_region = region or f_info.get('region', '')
    resolved_fyear = factor_year or f_info.get('year', '')
    resolved_fsrc = factor_source or f_info.get('source', '')
    resolved_fver = factor_version or f_info.get('version', '')
    resolved_dq = data_quality or classify_data_quality(data_source, is_demo=is_demo)
    resolved_meth = methodology_note or f"{activity} {unit} × {emission_factor} {resolved_funit} = {co2e} kg CO2e".strip()

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        '''INSERT INTO emission_records 
           (user_id, date, category, activity, unit, emission_factor, co2e,
            scope, factor_unit, region, factor_year, data_quality, methodology_note,
            is_demo, data_source, notes, factor_source, factor_version) 
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (user_id or 1, date, category, activity, unit, emission_factor, co2e,
         resolved_scope, resolved_funit, resolved_region, resolved_fyear, resolved_dq, resolved_meth,
         is_demo, data_source, notes, resolved_fsrc, resolved_fver)
    )
    record_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return record_id

def update_emission_record(record_id, date, category, activity, unit, emission_factor, co2e,
                           data_source='Manual Entry', notes='', user_id=None,
                           scope=None, factor_unit=None, region=None, factor_year=None,
                           data_quality=None, methodology_note=None, factor_source=None, factor_version=None):
    from services.factor_registry import get_factor_registry, classify_data_quality
    registry = get_factor_registry()
    f_info = registry.get(category, {})

    resolved_scope = scope or f_info.get('scope', 'Scope 1')
    resolved_funit = factor_unit if factor_unit is not None else f_info.get('factor_unit', '')
    resolved_region = region if region is not None else f_info.get('region', '')
    resolved_fyear = factor_year if factor_year is not None else f_info.get('year', '')
    resolved_fsrc = factor_source if factor_source is not None else f_info.get('source', '')
    resolved_fver = factor_version if factor_version is not None else f_info.get('version', '')
    resolved_dq = data_quality or classify_data_quality(data_source, is_demo=0)
    resolved_meth = methodology_note if methodology_note is not None else f"{activity} {unit} × {emission_factor} {resolved_funit} = {co2e} kg CO2e".strip()

    conn = get_db()
    cursor = conn.cursor()
    query = '''UPDATE emission_records 
               SET date = ?, category = ?, activity = ?, unit = ?, emission_factor = ?, co2e = ?,
                   scope = ?, factor_unit = ?, region = ?, factor_year = ?, data_quality = ?,
                   methodology_note = ?, factor_source = ?, factor_version = ?,
                   data_source = ?, notes = ?
               WHERE id = ?'''
    params = [
        date, category, activity, unit, emission_factor, co2e,
        resolved_scope, resolved_funit, resolved_region, resolved_fyear, resolved_dq,
        resolved_meth, resolved_fsrc, resolved_fver,
        data_source, notes, record_id
    ]
    if user_id:
        query += " AND user_id = ?"
        params.append(user_id)
        
    cursor.execute(query, params)
    conn.commit()
    conn.close()

def get_emission_by_id(record_id, user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT * FROM emission_records WHERE id = ?"
    params = [record_id]
    if user_id:
        query += " AND user_id = ?"
        params.append(user_id)
    cursor.execute(query, params)
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_all_emissions(category=None, month=None, date_from=None, date_to=None, is_demo=None, user_id=None, scope=None, data_quality=None, search_query=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT * FROM emission_records WHERE 1=1"
    params = []
    
    if user_id is not None:
        query += " AND user_id = ?"
        params.append(user_id)
    if category:
        query += " AND category = ?"
        params.append(category)
    if scope:
        query += " AND scope = ?"
        params.append(scope)
    if data_quality:
        query += " AND data_quality = ?"
        params.append(data_quality)
    if month:
        query += " AND date = ?"
        params.append(month)
    if date_from:
        query += " AND date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND date <= ?"
        params.append(date_to)
    if is_demo is not None:
        query += " AND is_demo = ?"
        params.append(1 if is_demo else 0)
    if search_query:
        like_term = f"%{search_query.strip().lower()}%"
        query += (
            " AND (LOWER(category) LIKE ? OR LOWER(COALESCE(notes, '')) LIKE ?"
            " OR LOWER(COALESCE(data_source, '')) LIKE ? OR date LIKE ?"
            " OR LOWER(COALESCE(scope, '')) LIKE ? OR LOWER(COALESCE(factor_source, '')) LIKE ?)"
        )
        params.extend([like_term, like_term, like_term, like_term, like_term, like_term])
        
    query += " ORDER BY date DESC, id DESC"
    cursor.execute(query, params)
    records = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return records

def delete_emission(record_id, user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "DELETE FROM emission_records WHERE id = ?"
    params = [record_id]
    if user_id:
        query += " AND user_id = ?"
        params.append(user_id)
    cursor.execute(query, params)
    conn.commit()
    conn.close()

def get_emission_stats(date_from=None, date_to=None, user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    
    where_clause = " WHERE 1=1"
    params = []
    if user_id is not None:
        where_clause += " AND user_id = ?"
        params.append(user_id)
    if date_from:
        where_clause += " AND date >= ?"
        params.append(date_from)
    if date_to:
        where_clause += " AND date <= ?"
        params.append(date_to)

    cursor.execute(f"SELECT SUM(co2e) as total, COUNT(*) as count FROM emission_records{where_clause}", params)
    row = cursor.fetchone()
    total_emissions = row['total'] if row and row['total'] else 0.0
    total_count = row['count'] if row and row['count'] else 0

    cursor.execute(f"SELECT category, SUM(co2e) as total FROM emission_records{where_clause} GROUP BY category", params)
    category_breakdown = {r['category']: r['total'] for r in cursor.fetchall()}

    cursor.execute(f"SELECT scope, SUM(co2e) as total FROM emission_records{where_clause} GROUP BY scope", params)
    scope_breakdown = {r['scope'] or 'Scope 1': round(r['total'] or 0.0, 4) for r in cursor.fetchall()}

    highest_category = max(category_breakdown, key=category_breakdown.get) if category_breakdown else 'None'
    
    conn.close()
    return {
        'total_emissions': round(total_emissions, 4),
        'total_count': total_count,
        'category_breakdown': category_breakdown,
        'scope_breakdown': scope_breakdown,
        'highest_category': highest_category
    }

def get_monthly_emissions(user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT date as month, SUM(co2e) as total FROM emission_records"
    params = []
    if user_id is not None:
        query += " WHERE user_id = ?"
        params.append(user_id)
    query += " GROUP BY date ORDER BY date"
    cursor.execute(query, params)
    records = [{'month': row['month'], 'total': round(row['total'], 4)} for row in cursor.fetchall()]
    conn.close()
    return records

def get_category_emissions(user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT category, SUM(co2e) as total FROM emission_records"
    params = []
    if user_id is not None:
        query += " WHERE user_id = ?"
        params.append(user_id)
    query += " GROUP BY category ORDER BY total DESC"
    cursor.execute(query, params)
    records = [{'category': row['category'], 'total': round(row['total'], 4)} for row in cursor.fetchall()]
    conn.close()
    return records

def check_duplicate_record(date, category, activity, tolerance=0.001, user_id=None):
    try:
        conn = get_db()
        cursor = conn.cursor()
        query = "SELECT id, date, category, activity, co2e FROM emission_records WHERE date = ? AND category = ? AND ABS(activity - ?) <= ?"
        params = [date, category, activity, tolerance]
        if user_id is not None:
            query += " AND user_id = ?"
            params.append(user_id)
        cursor.execute(query, params)
        duplicates = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return duplicates
    except sqlite3.OperationalError:
        return []

# ----------------------------------------------------
# Net-Zero Targets & Scenarios (Multi-User Aware)
# ----------------------------------------------------

def insert_net_zero_target(baseline, target, reduction_pct, target_year, user_id=1):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO net_zero_targets (user_id, baseline_emission, target_emission, target_reduction_percentage, target_year) VALUES (?, ?, ?, ?, ?)",
        (user_id or 1, baseline, target, reduction_pct, target_year)
    )
    conn.commit()
    conn.close()

def get_latest_net_zero_target(user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    if user_id is not None:
        cursor.execute("SELECT * FROM net_zero_targets WHERE user_id = ? ORDER BY created_at DESC LIMIT 1", (user_id,))
        row = cursor.fetchone()
        if not row and user_id != 1:
            # Fall back to global/demo target if user hasn't configured custom target yet
            cursor.execute("SELECT * FROM net_zero_targets ORDER BY created_at DESC LIMIT 1")
            row = cursor.fetchone()
    else:
        cursor.execute("SELECT * FROM net_zero_targets ORDER BY created_at DESC LIMIT 1")
        row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def insert_scenario(name, target_year, elec_pct, fuel_pct, trans_pct, baseline_co2e, scenario_co2e, savings_co2e, gap_co2e, notes='', user_id=1, waste_pct=0.0):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        '''INSERT INTO scenarios 
           (user_id, name, target_year, electricity_reduction_pct, fuel_reduction_pct, transport_reduction_pct, 
            waste_reduction_pct, baseline_co2e, scenario_co2e, annual_savings_co2e, target_gap_co2e, notes) 
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (user_id or 1, name, target_year, elec_pct, fuel_pct, trans_pct, waste_pct, baseline_co2e, scenario_co2e, savings_co2e, gap_co2e, notes)
    )
    scenario_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return scenario_id

def get_all_scenarios(user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT * FROM scenarios"
    params = []
    if user_id is not None:
        query += " WHERE user_id = ?"
        params.append(user_id)
    query += " ORDER BY created_at DESC"
    cursor.execute(query, params)
    records = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return records

def delete_scenario(scenario_id, user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "DELETE FROM scenarios WHERE id = ?"
    params = [scenario_id]
    if user_id:
        query += " AND user_id = ?"
        params.append(user_id)
    cursor.execute(query, params)
    conn.commit()
    conn.close()

def upsert_anomaly_review(record_id, status, auditor_note='', user_id=1):
    """Persists auditor verification status and notes for a flagged activity record."""
    allowed_statuses = ('Open', 'Verified Normal', 'Confirmed Error', 'Dismissed')
    clean_status = status if status in allowed_statuses else 'Open'
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO anomaly_reviews (user_id, record_id, status, auditor_note, reviewed_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id, record_id) DO UPDATE SET
            status = excluded.status,
            auditor_note = excluded.auditor_note,
            reviewed_at = CURRENT_TIMESTAMP
    ''', (user_id or 1, int(record_id), clean_status, (auditor_note or '').strip()))
    conn.commit()
    conn.close()

def get_anomaly_reviews_map(user_id=None):
    """Returns a dict mapping record_id -> review metadata."""
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT record_id, status, auditor_note, reviewed_at FROM anomaly_reviews"
    params = []
    if user_id is not None:
        query += " WHERE user_id = ?"
        params.append(user_id)
    cursor.execute(query, params)
    rows = {row['record_id']: dict(row) for row in cursor.fetchall()}
    conn.close()
    return rows

# ----------------------------------------------------
# Emission Factors & Forecast Experiments
# ----------------------------------------------------

def get_all_emission_factors():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM emission_factors ORDER BY scope, category")
    records = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return records

def get_emission_factor_by_category(category):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM emission_factors WHERE category = ?", (category,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_factor_versions(category=None):
    """Retrieves historical and active emission factor version records."""
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT * FROM emission_factor_versions"
    params = []
    if category:
        query += " WHERE category = ?"
        params.append(category)
    query += " ORDER BY effective_date DESC, id DESC"
    cursor.execute(query, params)
    records = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return records

def record_factor_version(category, factor_dict, is_active=1):
    """Stores an immutable historical emission factor version snapshot."""
    conn = get_db()
    cursor = conn.cursor()
    if is_active:
        cursor.execute(
            "UPDATE emission_factor_versions SET is_active = 0 WHERE category = ?",
            (category,)
        )
    cursor.execute('''
        INSERT OR REPLACE INTO emission_factor_versions
        (category, name, factor, unit, factor_unit, scope, group_name, boundary, source, source_url, region, year, effective_date, version, is_active, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        category,
        factor_dict.get('name', category),
        factor_dict.get('factor', 0.0),
        factor_dict.get('unit', ''),
        factor_dict.get('factor_unit', ''),
        factor_dict.get('scope', 'Scope 1'),
        factor_dict.get('group', 'other'),
        factor_dict.get('boundary', ''),
        factor_dict.get('source', ''),
        factor_dict.get('source_url', ''),
        factor_dict.get('region', ''),
        factor_dict.get('year', ''),
        factor_dict.get('effective_date', ''),
        factor_dict.get('version', 'v1.0'),
        1 if is_active else 0,
        factor_dict.get('notes', '')
    ))
    conn.commit()
    conn.close()

def insert_forecast_experiment(run_dict):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        '''INSERT INTO forecast_experiments 
           (dataset_type, data_points, train_points, test_points, split_cutoff, model_name, features, mae, rmse, r2, is_best, evaluation_criterion, notes) 
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (
            run_dict.get('dataset_type', 'Historical Records'),
            run_dict.get('data_points', 0),
            run_dict.get('train_points', 0),
            run_dict.get('test_points', 0),
            run_dict.get('split_cutoff', ''),
            run_dict.get('model_name', ''),
            run_dict.get('features', ''),
            run_dict.get('mae', 0.0),
            run_dict.get('rmse', 0.0),
            run_dict.get('r2'),
            1 if run_dict.get('is_best') else 0,
            run_dict.get('evaluation_criterion', 'Lowest RMSE'),
            run_dict.get('notes', '')
        )
    )
    exp_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return exp_id

def get_latest_forecast_experiments(dataset_type=None, limit=10):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT * FROM forecast_experiments"
    params = []
    if dataset_type:
        query += " WHERE dataset_type = ?"
        params.append(dataset_type)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    cursor.execute(query, params)
    records = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return records

def load_demo_data(emission_factors=None, user_id=1):
    """Insert realistic demo records for Jan-Jun with is_demo=1.
    Uses fixed realistic values rather than random data for reproducibility."""
    from services.emission_calculator import load_emission_factors as get_factors
    if emission_factors is None:
        emission_factors = get_factors()

    demo_records = [
        # (month, category, activity, data_source, notes)
        ('2024-01', 'electricity', 210, 'Utility Bill', 'Academic Hall A heating & lighting'),
        ('2024-01', 'petrol', 32, 'Fuel Receipt', 'Department courier van'),
        ('2024-01', 'diesel', 15, 'Fuel Receipt', 'Emergency generator monthly load test'),
        ('2024-02', 'electricity', 240, 'Utility Bill', 'Academic Hall A computing labs'),
        ('2024-02', 'petrol', 38, 'Fuel Receipt', 'Field survey trip'),
        ('2024-02', 'diesel', 12, 'Fuel Receipt', 'Facility generator'),
        ('2024-03', 'electricity', 190, 'Utility Bill', 'Mid-term break low occupancy'),
        ('2024-03', 'petrol', 28, 'Fuel Receipt', 'Routine courier runs'),
        ('2024-03', 'transport_car_petrol', 120, 'Commute Survey', 'Staff vehicle commuting sample'),
        ('2024-04', 'electricity', 260, 'Utility Bill', 'Spring symposium high AC load'),
        ('2024-04', 'petrol', 41, 'Fuel Receipt', 'Student project vehicle travel'),
        ('2024-04', 'diesel', 18, 'Fuel Receipt', 'Generator maintenance test'),
        ('2024-05', 'electricity', 230, 'Utility Bill', 'Standard academic operations'),
        ('2024-05', 'petrol', 35, 'Fuel Receipt', 'Administrative transport'),
        ('2024-05', 'transport_bus', 200, 'Commute Survey', 'Faculty bus pass transit logs'),
        ('2024-06', 'electricity', 200, 'Utility Bill', 'Summer session partial occupancy'),
        ('2024-06', 'petrol', 30, 'Fuel Receipt', 'Administrative transport'),
        ('2024-06', 'transport_train', 150, 'Travel Log', 'Inter-university conference travel'),
    ]
    
    conn = get_db()
    cursor = conn.cursor()
    for month, cat, activity, src, notes in demo_records:
        factor_info = emission_factors.get(cat, {})
        factor = factor_info.get('factor', 1.0)
        unit = factor_info.get('unit', 'unit')
        factor_unit = factor_info.get('factor_unit', 'kg CO2e/unit')
        scope = factor_info.get('scope', 'Scope 1')
        region = factor_info.get('region', 'Global')
        factor_year = factor_info.get('year', '')
        factor_src = factor_info.get('source', 'Default Factor')
        factor_ver = factor_info.get('version', 'v1.0')
        co2e = round(activity * factor, 4)
        meth_note = f"{round(activity, 2)} {unit} × {factor} {factor_unit} = {co2e} kg CO2e"
        cursor.execute(
            '''INSERT INTO emission_records 
               (user_id, date, category, activity, unit, emission_factor, co2e,
                scope, factor_unit, region, factor_year, data_quality, methodology_note,
                is_demo, data_source, notes, factor_source, factor_version) 
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Synthetic Demo', ?, 1, ?, ?, ?, ?)''',
            (user_id or 1, month, cat, round(activity, 2), unit, factor, co2e,
             scope, factor_unit, region, factor_year, meth_note,
             src, notes, factor_src, factor_ver)
        )
    conn.commit()
    conn.close()

def clear_demo_data(user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "DELETE FROM emission_records WHERE is_demo = 1"
    params = []
    if user_id:
        query += " AND user_id = ?"
        params.append(user_id)
    cursor.execute(query, params)
    conn.commit()
    conn.close()

def clear_all_emissions(user_id=None):
    """Deletes activity records from the inventory."""
    conn = get_db()
    cursor = conn.cursor()
    query = "DELETE FROM emission_records"
    params = []
    if user_id:
        query += " WHERE user_id = ?"
        params.append(user_id)
    cursor.execute(query, params)
    conn.commit()
    conn.close()

def get_emission_count(user_id=None):
    conn = get_db()
    cursor = conn.cursor()
    query = "SELECT COUNT(*) as count FROM emission_records"
    params = []
    if user_id:
        query += " WHERE user_id = ?"
        params.append(user_id)
    cursor.execute(query, params)
    row = cursor.fetchone()
    conn.close()
    return row['count']
