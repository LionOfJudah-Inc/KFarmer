// ==========================================================================
// admin.js - KFarmer Admin Center Logic
// Handles admin dashboard tabs, user management, seller verification,
// moderation flags, support tickets, chat monitor, and announcements.
// ==========================================================================

let allUsersData = [];
let allSellersData = [];
let currentUserSegment = 'all';
let currentSellerSegment = 'all';
let targetMsgUserId = null;
let selectedUserIds = new Set();
let selectedSellerIds = new Set();

// Initialize admin dashboard panels when DOM is loaded
document.addEventListener('DOMContentLoaded', () => {
    initAdminTheme();
    loadAdminUsers();
    loadAdminSellers();
    loadAdminFlags();
    loadSupportTickets();
    loadAdminChats();
    loadAdminAnnouncements();
});

// Initialize dark mode from localStorage
function initAdminTheme() {
    try {
        if (localStorage.getItem('kfarmer_theme') === 'dark') {
            document.documentElement.classList.add('dark-mode');
            if (document.body) document.body.classList.add('dark-mode');
        }
    } catch(e) {}
}

// Switch between sidebar navigation tabs
function switchTab(tabId) {
    document.querySelectorAll('.tab-section').forEach(el => el.classList.add('hidden'));
    document.querySelectorAll('.sidebar-nav a').forEach(el => el.classList.remove('active'));

    const targetSection = document.getElementById('section-' + tabId);
    const targetNav = document.getElementById('nav-' + tabId);

    if (targetSection) targetSection.classList.remove('hidden');
    if (targetNav) targetNav.classList.add('active');

    const titleMap = {
        'users': ['User Directory & Controls', 'Manage all registered platform accounts, suspensions, direct messages, and removals.'],
        'verification': ['Seller Approvals & Badges', 'Review seller upgrade applications, approve or revoke marketplace selling access, and grant verified credentials.'],
        'moderation': ['Moderation & Ban Center', 'Investigate user complaints and resolve community flags.'],
        'support': ['Support Desk', 'Review and resolve support tickets submitted by buyers and farmers.'],
        'chats': ['Live Chat Monitoring', 'Supervise marketplace transaction communications and safeguard fair trade.'],
        'announcements': ['Broadcast Alerts', 'Send instant platform notifications to all registered users.']
    };

    if (titleMap[tabId]) {
        document.getElementById('panel-title').innerText = titleMap[tabId][0];
        document.getElementById('panel-desc').innerText = titleMap[tabId][1];
    }
}

// Fetch all registered users from server
async function loadAdminUsers() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }

    try {
        const response = await fetch('/api/admin/users', {
            headers: { 'Authorization': `Bearer ${token}` }
        });

        if (response.status === 403) {
            alert("Unauthorized: You must have Administrator privileges.");
            window.location.href = '/';
            return;
        }

        allUsersData = await response.json();
        renderUsersTable(allUsersData);
        updateUserStats(allUsersData);
    } catch (err) {
        console.error("Error loading users:", err);
    }
}

// Switch user table segment filter
function switchUserSegment(segment) {
    currentUserSegment = segment;
    document.querySelectorAll('#section-users .user-tab-btn').forEach(btn => btn.classList.remove('active'));
    const activeBtn = document.getElementById('tab-pill-' + segment);
    if (activeBtn) activeBtn.classList.add('active');
    filterUsersTable();
}

// Update user counters across stat cards and tabs
function updateUserStats(users) {
    let total = users.length;
    let active = users.filter(u => u.is_active && !u.is_deleted).length;
    let sellers = users.filter(u => u.is_seller && !u.is_deleted).length;
    let buyers = users.filter(u => !u.is_seller && u.role !== 'admin' && !u.is_deleted).length;
    let suspended = users.filter(u => !u.is_active && !u.is_deleted).length;
    let deleted = users.filter(u => u.is_deleted).length;

    document.getElementById('stat-total-users').innerText = total;
    document.getElementById('stat-total-sellers').innerText = sellers;
    document.getElementById('stat-total-buyers').innerText = buyers;
    document.getElementById('stat-total-suspended').innerText = suspended;
    const delStat = document.getElementById('stat-total-deleted');
    if (delStat) delStat.innerText = deleted;

    const pillAll = document.getElementById('pill-count-all');
    const pillActive = document.getElementById('pill-count-active');
    const pillSusp = document.getElementById('pill-count-suspended');
    const pillDel = document.getElementById('pill-count-deleted');
    if (pillAll) pillAll.innerText = total;
    if (pillActive) pillActive.innerText = active;
    if (pillSusp) pillSusp.innerText = suspended;
    if (pillDel) pillDel.innerText = deleted;
}

// Filter users table by search text and active tab
function filterUsersTable() {
    const query = (document.getElementById('user-search-input').value || '').toLowerCase().trim();

    let filtered = allUsersData.filter(u => {
        if (currentUserSegment === 'active') return u.is_active && !u.is_deleted;
        if (currentUserSegment === 'suspended') return !u.is_active && !u.is_deleted;
        if (currentUserSegment === 'deleted') return !!u.is_deleted;
        return true;
    });

    if (query) {
        filtered = filtered.filter(u => 
            (u.email && u.email.toLowerCase().includes(query)) ||
            (u.full_name && u.full_name.toLowerCase().includes(query)) ||
            (u.business_name && u.business_name.toLowerCase().includes(query)) ||
            (u.role && u.role.toLowerCase().includes(query)) ||
            (u.region && u.region.toLowerCase().includes(query)) ||
            (u.gender && u.gender.toLowerCase().includes(query))
        );
    }

    renderUsersTable(filtered);
}

// Render users table rows
function renderUsersTable(users) {
    const tbody = document.getElementById('users-table-body');
    tbody.innerHTML = '';

    if (users.length === 0) {
        const segLabel = currentUserSegment === 'all' ? 'users' : currentUserSegment + ' users';
        tbody.innerHTML = `<tr><td colspan="8" class="table-empty-cell">No ${segLabel} found.</td></tr>`;
        updateUserBatchUI();
        return;
    }

    users.forEach(u => {
        let roleBadge = '';
        if (u.role === 'admin') roleBadge = '<span class="badge badge-admin">Admin</span>';
        else if (u.is_seller) {
            const st = (u.seller_type || '').toLowerCase();
            if (st === 'warehouse') roleBadge = '<span class="badge badge-warehouse">Warehouse</span>';
            else if (st === 'shop') roleBadge = '<span class="badge badge-shop">Shop</span>';
            else roleBadge = '<span class="badge badge-farmer">Farmer</span>';
        } else {
            roleBadge = '<span class="badge badge-buyer">Buyer</span>';
        }

        let statusBadge = '';
        if (u.is_deleted) {
            statusBadge = '<span class="badge badge-deleted">Deleted</span>';
        } else if (u.is_active) {
            statusBadge = '<span class="badge badge-active">Active</span>';
        } else {
            statusBadge = '<span class="badge badge-suspended">Suspended</span>';
        }

        let bizText = u.business_name 
            ? `<strong>${u.business_name}</strong><br><small class="text-muted">${u.region || 'Ghana'}</small>` 
            : `<strong>${u.region || 'Ghana'}</strong><br><small class="text-muted">${u.gender || ''} ${u.dob ? '• Born ' + u.dob : ''}</small>`;

        let actionButtons = '';
        if (u.is_deleted) {
            actionButtons = `
                <button onclick="restoreUserAccount(${u.id}, '${u.email}')" class="btn btn-sm btn-success" title="Restore back to Active Users">Restore</button>
                <button onclick="wipeUserPermanently(${u.id}, '${u.email}')" class="btn btn-sm btn-danger" title="Permanently delete from database">Purge User</button>
            `;
        } else {
            let toggleBtnText = u.is_active ? 'Suspend' : 'Activate';
            let toggleBtnClass = u.is_active ? 'btn-warning' : 'btn-success';
            actionButtons = `
                <button onclick="openMsgModal(${u.id}, '${u.email}', '${(u.full_name || u.email).replace(/'/g, "\\'")}')" class="btn btn-sm btn-outline" title="Send Direct Message">Message</button>
                <button onclick="toggleUserStatus(${u.id})" class="btn btn-sm ${toggleBtnClass}" title="Toggle Active / Suspended">${toggleBtnText}</button>
                <button onclick="deleteUserAccount(${u.id}, '${u.email}')" class="btn btn-sm btn-danger" title="Move to Deleted Archive">Delete</button>
            `;
        }

        const isChecked = selectedUserIds.has(u.id) ? 'checked' : '';

        tbody.innerHTML += `
            <tr>
                <td>
                    <input type="checkbox" class="user-row-chk" value="${u.id}" onchange="handleUserRowSelect()" ${isChecked}>
                </td>
                <td>
                    <strong>${u.full_name || 'Anonymous User'}</strong><br>
                    <span class="cell-subtitle">${u.email}</span>
                </td>
                <td>${roleBadge}</td>
                <td>${bizText}</td>
                <td>${statusBadge}</td>
                <td>${u.product_count} listed</td>
                <td><small class="text-muted">${u.created_at || 'Recent'}</small></td>
                <td class="text-right">
                    <div class="actions-cell">
                        ${actionButtons}
                    </div>
                </td>
            </tr>
        `;
    });

    updateUserBatchUI();
}

// Toggle selection for all visible users
function toggleSelectAllUsers(isChecked) {
    const chks = document.querySelectorAll('.user-row-chk');
    chks.forEach(chk => {
        const uid = parseInt(chk.value);
        chk.checked = isChecked;
        if (isChecked) {
            selectedUserIds.add(uid);
        } else {
            selectedUserIds.delete(uid);
        }
    });
    updateUserBatchUI();
}

// Handle individual user row checkbox selection
function handleUserRowSelect() {
    selectedUserIds.clear();
    const chks = document.querySelectorAll('.user-row-chk:checked');
    chks.forEach(chk => selectedUserIds.add(parseInt(chk.value)));
    updateUserBatchUI();
}

// Synchronize user batch toolbar display with selected count
function updateUserBatchUI() {
    const bar = document.getElementById('user-batch-bar');
    const countEl = document.getElementById('user-selected-count');
    const masterChk = document.getElementById('user-select-all');

    if (countEl) countEl.innerText = selectedUserIds.size;
    if (bar) {
        if (selectedUserIds.size > 0) {
            bar.classList.remove('hidden');
        } else {
            bar.classList.add('hidden');
        }
    }

    const totalVisible = document.querySelectorAll('.user-row-chk').length;
    if (masterChk) {
        masterChk.checked = totalVisible > 0 && selectedUserIds.size === totalVisible;
    }
}

// Execute batch operation on selected users
async function executeUserBatch(action) {
    if (selectedUserIds.size === 0) {
        alert("Please select at least one user account.");
        return;
    }

    const actionLabels = {
        'activate': 'activate',
        'suspend': 'suspend',
        'delete': 'move to the Deleted archive for',
        'purge': 'PERMANENTLY PURGE all data for'
    };

    const confirmMsg = `Are you sure you want to ${actionLabels[action] || action} ${selectedUserIds.size} selected user account(s)?`;
    if (!confirm(confirmMsg)) return;

    const token = localStorage.getItem('kfarmer_access');
    try {
        const res = await fetch('/api/admin/users/batch', {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${token}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                user_ids: Array.from(selectedUserIds),
                action: action
            })
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            selectedUserIds.clear();
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to execute batch operation.');
        }
    } catch(err) {
        alert("Network error executing batch operation.");
    }
}

// Trigger emergency total platform purge
async function triggerPurgeAllUsers() {
    const phrase = prompt("WARNING: This will completely and irreversibly wipe ALL users, listings, chats, and orders from the database!\n\nTo confirm, type exactly: PURGE_ALL_USERS");
    if (phrase !== "PURGE_ALL_USERS") {
        alert("Purge cancelled. Phrase did not match.");
        return;
    }

    const token = localStorage.getItem('kfarmer_access');
    try {
        const res = await fetch('/api/admin/users/purge-all', {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${token}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ confirm: 'PURGE_ALL_USERS' })
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message + "\n\nYou will now be redirected to log in with the master administrator account.");
            localStorage.removeItem('kfarmer_access');
            window.location.href = '/login';
        } else {
            alert(data.error || 'Failed to purge users.');
        }
    } catch(err) {
        alert("Network error.");
    }
}

// Toggle account status between active and suspended
async function toggleUserStatus(userId) {
    const token = localStorage.getItem('kfarmer_access');
    try {
        const res = await fetch(`/api/admin/users/${userId}/toggle-status`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to update user status.');
        }
    } catch (e) {
        alert("Network error.");
    }
}

// Soft delete user account to deleted archive
async function deleteUserAccount(userId, email) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Move user '${email}' to the Deleted Users archive?\n\n• Login will be blocked.\n• Product listings will be deactivated.`)) {
        return;
    }

    try {
        const res = await fetch(`/api/admin/users/${userId}`, {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to delete user.');
        }
    } catch (e) {
        alert("Network error.");
    }
}

// Restore deleted user account back to active
async function restoreUserAccount(userId, email) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Restore user account for '${email}' back to Active status?`)) {
        return;
    }

    try {
        const res = await fetch(`/api/admin/users/${userId}/restore`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to restore user.');
        }
    } catch (e) {
        alert("Network error.");
    }
}

// Permanently purge user from database
async function wipeUserPermanently(userId, email) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Permanently wipe '${email}' from the database?\n\nThis will completely purge all data from the server with NO recovery.`)) {
        return;
    }

    try {
        const res = await fetch(`/api/admin/users/${userId}?permanent=true`, {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to wipe user.');
        }
    } catch (e) {
        alert("Network error.");
    }
}

// Open direct message dispatch modal
function openMsgModal(userId, email, name) {
    targetMsgUserId = userId;
    document.getElementById('msg-modal-recipient').value = `${name} (${email})`;
    document.getElementById('msg-modal-subject').value = 'Official Administrative Notice';
    document.getElementById('msg-modal-content').value = '';
    document.getElementById('kf-msg-modal').style.display = 'flex';

    document.getElementById('msg-modal-send-btn').onclick = async () => {
        const token = localStorage.getItem('kfarmer_access');
        const subject = document.getElementById('msg-modal-subject').value.trim();
        const content = document.getElementById('msg-modal-content').value.trim();

        if (!content) {
            alert("Please write a message content.");
            return;
        }

        try {
            const res = await fetch(`/api/admin/users/${targetMsgUserId}/message`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({ subject: subject, message: content })
            });
            const data = await res.json();
            if (res.ok) {
                alert("Message sent successfully to user!");
                closeMsgModal();
                loadSupportTickets();
            } else {
                alert(data.error || 'Failed to send message.');
            }
        } catch (e) {
            alert("Network error.");
        }
    };
}

// Close direct message dispatch modal
function closeMsgModal() {
    document.getElementById('kf-msg-modal').style.display = 'none';
}

// Publish marquee announcement to all users
async function sendBroadcastAnnouncement() {
    const token = localStorage.getItem('kfarmer_access');
    const titleInput = document.getElementById('broadcast-title-input');
    const msgInput = document.getElementById('broadcast-msg-input');
    const regionInput = document.getElementById('broadcast-region-input');

    const title = (titleInput ? titleInput.value.trim() : '') || 'Platform Official Notice';
    const msg = msgInput ? msgInput.value.trim() : '';
    const region = (regionInput ? regionInput.value : 'All Regions') || 'All Regions';

    if (!msg) {
        alert("Please enter a broadcast announcement message.");
        return;
    }

    const regionDesc = region === 'All Regions' ? 'EVERY user across Ghana (Nationwide)' : `users and visitors in ${region} Region`;
    if (!confirm(`Are you sure you want to broadcast this announcement to ${regionDesc}?`)) {
        return;
    }

    try {
        const res = await fetch('/api/admin/announcements', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ title: title, message: msg, region: region })
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            if (titleInput) titleInput.value = '';
            if (msgInput) msgInput.value = '';
            loadAdminAnnouncements();
        } else {
            alert(data.error || 'Failed to broadcast announcement.');
        }
    } catch (e) {
        alert("Network error.");
    }
}

// Fetch all marquee announcements from server
async function loadAdminAnnouncements() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch('/api/admin/announcements', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        const tbody = document.getElementById('admin-announcements-body');
        if (!tbody) return;
        tbody.innerHTML = '';

        if (!Array.isArray(data) || data.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" class="table-empty-cell">No active ticker announcements yet.</td></tr>';
            return;
        }

        data.forEach(a => {
            const safeTitle = (a.title || 'Official Notice').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const safeRegion = (a.region || 'All Regions').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const safeMsg = (a.message || '').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const attrMsg = safeMsg.replace(/"/g, '&quot;');
            const isAll = safeRegion.toLowerCase().includes('all');
            const badgeClass = isAll ? 'badge-warehouse' : 'badge-farmer';

            tbody.innerHTML += `
                <tr>
                    <td><strong>${safeTitle}</strong></td>
                    <td><span class="badge ${badgeClass}">${isAll ? 'All Regions' : safeRegion}</span></td>
                    <td>
                        <div class="truncate-cell" title="${attrMsg}">
                            ${safeMsg}
                        </div>
                    </td>
                    <td><small class="text-muted">${a.created_at || 'Recent'}</small></td>
                    <td class="text-right">
                        <button onclick="deleteAdminAnnouncement(${a.id})" class="btn btn-sm btn-danger">Remove</button>
                    </td>
                </tr>
            `;
        });
    } catch (err) {
        console.error("Error loading announcements:", err);
    }
}

// Remove an announcement from the marquee
async function deleteAdminAnnouncement(annId) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm("Are you sure you want to remove this announcement from the running ticker?")) return;
    try {
        const res = await fetch(`/api/admin/announcements/${annId}`, {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminAnnouncements();
        } else {
            alert(data.error || 'Failed to remove announcement.');
        }
    } catch (e) {
        alert("Network error.");
    }
}

// Fetch all seller upgrade applications
async function loadAdminSellers() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const response = await fetch('/api/admin/sellers', { headers: { 'Authorization': `Bearer ${token}` } });
        if (response.status === 403) return;
        allSellersData = await response.json();
        updateSellerStats(allSellersData);
        filterSellersTable();
    } catch (err) { console.error("Error loading sellers:", err); }
}

// Update seller counters across stat cards and tabs
function updateSellerStats(sellers) {
    let total = sellers.length;
    let pending = sellers.filter(s => !s.is_approved).length;
    let approved = sellers.filter(s => !!s.is_approved).length;
    let verified = sellers.filter(s => !!s.is_verified).length;

    const stTotal = document.getElementById('stat-sellers-total');
    const stPending = document.getElementById('stat-sellers-pending');
    const stApproved = document.getElementById('stat-sellers-approved');
    const stVerified = document.getElementById('stat-sellers-verified');

    if (stTotal) stTotal.innerText = total;
    if (stPending) stPending.innerText = pending;
    if (stApproved) stApproved.innerText = approved;
    if (stVerified) stVerified.innerText = verified;

    const pillAll = document.getElementById('seller-count-all');
    const pillPending = document.getElementById('seller-count-pending');
    const pillApproved = document.getElementById('seller-count-approved');
    const pillVerified = document.getElementById('seller-count-verified');

    if (pillAll) pillAll.innerText = total;
    if (pillPending) pillPending.innerText = pending;
    if (pillApproved) pillApproved.innerText = approved;
    if (pillVerified) pillVerified.innerText = verified;
}

// Switch seller table segment filter
function switchSellerSegment(segment) {
    currentSellerSegment = segment;
    document.querySelectorAll('#section-verification .user-tab-btn').forEach(btn => btn.classList.remove('active'));
    const activeBtn = document.getElementById('seller-pill-' + segment);
    if (activeBtn) activeBtn.classList.add('active');
    filterSellersTable();
}

// Filter sellers table by search text and segment
function filterSellersTable() {
    const searchInput = document.getElementById('seller-search-input');
    const query = (searchInput ? searchInput.value : '').toLowerCase().trim();

    let filtered = allSellersData.filter(s => {
        if (currentSellerSegment === 'pending') return !s.is_approved;
        if (currentSellerSegment === 'approved') return !!s.is_approved;
        if (currentSellerSegment === 'verified') return !!s.is_verified;
        return true;
    });

    if (query) {
        filtered = filtered.filter(s => 
            (s.name && s.name.toLowerCase().includes(query)) ||
            (s.business_name && s.business_name.toLowerCase().includes(query)) ||
            (s.user_email && s.user_email.toLowerCase().includes(query)) ||
            (s.user_name && s.user_name.toLowerCase().includes(query)) ||
            (s.region && s.region.toLowerCase().includes(query)) ||
            (s.seller_type && s.seller_type.toLowerCase().includes(query))
        );
    }

    renderSellersTable(filtered);
}

// Render sellers directory table rows
function renderSellersTable(sellers) {
    const tbody = document.getElementById('sellers-table-body');
    if (!tbody) return;
    tbody.innerHTML = '';

    if (sellers.length === 0) {
        const segLabel = currentSellerSegment === 'all' ? 'sellers' : currentSellerSegment + ' sellers';
        tbody.innerHTML = `<tr><td colspan="8" class="table-empty-cell">No ${segLabel} found.</td></tr>`;
        updateSellerBatchUI();
        return;
    }

    sellers.forEach(s => {
        const st = (s.seller_type || 'shop').toLowerCase();
        let typeBadge = '';
        if (st === 'warehouse') typeBadge = '<span class="badge badge-warehouse">Warehouse</span>';
        else if (st === 'farmer') typeBadge = '<span class="badge badge-farmer">Farmer</span>';
        else typeBadge = '<span class="badge badge-shop">Retail Shop</span>';

        let certLink = s.business_certificate 
            ? `<a href="/static/uploads/${s.business_certificate}" target="_blank" class="btn btn-sm btn-outline">View Doc</a>` 
            : `<span class="cell-subtitle">No Document</span>`;

        let approvalBadge = s.is_approved
            ? `<span class="badge badge-active">Approved</span>`
            : `<span class="badge badge-suspended">Pending Review</span>`;

        let badgeBadge = s.is_verified
            ? `<span class="badge badge-warehouse">Verified</span>`
            : `<span class="badge badge-buyer">Unverified</span>`;

        let approvalBtn = s.is_approved
            ? `<button onclick="rejectSeller(${s.id}, '${(s.name || '').replace(/'/g, "\\'")}')" class="btn btn-sm btn-warning" title="Revoke selling privileges">Revoke Access</button>`
            : `<button onclick="approveSeller(${s.id}, '${(s.name || '').replace(/'/g, "\\'")}')" class="btn btn-sm btn-success" title="Approve seller to list products">Approve Seller</button>`;

        let badgeBtn = s.is_verified
            ? `<button onclick="unverifySeller(${s.id})" class="btn btn-sm btn-outline" title="Revoke verified credential">Revoke Badge</button>`
            : `<button onclick="verifySeller(${s.id})" class="btn btn-sm btn-primary" title="Grant verified credibility badge">Grant Badge</button>`;

        let msgBtn = `<button onclick="openMsgModal(${s.user_id}, '${s.user_email}', '${(s.user_name || s.name || '').replace(/'/g, "\\'")}')" class="btn btn-sm btn-outline" title="Message Seller">Message</button>`;

        const isChecked = selectedSellerIds.has(s.id) ? 'checked' : '';

        tbody.innerHTML += `
            <tr>
                <td>
                    <input type="checkbox" class="seller-row-chk" value="${s.id}" onchange="handleSellerRowSelect()" ${isChecked}>
                </td>
                <td>
                    <strong>${s.name || s.business_name}</strong><br>
                    ${typeBadge}
                </td>
                <td>
                    <strong>${s.user_name || 'Member'}</strong><br>
                    <span class="cell-subtitle">${s.user_email}</span>
                </td>
                <td>
                    <strong>${s.region || 'Ghana'}</strong>
                </td>
                <td>${certLink}</td>
                <td>${approvalBadge}</td>
                <td>${badgeBadge}</td>
                <td class="text-right">
                    <div class="actions-cell">
                        ${msgBtn}
                        ${approvalBtn}
                        ${badgeBtn}
                    </div>
                </td>
            </tr>
        `;
    });

    updateSellerBatchUI();
}

// Toggle selection for all visible sellers
function toggleSelectAllSellers(isChecked) {
    const chks = document.querySelectorAll('.seller-row-chk');
    chks.forEach(chk => {
        const sid = parseInt(chk.value);
        chk.checked = isChecked;
        if (isChecked) {
            selectedSellerIds.add(sid);
        } else {
            selectedSellerIds.delete(sid);
        }
    });
    updateSellerBatchUI();
}

// Handle individual seller row checkbox selection
function handleSellerRowSelect() {
    selectedSellerIds.clear();
    const chks = document.querySelectorAll('.seller-row-chk:checked');
    chks.forEach(chk => selectedSellerIds.add(parseInt(chk.value)));
    updateSellerBatchUI();
}

// Synchronize seller batch toolbar display with selected count
function updateSellerBatchUI() {
    const bar = document.getElementById('seller-batch-bar');
    const countEl = document.getElementById('seller-selected-count');
    const masterChk = document.getElementById('seller-select-all');

    if (countEl) countEl.innerText = selectedSellerIds.size;
    if (bar) {
        if (selectedSellerIds.size > 0) {
            bar.classList.remove('hidden');
        } else {
            bar.classList.add('hidden');
        }
    }

    const totalVisible = document.querySelectorAll('.seller-row-chk').length;
    if (masterChk) {
        masterChk.checked = totalVisible > 0 && selectedSellerIds.size === totalVisible;
    }
}

// Execute batch operation on selected sellers
async function executeSellerBatch(action) {
    if (selectedSellerIds.size === 0) {
        alert("Please select at least one seller applicant.");
        return;
    }

    const actionLabels = {
        'approve': 'approve selling privileges for',
        'reject': 'revoke selling access and deactivate listings for',
        'verify': 'grant Verified Badges to',
        'unverify': 'revoke Verified Badges from'
    };

    const confirmMsg = `Are you sure you want to ${actionLabels[action] || action} ${selectedSellerIds.size} selected seller(s)?`;
    if (!confirm(confirmMsg)) return;

    const token = localStorage.getItem('kfarmer_access');
    try {
        const res = await fetch('/api/admin/sellers/batch', {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${token}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                seller_ids: Array.from(selectedSellerIds),
                action: action
            })
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            selectedSellerIds.clear();
            loadAdminSellers();
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to execute batch operation.');
        }
    } catch(err) {
        alert("Network error executing seller batch operation.");
    }
}

// Approve seller to list produce
async function approveSeller(sellerId, name) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Approve seller '${name}' to start listing produce in the marketplace?`)) return;
    try {
        const res = await fetch(`/api/admin/sellers/${sellerId}/approve`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminSellers();
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to approve seller.');
        }
    } catch (e) { alert("Network error."); }
}

// Revoke seller selling privileges
async function rejectSeller(sellerId, name) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Revoke selling approval for '${name}'?\n\nTheir produce listings will be hidden from the marketplace until re-approved.`)) return;
    try {
        const res = await fetch(`/api/admin/sellers/${sellerId}/reject`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminSellers();
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to revoke seller approval.');
        }
    } catch (e) { alert("Network error."); }
}

// Grant verified credential badge to seller
async function verifySeller(sellerId) {
    const token = localStorage.getItem('kfarmer_access');
    try {
        const response = await fetch(`/api/admin/verify/${sellerId}`, { method: 'POST', headers: { 'Authorization': `Bearer ${token}` } });
        const data = await response.json();
        alert(data.message || data.error);
        loadAdminSellers(); 
        loadAdminUsers();
    } catch (err) { alert("Network Error"); }
}

// Revoke verified badge from seller
async function unverifySeller(sellerId) {
    const token = localStorage.getItem('kfarmer_access');
    try {
        const response = await fetch(`/api/admin/unverify/${sellerId}`, { method: 'POST', headers: { 'Authorization': `Bearer ${token}` } });
        const data = await response.json();
        alert(data.message || data.error);
        loadAdminSellers(); 
        loadAdminUsers();
    } catch (err) { alert("Network Error"); }
}

// Fetch reported moderation flags from server
async function loadAdminFlags() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch('/api/admin/flags', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await res.json();
        const tbody = document.getElementById('flags-table-body');
        tbody.innerHTML = '';

        if (!Array.isArray(data) || data.length === 0) {
            tbody.innerHTML = '<tr><td colspan="7" class="table-empty-cell">No reports or flags pending review.</td></tr>';
            return;
        }

        const categoryLabels = {
            'scam_fraud': 'Scam or Financial Fraud',
            'fake_produce': 'Fake / Misrepresented Produce',
            'spoiled_delivery': 'Spoiled / Decayed Delivery',
            'banned_chemicals': 'Banned Chemicals / Toxic Inputs',
            'spam_abuse': 'Spam / Abusive Communication',
            'off_platform_diversion': 'Off-Platform Diversion / Extortion',
            'impersonation': 'Identity Theft / Impersonation',
            'other': 'Other Violation'
        };

        data.forEach(f => {
            let statusBadge = f.resolved ? '<span class="badge badge-active">Resolved</span>' : '<span class="badge badge-suspended">Pending</span>';
            let actionBtn = f.resolved ? '' : `<button onclick="resolveFlag(${f.id})" class="btn btn-sm btn-primary">Mark Resolved</button>`;
            let catLabel = categoryLabels[f.category] || f.category || 'General Flag';
            
            let evidenceLink = f.evidence_file 
                ? `<a href="/static/uploads/evidence/${f.evidence_file}" target="_blank" class="evidence-badge">View Evidence</a>`
                : `<span class="text-muted">None</span>`;

            tbody.innerHTML += `
                <tr>
                    <td>#${f.id}</td>
                    <td><span class="badge badge-buyer">${(f.target || '').toUpperCase()}</span></td>
                    <td><strong>${catLabel}</strong></td>
                    <td><div class="truncate-cell" title="${(f.reason || '').replace(/"/g, '&quot;')}">${f.reason || ''}</div></td>
                    <td>${evidenceLink}</td>
                    <td>${statusBadge}</td>
                    <td class="text-right">${actionBtn}</td>
                </tr>
            `;
        });
    } catch (e) { console.error(e); }
}

// Mark moderation flag as resolved
async function resolveFlag(flagId) {
    const token = localStorage.getItem('kfarmer_access');
    try {
        const res = await fetch(`/api/admin/flags/${flagId}/resolve`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        alert(data.message || 'Flag resolved.');
        loadAdminFlags();
    } catch (e) { alert("Network error."); }
}

// Fetch all support tickets from server
async function loadSupportTickets() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const response = await fetch('/api/admin/support', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await response.json();
        const box = document.getElementById('kf-support-box');
        box.innerHTML = '';
        
        if (!Array.isArray(data) || data.length === 0) {
            box.innerHTML = '<p class="text-muted">No support tickets pending.</p>';
            return;
        }
        
        data.forEach(t => {
            box.innerHTML += `
                <div class="card-item-box">
                    <div class="chat-thread-header">
                        <h4 class="chat-thread-title">${t.subject} <span class="cell-subtitle font-normal">(from: ${t.email})</span></h4>
                        ${t.resolved ? '<span class="badge badge-active">Resolved</span>' : '<span class="badge badge-suspended">Needs Reply</span>'}
                    </div>
                    <p class="ticket-body">${t.message}</p>
                    ${t.resolved ? '' : `<button onclick="replyToTicket(${t.id}, '${t.email}', '${t.subject.replace(/'/g, "\\'")}')" class="btn btn-sm btn-primary">Reply to Ticket</button>`}
                </div>
            `;
        });
    } catch (err) { console.error(err); }
}

// Open support ticket reply modal
function replyToTicket(ticketId, email, subject) {
    document.getElementById('kf-reply-modal').style.display = 'flex';
    document.getElementById('reply-modal-info').innerText = `Replying to: ${email}\nSubject: ${subject}`;
    const btn = document.getElementById('reply-modal-btn');
    btn.onclick = async () => {
        const token = localStorage.getItem('kfarmer_access');
        try {
            const response = await fetch(`/api/admin/support/${ticketId}/reply`, { 
                method: 'POST', 
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({ message: document.getElementById('reply-modal-msg').value })
            });
            const data = await response.json();
            alert(data.message || data.error);
            closeReplyModal();
            loadSupportTickets();
        } catch (err) { alert("Network Error"); }
    };
}

// Close support reply modal
function closeReplyModal() {
    document.getElementById('kf-reply-modal').style.display = 'none';
    document.getElementById('reply-modal-msg').value = '';
}

// Fetch active chat conversations for supervision
async function loadAdminChats() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const response = await fetch('/api/admin/chats', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await response.json();
        const box = document.getElementById('kf-chat-monitor-box');
        box.innerHTML = '';
        
        if (!Array.isArray(data) || data.length === 0) {
            box.innerHTML = '<p class="text-muted">No active chats in the marketplace to monitor.</p>';
            return;
        }

        data.forEach(thread => {
            let msgs = thread.messages.map(m => `<div class="chat-msg-row"><strong>User ${m.sender_id}:</strong> ${m.content}</div>`).join('');
            box.innerHTML += `
                <div class="card-item-box">
                    <div class="chat-thread-header">
                        <h4 class="chat-thread-badge">Product: ${thread.product_name}</h4>
                        <span class="cell-subtitle">Buyer: ${thread.buyer_email} | Seller: ${thread.seller_email}</span>
                    </div>
                    <div class="chat-scroll-box">
                        ${msgs || '<em>No messages yet.</em>'}
                    </div>
                </div>
            `;
        });
    } catch (err) { console.error(err); }
}

// Log out admin and return to login
function adminLogout() {
    localStorage.removeItem('kfarmer_access');
    window.location.href = '/login';
}
