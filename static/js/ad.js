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
    const galleryNav = document.getElementById('ad-gallery-nav');
    const galleryCount = document.getElementById('ad-gallery-count');
    const galleryThumbs = document.getElementById('ad-gallery-thumbs');
    const emoji = EMOJI_MAP[p.category_name] || '🌾';
    const gallery = (Array.isArray(p.gallery_urls) && p.gallery_urls.length)
        ? p.gallery_urls
        : (p.image_url ? [p.image_url] : (p.image_filename ? [`/api/media/${p.image_filename}`] : []));

    if (heroImg && gallery.length) {
        let curSlide = 0;
        const showAdSlide = (idx) => {
            curSlide = (idx + gallery.length) % gallery.length;
            const activeSrc = gallery[curSlide];
            heroImg.src = activeSrc;
            heroImg.alt = `${p.name || 'Produce photo'} (${curSlide + 1}/${gallery.length})`;
            heroImg.title = 'Tap to zoom photo (up to 3x)';
            heroImg.onclick = () => {
                if (typeof openMediaLightbox === 'function') {
                    openMediaLightbox(activeSrc, p.name || 'Produce Photo');
                }
            };
            if (galleryCount) galleryCount.innerText = `${curSlide + 1} / ${gallery.length}`;
            if (galleryThumbs) {
                galleryThumbs.querySelectorAll('.kf-gallery-thumb').forEach((tb, ti) => {
                    tb.classList.toggle('active', ti === curSlide);
                });
            }
        };
        if (galleryThumbs) {
            galleryThumbs.innerHTML = '';
            gallery.forEach((u, ui) => {
                const tb = document.createElement('button');
                tb.type = 'button';
                tb.className = 'kf-gallery-thumb' + (ui === 0 ? ' active' : '');
                const ti = document.createElement('img');
                ti.src = u;
                ti.alt = `Photo ${ui + 1}`;
                tb.appendChild(ti);
                tb.onclick = () => showAdSlide(ui);
                galleryThumbs.appendChild(tb);
            });
            galleryThumbs.classList.toggle('ad-hidden', gallery.length <= 1);
        }
        if (galleryNav) galleryNav.classList.toggle('ad-hidden', gallery.length <= 1);
        const prevBtn = document.getElementById('ad-gallery-prev');
        const nextBtn = document.getElementById('ad-gallery-next');
        if (prevBtn) prevBtn.onclick = () => showAdSlide(curSlide - 1);
        if (nextBtn) nextBtn.onclick = () => showAdSlide(curSlide + 1);
        heroImg.onerror = () => {
            if (typeof kfHandleProduceImgError === 'function') kfHandleProduceImgError(heroImg);
        };
        showAdSlide(0);
        heroImg.classList.remove('ad-hidden');
        if (heroIcon) heroIcon.classList.add('ad-hidden');
    } else {
        if (heroImg) heroImg.classList.add('ad-hidden');
        if (galleryNav) galleryNav.classList.add('ad-hidden');
        if (galleryThumbs) galleryThumbs.classList.add('ad-hidden');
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
    const stockEl = document.getElementById('ad-spec-stock');
    const stockQty = typeof p.stock_quantity === 'number' ? p.stock_quantity : 1;
    if (stockEl) stockEl.innerText = stockQty > 0 ? `${stockQty} ${p.unit_label || 'units'}` : 'Sold Out';
    document.getElementById('ad-description').innerText = p.description || 'No additional details provided.';

    const orderBox = document.getElementById('ad-order-box');
    const qtyEl = document.getElementById('ad-order-qty');
    const methodEl = document.getElementById('ad-order-method');
    const regEl = document.getElementById('ad-order-region');
    const payEl = document.getElementById('ad-order-payment-method');
    const codOpt = document.getElementById('ad-order-cod-opt');
    if (orderBox) {
        if (p.is_owner || stockQty < 1) {
            orderBox.classList.add('ad-hidden');
        } else {
            orderBox.classList.remove('ad-hidden');
            if (qtyEl) { qtyEl.max = String(stockQty); qtyEl.value = '1'; }
            if (methodEl) methodEl.value = p.logistics === 'seller_delivery' ? 'seller_delivery' : 'pickup';
            if (regEl && p.region) regEl.value = p.region;
            if (codOpt && payEl && payEl.tagName === 'SELECT') {
                const codOk = p.allow_cod !== false;
                codOpt.disabled = !codOk;
                codOpt.innerText = codOk ? 'Cash on Delivery (COD)' : 'Cash on Delivery (Disabled by Seller)';
                if (!codOk && payEl.value === 'cod') {
                    payEl.value = 'kfarmer_credit';
                }
            }
            toggleAdPagePaymentPhone();
            refreshAdPageEstimate();
        }
    }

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

async function refreshAdPageEstimate() {
    if (!currentProduct) return;
    const summaryEl = document.getElementById('ad-order-fee-summary');
    const qty = Math.max(1, parseInt((document.getElementById('ad-order-qty') || {}).value || '1', 10) || 1);
    const method = (document.getElementById('ad-order-method') || {}).value || 'pickup';
    const buyerReg = (document.getElementById('ad-order-region') || {}).value || '';
    const unitGhs = (currentProduct.is_deal_active && currentProduct.discount_price_ghs)
        ? Number(currentProduct.discount_price_ghs)
        : Number(currentProduct.price_ghs || 0);
    const totalWeight = (currentProduct.weight_grams || 0) * qty;
    try {
        const qs = new URLSearchParams({
            seller_region: currentProduct.region || '',
            buyer_region: buyerReg,
            weight_grams: String(totalWeight),
            delivery_method: method,
        });
        const res = await fetch(`/api/logistics/estimate?${qs.toString()}`);
        const est = await res.json();
        const feeGhs = Number(est.fee_ghs || 0);
        const grandTotal = (unitGhs * qty) + feeGhs;
        if (summaryEl) {
            summaryEl.innerText = `Items: GH₵ ${(unitGhs * qty).toFixed(2)} + Delivery: GH₵ ${feeGhs.toFixed(2)} = Total: GH₵ ${grandTotal.toFixed(2)} (${est.summary || ''})`;
        }
    } catch (e) {}
}

let pendingAdPageOrderRef = null;

function toggleAdPagePaymentPhone() {
    const pm = document.getElementById('ad-order-payment-method');
    const wrap = document.getElementById('ad-order-phone-wrap');
    if (!pm || !wrap) return;
    wrap.classList.toggle('ad-hidden', pm.value !== 'mtn_momo' && pm.value !== 'telecel_cash');
}

async function approveAdPageSandboxOrder() {
    if (!pendingAdPageOrderRef) return;
    const statusEl = document.getElementById('ad-order-status');
    const btn = document.getElementById('ad-sandbox-approve-btn');
    if (btn) btn.disabled = true;
    try {
        const res = await fetch('/api/payments/sandbox/approve', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': 'sbxp-ord-' + Date.now()
            },
            body: JSON.stringify({ reference: pendingAdPageOrderRef })
        });
        const data = await res.json();
        if (res.ok) {
            pendingAdPageOrderRef = null;
            if (btn) btn.classList.add('ad-hidden');
            if (statusEl) {
                statusEl.innerText = `Payment confirmed & held in Escrow! Delivery Code: ${data.delivery_code || ''} (${data.order_code || ''})`;
                statusEl.className = 'kf-ad-order-status is-success';
            }
        } else if (statusEl) {
            statusEl.innerText = data.error || 'Could not confirm sandbox payment.';
            statusEl.className = 'kf-ad-order-status is-error';
        }
    } catch (e) {
        if (statusEl) {
            statusEl.innerText = 'Network error confirming payment.';
            statusEl.className = 'kf-ad-order-status is-error';
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function submitAdPageOrder() {
    if (!currentProduct) return;
    if (!token) {
        alert('Please log in to place an order.');
        window.location.href = '/login';
        return;
    }
    const statusEl = document.getElementById('ad-order-status');
    const btn = document.getElementById('ad-order-submit-btn');
    const approveBtn = document.getElementById('ad-sandbox-approve-btn');
    const qty = Math.max(1, parseInt((document.getElementById('ad-order-qty') || {}).value || '1', 10) || 1);
    const method = (document.getElementById('ad-order-method') || {}).value || 'pickup';
    const buyerReg = (document.getElementById('ad-order-region') || {}).value || '';
    const addr = ((document.getElementById('ad-order-address') || {}).value || '').trim();
    const payMethod = (document.getElementById('ad-order-payment-method') || {}).value || 'cod';
    const payPhone = ((document.getElementById('ad-order-phone') || {}).value || '').trim();
    if (btn) btn.disabled = true;
    if (approveBtn) approveBtn.classList.add('ad-hidden');
    pendingAdPageOrderRef = null;
    if (statusEl) { statusEl.innerText = 'Placing order...'; statusEl.className = 'kf-ad-order-status'; }
    try {
        const res = await fetch('/api/orders', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': 'ordp-' + Date.now() + '-' + Math.random().toString(36).slice(2)
            },
            body: JSON.stringify({
                product_id: currentProduct.id,
                quantity: qty,
                delivery_method: method,
                buyer_region: buyerReg,
                delivery_address: addr,
                payment_method: payMethod,
                payment_phone: payPhone
            })
        });
        const data = await res.json();
        if (res.ok) {
            if (data.payment_status === 'pending_payment' && data.authorization_url) {
                window.open(data.authorization_url, '_blank', 'noopener');
            } else if (data.payment_status === 'pending_payment' && data.payment_mode === 'sandbox' && data.payment_reference) {
                pendingAdPageOrderRef = data.payment_reference;
                if (approveBtn) approveBtn.classList.remove('ad-hidden');
            }
            if (statusEl) {
                const codeSuffix = data.delivery_code ? ` Delivery Code: ${data.delivery_code}.` : '';
                statusEl.innerText = `${data.order_code} placed! Total GH₵ ${Number(data.total_ghs || 0).toFixed(2)}.${codeSuffix}`;
                statusEl.className = 'kf-ad-order-status is-success';
            }
            const stockEl = document.getElementById('ad-spec-stock');
            if (stockEl && typeof data.remaining_stock === 'number') {
                stockEl.innerText = data.remaining_stock > 0 ? `${data.remaining_stock} ${currentProduct.unit_label || 'units'}` : 'Sold Out';
            }
        } else if (statusEl) {
            statusEl.innerText = data.error || 'Could not place order.';
            statusEl.className = 'kf-ad-order-status is-error';
        }
    } catch (e) {
        if (statusEl) {
            statusEl.innerText = 'Network error placing order.';
            statusEl.className = 'kf-ad-order-status is-error';
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}
