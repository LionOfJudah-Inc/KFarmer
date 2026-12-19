/* ==========================================================================
   dashboard.js - Seller inventory and product listing management
   ========================================================================== */

let isSellerApproved = false;
let KF_DASH_TAXONOMY = {};
let KF_CAT_ID_TO_NAME = {};

function isDashPaymentsEnabled() {
    const tabsEl = document.querySelector('.tabs');
    return !!(tabsEl && tabsEl.getAttribute('data-payments-enabled') === '1');
}

function getDashCatName(selectEl) {
    if (!selectEl || selectEl.selectedIndex < 0) return '';
    const opt = selectEl.options[selectEl.selectedIndex];
    return (opt && opt.getAttribute('data-cat-name')) || (opt && opt.text) || '';
}

function populatePostCommodities() {
    const catSel = document.getElementById('prod-cat');
    const commSel = document.getElementById('prod-commodity');
    if (!catSel || !commSel) return;
    const catName = getDashCatName(catSel);
    const specs = KF_DASH_TAXONOMY[catName] || [];
    commSel.innerHTML = specs.map((s) => `<option value="${escDashHtml(s.name)}">${escDashHtml(s.name)}</option>`).join('');
    populatePostVarietiesAndUnits();
}

function populatePostVarietiesAndUnits() {
    const catSel = document.getElementById('prod-cat');
    const commSel = document.getElementById('prod-commodity');
    const varSel = document.getElementById('prod-variety');
    const unitSel = document.getElementById('prod-unit');
    if (!catSel || !commSel || !varSel || !unitSel) return;
    const catName = getDashCatName(catSel);
    const spec = (KF_DASH_TAXONOMY[catName] || []).find((s) => s.name === commSel.value);
    if (!spec) {
        varSel.innerHTML = '';
        unitSel.innerHTML = '';
        return;
    }
    varSel.innerHTML = (spec.varieties || ['Standard']).map((v) => `<option value="${escDashHtml(v)}">${escDashHtml(v)}</option>`).join('');
    unitSel.innerHTML = (spec.units || ['Units']).map((u) => `<option value="${escDashHtml(u)}">${escDashHtml(u)}</option>`).join('');
}

function populateEditCommodities(categoryId, selectedCommodity, selectedVariety, selectedUnit) {
    const commSel = document.getElementById('edit-commodity');
    if (!commSel) return;
    const catName = KF_CAT_ID_TO_NAME[String(categoryId)] || '';
    const specs = KF_DASH_TAXONOMY[catName] || [];
    commSel.innerHTML = specs.map((s) => `<option value="${escDashHtml(s.name)}">${escDashHtml(s.name)}</option>`).join('');
    if (selectedCommodity && specs.some((s) => s.name === selectedCommodity)) {
        commSel.value = selectedCommodity;
    }
    populateEditVarietiesAndUnits(selectedVariety, selectedUnit);
}

function populateEditVarietiesAndUnits(preferredVar, preferredUnit) {
    const catId = (document.getElementById('edit-category-id') || {}).value || '';
    const commSel = document.getElementById('edit-commodity');
    const varSel = document.getElementById('edit-variety');
    const unitSel = document.getElementById('edit-unit');
    if (!commSel || !varSel || !unitSel) return;
    const catName = KF_CAT_ID_TO_NAME[String(catId)] || '';
    const spec = (KF_DASH_TAXONOMY[catName] || []).find((s) => s.name === commSel.value);
    if (!spec) {
        varSel.innerHTML = '';
        unitSel.innerHTML = '';
        return;
    }
    const vars = spec.varieties || ['Standard'];
    const units = spec.units || ['Units'];
    varSel.innerHTML = vars.map((v) => `<option value="${escDashHtml(v)}">${escDashHtml(v)}</option>`).join('');
    unitSel.innerHTML = units.map((u) => `<option value="${escDashHtml(u)}">${escDashHtml(u)}</option>`).join('');
    if (preferredVar && vars.includes(preferredVar)) varSel.value = preferredVar;
    if (preferredUnit && units.includes(preferredUnit)) unitSel.value = preferredUnit;
}

document.addEventListener('DOMContentLoaded', async () => {
    checkSellerApproval();
    const catSel = document.getElementById('prod-cat');
    if (catSel) {
        Array.from(catSel.options).forEach((o) => {
            KF_CAT_ID_TO_NAME[String(o.value)] = o.getAttribute('data-cat-name') || o.text || '';
        });
    }
    try {
        const taxRes = await fetch('/api/taxonomy');
        const taxData = await taxRes.json();
        KF_DASH_TAXONOMY = taxData.taxonomy || {};
    } catch (e) {}
    populatePostCommodities();
    const prodPhotoInput = document.getElementById('prod-photo');
    const prodPhotosPreview = document.getElementById('prod-photos-preview');
    if (prodPhotoInput && prodPhotosPreview) {
        prodPhotoInput.addEventListener('change', () => {
            const files = Array.from(prodPhotoInput.files || []).slice(0, 5);
            prodPhotosPreview.innerHTML = '';
            if (!files.length) {
                prodPhotosPreview.classList.add('hidden');
                return;
            }
            files.forEach((file) => {
                const img = document.createElement('img');
                img.src = URL.createObjectURL(file);
                img.alt = file.name || 'Produce preview';
                img.className = 'prod-photo-preview';
                prodPhotosPreview.appendChild(img);
            });
            prodPhotosPreview.classList.remove('hidden');
        });
    }
});

// Compresses large produce images client-side while preserving small files and preventing blank/black JPEG exports.
function compressProductImage(file) {
    return new Promise((resolve) => {
        if (!file || !file.type || !file.type.startsWith('image/')) {
            resolve(file);
            return;
        }
        const safeTypes = ['image/jpeg', 'image/png', 'image/webp'];
        if (file.size <= 1.2 * 1024 * 1024 && safeTypes.includes(file.type)) {
            resolve(file);
            return;
        }
        const img = new Image();
        const objUrl = URL.createObjectURL(file);
        img.onload = async () => {
            try {
                if (typeof img.decode === 'function') {
                    await img.decode();
                }
            } catch (e) {}
            URL.revokeObjectURL(objUrl);

            const maxDim = 1200;
            let w = img.naturalWidth || img.width;
            let h = img.naturalHeight || img.height;
            if (!w || !h) {
                resolve(file);
                return;
            }
            if (w > maxDim || h > maxDim) {
                if (w >= h) {
                    h = Math.round((h * maxDim) / w);
                    w = maxDim;
                } else {
                    w = Math.round((w * maxDim) / h);
                    h = maxDim;
                }
            }
            const canvas = document.createElement('canvas');
            canvas.width = w;
            canvas.height = h;
            const ctx = canvas.getContext('2d');
            if (!ctx) {
                resolve(file);
                return;
            }
            ctx.fillStyle = '#ffffff';
            ctx.fillRect(0, 0, w, h);
            ctx.drawImage(img, 0, 0, w, h);

            try {
                let hasVisiblePixel = false;
                const cols = 5;
                const rows = 5;
                for (let r = 0; r < rows && !hasVisiblePixel; r++) {
                    for (let c = 0; c < cols; c++) {
                        const px = Math.min(w - 1, Math.floor(((c + 0.5) * w) / cols));
                        const py = Math.min(h - 1, Math.floor(((r + 0.5) * h) / rows));
                        const d = ctx.getImageData(px, py, 1, 1).data;
                        if (d[0] > 5 || d[1] > 5 || d[2] > 5) {
                            hasVisiblePixel = true;
                            break;
                        }
                    }
                }
                if (!hasVisiblePixel) {
                    resolve(file);
                    return;
                }
            } catch (e) {}

            canvas.toBlob(
                (blob) => {
                    if (blob && blob.size > 0 && blob.size < file.size) {
                        const baseName = (file.name || 'produce').replace(/\.[^.]+$/, '');
                        resolve(new File([blob], `${baseName}.jpg`, { type: 'image/jpeg' }));
                    } else {
                        resolve(file);
                    }
                },
                'image/jpeg',
                0.85
            );
        };
        img.onerror = () => {
            URL.revokeObjectURL(objUrl);
            resolve(file);
        };
        img.src = objUrl;
    });
}

async function uploadSelectedProductImages(fileInputEl, token) {
    const files = Array.from((fileInputEl && fileInputEl.files) || []).slice(0, 5);
    if (!files.length) return [];
    const uploadedRefs = [];
    for (const file of files) {
        const optimizedFile = await compressProductImage(file);
        const fd = new FormData();
        fd.append('image', optimizedFile);
        const upRes = await fetch('/api/products/upload-image', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` },
            body: fd
        });
        const upData = await upRes.json();
        if (!upRes.ok) {
            throw new Error(upData.error || 'Failed to upload product photo.');
        }
        if (upData.filename) {
            uploadedRefs.push(upData.filename);
        }
    }
    return uploadedRefs;
}

// Checks if the current authenticated seller has admin approval.
async function checkSellerApproval() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch('/api/me', { headers: { 'Authorization': `Bearer ${token}` } });
        if (res.ok) {
            const me = await res.json();
            if (me.is_seller) {
                isSellerApproved = !!me.is_approved;
                if (!isSellerApproved) {
                    const banner = document.getElementById('kf-pending-approval-banner');
                    if (banner) banner.classList.remove('hidden');
                    const postBtn = document.querySelector('#post-tab button.btn-primary');
                    if (postBtn) {
                        postBtn.disabled = true;
                        postBtn.classList.add('btn-disabled');
                        postBtn.innerText = 'Posting Disabled (Pending Admin Approval)';
                    }
                }
            }
        }
    } catch(e) {}
}

// Switches active tab view between posting products and viewing inventory.
function switchTab(tabId, el) {
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    document.getElementById(tabId).classList.add('active');
    el.classList.add('active');
}

// Updates status message label with feedback text and state class.
function setPostStatus(text, kind) {
    const el = document.getElementById('post-status');
    if (!el) return;
    el.innerText = text;
    el.classList.remove('is-success', 'is-error');
    if (kind) el.classList.add(kind);
}

// Extracts user ID from stored JWT access token payload.
function getUserId() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return null;
    try {
        let payload = JSON.parse(window.atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
        return parseInt(payload.sub);
    } catch(e) { return null; }
}

// Validates form inputs and submits new agricultural product listing.
async function postProduct() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        alert('You must be logged in as a Seller to post.');
        return;
    }

    if (!isSellerApproved) {
        alert('Your seller account is pending Admin approval. You cannot list products until approved.');
        return;
    }

    const priceVal = document.getElementById('prod-price').value;
    if (!priceVal) {
        alert('Price is mandatory!');
        return;
    }

    const dpVal = document.getElementById('prod-discount-price').value;
    const durVal = document.getElementById('prod-discount-duration').value;

    const stockInput = document.getElementById('prod-stock');
    const unitSelect = document.getElementById('prod-unit');
    const commSelect = document.getElementById('prod-commodity');
    const varSelect = document.getElementById('prod-variety');
    const allowCodEl = document.getElementById('prod-allow-cod');
    const stockQty = stockInput ? Math.max(1, parseInt(stockInput.value || '1', 10) || 1) : 1;
    const unitLabel = unitSelect ? unitSelect.value : 'Units';

    const payload = {
        name: document.getElementById('prod-name').value.trim(),
        description: document.getElementById('prod-desc').value.trim(),
        category_id: parseInt(document.getElementById('prod-cat').value),
        commodity: commSelect ? commSelect.value : '',
        variety: varSelect ? varSelect.value : '',
        price_ghs: parseFloat(priceVal),
        weight_kg: document.getElementById('prod-weight').value ? parseFloat(document.getElementById('prod-weight').value) : null,
        stock_quantity: stockQty,
        unit_label: unitLabel,
        allow_cod: allowCodEl ? !!allowCodEl.checked : true,
        logistics_type: document.getElementById('prod-logistics').value
    };

    if (dpVal && durVal) {
        if (parseFloat(dpVal) >= parseFloat(priceVal)) {
            alert('Flash Deal discount price must be lower than the regular price!');
            return;
        }
        payload.discount_price_ghs = parseFloat(dpVal);
        payload.discount_duration = durVal;
    }

    try {
        const photoInput = document.getElementById('prod-photo');
        if (photoInput && photoInput.files && photoInput.files.length > 0) {
            setPostStatus('Uploading produce photos...', '');
            const refs = await uploadSelectedProductImages(photoInput, token);
            if (refs.length) {
                payload.image_refs = refs;
                payload.image_filename = refs[0];
            }
        }

        const response = await fetch('/api/products', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify(payload)
        });
        const data = await response.json();

        if (response.ok) {
            setPostStatus('Product Published Successfully!', 'is-success');
            setTimeout(() => window.location.href = '/', 1800);
        } else {
            setPostStatus(data.error || 'Failed to publish product.', 'is-error');
        }
    } catch (err) {
        setPostStatus(err.message || 'Network Error: Server unreachable.', 'is-error');
    }
}

// Retrieves and displays the authenticated seller's listed products.
async function fetchMyProducts() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const response = await fetch('/api/my-products', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await response.json();
        const products = data.products || [];
        
        const grid = document.getElementById('my-products-list');
        grid.innerHTML = '';
        if (products.length === 0) {
            grid.innerHTML = '<p>No active products listed yet. Use "Post a New Product" above to publish your first crop!</p>';
            return;
        }
        
        products.forEach(p => {
            const el = document.createElement('div');
            el.className = 'kf-product-card';

            if (p.image_url) {
                const thumbEl = document.createElement('img');
                thumbEl.src = p.image_url;
                thumbEl.alt = p.name || 'Produce photo';
                thumbEl.className = 'prod-card-thumb';
                thumbEl.onerror = () => {
                    if (typeof kfHandleProduceImgError === 'function') kfHandleProduceImgError(thumbEl);
                };
                el.appendChild(thumbEl);
            }

            const titleEl = document.createElement('h4');
            titleEl.innerText = p.name || '';
            el.appendChild(titleEl);

            const priceEl = document.createElement('p');
            priceEl.innerText = `Price: ${(p.price_pesewas / 100).toFixed(2)} GHS`;
            el.appendChild(priceEl);

            const stockCount = typeof p.stock_quantity === 'number' ? p.stock_quantity : 1;
            const unitTxt = p.unit_label || 'units';
            const photoCount = Array.isArray(p.gallery_urls) ? p.gallery_urls.length : (p.image_url ? 1 : 0);
            const viewsCount = typeof p.view_count === 'number' ? p.view_count : 0;

            if (p.is_featured) {
                const featBadge = document.createElement('span');
                featBadge.className = 'card-featured-badge';
                featBadge.innerText = '★ Featured';
                el.appendChild(featBadge);
            }

            const metaEl = document.createElement('p');
            metaEl.className = 'card-stock-meta';
            metaEl.innerText = `${p.is_active === false || stockCount === 0 ? 'SOLD OUT' : `Stock: ${stockCount} ${unitTxt}`} • ${photoCount} photo${photoCount === 1 ? '' : 's'} • ${viewsCount} views`;
            el.appendChild(metaEl);

            if (p.discount_price_pesewas) {
                const dealEl = document.createElement('p');
                dealEl.className = 'card-deal-text';
                dealEl.innerText = `Flash Deal: ${(p.discount_price_pesewas / 100).toFixed(2)} GHS`;
                el.appendChild(dealEl);
            }

            const actionsEl = document.createElement('div');
            actionsEl.className = 'card-actions';

            const editBtn = document.createElement('button');
            editBtn.type = 'button';
            editBtn.className = 'btn-primary btn-sm edit-btn-flex';
            editBtn.innerText = 'Edit / Deal';
            editBtn.addEventListener('click', () => {
                openEditModal(
                    p.id,
                    p.name || '',
                    p.description || '',
                    p.price_pesewas,
                    p.discount_price_pesewas || '',
                    p.discount_expires_at || '',
                    stockCount,
                    unitTxt,
                    p.allow_cod !== false,
                    p.category_id,
                    p.commodity || '',
                    p.variety || ''
                );
            });

            const delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.className = 'btn-danger btn-sm card-btn-danger';
            delBtn.innerText = 'Delete';
            delBtn.addEventListener('click', () => {
                deleteProduct(p.id, p.name || '');
            });

            const soldBtn = document.createElement('button');
            soldBtn.type = 'button';
            soldBtn.className = 'btn-secondary btn-sm sold-btn-flex';
            soldBtn.innerText = 'Mark as Sold';
            soldBtn.addEventListener('click', () => {
                openMarkSoldModal(p.id, p.name || '', fetchMyProducts);
            });

            const boostBtn = document.createElement('button');
            boostBtn.type = 'button';
            boostBtn.className = 'btn-secondary btn-sm boost-btn-flex';
            boostBtn.innerText = p.is_featured ? 'Extend Boost' : 'Boost Ad';
            boostBtn.addEventListener('click', () => {
                openBoostModal(p.id, p.name || '');
            });

            actionsEl.appendChild(editBtn);
            if (isDashPaymentsEnabled() && p.is_active !== false) actionsEl.appendChild(boostBtn);
            actionsEl.appendChild(soldBtn);
            actionsEl.appendChild(delBtn);
            el.appendChild(actionsEl);
            grid.appendChild(el);
        });
    } catch(e) {
        console.error(e);
        document.getElementById('my-products-list').innerHTML = '<p>Failed to load products.</p>';
    }
}

// Populates and opens edit dialog for a specific product listing.
function openEditModal(id, name, desc, pricePesewas, discountPesewas, expires, stockQty, unitLabel, allowCod, categoryId, commodity, variety) {
    document.getElementById('edit-id').value = id;
    const catIdEl = document.getElementById('edit-category-id');
    if (catIdEl) catIdEl.value = categoryId || '';
    document.getElementById('edit-name').value = name;
    document.getElementById('edit-desc').value = desc;
    document.getElementById('edit-price').value = (pricePesewas / 100).toFixed(2);
    document.getElementById('edit-discount-price').value = discountPesewas ? (discountPesewas / 100).toFixed(2) : '';
    const editStockEl = document.getElementById('edit-stock');
    const editCodEl = document.getElementById('edit-allow-cod');
    if (editStockEl) editStockEl.value = typeof stockQty === 'number' ? stockQty : 1;
    if (editCodEl) editCodEl.checked = allowCod !== false;
    populateEditCommodities(categoryId, commodity, variety, unitLabel);
    
    const durSelect = document.getElementById('edit-discount-duration');
    if (discountPesewas && expires) {
        durSelect.value = '24h';
    } else {
        durSelect.value = '';
    }
    const editPhotoInput = document.getElementById('edit-photo');
    if (editPhotoInput) editPhotoInput.value = '';
    const backdrop = document.getElementById('edit-modal-backdrop');
    if (backdrop) backdrop.classList.remove('hidden');
    document.getElementById('edit-modal').classList.remove('hidden');
}

// Closes the product edit modal dialog.
function closeEditModal() {
    const editPhotoInput = document.getElementById('edit-photo');
    if (editPhotoInput) editPhotoInput.value = '';
    const backdrop = document.getElementById('edit-modal-backdrop');
    if (backdrop) backdrop.classList.add('hidden');
    document.getElementById('edit-modal').classList.add('hidden');
}

// Submits updated product and flash deal settings to server.
async function submitEdit() {
    const token = localStorage.getItem('kfarmer_access');
    const id = document.getElementById('edit-id').value;
    const priceVal = parseFloat(document.getElementById('edit-price').value);
    if (!priceVal) {
        alert('Price is required.');
        return;
    }

    const editStockEl = document.getElementById('edit-stock');
    const editUnitEl = document.getElementById('edit-unit');
    const editCommEl = document.getElementById('edit-commodity');
    const editVarEl = document.getElementById('edit-variety');
    const editCodEl = document.getElementById('edit-allow-cod');
    const parsedStock = editStockEl ? Math.max(0, parseInt(editStockEl.value || '1', 10) || 0) : 1;

    const payload = {
        name: document.getElementById('edit-name').value.trim(),
        description: document.getElementById('edit-desc').value.trim(),
        commodity: editCommEl ? editCommEl.value : '',
        variety: editVarEl ? editVarEl.value : '',
        price_ghs: priceVal,
        stock_quantity: parsedStock,
        unit_label: editUnitEl ? editUnitEl.value : 'Units',
        allow_cod: editCodEl ? !!editCodEl.checked : true,
        restock: parsedStock > 0
    };
    
    const dp = document.getElementById('edit-discount-price').value;
    const dur = document.getElementById('edit-discount-duration').value;
    
    if (dp && dur) {
        if (parseFloat(dp) >= priceVal) {
            alert('Flash Deal discount price must be lower than regular selling price!');
            return;
        }
        payload.discount_price_ghs = parseFloat(dp);
        payload.discount_duration = dur;
    } else if (dp && !dur) {
        alert('Please select a Flash Deal duration (e.g. 24 Hours) to activate countdown!');
        return;
    } else {
        payload.discount_price_ghs = null;
        payload.discount_duration = null;
    }

    try {
        const editPhotoInput = document.getElementById('edit-photo');
        if (editPhotoInput && editPhotoInput.files && editPhotoInput.files.length > 0) {
            const refs = await uploadSelectedProductImages(editPhotoInput, token);
            if (refs.length) {
                payload.image_refs = refs;
                payload.image_filename = refs[0];
            }
        }

        const response = await fetch(`/api/products/${id}`, {
            method: 'PUT',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify(payload)
        });
        if (response.ok) {
            closeEditModal();
            fetchMyProducts();
            alert('Product & Flash Deal successfully updated!');
        } else {
            const data = await response.json();
            alert('Update failed: ' + (data.error || 'Unknown error'));
        }
    } catch(e) {
        alert(e.message || 'Update failed.');
    }
}

// Confirms and deletes a product listing from the marketplace.
async function deleteProduct(id, name) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Are you sure you want to delete '${name}' from the marketplace?\n\nThis will permanently remove the produce listing.`)) {
        return;
    }

    try {
        const res = await fetch(`/api/products/${id}`, {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message || 'Product deleted.');
            fetchMyProducts();
        } else {
            alert(data.error || 'Failed to delete product.');
        }
    } catch(e) {
        alert('Network error while deleting product.');
    }
}

// Initiates product deletion directly from inside the edit modal.
async function deleteProductFromModal() {
    const id = document.getElementById('edit-id').value;
    const name = document.getElementById('edit-name').value;
    if (!id) return;
    closeEditModal();
    await deleteProduct(id, name);
}

function escDashHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

async function fetchSellerAnalytics() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch('/api/seller/analytics', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (!res.ok) return;

        document.getElementById('an-total-views').innerText = data.total_views ?? 0;
        document.getElementById('an-total-saves').innerText = data.total_saves ?? 0;
        document.getElementById('an-total-orders').innerText = data.total_orders ?? 0;
        document.getElementById('an-conv-rate').innerText = `${data.conversion_rate ?? 0}%`;
        document.getElementById('an-gross-rev').innerText = `GH₵ ${Number(data.gross_revenue_ghs || 0).toFixed(2)}`;
        const walletEl = document.getElementById('an-wallet-bal');
        if (walletEl) walletEl.innerText = `GH₵ ${Number(data.wallet_balance_ghs || 0).toFixed(2)}`;

        const regWrap = document.getElementById('an-regions-list');
        const regions = data.top_buyer_regions || [];
        if (regions.length === 0) {
            regWrap.innerHTML = '<span class="kf-region-chip">No buyer orders yet</span>';
        } else {
            regWrap.innerHTML = regions.map(
                (r) => `<span class="kf-region-chip">${escDashHtml(r.region)} (${r.count})</span>`
            ).join('');
        }

        const tbody = document.getElementById('an-listings-body');
        const payEnabled = isDashPaymentsEnabled();
        const listings = data.listings || [];
        if (listings.length === 0) {
            tbody.innerHTML = `<tr><td colspan="${payEnabled ? 7 : 5}">No produce listings yet.</td></tr>`;
            return;
        }
        tbody.innerHTML = '';
        listings.forEach((p) => {
            const tr = document.createElement('tr');
            const badge = p.is_featured
                ? '<span class="card-featured-badge">★ Featured</span>'
                : '<span>Standard</span>';
            const btnHtml = p.is_active
                ? '<button type="button" class="btn-primary btn-sm btn-row-boost">Boost</button>'
                : '<span>Sold Out</span>';
            tr.innerHTML = `
                <td><strong>${escDashHtml(p.name)}</strong></td>
                <td>${p.stock_quantity} ${escDashHtml(p.unit_label)}</td>
                <td>${p.view_count}</td>
                <td>${p.saves}</td>
                <td>${p.orders}</td>
                ${payEnabled ? `<td>${badge}</td><td>${btnHtml}</td>` : ''}
            `;
            const boostRowBtn = tr.querySelector('.btn-row-boost');
            if (boostRowBtn) {
                boostRowBtn.addEventListener('click', () => openBoostModal(p.id, p.name || ''));
            }
            tbody.appendChild(tr);
        });
    } catch (e) {
        console.error(e);
    }
}

function openBoostModal(productId, productName) {
    document.getElementById('boost-product-id').value = productId;
    document.getElementById('boost-modal-product-name').innerText = `Promote '${productName}' to the top of KFarmer marketplace results.`;
    document.getElementById('boost-modal-status').innerText = '';
    const backdrop = document.getElementById('kf-boost-modal-backdrop');
    if (backdrop) backdrop.classList.remove('hidden');
    document.getElementById('kf-boost-modal').classList.remove('hidden');
}

function closeBoostModal() {
    const backdrop = document.getElementById('kf-boost-modal-backdrop');
    if (backdrop) backdrop.classList.add('hidden');
    document.getElementById('kf-boost-modal').classList.add('hidden');
}

async function submitProductBoost() {
    const token = localStorage.getItem('kfarmer_access');
    const productId = document.getElementById('boost-product-id').value;
    const checkedTier = document.querySelector('input[name="boost-tier"]:checked');
    const tier = checkedTier ? checkedTier.value : '24h';
    const statusEl = document.getElementById('boost-modal-status');

    try {
        const res = await fetch(`/api/products/${productId}/boost`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ tier })
        });
        const data = await res.json();
        if (res.ok) {
            closeBoostModal();
            alert(data.message || 'Boost activated!');
            fetchMyProducts();
            fetchSellerAnalytics();
        } else {
            statusEl.innerText = data.error || 'Could not boost listing.';
        }
    } catch (err) {
        statusEl.innerText = 'Network error activating boost.';
    }
}
