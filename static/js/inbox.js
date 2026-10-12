document.addEventListener('DOMContentLoaded', async () => {
    const inboxList = document.getElementById('kf-inbox-list');
    const errorDisplay = document.getElementById('kf-inbox-error');
    const token = localStorage.getItem('kfarmer_access');
    
    if (!token) {
        inboxList.innerHTML = '';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = "You must be logged in as a Seller to view this page.";
        return;
    }
    
    try {
        const response = await fetch('/api/inbox', {
            method: 'GET',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        
        const messages = await response.json();
        inboxList.innerHTML = '';
        
        if (!response.ok) {
            errorDisplay.style.display = 'block';
            errorDisplay.innerText = messages.error || "Failed to load inbox.";
            return;
        }
        
        if (messages.length === 0) {
            inboxList.innerHTML = '<p>Your inbox is empty. No inquiries yet.</p>';
            return;
        }
        
        messages.forEach(msg => {
            const card = document.createElement('div');
            card.className = 'kf-inbox-card';
            
            let actionButton = '';
            if (msg.is_product_active) {
                // Pointing to the new "Accept Deal" logic
                actionButton = `<button onclick="acceptDeal(${msg.product_id}, ${msg.buyer_id})" class="kf-btn-accept">Accept Deal (Hide Product from Market)</button>`;
            } else {
                actionButton = `<span class="kf-status-locked">[PRODUCT LOCKED IN DEAL]</span>`;
            }
            
            card.innerHTML = `
                <h4>Regarding: ${msg.product_name}</h4>
                <p class="kf-inbox-meta"><strong>From:</strong> ${msg.buyer_email} <span class="kf-inbox-date">(${msg.date})</span></p>
                <div class="kf-inbox-msg"><em>"${msg.message}"</em></div>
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