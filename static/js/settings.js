/* ==========================================================================
   settings.js - User profile, storefront, themes, and support management
   ========================================================================== */

let currentUserData = null;

// Switches active view tab in settings page and updates URL search parameter.
function openSettingsTab(tabId) {
    document.querySelectorAll('.settings-section').forEach(s => s.classList.remove('active'));
    document.querySelectorAll('.settings-tab-btn').forEach(b => b.classList.remove('active'));

    const targetSection = document.getElementById('tab-' + tabId);
    const targetBtn = document.getElementById('tab-nav-' + tabId);

    if (targetSection) targetSection.classList.add('active');
    if (targetBtn) targetBtn.classList.add('active');

    if (tabId === 'danger') {
        loadBlockedUsers();
    }

    const url = new URL(window.location);
    url.searchParams.set('tab', tabId);
    window.history.replaceState(window.history.state || {}, '', url);
}

function toggleFullTerms() {
    const panel = document.getElementById('kf-terms-full-panel');
    const btn = document.getElementById('kf-terms-more-btn');
    const labelEl = document.getElementById('kf-terms-more-label');
    const arrowEl = document.getElementById('kf-terms-more-arrow');
    if (!panel || !btn) return;
    const isHidden = panel.classList.toggle('hidden');
    const expanded = !isHidden;
    btn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    if (labelEl) labelEl.innerText = expanded ? 'Show Less' : 'More';
    if (arrowEl) arrowEl.classList.toggle('open', expanded);
}

// Selects Daylight or Forest Night theme and saves preference.
function selectTheme(mode) {
    const isDark = (mode === 'dark' || mode === 'forest-night');
    if (typeof applyGlobalTheme === 'function') {
        applyGlobalTheme(isDark);
    } else {
        if (isDark) {
            document.documentElement.classList.add('dark-mode');
            document.body.classList.add('dark-mode');
            localStorage.setItem('kfarmer_theme', 'dark');
        } else {
            document.documentElement.classList.remove('dark-mode');
            document.body.classList.remove('dark-mode');
            localStorage.setItem('kfarmer_theme', 'light');
        }
    }
    updateThemeCardsUI(isDark);
}

// Updates theme cards UI active state and pills.
function updateThemeCardsUI(isDark) {
    const cardLight = document.getElementById('theme-card-light');
    const cardDark = document.getElementById('theme-card-dark');
    const pillLight = document.getElementById('pill-theme-light');
    const pillDark = document.getElementById('pill-theme-dark');
    const toggle = document.getElementById('darkModeToggle');

    if (cardLight && cardDark) {
        if (isDark) {
            cardLight.classList.remove('active');
            cardDark.classList.add('active');
            if (pillLight) pillLight.classList.remove('active');
            if (pillDark) pillDark.classList.add('active');
        } else {
            cardLight.classList.add('active');
            cardDark.classList.remove('active');
            if (pillLight) pillLight.classList.add('active');
            if (pillDark) pillDark.classList.remove('active');
        }
    }
    if (toggle) {
        toggle.checked = isDark;
    }
}

// Toggles dark mode theme preference and persists setting in local storage.
function toggleDarkMode() {
    const isDark = document.getElementById('darkModeToggle').checked;
    selectTheme(isDark ? 'forest-night' : 'light');
}

// Fills hero banner, profile fields, storefront controls, and badges from user profile data.
function populateSettingsUI(user) {
    const heroName = document.getElementById('kf-settings-hero-name');
    const heroEmail = document.getElementById('kf-settings-hero-email');
    const heroAvatar = document.getElementById('kf-settings-hero-avatar');
    const roleBadge = document.getElementById('kf-settings-role-badge');
    const updateNameInput = document.getElementById('kf-update-name');
    const displayEmailInput = document.getElementById('kf-display-email');
    const profilePreview = document.getElementById('kf-profile-pic-preview');

    if (heroName) heroName.innerText = user.full_name || user.email.split('@')[0];
    if (heroEmail) heroEmail.innerText = user.email;
    if (updateNameInput) updateNameInput.value = user.full_name || '';
    if (displayEmailInput) displayEmailInput.value = user.email || '';

    if (user.profile_picture_url || user.profile_picture) {
        const imgSrc = user.profile_picture_url || `/api/media/${user.profile_picture}`;
        const ownerName = user.full_name || user.email || 'My Profile';
        const viewPicBtn = document.getElementById('kf-view-pic-btn');
        if (heroAvatar) {
            heroAvatar.innerHTML = `<img src="${imgSrc}" alt="Avatar">`;
            heroAvatar.classList.add('clickable');
            heroAvatar.title = 'Click to view full photo';
            heroAvatar.onclick = () => {
                if (typeof openAvatarModal === 'function') openAvatarModal(imgSrc, ownerName);
            };
        }
        if (profilePreview) {
            profilePreview.src = imgSrc;
            profilePreview.classList.add('clickable');
            profilePreview.title = 'Click to view full photo';
            profilePreview.onclick = () => {
                if (typeof openAvatarModal === 'function') openAvatarModal(imgSrc, ownerName);
            };
        }
        if (viewPicBtn) {
            viewPicBtn.classList.remove('hidden');
            viewPicBtn.onclick = () => {
                if (typeof openAvatarModal === 'function') openAvatarModal(imgSrc, ownerName);
            };
        }
    }

    const storeTabBtn = document.getElementById('tab-nav-store-text');
    const storeHeading = document.getElementById('kf-store-title-heading');
    const sellerContainer = document.getElementById('kf-seller-store-container');
    const buyerUpgradeContainer = document.getElementById('kf-buyer-upgrade-container');

    if (user.is_seller && user.seller_id) {
        const bName = user.business_name || 'My';
        const sType = (user.seller_type || 'shop').toLowerCase();

        let fullTitle = `${bName} Shop Settings`;
        let badgeClass = "badge-seller";
        let badgeText = "Retail Shop Owner";

        if (sType === 'warehouse') {
            fullTitle = `${bName} Warehouse Settings`;
            badgeText = "Warehouse Owner";
        } else if (sType === 'farmer') {
            fullTitle = `${bName} Farm Settings`;
            badgeText = "Farmer Producer";
        }

        if (storeTabBtn) storeTabBtn.innerText = fullTitle;
        if (storeHeading) storeHeading.innerText = fullTitle;
        if (roleBadge) {
            roleBadge.className = `settings-role-badge ${badgeClass}`;
            roleBadge.innerText = badgeText;
        }

        if (sellerContainer) sellerContainer.classList.remove('hidden');
        if (buyerUpgradeContainer) buyerUpgradeContainer.classList.add('hidden');

        const shopNameInput = document.getElementById('kf-shop-name');
        const shopTypeSelect = document.getElementById('kf-shop-type');
        const shopRegionSelect = document.getElementById('kf-shop-region');
        const shopTownInput = document.getElementById('kf-shop-town');
        const viewStoreLink = document.getElementById('kf-settings-view-store-link');
        const badgeIndicator = document.getElementById('kf-shop-badge-indicator');

        if (shopNameInput) shopNameInput.value = user.business_name || '';
        if (shopTypeSelect) shopTypeSelect.value = sType;

        if (user.region) {
            if (user.region.includes(' - ')) {
                const parts = user.region.split(' - ');
                if (shopRegionSelect) shopRegionSelect.value = parts[0].trim();
                if (shopTownInput) shopTownInput.value = parts[1].trim();
            } else {
                if (shopRegionSelect) shopRegionSelect.value = user.region;
            }
        }

        if (viewStoreLink) viewStoreLink.href = `/store/${user.seller_id}`;

        const pendingBanner = document.getElementById('kf-store-pending-banner');
        if (pendingBanner) {
            if (user.is_approved) {
                pendingBanner.classList.add('hidden');
            } else {
                pendingBanner.classList.remove('hidden');
            }
        }

        if (badgeIndicator) {
            if (!user.is_approved) {
                badgeIndicator.className = 'st-badge-unverified';
                badgeIndicator.innerText = 'Pending Admin Approval (Application Under Review)';
            } else if (user.is_verified) {
                badgeIndicator.className = 'st-badge-verified';
                badgeIndicator.innerHTML = '<span class="kf-badge-verified">VERIFIED SELLER</span> (Legitimacy Approved)';
            } else {
                badgeIndicator.className = 'st-badge-unverified';
                badgeIndicator.innerText = 'Approved Seller (Certificate Pending Verification)';
            }
        }

    } else {
        if (storeTabBtn) storeTabBtn.innerText = "Seller Upgrades";
        if (roleBadge) {
            roleBadge.className = "settings-role-badge badge-buyer";
            roleBadge.innerText = "Member Buyer";
        }
        if (sellerContainer) sellerContainer.classList.add('hidden');
        if (buyerUpgradeContainer) buyerUpgradeContainer.classList.remove('hidden');
    }
}

// Updates the authenticated user legal full name on the server.
async function updateProfile() {
    const token = localStorage.getItem('kfarmer_access');
    const name = document.getElementById('kf-update-name').value.trim();
    const statusEl = document.getElementById('kf-profile-status');

    if (!name) {
        alert('Please enter your full name.');
        return;
    }

    statusEl.innerText = 'Saving profile...';
    statusEl.className = 'st-status-msg';

    try {
        const res = await fetch('/api/profile', {
            method: 'PUT',
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ full_name: name })
        });
        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Profile details saved successfully!';
            statusEl.className = 'st-status-msg st-status-success';
            document.getElementById('kf-settings-hero-name').innerText = name;
            const headerName = document.getElementById('kf-header-name');
            if (headerName) headerName.innerText = name;
            setTimeout(() => { statusEl.innerText = ''; }, 3500);
        } else {
            statusEl.innerText = data.error || 'Failed to save.';
            statusEl.className = 'st-status-msg st-status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network error.';
        statusEl.className = 'st-status-msg st-status-error';
    }
}

// Saves seller agribusiness details, classification, and operating region.
async function saveShopSettings() {
    const token = localStorage.getItem('kfarmer_access');
    const name = document.getElementById('kf-shop-name').value.trim();
    const sellerType = document.getElementById('kf-shop-type').value;
    const region = document.getElementById('kf-shop-region').value;
    const town = document.getElementById('kf-shop-town').value.trim();
    const statusEl = document.getElementById('kf-shop-status');

    if (!name) {
        alert('Please enter your Business or Farm name.');
        return;
    }

    let fullRegion = region;
    if (region && town) fullRegion = `${region} - ${town}`;

    statusEl.innerText = 'Saving storefront details...';
    statusEl.className = 'st-status-msg';

    try {
        const res = await fetch('/api/shop-settings', {
            method: 'PUT',
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({
                business_name: name,
                seller_type: sellerType,
                region: fullRegion
            })
        });
        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Storefront settings updated successfully!';
            statusEl.className = 'st-status-msg st-status-success';

            let typeText = "Shop Settings";
            if (sellerType === 'warehouse') typeText = "Warehouse Settings";
            else if (sellerType === 'farmer') typeText = "Farm Settings";

            const newTitle = `${name} ${typeText}`;
            document.getElementById('tab-nav-store-text').innerText = newTitle;
            document.getElementById('kf-store-title-heading').innerText = newTitle;

            setTimeout(() => { statusEl.innerText = ''; }, 3500);
        } else {
            statusEl.innerText = data.error || 'Failed to save.';
            statusEl.className = 'st-status-msg st-status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network error.';
        statusEl.className = 'st-status-msg st-status-error';
    }
}

// Uploads new personal avatar image file.
async function uploadProfilePic() {
    const token = localStorage.getItem('kfarmer_access');
    const fileInput = document.getElementById('kf-pic-upload');
    const statusEl = document.getElementById('kf-pic-status');

    if (!fileInput.files.length) {
        alert('Please select a photo file first.');
        return;
    }

    const formData = new FormData();
    formData.append('file', fileInput.files[0]);

    statusEl.innerText = 'Uploading photo...';
    statusEl.className = 'st-status-msg';

    try {
        const res = await fetch('/api/upload-picture', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` },
            body: formData
        });
        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Photo updated successfully!';
            statusEl.className = 'st-status-msg st-status-success';
            if (data.url || data.filename) {
                const newUrl = data.url || `/api/media/${data.filename}`;
                const ownerName = (currentUserData && (currentUserData.full_name || currentUserData.email)) || 'My Profile';
                const prevEl = document.getElementById('kf-profile-pic-preview');
                const heroAvEl = document.getElementById('kf-settings-hero-avatar');
                const viewPicBtn = document.getElementById('kf-view-pic-btn');
                if (prevEl) {
                    prevEl.src = newUrl;
                    prevEl.classList.add('clickable');
                    prevEl.title = 'Click to view full photo';
                    prevEl.onclick = () => {
                        if (typeof openAvatarModal === 'function') openAvatarModal(newUrl, ownerName);
                    };
                }
                if (heroAvEl) {
                    heroAvEl.innerHTML = `<img src="${newUrl}" alt="Avatar">`;
                    heroAvEl.classList.add('clickable');
                    heroAvEl.title = 'Click to view full photo';
                    heroAvEl.onclick = () => {
                        if (typeof openAvatarModal === 'function') openAvatarModal(newUrl, ownerName);
                    };
                }
                if (viewPicBtn) {
                    viewPicBtn.classList.remove('hidden');
                    viewPicBtn.onclick = () => {
                        if (typeof openAvatarModal === 'function') openAvatarModal(newUrl, ownerName);
                    };
                }
                const headAv = document.getElementById('kf-header-avatar');
                if (headAv) {
                    headAv.innerHTML = `<img src="${newUrl}" class="avatar-img" alt="Profile photo">`;
                    headAv.classList.add('clickable');
                    headAv.title = 'Tap to view full photo';
                    headAv.onclick = (ev) => {
                        ev.stopPropagation();
                        if (typeof openAvatarModal === 'function') openAvatarModal(newUrl, ownerName);
                    };
                }
                try { sessionStorage.removeItem('kf_me_cache'); } catch (e) {}
            }
        } else {
            statusEl.innerText = data.error || 'Upload failed.';
            statusEl.className = 'st-status-msg st-status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network error.';
        statusEl.className = 'st-status-msg st-status-error';
    }
}

// Uploads business registration or farmer certificate for verification review.
async function uploadShopCert() {
    const token = localStorage.getItem('kfarmer_access');
    const fileInput = document.getElementById('kf-cert-upload');
    const statusEl = document.getElementById('kf-cert-status');

    if (!fileInput.files.length) {
        alert('Please select a certificate file first.');
        return;
    }

    const formData = new FormData();
    formData.append('file', fileInput.files[0]);

    statusEl.innerText = 'Submitting document for verification...';
    statusEl.className = 'st-status-msg';

    try {
        const res = await fetch('/api/upload-certificate', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` },
            body: formData
        });
        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Certificate submitted to Administration for review!';
            statusEl.className = 'st-status-msg st-status-success';
        } else {
            statusEl.innerText = data.error || 'Upload failed.';
            statusEl.className = 'st-status-msg st-status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network error.';
        statusEl.className = 'st-status-msg st-status-error';
    }
}

// Submits user inquiry or dispute ticket to admin command center.
async function submitSupportTicket() {
    const token = localStorage.getItem('kfarmer_access');
    const subject = document.getElementById('support-subject').value.trim();
    const message = document.getElementById('support-message').value.trim();
    const statusEl = document.getElementById('kf-support-status');

    if (!subject || !message) {
        alert('Please fill out both the subject and message.');
        return;
    }

    statusEl.innerText = 'Sending ticket...';
    statusEl.className = 'st-status-msg';

    try {
        const res = await fetch('/api/support', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ subject: subject, message: message })
        });
        const data = await res.json();
        if (res.ok) {
            statusEl.innerText = 'Ticket submitted to Admin Command Center!';
            statusEl.className = 'st-status-msg st-status-success';
            document.getElementById('support-subject').value = '';
            document.getElementById('support-message').value = '';
            setTimeout(() => { statusEl.innerText = ''; }, 4000);
        } else {
            statusEl.innerText = data.error || 'Failed to submit ticket.';
            statusEl.className = 'st-status-msg st-status-error';
        }
    } catch (e) {
        statusEl.innerText = 'Network error.';
        statusEl.className = 'st-status-msg st-status-error';
    }
}

// Temporarily disables user account and hides public marketplace listings.
async function deactivateAccount() {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm("Are you sure you want to deactivate your account?\n\n• Your product listings will be temporarily hidden from the public marketplace.\n• You will be logged out immediately.\n• You can contact support anytime to reactivate your account.")) {
        return;
    }

    try {
        const res = await fetch('/api/account/deactivate', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert("Account Deactivated: " + data.message);
            localStorage.removeItem('kfarmer_access');
            localStorage.removeItem('kfarmer_refresh');
            window.location.href = '/login';
        } else {
            alert(data.error || 'Failed to deactivate account.');
        }
    } catch (e) {
        alert("Network Error");
    }
}

// Permanently deletes user account and cascades dependent records after confirmation.
async function deleteAccount() {
    const token = localStorage.getItem('kfarmer_access');
    const confirmWord = prompt("DANGER ZONE: This will permanently delete your KFarmer account, including all your produce listings, orders, messages and bookmarks.\n\nType 'DELETE' to confirm:");

    if (confirmWord !== 'DELETE') {
        if (confirmWord !== null) alert("Confirmation text did not match. Account deletion cancelled.");
        return;
    }

    try {
        const res = await fetch('/api/account', {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert("Account Deleted: " + data.message);
            localStorage.removeItem('kfarmer_access');
            localStorage.removeItem('kfarmer_refresh');
            window.location.href = '/register';
        } else {
            alert(data.error || 'Failed to delete account.');
        }
    } catch (e) {
        alert("Network Error");
    }
}

async function changeAccountPassword() {
    const token = localStorage.getItem('kfarmer_access');
    const currPw = document.getElementById('kf-curr-password')?.value || '';
    const newPw = document.getElementById('kf-new-password')?.value || '';
    const confirmPw = document.getElementById('kf-confirm-new-password')?.value || '';
    const statusEl = document.getElementById('kf-pw-change-status');

    if (!currPw || !newPw) {
        if (statusEl) {
            statusEl.innerText = 'Please enter both your current password and new password.';
            statusEl.className = 'st-status-msg st-status-error';
        }
        return;
    }
    if (newPw.length < 8) {
        if (statusEl) {
            statusEl.innerText = 'New password must be at least 8 characters.';
            statusEl.className = 'st-status-msg st-status-error';
        }
        return;
    }
    if (newPw !== confirmPw) {
        if (statusEl) {
            statusEl.innerText = 'New passwords do not match.';
            statusEl.className = 'st-status-msg st-status-error';
        }
        return;
    }

    if (statusEl) {
        statusEl.innerText = 'Updating password...';
        statusEl.className = 'st-status-msg';
    }

    try {
        const res = await fetch('/api/profile/change-password', {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${token}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ current_password: currPw, new_password: newPw })
        });
        const data = await res.json();
        if (res.ok) {
            if (statusEl) {
                statusEl.innerText = data.message || 'Password updated!';
                statusEl.className = 'st-status-msg st-status-success';
            }
            document.getElementById('kf-curr-password').value = '';
            document.getElementById('kf-new-password').value = '';
            document.getElementById('kf-confirm-new-password').value = '';
        } else if (statusEl) {
            statusEl.innerText = data.error || 'Failed to update password.';
            statusEl.className = 'st-status-msg st-status-error';
        }
    } catch (e) {
        if (statusEl) {
            statusEl.innerText = 'Network error updating password.';
            statusEl.className = 'st-status-msg st-status-error';
        }
    }
}

async function loadBlockedUsers() {
    const token = localStorage.getItem('kfarmer_access');
    const container = document.getElementById('kf-blocked-users-list');
    if (!container || !token) return;
    try {
        const res = await fetch('/api/blocked-users', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const rows = await res.json();
        container.innerHTML = '';
        if (!Array.isArray(rows) || rows.length === 0) {
            container.innerHTML = '<p class="st-card-desc">You have not blocked any accounts.</p>';
            return;
        }
        rows.forEach(b => {
            const item = document.createElement('div');
            item.className = 'st-list-item';

            const info = document.createElement('div');
            const nameEl = document.createElement('strong');
            const primaryLabel = (b.full_name || b.email) + (b.seller_name ? ` (${b.seller_name})` : '');
            nameEl.innerText = primaryLabel;
            const subEl = document.createElement('div');
            subEl.className = 'st-card-desc';
            subEl.innerText = b.email || '';
            info.appendChild(nameEl);
            info.appendChild(subEl);

            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'btn-secondary';
            btn.innerText = 'Unblock';
            btn.onclick = () => unblockUserFromSettings(b.user_id, primaryLabel);

            item.appendChild(info);
            item.appendChild(btn);
            container.appendChild(item);
        });
    } catch (e) {
        container.innerHTML = '<p class="st-card-desc">Could not load blocked users.</p>';
    }
}

async function unblockUserFromSettings(userId, label) {
    const token = localStorage.getItem('kfarmer_access');
    try {
        const res = await fetch('/api/unblock', {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${token}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ user_id: userId })
        });
        const data = await res.json();
        if (res.ok) {
            loadBlockedUsers();
            if (typeof showKfToast === 'function') {
                showKfToast(`${label} has been unblocked.`, 'success');
            } else {
                alert(`${label} has been unblocked.`);
            }
        } else {
            if (typeof showKfToast === 'function') {
                showKfToast(data.error || 'Could not unblock user.', 'error');
            } else {
                alert(data.error || 'Could not unblock user.');
            }
        }
    } catch (e) {
        if (typeof showKfToast === 'function') {
            showKfToast('Network error unblocking user.', 'error');
        }
    }
}

async function loadMyAdminNotices() {
    const token = localStorage.getItem('kfarmer_access');
    const container = document.getElementById('kf-admin-notices-list');
    if (!container || !token) return;
    try {
        const res = await fetch('/api/my-notices', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const rows = await res.json();
        container.innerHTML = '';
        if (!Array.isArray(rows) || rows.length === 0) {
            container.innerHTML = '<p class="st-card-desc">No administrative notices yet.</p>';
            return;
        }
        rows.forEach(n => {
            const card = document.createElement('div');
            card.className = 'st-notice-item';
            const titleEl = document.createElement('h4');
            titleEl.className = 'st-notice-title';
            titleEl.innerText = n.subject || 'Notice';
            const msgEl = document.createElement('p');
            msgEl.className = 'st-notice-msg';
            msgEl.innerText = n.message || '';
            card.appendChild(titleEl);
            card.appendChild(msgEl);
            container.appendChild(card);
        });
    } catch (e) {
        container.innerHTML = '<p class="st-card-desc">Could not load notices.</p>';
    }
}

document.addEventListener('DOMContentLoaded', async () => {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login?next=/settings';
        return;
    }

    const isCurrentDark = localStorage.getItem('kfarmer_theme') === 'dark';
    const darkToggle = document.getElementById('darkModeToggle');
    if (darkToggle) darkToggle.checked = isCurrentDark;
    updateThemeCardsUI(isCurrentDark);

    try {
        loadBlockedUsers();
        loadMyAdminNotices();

        const mePromise = window.__kfMePromise
            ? window.__kfMePromise
            : fetch('/api/me', { headers: { 'Authorization': `Bearer ${token}` } }).then(async r => ({ ok: r.ok, status: r.status, data: r.ok ? await r.json() : null }));

        const result = await mePromise;

        if (!result || !result.ok || !result.data) {
            if (result && (result.status === 401 || result.status === 403)) {
                localStorage.removeItem('kfarmer_access');
                window.location.href = '/login';
            }
            return;
        }

        currentUserData = result.data;
        populateSettingsUI(currentUserData);

        const urlParams = new URLSearchParams(window.location.search);
        const activeTab = urlParams.get('tab');
        if (activeTab && document.getElementById('tab-' + activeTab)) {
            openSettingsTab(activeTab);
        }
    } catch (err) {
        console.error("Error loading settings:", err);
    }
});
