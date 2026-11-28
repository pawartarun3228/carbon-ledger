/**
 * Carbon Ledger — Smart CSV Dataset Intelligence Studio Frontend Controller
 * Implements Steps 1-9 interactively using DOM-safe rendering (textContent),
 * real XHR upload progress, Chart.js 4.4 visualizations, dynamic scatter X/Y selection,
 * and AbortController + pagehide lifecycle cleanup.
 */

document.addEventListener('DOMContentLoaded', function () {
    const dropzone = document.getElementById('diDropzone');
    const fileInput = document.getElementById('diFileInput');
    const browseBtn = document.getElementById('diBrowseBtn');
    const profileBtn = document.getElementById('diProfileBtn');
    if (!dropzone || !fileInput || !profileBtn) return;

    const lifecycleController = new AbortController();
    const { signal } = lifecycleController;
    const diCharts = {};
    const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const chartAnim = () => (reducedMotion() ? false : { duration: 550, easing: 'easeOutQuart' });
    const palette = ['#059669', '#0284c7', '#d97706', '#0f172a', '#10b981', '#6366f1', '#dc2626'];

    let currentFile = null;
    let currentStagingId = null;
    let currentDatasetId = null;
    let lastAnalysisPayload = null;
    let currentMappingRoles = [];

    function setStepper(activeStep) {
        document.querySelectorAll('#diStepper .cl-step-pill').forEach(pill => {
            const st = parseInt(pill.dataset.step, 10);
            pill.classList.remove('is-active', 'is-done');
            if (st < activeStep) pill.classList.add('is-done');
            else if (st === activeStep) pill.classList.add('is-active');
        });
    }

    function destroyChart(key) {
        if (diCharts[key]) {
            try { diCharts[key].destroy(); } catch (e) { /* ignore */ }
            delete diCharts[key];
        }
    }

    const uploadCard = document.getElementById('diUploadCard');
    const maxUploadMb = Math.max(1, parseInt((uploadCard && uploadCard.dataset.maxUploadMb) || '50', 10));
    const maxUploadBytes = maxUploadMb * 1024 * 1024;

    function formatHumanSize(bytes) {
        if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
        return `${(bytes / 1024).toFixed(1)} KB`;
    }

    function setFile(file) {
        if (!file) return;
        currentFile = file;
        const bar = document.getElementById('diSelectedFileBar');
        const nameEl = document.getElementById('diFileNameLabel');
        const sizeEl = document.getElementById('diFileSizeLabel');
        if (nameEl) nameEl.textContent = file.name;
        if (sizeEl) sizeEl.textContent = `(${formatHumanSize(file.size)})`;
        if (bar) bar.classList.remove('d-none');

        if (file.size > maxUploadBytes && typeof window.showCarbonToast === 'function') {
            window.showCarbonToast(
                `Selected file '${file.name}' (${formatHumanSize(file.size)}) exceeds the ${maxUploadMb} MB upload limit.`,
                'error'
            );
        }
    }

    browseBtn.addEventListener('click', e => {
        e.stopPropagation();
        fileInput.click();
    }, { signal });

    dropzone.addEventListener('click', () => fileInput.click(), { signal });
    dropzone.addEventListener('keydown', e => {
        if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            fileInput.click();
        }
    }, { signal });

    dropzone.addEventListener('dragover', e => {
        e.preventDefault();
        dropzone.classList.add('is-dragover');
    }, { signal });
    dropzone.addEventListener('dragleave', () => dropzone.classList.remove('is-dragover'), { signal });
    dropzone.addEventListener('drop', e => {
        e.preventDefault();
        dropzone.classList.remove('is-dragover');
        if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
            setFile(e.dataTransfer.files[0]);
        }
    }, { signal });

    fileInput.addEventListener('change', () => {
        if (fileInput.files && fileInput.files[0]) setFile(fileInput.files[0]);
    }, { signal });

    function renderPreviewTable(headers, rows) {
        const tbl = document.getElementById('diPreviewTable');
        if (!tbl) return;
        tbl.textContent = '';

        const thead = document.createElement('thead');
        const trH = document.createElement('tr');
        headers.forEach(h => {
            const th = document.createElement('th');
            th.textContent = h;
            trH.appendChild(th);
        });
        thead.appendChild(trH);
        tbl.appendChild(thead);

        const tbody = document.createElement('tbody');
        rows.forEach(row => {
            const tr = document.createElement('tr');
            headers.forEach(h => {
                const td = document.createElement('td');
                td.textContent = row[h] !== undefined && row[h] !== null ? String(row[h]) : '';
                tr.appendChild(td);
            });
            tbody.appendChild(tr);
        });
        tbl.appendChild(tbody);
    }

    function renderMappingTable(plan) {
        const tbody = document.getElementById('diMappingTbody');
        if (!tbody) return;
        tbody.textContent = '';
        currentMappingRoles = plan.role_choices || [];

        plan.mappings.forEach(m => {
            const tr = document.createElement('tr');

            const tdName = document.createElement('td');
            const strong = document.createElement('strong');
            strong.textContent = m.column;
            tdName.appendChild(strong);
            tr.appendChild(tdName);

            const tdType = document.createElement('td');
            const typeBadge = document.createElement('span');
            typeBadge.className = 'badge bg-light text-dark border font-monospace';
            typeBadge.textContent = m.inferred_type;
            tdType.appendChild(typeBadge);
            tr.appendChild(tdType);

            const tdSelect = document.createElement('td');
            const sel = document.createElement('select');
            sel.className = 'form-select form-select-sm di-role-select';
            sel.dataset.column = m.column;
            currentMappingRoles.forEach(choice => {
                const opt = document.createElement('option');
                opt.value = choice.role;
                opt.textContent = choice.label;
                if (choice.role === m.selected_role) opt.selected = true;
                sel.appendChild(opt);
            });
            tdSelect.appendChild(sel);
            tr.appendChild(tdSelect);

            const tdUnit = document.createElement('td');
            const inpUnit = document.createElement('input');
            inpUnit.type = 'text';
            inpUnit.className = 'form-control form-control-sm di-unit-input';
            inpUnit.dataset.column = m.column;
            inpUnit.value = m.selected_unit || '';
            inpUnit.placeholder = 'e.g. kWh, MW, kg';
            tdUnit.appendChild(inpUnit);
            tr.appendChild(tdUnit);

            const tdConf = document.createElement('td');
            const cBadge = document.createElement('span');
            const lvl = m.confidence_level || 'Low';
            cBadge.className = lvl === 'High' || lvl === 'Confirmed'
                ? 'badge bg-success-subtle text-success border'
                : (lvl === 'Medium' ? 'badge bg-info-subtle text-info border' : 'badge bg-warning text-dark');
            cBadge.textContent = lvl;
            tdConf.appendChild(cBadge);
            tr.appendChild(tdConf);

            const tdReasons = document.createElement('td');
            tdReasons.className = 'small text-muted';
            tdReasons.textContent = (m.reasons && m.reasons.length) ? m.reasons.join('; ') : m.mapping_source;
            tr.appendChild(tdReasons);

            tbody.appendChild(tr);
        });
    }

    function renderQualityPreview(valRes) {
        document.getElementById('diQualityScoreLabel').textContent = `${valRes.quality_score}%`;
        document.getElementById('diQualityCountsLabel').textContent =
            `${valRes.valid_count} valid · ${valRes.review_count} review · ${valRes.rejected_count} rejected`;
        document.getElementById('diQualityBadge').textContent = `${valRes.quality_score}% Score`;

        const ul = document.getElementById('diProposedActionsList');
        ul.textContent = '';
        (valRes.proposed_cleaning_actions || []).forEach(act => {
            const li = document.createElement('li');
            li.textContent = act;
            ul.appendChild(li);
        });

        const pBox = document.getElementById('diProblemsBox');
        if (valRes.problems_summary && valRes.problems_summary.length > 0) {
            pBox.classList.remove('d-none');
            pBox.textContent = valRes.problems_summary.slice(0, 8).join(' | ');
        } else {
            pBox.classList.add('d-none');
        }
    }

    profileBtn.addEventListener('click', function () {
        if (!currentFile) {
            if (typeof window.showCarbonToast === 'function') {
                window.showCarbonToast('Select or drop a CSV dataset first.', 'warning');
            }
            return;
        }
        if (currentFile.size > maxUploadBytes) {
            if (typeof window.showCarbonToast === 'function') {
                window.showCarbonToast(
                    `File '${currentFile.name}' (${formatHumanSize(currentFile.size)}) exceeds the ${maxUploadMb} MB upload limit. Please reduce file size or split by period.`,
                    'error'
                );
            }
            return;
        }
        const formData = new FormData();
        formData.append('file', currentFile);
        formData.append('intended_type', document.getElementById('diIntendedType').value || 'auto');

        const progWrap = document.getElementById('diUploadProgressWrap');
        const progText = document.getElementById('diUploadProgressText');
        const progPct = document.getElementById('diUploadProgressPct');
        const progBar = document.getElementById('diUploadProgressBar');
        progWrap.classList.remove('d-none');
        progText.textContent = 'Uploading & profiling dataset...';
        progBar.style.width = '0%';
        progPct.textContent = '0%';

        const xhr = new XMLHttpRequest();
        xhr.open('POST', '/api/dataset-intelligence/profile', true);
        xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
        if (!window._clCsrfInitialized) {
            const csrfMeta = document.querySelector('meta[name="csrf-token"]');
            if (csrfMeta) xhr.setRequestHeader('X-CSRFToken', (csrfMeta.getAttribute('content') || '').trim());
        }

        xhr.upload.addEventListener('progress', e => {
            if (e.lengthComputable && e.total > 0) {
                const pct = Math.round((e.loaded / e.total) * 100);
                progBar.style.width = `${pct}%`;
                progPct.textContent = `${pct}%`;
                if (pct >= 100) progText.textContent = 'Profiling schema & validating data types...';
            }
        });

        xhr.addEventListener('load', () => {
            progWrap.classList.add('d-none');
            let body = {};
            try { body = JSON.parse(xhr.responseText || '{}'); } catch (e) { body = {}; }
            if (xhr.status < 200 || xhr.status >= 300 || body.error) {
                let reason = body.error;
                if (!reason) {
                    reason = xhr.status === 413
                        ? `Uploaded file exceeds the ${maxUploadMb} MB server upload limit (HTTP 413).`
                        : `Profiling request failed (HTTP ${xhr.status}). Check file formatting and retry.`;
                }
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast(reason, 'error');
                }
                return;
            }

            currentStagingId = body.staging_id;
            currentDatasetId = null;
            hydrateWorkspaceFromProfile(body.profile, body.classification, body.mapping_plan, body.validation_preview);
        });

        xhr.addEventListener('error', () => {
            progWrap.classList.add('d-none');
            if (typeof window.showCarbonToast === 'function') {
                window.showCarbonToast('Network or connection error while uploading dataset. You can retry with the selected file.', 'error');
            }
        });
        xhr.send(formData);
    }, { signal });

    function hydrateWorkspaceFromProfile(prof, cls, mappingPlan, valPreview) {
        if (!prof) return;
        const c = cls || { dataset_type_label: (prof.dataset_type || 'Unknown'), reasons: [] };
        document.getElementById('diWorkspaceCard').classList.remove('d-none');
        document.getElementById('diResultsCard').classList.add('d-none');
        setStepper(6);

        const shape = prof.shape || {};
        const finfo = prof.file_info || {};
        document.getElementById('diShapeSummary').textContent = `${shape.row_count || 0} rows × ${shape.column_count || 0} cols`;
        document.getElementById('diEncodingSummary').textContent = `${finfo.encoding || 'utf-8'} · ${finfo.delimiter_name || 'comma'} · ${shape.completeness_pct ?? 100}% complete`;
        document.getElementById('diClassLabel').textContent = c.dataset_type_label || 'Dataset';
        document.getElementById('diClassReason').textContent = (c.reasons || []).join(' ');

        const dr = prof.date_range || {};
        document.getElementById('diDateRangeLabel').textContent = dr.min_date ? `${String(dr.min_date).slice(0, 10)} → ${String(dr.max_date || '').slice(0, 10)}` : 'No timestamp column';
        document.getElementById('diIntervalLabel').textContent = `Interval: ${dr.interval_hint || 'n/a'} · ${shape.duplicate_row_count || 0} dup(s)`;

        const alertEl = document.getElementById('diClassificationAlert');
        const warns = [].concat(c.classification_warnings || [], (mappingPlan && mappingPlan.ambiguous_warnings) || []);
        if (warns.length) {
            alertEl.classList.remove('d-none');
            alertEl.textContent = warns.join(' | ');
        } else {
            alertEl.classList.add('d-none');
        }

        renderPreviewTable(prof.headers || [], prof.preview_rows || []);
        if (mappingPlan) renderMappingTable(mappingPlan);
        if (valPreview) renderQualityPreview(valPreview);
    }

    function updateExportLinks(datasetId, filename) {
        const metaEl = document.getElementById('diSavedDatasetMeta');
        const cleanedLink = document.getElementById('diExportCleanedCsvLink');
        const rawLink = document.getElementById('diExportRawCsvLink');
        const pdfLink = document.getElementById('diExportPdfLink');
        const serverJsonLink = document.getElementById('diExportServerJsonLink');
        const links = [cleanedLink, rawLink, pdfLink];

        if (datasetId) {
            if (metaEl) metaEl.textContent = `${filename || 'Dataset'} (Library ID #${datasetId})`;
            if (cleanedLink) cleanedLink.href = `/dataset-intelligence/${datasetId}/export/cleaned-csv`;
            if (rawLink) rawLink.href = `/dataset-intelligence/${datasetId}/export/raw-csv`;
            if (pdfLink) pdfLink.href = `/dataset-intelligence/${datasetId}/export/pdf`;
            if (serverJsonLink) {
                serverJsonLink.href = `/dataset-intelligence/${datasetId}/export/json`;
                serverJsonLink.classList.remove('d-none');
            }
            links.forEach(a => {
                if (!a) return;
                a.classList.remove('disabled');
                a.removeAttribute('aria-disabled');
            });
        } else {
            if (metaEl) metaEl.textContent = `${filename || 'Session analysis'} (Client JSON only)`;
            if (serverJsonLink) serverJsonLink.classList.add('d-none');
            links.forEach(a => {
                if (!a) return;
                a.href = '#';
                a.classList.add('disabled');
                a.setAttribute('aria-disabled', 'true');
            });
        }
    }

    function collectSourceMetadata() {
        const val = id => {
            const el = document.getElementById(id);
            return el ? el.value.trim() : '';
        };
        return {
            title: val('diMetaTitle'),
            source_org: val('diMetaOrg'),
            geographic_coverage: val('diMetaGeo'),
            source_url: val('diMetaUrl'),
            description: val('diMetaDesc'),
            download_date: val('diMetaDownloadDate'),
            reporting_period: val('diMetaPeriod'),
            license_notes: val('diMetaLicense')
        };
    }

    function renderDomainSection(carbon, grid, historical) {
        const panel = document.getElementById('diDomainPanel');
        const titleEl = document.getElementById('diDomainTitle');
        const badgeEl = document.getElementById('diDomainBadge');
        const bodyEl = document.getElementById('diDomainBody');
        bodyEl.textContent = '';

        if (historical && historical.accounting_distinction) {
            panel.classList.remove('d-none');
            titleEl.textContent = 'Historical Carbon Emissions & Cross-Country Intelligence';
            badgeEl.textContent = `${(historical.country_wise_top || []).length} Ranked Entities`;

            const dist = historical.accounting_distinction;
            const infoBox = document.createElement('div');
            infoBox.className = 'alert alert-success small py-2 mb-3';
            infoBox.textContent =
                `Reported CO2: ${(dist.reported_emissions_columns || []).join(', ') || 'None'} | ` +
                `Per-Capita: ${(dist.per_capita_columns || []).join(', ') || 'None'} | ` +
                `Intensity: ${(dist.intensity_columns || []).join(', ') || 'None'} | ` +
                `Calculated by Factor: None — ${dist.non_recalculation_note}`;
            bodyEl.appendChild(infoBox);

            const countries = historical.country_wise_top || [];
            if (countries.length > 0) {
                const subTitle = document.createElement('div');
                subTitle.className = 'small fw-bold text-slate-900 mb-2';
                subTitle.textContent = `Top Countries / Emitters (${historical.primary_emissions_column || 'CO2'})`;
                bodyEl.appendChild(subTitle);

                const wrap = document.createElement('div');
                wrap.className = 'table-responsive mb-3';
                const tbl = document.createElement('table');
                tbl.className = 'table table-sm table-bordered small mb-0';
                const th = document.createElement('thead');
                th.innerHTML = '<tr><th>Country</th><th class="numeric-cell">Latest Yr</th><th class="numeric-cell">Latest CO2</th><th class="numeric-cell">Historical Sum</th><th class="numeric-cell">Per Capita</th><th class="numeric-cell">Intensity</th></tr>';
                tbl.appendChild(th);
                const tb = document.createElement('tbody');
                countries.slice(0, 10).forEach(c => {
                    const tr = document.createElement('tr');
                    [
                        c.country,
                        c.latest_year ?? 'N/A',
                        c.latest_co2 !== null ? c.latest_co2.toLocaleString() : 'N/A',
                        c.total_co2.toLocaleString(),
                        c.latest_per_capita !== null ? c.latest_per_capita.toLocaleString() : 'N/A',
                        c.latest_intensity !== null ? c.latest_intensity.toLocaleString() : 'N/A'
                    ].forEach((val, idx) => {
                        const td = document.createElement('td');
                        if (idx >= 1) td.className = 'numeric-cell font-monospace';
                        td.textContent = String(val);
                        tr.appendChild(td);
                    });
                    tb.appendChild(tr);
                });
                tbl.appendChild(tb);
                wrap.appendChild(tbl);
                bodyEl.appendChild(wrap);
            }

            const missList = (historical.missing_value_analysis || []).filter(m => m.missing_count > 0).slice(0, 8);
            if (missList.length > 0) {
                const missDiv = document.createElement('div');
                missDiv.className = 'small text-muted';
                missDiv.textContent = 'Missing Optional Fields Breakdown: ' + missList.map(m => `${m.column}: ${m.missing_pct}% (${m.missing_count})`).join(' · ');
                bodyEl.appendChild(missDiv);
            }
            return;
        }

        if (grid && grid.demand_summary) {
            panel.classList.remove('d-none');
            titleEl.textContent = 'Electricity Grid Power & Energy Integration (MW -> MWh)';
            badgeEl.textContent = `${grid.observation_span_hours || 0} hrs integrated`;

            const p = document.createElement('p');
            p.className = 'small text-dark mb-2';
            p.textContent = `Average Demand: ${grid.demand_summary.average_mw} MW | Peak: ${grid.demand_summary.peak_mw} MW | Load Factor: ${grid.demand_summary.load_factor_pct}% | Integrated Demand Energy: ${grid.demand_summary.integrated_energy_mwh} MWh`;
            bodyEl.appendChild(p);

            const disc = document.createElement('div');
            disc.className = 'alert alert-warning small mb-0 py-2';
            disc.textContent = grid.grid_emission_disclaimer;
            bodyEl.appendChild(disc);
            return;
        }

        if (carbon && carbon.has_calculated_emissions && carbon.calculated_summary) {
            panel.classList.remove('d-none');
            const cs = carbon.calculated_summary;
            titleEl.textContent = 'Carbon Accounting Engine Output & Factor Provenance';
            badgeEl.textContent = `${cs.total_kg_co2e.toLocaleString()} kg CO2e (${cs.total_tonnes} t)`;

            const p = document.createElement('p');
            p.className = 'small fw-semibold mb-2';
            p.textContent = `Scope 1: ${cs.scope_1_kg} kg | Scope 2: ${cs.scope_2_kg} kg | Scope 3: ${cs.scope_3_kg} kg CO2e (${cs.attribution})`;
            bodyEl.appendChild(p);

            const tbl = document.createElement('table');
            tbl.className = 'table table-sm table-bordered small mb-0';
            const th = document.createElement('thead');
            th.innerHTML = '<tr><th>Original Column</th><th>Normalized Column</th><th>Scope</th><th>Factor</th><th>Source & Year</th><th>Unit Converted</th></tr>';
            tbl.appendChild(th);
            const tb = document.createElement('tbody');
            cs.factor_provenance.forEach(fp => {
                const tr = document.createElement('tr');
                [fp.original_column, fp.normalized_column, fp.scope, `${fp.factor} ${fp.factor_unit}`, `${fp.source} (${fp.year})`, fp.conversions_applied ? 'Yes' : 'No'].forEach(txt => {
                    const td = document.createElement('td');
                    td.textContent = String(txt);
                    tr.appendChild(td);
                });
                tb.appendChild(tr);
            });
            tbl.appendChild(tb);
            bodyEl.appendChild(tbl);
            return;
        }

        if (carbon && carbon.has_reported_emissions && carbon.reported_emissions) {
            panel.classList.remove('d-none');
            const rep = carbon.reported_emissions;
            titleEl.textContent = 'Reported Emissions (Pre-Computed in Source CSV)';
            badgeEl.textContent = `${rep.total_kg_co2e.toLocaleString()} kg CO2e`;
            const div = document.createElement('div');
            div.className = 'small text-slate-700';
            div.textContent = rep.note;
            bodyEl.appendChild(div);
            return;
        }

        panel.classList.add('d-none');
    }

    function drawScatter(scatterRows, xCol, yCol) {
        destroyChart('scatter');
        const canvas = document.getElementById('diScatterChart');
        if (!canvas || !xCol || !yCol || typeof Chart === 'undefined') return;
        const pts = scatterRows
            .filter(r => typeof r[xCol] === 'number' && typeof r[yCol] === 'number')
            .map(r => ({ x: r[xCol], y: r[yCol] }));
        diCharts.scatter = new Chart(canvas.getContext('2d'), {
            type: 'scatter',
            data: { datasets: [{ label: `${xCol} vs ${yCol}`, data: pts, backgroundColor: 'rgba(5, 150, 105, 0.7)' }] },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: chartAnim(),
                scales: {
                    x: { title: { display: true, text: xCol } },
                    y: { title: { display: true, text: yCol } }
                }
            }
        });
    }

    function renderAnalysisDashboard(payload) {
        lastAnalysisPayload = payload;
        if (payload.dataset_id) currentDatasetId = payload.dataset_id;
        updateExportLinks(currentDatasetId, payload.filename);
        const analysis = payload.analysis;
        const carbon = payload.carbon_accounting;

        document.getElementById('diResultsCard').classList.remove('d-none');
        setStepper(8);

        // Findings
        const fList = document.getElementById('diFindingsList');
        fList.textContent = '';
        (analysis.important_findings || []).forEach(f => {
            const li = document.createElement('li');
            li.textContent = f;
            fList.appendChild(li);
        });

        renderDomainSection(carbon, analysis.grid_analysis, analysis.historical_analysis);

        // Trend Line Chart
        const trendCard = document.getElementById('diTrendChartCard');
        destroyChart('trend');
        if (analysis.time_series && analysis.time_series.monthly && analysis.time_series.monthly.length > 0 && typeof Chart !== 'undefined') {
            trendCard.classList.remove('d-none');
            const series = analysis.time_series.monthly;
            const histPrimary = analysis.historical_analysis && analysis.historical_analysis.primary_emissions_column;
            const cols = (analysis.time_series.annual_mode && histPrimary)
                ? [histPrimary]
                : (analysis.numeric_columns || []).slice(0, 3);
            diCharts.trend = new Chart(document.getElementById('diTrendChart').getContext('2d'), {
                type: 'line',
                data: {
                    labels: series.map(s => s.period),
                    datasets: cols.map((c, idx) => ({
                        label: c,
                        data: series.map(s => s[c]),
                        borderColor: palette[idx % palette.length],
                        backgroundColor: 'rgba(5, 150, 105, 0.08)',
                        tension: 0.25,
                        borderWidth: 2
                    }))
                },
                options: { responsive: true, maintainAspectRatio: false, animation: chartAnim() }
            });
        } else {
            trendCard.classList.add('d-none');
        }

        // Category Bar or Grid Mix Chart
        const catCard = document.getElementById('diCategoryChartCard');
        destroyChart('category');
        if (analysis.historical_analysis && analysis.historical_analysis.country_wise_top && analysis.historical_analysis.country_wise_top.length > 0 && typeof Chart !== 'undefined') {
            catCard.classList.remove('d-none');
            const topC = analysis.historical_analysis.country_wise_top.slice(0, 10);
            diCharts.category = new Chart(document.getElementById('diCategoryChart').getContext('2d'), {
                type: 'bar',
                data: {
                    labels: topC.map(c => c.country),
                    datasets: [{
                        label: analysis.historical_analysis.primary_emissions_column || 'Latest CO2',
                        data: topC.map(c => (c.latest_co2 !== null ? c.latest_co2 : c.total_co2)),
                        backgroundColor: palette[0],
                        borderRadius: 6
                    }]
                },
                options: { responsive: true, maintainAspectRatio: false, animation: chartAnim() }
            });
        } else if (analysis.category_breakdown && analysis.category_breakdown.length > 0 && typeof Chart !== 'undefined') {
            catCard.classList.remove('d-none');
            diCharts.category = new Chart(document.getElementById('diCategoryChart').getContext('2d'), {
                type: 'bar',
                data: {
                    labels: analysis.category_breakdown.map(c => c.group),
                    datasets: [{ label: 'Total', data: analysis.category_breakdown.map(c => c.sum), backgroundColor: palette[0], borderRadius: 6 }]
                },
                options: { responsive: true, maintainAspectRatio: false, animation: chartAnim(), plugins: { legend: { display: false } } }
            });
        } else if (analysis.grid_analysis && analysis.grid_analysis.generation_mix && analysis.grid_analysis.generation_mix.length > 0 && typeof Chart !== 'undefined') {
            catCard.classList.remove('d-none');
            const gm = analysis.grid_analysis.generation_mix;
            diCharts.category = new Chart(document.getElementById('diCategoryChart').getContext('2d'), {
                type: 'bar',
                data: {
                    labels: gm.map(g => g.column),
                    datasets: [{ label: 'Average MW', data: gm.map(g => g.average_mw), backgroundColor: palette.slice(0, gm.length), borderRadius: 6 }]
                },
                options: { responsive: true, maintainAspectRatio: false, animation: chartAnim() }
            });
        } else {
            catCard.classList.add('d-none');
        }

        // Histogram
        const histCard = document.getElementById('diHistChartCard');
        destroyChart('hist');
        if (analysis.histogram && analysis.histogram.labels && typeof Chart !== 'undefined') {
            histCard.classList.remove('d-none');
            document.getElementById('diHistChartTitle').textContent = `Distribution (${analysis.histogram_column})`;
            diCharts.hist = new Chart(document.getElementById('diHistChart').getContext('2d'), {
                type: 'bar',
                data: {
                    labels: analysis.histogram.labels,
                    datasets: [{ label: 'Frequency', data: analysis.histogram.counts, backgroundColor: '#0284c7', borderRadius: 4 }]
                },
                options: { responsive: true, maintainAspectRatio: false, animation: chartAnim(), plugins: { legend: { display: false } } }
            });
        } else {
            histCard.classList.add('d-none');
        }

        // Scatter Axis Selector
        const scatCard = document.getElementById('diScatterChartCard');
        const numCols = analysis.numeric_columns || [];
        if (numCols.length >= 2 && payload.scatter_rows && payload.scatter_rows.length >= 2) {
            scatCard.classList.remove('d-none');
            const xSel = document.getElementById('diScatterX');
            const ySel = document.getElementById('diScatterY');
            xSel.textContent = '';
            ySel.textContent = '';
            numCols.forEach((c, idx) => {
                const ox = document.createElement('option');
                ox.value = c; ox.textContent = c; if (idx === 0) ox.selected = true;
                xSel.appendChild(ox);
                const oy = document.createElement('option');
                oy.value = c; oy.textContent = c; if (idx === 1) oy.selected = true;
                ySel.appendChild(oy);
            });
            drawScatter(payload.scatter_rows, xSel.value, ySel.value);
            xSel.onchange = () => drawScatter(payload.scatter_rows, xSel.value, ySel.value);
            ySel.onchange = () => drawScatter(payload.scatter_rows, xSel.value, ySel.value);
        } else {
            scatCard.classList.add('d-none');
        }

        // Statistics Table
        const statsTbody = document.getElementById('diStatsTbody');
        statsTbody.textContent = '';
        Object.entries(analysis.statistical_summary || {}).forEach(([col, st]) => {
            const tr = document.createElement('tr');
            [col, st.count, st.mean, st.median, st.min, st.max, st.std].forEach((v, idx) => {
                const td = document.createElement('td');
                if (idx > 0) td.className = 'numeric-cell font-monospace';
                td.textContent = typeof v === 'number' ? v.toLocaleString() : String(v);
                tr.appendChild(td);
            });
            statsTbody.appendChild(tr);
        });

        // Correlations Table
        const corrTbody = document.getElementById('diCorrTbody');
        corrTbody.textContent = '';
        const pairs = (analysis.correlations && analysis.correlations.pairs) || [];
        if (pairs.length === 0) {
            const tr = document.createElement('tr');
            const td = document.createElement('td');
            td.colSpan = 4;
            td.className = 'text-center text-muted py-3';
            td.textContent = 'Requires >= 2 non-constant numeric columns with >= 4 paired observations.';
            tr.appendChild(td);
            corrTbody.appendChild(tr);
        } else {
            pairs.forEach(p => {
                const tr = document.createElement('tr');
                [p.col_x, p.col_y, p.pearson_r, p.n].forEach((v, idx) => {
                    const td = document.createElement('td');
                    if (idx >= 2) td.className = 'numeric-cell font-monospace';
                    td.textContent = String(v);
                    tr.appendChild(td);
                });
                corrTbody.appendChild(tr);
            });
        }
    }

    const runBtn = document.getElementById('diRunAnalysisBtn');
    if (runBtn) {
        runBtn.addEventListener('click', function () {
            if (!currentStagingId) return;
            const overrides = {};
            document.querySelectorAll('.di-role-select').forEach(sel => {
                const col = sel.dataset.column;
                const unitInput = document.querySelector(`.di-unit-input[data-column="${CSS.escape(col)}"]`);
                overrides[col] = {
                    semantic_role: sel.value,
                    unit: unitInput ? unitInput.value.trim() : ''
                };
            });

            const skel = document.getElementById('diResultsSkeleton');
            if (skel) skel.classList.remove('d-none');

            const saveCheckbox = document.getElementById('diSaveToLibrary');
            fetch('/api/dataset-intelligence/analyze', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal,
                body: JSON.stringify({
                    staging_id: currentStagingId,
                    dataset_id: currentDatasetId,
                    save_to_library: saveCheckbox ? saveCheckbox.checked : true,
                    user_overrides: overrides,
                    apply_cleaning: document.getElementById('diApplyCleaning').checked,
                    remember_mapping: document.getElementById('diRememberMapping').checked,
                    intended_type: document.getElementById('diIntendedType').value || 'auto',
                    metadata: collectSourceMetadata()
                })
            })
            .then(r => r.json().then(body => ({ ok: r.ok, body })))
            .then(({ ok, body }) => {
                if (skel) skel.classList.add('d-none');
                if (!ok || body.error) {
                    if (typeof window.showCarbonToast === 'function') {
                        window.showCarbonToast(body.error || 'Analysis failed.', 'error');
                    }
                    return;
                }
                renderAnalysisDashboard(body);
                refreshDatasetLibrary();
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast('Dataset analysis complete.', 'success');
                }
            })
            .catch(err => {
                if (skel) skel.classList.add('d-none');
                if (err && err.name === 'AbortError') return;
            });
        }, { signal });
    }

    const exportJsonBtn = document.getElementById('diExportJsonBtn');
    if (exportJsonBtn) {
        exportJsonBtn.addEventListener('click', function () {
            if (!lastAnalysisPayload) return;
            setStepper(9);
            const blob = new Blob([JSON.stringify(lastAnalysisPayload, null, 2)], { type: 'application/json' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `${(lastAnalysisPayload.filename || 'dataset').replace(/\.[^.]+$/, '')}_analysis.json`;
            a.click();
            URL.revokeObjectURL(url);
        }, { signal });
    }

    // ---- Phase G: Organization Dataset Library, Reopen, Comparison & Delete ----
    const libraryCard = document.getElementById('diLibraryCard');
    const compareBtn = document.getElementById('diCompareBtn');

    function updateCompareButtonState() {
        if (!compareBtn) return;
        const checked = document.querySelectorAll('.di-compare-check:checked');
        compareBtn.textContent = '';
        const ico = document.createElement('i');
        ico.className = 'fa-solid fa-code-compare me-1';
        compareBtn.appendChild(ico);
        compareBtn.appendChild(document.createTextNode(`Compare Selected (${checked.length}/2)`));
        compareBtn.disabled = checked.length !== 2;
    }

    function renderLibraryRows(datasets) {
        const tbody = document.getElementById('diLibraryTbody');
        if (!tbody) return;
        tbody.textContent = '';
        const canDelete = libraryCard && libraryCard.dataset.canDelete === 'true';

        if (!datasets || datasets.length === 0) {
            const tr = document.createElement('tr');
            const td = document.createElement('td');
            td.colSpan = 8;
            td.className = 'text-center text-muted py-4';
            td.textContent = 'No saved datasets yet. Profile and run analysis on any CSV above to archive it here.';
            tr.appendChild(td);
            tbody.appendChild(tr);
            updateCompareButtonState();
            return;
        }

        datasets.forEach(ds => {
            const tr = document.createElement('tr');
            tr.dataset.datasetId = ds.id;

            const tdChk = document.createElement('td');
            const chk = document.createElement('input');
            chk.type = 'checkbox';
            chk.className = 'form-check-input di-compare-check';
            chk.value = String(ds.id);
            chk.setAttribute('aria-label', `Select ${ds.title || ds.original_filename} for comparison`);
            tdChk.appendChild(chk);
            tr.appendChild(tdChk);

            const tdTitle = document.createElement('td');
            const divTitle = document.createElement('div');
            divTitle.className = 'fw-semibold text-slate-900';
            divTitle.textContent = ds.title || ds.original_filename;
            const divSub = document.createElement('div');
            divSub.className = 'text-muted';
            divSub.style.fontSize = '0.78rem';
            divSub.textContent = ds.source_org ? `${ds.original_filename} • ${ds.source_org}` : ds.original_filename;
            tdTitle.appendChild(divTitle);
            tdTitle.appendChild(divSub);
            tr.appendChild(tdTitle);

            const tdType = document.createElement('td');
            const badge = document.createElement('span');
            badge.className = 'badge bg-light text-dark border';
            badge.textContent = ds.dataset_type_label || ds.dataset_type;
            tdType.appendChild(badge);
            tr.appendChild(tdType);

            const tdShape = document.createElement('td');
            tdShape.className = 'numeric-cell font-monospace';
            tdShape.textContent = `${ds.row_count} × ${ds.column_count}`;
            tr.appendChild(tdShape);

            const tdQual = document.createElement('td');
            tdQual.className = 'numeric-cell font-monospace';
            tdQual.textContent = `${ds.quality_score}%`;
            tr.appendChild(tdQual);

            const tdRange = document.createElement('td');
            tdRange.className = 'small';
            tdRange.textContent = ds.reporting_period || 'N/A';
            tr.appendChild(tdRange);

            const tdTime = document.createElement('td');
            tdTime.className = 'small text-muted';
            tdTime.textContent = String(ds.updated_at || ds.created_at || '').slice(0, 16).replace('T', ' ');
            tr.appendChild(tdTime);

            const tdAct = document.createElement('td');
            tdAct.className = 'text-end text-nowrap';
            const btnReopen = document.createElement('button');
            btnReopen.type = 'button';
            btnReopen.className = 'btn btn-sm btn-un-secondary di-reopen-btn me-1';
            btnReopen.dataset.datasetId = String(ds.id);
            btnReopen.textContent = 'Reopen';
            tdAct.appendChild(btnReopen);

            const linkCsv = document.createElement('a');
            linkCsv.href = `/dataset-intelligence/${ds.id}/export/cleaned-csv`;
            linkCsv.className = 'btn btn-sm btn-outline-secondary me-1';
            linkCsv.title = 'Cleaned CSV';
            const dlIco = document.createElement('i');
            dlIco.className = 'fa-solid fa-download';
            linkCsv.appendChild(dlIco);
            tdAct.appendChild(linkCsv);

            if (canDelete) {
                const btnDel = document.createElement('button');
                btnDel.type = 'button';
                btnDel.className = 'btn btn-sm btn-outline-danger di-delete-ds-btn';
                btnDel.dataset.datasetId = String(ds.id);
                btnDel.title = 'Delete dataset';
                const trIco = document.createElement('i');
                trIco.className = 'fa-solid fa-trash';
                btnDel.appendChild(trIco);
                tdAct.appendChild(btnDel);
            }
            tr.appendChild(tdAct);
            tbody.appendChild(tr);
        });
        updateCompareButtonState();
    }

    function refreshDatasetLibrary() {
        fetch('/api/dataset-intelligence/datasets', { signal })
            .then(r => r.json().then(body => ({ ok: r.ok, body })))
            .then(({ ok, body }) => {
                if (ok && Array.isArray(body.datasets)) {
                    renderLibraryRows(body.datasets);
                }
            })
            .catch(() => { /* ignore transient abort */ });
    }

    function reopenDataset(datasetId) {
        fetch(`/api/dataset-intelligence/datasets/${datasetId}`, { signal })
            .then(r => r.json().then(body => ({ ok: r.ok, body })))
            .then(({ ok, body }) => {
                if (!ok || body.error) {
                    if (typeof window.showCarbonToast === 'function') {
                        window.showCarbonToast(body.error || 'Could not reopen dataset.', 'error');
                    }
                    return;
                }
                const ds = body.dataset;
                const run = body.latest_run;
                currentDatasetId = ds.id;
                currentStagingId = null;

                if (body.profile && body.mapping_plan) {
                    const cls = (run && run.analysis_summary && run.analysis_summary.classification)
                        || { dataset_type_label: ds.dataset_type_label || ds.dataset_type, reasons: [] };
                    const valSum = run ? run.quality_report : null;
                    hydrateWorkspaceFromProfile(body.profile, cls, body.mapping_plan, valSum);
                }

                if (run && run.analysis_summary) {
                    renderAnalysisDashboard({
                        dataset_id: ds.id,
                        run_id: run.id,
                        filename: ds.original_filename,
                        mapping_plan: body.mapping_plan,
                        validation_summary: run.quality_report,
                        analysis: run.analysis_summary,
                        carbon_accounting: run.carbon_summary,
                        scatter_rows: body.scatter_rows || []
                    });
                }
                document.getElementById('diResultsCard').scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth' });
            })
            .catch(err => {
                if (err && err.name === 'AbortError') return;
            });
    }

    function deleteSavedDataset(datasetId) {
        if (!window.confirm('Delete this saved dataset, its archived files, and its analysis history?')) return;
        fetch(`/api/dataset-intelligence/datasets/${datasetId}/delete`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal
        })
        .then(r => r.json().then(body => ({ ok: r.ok, body })))
        .then(({ ok, body }) => {
            if (!ok || body.error) {
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast(body.error || 'Delete failed.', 'error');
                }
                return;
            }
            if (currentDatasetId === Number(datasetId)) {
                currentDatasetId = null;
                updateExportLinks(null, '');
            }
            refreshDatasetLibrary();
            if (typeof window.showCarbonToast === 'function') {
                window.showCarbonToast('Dataset deleted from library.', 'success');
            }
        })
        .catch(() => {});
    }

    function runDatasetComparison() {
        const checked = Array.from(document.querySelectorAll('.di-compare-check:checked')).map(el => Number(el.value));
        if (checked.length !== 2) return;
        fetch('/api/dataset-intelligence/compare', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal,
            body: JSON.stringify({ dataset_id_a: checked[0], dataset_id_b: checked[1] })
        })
        .then(r => r.json().then(body => ({ ok: r.ok, body })))
        .then(({ ok, body }) => {
            if (!ok || body.error) {
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast(body.error || 'Comparison failed.', 'error');
                }
                return;
            }
            const panel = document.getElementById('diComparePanel');
            const statusBox = document.getElementById('diCompareStatusBox');
            const warnBox = document.getElementById('diCompareWarningsBox');
            const tbody = document.getElementById('diCompareTbody');
            panel.classList.remove('d-none');

            document.getElementById('diCmpHeadA').textContent = body.dataset_a.title || `Dataset #${body.dataset_a.id}`;
            document.getElementById('diCmpHeadB').textContent = body.dataset_b.title || `Dataset #${body.dataset_b.id}`;

            if (body.compatible) {
                statusBox.className = 'alert alert-success small py-2 mb-3';
                statusBox.textContent = 'Compatible datasets: metrics normalized and compared side-by-side.';
            } else {
                statusBox.className = 'alert alert-danger small py-2 mb-3';
                statusBox.textContent = `Incompatible comparison blocked: ${(body.incompatibility_reasons || []).join(' | ')}`;
            }

            if (body.warnings && body.warnings.length > 0) {
                warnBox.classList.remove('d-none');
                warnBox.textContent = body.warnings.join(' | ');
            } else {
                warnBox.classList.add('d-none');
            }

            tbody.textContent = '';
            const rows = body.metrics_comparison || [];
            if (rows.length === 0) {
                const tr = document.createElement('tr');
                const td = document.createElement('td');
                td.colSpan = 5;
                td.className = 'text-center text-muted py-2';
                td.textContent = body.compatible ? 'No shared numeric summary metrics found between datasets.' : 'Comparison suppressed due to schema or physical-boundary incompatibility.';
                tr.appendChild(td);
                tbody.appendChild(tr);
            } else {
                rows.forEach(m => {
                    const tr = document.createElement('tr');
                    const pctStr = m.delta_pct !== null && m.delta_pct !== undefined ? `${m.delta_pct}%` : 'N/A';
                    [m.metric, m.value_a, m.value_b, m.delta, pctStr].forEach((v, idx) => {
                        const td = document.createElement('td');
                        if (idx >= 3) td.className = 'numeric-cell font-monospace';
                        td.textContent = String(v);
                        tr.appendChild(td);
                    });
                    tbody.appendChild(tr);
                });
            }
            panel.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth' });
        })
        .catch(() => {});
    }

    if (libraryCard) {
        libraryCard.addEventListener('change', function (e) {
            if (e.target && e.target.classList.contains('di-compare-check')) {
                const checked = document.querySelectorAll('.di-compare-check:checked');
                if (checked.length > 2) {
                    e.target.checked = false;
                    if (typeof window.showCarbonToast === 'function') {
                        window.showCarbonToast('Select at most 2 datasets to compare.', 'warning');
                    }
                }
                updateCompareButtonState();
            }
        }, { signal });

        libraryCard.addEventListener('click', function (e) {
            const reopenBtn = e.target.closest('.di-reopen-btn');
            if (reopenBtn) {
                reopenDataset(reopenBtn.dataset.datasetId);
                return;
            }
            const delBtn = e.target.closest('.di-delete-ds-btn');
            if (delBtn) {
                deleteSavedDataset(delBtn.dataset.datasetId);
                return;
            }
        }, { signal });
    }

    if (compareBtn) {
        compareBtn.addEventListener('click', runDatasetComparison, { signal });
    }
    const refreshLibBtn = document.getElementById('diRefreshLibraryBtn');
    if (refreshLibBtn) {
        refreshLibBtn.addEventListener('click', refreshDatasetLibrary, { signal });
    }
    const closeCmpBtn = document.getElementById('diCloseCompareBtn');
    if (closeCmpBtn) {
        closeCmpBtn.addEventListener('click', function () {
            const panel = document.getElementById('diComparePanel');
            if (panel) panel.classList.add('d-none');
        }, { signal });
    }

    window.addEventListener('pagehide', function () {
        lifecycleController.abort();
        Object.keys(diCharts).forEach(destroyChart);
    }, { once: true });
});
