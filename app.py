import os
import re
import io
import uuid
import json
from datetime import datetime, timedelta
from werkzeug.utils import secure_filename
from flask import (
    Flask, render_template, request, redirect, url_for, 
    flash, jsonify, send_file, Response, session
)

from models.database import (
    init_db, get_all_emissions, insert_emission_record, 
    update_emission_record, get_emission_by_id,
    get_emission_stats, delete_emission, load_demo_data, 
    clear_demo_data, clear_all_emissions, get_latest_net_zero_target, 
    insert_net_zero_target, get_monthly_emissions, get_category_emissions,
    insert_scenario, get_all_scenarios, delete_scenario,
    upsert_anomaly_review, get_anomaly_reviews_map,
    get_all_emission_factors, get_factor_versions, check_duplicate_record,
    create_user, get_user_by_email, get_user_by_id,
    update_user_profile, update_user_password, update_user_last_login,
    create_password_reset, get_password_reset, mark_password_reset_used,
    get_organization_by_id, get_organization_members, update_user_role,
    log_audit_event, get_audit_logs, export_organization_backup,
    save_confirmed_mapping_template, get_confirmed_mapping_template,
    create_uploaded_dataset, list_uploaded_datasets, get_uploaded_dataset,
    insert_dataset_analysis_run, get_latest_dataset_analysis_run,
    get_dataset_analysis_history, delete_uploaded_dataset
)
from services.auth import (
    hash_password, verify_password, validate_password_strength,
    validate_email_format, generate_reset_token, verify_reset_token,
    hash_token, check_login_rate_limit, record_failed_login,
    reset_login_attempts, login_required,
    get_or_create_csrf_token, rotate_csrf_token,
    diagnose_csrf_state, validate_csrf_token, role_required
)
from services.emission_calculator import (
    get_available_categories, calculate_emission, 
    load_emission_factors, get_category_display_group
)
from services.factor_registry import (
    get_factor_registry, kg_to_tonnes, tonnes_to_kg
)
from services.data_validation import (
    validate_activity_entry, validate_csv_content, ALLOWED_DATA_SOURCES
)
from services.aggregation import aggregate_emissions
from services.recommendation_engine import generate_recommendations
from services.net_zero import calculate_net_zero_plan
from services.scenario_engine import simulate_decarbonization_scenario
from services.prediction import predict_next_month
from services.forecasting import (
    run_forecasting_experiment, generate_synthetic_benchmark_dataset,
    load_bdg2_benchmark_dataset
)
from services.anomaly_detector import detect_activity_anomalies
from services.report_generator import (
    generate_pdf_report, generate_csv_records_export, 
    generate_csv_monthly_summary, generate_csv_template
)
from services.dataset_profiler import MAX_DATASET_FILE_BYTES, MAX_DATASET_FILE_MB, profile_csv_dataset
from services.dataset_validator import build_column_mapping_plan, validate_and_prepare_cleaned_dataset
from services.dataset_analyzer import DATASET_TYPES, classify_dataset_type, analyze_universal_dataset
from services.dataset_carbon_integrator import integrate_carbon_accounting
from services.dataset_library import write_cleaned_csv_string, compare_datasets, generate_dataset_pdf_report

app = Flask(__name__)
_resolved_secret_key = (os.environ.get('SECRET_KEY') or '').strip() or 'carbon_ledger_institutional_secret_key_2026'
app.secret_key = _resolved_secret_key
app.config['SECRET_KEY'] = _resolved_secret_key
app.config['ENFORCE_TEST_LOGIN'] = False
app.config['ENFORCE_CSRF'] = False
app.config['MAX_CONTENT_LENGTH'] = MAX_DATASET_FILE_BYTES  # Configurable upload limit (default 50 MB)
DATASET_UPLOAD_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads', 'datasets')
os.makedirs(DATASET_UPLOAD_ROOT, exist_ok=True)

# Cookie security settings
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

app.jinja_env.globals['csrf_token'] = get_or_create_csrf_token

def _audit(action: str, resource_type: str, resource_id='', details: str = ''):
    """Helper to record an immutable audit trail entry for the current actor."""
    uid = session.get('user_id')
    user = get_user_by_id(uid) if uid else None
    log_audit_event(
        user_id=uid,
        actor_email=(user.get('email') if user else session.get('user_email', '')),
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
        ip_address=request.remote_addr or '',
        organization_id=(user.get('organization_id') if user else 1) or 1
    )

@app.before_request
def enforce_csrf_protection():
    """Validates CSRF tokens on state-changing HTTP requests in production or when enforced."""
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        should_enforce = (not app.config.get('TESTING')) or app.config.get('ENFORCE_CSRF', False)
        if not should_enforce:
            return

        # Check explicit headers first so multipart uploads do not buffer full bodies unnecessarily
        header_token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
        submitted = None
        source = 'none'
        if header_token:
            submitted = header_token
            source = 'header'
        elif request.is_json:
            json_body = request.get_json(silent=True)
            if isinstance(json_body, dict) and json_body.get('csrf_token'):
                submitted = json_body.get('csrf_token')
                source = 'json'
        if not submitted:
            form_token = request.form.get('csrf_token')
            if form_token:
                submitted = form_token
                source = 'form'

        if not validate_csrf_token(submitted):
            diag = diagnose_csrf_state(submitted, source=source)
            app.logger.warning(
                "CSRF validation rejected: method=%s path=%s source=%s has_session=%s has_session_csrf=%s has_submitted=%s multi_header=%s len_match=%s",
                request.method,
                request.path,
                diag['submitted_source'],
                diag['has_user_session'],
                diag['has_session_csrf'],
                diag['has_submitted_token'],
                diag['multiple_header_tokens'],
                diag['length_match'],
            )
            wants_json = (
                request.path.startswith('/api/')
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                or 'application/json' in (request.headers.get('Accept') or '')
            )
            if wants_json:
                return jsonify({'error': 'Invalid or missing CSRF token.'}), 403
            flash('Security check failed: invalid or missing CSRF token. Please retry.', 'error')
            return redirect(request.referrer or url_for('index')), 403

# Initialize database schema and factor catalog on app startup
with app.app_context():
    init_db()

@app.context_processor
def inject_global_metadata():
    """Provides common variables and current authenticated user across templates."""
    user = None
    user_id = session.get('user_id')
    if user_id:
        user = get_user_by_id(user_id)
    return {
        'app_name': 'Carbon Ledger',
        'tagline': 'Measure emissions. Understand impact. Plan a lower-carbon future.',
        'allowed_sources': ALLOWED_DATA_SOURCES,
        'current_user': user
    }

# ----------------------------------------------------
# 1. Authentication & User Profile Routes
# ----------------------------------------------------

@app.route('/login', methods=['GET', 'POST'])
def login():
    """Modern Minimalist Login Page (Inspired by ChatGPT aesthetics)."""
    if session.get('user_id'):
        return redirect(url_for('dashboard'))

    next_url = request.args.get('next', '')

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        remember_me = request.form.get('remember_me') == '1'
        client_ip = request.remote_addr or 'unknown'

        # Basic validations
        if not email or not password:
            flash('Both email address and password are required.', 'error')
            return render_template('auth/login.html', email=email)

        if not validate_email_format(email):
            flash('Please enter a valid email address.', 'error')
            return render_template('auth/login.html', email=email)

        # Rate limiting check against brute-force attacks
        rate_key = f"{client_ip}:{email}"
        allowed, retry_sec = check_login_rate_limit(rate_key)
        if not allowed:
            flash(f"Too many failed login attempts. For security, please wait {retry_sec} seconds before trying again.", 'error')
            return render_template('auth/login.html', email=email), 429

        user = get_user_by_email(email)
        if not user or not verify_password(user['password_hash'], password):
            record_failed_login(rate_key)
            flash('Invalid email address or password. Please try again.', 'error')
            return render_template('auth/login.html', email=email)

        if not user.get('is_active', 1):
            flash('This account is deactivated. Please contact support.', 'error')
            return render_template('auth/login.html', email=email)

        # Successful login
        reset_login_attempts(rate_key)
        session.clear()
        session['user_id'] = user['id']
        session['user_name'] = user['name']
        session['user_email'] = user['email']
        if remember_me:
            session.permanent = True
        rotate_csrf_token()
        
        update_user_last_login(user['id'])
        flash(f"Welcome back, {user['name']}!", 'success')

        # Prevent open redirect vulnerabilities
        if next_url and next_url.startswith('/'):
            return redirect(next_url)
        return redirect(url_for('dashboard'))

    return render_template('auth/login.html')

@app.route('/demo-login')
def demo_login():
    """Quick 1-click evaluation sign-in as Demo User (Green Horizon Institute)."""
    user = get_user_by_id(1)
    if not user:
        init_db()
        user = get_user_by_id(1)

    session.clear()
    session['user_id'] = 1
    session['user_name'] = user['name'] if user else 'Demo User'
    session['user_email'] = user['email'] if user else 'demo@example.com'
    rotate_csrf_token()
    update_user_last_login(1)
    flash('Signed in as Demo User (Green Horizon Institute). Explore the platform!', 'success')
    return redirect(url_for('dashboard'))

@app.route('/google-demo-login')
def google_demo_login():
    """Simulates authenticated Google SSO profile for evaluation/demonstration."""
    email = 'alex.mercer.google@example.org'
    user = get_user_by_email(email)
    if not user:
        user_id = create_user(
            name='Dr. Alex Mercer',
            email=email,
            password_hash=hash_password('GoogleOAuthDemo@2026'),
            organisation_name='Apex University Clean Energy Research',
            organisation_type='University / Educational Institution',
            country='India',
            sector='Higher Education'
        )
    else:
        user_id = user['id']

    session.clear()
    session['user_id'] = user_id
    session['user_name'] = 'Dr. Alex Mercer'
    session['user_email'] = email
    rotate_csrf_token()
    update_user_last_login(user_id)
    flash('Authenticated via Google Workspace (Simulated Single Sign-On Profile).', 'success')
    return redirect(url_for('dashboard'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    """New Account Registration Page."""
    if session.get('user_id'):
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        org_name = request.form.get('organisation_name', '').strip()
        org_type = request.form.get('organisation_type', '').strip()

        # Validation
        if not name or not email or not password or not confirm_password:
            flash('All required fields must be completed.', 'error')
            return render_template('auth/register.html', name=name, email=email, 
                                   organisation_name=org_name, organisation_type=org_type)

        if not validate_email_format(email):
            flash('Please enter a valid institutional or personal email address.', 'error')
            return render_template('auth/register.html', name=name, email=email, 
                                   organisation_name=org_name, organisation_type=org_type)

        is_strong, err_msg = validate_password_strength(password)
        if not is_strong:
            flash(err_msg, 'error')
            return render_template('auth/register.html', name=name, email=email, 
                                   organisation_name=org_name, organisation_type=org_type)

        if password != confirm_password:
            flash('Passwords do not match. Please re-enter carefully.', 'error')
            return render_template('auth/register.html', name=name, email=email, 
                                   organisation_name=org_name, organisation_type=org_type)

        # Check duplicate registration
        if get_user_by_email(email):
            flash('An account with this email address already exists. Please sign in.', 'error')
            return render_template('auth/register.html', name=name, email=email, 
                                   organisation_name=org_name, organisation_type=org_type)

        # Hash password and persist user
        pw_hash = hash_password(password)
        user_id = create_user(
            name=name,
            email=email,
            password_hash=pw_hash,
            organisation_name=org_name,
            organisation_type=org_type
        )

        # Automatically sign user in
        session.clear()
        session['user_id'] = user_id
        session['user_name'] = name
        session['user_email'] = email
        rotate_csrf_token()
        update_user_last_login(user_id)

        flash('Your account has been created successfully! Welcome to Carbon Ledger.', 'success')
        # Redirect to organisation profile onboarding
        return redirect(url_for('onboarding'))

    return render_template('auth/register.html')

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    """Password Recovery Workflow."""
    if session.get('user_id'):
        return redirect(url_for('dashboard'))

    reset_link = None
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()

        if not email or not validate_email_format(email):
            flash('Please enter a valid email address.', 'error')
            return render_template('auth/forgot_password.html', email=email)

        user = get_user_by_email(email)
        token = generate_reset_token(email, secret_key=app.secret_key)

        if user:
            t_hash = hash_token(token)
            expires_at = (datetime.now() + timedelta(hours=1)).isoformat()
            create_password_reset(user['id'], t_hash, expires_at)

        # Check SMTP configuration
        mail_server = os.environ.get('MAIL_SERVER')
        if mail_server:
            # When SMTP is live, deliver email silently without revealing registration status
            flash('If an account exists with this email address, password reset instructions have been sent.', 'info')
            return redirect(url_for('login'))
        else:
            # Explicit academic & evaluator transparency: do not pretend SMTP succeeded
            flash('Password reset token generated. In this demo/development environment without SMTP credentials, use the evaluation link below:', 'info')
            reset_link = url_for('reset_password_route', token=token)
            return render_template('auth/forgot_password.html', email=email, reset_link=reset_link)

    return render_template('auth/forgot_password.html', reset_link=reset_link)

@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password_route(token):
    """Secure Single-Use Password Reset Form."""
    if session.get('user_id'):
        return redirect(url_for('dashboard'))

    email = verify_reset_token(token, max_age=3600, secret_key=app.secret_key)
    if not email:
        flash('This password reset link is invalid or has expired. Please request a new one.', 'error')
        return redirect(url_for('forgot_password'))

    t_hash = hash_token(token)
    reset_rec = get_password_reset(t_hash)
    if not reset_rec or reset_rec.get('used'):
        flash('This password reset link has already been used or expired.', 'error')
        return redirect(url_for('forgot_password'))

    user = get_user_by_email(email)
    if not user:
        flash('Account not found.', 'error')
        return redirect(url_for('forgot_password'))

    if request.method == 'POST':
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        is_strong, err_msg = validate_password_strength(new_password)
        if not is_strong:
            flash(err_msg, 'error')
            return render_template('auth/reset_password.html', token=token, email=email)

        if new_password != confirm_password:
            flash('Passwords do not match.', 'error')
            return render_template('auth/reset_password.html', token=token, email=email)

        new_hash = hash_password(new_password)
        update_user_password(user['id'], new_hash)
        mark_password_reset_used(t_hash)

        flash('Password updated successfully! Please log in with your new credentials.', 'success')
        return redirect(url_for('login'))

    return render_template('auth/reset_password.html', token=token, email=email)

@app.route('/onboarding', methods=['GET', 'POST'])
@login_required
def onboarding():
    """Organisation Profile Onboarding Wizard."""
    user = get_user_by_id(session['user_id'])
    if request.method == 'POST':
        profile_data = {
            'organisation_name': request.form.get('organisation_name', '').strip(),
            'organisation_type': request.form.get('organisation_type', '').strip(),
            'country': request.form.get('country', '').strip(),
            'sector': request.form.get('sector', '').strip(),
            'org_size': request.form.get('org_size', '').strip(),
            'reporting_period': request.form.get('reporting_period', '').strip(),
            'electricity_source': request.form.get('electricity_source', '').strip()
        }
        update_user_profile(user['id'], profile_data)
        flash('Organisation profile updated successfully.', 'success')
        return redirect(url_for('dashboard'))

    return render_template('auth/onboarding.html', user=user)

@app.route('/profile', methods=['GET', 'POST'])
@app.route('/settings', methods=['GET', 'POST'])
@login_required
def profile():
    """Account Settings, Multi-Org Workspace, RBAC, Audit Logs & Backups."""
    user = get_user_by_id(session['user_id'])
    org_id = user.get('organization_id') or 1
    user_records = get_all_emissions(user_id=user['id'])
    user_co2e = sum(r['co2e'] for r in user_records)
    user_tonnes = kg_to_tonnes(user_co2e)

    if request.method == 'POST':
        action = request.form.get('action')

        if action == 'update_profile':
            name = request.form.get('name', '').strip()
            if not name:
                flash('Full name cannot be empty.', 'error')
                return redirect(url_for('profile'))

            profile_data = {
                'name': name,
                'organisation_name': request.form.get('organisation_name', '').strip(),
                'organisation_type': request.form.get('organisation_type', '').strip(),
                'country': request.form.get('country', '').strip(),
                'sector': request.form.get('sector', '').strip(),
                'org_size': request.form.get('org_size', '').strip(),
                'reporting_period': request.form.get('reporting_period', '').strip(),
                'electricity_source': request.form.get('electricity_source', '').strip()
            }
            update_user_profile(user['id'], profile_data)
            session['user_name'] = name
            _audit('PROFILE_UPDATED', 'user', user['id'], f"Updated organization profile ({profile_data['organisation_name']})")
            flash('Profile details updated successfully.', 'success')
            return redirect(url_for('profile'))

        elif action == 'change_password':
            curr_pwd = request.form.get('current_password', '')
            new_pwd = request.form.get('new_password', '')
            confirm_pwd = request.form.get('confirm_password', '')

            if not verify_password(user['password_hash'], curr_pwd):
                flash('Current password is incorrect.', 'error')
                return redirect(url_for('profile'))

            is_strong, err_msg = validate_password_strength(new_pwd)
            if not is_strong:
                flash(err_msg, 'error')
                return redirect(url_for('profile'))

            if new_pwd != confirm_pwd:
                flash('New passwords do not match.', 'error')
                return redirect(url_for('profile'))

            update_user_password(user['id'], hash_password(new_pwd))
            _audit('PASSWORD_CHANGED', 'user', user['id'], 'Updated account password')
            flash('Your password has been changed successfully.', 'success')
            return redirect(url_for('profile'))

        elif action == 'update_role':
            if (user.get('role') or 'admin') != 'admin':
                flash('Only organization admins can modify user roles.', 'error')
                return redirect(url_for('profile')), 403
            target_uid = request.form.get('target_user_id', type=int)
            new_role = request.form.get('new_role', '').strip()
            if target_uid and update_user_role(target_uid, new_role, org_id=org_id):
                _audit('USER_ROLE_UPDATED', 'user', target_uid, f"Role changed to {new_role}")
                flash(f"Updated member #{target_uid} role to '{new_role}'.", 'success')
            else:
                flash('Could not update role for target member.', 'error')
            return redirect(url_for('profile'))

        elif action == 'invite_member':
            if (user.get('role') or 'admin') != 'admin':
                flash('Only organization admins can add workspace members.', 'error')
                return redirect(url_for('profile')), 403
            member_name = request.form.get('member_name', '').strip()
            member_email = request.form.get('member_email', '').strip().lower()
            member_role = request.form.get('member_role', 'analyst').strip()
            if not member_name or not validate_email_format(member_email):
                flash('Provide a valid member name and email address.', 'error')
                return redirect(url_for('profile'))
            if get_user_by_email(member_email):
                flash('A user with this email already exists.', 'error')
                return redirect(url_for('profile'))
            new_uid = create_user(
                name=member_name,
                email=member_email,
                password_hash=hash_password('Welcome@2026!'),
                organisation_name=user.get('organisation_name', ''),
                organisation_type=user.get('organisation_type', ''),
                country=user.get('country', ''),
                sector=user.get('sector', ''),
                role=member_role,
                organization_id=org_id
            )
            _audit('MEMBER_ADDED', 'user', new_uid, f"Added {member_email} ({member_role}) to org #{org_id}")
            flash(f"Added {member_name} ({member_role}) to workspace.", 'success')
            return redirect(url_for('profile'))

    organization = get_organization_by_id(org_id)
    org_members = get_organization_members(org_id)
    audit_logs = get_audit_logs(organization_id=org_id, limit=25)

    return render_template(
        'profile.html',
        user=user,
        organization=organization,
        org_members=org_members,
        audit_logs=audit_logs,
        user_records_count=len(user_records),
        user_tonnes=user_tonnes
    )

@app.route('/settings/backup')
@login_required
@role_required('admin')
def settings_backup():
    """Exports sanitized JSON backup of workspace sustainability records & configuration."""
    import json as _json
    user = get_user_by_id(session['user_id'])
    org_id = (user.get('organization_id') if user else None) or 1
    payload = export_organization_backup(user_id=session['user_id'], organization_id=org_id)
    _audit('BACKUP_EXPORTED', 'organization', org_id, f"Exported JSON backup ({len(payload['emission_records'])} records)")
    return Response(
        _json.dumps(payload, indent=2, default=str),
        mimetype='application/json',
        headers={'Content-Disposition': f'attachment;filename=carbon_ledger_backup_org_{org_id}.json'}
    )

@app.route('/logout')
def logout():
    """Safely terminates user session and redirects to sign in."""
    session.clear()
    rotate_csrf_token()
    flash('You have been signed out successfully.', 'info')
    return redirect(url_for('login'))

# ----------------------------------------------------
# 2. Primary Application Pages (Protected)
# ----------------------------------------------------

@app.route('/')
def index():
    """Institutional UN-inspired Public Landing Page."""
    stats = get_emission_stats()
    all_records = get_all_emissions()
    factors = load_emission_factors()
    return render_template('index.html', 
                           total_emissions=stats['total_emissions'],
                           total_tonnes=kg_to_tonnes(stats['total_emissions']),
                           record_count=stats['total_count'],
                           factor_count=len(factors),
                           has_data=len(all_records) > 0)

@app.route('/dashboard')
@login_required
def dashboard():
    """Executive Sustainability Dashboard (User-Specific Inventory)."""
    user_id = session.get('user_id')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    
    all_records = get_all_emissions(user_id=user_id)
    agg = aggregate_emissions(all_records, date_from=date_from or None, date_to=date_to or None)
    
    target = get_latest_net_zero_target(user_id=user_id)
    reduction_progress = 0.0
    has_target = target is not None
    
    if has_target and target['baseline_emission'] > 0:
        required_reduction = target['baseline_emission'] - target['target_emission']
        if required_reduction > 0:
            reduction_achieved = target['baseline_emission'] - agg['total_kg']
            reduction_progress = max(0.0, min(100.0, (reduction_achieved / required_reduction) * 100.0))
        else:
            reduction_progress = 100.0

    recent_records = all_records[:8] if all_records else []
    top_recommendations = generate_recommendations(all_records)[:3] if all_records else []
    forecast_preview = predict_next_month(all_records) if all_records else {'has_sufficient_data': False}
    anomaly_summary = detect_activity_anomalies(all_records) if all_records else {'anomalies_flagged': 0}

    return render_template(
        'dashboard.html',
        total_emissions=agg['total_kg'],
        total_tonnes=agg['total_tonnes'],
        electricity_emissions=agg['groups'].get('electricity', 0.0),
        fuel_emissions=agg['groups'].get('fuel', 0.0),
        transport_emissions=agg['groups'].get('transportation', 0.0),
        waste_emissions=agg['groups'].get('waste', 0.0),
        thermal_emissions=agg['groups'].get('thermal', 0.0),
        other_emissions=agg['groups'].get('other', 0.0),
        scope_1_emissions=agg['scopes'].get('Scope 1', 0.0),
        scope_2_emissions=agg['scopes'].get('Scope 2', 0.0),
        scope_3_emissions=agg['scopes'].get('Scope 3', 0.0),
        scope_percentages=agg.get('scope_percentages', {}),
        data_quality_counts=agg.get('data_quality_counts', {}),
        data_quality_totals=agg.get('data_quality_totals', {}),
        date_range=agg.get('date_range', {}),
        monthly_series=agg.get('monthly_series', []),
        top_recommendations=top_recommendations,
        forecast_preview=forecast_preview,
        anomaly_count=anomaly_summary.get('anomalies_flagged', 0),
        reduction_progress=round(reduction_progress, 1),
        highest_source=agg['highest_category'] or 'None',
        highest_source_pct=round(agg['highest_category_pct'], 1),
        has_data=len(all_records) > 0,
        has_target=has_target,
        target=target,
        recent_records=recent_records,
        warnings=agg['data_quality_warnings'],
        date_from=date_from,
        date_to=date_to
    )

@app.route('/add-data', methods=['GET', 'POST'])
@login_required
@role_required('admin', 'analyst')
def add_data():
    """Manual Activity Entry Form."""
    user_id = session.get('user_id')
    categories = get_available_categories()
    if request.method == 'POST':
        date = request.form.get('date', '').strip()
        category = request.form.get('category', '').strip()
        activity_str = request.form.get('activity', '').strip()
        unit = request.form.get('unit', '').strip()
        data_source = request.form.get('data_source', 'Manual Entry').strip()
        boundary_override = request.form.get('boundary_override', '').strip() or None
        notes = request.form.get('notes', '').strip()

        ok, result, err = validate_activity_entry(date, category, activity_str, unit, data_source, notes, user_id=user_id)
        if not ok:
            flash(err, 'error')
            return redirect(url_for('add_data'))

        try:
            calc_result = calculate_emission(
                result['category'],
                result['activity'],
                result['unit'],
                data_source=result['data_source'],
                is_demo=1 if result.get('data_quality') == 'Synthetic Demo' else 0,
                boundary_override=boundary_override
            )
            is_demo_flag = 1 if calc_result['data_quality'] == 'Synthetic Demo' else 0
            record_id = insert_emission_record(
                date=result['date'],
                category=result['category'],
                activity=result['activity'],
                unit=calc_result['calc_unit'],
                emission_factor=calc_result['emission_factor'],
                co2e=calc_result['co2e'],
                data_source=result['data_source'],
                notes=result['notes'],
                factor_source=calc_result['source'],
                factor_version=calc_result['version'],
                scope=calc_result['scope'],
                factor_unit=calc_result['factor_unit'],
                region=calc_result['region'],
                factor_year=calc_result['year'],
                data_quality=calc_result['data_quality'],
                methodology_note=calc_result['methodology_formula'],
                is_demo=is_demo_flag,
                user_id=user_id
            )
            if result.get('duplicate_warning'):
                flash(result['duplicate_warning'], 'warning')
            _audit('ACTIVITY_CREATED', 'emission_record', record_id, f"{result['category']} {calc_result['co2e']} kg CO2e")
            flash(
                f"Activity logged ({calc_result['scope']} · {calc_result['data_quality']}): "
                f"{calc_result['methodology_formula']}",
                'success'
            )
            return redirect(url_for('history', highlight=record_id))
        except ValueError as e:
            flash(str(e), 'error')
            return redirect(url_for('add_data'))

    return render_template('add_data.html', categories=categories, sources=ALLOWED_DATA_SOURCES)

@app.route('/edit-data/<int:id>', methods=['GET', 'POST'])
@login_required
@role_required('admin', 'analyst')
def edit_data(id):
    """Edit an existing activity record."""
    user_id = session.get('user_id')
    record = get_emission_by_id(id, user_id=user_id)
    if not record:
        flash("Record not found or access restricted.", 'error')
        return redirect(url_for('history'))

    categories = get_available_categories()
    if request.method == 'POST':
        date = request.form.get('date', '').strip()
        category = request.form.get('category', '').strip()
        activity_str = request.form.get('activity', '').strip()
        unit = request.form.get('unit', '').strip()
        data_source = request.form.get('data_source', 'Manual Entry').strip()
        boundary_override = request.form.get('boundary_override', '').strip() or None
        notes = request.form.get('notes', '').strip()

        ok, result, err = validate_activity_entry(date, category, activity_str, unit, data_source, notes, user_id=user_id)
        if not ok:
            flash(err, 'error')
            return render_template('edit_data.html', record=record, categories=categories, sources=ALLOWED_DATA_SOURCES)

        try:
            calc_result = calculate_emission(
                result['category'],
                result['activity'],
                result['unit'],
                data_source=result['data_source'],
                is_demo=1 if result.get('data_quality') == 'Synthetic Demo' else 0,
                boundary_override=boundary_override
            )
            update_emission_record(
                id,
                date=result['date'],
                category=result['category'],
                activity=result['activity'],
                unit=calc_result['calc_unit'],
                emission_factor=calc_result['emission_factor'],
                co2e=calc_result['co2e'],
                data_source=result['data_source'],
                notes=result['notes'],
                user_id=user_id,
                scope=calc_result['scope'],
                factor_unit=calc_result['factor_unit'],
                region=calc_result['region'],
                factor_year=calc_result['year'],
                data_quality=calc_result['data_quality'],
                methodology_note=calc_result['methodology_formula'],
                factor_source=calc_result['source'],
                factor_version=calc_result['version']
            )
            _audit('ACTIVITY_UPDATED', 'emission_record', id, f"Updated {result['category']} to {calc_result['co2e']} kg CO2e")
            flash("Record updated successfully.", 'success')
            return redirect(url_for('history', highlight=id))
        except ValueError as e:
            flash(str(e), 'error')

    return render_template('edit_data.html', record=record, categories=categories, sources=ALLOWED_DATA_SOURCES)

@app.route('/delete-data/<int:id>', methods=['POST'])
@login_required
@role_required('admin', 'analyst')
def delete_record_route(id):
    """Deletes a specific activity record."""
    user_id = session.get('user_id')
    delete_emission(id, user_id=user_id)
    _audit('ACTIVITY_DELETED', 'emission_record', id, 'Deleted activity record')
    flash(f"Activity record #{id} removed.", 'info')
    return redirect(url_for('history'))

@app.route('/history')
@app.route('/activities')
@login_required
def history():
    """Activity Records Management with Filtering, Search, Pagination and CSV Import."""
    user_id = session.get('user_id')
    category = request.args.get('category')
    scope = request.args.get('scope')
    data_quality = request.args.get('data_quality')
    search_query = request.args.get('q', '').strip()
    month = request.args.get('month')
    date_from = request.args.get('date_from')
    date_to = request.args.get('date_to')
    demo_filter = request.args.get('is_demo')
    page = request.args.get('page', default=1, type=int) or 1
    if page < 1:
        page = 1
    per_page = 15

    highlight_ids = set()
    single_hl = request.args.get('highlight', type=int)
    if single_hl:
        highlight_ids.add(single_hl)
    multi_hl = request.args.get('highlights', '').strip()
    if multi_hl:
        for tok in multi_hl.split(','):
            if tok.strip().isdigit():
                highlight_ids.add(int(tok.strip()))

    is_demo_val = None
    if demo_filter == '1':
        is_demo_val = True
    elif demo_filter == '0':
        is_demo_val = False

    records = get_all_emissions(
        category=category or None,
        month=month or None,
        date_from=date_from or None,
        date_to=date_to or None,
        is_demo=is_demo_val,
        user_id=user_id,
        scope=scope or None,
        data_quality=data_quality or None,
        search_query=search_query or None
    )
    categories = get_available_categories()

    total_records_count = len(records)
    total_pages = max(1, (total_records_count + per_page - 1) // per_page)
    if page > total_pages:
        page = total_pages
    start_idx = (page - 1) * per_page
    paginated_records = records[start_idx:start_idx + per_page]

    total_co2e = sum(r['co2e'] for r in records)
    total_tonnes = kg_to_tonnes(total_co2e)
    anomaly_report = detect_activity_anomalies(records)

    return render_template(
        'history.html',
        records=paginated_records,
        total_records_count=total_records_count,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        highlight_ids=highlight_ids,
        categories=categories,
        total_co2e=round(total_co2e, 2),
        total_tonnes=total_tonnes,
        anomaly_report=anomaly_report,
        selected_category=category or '',
        selected_scope=scope or '',
        selected_data_quality=data_quality or '',
        search_query=search_query,
        selected_month=month or '',
        date_from=date_from or '',
        date_to=date_to or '',
        selected_demo=demo_filter or ''
    )

@app.route('/emission-factors')
def emission_factors_page():
    """Public Emission Factor Registry View with Search, Filtering and Version History."""
    factors = load_emission_factors()
    factor_versions = get_factor_versions()
    versions_by_cat = {}
    for fv in factor_versions:
        versions_by_cat.setdefault(fv['category'], []).append(fv)
    groups = sorted({info.get('group', 'Other') for info in factors.values()})
    return render_template(
        'emission_factors.html',
        factors=factors,
        factor_versions=factor_versions,
        versions_by_cat=versions_by_cat,
        groups=groups
    )

@app.route('/anomalies')
@login_required
def anomalies_page():
    """Isolation Forest Anomaly Detection & Persistent Audit Review Workflow."""
    user_id = session.get('user_id')
    status_filter = request.args.get('status', '').strip()
    records = get_all_emissions(user_id=user_id)
    reviews_map = get_anomaly_reviews_map(user_id=user_id)
    anomaly_report = detect_activity_anomalies(records, reviews_map=reviews_map)
    return render_template(
        'anomalies.html',
        anomaly_report=anomaly_report,
        status_filter=status_filter,
        total_records=len(records)
    )

@app.route('/anomalies/review/<int:record_id>', methods=['POST'])
@login_required
@role_required('admin', 'analyst')
def review_anomaly_route(record_id):
    """Persists auditor review status and notes for a flagged activity record."""
    user_id = session.get('user_id')
    record = get_emission_by_id(record_id, user_id=user_id)
    if not record:
        flash("Record not found or access restricted.", 'error')
        return redirect(url_for('anomalies_page'))

    status = request.form.get('review_status', 'Open').strip()
    auditor_note = request.form.get('auditor_note', '').strip()
    upsert_anomaly_review(record_id, status=status, auditor_note=auditor_note, user_id=user_id)
    _audit('ANOMALY_REVIEWED', 'anomaly_review', record_id, f"Status={status}")
    flash(f"Audit review for record #{record_id} marked '{status}'.", 'success')
    return redirect(url_for('anomalies_page'))

@app.route('/recommendations')
@login_required
def recommendations():
    """Explainable Recommendation Engine."""
    user_id = session.get('user_id')
    records = get_all_emissions(user_id=user_id)
    total_emissions = sum(r['co2e'] for r in records)
    recs = generate_recommendations(records)
    return render_template(
        'recommendations.html', 
        recommendations=recs, 
        total_emissions=round(total_emissions, 2),
        total_tonnes=kg_to_tonnes(total_emissions),
        has_data=len(records) > 0
    )

@app.route('/net-zero', methods=['GET', 'POST'])
@login_required
def net_zero():
    """Net-Zero Target and Scenario Planner."""
    user_id = session.get('user_id')

    if request.method == 'POST':
        action = request.form.get('action', 'set_target')
        
        if action == 'save_scenario':
            scenario_name = request.form.get('scenario_name', 'Custom Scenario').strip()
            target_year = int(request.form.get('scenario_target_year', 2030))
            elec_pct = float(request.form.get('sim_electricity', 0.0))
            fuel_pct = float(request.form.get('sim_fuel', 0.0))
            trans_pct = float(request.form.get('sim_transport', 0.0))
            waste_pct = float(request.form.get('sim_waste', 0.0))
            baseline_val = float(request.form.get('sim_baseline', 0.0))
            notes = request.form.get('scenario_notes', '').strip()

            target = get_latest_net_zero_target(user_id=user_id)
            target_pct = target['target_reduction_percentage'] if target else 50.0

            all_recs = get_all_emissions(user_id=user_id)
            stats = get_emission_stats(user_id=user_id)
            elec_sum = sum(r['co2e'] for r in all_recs if r['category'] in ('electricity', 'district_heat'))
            fuel_sum = sum(r['co2e'] for r in all_recs if r['category'] in ('petrol', 'diesel', 'fleet_car_petrol', 'fleet_car_diesel'))
            trans_sum = sum(r['co2e'] for r in all_recs if r['category'].startswith('transport_'))
            waste_sum = sum(r['co2e'] for r in all_recs if r['category'].startswith('waste_'))
            base_dict = {
                'electricity': elec_sum,
                'fuel': fuel_sum,
                'transportation': trans_sum,
                'waste': waste_sum,
                'other': 0.0
            }
            if baseline_val > 0:
                denom = max(1.0, stats['total_emissions'])
                for k in ('electricity', 'fuel', 'transportation', 'waste'):
                    base_dict[k] = baseline_val * (base_dict[k] / denom)

            sim_result = simulate_decarbonization_scenario(
                base_dict, target_pct, target_year, elec_pct, fuel_pct, trans_pct, waste_pct
            )

            insert_scenario(
                name=scenario_name,
                target_year=target_year,
                elec_pct=elec_pct,
                fuel_pct=fuel_pct,
                trans_pct=trans_pct,
                baseline_co2e=sim_result['baseline_total_kg'],
                scenario_co2e=sim_result['scenario_total_kg'],
                savings_co2e=sim_result['savings_kg'],
                gap_co2e=sim_result['remaining_gap_kg'],
                notes=notes,
                user_id=user_id,
                waste_pct=waste_pct
            )
            flash(f"Scenario '{scenario_name}' saved successfully!", 'success')
            return redirect(url_for('net_zero'))

        else:
            # Setting baseline and target
            try:
                baseline = float(request.form.get('baseline', 0))
                target_pct = float(request.form.get('target_pct', 0))
                target_year = int(request.form.get('target_year', 0))
                
                if baseline <= 0:
                    flash('Baseline emissions must be a positive number.', 'error')
                    return redirect(url_for('net_zero'))
                if not (0 < target_pct <= 100):
                    flash('Reduction percentage must be between 1 and 100.', 'error')
                    return redirect(url_for('net_zero'))
                
                target_emission = round(baseline * (1 - target_pct / 100), 2)
                insert_net_zero_target(baseline, target_emission, target_pct, target_year, user_id=user_id)
                flash('Net-zero target updated successfully!', 'success')
                return redirect(url_for('net_zero'))
            except (ValueError, TypeError):
                flash('Please enter valid numeric values.', 'error')
                return redirect(url_for('net_zero'))
        
    target = get_latest_net_zero_target(user_id=user_id)
    plan = None
    all_records = get_all_emissions(user_id=user_id)
    stats = get_emission_stats(user_id=user_id)
    current_emission = stats['total_emissions']
    
    if target:
        try:
            plan = calculate_net_zero_plan(
                target['baseline_emission'], 
                target['target_reduction_percentage'], 
                target['target_year'], 
                current_emission
            )
        except ValueError:
            plan = None

    # Compute baseline category breakdown for the interactive simulation
    elec_base = sum(r['co2e'] for r in all_records if r['category'] in ('electricity', 'district_heat'))
    fuel_base = sum(r['co2e'] for r in all_records if r['category'] in ('petrol', 'diesel', 'fleet_car_petrol', 'fleet_car_diesel'))
    trans_base = sum(r['co2e'] for r in all_records if r['category'].startswith('transport_'))
    waste_base = sum(r['co2e'] for r in all_records if r['category'].startswith('waste_'))
    other_base = max(0.0, current_emission - (elec_base + fuel_base + trans_base + waste_base))

    base_emissions_dict = {
        'electricity': elec_base if elec_base > 0 else (target['baseline_emission'] * 0.50 if target else 1000.0),
        'fuel': fuel_base if fuel_base > 0 else (target['baseline_emission'] * 0.25 if target else 500.0),
        'transportation': trans_base if trans_base > 0 else (target['baseline_emission'] * 0.18 if target else 300.0),
        'waste': waste_base if waste_base > 0 else (target['baseline_emission'] * 0.07 if target and current_emission == 0 else 0.0),
        'other': other_base
    }

    sim_target_pct = target['target_reduction_percentage'] if target else 50.0
    sim_target_year = target['target_year'] if target else 2030
    simulation = simulate_decarbonization_scenario(
        base_emissions_dict, sim_target_pct, sim_target_year,
        elec_reduction_pct=20.0, fuel_reduction_pct=15.0, transport_reduction_pct=15.0, waste_reduction_pct=25.0
    )

    saved_scenarios = get_all_scenarios(user_id=user_id)

    return render_template(
        'net_zero.html', 
        plan=plan, 
        has_plan=target is not None, 
        target=target,
        current_emission=current_emission,
        simulation=simulation,
        saved_scenarios=saved_scenarios,
        base_dict=base_emissions_dict
    )

@app.route('/delete-scenario/<int:id>', methods=['POST'])
@login_required
def delete_scenario_route(id):
    """Deletes a saved decarbonization scenario."""
    user_id = session.get('user_id')
    delete_scenario(id, user_id=user_id)
    flash("Scenario removed.", 'info')
    return redirect(url_for('net_zero'))

@app.route('/prediction')
@app.route('/forecasting')
@login_required
def prediction():
    """Research and Machine-Learning Forecasting Lab."""
    user_id = session.get('user_id')
    records = get_all_emissions(user_id=user_id)
    pred_quick = predict_next_month(records)
    
    benchmark = request.args.get('benchmark', 'inventory')
    horizon = request.args.get('horizon', default=3, type=int) or 3
    if horizon not in (3, 6, 12):
        horizon = max(1, min(12, horizon))
    
    if benchmark == 'bdg2':
        bench_records = load_bdg2_benchmark_dataset()
        exp_result = run_forecasting_experiment(
            bench_records, 
            dataset_type='BDG2 Empirical Benchmark (Bear_education_Maryjane, 24 Mo)',
            horizon=horizon
        )
    elif benchmark == 'synthetic':
        bench_records = generate_synthetic_benchmark_dataset(num_months=24)
        exp_result = run_forecasting_experiment(
            bench_records, 
            dataset_type='Synthetic Benchmark (24 Mo)',
            horizon=horizon
        )
    else:
        exp_result = run_forecasting_experiment(
            records, 
            dataset_type='Historical Inventory Records',
            horizon=horizon
        )

    return render_template(
        'prediction.html', 
        prediction=pred_quick, 
        experiment=exp_result,
        benchmark_mode=benchmark,
        selected_horizon=horizon,
        use_synthetic=(benchmark == 'synthetic')
    )

@app.route('/reports')
@login_required
def reports_page():
    """Reporting Center & Audit Preview."""
    user_id = session.get('user_id')
    user = get_user_by_id(user_id) if user_id else None
    org_name = (user.get('organisation_name') if user else None) or "Carbon Ledger Organization"
    records = get_all_emissions(user_id=user_id)
    agg = aggregate_emissions(records)
    target = get_latest_net_zero_target(user_id=user_id)
    recs = generate_recommendations(records)
    scenarios = get_all_scenarios(user_id=user_id)
    reviews_map = get_anomaly_reviews_map(user_id=user_id)
    anomaly_report = detect_activity_anomalies(records, reviews_map=reviews_map)
    
    return render_template(
        'reports.html',
        records=records,
        aggregation=agg,
        target=target,
        recommendations=recs,
        scenarios=scenarios,
        anomaly_report=anomaly_report,
        org_name=org_name
    )

@app.route('/reports/download-pdf')
@login_required
def download_pdf():
    """Downloads formal sustainability inventory PDF report."""
    user_id = session.get('user_id')
    user = get_user_by_id(user_id) if user_id else None
    org_name = (user.get('organisation_name') if user else None) or "Academic Facility Prototype"
    user_email = (user.get('email') if user else None) or "sustainability@carbonledger.local"

    records = get_all_emissions(user_id=user_id)
    agg = aggregate_emissions(records)
    target = get_latest_net_zero_target(user_id=user_id)
    recs = generate_recommendations(records)
    scenarios = get_all_scenarios(user_id=user_id)
    reviews_map = get_anomaly_reviews_map(user_id=user_id)
    anomaly_report = detect_activity_anomalies(records, reviews_map=reviews_map)
    
    exp_result = run_forecasting_experiment(records)
    
    pdf_buffer = generate_pdf_report({
        'records': records,
        'aggregation': agg,
        'target': target,
        'recommendations': recs,
        'scenarios': scenarios,
        'forecast': exp_result,
        'anomaly_report': anomaly_report
    }, org_name=org_name, user_email=user_email)
    
    return send_file(
        pdf_buffer,
        as_attachment=True,
        download_name="Carbon_Ledger_Sustainability_Report.pdf",
        mimetype="application/pdf"
    )

@app.route('/reports/download-csv')
@login_required
def download_csv_records():
    """Downloads detailed activity records as CSV."""
    user_id = session.get('user_id')
    records = get_all_emissions(user_id=user_id)
    csv_str = generate_csv_records_export(records)
    return Response(
        csv_str,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=carbon_ledger_activities.csv"}
    )

@app.route('/reports/download-monthly-csv')
@login_required
def download_csv_monthly():
    """Downloads aggregated monthly emissions as CSV."""
    user_id = session.get('user_id')
    records = get_all_emissions(user_id=user_id)
    agg = aggregate_emissions(records)
    csv_str = generate_csv_monthly_summary(agg['monthly_series'])
    return Response(
        csv_str,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=carbon_ledger_monthly_summary.csv"}
    )

@app.route('/download-template')
def download_template():
    """Downloads CSV upload template with guidance rows."""
    tmpl = generate_csv_template()
    return Response(
        tmpl,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=carbon_activity_upload_template.csv"}
    )

@app.route('/api/preview-csv', methods=['POST'])
@login_required
def api_preview_csv():
    """Validates and previews CSV activity rows without writing to SQLite."""
    user_id = session.get('user_id')
    if 'file' not in request.files:
        return jsonify({'error': 'No file part provided in upload.'}), 400

    file = request.files['file']
    if not file or file.filename == '':
        return jsonify({'error': 'No file selected for preview.'}), 400

    if not file.filename.lower().endswith('.csv'):
        return jsonify({'error': 'Only .csv files are supported.'}), 400

    try:
        content = file.read().decode('utf-8-sig', errors='replace')
        valid_rows, errors, warnings = validate_csv_content(content, user_id=user_id)

        preview_rows = []
        total_preview_co2e = 0.0
        for idx, r in enumerate(valid_rows, start=1):
            calc = calculate_emission(
                r['category'], r['activity'], r['unit'],
                data_source=r['data_source'],
                is_demo=1 if r.get('data_quality') == 'Synthetic Demo' else 0
            )
            total_preview_co2e += calc['co2e']
            preview_rows.append({
                'row_index': idx,
                'date': r['date'],
                'category': r['category'],
                'activity': r['activity'],
                'input_unit': r['unit'],
                'calc_unit': calc['calc_unit'],
                'emission_factor': calc['emission_factor'],
                'co2e': calc['co2e'],
                'scope': calc['scope'],
                'data_source': r['data_source'],
                'data_quality': calc['data_quality'],
                'methodology_formula': calc['methodology_formula'],
                'source': calc['source'],
                'notes': r.get('notes', '')
            })

        return jsonify({
            'valid_count': len(preview_rows),
            'error_count': len(errors),
            'warning_count': len(warnings),
            'total_preview_co2e': round(total_preview_co2e, 2),
            'errors': errors,
            'warnings': warnings,
            'rows': preview_rows[:50],
            'truncated': len(preview_rows) > 50
        })
    except Exception as e:
        return jsonify({'error': f'Error parsing CSV preview: {str(e)}'}), 400

@app.route('/upload-csv', methods=['POST'])
@login_required
@role_required('admin', 'analyst')
def upload_csv():
    """Handles bulk CSV activity data upload with validation."""
    user_id = session.get('user_id')
    is_xhr = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if 'file' not in request.files:
        msg = "No file part provided in upload."
        if is_xhr:
            return jsonify({'status': 'error', 'error': msg}), 400
        flash(msg, 'error')
        return redirect(url_for('history'))
        
    file = request.files['file']
    if file.filename == '':
        msg = "No file selected for upload."
        if is_xhr:
            return jsonify({'status': 'error', 'error': msg}), 400
        flash(msg, 'error')
        return redirect(url_for('history'))

    if not file.filename.lower().endswith('.csv'):
        msg = "Only .csv files are supported."
        if is_xhr:
            return jsonify({'status': 'error', 'error': msg}), 400
        flash(msg, 'error')
        return redirect(url_for('history'))

    try:
        content = file.read().decode('utf-8-sig', errors='replace')
        valid_rows, errors, warnings = validate_csv_content(content, user_id=user_id)
        
        if errors:
            msg = f"CSV import failed with {len(errors)} error(s): {errors[0]}"
            if is_xhr:
                return jsonify({'status': 'error', 'error': msg, 'errors': errors}), 400
            flash(msg, 'error')
            return redirect(url_for('history'))

        if not valid_rows:
            msg = "No valid activity records found in CSV."
            if is_xhr:
                return jsonify({'status': 'error', 'error': msg}), 400
            flash(msg, 'warning')
            return redirect(url_for('history'))

        inserted_ids = []
        for r in valid_rows:
            calc = calculate_emission(
                r['category'], r['activity'], r['unit'],
                data_source=r['data_source'],
                is_demo=1 if r.get('data_quality') == 'Synthetic Demo' else 0
            )
            rec_id = insert_emission_record(
                date=r['date'],
                category=r['category'],
                activity=r['activity'],
                unit=calc['calc_unit'],
                emission_factor=calc['emission_factor'],
                co2e=calc['co2e'],
                data_source=r['data_source'],
                notes=r['notes'],
                factor_source=calc['source'],
                factor_version=calc['version'],
                scope=calc['scope'],
                factor_unit=calc['factor_unit'],
                region=calc['region'],
                factor_year=calc['year'],
                data_quality=calc['data_quality'],
                methodology_note=calc['methodology_formula'],
                is_demo=1 if calc['data_quality'] == 'Synthetic Demo' else 0,
                user_id=user_id
            )
            if rec_id:
                inserted_ids.append(str(rec_id))

        inserted_count = len(inserted_ids)
        _audit('CSV_IMPORTED', 'emission_record', ','.join(inserted_ids[:10]), f"Imported {inserted_count} CSV rows")
        msg = f"Successfully imported {inserted_count} activity records from CSV."
        if warnings:
            msg += f" Note: {len(warnings)} duplicate warning(s) flagged."
        flash(msg, 'success')
        redirect_target = url_for('history', highlights=','.join(inserted_ids[:25]))
        if is_xhr:
            return jsonify({
                'status': 'ok',
                'inserted_count': inserted_count,
                'warnings': warnings,
                'message': msg,
                'redirect_url': redirect_target
            })
        return redirect(redirect_target)
    except Exception as e:
        msg = f"Error processing CSV: {str(e)}"
        if is_xhr:
            return jsonify({'status': 'error', 'error': msg}), 500
        flash(msg, 'error')
        return redirect(url_for('history'))

@app.route('/dataset-intelligence')
@login_required
def dataset_intelligence_page():
    """Universal CSV Dataset Intelligence Studio (9-step workflow & library)."""
    user_id = session.get('user_id')
    user = get_user_by_id(user_id) if user_id else None
    org_id = (user.get('organization_id') if user else None) or 1
    saved_datasets = list_uploaded_datasets(org_id)
    max_mb = max(1, int((app.config.get('MAX_CONTENT_LENGTH') or MAX_DATASET_FILE_BYTES) // (1024 * 1024)))
    return render_template(
        'dataset_intelligence.html',
        dataset_types=DATASET_TYPES,
        saved_datasets=saved_datasets,
        max_dataset_mb=max_mb,
    )

def _staging_file_path(org_id: int, staging_id: str) -> str:
    clean_id = re.sub(r'[^a-zA-Z0-9_-]', '', str(staging_id or ''))
    if not clean_id:
        raise ValueError("Invalid dataset staging identifier.")
    org_dir = os.path.join(DATASET_UPLOAD_ROOT, f"org_{int(org_id or 1)}", "staging")
    os.makedirs(org_dir, exist_ok=True)
    return os.path.join(org_dir, f"{clean_id}.bin")

@app.route('/api/dataset-intelligence/profile', methods=['POST'])
@login_required
def api_dataset_intelligence_profile():
    """Uploads, safely validates, profiles, classifies, and prepares mapping options for any CSV."""
    user_id = session.get('user_id')
    user = get_user_by_id(user_id) if user_id else None
    org_id = (user.get('organization_id') if user else None) or 1
    max_bytes = int(app.config.get('MAX_CONTENT_LENGTH') or MAX_DATASET_FILE_BYTES)
    max_mb = round(max_bytes / (1024 * 1024), 1)

    if request.content_length and request.content_length > max_bytes:
        actual_mb = round(request.content_length / (1024 * 1024), 2)
        app.logger.warning(
            "Dataset profile rejected (Content-Length %s MB > %s MB limit) org_id=%s",
            actual_mb, max_mb, org_id,
        )
        return jsonify({
            'error': f"Uploaded payload ({actual_mb} MB) exceeds the {max_mb:g} MB upload limit. Please reduce file size or split by time period."
        }), 413

    if 'file' not in request.files:
        return jsonify({'error': 'No dataset file provided.'}), 400
    file = request.files['file']
    filename = secure_filename(file.filename or '') or file.filename
    intended_type = request.form.get('intended_type', 'auto').strip()

    # Check stream size before reading into memory
    stream = file.stream
    stream_size = None
    try:
        pos = stream.tell()
        stream.seek(0, os.SEEK_END)
        stream_size = stream.tell()
        stream.seek(pos)
    except Exception:
        stream_size = None

    if stream_size is not None and stream_size > max_bytes:
        actual_mb = round(stream_size / (1024 * 1024), 2)
        app.logger.warning(
            "Dataset profile rejected (stream %s MB > %s MB) filename=%s org_id=%s",
            actual_mb, max_mb, filename, org_id,
        )
        return jsonify({
            'error': f"File '{filename}' ({actual_mb} MB) exceeds the {max_mb:g} MB upload limit."
        }), 413

    raw_bytes = file.read()

    try:
        profile = profile_csv_dataset(raw_bytes, filename=filename, preview_limit=20, max_bytes=max_bytes)
        from services.dataset_validator import compute_schema_signature
        sig = compute_schema_signature(profile['headers'])
        saved_tpl = get_confirmed_mapping_template(org_id, sig)
        mapping_plan = build_column_mapping_plan(profile, saved_mapping=saved_tpl)
        classification = classify_dataset_type(profile, mapping_plan, intended_type=intended_type)
        validation_preview = validate_and_prepare_cleaned_dataset(profile, mapping_plan, apply_cleaning=False)

        staging_id = f"stg_{uuid.uuid4().hex[:16]}"
        staged_path = _staging_file_path(org_id, staging_id)
        with open(staged_path, 'wb') as f_out:
            f_out.write(raw_bytes)
        meta_path = staged_path + '.meta.json'
        with open(meta_path, 'w', encoding='utf-8') as f_meta:
            json.dump({'filename': filename, 'user_id': user_id, 'org_id': org_id}, f_meta)

        profile_public = {k: v for k, v in profile.items() if k != 'clean_csv_text'}
        val_public = {k: v for k, v in validation_preview.items() if k != 'cleaned_rows'}
        return jsonify({
            'staging_id': staging_id,
            'profile': profile_public,
            'mapping_plan': mapping_plan,
            'classification': classification,
            'validation_preview': val_public,
        })
    except ValueError as exc:
        app.logger.warning(
            "Dataset profiling validation error filename=%s size_bytes=%s org_id=%s reason=%s",
            filename, len(raw_bytes), org_id, str(exc),
        )
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        app.logger.exception(
            "Unexpected dataset profiling failure filename=%s size_bytes=%s org_id=%s exc_type=%s",
            filename, len(raw_bytes), org_id, type(exc).__name__,
        )
        return jsonify({'error': f"Dataset profiling failed ({type(exc).__name__}): {str(exc)}"}), 500

@app.route('/api/dataset-intelligence/analyze', methods=['POST'])
@login_required
def api_dataset_intelligence_analyze():
    """Applies user column mappings & cleaning preview, then runs universal & carbon analytics."""
    user_id = session.get('user_id')
    user = get_user_by_id(user_id) if user_id else None
    org_id = (user.get('organization_id') if user else None) or 1
    data = request.get_json(silent=True) or {}

    staging_id = data.get('staging_id', '')
    user_overrides = data.get('user_overrides') or {}
    apply_cleaning = bool(data.get('apply_cleaning', True))
    remember_mapping = bool(data.get('remember_mapping', False))
    intended_type = str(data.get('intended_type', 'auto')).strip()

    try:
        staged_path = _staging_file_path(org_id, staging_id)
        meta_path = staged_path + '.meta.json'
        if not os.path.exists(staged_path) or not os.path.exists(meta_path):
            return jsonify({'error': 'Staged dataset not found or belongs to another organization.'}), 404
        with open(meta_path, 'r', encoding='utf-8') as f_meta:
            meta = json.load(f_meta)
        with open(staged_path, 'rb') as f_in:
            raw_bytes = f_in.read()

        profile = profile_csv_dataset(raw_bytes, filename=meta.get('filename', 'dataset.csv'), preview_limit=20)
        from services.dataset_validator import compute_schema_signature
        saved_tpl = get_confirmed_mapping_template(org_id, compute_schema_signature(profile['headers']))
        mapping_plan = build_column_mapping_plan(profile, user_overrides=user_overrides, saved_mapping=saved_tpl)

        if remember_mapping and user_overrides and ((user.get('role') if user else 'admin') in ('admin', 'analyst')):
            save_confirmed_mapping_template(org_id, user_id or 1, mapping_plan['schema_signature'], user_overrides)

        validation_result = validate_and_prepare_cleaned_dataset(profile, mapping_plan, apply_cleaning=apply_cleaning)
        analysis = analyze_universal_dataset(profile, mapping_plan, validation_result, intended_type=intended_type)
        carbon = integrate_carbon_accounting(profile, mapping_plan, validation_result, analysis)

        val_public = {k: v for k, v in validation_result.items() if k != 'cleaned_rows'}
        scatter_rows = validation_result.get('cleaned_rows', [])[:400]
        carbon_public = {k: v for k, v in carbon.items() if k != 'all_calculated_records'}

        # Persist raw untouched CSV + cleaned analytical CSV + library metadata for organization
        dataset_id = data.get('dataset_id')
        save_to_library = bool(data.get('save_to_library', True))
        meta_input = data.get('metadata') or {}
        run_id = None

        if save_to_library and ((user.get('role') if user else 'admin') in ('admin', 'analyst')):
            org_dir = os.path.join(DATASET_UPLOAD_ROOT, f"org_{int(org_id)}")
            os.makedirs(org_dir, exist_ok=True)
            cleaned_csv_str = write_cleaned_csv_string(profile['headers'], validation_result.get('cleaned_rows', []))
            cleaned_rel = os.path.join(f"org_{int(org_id)}", f"cleaned_{uuid.uuid4().hex[:12]}.csv")
            with open(os.path.join(DATASET_UPLOAD_ROOT, cleaned_rel), 'w', encoding='utf-8', newline='') as f_cln:
                f_cln.write(cleaned_csv_str)

            if dataset_id:
                existing_ds = get_uploaded_dataset(int(dataset_id), org_id)
                if not existing_ds:
                    return jsonify({'error': 'Target dataset not found in this organization.'}), 404
                dataset_id = int(dataset_id)
            else:
                raw_rel = os.path.join(f"org_{int(org_id)}", f"raw_{uuid.uuid4().hex[:12]}.csv")
                with open(os.path.join(DATASET_UPLOAD_ROOT, raw_rel), 'wb') as f_raw:
                    f_raw.write(raw_bytes)
                cls_info = analysis['classification']
                dr = profile.get('date_range', {})
                default_period = f"{dr.get('min_date', '')[:10]} to {dr.get('max_date', '')[:10]}" if dr.get('min_date') else ''
                dataset_id = create_uploaded_dataset({
                    'organization_id': org_id,
                    'user_id': user_id or 1,
                    'title': (meta_input.get('title') or meta.get('filename') or 'Uploaded CSV').strip(),
                    'description': (meta_input.get('description') or '').strip(),
                    'original_filename': meta.get('filename', 'dataset.csv'),
                    'stored_rel_path': raw_rel,
                    'size_bytes': profile['file_info']['size_bytes'],
                    'encoding': profile['file_info']['encoding'],
                    'delimiter': profile['file_info']['delimiter'],
                    'row_count': profile['shape']['row_count'],
                    'column_count': profile['shape']['column_count'],
                    'dataset_type': cls_info['dataset_type'],
                    'dataset_type_label': cls_info['dataset_type_label'],
                    'source_org': (meta_input.get('source_org') or '').strip(),
                    'source_url': (meta_input.get('source_url') or '').strip(),
                    'download_date': (meta_input.get('download_date') or '').strip(),
                    'geographic_coverage': (meta_input.get('geographic_coverage') or '').strip(),
                    'reporting_period': (meta_input.get('reporting_period') or default_period).strip(),
                    'license_notes': (meta_input.get('license_notes') or '').strip(),
                    'quality_score': val_public.get('quality_score', 100.0),
                    'schema_signature': mapping_plan['schema_signature'],
                }, mapping_plan['mappings'])

            run_id = insert_dataset_analysis_run(dataset_id, org_id, user_id or 1, {
                'apply_cleaning': apply_cleaning,
                'valid_count': val_public['valid_count'],
                'review_count': val_public['review_count'],
                'rejected_count': val_public['rejected_count'],
                'quality_score': val_public['quality_score'],
                'quality_report': val_public,
                'analysis_summary': analysis,
                'carbon_summary': carbon_public,
                'cleaned_csv_rel_path': cleaned_rel,
                'dataset_type': analysis['classification']['dataset_type'],
                'dataset_type_label': analysis['classification']['dataset_type_label'],
            }, mappings_list=mapping_plan['mappings'])
            _audit('DATASET_ANALYZED', 'uploaded_dataset', dataset_id, f"Analyzed '{meta.get('filename')}' ({analysis['classification']['dataset_type']})")

        return jsonify({
            'staging_id': staging_id,
            'dataset_id': dataset_id,
            'run_id': run_id,
            'filename': meta.get('filename', 'dataset.csv'),
            'mapping_plan': mapping_plan,
            'validation_summary': val_public,
            'analysis': analysis,
            'carbon_accounting': carbon_public,
            'scatter_rows': scatter_rows,
        })
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'error': f'Dataset analysis failed: {str(exc)}'}), 500

@app.route('/api/dataset-intelligence/datasets', methods=['GET'])
@login_required
def api_dataset_library_list():
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    return jsonify({'datasets': list_uploaded_datasets(org_id)})

@app.route('/api/dataset-intelligence/datasets/<int:dataset_id>', methods=['GET'])
@login_required
def api_dataset_library_detail(dataset_id):
    """Reopens a saved dataset with its profile preview, mappings, latest run, and scatter sample."""
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    ds = get_uploaded_dataset(dataset_id, org_id)
    if not ds:
        return jsonify({'error': 'Dataset not found in your organization workspace.'}), 404
    latest_run = get_latest_dataset_analysis_run(dataset_id, org_id)
    history_runs = get_dataset_analysis_history(dataset_id, org_id)

    raw_full = os.path.join(DATASET_UPLOAD_ROOT, ds['stored_rel_path'])
    preview_profile = None
    scatter_rows = []
    if os.path.exists(raw_full):
        with open(raw_full, 'rb') as f_raw:
            raw_bytes = f_raw.read()
        prof = profile_csv_dataset(raw_bytes, filename=ds['original_filename'], preview_limit=20)
        preview_profile = {k: v for k, v in prof.items() if k != 'clean_csv_text'}
        saved_map_dict = {
            m['column_name']: {'semantic_role': m['selected_role'], 'unit': m['selected_unit']}
            for m in ds.get('mappings', [])
        }
        plan = build_column_mapping_plan(prof, saved_mapping=saved_map_dict)
        val = validate_and_prepare_cleaned_dataset(
            prof, plan, apply_cleaning=bool((latest_run or {}).get('apply_cleaning', 1))
        )
        scatter_rows = val.get('cleaned_rows', [])[:400]
    else:
        plan = {'mappings': ds.get('mappings', [])}

    return jsonify({
        'dataset': ds,
        'profile': preview_profile,
        'mapping_plan': plan,
        'latest_run': latest_run,
        'history': history_runs,
        'scatter_rows': scatter_rows,
    })

@app.route('/api/dataset-intelligence/datasets/<int:dataset_id>/delete', methods=['POST'])
@login_required
@role_required('admin', 'analyst')
def api_dataset_library_delete(dataset_id):
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    deleted = delete_uploaded_dataset(dataset_id, org_id)
    if not deleted:
        return jsonify({'error': 'Dataset not found in your organization.'}), 404
    for rel in [deleted.get('stored_rel_path')] + list(deleted.get('cleaned_paths', [])):
        if rel:
            fpath = os.path.join(DATASET_UPLOAD_ROOT, rel)
            if os.path.exists(fpath):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
    _audit('DATASET_DELETED', 'uploaded_dataset', dataset_id, 'Deleted saved dataset & files')
    return jsonify({'status': 'deleted', 'dataset_id': dataset_id})

@app.route('/api/dataset-intelligence/compare', methods=['POST'])
@login_required
def api_dataset_library_compare():
    """Compatibility-checked side-by-side comparison of two datasets in the same organization."""
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    data = request.get_json(silent=True) or {}
    id_a = data.get('dataset_id_a')
    id_b = data.get('dataset_id_b')
    if not id_a or not id_b:
        return jsonify({'error': 'Select two datasets to compare.'}), 400
    ds_a = get_uploaded_dataset(int(id_a), org_id)
    ds_b = get_uploaded_dataset(int(id_b), org_id)
    if not ds_a or not ds_b:
        return jsonify({'error': 'One or both datasets not found in your organization.'}), 404
    run_a = get_latest_dataset_analysis_run(int(id_a), org_id)
    run_b = get_latest_dataset_analysis_run(int(id_b), org_id)
    return jsonify(compare_datasets(ds_a, run_a, ds_b, run_b))

@app.route('/dataset-intelligence/<int:dataset_id>/export/cleaned-csv')
@login_required
def export_dataset_cleaned_csv(dataset_id):
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    ds = get_uploaded_dataset(dataset_id, org_id)
    run = get_latest_dataset_analysis_run(dataset_id, org_id)
    if not ds or not run or not run.get('cleaned_csv_rel_path'):
        flash('Cleaned dataset file not found.', 'error')
        return redirect(url_for('dataset_intelligence_page'))
    full_path = os.path.join(DATASET_UPLOAD_ROOT, run['cleaned_csv_rel_path'])
    if not os.path.exists(full_path):
        flash('Cleaned CSV artifact is missing on disk.', 'error')
        return redirect(url_for('dataset_intelligence_page'))
    return send_file(full_path, as_attachment=True, download_name=f"cleaned_{secure_filename(ds['original_filename'])}", mimetype='text/csv')

@app.route('/dataset-intelligence/<int:dataset_id>/export/raw-csv')
@login_required
def export_dataset_raw_csv(dataset_id):
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    ds = get_uploaded_dataset(dataset_id, org_id)
    if not ds or not ds.get('stored_rel_path'):
        flash('Original dataset file not found.', 'error')
        return redirect(url_for('dataset_intelligence_page'))
    full_path = os.path.join(DATASET_UPLOAD_ROOT, ds['stored_rel_path'])
    if not os.path.exists(full_path):
        flash('Original CSV file is missing on disk.', 'error')
        return redirect(url_for('dataset_intelligence_page'))
    return send_file(full_path, as_attachment=True, download_name=secure_filename(ds['original_filename']), mimetype='text/csv')

@app.route('/dataset-intelligence/<int:dataset_id>/export/json')
@login_required
def export_dataset_analysis_json(dataset_id):
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    ds = get_uploaded_dataset(dataset_id, org_id)
    run = get_latest_dataset_analysis_run(dataset_id, org_id)
    if not ds or not run:
        return jsonify({'error': 'Dataset analysis not found.'}), 404
    payload = {
        'dataset': ds,
        'quality_report': run.get('quality_report'),
        'analysis_summary': run.get('analysis_summary'),
        'carbon_summary': run.get('carbon_summary'),
    }
    return Response(
        json.dumps(payload, indent=2, default=str),
        mimetype='application/json',
        headers={'Content-Disposition': f"attachment;filename=dataset_{dataset_id}_analysis.json"}
    )

@app.route('/dataset-intelligence/<int:dataset_id>/export/pdf')
@login_required
def export_dataset_pdf(dataset_id):
    user = get_user_by_id(session.get('user_id'))
    org_id = (user.get('organization_id') if user else None) or 1
    ds = get_uploaded_dataset(dataset_id, org_id)
    run = get_latest_dataset_analysis_run(dataset_id, org_id)
    if not ds or not run:
        flash('Dataset analysis not found.', 'error')
        return redirect(url_for('dataset_intelligence_page'))
    pdf_buf = generate_dataset_pdf_report(ds, run)
    return send_file(
        pdf_buf,
        as_attachment=True,
        download_name=f"Carbon_Ledger_Dataset_{dataset_id}_Report.pdf",
        mimetype='application/pdf'
    )

@app.route('/methodology', endpoint='methodology')
def methodology_page():
    """Research Methodology & Project Documentation."""
    factors = load_emission_factors()
    return render_template('methodology.html', factors=factors)

# ----------------------------------------------------
# 3. JSON APIs
# ----------------------------------------------------

@app.route('/api/emissions', methods=['GET'])
@login_required
def api_emissions():
    """Returns all emission records (user-scoped)."""
    user_id = session.get('user_id')
    scope = request.args.get('scope')
    return jsonify({'records': get_all_emissions(user_id=user_id, scope=scope or None)})

@app.route('/api/inventory-summary', methods=['GET'])
@login_required
def api_inventory_summary():
    """Returns organizational inventory summary, scope distributions, and net-zero progress."""
    user_id = session.get('user_id')
    records = get_all_emissions(user_id=user_id)
    agg = aggregate_emissions(records)
    target = get_latest_net_zero_target(user_id=user_id)
    
    scope_breakdown = {
        'scope_1_kg': agg['scopes'].get('Scope 1', 0.0),
        'scope_2_kg': agg['scopes'].get('Scope 2', 0.0),
        'scope_3_kg': agg['scopes'].get('Scope 3', 0.0)
    }
    
    anomaly_res = detect_activity_anomalies(records)
    
    return jsonify({
        'total_records': agg['record_count'],
        'total_emissions_kg': agg['total_kg'],
        'total_emissions_tonnes': agg['total_tonnes'],
        'period_months': len(agg.get('monthly_series', [])),
        'highest_emitting_category': agg.get('highest_category') or 'None',
        'scopes': scope_breakdown,
        'scope_percentages': agg.get('scope_percentages', {}),
        'data_quality_totals': agg.get('data_quality_totals', {}),
        'data_quality_counts': agg.get('data_quality_counts', {}),
        'has_net_zero_target': target is not None,
        'target_summary': {
            'target_year': target['target_year'] if target else None,
            'target_reduction_pct': target['target_reduction_percentage'] if target else None,
            'baseline_emission_kg': target['baseline_emission'] if target else None,
            'target_allowance_kg': target['target_emission'] if target else None
        } if target else None,
        'audit_anomalies_flagged': anomaly_res['anomalies_flagged']
    })

@app.route('/api/anomalies', methods=['GET'])
@login_required
def api_anomalies():
    """Returns AI-screened activity anomalies requiring audit review."""
    user_id = session.get('user_id')
    records = get_all_emissions(user_id=user_id)
    reviews_map = get_anomaly_reviews_map(user_id=user_id)
    return jsonify(detect_activity_anomalies(records, reviews_map=reviews_map))

@app.route('/api/monthly-emissions', methods=['GET'])
@login_required
def api_monthly_emissions():
    """Returns monthly totals for Chart.js."""
    user_id = session.get('user_id')
    data = get_monthly_emissions(user_id=user_id)
    labels = [d['month'] for d in data]
    values = [d['total'] for d in data]
    return jsonify({'labels': labels, 'data': values})

@app.route('/api/category-emissions', methods=['GET'])
@login_required
def api_category_emissions():
    """Returns category breakdown for Chart.js."""
    user_id = session.get('user_id')
    data = get_category_emissions(user_id=user_id)
    total = sum(d['total'] for d in data)
    labels = [d['category'] for d in data]
    values = [d['total'] for d in data]
    pcts = [(v/total * 100) if total > 0 else 0 for v in values]
    return jsonify({'labels': labels, 'data': values, 'percentages': pcts})

@app.route('/api/calculate', methods=['POST'])
def api_calculate():
    """Calculates emission for given category and activity quantity."""
    data = request.json or {}
    try:
        category = data.get('category')
        activity = float(data.get('activity', 0))
        unit = data.get('unit')
        data_source = data.get('data_source', 'Manual Entry')
        boundary_override = data.get('boundary_override')
        res = calculate_emission(category, activity, unit, data_source=data_source, boundary_override=boundary_override)
        return jsonify(res)
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@app.route('/api/emissions/<int:id>', methods=['DELETE'])
@login_required
def api_delete_emission(id):
    """Deletes an emission record via API."""
    user_id = session.get('user_id')
    delete_emission(id, user_id=user_id)
    return jsonify({'success': True})

@app.route('/api/load-demo-data', methods=['POST'])
@login_required
def load_demo():
    """Loads standardized demonstration records for current user."""
    user_id = session.get('user_id')
    load_demo_data(user_id=user_id)
    flash('Demonstration dataset loaded: 18 records (Jan–Jun 2024) across Scopes 1, 2, and 3.', 'success')
    return redirect(url_for('dashboard'))

@app.route('/api/clear-demo-data', methods=['POST'])
@login_required
def clear_demo():
    """Removes synthetic demo records while keeping user records intact."""
    user_id = session.get('user_id')
    clear_demo_data(user_id=user_id)
    flash('Demonstration records cleared from the active database.', 'info')
    return redirect(url_for('dashboard'))

@app.route('/clear-all-data', methods=['POST'])
@app.route('/api/clear-all-data', methods=['POST'])
@login_required
@role_required('admin')
def clear_all_data():
    """Deletes all activity records from the inventory for current user."""
    user_id = session.get('user_id')
    clear_all_emissions(user_id=user_id)
    _audit('RECORDS_CLEARED', 'emission_record', 'ALL', 'Cleared user inventory records')
    flash('All activity records have been cleared from your inventory.', 'info')
    return redirect(url_for('history'))

@app.route('/api/simulate-scenario', methods=['POST'])
def api_simulate_scenario():
    """Interactive simulation recalculation endpoint."""
    data = request.json or {}
    try:
        base_dict = data.get('base_dict', {})
        target_pct = float(data.get('target_pct', 50.0))
        target_year = int(data.get('target_year', 2030))
        elec_r = float(data.get('elec_reduction', 0.0))
        fuel_r = float(data.get('fuel_reduction', 0.0))
        trans_r = float(data.get('transport_reduction', 0.0))
        waste_r = float(data.get('waste_reduction', 0.0))

        sim = simulate_decarbonization_scenario(
            base_dict, target_pct, target_year, elec_r, fuel_r, trans_r, waste_r
        )
        return jsonify(sim)
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@app.route('/health', methods=['GET'])
def health_check():
    """Lightweight readiness and factor-registry health endpoint."""
    try:
        factors = load_emission_factors()
        return jsonify({
            'status': 'ok',
            'service': 'Carbon Ledger',
            'factors_loaded': len(factors)
        }), 200
    except Exception as e:
        return jsonify({'status': 'error', 'detail': str(e)}), 500

@app.after_request
def add_security_headers(response):
    """Applies baseline HTTP security headers and prevents stale CSRF tokens in cached HTML."""
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    if response.mimetype == 'text/html':
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
    return response

@app.route('/favicon.ico')
def favicon():
    """Serves lightweight inline SVG favicon so browsers do not trigger 404 warnings."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="8" fill="#0b1215"/>'
        '<path d="M23 9c-6 0-11 4-12 10l4 4c6-1 10-6 10-12a2 2 0 0 0-2-2z" fill="#10b981"/>'
        '<path d="M9 23c2-4 5-7 9-9" stroke="#ecfdf5" stroke-width="2" stroke-linecap="round" fill="none"/>'
        '</svg>'
    )
    return Response(svg, mimetype='image/svg+xml')

@app.errorhandler(413)
def handle_payload_too_large(err):
    max_bytes = int(app.config.get('MAX_CONTENT_LENGTH') or MAX_DATASET_FILE_BYTES)
    max_mb = round(max_bytes / (1024 * 1024), 1)
    msg = f"Uploaded file exceeds the {max_mb:g} MB server upload limit. Please reduce the file size or split into smaller periods."
    app.logger.warning("HTTP 413 Payload Too Large path=%s content_length=%s limit_bytes=%s", request.path, request.content_length, max_bytes)
    wants_json = (
        request.path.startswith('/api/')
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in (request.headers.get('Accept') or '')
    )
    if wants_json:
        return jsonify({'error': msg, 'max_upload_mb': max_mb}), 413
    flash(msg, 'error')
    return redirect(request.referrer or url_for('dataset_intelligence_page')), 413

@app.errorhandler(404)
def handle_not_found(err):
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Requested endpoint was not found.'}), 404
    asset_exts = ('.ico', '.png', '.jpg', '.jpeg', '.svg', '.css', '.js', '.map', '.woff2')
    if request.path.lower().endswith(asset_exts) or request.path.startswith('/.well-known/'):
        return Response('Not Found', status=404, mimetype='text/plain')
    flash('Requested page could not be found.', 'warning')
    return redirect(url_for('dashboard') if session.get('user_id') else url_for('index'))

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
