/* ==========================================================================
   ad.js  -  Produce advertisement details and direct messaging
   ========================================================================== */

const productId = window.KF_PRODUCT_ID || null;
const token = localStorage.getItem('kfarmer_access');
let currentProduct = null;

const EMOJI_MAP = {
    'Tubers': '🥔',
    'Grains': '🌾',
    'Vegetables': '🥬',
    'Fruits': '🍌',
    'Livestock': '🐐',
    'Poultry': '🐔',
    'Fertilizers': '🌱'
};

document.addEventListener('DOMContentLoaded', loadAd);

// Fetches product details by ID and initiates page rendering.
async function loadAd() {
    if (!productId) return;
    try {
        const headers = {};
        if (token) headers['Authorization'] = `Bearer ${token}`;

        const res = await fetch(`/api/products/${productId}`, { headers });
        if (!res.ok) {
            document.getElementById('ad-loading').innerHTML = '<h3>Advertisement Not Found</h3><p>This produce listing may have been sold or removed by the seller.</p><a href="/" class="back-link">← Return to Marketplace</a>';
            return;
        }

        currentProduct = await res.json();
        renderAd(currentProduct);
    } catch(e) {
        console.error('Failed to load ad:', e);
        document.getElementById('ad-loading').innerHTML = '<h3>Failed to load advertisement.</h3>';
    }
}

function closeAdPage() {
    if (window.history.length > 1) {
        window.history.back();
    } else {
        window.location.href = '/';
    }
}

// Renders product fields, pricing, countdown timers, and seller details into the DOM.
function renderAd(p) {
    document.getElementById('ad-loading').classList.add('ad-hidden');
    document.getElementById('ad-content').classList.remove('ad-hidden');

    const heroImg = document.getElementById('ad-hero-img');
    const heroIcon = document.getElementById('ad-hero-icon');
    const emoji = EMOJI_MAP[p.category_name] || '🌾';
    if (heroImg && (p.image_url || p.image_filename)) {
        const heroSrc = p.image_url || `/api/media/${p.image_filename}`;
        heroImg.src = heroSrc;
        heroImg.alt = p.name || 'Produce photo';
        heroImg.title = 'Tap to zoom photo (up to 3x)';
        heroImg.onclick = () => {
            if (typeof openMediaLightbox === 'function') {
                openMediaLightbox(heroSrc, p.name || 'Produce Photo');
            }
        };
        heroImg.onerror = () => {
            if (typeof kfHandleProduceImgError === 'function') kfHandleProduceImgError(heroImg);
        };
        heroImg.classList.remove('ad-hidden');
        if (heroIcon) heroIcon.classList.add('ad-hidden');
    } else {
        if (heroImg) heroImg.classList.add('ad-hidden');
        if (heroIcon) {
            heroIcon.innerText = emoji;
            heroIcon.classList.remove('ad-hidden');
        }
    }

    document.getElementById('ad-title').innerText = p.name;
    document.getElementById('ad-cat-pill').innerText = p.category_name || 'Produce';
    document.getElementById('ad-spec-category').innerText = p.category_name || 'Produce';
    document.getElementById('ad-logistics-pill').innerText = (p.logistics || 'Pickup').toUpperCase();
    document.getElementById('ad-spec-logistics').innerText = (p.logistics || 'Pickup').toUpperCase();
    document.getElementById('ad-spec-region').innerText = `${p.region || 'Ghana'}${p.town ? ' • ' + p.town : ''}`;
    document.getElementById('ad-spec-weight').innerText = p.weight_kg ? `${p.weight_kg} kg (${p.weight_grams} g)` : (p.weight_grams ? `${p.weight_grams} g` : 'Standard Unit');
    document.getElementById('ad-description').innerText = p.description || 'No additional details provided.';

    if (p.created_at) {
        document.getElementById('ad-date-listed').innerText = `Listed: ${new Date(p.created_at).toLocaleDateString()}`;
    }

    if (p.is_deal_active && p.discount_price_ghs) {
        document.getElementById('ad-price').innerText = `GH₵ ${p.discount_price_ghs.toFixed(2)}`;
        const oldPriceEl = document.getElementById('ad-old-price');
        oldPriceEl.innerText = `GH₵ ${p.price_ghs.toFixed(2)}`;
        oldPriceEl.classList.remove('ad-hidden');

        document.getElementById('ad-deal-badge-wrap').classList.remove('ad-hidden');
        startDealCountdown(new Date(p.discount_expires_at).getTime());
    } else {
        document.getElementById('ad-price').innerText = `GH₵ ${(p.price_ghs || 0).toFixed(2)}`;
        document.getElementById('ad-old-price').classList.add('ad-hidden');
        document.getElementById('ad-deal-badge-wrap').classList.add('ad-hidden');
    }

    const verifiedTag = p.is_verified ? ' ⭐' : '';
    document.getElementById('ad-seller-name').innerText = (p.seller_name || 'Market Seller') + verifiedTag;
    const revSuffix = p.review_count ? ` (${p.review_count})` : '';
    const ratingText = p.rating ? `${'★'.repeat(Math.round(p.rating))}${'☆'.repeat(5 - Math.round(p.rating))} ${Number(p.rating).toFixed(1)} / 5.0${revSuffix}` : 'Verified Seller Profile';
    document.getElementById('ad-seller-sub').innerText = `${p.seller_type || 'Seller'} • ${ratingText}`;
    document.getElementById('ad-seller-store-link').href = `/store/${p.seller_id}#store-reviews`;

    updateSaveBtn(p.is_saved);

    if (p.is_owner) {
        const primaryBtn = document.getElementById('ad-primary-action');
        if (primaryBtn) {
            primaryBtn.innerText = 'Mark as Sold';
            primaryBtn.onclick = () => openMarkSoldModal(p.id, p.name || '', () => window.location.reload());
        }
    }
}

// Runs live countdown timer to the flash deal expiration moment.
function startDealCountdown(target) {
    const timerEl = document.getElementById('ad-countdown');
    if (!timerEl) return;
    const tick = () => {
        const diff = target - Date.now();
        if (diff <= 0) {
            timerEl.innerText = 'Flash Deal Ended';
            return;
        }
        const d = Math.floor(diff / (1000 * 60 * 60 * 24));
        const h = Math.floor((diff % (1000 * 60 * 60 * 24)) / (1000 * 60 * 60));
        const m = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60));
        const s = Math.floor((diff % (1000 * 60)) / 1000);
        timerEl.innerText = d > 0 ? `Ends in ${d}d ${h}h ${m}m` : `Ends in ${h}h ${m}m ${s}s`;
    };
    tick();
    setInterval(tick, 1000);
}

// Creates or fetches active chat thread with the produce seller.
async function messageSellerFromAd() {
    if (!token) {
        alert('Please log in to chat with the seller about this produce.');
        window.location.href = '/login';
        return;
    }

    try {
        const res = await fetch('/api/chat/thread', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
            body: JSON.stringify({ product_id: productId })
        });
        const data = await res.json();
        if (res.ok && data.thread_id) {
            window.location.href = `/chat?thread_id=${data.thread_id}`;
        } else {
            alert(data.error || 'Failed to initiate chat.');
        }
    } catch(e) {
        alert('Network error while connecting to seller.');
    }
}

// Toggles saving this produce advertisement in bookmarks.
async function toggleSaveFromAd() {
    if (!token) {
        alert('Log in to bookmark items.');
        window.location.href = '/login';
        return;
    }

    try {
        const res = await fetch('/api/saved_items', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
            body: JSON.stringify({ product_id: productId })
        });
        const data = await res.json();
        if (res.ok) {
            updateSaveBtn(data.is_saved);
            const countBadge = document.getElementById('kf-saved-count');
            if (countBadge) countBadge.innerText = data.count;
        }
    } catch(e) {}
}

// Updates bookmark button label and styling based on saved state.
function updateSaveBtn(isSaved) {
    const textEl = document.getElementById('ad-save-text');
    const btn = document.getElementById('ad-save-btn');
    if (textEl && btn) {
        if (isSaved) {
            textEl.innerText = 'Saved ❤️';
            btn.classList.add('ad-save-active');
        } else {
            textEl.innerText = 'Bookmark';
            btn.classList.remove('ad-save-active');
        }
    }
}

// Copies current advertisement URL to user clipboard.
function shareAd() {
    const url = window.location.href;
    if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(() => {
            alert('Ad link copied to clipboard!');
        });
    } else {
        prompt('Copy ad link:', url);
    }
}
