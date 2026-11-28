"""Dataset Library Helpers: Compatibility-Checked Side-by-Side Comparison,
Cleaned CSV Serialization, and ReportLab Universal Dataset PDF Export.
"""

import csv
import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def write_cleaned_csv_string(headers: list, cleaned_rows: list) -> str:
    """Serializes cleaned normalized rows to UTF-8 CSV without touching raw original files."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    for row in cleaned_rows:
        writer.writerow([
            '' if row.get(h) is None else row.get(h)
            for h in headers
        ])
    return out.getvalue()


def compare_datasets(ds_a: dict, run_a: dict, ds_b: dict, run_b: dict) -> dict:
    """Validates compatibility across dataset type, units, and reporting cadence before comparing.

    Never merges unrelated or unit-incompatible datasets silently.
    """
    type_a = ds_a.get('dataset_type', 'unknown_mixed')
    type_b = ds_b.get('dataset_type', 'unknown_mixed')

    analysis_a = (run_a or {}).get('analysis_summary', {})
    analysis_b = (run_b or {}).get('analysis_summary', {})
    carbon_a = (run_a or {}).get('carbon_summary', {})
    carbon_b = (run_b or {}).get('carbon_summary', {})

    dr_a = analysis_a.get('overview', {}).get('date_range', {}) or {}
    dr_b = analysis_b.get('overview', {}).get('date_range', {}) or {}
    cadence_a = dr_a.get('interval_hint', 'unknown')
    cadence_b = dr_b.get('interval_hint', 'unknown')

    units_a = {
        m.get('selected_unit') or m.get('detected_unit')
        for m in ds_a.get('mappings', [])
        if m.get('selected_unit') or m.get('detected_unit')
    }
    units_b = {
        m.get('selected_unit') or m.get('detected_unit')
        for m in ds_b.get('mappings', [])
        if m.get('selected_unit') or m.get('detected_unit')
    }

    incompatibility_reasons = []
    warnings = []

    if type_a != type_b:
        incompatibility_reasons.append(
            f"Incompatible dataset categories: '{ds_a.get('dataset_type_label')}' vs '{ds_b.get('dataset_type_label')}'."
        )

    # Check if one measures MW power while the other measures kWh/MWh energy
    power_units = {'MW', 'kW', 'mw', 'kw'}
    energy_units = {'kWh', 'MWh', 'kwh', 'mwh'}
    if (units_a & power_units and units_b & energy_units) or (units_b & power_units and units_a & energy_units):
        incompatibility_reasons.append(
            "Incompatible measurement boundaries: MW power datasets cannot be summed or compared directly against kWh energy totals."
        )
    elif units_a and units_b and not (units_a & units_b):
        incompatibility_reasons.append(
            f"Disjoint physical measurement units ({', '.join(sorted(units_a))} vs {', '.join(sorted(units_b))})."
        )

    if cadence_a != 'unknown' and cadence_b != 'unknown' and cadence_a != cadence_b:
        warnings.append(
            f"Different time intervals ({cadence_a} vs {cadence_b}); compare totals or monthly aggregations cautiously."
        )

    compatible = len(incompatibility_reasons) == 0

    comparison = {
        'compatible': compatible,
        'incompatibility_reasons': incompatibility_reasons,
        'warnings': warnings,
        'dataset_a': {
            'id': ds_a.get('id'),
            'title': ds_a.get('title'),
            'type': ds_a.get('dataset_type_label'),
            'row_count': analysis_a.get('overview', {}).get('analyzed_records', ds_a.get('row_count', 0)),
            'quality_score': ds_a.get('quality_score', 0.0),
            'date_range': f"{dr_a.get('min_date') or 'N/A'} -> {dr_a.get('max_date') or 'N/A'}",
            'units': sorted(units_a),
        },
        'dataset_b': {
            'id': ds_b.get('id'),
            'title': ds_b.get('title'),
            'type': ds_b.get('dataset_type_label'),
            'row_count': analysis_b.get('overview', {}).get('analyzed_records', ds_b.get('row_count', 0)),
            'quality_score': ds_b.get('quality_score', 0.0),
            'date_range': f"{dr_b.get('min_date') or 'N/A'} -> {dr_b.get('max_date') or 'N/A'}",
            'units': sorted(units_b),
        },
        'metrics_comparison': [],
    }

    if compatible:
        # Compare carbon totals when both have calculated or reported emissions
        co2_a = (carbon_a.get('calculated_summary') or {}).get('total_kg_co2e') or (carbon_a.get('reported_emissions') or {}).get('total_kg_co2e')
        co2_b = (carbon_b.get('calculated_summary') or {}).get('total_kg_co2e') or (carbon_b.get('reported_emissions') or {}).get('total_kg_co2e')
        if co2_a is not None and co2_b is not None:
            delta = round(co2_b - co2_a, 2)
            pct = round((delta / co2_a) * 100.0, 1) if co2_a > 0 else 0.0
            comparison['metrics_comparison'].append({
                'metric': 'Total Emissions (kg CO2e)',
                'value_a': round(co2_a, 2),
                'value_b': round(co2_b, 2),
                'delta': delta,
                'delta_pct': pct,
            })

        # Compare grid peak/average MW when both are electricity grids
        ga = analysis_a.get('grid_analysis', {}).get('demand_summary', {})
        gb = analysis_b.get('grid_analysis', {}).get('demand_summary', {})
        if ga and gb:
            for key, label in [
                ('average_mw', 'Average Demand (MW)'),
                ('peak_mw', 'Peak Demand (MW)'),
                ('integrated_energy_mwh', 'Integrated Energy (MWh)'),
            ]:
                if key in ga and key in gb:
                    va, vb = float(ga[key]), float(gb[key])
                    delta = round(vb - va, 2)
                    pct = round((delta / va) * 100.0, 1) if va > 0 else 0.0
                    comparison['metrics_comparison'].append({
                        'metric': label, 'value_a': va, 'value_b': vb, 'delta': delta, 'delta_pct': pct
                    })

        # Shared numeric column mean/sum comparison
        stats_a = analysis_a.get('statistical_summary', {})
        stats_b = analysis_b.get('statistical_summary', {})
        for col in set(stats_a.keys()) & set(stats_b.keys()):
            ma, mb = stats_a[col]['mean'], stats_b[col]['mean']
            delta = round(mb - ma, 2)
            pct = round((delta / ma) * 100.0, 1) if ma != 0 else 0.0
            comparison['metrics_comparison'].append({
                'metric': f"{col} (Mean)", 'value_a': ma, 'value_b': mb, 'delta': delta, 'delta_pct': pct
            })

    return comparison


def generate_dataset_pdf_report(dataset: dict, run: dict) -> io.BytesIO:
    """Builds a ReportLab PDF analysis summary for a Dataset Intelligence run."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle('DTitle', parent=styles['Heading1'], fontName='Helvetica-Bold', fontSize=18, textColor=colors.HexColor('#0b1215'), spaceAfter=4)
    h2_style = ParagraphStyle('DH2', parent=styles['Heading2'], fontName='Helvetica-Bold', fontSize=12, textColor=colors.HexColor('#059669'), spaceBefore=10, spaceAfter=6)
    body_style = ParagraphStyle('DBody', parent=styles['Normal'], fontName='Helvetica', fontSize=8.5, leading=11, textColor=colors.HexColor('#334155'))

    elements = [
        Paragraph("CARBON LEDGER &mdash; DATASET INTELLIGENCE REPORT", ParagraphStyle('Hdr', fontName='Helvetica-Bold', fontSize=9, textColor=colors.HexColor('#059669'))),
        Paragraph(str(dataset.get('title') or dataset.get('original_filename')), title_style),
        Paragraph(
            f"<b>Type:</b> {dataset.get('dataset_type_label')} &nbsp;|&nbsp; "
            f"<b>File:</b> {dataset.get('original_filename')} &nbsp;|&nbsp; "
            f"<b>Generated:</b> {datetime.now().strftime('%Y-%m-%d')}",
            body_style
        ),
        Spacer(1, 8),
        HRFlowable(width="100%", thickness=1, color=colors.HexColor('#cbd5e1'), spaceAfter=10),
    ]

    if dataset.get('source_org') or dataset.get('source_url') or dataset.get('geographic_coverage'):
        elements.append(Paragraph("1. Source Metadata & Provenance", h2_style))
        elements.append(Paragraph(
            f"<b>Source Org:</b> {dataset.get('source_org') or 'N/A'} &nbsp;|&nbsp; "
            f"<b>Coverage:</b> {dataset.get('geographic_coverage') or 'N/A'} &nbsp;|&nbsp; "
            f"<b>Period:</b> {dataset.get('reporting_period') or 'N/A'}<br/>"
            f"<b>URL:</b> {dataset.get('source_url') or 'N/A'} &nbsp;|&nbsp; "
            f"<b>License:</b> {dataset.get('license_notes') or 'N/A'}",
            body_style
        ))

    analysis = (run or {}).get('analysis_summary', {})
    carbon = (run or {}).get('carbon_summary', {})
    overview = analysis.get('overview', {})

    elements.append(Paragraph("2. Data Quality & Key Findings", h2_style))
    elements.append(Paragraph(
        f"Total Rows: {overview.get('total_records', dataset.get('row_count'))} &nbsp;|&nbsp; "
        f"Valid: {(run or {}).get('valid_count', 0)} &nbsp;|&nbsp; Review: {(run or {}).get('review_count', 0)} &nbsp;|&nbsp; "
        f"Rejected: {(run or {}).get('rejected_count', 0)} &nbsp;|&nbsp; Quality Score: {dataset.get('quality_score', 0.0)}%",
        body_style
    ))
    elements.append(Spacer(1, 4))
    for f in analysis.get('important_findings', [])[:6]:
        elements.append(Paragraph(f"&bull; {f}", body_style))

    stats_map = analysis.get('statistical_summary', {})
    if stats_map:
        elements.append(Paragraph("3. Statistical Summary", h2_style))
        tbl_rows = [[Paragraph(f"<b>{h}</b>", body_style) for h in ('Column', 'Count', 'Mean', 'Median', 'Min', 'Max')]]
        for col, st in list(stats_map.items())[:12]:
            tbl_rows.append([
                Paragraph(col, body_style),
                Paragraph(str(st.get('count', 0)), body_style),
                Paragraph(f"{st.get('mean', 0):,.2f}", body_style),
                Paragraph(f"{st.get('median', 0):,.2f}", body_style),
                Paragraph(f"{st.get('min', 0):,.2f}", body_style),
                Paragraph(f"{st.get('max', 0):,.2f}", body_style),
            ])
        tbl = Table(tbl_rows, colWidths=[145, 55, 85, 85, 85, 85])
        tbl.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
            ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#f1f5f9')),
            ('PADDING', (0, 0), (-1, -1), 4),
        ]))
        elements.append(tbl)

    cs = carbon.get('calculated_summary')
    if cs:
        elements.append(Paragraph("4. Carbon Accounting Breakdown", h2_style))
        elements.append(Paragraph(
            f"<b>Calculated Total:</b> {cs.get('total_kg_co2e', 0):,.2f} kg CO2e ({cs.get('total_tonnes', 0)} tonnes) &nbsp;|&nbsp; "
            f"Scope 1: {cs.get('scope_1_kg', 0):,.1f} kg &nbsp;|&nbsp; Scope 2: {cs.get('scope_2_kg', 0):,.1f} kg &nbsp;|&nbsp; Scope 3: {cs.get('scope_3_kg', 0):,.1f} kg",
            body_style
        ))

    doc.build(elements)
    buf.seek(0)
    return buf
