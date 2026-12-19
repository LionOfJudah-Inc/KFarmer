function escOrdersHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function isOrdersPaymentsEnabled() {
    const panel = document.querySelector('.kf-orders-panel');
    return !!(panel && panel.getAttribute('data-payments-enabled') === '1');
}

document.addEventListener('DOMContentLoaded', loadOrders);

const ORDER_STEPS = [
    { key: 'agreed', label: 'Accepted' },
    { key: 'packed', label: 'Packed' },
    { key: 'dispatched', label: 'Dispatched' },
    { key: 'delivered', label: 'Delivered' },
    { key: 'completed', label: 'Completed' }
];

function renderOrderTimeline(statusVal) {
    const s = String(statusVal || '').toLowerCase();
    if (s === 'cancelled') {
        return '<div class="kf-order-timeline is-cancelled"><span class="kf-tl-cancelled">Order Cancelled</span></div>';
    }
    const statusOrder = ['agreed', 'packed', 'dispatched', 'delivered', 'completed'];
    let curIdx = statusOrder.indexOf(s);
    if (curIdx < 0) curIdx = 0;

    return `<div class="kf-order-timeline">` +
        ORDER_STEPS.map((st, idx) => {
            const cls = idx < curIdx ? 'is-done' : (idx === curIdx ? 'is-current' : '');
            return `<div class="kf-tl-step ${cls}"><span class="kf-tl-dot"></span><span class="kf-tl-label">${escOrdersHtml(st.label)}</span></div>`;
        }).join('') +
        `</div>`;
}

function renderOrderSummaryHtml(o, partnerLabel, partnerValue, isSale) {
    const orderCode = o.order_code || `Order:${parseInt(o.order_id)}`;
    const qty = typeof o.quantity === 'number' ? o.quantity : 1;
    const unit = o.unit_label || 'units';
    const methodLabel = String(o.delivery_method || 'pickup').replace(/_/g, ' ').toUpperCase();
    const totalStr = typeof o.total_ghs === 'number' ? `GH₵ ${Number(o.total_ghs).toFixed(2)}` : '';
    const payEnabled = isOrdersPaymentsEnabled();
    const payMethod = String(o.payment_method || 'cod').replace(/_/g, ' ').toUpperCase();
    const payStatus = String(o.payment_status || 'cod_pending').replace(/_/g, ' ').toUpperCase();
    const payRowHtml = payEnabled
        ? `<div class="kf-order-pay-row">
            <span class="kf-pay-pill">${escOrdersHtml(payMethod)}</span>
            <span class="kf-pay-status-pill is-${escOrdersHtml(o.payment_status || 'cod_pending')}">${escOrdersHtml(payStatus)}</span>
        </div>`
        : `<div class="kf-order-pay-row"><span class="kf-pay-pill">CASH ON DELIVERY</span></div>`;
    const codeHtml = (payEnabled && !isSale && o.delivery_code && o.status !== 'completed' && o.status !== 'cancelled')
        ? `<div class="kf-delivery-code-box"><span>Delivery Handover Code:</span> <strong>${escOrdersHtml(o.delivery_code)}</strong></div>`
        : '';
    const noteHtml = o.transport_note ? `<div class="kf-order-meta"><strong>Tracking:</strong> ${escOrdersHtml(o.transport_note)}</div>` : '';
    const addrHtml = o.delivery_address ? `<div class="kf-order-meta"><strong>Drop-off / Pickup:</strong> ${escOrdersHtml(o.delivery_address)}</div>` : '';
    let disputePill = '';
    if (payEnabled && o.dispute) {
        const dMap = {
            open: { cls: 'is-open', txt: `Dispute Under Review: ${o.dispute.reason}` },
            resolved_refund: { cls: 'is-refunded', txt: 'Dispute Resolved: Buyer Refunded' },
            resolved_release: { cls: 'is-released', txt: 'Dispute Resolved: Escrow Released' }
        };
        const dInfo = dMap[o.dispute.status] || { cls: 'is-open', txt: `Dispute: ${o.dispute.status}` };
        disputePill = `<div class="kf-dispute-banner ${dInfo.cls}">${escOrdersHtml(dInfo.txt)}${o.dispute.admin_note ? ` &mdash; ${escOrdersHtml(o.dispute.admin_note)}` : ''}</div>`;
    }

    return `
        <div class="kf-order-head">
            <strong>${escOrdersHtml(o.product_name)}</strong>
            <span class="kf-order-code">${escOrdersHtml(orderCode)}</span>
        </div>
        ${payRowHtml}
        ${disputePill}
        <div class="kf-order-meta">${escOrdersHtml(partnerLabel)}: ${escOrdersHtml(partnerValue)}</div>
        <div class="kf-order-meta">Qty: <strong>${qty} ${escOrdersHtml(unit)}</strong> &bull; Logistics: <strong>${escOrdersHtml(methodLabel)}</strong>${totalStr ? ` &bull; Total: <strong>${escOrdersHtml(totalStr)}</strong>` : ''}</div>
        ${addrHtml}
        ${noteHtml}
        ${codeHtml}
        ${renderOrderTimeline(o.status)}
    `;
}

async function loadOrders() {
    const purchaseList = document.getElementById('kf-purchases-list');
    const salesList = document.getElementById('kf-sales-list');
    const errorDisplay = document.getElementById('kf-orders-error');
    const token = localStorage.getItem('kfarmer_access');
    
    if (!token) return;
    
    try {
        const response = await fetch('/api/orders', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await response.json();
        
        const payEnabled = isOrdersPaymentsEnabled();
        // 1. RENDER PURCHASES
        purchaseList.innerHTML = '';
        if (!data.purchases || data.purchases.length === 0) purchaseList.innerHTML = '<p>No purchases yet.</p>';
        (data.purchases || []).forEach(o => {
            const orderCode = o.order_code || `Order:${parseInt(o.order_id)}`;
            let actionBtn = '';
            if (payEnabled && o.payment_status === 'pending_payment' && o.payment_mode === 'sandbox' && o.payment_reference && o.status !== 'cancelled') {
                actionBtn = `<div class="kf-order-actions"><button type="button" onclick="approveOrderSandboxPayment('${escOrdersHtml(o.payment_reference)}')" class="kf-btn-primary-sm">Approve Payment (Sandbox)</button></div>`;
            } else if (o.status === 'delivered') {
                const btnLabel = (payEnabled && o.payment_status === 'escrow_held') ? 'Confirm Delivery &amp; Release Escrow' : 'Confirm Delivery &amp; Complete';
                actionBtn = `<div class="kf-order-actions"><button type="button" onclick="updateOrderStatus(${parseInt(o.order_id)}, 'completed')" class="kf-btn-success">${btnLabel}</button></div>`;
            } else if (o.status === 'completed') {
                if (o.has_reviewed) {
                    const storeHref = o.seller_id ? `/store/${parseInt(o.seller_id)}#store-reviews` : '/';
                    actionBtn = `<div class="kf-order-review-row"><span class="kf-reviewed-pill">Reviewed ★</span> <a href="${storeHref}" class="kf-view-review-link">View Public Review →</a></div>`;
                } else {
                    actionBtn = `<div class="kf-order-actions"><a href="/review?order_code=${encodeURIComponent(orderCode)}" class="kf-btn-success kf-rate-seller-link">Rate Seller (1–5 ★)</a></div>`;
                }
            }
            if (payEnabled && o.payment_status === 'escrow_held' && !o.has_open_dispute && !o.dispute && o.status !== 'cancelled' && o.status !== 'completed') {
                actionBtn += `<div class="kf-order-actions"><button type="button" onclick="openDisputeModal(${parseInt(o.order_id)})" class="kf-btn-dispute">Open Dispute</button></div>`;
            }
            purchaseList.innerHTML += `
                <div class="kf-order-card">
                    ${renderOrderSummaryHtml(o, 'Seller', o.seller_name, false)}
                    ${actionBtn}
                </div>
            `;
        });

        // 2. RENDER SALES
        salesList.innerHTML = '';
        if (!data.sales || data.sales.length === 0) salesList.innerHTML = '<p>No sales yet.</p>';
        (data.sales || []).forEach(o => {
            const buyerLabel = o.buyer_name || o.buyer_email || o.seller_name || 'Customer';
            let buttons = '';
            const st = String(o.status || '').toLowerCase();
            const isEscrow = payEnabled && o.payment_status === 'escrow_held';
            const handoverBtn = `<button type="button" onclick="openHandoverModal(${parseInt(o.order_id)})" class="kf-btn-primary-sm">Enter 6-Digit Code</button>`;
            if (st === 'agreed' || st === 'negotiating') {
                buttons = `
                    <button type="button" onclick="updateOrderStatus(${parseInt(o.order_id)}, 'packed')" class="kf-btn-success">Mark Packed</button>
                    <button type="button" onclick="openDispatchModal(${parseInt(o.order_id)})" class="kf-btn-primary-sm">Dispatch</button>
                    <button type="button" onclick="openCancelModal(${parseInt(o.order_id)})" class="kf-btn-danger">Cancel</button>
                `;
            } else if (st === 'packed') {
                buttons = `
                    <button type="button" onclick="openDispatchModal(${parseInt(o.order_id)})" class="kf-btn-success">Mark Dispatched</button>
                    <button type="button" onclick="openCancelModal(${parseInt(o.order_id)})" class="kf-btn-danger">Cancel</button>
                `;
            } else if (st === 'dispatched') {
                buttons = `
                    <button type="button" onclick="updateOrderStatus(${parseInt(o.order_id)}, 'delivered')" class="kf-btn-success">Mark Delivered</button>
                    ${isEscrow ? handoverBtn : `<button type="button" onclick="finalizeOrder(${parseInt(o.order_id)})" class="kf-btn-primary-sm">Finalize Sale</button>`}
                `;
            } else if (st === 'delivered') {
                buttons = isEscrow
                    ? handoverBtn
                    : `<button type="button" onclick="finalizeOrder(${parseInt(o.order_id)})" class="kf-btn-success">Finalize Sale</button>`;
            }
            if (isEscrow && !o.has_open_dispute && !o.dispute && st !== 'cancelled' && st !== 'completed') {
                buttons += `<button type="button" onclick="openDisputeModal(${parseInt(o.order_id)})" class="kf-btn-dispute">Open Dispute</button>`;
            }

            salesList.innerHTML += `
                <div class="kf-order-card">
                    ${renderOrderSummaryHtml(o, 'Buyer', buyerLabel, true)}
                    <div class="kf-order-actions">${buttons}</div>
                </div>
            `;
        });
    } catch (err) {
        if (errorDisplay) {
            errorDisplay.innerText = 'Failed to load orders.';
            errorDisplay.style.display = 'block';
        }
    }
}

async function updateOrderStatus(orderId, targetStatus, transportNote) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch(`/api/orders/${orderId}/status`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': 'ordst-' + orderId + '-' + targetStatus + '-' + Date.now()
            },
            body: JSON.stringify({
                status: targetStatus,
                transport_note: transportNote || ''
            })
        });
        const data = await res.json();
        if (!res.ok) {
            alert(data.error || 'Could not update order status.');
        }
        loadOrders();
    } catch (err) {
        alert('Network Error updating order status.');
    }
}

let currentDispatchOrderId = null;
function openDispatchModal(orderId) {
    currentDispatchOrderId = orderId;
    const modal = document.getElementById('kf-dispatch-modal');
    const noteEl = document.getElementById('kf-dispatch-note');
    if (noteEl) noteEl.value = '';
    if (modal) {
        modal.classList.remove('hidden');
        modal.style.display = 'block';
    }
}
function closeDispatchModal() {
    const modal = document.getElementById('kf-dispatch-modal');
    if (modal) {
        modal.style.display = 'none';
        modal.classList.add('hidden');
    }
}
async function submitDispatch() {
    if (!currentDispatchOrderId) return;
    const note = ((document.getElementById('kf-dispatch-note') || {}).value || '').trim();
    closeDispatchModal();
    await updateOrderStatus(currentDispatchOrderId, 'dispatched', note);
}

async function approveOrderSandboxPayment(reference) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token || !reference) return;
    try {
        const res = await fetch('/api/payments/sandbox/approve', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': 'sbxord-' + Date.now()
            },
            body: JSON.stringify({ reference })
        });
        const data = await res.json();
        alert(data.message || data.error);
        loadOrders();
    } catch (err) {
        alert('Network error confirming sandbox payment.');
    }
}

let currentHandoverOrderId = null;
function openHandoverModal(orderId) {
    currentHandoverOrderId = orderId;
    const modal = document.getElementById('kf-handover-modal');
    const codeEl = document.getElementById('kf-handover-code-input');
    if (codeEl) codeEl.value = '';
    if (modal) {
        modal.classList.remove('hidden');
        modal.style.display = 'block';
    }
}
function closeHandoverModal() {
    const modal = document.getElementById('kf-handover-modal');
    if (modal) {
        modal.style.display = 'none';
        modal.classList.add('hidden');
    }
}
async function submitHandover() {
    if (!currentHandoverOrderId) return;
    const code = ((document.getElementById('kf-handover-code-input') || {}).value || '').trim();
    const token = localStorage.getItem('kfarmer_access');
    if (!code) { alert('Please enter the 6-digit Delivery Code.'); return; }
    try {
        const res = await fetch(`/api/orders/${currentHandoverOrderId}/confirm-handover`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': 'hand-' + currentHandoverOrderId + '-' + Date.now()
            },
            body: JSON.stringify({ delivery_code: code })
        });
        const data = await res.json();
        alert(data.message || data.error);
        if (res.ok) {
            closeHandoverModal();
            loadOrders();
        }
    } catch (err) {
        alert('Network error confirming handover.');
    }
}

async function finalizeOrder(orderId) {
    const token = localStorage.getItem('kfarmer_access');
    try {
        const response = await fetch(`/api/orders/${orderId}/finalize`, {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': 'ordfin-' + orderId + '-' + Date.now()
            }
        });
        const data = await response.json();
        alert(data.message || data.error);
        loadOrders();
    } catch(err) { alert("Network Error"); }
}

// --- CANCELLATION MODAL LOGIC ---
let currentCancelOrderId = null;
function openCancelModal(orderId) {
    currentCancelOrderId = orderId;
    document.getElementById('kf-cancel-modal').style.display = 'block';
}
function closeCancelModal() {
    document.getElementById('kf-cancel-modal').style.display = 'none';
}
async function submitCancel() {
    const reason = document.getElementById('kf-cancel-reason').value;
    const token = localStorage.getItem('kfarmer_access');
    
    if (!reason.trim()) { alert("Please provide a reason."); return; }
    
    try {
        const response = await fetch(`/api/orders/${currentCancelOrderId}/cancel`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
            body: JSON.stringify({ reason: reason })
        });
        const data = await response.json();
        alert(data.message || data.error);
        closeCancelModal();
        loadOrders();
    } catch (err) { alert("Network error."); }
}

let currentDisputeOrderId = null;
function openDisputeModal(orderId) {
    currentDisputeOrderId = orderId;
    const detailsEl = document.getElementById('kf-dispute-details');
    if (detailsEl) detailsEl.value = '';
    const modal = document.getElementById('kf-dispute-modal');
    if (modal) {
        modal.classList.remove('hidden');
        modal.style.display = 'block';
    }
}
function closeDisputeModal() {
    currentDisputeOrderId = null;
    const modal = document.getElementById('kf-dispute-modal');
    if (modal) {
        modal.style.display = 'none';
        modal.classList.add('hidden');
    }
}
async function submitDispute() {
    if (!currentDisputeOrderId) return;
    const token = localStorage.getItem('kfarmer_access');
    const reason = (document.getElementById('kf-dispute-reason') || {}).value || 'Escrow Issue';
    const details = ((document.getElementById('kf-dispute-details') || {}).value || '').trim();
    try {
        const res = await fetch(`/api/orders/${currentDisputeOrderId}/dispute`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ reason, details })
        });
        const data = await res.json();
        alert(data.message || data.error);
        if (res.ok) {
            closeDisputeModal();
            loadOrders();
        }
    } catch (err) {
        alert('Network error submitting dispute.');
    }
}