// ==========================================================================
// admin.js - KFarmer Admin Center Logic (Tailwind Edition)
// Handles admin tabs, user management, seller verification & documents,
// reported accounts, moderation flags, support tickets, and announcements.
// ==========================================================================

let allUsersData = [];
let allSellersData = [];
let allFlagsData = [];
let allTicketsData = [];
let currentUserSegment = 'all';
let currentSellerSegment = 'all';
let targetMsgUserId = null;
let selectedUserIds = new Set();
let selectedSellerIds = new Set();
let activeDocObjectUrl = null;

const TW_BTN_OUTLINE = 'px-2.5 py-1.5 rounded-lg text-xs font-bold border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 transition-colors cursor-pointer';
const TW_BTN_PRIMARY = 'px-2.5 py-1.5 rounded-lg text-xs font-bold bg-emerald-700 hover:bg-emerald-800 text-white transition-colors cursor-pointer';
const TW_BTN_SUCCESS = 'px-2.5 py-1.5 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white transition-colors cursor-pointer';
const TW_BTN_WARNING = 'px-2.5 py-1.5 rounded-lg text-xs font-bold bg-amber-500 hover:bg-amber-600 text-white transition-colors cursor-pointer';
const TW_BTN_DANGER = 'px-2.5 py-1.5 rounded-lg text-xs font-bold bg-red-600 hover:bg-red-700 text-white transition-colors cursor-pointer';
const TW_BTN_CHAT_REPORTER = 'px-2.5 py-1.5 rounded-lg text-xs font-bold border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 text-emerald-800 transition-colors cursor-pointer';
const TW_BTN_CHAT_REPORTED = 'px-2.5 py-1.5 rounded-lg text-xs font-bold border border-blue-300 bg-blue-50 hover:bg-blue-100 text-blue-800 transition-colors cursor-pointer';

function escHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Initialize admin dashboard panels when DOM is loaded
document.addEventListener('DOMContentLoaded', () => {
    initAdminTheme();
    loadAdminPulse();
    loadAdminUsers();
    loadAdminSellers();
    loadAdminFlags();
    if (document.getElementById('admin-disputes-list')) loadAdminDisputes();
    loadAdminPriceAlerts();
    loadSupportTickets();
    loadAdminAnnouncements();
    setInterval(loadAdminPulse, 15000);
});

// Live System Pulse: active online users + platform queue counters
async function loadAdminPulse() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch('/api/admin/pulse', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        if (!res.ok) return;
        const p = await res.json();
        const onlineLabel = `${p.online_now ?? 0} (${p.online_members ?? 0}m / ${p.online_guests ?? 0}g)`;
        const sideOnline = document.getElementById('side-stat-online');
        const headOnline = document.getElementById('header-online-count');
        const sideUsers = document.getElementById('side-stat-users');
        const sidePending = document.getElementById('side-stat-pending-sellers');
        const sideFlags = document.getElementById('side-stat-open-flags');
        const sideDisputes = document.getElementById('side-stat-open-disputes');
        const sidePriceAlerts = document.getElementById('side-stat-pending-price-alerts');
        const sideTickets = document.getElementById('side-stat-open-tickets');
        if (sideOnline) sideOnline.innerText = onlineLabel;
        if (headOnline) headOnline.innerText = onlineLabel;
        if (sideUsers && typeof p.active_accounts === 'number') sideUsers.innerText = p.active_accounts;
        if (sidePending && typeof p.pending_sellers === 'number') sidePending.innerText = p.pending_sellers;
        if (sideFlags && typeof p.open_flags === 'number') sideFlags.innerText = p.open_flags;
        if (sideDisputes && typeof p.open_disputes === 'number') sideDisputes.innerText = p.open_disputes;
        if (sidePriceAlerts && typeof p.pending_price_alerts === 'number') sidePriceAlerts.innerText = p.pending_price_alerts;
        if (sideTickets && typeof p.open_tickets === 'number') sideTickets.innerText = p.open_tickets;
    } catch (e) {}
}

// Initialize dark mode state
function initAdminTheme() {
    try {
        if (localStorage.getItem('kfarmer_theme') === 'dark') {
            document.documentElement.classList.add('dark-mode');
            if (document.body) document.body.classList.add('dark-mode');
        }
    } catch (e) {}
}

// Collapsible Admin Options Side Panel
function openAdminDrawer() {
    const drawer = document.getElementById('admin-side-drawer');
    const backdrop = document.getElementById('admin-side-backdrop');
    const btn = document.getElementById('admin-menu-toggle-btn');
    if (drawer) drawer.classList.remove('-translate-x-full');
    if (backdrop) backdrop.classList.remove('hidden');
    if (btn) btn.setAttribute('aria-expanded', 'true');
}

function closeAdminDrawer() {
    const drawer = document.getElementById('admin-side-drawer');
    const backdrop = document.getElementById('admin-side-backdrop');
    const btn = document.getElementById('admin-menu-toggle-btn');
    if (drawer) drawer.classList.add('-translate-x-full');
    if (backdrop) backdrop.classList.add('hidden');
    if (btn) btn.setAttribute('aria-expanded', 'false');
}

function toggleAdminDrawer() {
    const drawer = document.getElementById('admin-side-drawer');
    if (!drawer) return;
    if (drawer.classList.contains('-translate-x-full')) {
        openAdminDrawer();
    } else {
        closeAdminDrawer();
    }
}

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        closeAdminDrawer();
    }
});

// Switch between sidebar navigation tabs
function switchTab(tabId) {
    document.querySelectorAll('.tab-section').forEach(el => el.classList.add('hidden'));
    document.querySelectorAll('.sidebar-nav a').forEach(el => {
        el.classList.remove('active', 'bg-emerald-700', 'text-white');
        el.classList.add('text-emerald-100/80', 'hover:bg-emerald-900/70', 'hover:text-white');
    });

    const targetSection = document.getElementById('section-' + tabId);
    const targetNav = document.getElementById('nav-' + tabId);

    if (targetSection) targetSection.classList.remove('hidden');
    if (targetNav) {
        targetNav.classList.add('active', 'bg-emerald-700', 'text-white');
        targetNav.classList.remove('text-emerald-100/80', 'hover:bg-emerald-900/70');
    }

    const titleMap = {
        'users': ['User Directory & Controls', 'Manage all registered platform accounts, suspensions, direct messages, and removals.'],
        'verification': ['Seller Approvals & Badges', 'Review seller upgrade applications, inspect business certificates, approve selling access, and grant verified badges.'],
        'moderation': ['Moderation & Flags', 'Investigate all produce and marketplace flags alongside attached evidence documents.'],
        'reported-accounts': ['Reported Accounts', 'Review user and seller accounts reported for misconduct, inspect reasons & documents, and take action.'],
        'disputes': ['Escrow Dispute Center', 'Resolve open Escrow disputes with full buyer refunds or verified seller escrow releases.'],
        'price-alerts': ['Price Drops & Increments Review', 'Approve or reject buyer & seller price movement reports and optionally broadcast to regional Live Alerts tickers.'],
        'support': ['Support Desk', 'Review and resolve support tickets submitted by buyers and farmers.'],
        'announcements': ['Broadcast Alerts', 'Send instant platform ticker announcements nationwide or per region.']
    };

    if (titleMap[tabId]) {
        document.getElementById('panel-title').innerText = titleMap[tabId][0];
        document.getElementById('panel-desc').innerText = titleMap[tabId][1];
    }

    closeAdminDrawer();
}

// Securely fetch and preview a certificate or evidence document inside Admin modal
async function openAdminDocument(filename, titleLabel) {
    if (!filename) return;
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }

    const modal = document.getElementById('kf-doc-modal');
    const titleEl = document.getElementById('kf-doc-title');
    const bodyEl = document.getElementById('kf-doc-body');
    const dlBtn = document.getElementById('kf-doc-download-btn');

    if (activeDocObjectUrl) {
        URL.revokeObjectURL(activeDocObjectUrl);
        activeDocObjectUrl = null;
    }

    titleEl.innerText = titleLabel || filename;
    bodyEl.innerHTML = '<p class="text-sm text-slate-500 font-medium">Loading document...</p>';
    if (dlBtn) dlBtn.classList.add('hidden');
    modal.classList.remove('hidden');
    modal.classList.add('flex');

    try {
        const res = await fetch(`/api/admin/documents/${encodeURIComponent(filename)}`, {
            headers: { 'Authorization': `Bearer ${token}` }
        });

        if (!res.ok) {
            let errMsg = 'Document could not be loaded.';
            try {
                const errJson = await res.json();
                errMsg = errJson.error || errMsg;
            } catch (e) {}
            bodyEl.innerHTML = `<div class="bg-red-50 border border-red-200 text-red-700 rounded-xl p-4 text-sm font-semibold max-w-md text-center">${escHtml(errMsg)}</div>`;
            return;
        }

        const blob = await res.blob();
        activeDocObjectUrl = URL.createObjectURL(blob);
        const contentType = (res.headers.get('Content-Type') || blob.type || '').toLowerCase();

        if (dlBtn) {
            dlBtn.href = activeDocObjectUrl;
            dlBtn.download = filename;
            dlBtn.classList.remove('hidden');
        }

        if (contentType.includes('pdf') || filename.toLowerCase().endsWith('.pdf')) {
            bodyEl.innerHTML = `<iframe src="${activeDocObjectUrl}" class="w-full h-[65vh] rounded-lg border border-slate-200 bg-white"></iframe>`;
        } else if (contentType.startsWith('image/') || /\.(png|jpe?g|webp|gif)$/i.test(filename)) {
            bodyEl.innerHTML = `<img src="${activeDocObjectUrl}" alt="${escHtml(titleLabel || filename)}" class="max-h-[68vh] w-auto rounded-lg shadow border border-slate-200 object-contain">`;
        } else {
            bodyEl.innerHTML = `<p class="text-sm text-slate-600">Preview not available for this file type. Use the Download button above.</p>`;
        }
    } catch (err) {
        bodyEl.innerHTML = '<div class="bg-red-50 border border-red-200 text-red-700 rounded-xl p-4 text-sm font-semibold">Network error loading document.</div>';
    }
}

function closeDocModal() {
    const modal = document.getElementById('kf-doc-modal');
    if (modal) {
        modal.classList.add('hidden');
        modal.classList.remove('flex');
    }
    const bodyEl = document.getElementById('kf-doc-body');
    if (bodyEl) bodyEl.innerHTML = '';
    if (activeDocObjectUrl) {
        URL.revokeObjectURL(activeDocObjectUrl);
        activeDocObjectUrl = null;
    }
}

function setSegmentButtonClasses(containerSelector, activeId) {
    document.querySelectorAll(containerSelector).forEach(btn => {
        btn.classList.remove('bg-emerald-700', 'text-white', 'border-emerald-700');
        btn.classList.add('bg-white', 'text-slate-700', 'border-slate-300', 'hover:bg-slate-100');
    });
    const activeBtn = document.getElementById(activeId);
    if (activeBtn) {
        activeBtn.classList.remove('bg-white', 'text-slate-700', 'border-slate-300', 'hover:bg-slate-100');
        activeBtn.classList.add('bg-emerald-700', 'text-white', 'border-emerald-700');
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

        if (response.status === 403 || response.status === 401) {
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
    setSegmentButtonClasses('#section-users .user-tab-btn', 'tab-pill-' + segment);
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

    const sideUsers = document.getElementById('side-stat-users');
    if (sideUsers) sideUsers.innerText = active;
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
        tbody.innerHTML = `<tr><td colspan="8" class="py-8 text-center text-slate-400">No ${escHtml(segLabel)} found.</td></tr>`;
        updateUserBatchUI();
        return;
    }

    users.forEach(u => {
        let roleBadge = '';
        if (u.role === 'admin') roleBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-purple-100 text-purple-800">Admin</span>';
        else if (u.is_seller) {
            const st = (u.seller_type || '').toLowerCase();
            if (st === 'warehouse') roleBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-amber-100 text-amber-800">Warehouse</span>';
            else if (st === 'shop') roleBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-blue-100 text-blue-800">Shop</span>';
            else roleBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Farmer</span>';
        } else {
            roleBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-slate-100 text-slate-700">Buyer</span>';
        }

        let statusBadge = '';
        if (u.is_deleted) {
            statusBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-red-100 text-red-700">Deleted</span>';
        } else if (u.is_active) {
            statusBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Active</span>';
        } else {
            statusBadge = '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-amber-100 text-amber-800">Suspended</span>';
        }

        let bizText = u.business_name
            ? `<strong class="text-slate-900">${escHtml(u.business_name)}</strong><br><small class="text-slate-500">${escHtml(u.region || 'Ghana')}</small>`
            : `<strong class="text-slate-900">${escHtml(u.region || 'Ghana')}</strong><br><small class="text-slate-500">${escHtml(u.gender || '')} ${u.dob ? '• Born ' + escHtml(u.dob) : ''}</small>`;

        let actionButtons = '';
        if (u.is_deleted) {
            actionButtons = `
                <button type="button" onclick="restoreUserById(${u.id})" class="${TW_BTN_SUCCESS}" title="Restore back to Active Users">Restore</button>
                <button type="button" onclick="wipeUserById(${u.id})" class="${TW_BTN_DANGER}" title="Permanently delete from database">Purge User</button>
            `;
        } else {
            let toggleBtnText = u.is_active ? 'Suspend' : 'Activate';
            let toggleBtnClass = u.is_active ? TW_BTN_WARNING : TW_BTN_SUCCESS;
            actionButtons = `
                <button type="button" onclick="openMsgModalById(${u.id})" class="${TW_BTN_OUTLINE}" title="Send Direct Message">Message</button>
                <button type="button" onclick="toggleUserStatus(${u.id})" class="${toggleBtnClass}" title="Toggle Active / Suspended">${toggleBtnText}</button>
                <button type="button" onclick="deleteUserById(${u.id})" class="${TW_BTN_DANGER}" title="Move to Deleted Archive">Delete</button>
            `;
        }

        const isChecked = selectedUserIds.has(u.id) ? 'checked' : '';

        tbody.innerHTML += `
            <tr class="hover:bg-slate-50/80 transition-colors">
                <td class="py-3 px-3">
                    <input type="checkbox" class="user-row-chk" value="${u.id}" onchange="handleUserRowSelect()" ${isChecked}>
                </td>
                <td class="py-3 px-3">
                    <strong class="text-slate-900">${escHtml(u.full_name || 'Anonymous User')}</strong><br>
                    <span class="text-xs text-slate-500">${escHtml(u.email)}</span>
                </td>
                <td class="py-3 px-3">${roleBadge}</td>
                <td class="py-3 px-3">${bizText}</td>
                <td class="py-3 px-3">${statusBadge}</td>
                <td class="py-3 px-3 text-slate-700">${u.product_count} listed</td>
                <td class="py-3 px-3"><small class="text-slate-500">${escHtml(u.created_at || 'Recent')}</small></td>
                <td class="py-3 px-3 text-right">
                    <div class="inline-flex flex-wrap justify-end gap-1.5">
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
        if (isChecked) selectedUserIds.add(uid);
        else selectedUserIds.delete(uid);
    });
    updateUserBatchUI();
}

function handleUserRowSelect() {
    selectedUserIds.clear();
    document.querySelectorAll('.user-row-chk:checked').forEach(chk => selectedUserIds.add(parseInt(chk.value)));
    updateUserBatchUI();
}

function updateUserBatchUI() {
    const bar = document.getElementById('user-batch-bar');
    const countEl = document.getElementById('user-selected-count');
    const masterChk = document.getElementById('user-select-all');

    if (countEl) countEl.innerText = selectedUserIds.size;
    if (bar) {
        if (selectedUserIds.size > 0) bar.classList.remove('hidden');
        else bar.classList.add('hidden');
    }

    const totalVisible = document.querySelectorAll('.user-row-chk').length;
    if (masterChk) {
        masterChk.checked = totalVisible > 0 && selectedUserIds.size === totalVisible;
    }
}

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
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ user_ids: Array.from(selectedUserIds), action: action })
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            selectedUserIds.clear();
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to execute batch operation.');
        }
    } catch (err) {
        alert("Network error executing batch operation.");
    }
}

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
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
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
    } catch (err) {
        alert("Network error.");
    }
}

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

function findUserById(userId) {
    return allUsersData.find(u => parseInt(u.id) === parseInt(userId));
}

function deleteUserById(userId) {
    const u = findUserById(userId);
    deleteUserAccount(userId, u ? u.email : `User #${userId}`);
}

function restoreUserById(userId) {
    const u = findUserById(userId);
    restoreUserAccount(userId, u ? u.email : `User #${userId}`);
}

function wipeUserById(userId) {
    const u = findUserById(userId);
    wipeUserPermanently(userId, u ? u.email : `User #${userId}`);
}

function openMsgModalById(userId) {
    const u = findUserById(userId);
    const s = !u ? allSellersData.find(x => parseInt(x.user_id) === parseInt(userId)) : null;
    const email = u ? u.email : (s ? s.user_email : '');
    const name = u ? (u.full_name || u.email) : (s ? (s.user_name || s.business_name) : `User #${userId}`);
    openMsgModal(userId, email, name);
}

function messageFlagReporterById(flagId) {
    const f = allFlagsData.find(x => parseInt(x.id) === parseInt(flagId));
    if (!f || !f.reporter_id) return;
    openMsgModal(
        f.reporter_id,
        f.reporter_email || '',
        f.reporter_name || 'Reporter',
        `Follow-up on Report #${f.id} — Evidence Requested`
    );
}

function messageFlagTargetById(flagId) {
    const f = allFlagsData.find(x => parseInt(x.id) === parseInt(flagId));
    if (!f || !f.target_user_id) return;
    openMsgModal(
        f.target_user_id,
        f.target_email || '',
        f.target_name || 'Reported User',
        `Notice Regarding Marketplace Report #${f.id}`
    );
}

// Move user to soft-delete archive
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

async function restoreUserAccount(userId, email) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Restore user account for '${email}' back to Active status?`)) return;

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

async function wipeUserPermanently(userId, email) {
    const token = localStorage.getItem('kfarmer_access');
    if (!confirm(`Permanently wipe '${email}' from the database?\n\nThis will completely purge all data from the server with NO recovery.`)) return;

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

async function loadAdminConversation(userId) {
    const threadBox = document.getElementById('msg-modal-thread');
    const onlineBadge = document.getElementById('msg-modal-online-badge');
    const recipientInput = document.getElementById('msg-modal-recipient');
    if (!threadBox || !userId) return;

    const token = localStorage.getItem('kfarmer_access');
    threadBox.innerHTML = '<p class="text-slate-400 text-center py-4">Loading conversation history...</p>';
    try {
        const res = await fetch(`/api/admin/users/${userId}/conversation`, {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        if (!res.ok) {
            threadBox.innerHTML = '<p class="text-red-500 text-center py-4">Could not load conversation history.</p>';
            return;
        }
        const data = await res.json();
        const u = data.user || {};
        if (recipientInput && u.email) {
            recipientInput.value = u.full_name ? `${u.full_name} (${u.email})` : u.email;
        }
        if (onlineBadge) {
            if (u.online_now) {
                onlineBadge.innerText = 'Online Now';
                onlineBadge.className = 'px-2 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800';
            } else {
                onlineBadge.innerText = 'Offline';
                onlineBadge.className = 'px-2 py-0.5 rounded-full text-xs font-bold bg-slate-100 text-slate-600';
            }
        }

        const msgs = Array.isArray(data.messages) ? data.messages : [];
        if (msgs.length === 0) {
            threadBox.innerHTML = '<p class="text-slate-400 text-center py-4">No messages yet. Send the first inquiry below — the user can reply directly from their Chat inbox.</p>';
            return;
        }

        threadBox.innerHTML = '';
        msgs.forEach(m => {
            const isAdmin = m.sender === 'admin';
            const wrap = document.createElement('div');
            wrap.className = isAdmin ? 'flex flex-col items-end' : 'flex flex-col items-start';
            const bubble = document.createElement('div');
            bubble.className = isAdmin
                ? 'max-w-[85%] rounded-xl px-3 py-2 bg-emerald-700 text-white shadow-sm'
                : 'max-w-[85%] rounded-xl px-3 py-2 bg-white border border-slate-200 text-slate-800 shadow-sm';
            const meta = document.createElement('div');
            meta.className = isAdmin ? 'text-[10px] font-bold text-emerald-200 mb-0.5' : 'text-[10px] font-bold text-slate-500 mb-0.5';
            const dateStr = m.created_at ? new Date(m.created_at).toLocaleString() : '';
            meta.innerText = `${isAdmin ? 'Admin' : (u.full_name || 'User')} • ${m.subject || 'Notice'} • ${dateStr}`;
            const body = document.createElement('div');
            body.className = 'whitespace-pre-line break-words';
            body.innerText = m.message || '';
            bubble.appendChild(meta);
            bubble.appendChild(body);
            wrap.appendChild(bubble);
            threadBox.appendChild(wrap);
        });
        threadBox.scrollTop = threadBox.scrollHeight;
    } catch (e) {
        threadBox.innerHTML = '<p class="text-red-500 text-center py-4">Network error loading conversation.</p>';
    }
}

function refreshAdminConversation() {
    if (targetMsgUserId) {
        loadAdminConversation(targetMsgUserId);
    }
}

// Open 2-way Admin Conversation modal
function openMsgModal(userId, email, name, defaultSubject) {
    targetMsgUserId = userId;
    document.getElementById('msg-modal-recipient').value = email ? `${name} (${email})` : name;
    document.getElementById('msg-modal-subject').value = defaultSubject || 'Official Administrative Notice';
    document.getElementById('msg-modal-content').value = '';
    const statusEl = document.getElementById('msg-modal-status');
    if (statusEl) statusEl.innerText = '';
    const onlineBadge = document.getElementById('msg-modal-online-badge');
    if (onlineBadge) {
        onlineBadge.innerText = 'Checking...';
        onlineBadge.className = 'px-2 py-0.5 rounded-full text-xs font-bold bg-slate-100 text-slate-600';
    }
    const modal = document.getElementById('kf-msg-modal');
    modal.classList.remove('hidden');
    modal.classList.add('flex');
    loadAdminConversation(userId);

    document.getElementById('msg-modal-send-btn').onclick = async () => {
        const token = localStorage.getItem('kfarmer_access');
        const subject = document.getElementById('msg-modal-subject').value.trim();
        const content = document.getElementById('msg-modal-content').value.trim();
        const sendBtn = document.getElementById('msg-modal-send-btn');

        if (!content) {
            alert("Please write a message content.");
            return;
        }

        if (sendBtn) sendBtn.disabled = true;
        if (statusEl) statusEl.innerText = 'Sending to user inbox & email...';

        try {
            const res = await fetch(`/api/admin/users/${targetMsgUserId}/message`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({ subject: subject, message: content })
            });
            const data = await res.json();
            if (res.ok) {
                document.getElementById('msg-modal-content').value = '';
                if (statusEl) statusEl.innerText = data.message || 'Sent to inbox & email.';
                await loadAdminConversation(targetMsgUserId);
            } else {
                if (statusEl) statusEl.innerText = data.error || 'Failed to send message.';
                else alert(data.error || 'Failed to send message.');
            }
        } catch (e) {
            if (statusEl) statusEl.innerText = 'Network error sending message.';
            else alert("Network error.");
        } finally {
            if (sendBtn) sendBtn.disabled = false;
        }
    };
}

function closeMsgModal() {
    const modal = document.getElementById('kf-msg-modal');
    modal.classList.add('hidden');
    modal.classList.remove('flex');
}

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
    if (!confirm(`Are you sure you want to broadcast this announcement to ${regionDesc}?`)) return;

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
            tbody.innerHTML = '<tr><td colspan="5" class="py-8 text-center text-slate-400">No active ticker announcements yet.</td></tr>';
            return;
        }

        data.forEach(a => {
            const safeTitle = escHtml(a.title || 'Official Notice');
            const safeRegion = escHtml(a.region || 'All Regions');
            const safeMsg = escHtml(a.message || '');
            const isAll = (a.region || '').toLowerCase().includes('all');
            const badgeClass = isAll ? 'bg-amber-100 text-amber-800' : 'bg-emerald-100 text-emerald-800';

            tbody.innerHTML += `
                <tr class="hover:bg-slate-50/80 transition-colors">
                    <td class="py-3 px-3"><strong class="text-slate-900">${safeTitle}</strong></td>
                    <td class="py-3 px-3"><span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold ${badgeClass}">${isAll ? 'All Regions' : safeRegion}</span></td>
                    <td class="py-3 px-3 max-w-xs truncate text-slate-600" title="${safeMsg}">${safeMsg}</td>
                    <td class="py-3 px-3"><small class="text-slate-500">${escHtml(a.created_at || 'Recent')}</small></td>
                    <td class="py-3 px-3 text-right">
                        <button type="button" onclick="deleteAdminAnnouncement(${a.id})" class="${TW_BTN_DANGER}">Remove</button>
                    </td>
                </tr>
            `;
        });
    } catch (err) {
        console.error("Error loading announcements:", err);
    }
}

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

async function loadAdminSellers() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const response = await fetch('/api/admin/sellers', { headers: { 'Authorization': `Bearer ${token}` } });
        if (response.status === 403 || response.status === 401) return;
        allSellersData = await response.json();
        updateSellerStats(allSellersData);
        filterSellersTable();
    } catch (err) { console.error("Error loading sellers:", err); }
}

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

    const sidePending = document.getElementById('side-stat-pending-sellers');
    if (sidePending) sidePending.innerText = pending;
}

function switchSellerSegment(segment) {
    currentSellerSegment = segment;
    setSegmentButtonClasses('#section-verification .user-tab-btn', 'seller-pill-' + segment);
    filterSellersTable();
}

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

function renderSellersTable(sellers) {
    const tbody = document.getElementById('sellers-table-body');
    if (!tbody) return;
    tbody.innerHTML = '';

    if (sellers.length === 0) {
        const segLabel = currentSellerSegment === 'all' ? 'sellers' : currentSellerSegment + ' sellers';
        tbody.innerHTML = `<tr><td colspan="8" class="py-8 text-center text-slate-400">No ${escHtml(segLabel)} found.</td></tr>`;
        updateSellerBatchUI();
        return;
    }

    sellers.forEach(s => {
        const st = (s.seller_type || 'shop').toLowerCase();
        let typeBadge = '';
        if (st === 'warehouse') typeBadge = '<span class="inline-block mt-1 px-2 py-0.5 rounded-full text-xs font-bold bg-amber-100 text-amber-800">Warehouse</span>';
        else if (st === 'farmer') typeBadge = '<span class="inline-block mt-1 px-2 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Farmer</span>';
        else typeBadge = '<span class="inline-block mt-1 px-2 py-0.5 rounded-full text-xs font-bold bg-blue-100 text-blue-800">Retail Shop</span>';

        let certLink = s.business_certificate
            ? `<button type="button" onclick="openSellerDocById(${s.id})" class="${TW_BTN_OUTLINE}">View Doc</button>`
            : `<span class="text-xs text-slate-400">No Document</span>`;

        let approvalBadge = s.is_approved
            ? `<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Approved</span>`
            : `<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-amber-100 text-amber-800">Pending Review</span>`;

        let badgeBadge = s.is_verified
            ? `<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-blue-100 text-blue-800">Verified</span>`
            : `<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-slate-100 text-slate-600">Unverified</span>`;

        let approvalBtn = s.is_approved
            ? `<button type="button" onclick="rejectSellerById(${s.id})" class="${TW_BTN_WARNING}">Revoke Access</button>`
            : `<button type="button" onclick="approveSellerById(${s.id})" class="${TW_BTN_SUCCESS}">Approve Seller</button>
               <button type="button" onclick="declineSellerById(${s.id})" class="${TW_BTN_DANGER}">Decline</button>`;

        let badgeBtn = s.is_verified
            ? `<button type="button" onclick="unverifySeller(${s.id})" class="${TW_BTN_OUTLINE}">Revoke Badge</button>`
            : `<button type="button" onclick="verifySeller(${s.id})" class="${TW_BTN_PRIMARY}">Grant Badge</button>`;

        let msgBtn = `<button type="button" onclick="openMsgModalById(${s.user_id})" class="${TW_BTN_OUTLINE}">Message</button>`;

        const isChecked = selectedSellerIds.has(s.id) ? 'checked' : '';

        tbody.innerHTML += `
            <tr class="hover:bg-slate-50/80 transition-colors">
                <td class="py-3 px-3">
                    <input type="checkbox" class="seller-row-chk" value="${s.id}" onchange="handleSellerRowSelect()" ${isChecked}>
                </td>
                <td class="py-3 px-3">
                    <strong class="text-slate-900">${escHtml(s.name || s.business_name)}</strong><br>
                    ${typeBadge}
                </td>
                <td class="py-3 px-3">
                    <strong class="text-slate-900">${escHtml(s.user_name || 'Member')}</strong><br>
                    <span class="text-xs text-slate-500">${escHtml(s.user_email)}</span>
                </td>
                <td class="py-3 px-3 font-medium text-slate-700">${escHtml(s.region || 'Ghana')}</td>
                <td class="py-3 px-3">${certLink}</td>
                <td class="py-3 px-3">${approvalBadge}</td>
                <td class="py-3 px-3">${badgeBadge}</td>
                <td class="py-3 px-3 text-right">
                    <div class="inline-flex flex-wrap justify-end gap-1.5">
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

function toggleSelectAllSellers(isChecked) {
    document.querySelectorAll('.seller-row-chk').forEach(chk => {
        const sid = parseInt(chk.value);
        chk.checked = isChecked;
        if (isChecked) selectedSellerIds.add(sid);
        else selectedSellerIds.delete(sid);
    });
    updateSellerBatchUI();
}

function handleSellerRowSelect() {
    selectedSellerIds.clear();
    document.querySelectorAll('.seller-row-chk:checked').forEach(chk => selectedSellerIds.add(parseInt(chk.value)));
    updateSellerBatchUI();
}

function updateSellerBatchUI() {
    const bar = document.getElementById('seller-batch-bar');
    const countEl = document.getElementById('seller-selected-count');
    const masterChk = document.getElementById('seller-select-all');

    if (countEl) countEl.innerText = selectedSellerIds.size;
    if (bar) {
        if (selectedSellerIds.size > 0) bar.classList.remove('hidden');
        else bar.classList.add('hidden');
    }

    const totalVisible = document.querySelectorAll('.seller-row-chk').length;
    if (masterChk) {
        masterChk.checked = totalVisible > 0 && selectedSellerIds.size === totalVisible;
    }
}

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
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ seller_ids: Array.from(selectedSellerIds), action: action })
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
    } catch (err) {
        alert("Network error executing seller batch operation.");
    }
}

function findSellerById(sellerId) {
    return allSellersData.find(s => parseInt(s.id) === parseInt(sellerId));
}

function openSellerDocById(sellerId) {
    const s = findSellerById(sellerId);
    if (s && s.business_certificate) {
        openAdminDocument(s.business_certificate, `${s.business_name || s.name || 'Seller'} Certificate`);
    }
}

function approveSellerById(sellerId) {
    const s = findSellerById(sellerId);
    approveSeller(sellerId, s ? (s.business_name || s.name) : `Seller #${sellerId}`);
}

function rejectSellerById(sellerId) {
    const s = findSellerById(sellerId);
    rejectSeller(sellerId, s ? (s.business_name || s.name) : `Seller #${sellerId}`);
}

function declineSellerById(sellerId) {
    const s = findSellerById(sellerId);
    declineSeller(sellerId, s ? (s.business_name || s.name) : `Seller #${sellerId}`);
}

async function declineSeller(sellerId, name) {
    const token = localStorage.getItem('kfarmer_access');
    const reason = prompt(`Decline shop/seller application for '${name}'?\n\nOptional: Enter a reason to send to the applicant (or leave blank):`);
    if (reason === null) return;
    try {
        const res = await fetch(`/api/admin/sellers/${sellerId}/decline`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: reason.trim() })
        });
        const data = await res.json();
        if (res.ok) {
            alert(data.message);
            loadAdminSellers();
            loadAdminUsers();
        } else {
            alert(data.error || 'Failed to decline seller application.');
        }
    } catch (e) { alert("Network error."); }
}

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

// Fetch reported moderation flags & populate both Moderation Flags + Reported Accounts tables
async function loadAdminFlags() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const res = await fetch('/api/admin/flags', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await res.json();
        allFlagsData = Array.isArray(data) ? data : [];
        const sideFlags = document.getElementById('side-stat-open-flags');
        if (sideFlags) sideFlags.innerText = allFlagsData.filter(f => !f.resolved).length;
        const flagsTbody = document.getElementById('flags-table-body');
        const accountsTbody = document.getElementById('reported-accounts-body');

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

        if (flagsTbody) {
            flagsTbody.innerHTML = '';
            if (!Array.isArray(data) || data.length === 0) {
                flagsTbody.innerHTML = '<tr><td colspan="7" class="py-8 text-center text-slate-400">No reports or flags pending review.</td></tr>';
            } else {
                data.forEach(f => {
                    const statusBadge = f.resolved
                        ? '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Resolved</span>'
                        : '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-amber-100 text-amber-800">Pending</span>';
                    const msgReporterBtn = f.reporter_id
                        ? `<button type="button" onclick="messageFlagReporterById(${f.id})" class="${TW_BTN_CHAT_REPORTER}" title="Message & ask the reporter for details or evidence">Chat Reporter</button>`
                        : '';
                    const msgTargetBtn = f.target_user_id
                        ? `<button type="button" onclick="messageFlagTargetById(${f.id})" class="${TW_BTN_CHAT_REPORTED}" title="Message the reported account for clarification">Chat Reported</button>`
                        : '';
                    const resolveBtn = f.resolved ? '' : `<button type="button" onclick="resolveFlag(${f.id})" class="${TW_BTN_PRIMARY}">Mark Resolved</button>`;
                    const catLabel = f.category_label || categoryLabels[f.category] || f.category || 'General Flag';
                    const evidenceLink = f.evidence_file
                        ? `<button type="button" onclick="openFlagDocById(${f.id})" class="${TW_BTN_OUTLINE}">View Doc</button>`
                        : '<span class="text-xs text-slate-400">None</span>';

                    flagsTbody.innerHTML += `
                        <tr class="hover:bg-slate-50/80 transition-colors">
                            <td class="py-3 px-3 font-semibold text-slate-700">#${f.id}</td>
                            <td class="py-3 px-3">
                                <span class="inline-block px-2 py-0.5 rounded-full text-xs font-bold bg-slate-100 text-slate-700">${escHtml((f.target || '').toUpperCase())}</span>
                                <div class="text-xs text-slate-800 mt-0.5 font-semibold">${escHtml(f.target_name || '')}</div>
                                <div class="text-xs text-slate-400">By: ${escHtml(f.reporter_name || 'Member')}</div>
                            </td>
                            <td class="py-3 px-3 font-bold text-slate-800">${escHtml(catLabel)}</td>
                            <td class="py-3 px-3 max-w-xs text-slate-600">${escHtml(f.reason || '')}</td>
                            <td class="py-3 px-3">${evidenceLink}</td>
                            <td class="py-3 px-3">${statusBadge}</td>
                            <td class="py-3 px-3 text-right">
                                <div class="inline-flex flex-wrap justify-end gap-1.5">
                                    ${msgReporterBtn}
                                    ${msgTargetBtn}
                                    ${resolveBtn}
                                </div>
                            </td>
                        </tr>
                    `;
                });
            }
        }

        if (accountsTbody) {
            accountsTbody.innerHTML = '';
            const accountReports = Array.isArray(data)
                ? data.filter(f => f.target === 'seller' || f.target === 'user')
                : [];

            if (accountReports.length === 0) {
                accountsTbody.innerHTML = '<tr><td colspan="6" class="py-8 text-center text-slate-400">No reported accounts at this time.</td></tr>';
            } else {
                accountReports.forEach(f => {
                    const statusBadge = f.resolved
                        ? '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Resolved</span>'
                        : '<span class="inline-block px-2.5 py-0.5 rounded-full text-xs font-bold bg-red-100 text-red-700">Open Report</span>';
                    const catLabel = f.category_label || categoryLabels[f.category] || f.category || 'Account Misconduct';
                    const evidenceBtn = f.evidence_file
                        ? `<button type="button" onclick="openFlagDocById(${f.id})" class="${TW_BTN_OUTLINE}">View Doc</button>`
                        : '<span class="text-xs text-slate-400">No Document</span>';

                    const msgReporterBtn = f.reporter_id
                        ? `<button type="button" onclick="messageFlagReporterById(${f.id})" class="${TW_BTN_CHAT_REPORTER}" title="Message & ask the reporter for details or evidence">Chat Reporter</button>`
                        : '';
                    const msgTargetBtn = f.target_user_id
                        ? `<button type="button" onclick="messageFlagTargetById(${f.id})" class="${TW_BTN_CHAT_REPORTED}" title="Message the reported account for clarification">Chat Reported</button>`
                        : '';
                    const suspendBtn = f.target_user_id
                        ? `<button type="button" onclick="toggleUserStatus(${f.target_user_id})" class="${TW_BTN_WARNING}">Suspend / Toggle</button>`
                        : '';
                    const resolveBtn = f.resolved
                        ? ''
                        : `<button type="button" onclick="resolveFlag(${f.id})" class="${TW_BTN_PRIMARY}">Resolve</button>`;

                    accountsTbody.innerHTML += `
                        <tr class="hover:bg-slate-50/80 transition-colors">
                            <td class="py-3 px-3">
                                <strong class="text-slate-900">${escHtml(f.target_name || ('Account #' + f.target_id))}</strong><br>
                                <span class="text-xs text-slate-500">${escHtml(f.target_email || f.target.toUpperCase())}</span>
                            </td>
                            <td class="py-3 px-3">
                                <div class="text-slate-800 font-medium">${escHtml(f.reporter_name || 'Member')}</div>
                                <div class="text-xs text-slate-500">${escHtml(f.reporter_email || '')}</div>
                            </td>
                            <td class="py-3 px-3 max-w-sm">
                                <div class="font-bold text-slate-900 text-xs uppercase tracking-wide">${escHtml(catLabel)}</div>
                                <p class="text-slate-600 text-xs mt-1">${escHtml(f.reason || '')}</p>
                            </td>
                            <td class="py-3 px-3">${evidenceBtn}</td>
                            <td class="py-3 px-3">${statusBadge}</td>
                            <td class="py-3 px-3 text-right">
                                <div class="inline-flex flex-wrap justify-end gap-1.5">
                                    ${msgReporterBtn}
                                    ${msgTargetBtn}
                                    ${suspendBtn}
                                    ${resolveBtn}
                                </div>
                            </td>
                        </tr>
                    `;
                });
            }
        }
    } catch (e) { console.error(e); }
}

function openFlagDocById(flagId) {
    const f = allFlagsData.find(x => parseInt(x.id) === parseInt(flagId));
    if (f && f.evidence_file) {
        openAdminDocument(f.evidence_file, `Report #${f.id} Evidence (${f.target_name || 'Account'})`);
    }
}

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

async function loadSupportTickets() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    try {
        const response = await fetch('/api/admin/support', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await response.json();
        allTicketsData = Array.isArray(data) ? data : [];
        const sideTickets = document.getElementById('side-stat-open-tickets');
        if (sideTickets) sideTickets.innerText = allTicketsData.filter(t => !t.resolved).length;
        const box = document.getElementById('kf-support-box');
        box.innerHTML = '';

        if (allTicketsData.length === 0) {
            box.innerHTML = '<p class="text-sm text-slate-400">No support tickets pending.</p>';
            return;
        }

        allTicketsData.forEach(t => {
            box.innerHTML += `
                <div class="border border-slate-200 rounded-xl p-4 bg-slate-50/70 space-y-2">
                    <div class="flex flex-wrap items-center justify-between gap-2">
                        <h4 class="text-sm font-extrabold text-slate-900">${escHtml(t.subject)} <span class="font-normal text-slate-500 text-xs">(from: ${escHtml(t.email)})</span></h4>
                        ${t.resolved ? '<span class="px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Resolved</span>' : '<span class="px-2.5 py-0.5 rounded-full text-xs font-bold bg-amber-100 text-amber-800">Needs Reply</span>'}
                    </div>
                    <p class="text-sm text-slate-700 whitespace-pre-line">${escHtml(t.message)}</p>
                    ${t.resolved ? '' : `<button type="button" onclick="replyToTicketById(${t.id})" class="${TW_BTN_PRIMARY}">Reply to Ticket</button>`}
                </div>
            `;
        });
    } catch (err) { console.error(err); }
}

function replyToTicketById(ticketId) {
    const t = allTicketsData.find(x => parseInt(x.id) === parseInt(ticketId));
    if (!t) return;
    replyToTicket(t.id, t.email || '', t.subject || '');
}

function replyToTicket(ticketId, email, subject) {
    const modal = document.getElementById('kf-reply-modal');
    modal.classList.remove('hidden');
    modal.classList.add('flex');
    document.getElementById('reply-modal-info').innerText = `Replying to: ${email}\nSubject: ${subject}`;
    const btn = document.getElementById('reply-modal-btn');
    btn.onclick = async () => {
        const token = localStorage.getItem('kfarmer_access');
        const replyVal = document.getElementById('reply-modal-msg').value.trim();
        try {
            const response = await fetch(`/api/admin/support/${ticketId}/reply`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({ reply: replyVal, message: replyVal })
            });
            const data = await response.json();
            alert(data.message || data.error);
            closeReplyModal();
            loadSupportTickets();
        } catch (err) { alert("Network Error"); }
    };
}

function closeReplyModal() {
    const modal = document.getElementById('kf-reply-modal');
    modal.classList.add('hidden');
    modal.classList.remove('flex');
    document.getElementById('reply-modal-msg').value = '';
}

async function adminLogout() {
    const token = localStorage.getItem('kfarmer_access');
    if (token) {
        try {
            await fetch('/api/logout', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}` }
            });
        } catch (e) {}
    }
    localStorage.removeItem('kfarmer_access');
    localStorage.removeItem('kfarmer_refresh');
    window.location.href = '/login';
}

async function loadAdminDisputes() {
    const token = localStorage.getItem('kfarmer_access');
    const listEl = document.getElementById('admin-disputes-list');
    if (!token || !listEl) return;
    try {
        const res = await fetch('/api/admin/disputes', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        const disputes = data.disputes || [];
        if (disputes.length === 0) {
            listEl.innerHTML = '<p class="text-sm text-slate-400 py-6 text-center">No escrow disputes on record.</p>';
            return;
        }
        listEl.innerHTML = '';
        disputes.forEach((d) => {
            const card = document.createElement('div');
            card.className = 'border border-slate-200 rounded-xl p-4 bg-slate-50/70 space-y-2.5';
            const badgeCls = d.status === 'open'
                ? 'bg-amber-100 text-amber-800'
                : (d.status === 'resolved_refund' ? 'bg-red-100 text-red-700' : 'bg-emerald-100 text-emerald-700');
            const controlsHtml = d.status === 'open'
                ? `
                    <div class="pt-2 flex flex-col sm:flex-row gap-2 items-stretch sm:items-center">
                        <input type="text" id="dispute-note-${d.id}" placeholder="Optional Admin resolution note..." class="flex-1 px-3 py-1.5 text-xs border border-slate-300 rounded-lg bg-white">
                        <button type="button" onclick="resolveAdminDispute(${d.id}, 'refund_buyer')" class="${TW_BTN_DANGER}">Refund Buyer</button>
                        <button type="button" onclick="resolveAdminDispute(${d.id}, 'release_seller')" class="${TW_BTN_SUCCESS}">Release to Seller</button>
                    </div>
                `
                : `<p class="text-xs text-slate-600"><strong>Resolution Note:</strong> ${escHtml(d.admin_note || 'Settled by Admin')}</p>`;

            card.innerHTML = `
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <span class="text-sm font-extrabold text-slate-900">${escHtml(d.order_code)} &bull; ${escHtml(d.product_name)}</span>
                        <span class="ml-2 text-xs font-bold text-emerald-800">GH₵ ${Number(d.total_ghs || 0).toFixed(2)}</span>
                    </div>
                    <span class="px-2.5 py-0.5 rounded-full text-xs font-bold uppercase ${badgeCls}">${escHtml(d.status)}</span>
                </div>
                <div class="text-xs text-slate-600 grid grid-cols-1 sm:grid-cols-3 gap-1">
                    <div><strong>Buyer:</strong> ${escHtml(d.buyer_name)}</div>
                    <div><strong>Seller:</strong> ${escHtml(d.seller_name)}</div>
                    <div><strong>Opened By:</strong> ${escHtml(d.opened_by)}</div>
                </div>
                <div class="text-xs text-slate-800 bg-white border border-slate-200 rounded-lg p-2.5">
                    <strong>Reason:</strong> ${escHtml(d.reason)}
                    ${d.details ? `<p class="mt-1 text-slate-600">${escHtml(d.details)}</p>` : ''}
                </div>
                ${controlsHtml}
            `;
            listEl.appendChild(card);
        });
    } catch (e) {
        listEl.innerHTML = '<p class="text-sm text-red-600 py-6 text-center">Failed to load escrow disputes.</p>';
    }
}

async function resolveAdminDispute(disputeId, decision) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    const label = decision === 'refund_buyer'
        ? 'refund full escrow funds to the buyer wallet and cancel this order'
        : 'release full escrow funds to the seller wallet and complete this order';
    if (!confirm(`Confirm decision: ${label}?`)) return;
    const noteEl = document.getElementById(`dispute-note-${disputeId}`);
    const adminNote = noteEl ? noteEl.value.trim() : '';

    try {
        const res = await fetch(`/api/admin/disputes/${disputeId}/resolve`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ decision, admin_note: adminNote })
        });
        const data = await res.json();
        alert(data.message || data.error);
        if (res.ok) {
            loadAdminDisputes();
            loadAdminPulse();
        }
    } catch (e) {
        alert('Network error resolving dispute.');
    }
}

async function loadAdminPriceAlerts() {
    const token = localStorage.getItem('kfarmer_access');
    const listEl = document.getElementById('admin-price-alerts-list');
    if (!token || !listEl) return;
    try {
        const res = await fetch('/api/admin/price-movements', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const data = await res.json();
        const alerts = data.alerts || [];
        if (alerts.length === 0) {
            listEl.innerHTML = '<p class="text-sm text-slate-400 py-6 text-center">No buyer or seller price reports submitted yet.</p>';
            return;
        }
        listEl.innerHTML = '';
        alerts.forEach((a) => {
            const card = document.createElement('div');
            card.className = 'border border-slate-200 rounded-xl p-4 bg-slate-50/70 space-y-2.5';
            const badgeCls = a.status === 'pending'
                ? 'bg-amber-100 text-amber-800'
                : (a.status === 'approved' ? 'bg-emerald-100 text-emerald-700' : 'bg-red-100 text-red-700');
            const dirLabel = a.direction === 'drop' ? 'PRICE DROP ↓' : 'PRICE INCREMENT ↑';
            const dirCls = a.direction === 'drop' ? 'text-emerald-700' : 'text-red-700';
            const sign = a.percent_change > 0 ? '+' : '';
            const controlsHtml = a.status === 'pending'
                ? `
                    <div class="pt-2 space-y-2">
                        <label class="inline-flex items-center gap-2 text-xs font-semibold text-slate-700 cursor-pointer">
                            <input type="checkbox" id="pa-broadcast-${a.id}" checked class="w-4 h-4 accent-emerald-700">
                            <span>Also show on Live Alerts ticker for ${escHtml(a.region)} Region</span>
                        </label>
                        <div class="flex flex-col sm:flex-row gap-2 items-stretch sm:items-center">
                            <input type="text" id="pa-note-${a.id}" placeholder="Optional Admin note..." class="flex-1 px-3 py-1.5 text-xs border border-slate-300 rounded-lg bg-white">
                            <button type="button" onclick="reviewAdminPriceAlert(${a.id}, 'approve')" class="${TW_BTN_SUCCESS}">Approve &amp; Publish</button>
                            <button type="button" onclick="reviewAdminPriceAlert(${a.id}, 'reject')" class="${TW_BTN_DANGER}">Reject</button>
                        </div>
                    </div>
                `
                : `<p class="text-xs text-slate-600"><strong>Status:</strong> ${escHtml(a.status)}${a.broadcast_announcement_id ? ' &bull; Broadcast on Live Ticker' : ''}${a.admin_note ? ` &bull; Note: ${escHtml(a.admin_note)}` : ''}</p>`;

            card.innerHTML = `
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex flex-wrap items-center gap-2">
                        <span class="text-sm font-extrabold text-slate-900">${escHtml(a.commodity)} (${escHtml(a.variety)})</span>
                        <span class="text-xs font-extrabold ${dirCls}">${dirLabel} ${sign}${Number(a.percent_change).toFixed(1)}%</span>
                    </div>
                    <span class="px-2.5 py-0.5 rounded-full text-xs font-bold uppercase ${badgeCls}">${escHtml(a.status)}</span>
                </div>
                <div class="text-xs text-slate-600 grid grid-cols-1 sm:grid-cols-3 gap-1">
                    <div><strong>Region:</strong> ${escHtml(a.region)}</div>
                    <div><strong>Unit:</strong> ${escHtml(a.unit_label)}</div>
                    <div><strong>Reporter:</strong> ${escHtml(a.submitted_by)} (${escHtml(a.submitter_role)})</div>
                </div>
                <div class="text-xs text-slate-800 bg-white border border-slate-200 rounded-lg p-2.5">
                    <strong>Reported Price Shift:</strong> GH₵ ${Number(a.previous_price_ghs).toFixed(2)} &rarr; GH₵ ${Number(a.new_price_ghs).toFixed(2)}
                    ${a.market_note ? `<p class="mt-1 text-slate-600">${escHtml(a.market_note)}</p>` : ''}
                </div>
                ${controlsHtml}
            `;
            listEl.appendChild(card);
        });
    } catch (e) {
        listEl.innerHTML = '<p class="text-sm text-red-600 py-6 text-center">Failed to load price reports.</p>';
    }
}

async function reviewAdminPriceAlert(alertId, decision) {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    const noteEl = document.getElementById(`pa-note-${alertId}`);
    const bcEl = document.getElementById(`pa-broadcast-${alertId}`);
    const adminNote = noteEl ? noteEl.value.trim() : '';
    const broadcastTicker = bcEl ? !!bcEl.checked : false;

    try {
        const res = await fetch(`/api/admin/price-movements/${alertId}/review`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({
                decision: decision,
                admin_note: adminNote,
                broadcast_ticker: broadcastTicker
            })
        });
        const data = await res.json();
        alert(data.message || data.error);
        if (res.ok) {
            loadAdminPriceAlerts();
            loadAdminPulse();
        }
    } catch (e) {
        alert('Network error reviewing price report.');
    }
}
