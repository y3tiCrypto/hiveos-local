// HiveOS Fleet Manager SPA Frontend Script
document.addEventListener('DOMContentLoaded', () => {
    // DOM Elements
    const fleetGridContainer = document.getElementById('fleetGridContainer');
    const refreshFleetBtn = document.getElementById('refreshFleetBtn');
    const addRigForm = document.getElementById('addRigForm');
    const addRigModalEl = document.getElementById('addRigModal');
    const addRigError = document.getElementById('addRigError');
    
    // Log Modal Elements
    const minerLogModalEl = document.getElementById('minerLogModal');
    const minerLogConsole = document.getElementById('minerLogConsole');
    const activeRigLogName = document.getElementById('activeRigLogName');
    
    // Summary Cards Elements
    const fleetStatusText = document.getElementById('fleetStatusText');
    const fleetHashrateText = document.getElementById('fleetHashrateText');
    const fleetTempText = document.getElementById('fleetTempText');
    const fleetPowerText = document.getElementById('fleetPowerText');

    // Bootstrap Instances
    const addRigModal = new bootstrap.Modal(addRigModalEl);
    const minerLogModal = new bootstrap.Modal(minerLogModalEl);
    const fleetOcModalEl = document.getElementById('fleetOcModal');
    const fleetOcModal = fleetOcModalEl ? new bootstrap.Modal(fleetOcModalEl) : null;
    const statusToastEl = document.getElementById('statusToast');
    const statusToast = new bootstrap.Toast(statusToastEl);

    // Global variables
    let logPollInterval = null;
    let fleetPollInterval = null;
    let currentLogRigId = null;
    let csrfToken = null;
    let fleetRigsById = {};

    function startFleetPolling() {
        if (!fleetPollInterval) {
            fleetPollInterval = setInterval(fetchFleet, 15000);
        }
    }

    function stopFleetPolling() {
        if (fleetPollInterval) {
            clearInterval(fleetPollInterval);
            fleetPollInterval = null;
        }
    }

    function updateFleetNvVfPreview() {
        const previewEl = document.getElementById('fleetNvVfPreview');
        if (!previewEl) return;
        const lockVal = parseInt(document.getElementById('fleetNvCoreLock')?.value || '0', 10) || 0;
        const offsetVal = parseInt(document.getElementById('fleetNvCoreOffset')?.value || '0', 10) || 0;
        if (lockVal >= 500 && offsetVal > 0) {
            const vPt = Math.max(0, lockVal - offsetVal);
            previewEl.className = 'alert alert-success small py-2 mb-0';
            previewEl.innerHTML = `<i class="bi bi-lightning-charge-fill me-1"></i> <strong>Undervolt Preview:</strong> Locked at <code>${lockVal} MHz</code> using <code>~${vPt} MHz</code> voltage point (<code>-${offsetVal} MHz</code> undervolt).`;
        } else if (lockVal >= 500 && offsetVal < 0) {
            previewEl.className = 'alert alert-warning small py-2 mb-0';
            previewEl.innerHTML = `<i class="bi bi-exclamation-triangle-fill me-1"></i> Negative offset with a core lock raises voltage (<code>~${lockVal - offsetVal} MHz</code> point). Use a positive offset to undervolt.`;
        } else if (lockVal >= 500) {
            previewEl.className = 'alert alert-info small py-2 mb-0';
            previewEl.innerHTML = `<i class="bi bi-lock-fill me-1"></i> Locked at <code>${lockVal} MHz</code> on stock V/F curve.`;
        } else if (offsetVal !== 0) {
            const sign = offsetVal > 0 ? '+' : '';
            previewEl.className = 'alert alert-secondary small py-2 mb-0';
            previewEl.innerHTML = `<i class="bi bi-sliders me-1"></i> Offset-Only Mode: <code>${sign}${offsetVal} MHz</code>.`;
        } else {
            previewEl.className = 'alert alert-secondary small py-2 mb-0 d-none';
            previewEl.textContent = '';
        }
    }

    ['fleetNvCoreLock', 'fleetNvCoreOffset'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.addEventListener('input', updateFleetNvVfPreview);
    });

    // HTML Escaping Utility to prevent Stored XSS from mock rigs data
    function escapeHTML(str) {
        if (str === null || str === undefined) return '';
        return str.toString()
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#x27;');
    }

    // Authenticated API request handler that catches 401s and injects CSRF headers
    async function fetchWithAuth(url, options = {}) {
        if (options.method && ['POST', 'DELETE'].includes(options.method.toUpperCase())) {
            if (!options.headers) options.headers = {};
            if (csrfToken) {
                options.headers['X-CSRF-Token'] = csrfToken;
            }
        }
        
        try {
            const res = await fetch(url, options);
            if (res.status === 401) {
                stopFleetPolling();
                document.getElementById('loginOverlay').classList.remove('d-none');
                document.getElementById('loginOverlay').classList.add('d-flex');
                return null;
            }
            return res;
        } catch (err) {
            console.error(`Request to ${url} failed:`, err);
            throw err;
        }
    }

    // Check session authentication status on page load
    async function checkAuth() {
        try {
            const res = await fetchWithAuth('/api/rigs');
            if (!res) return;
            if (res.ok) {
                const data = await res.json();
                if (data.csrf_token) {
                    csrfToken = data.csrf_token;
                }
                document.getElementById('loginOverlay').classList.add('d-none');
                document.getElementById('loginOverlay').classList.remove('d-flex');
                fetchFleet();
                startFleetPolling();
            }
        } catch (e) {
            console.error("Auth initialization failed:", e);
        }
    }

    // Toast Utility Helper
    function showToast(message, isSuccess = true) {
        const toastEl = document.getElementById('statusToast');
        const iconEl = document.getElementById('toastIcon');
        const msgEl = document.getElementById('toastMessage');

        toastEl.className = `toast align-items-center border-0 text-white ${isSuccess ? 'bg-success' : 'bg-danger'}`;
        iconEl.className = isSuccess ? 'bi bi-check-circle-fill fs-5' : 'bi bi-x-circle-fill fs-5';
        msgEl.textContent = message;
        statusToast.show();
    }

    // Fetch Fleet data and update dashboard
    async function fetchFleet() {
        refreshFleetBtn.disabled = true;
        const icon = refreshFleetBtn.querySelector('i');
        icon.className = 'bi bi-arrow-clockwise spin-animation';

        try {
            const res = await fetchWithAuth('/api/fleet/stats');
            if (!res) return;
            if (res.ok) {
                const data = await res.json();
                if (data.success) {
                    updateSummaryCards(data.summary);
                    renderRigs(data.rigs);
                }
            } else {
                showToast("Failed to fetch fleet stats.", false);
            }
        } catch (err) {
            console.error(err);
            showToast("Network error polling fleet.", false);
        } finally {
            refreshFleetBtn.disabled = false;
            icon.className = 'bi bi-arrow-clockwise';
        }
    }

    function updateSummaryCards(summary) {
        fleetStatusText.textContent = `${summary.online_rigs} / ${summary.total_rigs}`;
        fleetHashrateText.textContent = `${summary.total_hashrate.toFixed(2)} MH/s`;
        fleetTempText.textContent = `${summary.avg_temp.toFixed(1)}°C`;
        fleetPowerText.textContent = `${summary.total_power} W`;
    }

    function renderRigs(rigs) {
        fleetGridContainer.innerHTML = '';
        fleetRigsById = {};
        rigs.forEach(r => { fleetRigsById[r.id] = r; });

        if (rigs.length === 0) {
            fleetGridContainer.innerHTML = `
                <div class="col-12 text-center py-5">
                    <i class="bi bi-display text-muted fs-1 mb-3 d-block"></i>
                    <h3 class="h5 fw-bold text-muted">No Rigs Configured</h3>
                    <p class="text-secondary small mb-4">You haven't added any HiveOS local dashboard nodes to your fleet manager yet.</p>
                    <button class="btn btn-primary btn-sm fw-semibold" data-bs-toggle="modal" data-bs-target="#addRigModal">
                        <i class="bi bi-plus-circle-fill"></i> Register Your First Rig
                    </button>
                </div>
            `;
            return;
        }

        rigs.forEach(rig => {
            const cardCol = document.createElement('div');
            cardCol.className = 'col-lg-6';

            if (rig.online) {
                const stats = rig.stats;
                const activeMiner = stats.system.active_miner;
                const coin = stats.system.coin || 'Unknown';
                const gpus = stats.gpus || [];
                const cpu = stats.system.cpu || {};
                
                // Construct GPU listings summary with HTML escaping
                let gpuElementsHTML = '';
                if (gpus.length > 0) {
                    gpuElementsHTML = `
                        <div class="table-responsive mt-3">
                            <table class="table table-sm table-dark table-borderless align-middle mb-0" style="font-size: 0.85rem;">
                                <thead>
                                    <tr class="text-muted border-bottom border-secondary-subtle">
                                        <th>GPU</th>
                                        <th>Brand</th>
                                        <th>Temp/Fan</th>
                                        <th>Power</th>
                                        <th class="text-end">Hashrate</th>
                                        <th class="text-end">Tune</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    ${gpus.map(g => `
                                        <tr>
                                            <td class="fw-semibold text-white">#${escapeHTML(g.index)}</td>
                                            <td><span class="brand-${escapeHTML((g.brand || '').toLowerCase())}">${escapeHTML(g.brand)}</span></td>
                                            <td>${escapeHTML(g.temp)}°C / ${escapeHTML(g.fan)}%</td>
                                            <td>${escapeHTML(g.power)}W</td>
                                            <td class="text-end font-monospace text-primary fw-semibold">${escapeHTML(g.hashrate)} ${escapeHTML(g.hs_unit || 'MH/s')}</td>
                                            <td class="text-end">
                                                <button class="btn btn-outline-info btn-sm py-0 px-2 open-fleet-oc-btn" data-rig-id="${escapeHTML(rig.id)}" data-brand="${escapeHTML(g.brand)}" data-gpu-index="${escapeHTML(g.index)}" title="Tune GPU #${escapeHTML(g.index)}">
                                                    <i class="bi bi-sliders"></i>
                                                </button>
                                            </td>
                                        </tr>
                                    `).join('')}
                                </tbody>
                            </table>
                        </div>
                    `;
                } else {
                    gpuElementsHTML = `<p class="small text-muted mt-2 mb-0"><i class="bi bi-info-circle"></i> No active GPUs detected on this rig.</p>`;
                }

                // Compile CPU miner block with HTML escaping
                let cpuHTML = '';
                if (cpu.hashrate > 0) {
                    cpuHTML = `
                        <div class="mt-2 p-2 rounded bg-dark-card d-flex justify-content-between align-items-center border border-secondary-subtle" style="font-size: 0.8rem;">
                            <span class="text-muted"><i class="bi bi-cpu text-info"></i> CPU Mining (${escapeHTML(cpu.model)})</span>
                            <span class="font-monospace text-info-emphasis fw-bold">${(cpu.hashrate / 1000.0).toFixed(1)} KH/s</span>
                        </div>
                    `;
                }

                cardCol.innerHTML = `
                    <div class="card glass-card h-100">
                        <div class="card-body d-flex flex-column justify-content-between">
                            <div>
                                <!-- Header info -->
                                <div class="d-flex justify-content-between align-items-center mb-3 pb-2 border-bottom border-secondary-subtle">
                                    <div class="d-flex align-items-center gap-2">
                                        <span class="pulse-online" title="Online"></span>
                                        <h3 class="h5 fw-bold mb-0 text-white">${escapeHTML(rig.name)}</h3>
                                    </div>
                                    <div class="d-flex gap-1">
                                        <span class="badge badge-coin">Coin: ${escapeHTML(coin)}</span>
                                        <span class="badge badge-miner">${escapeHTML(activeMiner)}</span>
                                    </div>
                                </div>

                                <!-- Rig Specs details -->
                                <div class="row g-2 mb-2" style="font-size: 0.85rem;">
                                    <div class="col-6">
                                        <span class="text-muted d-block">IP / Port</span>
                                        <span class="fw-semibold">${escapeHTML(rig.ip)}:${escapeHTML(rig.port)}</span>
                                    </div>
                                    <div class="col-6">
                                        <span class="text-muted d-block">Uptime</span>
                                        <span class="fw-semibold">${escapeHTML(stats.system.uptime)}</span>
                                    </div>
                                    <div class="col-6">
                                        <span class="text-muted d-block">Rig ID</span>
                                        <span class="fw-semibold font-monospace">${escapeHTML(stats.system.rig_id)}</span>
                                    </div>
                                    <div class="col-6">
                                        <span class="text-muted d-block">RAM Usage</span>
                                        <span class="fw-semibold">${escapeHTML(stats.system.ram_used_pct)}% of ${escapeHTML(stats.system.ram_total_gb)} GB</span>
                                    </div>
                                </div>

                                ${cpuHTML}
                                ${gpuElementsHTML}
                            </div>

                            <!-- Controls buttons -->
                            <div class="mt-4 pt-3 border-top border-secondary-subtle d-flex flex-wrap gap-2">
                                <button class="btn btn-sm btn-outline-warning fw-semibold px-3 rig-control-btn" data-rig-id="${escapeHTML(rig.id)}" data-action="/api/miner/control" data-payload='{"action":"restart"}' data-confirm-msg="Restart miner daemon on ${escapeHTML(rig.name)}?">
                                    <i class="bi bi-arrow-counterclockwise"></i> Restart Miner
                                </button>
                                <button class="btn btn-sm btn-outline-danger fw-semibold px-3 rig-control-btn" data-rig-id="${escapeHTML(rig.id)}" data-action="/api/system/reboot" data-payload='{}' data-confirm-msg="Are you sure you want to REBOOT ${escapeHTML(rig.name)}?">
                                    <i class="bi bi-power"></i> Reboot
                                </button>
                                <button class="btn btn-sm btn-outline-primary fw-semibold px-3 view-log-btn" data-rig-id="${escapeHTML(rig.id)}" data-rig-name="${escapeHTML(rig.name)}">
                                    <i class="bi bi-terminal"></i> Logs
                                </button>
                                <a href="http://${escapeHTML(rig.ip)}:${escapeHTML(rig.port)}" target="_blank" class="btn btn-sm btn-outline-secondary fw-semibold ms-auto px-3">
                                    <i class="bi bi-box-arrow-up-right"></i> Open Link
                                </a>
                                <button class="btn btn-sm btn-outline-secondary text-danger border-danger-subtle delete-rig-btn px-2" data-rig-id="${escapeHTML(rig.id)}" data-rig-name="${escapeHTML(rig.name)}" title="Remove Rig">
                                    <i class="bi bi-trash"></i>
                                </button>
                            </div>
                        </div>
                    </div>
                `;
            } else {
                // Offline rendering state with HTML escaping
                cardCol.innerHTML = `
                    <div class="card glass-card h-100 border-danger border-opacity-25 bg-danger bg-opacity-10">
                        <div class="card-body d-flex flex-column justify-content-between text-center py-4">
                            <div>
                                <div class="d-flex align-items-center justify-content-center gap-2 mb-3">
                                    <span class="pulse-offline" title="Offline"></span>
                                    <h3 class="h5 fw-bold mb-0 text-white">${escapeHTML(rig.name)}</h3>
                                </div>
                                <p class="text-danger small mb-1 fw-semibold"><i class="bi bi-exclamation-triangle-fill"></i> Host Offline or Connection Failed</p>
                                <p class="text-muted small font-monospace mb-4 bg-dark bg-opacity-50 p-2 rounded">${escapeHTML(rig.ip)}:${escapeHTML(rig.port)} - ${escapeHTML(rig.error || 'Connection timed out.')}</p>
                            </div>

                            <div class="d-flex gap-2 justify-content-center">
                                <button class="btn btn-sm btn-outline-light px-4 retry-rig-btn" data-rig-id="${escapeHTML(rig.id)}">
                                    <i class="bi bi-arrow-repeat"></i> Retry Connection
                                </button>
                                <a href="http://${escapeHTML(rig.ip)}:${escapeHTML(rig.port)}" target="_blank" class="btn btn-sm btn-outline-secondary px-3 text-white border-secondary">
                                    <i class="bi bi-box-arrow-up-right"></i> Local Link
                                </a>
                                <button class="btn btn-sm btn-outline-danger px-3 delete-rig-btn" data-rig-id="${escapeHTML(rig.id)}" data-rig-name="${escapeHTML(rig.name)}">
                                    <i class="bi bi-trash"></i> Remove
                                </button>
                            </div>
                        </div>
                    </div>
                `;
            }

            fleetGridContainer.appendChild(cardCol);
        });

        // Bind Controls listeners
        bindCardActions();
    }

    function bindCardActions() {
        document.querySelectorAll('.rig-control-btn').forEach(btn => {
            btn.addEventListener('click', async function() {
                const rigId = this.dataset.rigId;
                const endpoint = this.dataset.action;
                const payload = JSON.parse(this.dataset.payload);
                const confirmMsg = this.dataset.confirmMsg;

                if (!confirm(confirmMsg)) return;

                this.disabled = true;
                const origHTML = this.innerHTML;
                this.innerHTML = `<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span> Sending...`;

                try {
                    const res = await fetchWithAuth('/api/fleet/control', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json'
                        },
                        body: JSON.stringify({
                            rig_id: rigId,
                            endpoint: endpoint,
                            payload: payload
                        })
                    });
                    if (!res) return;
                    const data = await res.json();
                    if (res.ok && data.success) {
                        showToast(data.message || "Command successfully executed!", true);
                    } else {
                        showToast(data.message || "Failed to execute command on target rig.", false);
                    }
                } catch (err) {
                    console.error(err);
                    showToast("Failed to communicate with Fleet Manager proxy.", false);
                } finally {
                    this.disabled = false;
                    this.innerHTML = origHTML;
                }
            });
        });

        // Delete rig buttons
        document.querySelectorAll('.delete-rig-btn').forEach(btn => {
            btn.addEventListener('click', async function() {
                const rigId = this.dataset.rigId;
                const name = this.dataset.rigName;

                if (!confirm(`Are you sure you want to remove rig '${name}' from Fleet Manager monitoring?`)) return;

                try {
                    const res = await fetchWithAuth(`/api/rigs/${rigId}`, { method: 'DELETE' });
                    if (!res) return;
                    const data = await res.json();
                    if (res.ok && data.success) {
                        showToast(data.message, true);
                        fetchFleet();
                    } else {
                        showToast(data.message || "Failed to remove rig.", false);
                    }
                } catch (err) {
                    console.error(err);
                    showToast("Failed to contact API.", false);
                }
            });
        });

        // Retry connection buttons
        document.querySelectorAll('.retry-rig-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                fetchFleet();
            });
        });

        // Terminal Log triggers
        document.querySelectorAll('.view-log-btn').forEach(btn => {
            btn.addEventListener('click', function() {
                const rigId = this.dataset.rigId;
                const name = this.dataset.rigName;
                
                activeRigLogName.textContent = name;
                minerLogConsole.textContent = "Connecting to rig and fetching active miner logs...\n";
                currentLogRigId = rigId;

                minerLogModal.show();
            });
        });

        // Remote GPU Overclock modal triggers
        document.querySelectorAll('.open-fleet-oc-btn').forEach(btn => {
            btn.addEventListener('click', function() {
                const rigId = this.dataset.rigId;
                const brand = (this.dataset.brand || '').toUpperCase();
                const gpuIndex = parseInt(this.dataset.gpuIndex, 10) || 0;
                const rig = fleetRigsById[rigId];
                if (!rig || !rig.stats || !fleetOcModal) return;

                const gpus = rig.stats.gpus || [];
                const gpuObj = gpus.find(g => (g.brand || '').toUpperCase() === brand && Number(g.index) === gpuIndex) || {};
                const ocs = rig.stats.overclocks || {};

                document.getElementById('fleetOcRigId').value = rigId;
                document.getElementById('fleetOcBrand').value = brand;
                document.getElementById('fleetOcGpuIndex').value = gpuIndex;
                document.getElementById('fleetOcRigName').textContent = rig.name;
                document.getElementById('fleetOcGpuMeta').textContent = `${brand} GPU #${gpuIndex} — ${gpuObj.model || 'Unknown Model'}`;
                document.getElementById('fleetOcApplyScope').value = 'single';

                document.getElementById('fleetOcNvidiaFields').classList.add('d-none');
                document.getElementById('fleetOcAmdFields').classList.add('d-none');
                document.getElementById('fleetOcIntelFields').classList.add('d-none');

                if (brand === 'NVIDIA') {
                    document.getElementById('fleetOcNvidiaFields').classList.remove('d-none');
                    const prof = ocs.nvidia?.profiles?.[String(gpuIndex)] || {};
                    const cLock = prof.core_lock ?? (parseInt(ocs.nvidia?.core_lock?.[gpuIndex] || '0', 10) || 0);
                    const cOff = prof.core_offset ?? (parseInt(ocs.nvidia?.core_offset?.[gpuIndex] || '0', 10) || 0);
                    const mLock = prof.mem_lock ?? (parseInt(ocs.nvidia?.mem_lock?.[gpuIndex] || '0', 10) || 0);
                    const mOff = prof.mem_offset ?? (parseInt(ocs.nvidia?.mem_offset?.[gpuIndex] || ocs.nvidia?.mem?.[gpuIndex] || '0', 10) || 0);
                    const plVal = prof.pl ?? (parseInt(ocs.nvidia?.pl?.[gpuIndex] || '0', 10) || 0);
                    const fanVal = prof.fan ?? (parseInt(ocs.nvidia?.fan?.[gpuIndex] || '0', 10) || 0);

                    document.getElementById('fleetNvCoreLock').value = cLock === 0 ? '' : cLock;
                    document.getElementById('fleetNvCoreOffset').value = cOff === 0 ? '' : cOff;
                    document.getElementById('fleetNvMemLock').value = mLock === 0 ? '' : mLock;
                    document.getElementById('fleetNvMemOffset').value = mOff === 0 ? '' : mOff;
                    document.getElementById('fleetNvPl').value = plVal === 0 ? '' : plVal;
                    document.getElementById('fleetNvFan').value = fanVal === 0 ? '' : fanVal;

                    const plHint = document.getElementById('fleetNvPlHint');
                    if (plHint) {
                        plHint.textContent = (gpuObj.power_min > 0 && gpuObj.power_max > 0)
                            ? `Card: ${gpuObj.power_min}–${gpuObj.power_max} W`
                            : '0–1000 W';
                    }
                    updateFleetNvVfPreview();
                } else if (brand === 'AMD') {
                    document.getElementById('fleetOcAmdFields').classList.remove('d-none');
                    const a = ocs.amd || {};
                    const pick = arr => (arr?.[gpuIndex] && arr[gpuIndex] !== '0') ? arr[gpuIndex] : '';
                    document.getElementById('fleetAmdCore').value = pick(a.core);
                    document.getElementById('fleetAmdVdd').value = pick(a.vdd);
                    document.getElementById('fleetAmdMem').value = pick(a.mem);
                    document.getElementById('fleetAmdMvdd').value = pick(a.mvdd);
                    document.getElementById('fleetAmdVddci').value = pick(a.vddci);
                    document.getElementById('fleetAmdDpm').value = pick(a.dpm);
                    document.getElementById('fleetAmdRef').value = pick(a.ref);
                    document.getElementById('fleetAmdPl').value = pick(a.pl);
                    document.getElementById('fleetAmdFan').value = pick(a.fan);
                } else if (brand === 'INTEL') {
                    document.getElementById('fleetOcIntelFields').classList.remove('d-none');
                    const prof = ocs.intel?.profiles?.[String(gpuIndex)] || {};
                    document.getElementById('fleetIntelPl').value = prof.pl || (gpuObj.power_limit > 0 ? Math.round(gpuObj.power_limit) : '');
                }

                fleetOcModal.show();
            });
        });
    }

    // Submit Remote GPU Overclock form via Fleet Manager proxy
    const fleetOcForm = document.getElementById('fleetOcForm');
    if (fleetOcForm) {
        fleetOcForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const rigId = document.getElementById('fleetOcRigId').value;
            const brand = document.getElementById('fleetOcBrand').value;
            const gpuIndex = parseInt(document.getElementById('fleetOcGpuIndex').value, 10) || 0;
            const applyScope = document.getElementById('fleetOcApplyScope').value;
            const numOrZero = id => {
                const v = (document.getElementById(id)?.value || '').trim();
                return v === '' ? '0' : v;
            };

            const payload = { brand, index: gpuIndex, apply_scope: applyScope };
            if (brand === 'NVIDIA') {
                payload.core_lock = numOrZero('fleetNvCoreLock');
                payload.core_offset = numOrZero('fleetNvCoreOffset');
                payload.mem_lock = numOrZero('fleetNvMemLock');
                payload.mem_offset = numOrZero('fleetNvMemOffset');
                payload.pl = numOrZero('fleetNvPl');
                payload.fan = numOrZero('fleetNvFan');
            } else if (brand === 'AMD') {
                payload.core = numOrZero('fleetAmdCore');
                payload.vdd = numOrZero('fleetAmdVdd');
                payload.mem = numOrZero('fleetAmdMem');
                payload.mvdd = numOrZero('fleetAmdMvdd');
                payload.vddci = numOrZero('fleetAmdVddci');
                payload.dpm = numOrZero('fleetAmdDpm');
                payload.ref = numOrZero('fleetAmdRef');
                payload.pl = numOrZero('fleetAmdPl');
                payload.fan = numOrZero('fleetAmdFan');
            } else if (brand === 'INTEL') {
                payload.pl = numOrZero('fleetIntelPl');
            }

            const btn = document.getElementById('fleetOcSubmitBtn');
            const origHTML = btn.innerHTML;
            btn.disabled = true;
            btn.innerHTML = `<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span> Applying...`;

            try {
                const res = await fetchWithAuth('/api/fleet/control', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        rig_id: rigId,
                        endpoint: '/api/overclock',
                        payload
                    })
                });
                if (!res) return;
                const data = await res.json();
                if (res.ok && data.success) {
                    showToast(data.message || 'Remote overclock applied!', true);
                    fleetOcModal.hide();
                    fetchFleet();
                } else {
                    showToast(data.message || 'Failed to apply remote overclock.', false);
                }
            } catch (err) {
                console.error(err);
                showToast('Network error applying remote overclock.', false);
            } finally {
                btn.disabled = false;
                btn.innerHTML = origHTML;
            }
        });
    }

    // Modal Logs Polling handlers
    async function fetchRigLog() {
        if (!currentLogRigId) return;
        try {
            const res = await fetchWithAuth(`/api/fleet/log/${currentLogRigId}`);
            if (!res) return;
            if (res.ok) {
                const data = await res.json();
                if (data.success && data.log) {
                    minerLogConsole.textContent = data.log;
                    minerLogConsole.scrollTop = minerLogConsole.scrollHeight;
                } else {
                    minerLogConsole.textContent = `[Error] ${data.message || 'Log file is currently empty.'}`;
                }
            } else {
                minerLogConsole.textContent = `[Error] Rig returned HTTP status code ${res.status}.`;
            }
        } catch (err) {
            console.error(err);
            minerLogConsole.textContent = `[Connection Error] Failed to fetch log updates.`;
        }
    }

    minerLogModalEl.addEventListener('shown.bs.modal', () => {
        fetchRigLog();
        logPollInterval = setInterval(fetchRigLog, 2000);
    });

    minerLogModalEl.addEventListener('hidden.bs.modal', () => {
        if (logPollInterval) {
            clearInterval(logPollInterval);
            logPollInterval = null;
        }
        currentLogRigId = null;
    });

    // Add Rig Form submit trigger
    addRigForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        addRigError.classList.add('d-none');

        const submitBtn = document.getElementById('addRigSubmitBtn');
        const origHTML = submitBtn.innerHTML;
        submitBtn.disabled = true;
        submitBtn.innerHTML = `<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span> Verifying...`;

        const name = document.getElementById('rigName').value.trim();
        const ip = document.getElementById('rigIp').value.trim();
        const port = parseInt(document.getElementById('rigPort').value.trim());
        const pin = document.getElementById('rigPin').value.trim();

        try {
            const res = await fetchWithAuth('/api/rigs', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    name: name,
                    ip: ip,
                    port: port,
                    pin: pin
                })
            });
            if (!res) return;
            const data = await res.json();
            if (res.ok && data.success) {
                showToast(data.message, true);
                addRigForm.reset();
                addRigModal.hide();
                fetchFleet();
            } else {
                addRigError.textContent = data.message || "Failed to register rig.";
                addRigError.classList.remove('d-none');
            }
        } catch (err) {
            console.error(err);
            addRigError.textContent = "Network timeout trying to verify credentials. Make sure port is open.";
            addRigError.classList.remove('d-none');
        } finally {
            submitBtn.disabled = false;
            submitBtn.innerHTML = origHTML;
        }
    });

    // Login Form Submit handler
    document.getElementById('loginForm').addEventListener('submit', async function(e) {
        e.preventDefault();
        const pin = document.getElementById('loginPin').value.trim();
        const submitBtn = this.querySelector('button[type="submit"]');
        submitBtn.disabled = true;
        submitBtn.innerHTML = `<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span> Authorizing...`;
        document.getElementById('loginError').classList.add('d-none');

        try {
            const res = await fetch('/api/login', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ pin })
            });
            const data = await res.json();
            if (res.ok && data.success) {
                csrfToken = data.csrf_token;
                document.getElementById('loginOverlay').classList.add('d-none');
                document.getElementById('loginOverlay').classList.remove('d-flex');
                document.getElementById('loginPin').value = '';
                fetchFleet();
                startFleetPolling();
            } else {
                document.getElementById('loginError').textContent = data.message || "Invalid Access PIN.";
                document.getElementById('loginError').classList.remove('d-none');
            }
        } catch (err) {
            console.error(err);
            document.getElementById('loginError').textContent = "Connection error checking credentials.";
            document.getElementById('loginError').classList.remove('d-none');
        } finally {
            submitBtn.disabled = false;
            submitBtn.innerHTML = `Authorize Fleet Session`;
        }
    });

    // Refresh button click
    refreshFleetBtn.addEventListener('click', fetchFleet);

    // Initial page load fetch
    checkAuth();
});
