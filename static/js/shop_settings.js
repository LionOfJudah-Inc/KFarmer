/* ==========================================================================
   shop_settings.js - Storefront and business settings management
   ========================================================================== */

let currentSellerId = null;

document.addEventListener('DOMContentLoaded', loadShopSettings);

// Loads current seller shop settings and pre-fills form fields.
async function loadShopSettings() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }

    try {
        const res = await fetch('/api/shop-settings', {
            headers: { 'Authorization': `Bearer ${token}` }
        });

        if (!res.ok) {
            alert('You have not upgraded to a Seller account yet. Redirecting to upgrade form...');
            window.location.href = '/upgrade';
            return;
        }

        const data = await res.json();
        currentSellerId = data.id;

        const bName = data.business_name || 'My';
        const sType = (data.seller_type || 'shop').toLowerCase();
        let headingText = `${bName} Shop Settings`;
        if (sType === 'warehouse') headingText = `${bName} Warehouse Settings`;
        else if (sType === 'farmer') headingText = `${bName} Farm Settings`;
        const headerTitleEl = document.getElementById('shop-header-title');
        if (headerTitleEl) headerTitleEl.innerText = headingText;

        document.getElementById('shop-name').value = data.business_name || '';
        document.getElementById('shop-type').value = data.seller_type || 'farmer';

        if (data.region) {
            if (data.region.includes(' - ')) {
                const parts = data.region.split(' - ');
                document.getElementById('shop-region').value = parts[0].trim();
                document.getElementById('shop-town').value = parts[1].trim();
            } else {
                document.getElementById('shop-region').value = data.region;
            }
        }

        if (data.profile_picture) {
            document.getElementById('shop-current-pic').src = '/api/media/' + data.profile_picture;
        }

        const previewBtn = document.getElementById('preview-store-btn');
        if (previewBtn) previewBtn.href = `/store/${data.id}`;

        const badgeIndicator = document.getElementById('shop-badge-indicator');
        if (data.is_verified) {
            badgeIndicator.className = 'shop-badge-status shop-badge-verified';
            badgeIndicator.innerHTML = '<span class="kf-badge-verified">VERIFIED SELLER</span>';
        } else {
            badgeIndicator.className = 'shop-badge-status shop-badge-unverified';
            badgeIndicator.innerText = 'Unverified (Certificate Pending)';
        }
    } catch (err) {
        console.error(err);
    }
}

// Saves updated business profile and location details to server.
async function saveShopProfile() {
    const token = localStorage.getItem('kfarmer_access');
    const name = document.getElementById('shop-name').value.trim();
    const sellerType = document.getElementById('shop-type').value;
    const region = document.getElementById('shop-region').value;
    const town = document.getElementById('shop-town').value.trim();
    const statusEl = document.getElementById('shop-save-status');

    if (!name) {
        alert('Please enter your Business or Farm Name.');
        return;
    }

    let fullRegion = region;
    if (region && town) fullRegion = `${region} - ${town}`;

    statusEl.innerText = 'Saving...';
    statusEl.className = 'shop-save-status status-saving';

    try {
        const res = await fetch('/api/shop-settings', {
            method: 'PUT',
            headers: {
                'Authorization': `Bearer ${token}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                business_name: name,
                seller_type: sellerType,
                region: fullRegion
            })
        });

        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Saved successfully!';
            statusEl.className = 'shop-save-status status-success';

            let sTypeText = "Shop Settings";
            if (sellerType === 'warehouse') sTypeText = "Warehouse Settings";
            else if (sellerType === 'farmer') sTypeText = "Farm Settings";
            const headerTitleEl = document.getElementById('shop-header-title');
            if (headerTitleEl) headerTitleEl.innerText = `${name} ${sTypeText}`;

            setTimeout(() => { statusEl.innerText = ''; }, 3000);
        } else {
            statusEl.innerText = data.error || 'Failed to save.';
            statusEl.className = 'shop-save-status status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network Error';
        statusEl.className = 'shop-save-status status-error';
    }
}

// Uploads a new storefront profile photo.
async function uploadShopPic() {
    const token = localStorage.getItem('kfarmer_access');
    const fileInput = document.getElementById('shop-pic-file');
    const statusEl = document.getElementById('shop-pic-status');
    if (!fileInput.files.length) {
        alert('Please select an image file first.');
        return;
    }

    const formData = new FormData();
    formData.append('file', fileInput.files[0]);

    statusEl.innerText = 'Uploading photo...';
    statusEl.className = 'shop-status-text status-saving';

    try {
        const res = await fetch('/api/upload-picture', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` },
            body: formData
        });
        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Uploaded successfully!';
            statusEl.className = 'shop-status-text status-success';
            if (data.url || data.filename) {
                document.getElementById('shop-current-pic').src = data.url || ('/api/media/' + data.filename);
            }
        } else {
            statusEl.innerText = data.error || 'Upload failed.';
            statusEl.className = 'shop-status-text status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network error.';
        statusEl.className = 'shop-status-text status-error';
    }
}

// Uploads a business certificate document for verification.
async function uploadShopCert() {
    const token = localStorage.getItem('kfarmer_access');
    const fileInput = document.getElementById('shop-cert-file');
    const statusEl = document.getElementById('shop-cert-status');
    if (!fileInput.files.length) {
        alert('Please select a certificate document first.');
        return;
    }

    const formData = new FormData();
    formData.append('file', fileInput.files[0]);

    statusEl.innerText = 'Uploading document...';
    statusEl.className = 'shop-status-text status-saving';

    try {
        const res = await fetch('/api/upload-certificate', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` },
            body: formData
        });
        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Document submitted for Admin review!';
            statusEl.className = 'shop-status-text status-success';
        } else {
            statusEl.innerText = data.error || 'Upload failed.';
            statusEl.className = 'shop-status-text status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network error.';
        statusEl.className = 'shop-status-text status-error';
    }
}
