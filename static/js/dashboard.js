/**
 * Carbon Ledger — Climate-Tech SaaS Interactive UI, Motion & Chart Engine
 * - Sidebar navigation & mobile drawer management (localStorage state)
 * - Hardware-friendly KPI counters honoring prefers-reduced-motion
 * - Chart.js 4.4 visualizations with skeleton loading transitions
 * - Live emission calculator & net-zero scenario simulator
 * - Clean listener/animation teardown on pagehide to prevent memory leaks
 */

(function initCarbonLedgerCsrf() {
    function getLiveCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? (meta.getAttribute('content') || '').trim() : '';
    }

    function isSameOriginUrl(url) {
        if (!url) return true;
        try {
            const parsed = new URL(String(url), window.location.href);
            return parsed.origin === window.location.origin;
        } catch (e) {
            return true;
        }
    }

    window.getCarbonCsrfToken = getLiveCsrfToken;

    if (window._clCsrfInitialized) return;
    window._clCsrfInitialized = true;

    const origFetch = window.fetch;
    window.fetch = function (resource, init = {}) {
        const opts = Object.assign({}, init);
        const method = (opts.method || (resource && resource.method) || 'GET').toUpperCase();
        const targetUrl = typeof resource === 'string' ? resource : (resource && resource.url);
        if (method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS' && isSameOriginUrl(targetUrl)) {
            if (!opts.credentials) opts.credentials = 'same-origin';
            const token = getLiveCsrfToken();
            if (token) {
                const headers = new Headers(opts.headers || {});
                if (!headers.has('X-CSRFToken') && !headers.has('X-CSRF-Token')) {
                    headers.set('X-CSRFToken', token);
                }
                opts.headers = headers;
            }
        }
        return origFetch(resource, opts);
    };

    const origXhrOpen = XMLHttpRequest.prototype.open;
    const origXhrSetRequestHeader = XMLHttpRequest.prototype.setRequestHeader;
    const origXhrSend = XMLHttpRequest.prototype.send;

    XMLHttpRequest.prototype.open = function (method, url) {
        this._clMethod = String(method || 'GET').toUpperCase();
        this._clSameOrigin = isSameOriginUrl(url);
        this._clCsrfHeaderSet = false;
        return origXhrOpen.apply(this, arguments);
    };

    XMLHttpRequest.prototype.setRequestHeader = function (header, value) {
        const nameLower = String(header || '').toLowerCase();
        if (nameLower === 'x-csrftoken' || nameLower === 'x-csrf-token') {
            if (this._clCsrfHeaderSet) return;
            this._clCsrfHeaderSet = true;
        }
        return origXhrSetRequestHeader.apply(this, arguments);
    };

    XMLHttpRequest.prototype.send = function () {
        if (
            this._clSameOrigin !== false &&
            this._clMethod &&
            this._clMethod !== 'GET' &&
            this._clMethod !== 'HEAD' &&
            this._clMethod !== 'OPTIONS'
        ) {
            const token = getLiveCsrfToken();
            if (token && !this._clCsrfHeaderSet) {
                try {
                    origXhrSetRequestHeader.call(this, 'X-CSRFToken', token);
                    this._clCsrfHeaderSet = true;
                } catch (e) { /* ignore */ }
            }
        }
        return origXhrSend.apply(this, arguments);
    };
})();

document.addEventListener('DOMContentLoaded', function () {
    const lifecycleController = new AbortController();
    const { signal } = lifecycleController;
    const activeAnimationFrames = new Set();
    const activeCharts = [];

    const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    const prefersReducedMotion = () => reducedMotionQuery.matches;
    const chartAnimConfig = () => (prefersReducedMotion() ? false : { duration: 650, easing: 'easeOutQuart' });

    // Ensure every HTML POST form keeps its hidden csrf_token input synchronized with the live meta token
    function syncFormCsrfInputs(root) {
        const token = typeof window.getCarbonCsrfToken === 'function' ? window.getCarbonCsrfToken() : '';
        if (!token || !root) return;
        root.querySelectorAll('form[method="POST"], form[method="post"]').forEach(form => {
            let input = form.querySelector('input[name="csrf_token"]');
            if (!input) {
                input = document.createElement('input');
                input.type = 'hidden';
                input.name = 'csrf_token';
                form.appendChild(input);
            }
            if (!input.value) input.value = token;
        });
    }

    syncFormCsrfInputs(document);
    document.addEventListener('submit', function (e) {
        const form = e.target;
        if (!form || !form.method || form.method.toUpperCase() !== 'POST') return;
        const token = typeof window.getCarbonCsrfToken === 'function' ? window.getCarbonCsrfToken() : '';
        if (!token) return;
        let input = form.querySelector('input[name="csrf_token"]');
        if (!input) {
            input = document.createElement('input');
            input.type = 'hidden';
            input.name = 'csrf_token';
            form.appendChild(input);
        }
        input.value = token;
    }, { capture: true, signal });

    const climatePalette = [
        '#059669', '#0284c7', '#0f172a', '#d97706',
        '#10b981', '#0d9488', '#6366f1', '#dc2626',
        '#047857', '#0ea5e9', '#64748b', '#84cc16', '#f59e0b'
    ];

    function hideSkeleton(canvasId) {
        const skel = document.querySelector(`[data-skeleton-for="${canvasId}"]`);
        if (skel) skel.remove();
    }

    // ---------------------------------------------------------
    // 1. Collapsible Sidebar & Mobile Drawer
    // ---------------------------------------------------------
    const shell = document.getElementById('clShell');
    const collapseBtn = document.getElementById('sidebarCollapseBtn');
    const mobileToggle = document.getElementById('mobileSidebarToggle');
    const sidebarBackdrop = document.getElementById('sidebarBackdrop');

    if (shell) {
        try {
            if (localStorage.getItem('cl_sidebar_collapsed') === '1') {
                shell.classList.add('sidebar-collapsed');
            }
        } catch (e) { /* ignore storage restrictions */ }

        if (collapseBtn) {
            collapseBtn.addEventListener('click', function () {
                shell.classList.toggle('sidebar-collapsed');
                try {
                    localStorage.setItem('cl_sidebar_collapsed', shell.classList.contains('sidebar-collapsed') ? '1' : '0');
                } catch (e) { /* ignore */ }
            }, { signal });
        }

        if (mobileToggle) {
            mobileToggle.addEventListener('click', function () {
                shell.classList.toggle('mobile-sidebar-open');
            }, { signal });
        }

        if (sidebarBackdrop) {
            sidebarBackdrop.addEventListener('click', function () {
                shell.classList.remove('mobile-sidebar-open');
            }, { signal });
        }

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && shell.classList.contains('mobile-sidebar-open')) {
                shell.classList.remove('mobile-sidebar-open');
            }
        }, { signal });
    }

    // ---------------------------------------------------------
    // 2. Animated KPI Counters (respecting prefers-reduced-motion)
    // ---------------------------------------------------------
    function formatNumber(val, decimals) {
        return val.toLocaleString(undefined, {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals
        });
    }

    document.querySelectorAll('[data-count-to]').forEach(function (el) {
        const target = parseFloat(el.getAttribute('data-count-to'));
        const decimals = parseInt(el.getAttribute('data-decimals') || '1', 10);
        const suffix = el.getAttribute('data-suffix') || '';
        if (isNaN(target) || target === 0) return;

        if (prefersReducedMotion()) {
            el.textContent = formatNumber(target, decimals) + suffix;
            return;
        }

        const duration = 680;
        const startTime = performance.now();

        function tick(now) {
            const elapsed = now - startTime;
            const progress = Math.min(1, elapsed / duration);
            const eased = 1 - Math.pow(1 - progress, 3); // easeOutCubic
            const currentVal = target * eased;
            el.textContent = formatNumber(currentVal, decimals) + suffix;

            if (progress < 1) {
                const rafId = requestAnimationFrame(tick);
                activeAnimationFrames.add(rafId);
            } else {
                el.textContent = formatNumber(target, decimals) + suffix;
            }
        }

        const initialRaf = requestAnimationFrame(tick);
        activeAnimationFrames.add(initialRaf);
    });

    // ---------------------------------------------------------
    // 3. Toast Notification Helper
    // ---------------------------------------------------------
    window.showCarbonToast = function (message, type = 'success') {
        const container = document.getElementById('clToastContainer');
        if (!container || typeof bootstrap === 'undefined') return;
        const bgMap = {
            success: 'text-bg-success',
            error: 'text-bg-danger',
            warning: 'text-bg-warning',
            info: 'text-bg-dark'
        };
        const toastEl = document.createElement('div');
        toastEl.className = `toast align-items-center ${bgMap[type] || 'text-bg-dark'} border-0`;
        toastEl.setAttribute('role', 'status');
        toastEl.innerHTML = `
            <div class="d-flex">
                <div class="toast-body small fw-medium">${message}</div>
                <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>
            </div>
        `;
        container.appendChild(toastEl);
        const toast = new bootstrap.Toast(toastEl, { delay: 4200 });
        toastEl.addEventListener('hidden.bs.toast', () => toastEl.remove(), { once: true });
        toast.show();
    };

    // ---------------------------------------------------------
    // 4. Live Emission Calculator in Add/Edit Data forms
    // ---------------------------------------------------------
    const categorySelect = document.getElementById('activity-category-select');
    const activityInput = document.getElementById('activity-quantity-input');
    const unitSelect = document.getElementById('activity-unit-select');
    const boundarySelect = document.getElementById('boundary-override-select');
    const sourceSelect = document.getElementById('data-source-select');
    const livePreviewBox = document.getElementById('live-calc-preview');
    const liveCo2eSpan = document.getElementById('preview-co2e-val');
    const liveFactorSpan = document.getElementById('preview-factor-val');
    const liveFormulaSpan = document.getElementById('preview-formula-val');

    let calcAbort = null;

    function updateLiveCalculation() {
        if (!categorySelect || !activityInput) return;
        const category = categorySelect.value;
        const activity = parseFloat(activityInput.value);
        const unit = unitSelect ? unitSelect.value : '';
        const boundaryOverride = boundarySelect ? boundarySelect.value : '';
        const dataSource = sourceSelect ? sourceSelect.value : 'Manual Entry';

        if (!category || isNaN(activity) || activity <= 0) {
            if (livePreviewBox) livePreviewBox.style.display = 'none';
            return;
        }

        if (calcAbort) calcAbort.abort();
        calcAbort = new AbortController();

        fetch('/api/calculate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal: calcAbort.signal,
            body: JSON.stringify({
                category: category,
                activity: activity,
                unit: unit,
                boundary_override: boundaryOverride || null,
                data_source: dataSource
            })
        })
        .then(response => {
            if (!response.ok) throw new Error('Calculation error');
            return response.json();
        })
        .then(data => {
            if (livePreviewBox && liveCo2eSpan) {
                liveCo2eSpan.textContent = `${data.co2e.toLocaleString()} kg CO2e (${data.co2e_tonnes} tonnes · ${data.scope})`;
                if (liveFactorSpan) {
                    liveFactorSpan.textContent = `Applied Factor: ${data.emission_factor} ${data.factor_unit} [${data.source}] · ${data.data_quality}`;
                }
                if (liveFormulaSpan && data.methodology_formula) {
                    liveFormulaSpan.textContent = `Formula: ${data.methodology_formula}`;
                }
                livePreviewBox.style.display = 'block';
            }
        })
        .catch(err => {
            if (err && err.name === 'AbortError') return;
            if (livePreviewBox) livePreviewBox.style.display = 'none';
        });
    }

    if (categorySelect && activityInput) {
        categorySelect.addEventListener('change', updateLiveCalculation, { signal });
        activityInput.addEventListener('input', updateLiveCalculation, { signal });
        if (unitSelect) unitSelect.addEventListener('change', updateLiveCalculation, { signal });
        if (boundarySelect) boundarySelect.addEventListener('change', updateLiveCalculation, { signal });
        if (sourceSelect) sourceSelect.addEventListener('change', updateLiveCalculation, { signal });
    }

    // ---------------------------------------------------------
    // 5. Dashboard Charts Initialization (Chart.js 4.4)
    // ---------------------------------------------------------
    const categoryChartElem = document.getElementById('categoryChart');
    if (categoryChartElem && typeof Chart !== 'undefined') {
        fetch('/api/category-emissions', { signal })
            .then(res => res.json())
            .then(result => {
                hideSkeleton('categoryChart');
                if (!result.labels || result.labels.length === 0) return;

                const chart = new Chart(categoryChartElem.getContext('2d'), {
                    type: 'doughnut',
                    data: {
                        labels: result.labels.map(l => l.replace(/_/g, ' ').toUpperCase()),
                        datasets: [{
                            data: result.data,
                            backgroundColor: climatePalette.slice(0, result.labels.length),
                            borderWidth: 2,
                            borderColor: '#ffffff'
                        }]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        animation: chartAnimConfig(),
                        plugins: {
                            legend: {
                                position: 'right',
                                labels: {
                                    font: { family: "'Inter', sans-serif", size: 11 },
                                    boxWidth: 12,
                                    padding: 12
                                }
                            },
                            tooltip: {
                                callbacks: {
                                    label: function (ctx) {
                                        const val = ctx.parsed || 0;
                                        return ` ${ctx.label}: ${val.toLocaleString()} kg CO2e`;
                                    }
                                }
                            }
                        },
                        cutout: '64%'
                    }
                });
                activeCharts.push(chart);
            })
            .catch(() => hideSkeleton('categoryChart'));
    }

    const monthlyChartElem = document.getElementById('monthlyChart');
    if (monthlyChartElem && typeof Chart !== 'undefined') {
        fetch('/api/monthly-emissions', { signal })
            .then(res => res.json())
            .then(result => {
                hideSkeleton('monthlyChart');
                if (!result.labels || result.labels.length === 0) return;

                const chart = new Chart(monthlyChartElem.getContext('2d'), {
                    type: 'line',
                    data: {
                        labels: result.labels,
                        datasets: [{
                            label: 'Emissions (kg CO2e)',
                            data: result.data,
                            borderColor: '#059669',
                            backgroundColor: 'rgba(5, 150, 105, 0.10)',
                            fill: true,
                            tension: 0.25,
                            pointBackgroundColor: '#059669',
                            pointBorderColor: '#ffffff',
                            pointBorderWidth: 2,
                            pointRadius: 4,
                            pointHoverRadius: 6
                        }]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        animation: chartAnimConfig(),
                        scales: {
                            y: {
                                beginAtZero: true,
                                grid: { color: '#f1f5f9' },
                                ticks: {
                                    font: { family: "'Inter', sans-serif", size: 11 },
                                    callback: val => val.toLocaleString() + ' kg'
                                }
                            },
                            x: {
                                grid: { display: false },
                                ticks: { font: { family: "'Inter', sans-serif", size: 11 } }
                            }
                        },
                        plugins: {
                            legend: { display: false },
                            tooltip: {
                                callbacks: {
                                    label: function (ctx) {
                                        const kg = ctx.parsed.y;
                                        const tonnes = (kg / 1000).toFixed(3);
                                        return ` ${kg.toLocaleString()} kg CO2e (${tonnes} tonnes)`;
                                    }
                                }
                            }
                        }
                    }
                });
                activeCharts.push(chart);
            })
            .catch(() => hideSkeleton('monthlyChart'));
    }

    const scopeChartElem = document.getElementById('scopeChart');
    if (scopeChartElem && typeof Chart !== 'undefined') {
        const s1 = parseFloat(scopeChartElem.dataset.scope1 || '0');
        const s2 = parseFloat(scopeChartElem.dataset.scope2 || '0');
        const s3 = parseFloat(scopeChartElem.dataset.scope3 || '0');

        const chart = new Chart(scopeChartElem.getContext('2d'), {
            type: 'bar',
            data: {
                labels: ['Scope 1 (Direct)', 'Scope 2 (Energy)', 'Scope 3 (Value Chain)'],
                datasets: [{
                    label: 'Emissions (kg CO2e)',
                    data: [s1, s2, s3],
                    backgroundColor: ['#ef4444', '#0284c7', '#d97706'],
                    borderRadius: 8,
                    maxBarThickness: 56
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: chartAnimConfig(),
                scales: {
                    y: {
                        beginAtZero: true,
                        grid: { color: '#f1f5f9' },
                        ticks: { callback: val => val.toLocaleString() + ' kg' }
                    },
                    x: { grid: { display: false } }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: ctx => ` ${ctx.parsed.y.toLocaleString()} kg CO2e`
                        }
                    }
                }
            }
        });
        activeCharts.push(chart);
    }

    const forecastChartElem = document.getElementById('dashboardForecastChart');
    if (forecastChartElem && typeof Chart !== 'undefined') {
        try {
            const labels = JSON.parse(forecastChartElem.dataset.labels || '[]');
            const values = JSON.parse(forecastChartElem.dataset.values || '[]');
            const predLabel = forecastChartElem.dataset.predLabel || 'Next Month';
            const predVal = parseFloat(forecastChartElem.dataset.predVal || '0');

            if (labels.length > 0) {
                const allLabels = [...labels, predLabel];
                const histSeries = [...values, null];
                const forecastSeries = Array(values.length - 1).fill(null);
                forecastSeries.push(values[values.length - 1], predVal);

                const chart = new Chart(forecastChartElem.getContext('2d'), {
                    type: 'line',
                    data: {
                        labels: allLabels,
                        datasets: [
                            {
                                label: 'Historical Actuals',
                                data: histSeries,
                                borderColor: '#0f172a',
                                backgroundColor: 'rgba(15, 23, 42, 0.06)',
                                borderWidth: 2,
                                pointRadius: 3.5,
                                fill: true,
                                tension: 0.2
                            },
                            {
                                label: 'Projected Trend (Next Month)',
                                data: forecastSeries,
                                borderColor: '#059669',
                                borderDash: [5, 5],
                                borderWidth: 2.5,
                                pointBackgroundColor: '#059669',
                                pointRadius: 5,
                                fill: false
                            }
                        ]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        animation: chartAnimConfig(),
                        scales: {
                            y: {
                                beginAtZero: true,
                                grid: { color: '#f1f5f9' },
                                ticks: { callback: val => val.toLocaleString() + ' kg' }
                            },
                            x: { grid: { display: false } }
                        },
                        plugins: {
                            legend: { position: 'top', labels: { boxWidth: 12, font: { size: 11 } } },
                            tooltip: {
                                callbacks: {
                                    label: ctx => ctx.parsed.y !== null ? ` ${ctx.dataset.label}: ${ctx.parsed.y.toLocaleString()} kg CO2e` : ''
                                }
                            }
                        }
                    }
                });
                activeCharts.push(chart);
            }
        } catch (e) { /* invalid JSON safeguard */ }
    }

    // ---------------------------------------------------------
    // 6. Interactive Scenario Simulation Sliders in Net-Zero page
    // ---------------------------------------------------------
    const elecSlider = document.getElementById('sim-elec-slider');
    const fuelSlider = document.getElementById('sim-fuel-slider');
    const transSlider = document.getElementById('sim-trans-slider');
    const wasteSlider = document.getElementById('sim-waste-slider');

    if (elecSlider && fuelSlider && transSlider) {
        let simAbort = null;

        function triggerScenarioSimulation() {
            const baseElec = parseFloat(document.getElementById('base-elec-val').value) || 0;
            const baseFuel = parseFloat(document.getElementById('base-fuel-val').value) || 0;
            const baseTrans = parseFloat(document.getElementById('base-trans-val').value) || 0;
            const baseWaste = parseFloat((document.getElementById('base-waste-val') || {}).value) || 0;
            const baseOther = parseFloat(document.getElementById('base-other-val').value) || 0;

            const targetPct = parseFloat(document.getElementById('sim-target-pct').value) || 50;
            const targetYear = parseInt(document.getElementById('sim-target-year').value, 10) || 2030;

            const elecR = parseFloat(elecSlider.value) || 0;
            const fuelR = parseFloat(fuelSlider.value) || 0;
            const transR = parseFloat(transSlider.value) || 0;
            const wasteR = wasteSlider ? (parseFloat(wasteSlider.value) || 0) : 0;

            document.getElementById('sim-elec-display').textContent = `${elecR}%`;
            document.getElementById('sim-fuel-display').textContent = `${fuelR}%`;
            document.getElementById('sim-trans-display').textContent = `${transR}%`;
            const wasteDisp = document.getElementById('sim-waste-display');
            if (wasteDisp) wasteDisp.textContent = `${wasteR}%`;

            const saveElec = document.getElementById('save-sim-elec');
            const saveFuel = document.getElementById('save-sim-fuel');
            const saveTrans = document.getElementById('save-sim-trans');
            const saveWaste = document.getElementById('save-sim-waste');
            if (saveElec) saveElec.value = elecR;
            if (saveFuel) saveFuel.value = fuelR;
            if (saveTrans) saveTrans.value = transR;
            if (saveWaste) saveWaste.value = wasteR;

            if (simAbort) simAbort.abort();
            simAbort = new AbortController();

            fetch('/api/simulate-scenario', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal: simAbort.signal,
                body: JSON.stringify({
                    base_dict: {
                        electricity: baseElec,
                        fuel: baseFuel,
                        transportation: baseTrans,
                        waste: baseWaste,
                        other: baseOther
                    },
                    target_pct: targetPct,
                    target_year: targetYear,
                    elec_reduction: elecR,
                    fuel_reduction: fuelR,
                    transport_reduction: transR,
                    waste_reduction: wasteR
                })
            })
            .then(r => r.json())
            .then(sim => {
                document.getElementById('scenario-result-co2e').textContent = `${sim.scenario_total_kg.toLocaleString()} kg`;
                document.getElementById('scenario-result-tonnes').textContent = `(${sim.scenario_total_t} metric tonnes CO2e)`;
                document.getElementById('scenario-savings-val').textContent = `${sim.savings_kg.toLocaleString()} kg CO2e (${sim.savings_pct}%)`;
                document.getElementById('scenario-gap-val').textContent = `${sim.remaining_gap_kg.toLocaleString()} kg CO2e`;

                const statusBadge = document.getElementById('scenario-status-badge');
                if (statusBadge) {
                    if (sim.target_achieved) {
                        statusBadge.className = 'badge bg-success';
                        statusBadge.textContent = 'TARGET ACHIEVED';
                    } else {
                        statusBadge.className = 'badge bg-warning text-dark';
                        statusBadge.textContent = 'GAP TO TARGET';
                    }
                }

                const trajChart = typeof Chart !== 'undefined' ? Chart.getChart('trajectoryChart') : null;
                if (trajChart && sim.trajectory) {
                    trajChart.data.datasets[1].data = sim.trajectory.map(t => t.scenario_projected_kg);
                    trajChart.update();
                }
            })
            .catch(() => { /* ignore aborted requests */ });
        }

        elecSlider.addEventListener('input', triggerScenarioSimulation, { signal });
        fuelSlider.addEventListener('input', triggerScenarioSimulation, { signal });
        transSlider.addEventListener('input', triggerScenarioSimulation, { signal });
        if (wasteSlider) wasteSlider.addEventListener('input', triggerScenarioSimulation, { signal });
    }

    // ---------------------------------------------------------
    // 7. Interactive CSV Preview & Real XHR Upload Progress
    // ---------------------------------------------------------
    const csvForm = document.getElementById('clCsvUploadForm');
    const csvFileInput = document.getElementById('csvFileInput');
    const csvPreviewBtn = document.getElementById('clCsvPreviewBtn');
    const csvConfirmBtn = document.getElementById('clCsvConfirmBtn');
    const csvClearBtn = document.getElementById('clCsvClearPreviewBtn');
    const csvPreviewPanel = document.getElementById('clCsvPreviewPanel');
    const csvPreviewSummary = document.getElementById('clCsvPreviewSummary');
    const csvPreviewTotals = document.getElementById('clCsvPreviewTotals');
    const csvErrorsBox = document.getElementById('clCsvErrorsBox');
    const csvWarningsBox = document.getElementById('clCsvWarningsBox');
    const csvPreviewTableWrap = document.getElementById('clCsvPreviewTableWrap');
    const csvPreviewTbody = document.getElementById('clCsvPreviewTbody');
    const csvProgressWrap = document.getElementById('clCsvProgressWrap');
    const csvProgressLabel = document.getElementById('clCsvProgressLabel');
    const csvProgressPct = document.getElementById('clCsvProgressPct');
    const csvProgressBar = document.getElementById('clCsvProgressBar');

    function setCsvProgress(visible, label, pct) {
        if (!csvProgressWrap) return;
        csvProgressWrap.classList.toggle('d-none', !visible);
        if (label && csvProgressLabel) csvProgressLabel.textContent = label;
        if (csvProgressPct && csvProgressBar) {
            if (typeof pct === 'number') {
                const clamped = Math.max(0, Math.min(100, Math.round(pct)));
                csvProgressPct.textContent = `${clamped}%`;
                csvProgressBar.style.width = `${clamped}%`;
            } else {
                csvProgressPct.textContent = 'Validating...';
                csvProgressBar.style.width = '100%';
            }
        }
    }

    function appendMessageList(box, titleText, items) {
        if (!box) return;
        box.textContent = '';
        if (!items || items.length === 0) {
            box.classList.add('d-none');
            return;
        }
        box.classList.remove('d-none');
        const heading = document.createElement('div');
        heading.className = 'fw-bold mb-1';
        heading.textContent = titleText;
        box.appendChild(heading);

        const ul = document.createElement('ul');
        ul.className = 'mb-0 ps-3';
        items.slice(0, 15).forEach(msg => {
            const li = document.createElement('li');
            li.textContent = String(msg);
            ul.appendChild(li);
        });
        box.appendChild(ul);
    }

    function performCsvUploadXhr(file) {
        if (!file || !csvForm) return;
        const formData = new FormData();
        formData.append('file', file);

        const xhr = new XMLHttpRequest();
        xhr.open('POST', csvForm.action || '/upload-csv', true);
        xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');

        setCsvProgress(true, 'Uploading CSV payload...', 0);

        xhr.upload.addEventListener('progress', function (e) {
            if (e.lengthComputable && e.total > 0) {
                const pct = (e.loaded / e.total) * 100;
                setCsvProgress(true, pct >= 100 ? 'Validating and calculating records on server...' : 'Uploading CSV payload...', pct);
            }
        });

        xhr.addEventListener('load', function () {
            let data = {};
            try { data = JSON.parse(xhr.responseText || '{}'); } catch (err) { data = {}; }
            if (xhr.status >= 200 && xhr.status < 300 && data.status === 'ok') {
                setCsvProgress(true, 'Import complete. Refreshing inventory...', 100);
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast(data.message || 'CSV imported successfully.', 'success');
                }
                window.location.href = data.redirect_url || '/history';
            } else {
                setCsvProgress(false);
                const errMsg = data.error || 'CSV upload failed validation.';
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast(errMsg, 'error');
                }
                if (csvPreviewPanel && csvErrorsBox) {
                    csvPreviewPanel.classList.remove('d-none');
                    appendMessageList(csvErrorsBox, 'Upload Blocked by Validation', data.errors || [errMsg]);
                }
            }
        });

        xhr.addEventListener('error', function () {
            setCsvProgress(false);
            if (typeof window.showCarbonToast === 'function') {
                window.showCarbonToast('Network error while uploading CSV.', 'error');
            }
        });

        xhr.send(formData);
    }

    if (csvForm && csvFileInput && csvPreviewBtn) {
        csvPreviewBtn.addEventListener('click', function () {
            const file = csvFileInput.files && csvFileInput.files[0];
            if (!file) {
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast('Select a .csv file first to preview.', 'warning');
                }
                return;
            }
            const formData = new FormData();
            formData.append('file', file);
            setCsvProgress(true, 'Running server CSV validation preview...', null);

            fetch('/api/preview-csv', {
                method: 'POST',
                body: formData,
                signal
            })
            .then(res => res.json().then(body => ({ ok: res.ok, body })))
            .then(({ ok, body }) => {
                setCsvProgress(false);
                if (!ok || body.error) {
                    if (typeof window.showCarbonToast === 'function') {
                        window.showCarbonToast(body.error || 'Could not preview CSV.', 'error');
                    }
                    return;
                }

                if (csvPreviewPanel) csvPreviewPanel.classList.remove('d-none');
                if (csvPreviewSummary) {
                    csvPreviewSummary.textContent =
                        `${body.valid_count} valid row(s) · ${body.error_count} error(s) · ${body.warning_count} duplicate warning(s)`;
                }
                if (csvPreviewTotals) {
                    csvPreviewTotals.textContent =
                        `Estimated Impact of Valid Rows: ${(body.total_preview_co2e || 0).toLocaleString()} kg CO2e` +
                        (body.truncated ? ' (showing first 50 rows)' : '');
                }

                appendMessageList(csvErrorsBox, `Validation Errors (${body.error_count})`, body.errors);
                appendMessageList(csvWarningsBox, `Duplicate Warnings (${body.warning_count})`, body.warnings);

                if (csvPreviewTbody && csvPreviewTableWrap) {
                    csvPreviewTbody.textContent = '';
                    if (body.rows && body.rows.length > 0) {
                        csvPreviewTableWrap.classList.remove('d-none');
                        body.rows.forEach(row => {
                            const tr = document.createElement('tr');
                            const cells = [
                                row.row_index,
                                row.date,
                                row.category.replace(/_/g, ' '),
                                row.scope,
                                `${Number(row.activity).toLocaleString()} ${row.calc_unit}`,
                                row.emission_factor,
                                Number(row.co2e).toLocaleString(),
                                row.data_quality
                            ];
                            cells.forEach((val, idx) => {
                                const td = document.createElement('td');
                                if (idx >= 4 && idx <= 6) td.className = 'text-end font-monospace';
                                td.textContent = String(val);
                                tr.appendChild(td);
                            });
                            csvPreviewTbody.appendChild(tr);
                        });
                    } else {
                        csvPreviewTableWrap.classList.add('d-none');
                    }
                }

                if (csvConfirmBtn) {
                    const canImport = body.error_count === 0 && body.valid_count > 0;
                    csvConfirmBtn.classList.toggle('d-none', !canImport);
                }
            })
            .catch(err => {
                setCsvProgress(false);
                if (err && err.name === 'AbortError') return;
                if (typeof window.showCarbonToast === 'function') {
                    window.showCarbonToast('Preview request failed.', 'error');
                }
            });
        }, { signal });

        if (csvConfirmBtn) {
            csvConfirmBtn.addEventListener('click', function () {
                const file = csvFileInput.files && csvFileInput.files[0];
                performCsvUploadXhr(file);
            }, { signal });
        }

        if (csvClearBtn && csvPreviewPanel) {
            csvClearBtn.addEventListener('click', function () {
                csvPreviewPanel.classList.add('d-none');
            }, { signal });
        }
    }

    // ---------------------------------------------------------
    // 8. Emission Factor Registry Filtering & Detail Toggles
    // ---------------------------------------------------------
    const factorSearchInput = document.getElementById('clFactorSearch');
    const factorGroupSelect = document.getElementById('clFactorGroupFilter');
    const factorScopePills = document.querySelectorAll('[data-scope-filter]');
    const factorRows = document.querySelectorAll('.cl-factor-row');
    const factorCountBadge = document.getElementById('clFactorCountBadge');
    let activeScopeFilter = '';

    function applyFactorRegistryFilters() {
        if (!factorRows || factorRows.length === 0) return;
        const term = (factorSearchInput ? factorSearchInput.value : '').trim().toLowerCase();
        const grp = factorGroupSelect ? factorGroupSelect.value : '';
        let visibleCount = 0;

        factorRows.forEach(row => {
            const rowScope = row.dataset.scope || '';
            const rowGroup = row.dataset.group || '';
            const rowSearch = row.dataset.search || '';
            const toggleBtn = row.querySelector('.cl-factor-toggle-btn');
            const detailId = toggleBtn ? toggleBtn.dataset.target : null;
            const detailRow = detailId ? document.getElementById(detailId) : null;

            const matchesScope = !activeScopeFilter || rowScope === activeScopeFilter;
            const matchesGroup = !grp || rowGroup === grp;
            const matchesText = !term || rowSearch.includes(term);
            const show = matchesScope && matchesGroup && matchesText;

            row.classList.toggle('d-none', !show);
            if (!show && detailRow) {
                detailRow.classList.add('d-none');
                if (toggleBtn) toggleBtn.setAttribute('aria-expanded', 'false');
            }
            if (show) visibleCount += 1;
        });

        if (factorCountBadge) {
            factorCountBadge.textContent = `${visibleCount} Active Factor${visibleCount === 1 ? '' : 's'}`;
        }
    }

    if (factorRows.length > 0) {
        if (factorSearchInput) {
            factorSearchInput.addEventListener('input', applyFactorRegistryFilters, { signal });
        }
        if (factorGroupSelect) {
            factorGroupSelect.addEventListener('change', applyFactorRegistryFilters, { signal });
        }
        factorScopePills.forEach(pill => {
            pill.addEventListener('click', function () {
                activeScopeFilter = pill.dataset.scopeFilter || '';
                factorScopePills.forEach(p => p.classList.toggle('active', p === pill));
                applyFactorRegistryFilters();
            }, { signal });
        });

        document.querySelectorAll('.cl-factor-toggle-btn').forEach(btn => {
            btn.addEventListener('click', function () {
                const detailRow = document.getElementById(btn.dataset.target);
                if (!detailRow) return;
                const willOpen = detailRow.classList.contains('d-none');
                detailRow.classList.toggle('d-none', !willOpen);
                btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
            }, { signal });
        });
    }

    // ---------------------------------------------------------
    // 9. Clean Teardown to Prevent Memory Leaks
    // ---------------------------------------------------------
    window.addEventListener('pagehide', function () {
        lifecycleController.abort();
        activeAnimationFrames.forEach(id => cancelAnimationFrame(id));
        activeAnimationFrames.clear();
        activeCharts.forEach(c => {
            try { c.destroy(); } catch (e) { /* ignore */ }
        });
    }, { once: true });
});
