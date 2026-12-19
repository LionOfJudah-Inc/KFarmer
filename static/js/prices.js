let KF_TAXONOMY = {};

function escPricesHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function switchPricesTab(tabName, btnEl) {
    document.querySelectorAll('.kf-prices-tab').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('.kf-prices-panel').forEach((p) => p.classList.remove('active'));
    if (btnEl) btnEl.classList.add('active');
    const panel = document.getElementById('prices-panel-' + tabName);
    if (panel) panel.classList.add('active');

    if (tabName === 'index') loadRegionalPriceIndex();
    if (tabName === 'movements') loadPriceMovements();
}

function getSelectedCategoryName(selectEl) {
    if (!selectEl || selectEl.selectedIndex < 0) return '';
    return selectEl.options[selectEl.selectedIndex].getAttribute('data-cat-name') || selectEl.options[selectEl.selectedIndex].text || '';
}

function populateIndexCommodities() {
    const catSel = document.getElementById('idx-filter-cat');
    const commSel = document.getElementById('idx-filter-commodity');
    const varSel = document.getElementById('idx-filter-variety');
    if (!commSel || !varSel) return;

    const catName = getSelectedCategoryName(catSel);
    let specs = [];
    if (catName && KF_TAXONOMY[catName]) {
        specs = KF_TAXONOMY[catName].filter((s) => s.name !== 'Other');
    } else {
        Object.values(KF_TAXONOMY).forEach((list) => {
            list.forEach((s) => {
                if (s.name !== 'Other' && !specs.some((x) => x.name === s.name)) specs.push(s);
            });
        });
    }

    commSel.innerHTML = '<option value="">All Commodities</option>' +
        specs.map((s) => `<option value="${escPricesHtml(s.name)}">${escPricesHtml(s.name)}</option>`).join('');
    varSel.innerHTML = '<option value="">All Varieties</option>';
}

function populateIndexVarieties() {
    const commName = (document.getElementById('idx-filter-commodity') || {}).value || '';
    const varSel = document.getElementById('idx-filter-variety');
    if (!varSel) return;
    if (!commName) {
        varSel.innerHTML = '<option value="">All Varieties</option>';
        return;
    }
    let found = null;
    Object.values(KF_TAXONOMY).forEach((list) => {
        const match = list.find((s) => s.name === commName);
        if (match) found = match;
    });
    const vars = found ? (found.varieties || []).filter((v) => v !== 'Other / Mixed') : [];
    varSel.innerHTML = '<option value="">All Varieties</option>' +
        vars.map((v) => `<option value="${escPricesHtml(v)}">${escPricesHtml(v)}</option>`).join('');
}

function populateAlertCommodities() {
    const catSel = document.getElementById('pm-category');
    const commSel = document.getElementById('pm-commodity');
    if (!catSel || !commSel) return;
    const catName = getSelectedCategoryName(catSel);
    const specs = (KF_TAXONOMY[catName] || []).filter((s) => s.name !== 'Other');
    commSel.innerHTML = specs.map((s) => `<option value="${escPricesHtml(s.name)}">${escPricesHtml(s.name)}</option>`).join('');
    populateAlertVarietiesAndUnits();
}

function populateAlertVarietiesAndUnits() {
    const catSel = document.getElementById('pm-category');
    const commSel = document.getElementById('pm-commodity');
    const varSel = document.getElementById('pm-variety');
    const unitSel = document.getElementById('pm-unit');
    if (!catSel || !commSel || !varSel || !unitSel) return;

    const catName = getSelectedCategoryName(catSel);
    const commName = commSel.value;
    const spec = (KF_TAXONOMY[catName] || []).find((s) => s.name === commName);
    if (!spec) {
        varSel.innerHTML = '';
        unitSel.innerHTML = '';
        return;
    }
    const vars = (spec.varieties || ['Standard']).filter((v) => v !== 'Other / Mixed');
    varSel.innerHTML = vars.map((v) => `<option value="${escPricesHtml(v)}">${escPricesHtml(v)}</option>`).join('');
    const units = spec.units || ['Units'];
    unitSel.innerHTML = units.map((u) => `<option value="${escPricesHtml(u)}">${escPricesHtml(u)}</option>`).join('');
}

function updatePercentPreview() {
    const prevVal = parseFloat((document.getElementById('pm-prev-price') || {}).value || '0');
    const newVal = parseFloat((document.getElementById('pm-new-price') || {}).value || '0');
    const dir = (document.getElementById('pm-direction') || {}).value || 'drop';
    const previewEl = document.getElementById('pm-pct-preview');
    if (!previewEl) return;
    if (prevVal > 0 && newVal > 0) {
        const pct = (((newVal - prevVal) / prevVal) * 100).toFixed(1);
        const sign = pct > 0 ? '+' : '';
        previewEl.innerText = `Calculated change: ${sign}${pct}% (${dir === 'drop' ? 'Price Drop' : 'Price Increment'})`;
    } else {
        previewEl.innerText = '';
    }
}

async function loadRegionalPriceIndex() {
    const tbody = document.getElementById('idx-table-body');
    const natCard = document.getElementById('idx-national-card');
    const natBody = document.getElementById('idx-national-body');
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="9">Calculating live regional averages...</td></tr>';

    const params = new URLSearchParams();
    const reg = (document.getElementById('idx-filter-region') || {}).value || '';
    const cat = (document.getElementById('idx-filter-cat') || {}).value || '';
    const comm = (document.getElementById('idx-filter-commodity') || {}).value || '';
    const vari = (document.getElementById('idx-filter-variety') || {}).value || '';
    if (reg) params.set('region', reg);
    if (cat) params.set('category_id', cat);
    if (comm) params.set('commodity', comm);
    if (vari) params.set('variety', vari);

    try {
        const res = await fetch('/api/market/price-index?' + params.toString());
        const data = await res.json();
        const summary = data.summary || {};
        document.getElementById('kpi-idx-listings').innerText = summary.total_listings ?? 0;
        document.getElementById('kpi-idx-comms').innerText = summary.commodities_tracked ?? 0;
        document.getElementById('kpi-idx-regions').innerText = summary.regions_tracked ?? 0;

        const rows = data.rows || [];
        if (rows.length === 0) {
            tbody.innerHTML = '<tr><td colspan="9">No active listings match that exact Region / Commodity / Variety yet. See the All-Ghana Benchmark below.</td></tr>';
        } else {
            tbody.innerHTML = rows.map((r) => {
                const sampleCls = r.confidence === 'strong' ? 'is-strong' : '';
                const sampleTxt = `${r.seller_count} seller${r.seller_count === 1 ? '' : 's'} (${r.listing_count} ads)`;
                return `
                    <tr>
                        <td><strong>${escPricesHtml(r.commodity)}</strong></td>
                        <td>${escPricesHtml(r.variety)}</td>
                        <td>${escPricesHtml(r.unit_label)}</td>
                        <td>${escPricesHtml(r.region)}</td>
                        <td><span class="kf-sample-pill ${sampleCls}">${escPricesHtml(sampleTxt)}</span></td>
                        <td>GH₵ ${Number(r.min_price_ghs).toFixed(2)}</td>
                        <td><strong>GH₵ ${Number(r.avg_price_ghs).toFixed(2)}</strong></td>
                        <td>GH₵ ${Number(r.max_price_ghs).toFixed(2)}</td>
                        <td>${r.total_stock}</td>
                    </tr>
                `;
            }).join('');
        }

        const natRows = data.national_benchmarks || [];
        if (natCard && natBody) {
            if (reg && natRows.length > 0 && rows.length < 2) {
                natCard.classList.remove('hidden');
                natBody.innerHTML = natRows.map((nr) => `
                    <tr>
                        <td><strong>${escPricesHtml(nr.commodity)}</strong></td>
                        <td>${escPricesHtml(nr.variety)}</td>
                        <td>${escPricesHtml(nr.unit_label)}</td>
                        <td>${nr.seller_count} sellers (${nr.listing_count} ads)</td>
                        <td>GH₵ ${Number(nr.min_price_ghs).toFixed(2)}</td>
                        <td><strong>GH₵ ${Number(nr.avg_price_ghs).toFixed(2)}</strong></td>
                        <td>GH₵ ${Number(nr.max_price_ghs).toFixed(2)}</td>
                    </tr>
                `).join('');
            } else {
                natCard.classList.add('hidden');
            }
        }
    } catch (err) {
        tbody.innerHTML = '<tr><td colspan="9">Could not load regional price index.</td></tr>';
    }
}

function toggleMovementSubmitForm() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }
    const box = document.getElementById('pm-submit-box');
    if (box) box.classList.toggle('hidden');
}

async function submitPriceMovement() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }
    const statusEl = document.getElementById('pm-submit-status');
    const payload = {
        region: document.getElementById('pm-region').value,
        category_id: document.getElementById('pm-category').value,
        commodity: document.getElementById('pm-commodity').value,
        variety: document.getElementById('pm-variety').value,
        unit_label: document.getElementById('pm-unit').value,
        direction: document.getElementById('pm-direction').value,
        previous_price_ghs: document.getElementById('pm-prev-price').value,
        new_price_ghs: document.getElementById('pm-new-price').value,
        market_note: (document.getElementById('pm-note').value || '').trim()
    };

    try {
        const res = await fetch('/api/price-movements', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (res.ok) {
            if (statusEl) statusEl.innerText = data.message || 'Submitted for Admin approval!';
            document.getElementById('pm-prev-price').value = '';
            document.getElementById('pm-new-price').value = '';
            document.getElementById('pm-note').value = '';
            document.getElementById('pm-pct-preview').innerText = '';
            loadPriceMovements();
        } else {
            if (statusEl) statusEl.innerText = data.error || 'Could not submit report.';
        }
    } catch (err) {
        if (statusEl) statusEl.innerText = 'Network error submitting price report.';
    }
}

async function loadPriceMovements() {
    const grid = document.getElementById('pm-approved-grid');
    const mineCard = document.getElementById('pm-my-submissions-card');
    const mineList = document.getElementById('pm-my-submissions-list');
    if (!grid) return;

    const params = new URLSearchParams();
    const reg = (document.getElementById('pm-filter-region') || {}).value || '';
    const dir = (document.getElementById('pm-filter-direction') || {}).value || '';
    if (reg) params.set('region', reg);
    if (dir) params.set('direction', dir);

    const token = localStorage.getItem('kfarmer_access');
    const headers = token ? { 'Authorization': `Bearer ${token}` } : {};

    try {
        const res = await fetch('/api/price-movements?' + params.toString(), { headers });
        const data = await res.json();
        const items = data.movements || [];
        if (items.length === 0) {
            grid.innerHTML = '<p>No approved price drops or increments match your filters yet.</p>';
        } else {
            grid.innerHTML = items.map((m) => {
                const isDrop = m.direction === 'drop';
                const arrow = isDrop ? '↓' : '↑';
                const sign = m.percent_change > 0 ? '+' : '';
                const cls = isDrop ? 'is-drop' : 'is-increment';
                const varLabel = m.variety && m.variety !== 'Standard' ? ` (${m.variety})` : '';
                return `
                    <article class="kf-move-card">
                        <div class="kf-move-head">
                            <h3 class="kf-move-title">${escPricesHtml(m.commodity)}${escPricesHtml(varLabel)}</h3>
                            <span class="kf-dir-badge ${cls}">${arrow} ${sign}${Number(m.percent_change).toFixed(1)}%</span>
                        </div>
                        <p class="kf-move-meta"><strong>Region:</strong> ${escPricesHtml(m.region)} &bull; <strong>Unit:</strong> ${escPricesHtml(m.unit_label)}</p>
                        <p class="kf-move-meta"><strong>Moved:</strong> GH₵ ${Number(m.previous_price_ghs).toFixed(2)} &rarr; <strong>GH₵ ${Number(m.new_price_ghs).toFixed(2)}</strong></p>
                        <p class="kf-move-meta"><strong>Reported by:</strong> ${escPricesHtml(m.submitted_by_name)} (${escPricesHtml(String(m.submitter_role || 'buyer').toUpperCase())})</p>
                        ${m.market_note ? `<p class="kf-move-meta">${escPricesHtml(m.market_note)}</p>` : ''}
                    </article>
                `;
            }).join('');
        }

        const mine = data.my_submissions || [];
        if (mineCard && mineList && token) {
            mineCard.classList.remove('hidden');
            if (mine.length === 0) {
                mineList.innerHTML = '<p class="kf-move-meta">You have not submitted any price drop or increment reports yet.</p>';
            } else {
                mineList.innerHTML = mine.map((s) => {
                    const cls = s.status === 'approved' ? 'is-approved' : (s.status === 'rejected' ? 'is-rejected' : '');
                    const sign = s.percent_change > 0 ? '+' : '';
                    return `
                        <div class="kf-my-sub-item">
                            <span><strong>${escPricesHtml(s.commodity)} (${escPricesHtml(s.variety)})</strong> &bull; ${escPricesHtml(s.region)} &bull; GH₵ ${Number(s.previous_price_ghs).toFixed(2)} &rarr; GH₵ ${Number(s.new_price_ghs).toFixed(2)} (${sign}${Number(s.percent_change).toFixed(1)}%)</span>
                            <span class="kf-sub-status ${cls}">${escPricesHtml(s.status)}</span>
                        </div>
                    `;
                }).join('');
            }
        }
    } catch (err) {
        grid.innerHTML = '<p>Failed to load price movement reports.</p>';
    }
}

document.addEventListener('DOMContentLoaded', async () => {
    try {
        const res = await fetch('/api/taxonomy');
        const data = await res.json();
        KF_TAXONOMY = data.taxonomy || {};
    } catch (e) {}
    populateIndexCommodities();
    populateAlertCommodities();
    loadRegionalPriceIndex();
});
