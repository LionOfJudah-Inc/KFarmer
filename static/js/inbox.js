function escInboxHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

document.addEventListener('DOMContentLoaded', async () => {
    const adminSection = document.getElementById('kf-admin-inbox-section');
    const inboxList = document.getElementById('kf-inbox-list');
    const errorDisplay = document.getElementById('kf-inbox-error');
    const token = localStorage.getItem('kfarmer_access');
    
    if (!token) {
        inboxList.innerHTML = '';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = "You must be logged in to view your inbox.";
        return;
    }

    try {
        const noticesRes = await fetch('/api/my-notices', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        if (noticesRes.ok && adminSection) {
            const notices = await noticesRes.json();
            if (Array.isArray(notices) && notices.length > 0) {
                let html = '<h3 class="kf-inbox-subhead">Official Messages from Administration</h3>';
                notices.forEach(n => {
                    const dt = n.created_at ? new Date(n.created_at).toLocaleString() : 'Recent';
                    html += `
                        <div class="kf-inbox-card kf-admin-notice-card">
                            <h4>${escInboxHtml(n.subject || 'Administration Notice')}</h4>
                            <p class="kf-inbox-meta"><strong>From:</strong> KFarmer Administration <span class="kf-inbox-date">(${escInboxHtml(dt)})</span></p>
                            <div class="kf-inbox-msg">${escInboxHtml(n.message || '')}</div>
                        </div>
                    `;
                });
                adminSection.innerHTML = html;
            }
        }
    } catch (e) {}
    
    try {
        const response = await fetch('/api/inbox', {
            method: 'GET',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        
        const messages = await response.json();
        inboxList.innerHTML = '';
        
        if (!response.ok) {
            if (response.status === 403) {
                inboxList.innerHTML = '<p>Open a Seller storefront to receive buyer product inquiries here. Check Direct Chat for live conversations.</p>';
                return;
            }
            errorDisplay.style.display = 'block';
            errorDisplay.innerText = messages.error || "Failed to load inbox.";
            return;
        }
        
        if (messages.length === 0) {
            inboxList.innerHTML = '<p>Your buyer inquiries inbox is empty.</p>';
            return;
        }
        
        inboxList.innerHTML = '<h3 class="kf-inbox-subhead">Buyer Product Inquiries</h3>';
        messages.forEach(msg => {
            const card = document.createElement('div');
            card.className = 'kf-inbox-card';
            
            let actionButton = '';
            if (msg.is_product_active) {
                actionButton = `<button onclick="acceptDeal(${msg.product_id}, ${msg.buyer_id})" class="kf-btn-accept">Accept Deal (Hide Product from Market)</button>`;
            } else {
                actionButton = `<span class="kf-status-locked">[PRODUCT LOCKED IN DEAL]</span>`;
            }
            
            card.innerHTML = `
                <h4>Regarding: ${escInboxHtml(msg.product_name)}</h4>
                <p class="kf-inbox-meta"><strong>From:</strong> ${escInboxHtml(msg.buyer_email)} <span class="kf-inbox-date">(${escInboxHtml(msg.date)})</span></p>
                <div class="kf-inbox-msg"><em>"${escInboxHtml(msg.message)}"</em></div>
                ${actionButton}
            `;
            inboxList.appendChild(card);
        });
        
    } catch (err) {
        inboxList.innerHTML = '';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = 'Network error while fetching inbox.';
    }
});

// The First Handshake
async function acceptDeal(productId, buyerId) {
    const token = localStorage.getItem('kfarmer_access');
    
    try {
        const response = await fetch('/api/orders/accept-deal', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ product_id: productId, buyer_id: buyerId })
        });
        
        const data = await response.json();
        
        if (response.ok) {
            alert("Deal Agreed! Product taken off the market. Please check your Order History to finalize or cancel.");
            window.location.href = '/orders'; // Redirect them to their new dashboard
        } else {
            alert("Error: " + data.error);
        }
    } catch (err) {
        alert("Network error processing the deal.");
    }
}