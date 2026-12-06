/* ==========================================================================
   dashboard.js - Seller inventory and product listing management
   ========================================================================== */

let isSellerApproved = false;

document.addEventListener('DOMContentLoaded', () => {
    checkSellerApproval();
    const prodPhotoInput = document.getElementById('prod-photo');
    const prodPhotoPreview = document.getElementById('prod-photo-preview');
    if (prodPhotoInput && prodPhotoPreview) {
        prodPhotoInput.addEventListener('change', () => {
            const file = prodPhotoInput.files && prodPhotoInput.files[0];
            if (!file) {
                prodPhotoPreview.classList.add('hidden');
                prodPhotoPreview.src = '';
                return;
            }
            const url = URL.createObjectURL(file);
            prodPhotoPreview.src = url;
            prodPhotoPreview.classList.remove('hidden');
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

async function uploadSelectedProductImage(fileInputEl, token) {
    const file = fileInputEl && fileInputEl.files && fileInputEl.files[0];
    if (!file) return null;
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
    return upData.filename;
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

    const payload = {
        name: document.getElementById('prod-name').value.trim(),
        description: document.getElementById('prod-desc').value.trim(),
        category_id: parseInt(document.getElementById('prod-cat').value),
        price_ghs: parseFloat(priceVal),
        weight_kg: document.getElementById('prod-weight').value ? parseFloat(document.getElementById('prod-weight').value) : null,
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
            setPostStatus('Uploading produce photo...', '');
            payload.image_filename = await uploadSelectedProductImage(photoInput, token);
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
                    p.discount_expires_at || ''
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

            actionsEl.appendChild(editBtn);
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
function openEditModal(id, name, desc, pricePesewas, discountPesewas, expires) {
    document.getElementById('edit-id').value = id;
    document.getElementById('edit-name').value = name;
    document.getElementById('edit-desc').value = desc;
    document.getElementById('edit-price').value = (pricePesewas / 100).toFixed(2);
    document.getElementById('edit-discount-price').value = discountPesewas ? (discountPesewas / 100).toFixed(2) : '';
    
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

    const payload = {
        name: document.getElementById('edit-name').value.trim(),
        description: document.getElementById('edit-desc').value.trim(),
        price_ghs: priceVal,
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
            payload.image_filename = await uploadSelectedProductImage(editPhotoInput, token);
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
