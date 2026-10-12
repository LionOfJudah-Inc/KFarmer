document.addEventListener('DOMContentLoaded', loadOrders);

async function loadOrders() {
    const purchaseList = document.getElementById('kf-purchases-list');
    const salesList = document.getElementById('kf-sales-list');
    const errorDisplay = document.getElementById('kf-orders-error');
    const token = localStorage.getItem('kfarmer_access');
    
    if (!token) return;
    
    try {
        const response = await fetch('/api/orders', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await response.json();
        
        // 1. RENDER PURCHASES
        purchaseList.innerHTML = '';
        if (data.purchases.length === 0) purchaseList.innerHTML = '<p>No purchases yet.</p>';
        data.purchases.forEach(o => {
            let actionBtn = '';
            if (o.status === 'completed') {
                actionBtn = `<br><a href="/review" class="kf-btn-success" style="display:inline-block; margin-top:5px; text-decoration:none;">Rate Seller</a>`;
            }
            purchaseList.innerHTML += `
                <div class="kf-order-card">
                    <strong>${o.product_name}</strong> (Order #${o.order_id})<br>
                    Seller: ${o.seller_name}<br>
                    Status: <span class="kf-status">${o.status.toUpperCase()}</span>
                    ${actionBtn}
                </div>
            `;
        });
        
        // 2. RENDER SALES
        salesList.innerHTML = '';
        if (data.sales.length === 0) salesList.innerHTML = '<p>No sales yet.</p>';
        data.sales.forEach(o => {
            let buttons = '';
            if (o.status === 'agreed') {
                buttons = `
                    <button onclick="finalizeOrder(${o.order_id})" class="kf-btn-success">Finalize Sale</button>
                    <button onclick="openCancelModal(${o.order_id})" class="kf-btn-danger">Cancel Order</button>
                `;
            }
            
            salesList.innerHTML += `
                <div class="kf-order-card">
                    <strong>${o.product_name}</strong> (Order #${o.order_id})<br>
                    Buyer: ${o.buyer_email}<br>
                    Status: <span class="kf-status">${o.status.toUpperCase()}</span><br>
                    <div class="kf-order-actions">${buttons}</div>
                </div>
            `;
        });
    } catch (err) {}
}

async function finalizeOrder(orderId) {
    const token = localStorage.getItem('kfarmer_access');
    try {
        const response = await fetch(`/api/orders/${orderId}/finalize`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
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