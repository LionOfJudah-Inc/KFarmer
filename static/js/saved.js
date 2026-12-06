// ==========================================================================
// saved.js - KFarmer Saved Produce & Bookmarks Logic
// Handles fetching saved items, alerting on expired flash deals,
// removing bookmarks, and contacting farmers.
// ==========================================================================

// Initialize saved products when page is loaded
document.addEventListener('DOMContentLoaded', fetchSaved);

// Fetch saved items from server and check for expired deals
async function fetchSaved() {
    const token = localStorage.getItem('kfarmer_access');
    const grid = document.getElementById('grid-saved-products');
    
    if (!token) {
        grid.innerHTML = `
            <div class="saved-empty">
                <div class="saved-empty-icon">
                    <svg class="kf-svg-icon-lg" viewBox="0 0 24 24"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                </div>
                <h3>Sign In Required</h3>
                <p>Please log in to your KFarmer account to view your saved bookmarks.</p>
                <a href="/login" class="saved-empty-btn">Sign In to View Saved Items</a>
            </div>
        `;
        return;
    }

    try {
        const response = await fetch('/api/saved_items', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await response.json();
        
        grid.innerHTML = '';

        if (!Array.isArray(data) || data.length === 0) {
            grid.innerHTML = `
                <div class="saved-empty">
                    <div class="saved-empty-icon">
                        <svg class="kf-svg-icon-lg" viewBox="0 0 24 24"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/></svg>
                    </div>
                    <h3>No Saved Produce Yet</h3>
                    <p>Browse the marketplace catalog and tap the heart icon on any produce to bookmark it here.</p>
                    <a href="/" class="saved-empty-btn">Browse Market Catalog</a>
                </div>
            `;
            const badge = document.getElementById('kf-saved-count');
            if (badge) badge.innerText = '0';
            return;
        }

        // Update heart badge count in header
        const badge = document.getElementById('kf-saved-count');
        if (badge) badge.innerText = data.length;

        // Check for any expired flash deals
        const expiredDeals = [];

        data.forEach(product => {
            const card = document.createElement('div');
            card.className = 'kf-product-card';
            
            const originalPriceGhs = (product.price_pesewas / 100).toFixed(2);
            const discountGhs = product.discount_price_pesewas ? (product.discount_price_pesewas / 100).toFixed(2) : null;
            const weightText = product.weight_grams ? ` • ${(product.weight_grams / 1000).toFixed(1)} kg` : '';
            
            let priceHtml = '';

            if (product.deal_expired) {
                // Flash deal has expired: record for popup and display only original price
                expiredDeals.push({
                    name: product.name,
                    price: originalPriceGhs
                });
                priceHtml = `
                    <p class="price">
                        <span class="badge-expired-notice">Flash Deal Expired</span><br>
                        <strong>GH₵ ${originalPriceGhs}</strong>
                    </p>
                `;
            } else if (discountGhs) {
                // Active flash deal
                priceHtml = `
                    <p class="price">
                        <span class="price-original">GH₵ ${originalPriceGhs}</span>
                        <strong class="price-discount">GH₵ ${discountGhs}</strong>
                    </p>
                `;
            } else {
                // Standard non-discounted product
                priceHtml = `<p class="price"><strong>GH₵ ${originalPriceGhs}</strong></p>`;
            }

            const safeName = typeof kfEscHtml === 'function' ? kfEscHtml(product.name) : product.name;
            const safeSeller = typeof kfEscHtml === 'function' ? kfEscHtml(product.seller) : product.seller;
            const safeCat = typeof kfEscHtml === 'function' ? kfEscHtml(product.category) : product.category;
            const safeReg = typeof kfEscHtml === 'function' ? kfEscHtml(product.region || 'Ghana') : (product.region || 'Ghana');
            const imgHtml = product.image_url
                ? `<a href="/ad/${product.id}" onclick="event.preventDefault(); openAdModal(${product.id});" class="saved-card-photo-link"><img src="${product.image_url}" alt="${safeName}" class="saved-card-photo" loading="lazy" onerror="if(window.kfHandleProduceImgError) kfHandleProduceImgError(this)"></a>`
                : '';

            card.innerHTML = `
                ${imgHtml}
                <h3><a href="/ad/${product.id}" onclick="event.preventDefault(); openAdModal(${product.id});" class="saved-card-title-link">${safeName}</a></h3>
                <p><strong>Seller:</strong> ${safeSeller} ${product.is_verified ? '<span class="kf-badge-verified">VERIFIED</span>' : ''}</p>
                <p><strong>Category:</strong> ${safeCat}${weightText}</p>
                <p><strong>Location:</strong> ${safeReg}</p>
                ${priceHtml}
                <div class="saved-card-actions">
                    <button onclick="startChatFromSaved(${product.id})" class="btn-primary btn-flex">Message</button>
                    <button onclick="removeSaved(${product.id})" class="btn-secondary btn-flex">Remove</button>
                </div>
            `;
            grid.appendChild(card);
        });

        // Trigger expired flash deals popup if any saved items expired
        if (expiredDeals.length > 0) {
            showExpiredDealsAlert(expiredDeals);
        }

    } catch (e) {
        console.error("Failed to load saved items:", e);
        grid.innerHTML = '<div class="saved-error-cell">Failed to load saved items. Please refresh.</div>';
    }
}

// Display popup notification informing user about expired deals
function showExpiredDealsAlert(deals) {
    const modal = document.getElementById('kf-deal-expired-modal');
    const listEl = document.getElementById('kf-deal-expired-list');
    if (!modal) return;

    if (listEl) {
        listEl.innerHTML = '';
        deals.forEach(deal => {
            const li = document.createElement('li');
            li.innerHTML = `<strong>${deal.name}</strong> — reverted to original price: <strong>GH₵ ${deal.price}</strong>`;
            listEl.appendChild(li);
        });
    }

    modal.classList.remove('hidden');
}

// Close the deal expired popup modal
function closeDealExpiredModal() {
    const modal = document.getElementById('kf-deal-expired-modal');
    if (modal) modal.classList.add('hidden');
}

// Remove produce from saved bookmarks
async function removeSaved(productId) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;

    try {
        const res = await fetch('/api/saved_items', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ product_id: productId })
        });
        if (res.ok) {
            fetchSaved();
        }
    } catch(e) {}
}

// Start direct chat thread with seller from saved card
async function startChatFromSaved(productId) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }
    try {
        const res = await fetch('/api/chat/thread', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ product_id: productId })
        });
        if (res.ok) {
            const data = await res.json();
            window.location.href = `/chat?thread_id=${data.thread_id}`;
        }
    } catch(e) {
        alert('Failed to connect with seller.');
    }
}
