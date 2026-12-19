let KF_RFQ_TAXONOMY = {};

function escHubHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function getHubUserPayload() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return null;
    try {
        return JSON.parse(window.atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
    } catch (e) {
        return null;
    }
}

function populateRfqCommodities() {
    const catSel = document.getElementById('rfq-category');
    const commSel = document.getElementById('rfq-commodity');
    if (!catSel || !commSel) return;
    const opt = catSel.options[catSel.selectedIndex];
    const catName = (opt && opt.getAttribute('data-cat-name')) || (opt && opt.text) || '';
    const specs = KF_RFQ_TAXONOMY[catName] || [];
    commSel.innerHTML = specs.map((s) => `<option value="${escHubHtml(s.name)}">${escHubHtml(s.name)}</option>`).join('');
    populateRfqVarietiesAndUnits();
}

function populateRfqVarietiesAndUnits() {
    const catSel = document.getElementById('rfq-category');
    const commSel = document.getElementById('rfq-commodity');
    const varSel = document.getElementById('rfq-variety');
    const unitSel = document.getElementById('rfq-unit');
    if (!catSel || !commSel || !varSel || !unitSel) return;

    const opt = catSel.options[catSel.selectedIndex];
    const catName = (opt && opt.getAttribute('data-cat-name')) || (opt && opt.text) || '';
    const spec = (KF_RFQ_TAXONOMY[catName] || []).find((s) => s.name === commSel.value);
    if (!spec) {
        varSel.innerHTML = '';
        unitSel.innerHTML = '';
        return;
    }
    varSel.innerHTML = (spec.varieties || ['Standard']).map((v) => `<option value="${escHubHtml(v)}">${escHubHtml(v)}</option>`).join('');
    unitSel.innerHTML = (spec.units || ['Units']).map((u) => `<option value="${escHubHtml(u)}">${escHubHtml(u)}</option>`).join('');
}

function toggleRfqCreateBox() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }
    const box = document.getElementById('rfq-create-box');
    if (box) box.classList.toggle('hidden');
}

async function submitRfqForm() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }
    const statusEl = document.getElementById('rfq-create-status');
    const commodity = (document.getElementById('rfq-commodity') || {}).value || '';
    const variety = (document.getElementById('rfq-variety') || {}).value || '';
    const rawHeadline = (document.getElementById('rfq-crop').value || '').trim();
    const fallbackName = variety && variety !== 'Standard' ? `${commodity} (${variety})` : commodity;

    const payload = {
        category_id: document.getElementById('rfq-category').value || null,
        commodity: commodity,
        variety: variety,
        crop_name: rawHeadline || fallbackName,
        quantity_needed: parseInt(document.getElementById('rfq-qty').value || '1', 10),
        unit_label: document.getElementById('rfq-unit').value || 'bags',
        target_price_ghs: document.getElementById('rfq-target-price').value || null,
        region: document.getElementById('rfq-region').value || '',
        delivery_deadline: (document.getElementById('rfq-deadline').value || '').trim(),
        notes: (document.getElementById('rfq-notes').value || '').trim()
    };

    try {
        const res = await fetch('/api/rfq', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (res.ok) {
            if (statusEl) statusEl.innerText = data.message || 'Published!';
            document.getElementById('rfq-crop').value = '';
            document.getElementById('rfq-notes').value = '';
            document.getElementById('rfq-create-box').classList.add('hidden');
            loadRfqList();
        } else {
            if (statusEl) statusEl.innerText = data.error || 'Could not publish request.';
        }
    } catch (err) {
        if (statusEl) statusEl.innerText = 'Network error submitting bulk request.';
    }
}

let activeQuoteRfqId = null;

function openQuoteModal(rfqId, cropName) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }
    activeQuoteRfqId = rfqId;
    const titleEl = document.getElementById('quote-modal-rfq-title');
    if (titleEl) titleEl.innerText = `Quote for: ${cropName}`;
    document.getElementById('quote-price-input').value = '';
    document.getElementById('quote-note-input').value = '';
    document.getElementById('quote-modal-status').innerText = '';
    document.getElementById('rfq-quote-modal').classList.remove('hidden');
}

function closeQuoteModal() {
    activeQuoteRfqId = null;
    document.getElementById('rfq-quote-modal').classList.add('hidden');
}

async function submitRfqQuote() {
    if (!activeQuoteRfqId) return;
    const token = localStorage.getItem('kfarmer_access');
    const statusEl = document.getElementById('quote-modal-status');
    const priceVal = document.getElementById('quote-price-input').value;
    const noteVal = document.getElementById('quote-note-input').value.trim();

    try {
        const res = await fetch(`/api/rfq/${activeQuoteRfqId}/quotes`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({
                price_ghs: priceVal,
                delivery_note: noteVal
            })
        });
        const data = await res.json();
        if (res.ok) {
            closeQuoteModal();
            loadRfqList();
            alert(data.message || 'Quote submitted!');
        } else {
            statusEl.innerText = data.error || 'Failed to submit quote.';
        }
    } catch (err) {
        statusEl.innerText = 'Network error sending quote.';
    }
}

function switchHubTab(tabName, btnEl) {
    document.querySelectorAll('.kf-hub-tab').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('.kf-hub-panel').forEach((p) => p.classList.remove('active'));
    if (btnEl) btnEl.classList.add('active');
    const panel = document.getElementById('hub-panel-' + tabName);
    if (panel) panel.classList.add('active');

    if (tabName === 'rfq') loadRfqList();
    if (tabName === 'prices') loadPriceIndex();
    if (tabName === 'alerts') loadSavedAlerts();
}

async function loadPriceIndex() {
    const tbody = document.getElementById('price-index-body');
    if (!tbody) return;

    const tableEl = tbody.closest('table');
    const thead = tableEl ? tableEl.querySelector('thead') : null;
    if (thead) {
        thead.innerHTML = `
            <tr>
                <th>Commodity / Category</th>
                <th>Region</th>
                <th>Listings</th>
                <th class="num-col">Min Price</th>
                <th class="num-col">Average Price</th>
                <th class="num-col">Max Price</th>
                <th class="num-col">Total Stock</th>
            </tr>
        `;
    }

    tbody.innerHTML = '<tr><td colspan="7">Calculating live regional benchmarks...</td></tr>';

    const params = new URLSearchParams();
    const reg = (document.getElementById('price-filter-region') || {}).value || '';
    const cat = (document.getElementById('price-filter-cat') || {}).value || '';
    if (reg) params.set('region', reg);
    if (cat) params.set('category_id', cat);

    try {
        const res = await fetch('/api/market/price-index?' + params.toString());
        const data = await res.json();
        const summary = data.summary || {};
        const lEl = document.getElementById('kpi-idx-listings');
        const cEl = document.getElementById('kpi-idx-cats');
        const rEl = document.getElementById('kpi-idx-regions');
        if (lEl) lEl.innerText = summary.total_listings ?? 0;
        if (cEl) cEl.innerText = summary.categories_tracked ?? 0;
        if (rEl) rEl.innerText = summary.regions_tracked ?? 0;

        const rows = data.rows || [];
        if (rows.length === 0) {
            tbody.innerHTML = '<tr><td colspan="7">No active listings match that Region / Category filter yet.</td></tr>';
            return;
        }
        tbody.innerHTML = rows.map((r) => {
            const hasComm = Boolean(r.commodity);
            const primaryTitle = hasComm
                ? (r.variety && r.variety !== 'Standard' ? `${r.commodity} (${r.variety})` : r.commodity)
                : (r.category_name || 'Produce');
            const subParts = [];
            if (hasComm && r.category_name) subParts.push(r.category_name);
            if (r.unit_label) subParts.push(r.unit_label);
            const subHtml = subParts.length
                ? `<div class="kf-pt-sub">${escHubHtml(subParts.join(' • '))}</div>`
                : '';

            const listNum = r.listing_count ?? 0;
            const sampleHtml = r.seller_count
                ? `<span class="kf-pt-count">${r.seller_count} seller${r.seller_count === 1 ? '' : 's'}</span><div class="kf-pt-sub">${listNum} ad${listNum === 1 ? '' : 's'}</div>`
                : `<span class="kf-pt-count">${listNum}</span> ad${listNum === 1 ? '' : 's'}`;

            const stockUnitHtml = r.unit_label
                ? `<div class="kf-pt-sub">${escHubHtml(r.unit_label)}</div>`
                : '';

            return `
                <tr>
                    <td><strong>${escHubHtml(primaryTitle)}</strong>${subHtml}</td>
                    <td><span class="kf-pt-region-pill">${escHubHtml(r.region || 'All Regions')}</span></td>
                    <td>${sampleHtml}</td>
                    <td class="num-col">GH₵ ${Number(r.min_price_ghs || 0).toFixed(2)}</td>
                    <td class="num-col"><strong class="kf-pt-avg">GH₵ ${Number(r.avg_price_ghs || 0).toFixed(2)}</strong></td>
                    <td class="num-col">GH₵ ${Number(r.max_price_ghs || 0).toFixed(2)}</td>
                    <td class="num-col"><strong>${r.total_stock ?? 0}</strong>${stockUnitHtml}</td>
                </tr>
            `;
        }).join('');
    } catch (err) {
        tbody.innerHTML = '<tr><td colspan="7">Could not load regional price index.</td></tr>';
    }
}

async function loadSavedAlerts() {
    const container = document.getElementById('alerts-list-container');
    if (!container) return;
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        container.innerHTML = '<p class="kf-rfq-meta">Please <a href="/login?next=/market-hub">sign in</a> to view and create personal price-drop alerts.</p>';
        return;
    }
    container.innerHTML = '<p class="kf-rfq-meta">Loading your alerts...</p>';
    try {
        const res = await fetch('/api/alerts', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        const alerts = data.alerts || [];
        if (alerts.length === 0) {
            container.innerHTML = '<p class="kf-rfq-meta">You have no active price-drop alerts yet.</p>';
            return;
        }
        container.innerHTML = alerts.map((a) => {
            const regTxt = a.region ? escHubHtml(a.region) : 'All Regions';
            const maxTxt = a.max_price_ghs ? ` &le; GH₵ ${Number(a.max_price_ghs).toFixed(2)}` : '';
            return `
                <div class="kf-alert-item">
                    <div>
                        <strong>${escHubHtml(a.query_text)}</strong>
                        <p class="kf-rfq-meta">${regTxt}${maxTxt}</p>
                    </div>
                    <button type="button" class="btn-danger btn-sm" onclick="deleteSavedAlert(${a.id})">Remove</button>
                </div>
            `;
        }).join('');
    } catch (err) {
        container.innerHTML = '<p class="kf-rfq-meta">Could not load alerts right now.</p>';
    }
}

async function createSavedAlert() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login?next=/market-hub';
        return;
    }
    const statusEl = document.getElementById('alert-create-status');
    const kw = (document.getElementById('alert-keyword').value || '').trim();
    const reg = (document.getElementById('alert-region').value || '').trim();
    const maxP = (document.getElementById('alert-max-price').value || '').trim();
    if (!kw) {
        if (statusEl) statusEl.innerText = 'Enter a produce keyword (e.g. Pona Yam).';
        return;
    }
    try {
        const res = await fetch('/api/alerts', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({
                query_text: kw,
                region: reg || null,
                max_price_ghs: maxP || null
            })
        });
        const data = await res.json();
        if (res.ok) {
            if (statusEl) statusEl.innerText = data.message || 'Price-drop alert saved!';
            document.getElementById('alert-keyword').value = '';
            document.getElementById('alert-max-price').value = '';
            loadSavedAlerts();
        } else {
            if (statusEl) statusEl.innerText = data.error || 'Could not save price alert.';
        }
    } catch (err) {
        if (statusEl) statusEl.innerText = 'Network error saving alert.';
    }
}

async function deleteSavedAlert(alertId) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch(`/api/alerts/${alertId}`, {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        if (res.ok) loadSavedAlerts();
    } catch (err) {}
}

async function acceptRfqQuote(rfqId, quoteId) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    if (!confirm('Accept this supplier quote and mark this bulk request as fulfilled?')) return;
    try {
        const res = await fetch(`/api/rfq/${rfqId}/quotes/${quoteId}/accept`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        alert(data.message || data.error);
        loadRfqList();
    } catch (err) {
        alert('Network error accepting quote.');
    }
}

async function loadRfqList() {
    const listEl = document.getElementById('rfq-list-grid');
    if (!listEl) return;
    listEl.innerHTML = '<p>Loading wholesale bulk requests...</p>';

    const token = localStorage.getItem('kfarmer_access');
    const q = (document.getElementById('rfq-search-input').value || '').trim();
    const region = document.getElementById('rfq-filter-region').value || '';
    const status = document.getElementById('rfq-filter-status').value || 'open';

    const params = new URLSearchParams();
    params.set('status', status);
    if (q) params.set('q', q);
    if (region) params.set('region', region);

    const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
    try {
        const res = await fetch('/api/rfq?' + params.toString(), { headers });
        const data = await res.json();
        const rfqs = data.rfqs || [];
        if (rfqs.length === 0) {
            listEl.innerHTML = '<p>No wholesale requests found for your filters.</p>';
            return;
        }

        const payload = getHubUserPayload();
        const isLoggedIn = !!payload;

        listEl.innerHTML = '';
        rfqs.forEach((r) => {
            const card = document.createElement('div');
            card.className = 'kf-rfq-card';

            const statusCls = r.status === 'fulfilled' ? 'is-fulfilled' : '';
            const targetTxt = r.target_price_ghs ? `GH₵ ${Number(r.target_price_ghs).toFixed(2)}` : 'Open to quotes';
            const deadlineTxt = r.delivery_deadline ? ` &bull; Needed by: <strong>${escHubHtml(r.delivery_deadline)}</strong>` : '';
            const taxBadge = r.commodity
                ? `<p class="kf-rfq-meta"><strong>Commodity:</strong> ${escHubHtml(r.commodity)}${r.variety && r.variety !== 'Standard' ? ` (${escHubHtml(r.variety)})` : ''}</p>`
                : '';

            let quotesHtml = '';
            if (Array.isArray(r.quotes) && r.quotes.length > 0) {
                quotesHtml = `<div class="kf-rfq-quotes-box"><strong>Quotes (${r.quotes.length}):</strong>` +
                    r.quotes.map((qt) => {
                        const acceptBtn = (r.is_owner && r.status === 'open' && qt.status === 'pending')
                            ? `<button type="button" onclick="acceptRfqQuote(${r.id}, ${qt.id})" class="btn-primary btn-sm">Accept Quote</button>`
                            : `<span class="badge">${escHubHtml(String(qt.status || 'pending').toUpperCase())}</span>`;
                        return `
                            <div class="kf-quote-item">
                                <div class="kf-quote-head">
                                    <span>${escHubHtml(qt.seller_name)} (${escHubHtml(qt.seller_region)})</span>
                                    <span>GH₵ ${Number(qt.price_ghs).toFixed(2)}</span>
                                </div>
                                ${qt.delivery_note ? `<p class="kf-rfq-meta">${escHubHtml(qt.delivery_note)}</p>` : ''}
                                <div class="kf-hub-modal-actions">${acceptBtn}</div>
                            </div>
                        `;
                    }).join('') +
                    `</div>`;
            }

            const quoteBtnHtml = (r.status === 'open' && !r.is_owner && isLoggedIn)
                ? `<button type="button" class="btn-primary btn-sm btn-submit-quote">Submit Seller Quote</button>`
                : '';

            card.innerHTML = `
                <div class="kf-rfq-head">
                    <h3 class="kf-rfq-title">${escHubHtml(r.crop_name)}</h3>
                    <span class="kf-rfq-status ${statusCls}">${escHubHtml(r.status)}</span>
                </div>
                ${taxBadge}
                <p class="kf-rfq-meta"><strong>Quantity:</strong> ${r.quantity_needed} ${escHubHtml(r.unit_label)} &bull; <strong>Category:</strong> ${escHubHtml(r.category_name)}</p>
                <p class="kf-rfq-meta"><strong>Region:</strong> ${escHubHtml(r.region)}${deadlineTxt}</p>
                <p class="kf-rfq-meta"><strong>Target Budget:</strong> ${targetTxt} &bull; <strong>Quotes:</strong> ${r.quote_count}</p>
                <p class="kf-rfq-meta"><strong>Buyer:</strong> ${escHubHtml(r.buyer_name)}</p>
                ${r.notes ? `<p class="kf-rfq-meta">${escHubHtml(r.notes)}</p>` : ''}
                ${quoteBtnHtml}
                ${quotesHtml}
            `;

            const qBtn = card.querySelector('.btn-submit-quote');
            if (qBtn) {
                qBtn.addEventListener('click', () => openQuoteModal(r.id, r.crop_name));
            }
            listEl.appendChild(card);
        });
    } catch (err) {
        listEl.innerHTML = '<p>Could not load wholesale requests.</p>';
    }
}

document.addEventListener('DOMContentLoaded', async () => {
    try {
        const res = await fetch('/api/taxonomy');
        const data = await res.json();
        KF_RFQ_TAXONOMY = data.taxonomy || {};
    } catch (e) {}
    populateRfqCommodities();
    loadRfqList();
    const priceRegEl = document.getElementById('price-filter-region');
    if (priceRegEl) priceRegEl.addEventListener('change', loadPriceIndex);
    const priceCatEl = document.getElementById('price-filter-cat');
    if (priceCatEl) priceCatEl.addEventListener('change', loadPriceIndex);
});
