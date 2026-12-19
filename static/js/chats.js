/* ==========================================================================
   chats.js - Single-Interface Live Negotiation & Messaging Engine
   ========================================================================== */

const token = localStorage.getItem('kfarmer_access');
let socket = null;
let currentThreadId = null;
let currentPartnerUserId = null;
let currentPartnerName = '';
let currentPartnerOnline = false;
let currentPartnerLastSeen = null;
let currentPartnerAvatarUrl = null;
let currentBlockedByMe = false;
let currentBlockedByPartner = false;
let currentProductId = null;
let currentThreadIsSeller = false;
let currentThreadBuyerId = null;
let currentProductIsActive = false;
let currentProductName = '';
let myUserId = null;
let allThreadsData = [];
let allAdminNotices = [];
let viewingAdminNotices = false;
let typingTimeout = null;
let partnerTypingFallbackTimer = null;
let isCurrentlyTyping = false;
let voiceRecorder = null;
let voiceChunks = [];
let voiceStream = null;
let voiceTimerInterval = null;
let voiceSeconds = 0;
let cancelVoiceFlag = false;
let lastLoadedMessageId = 0;
let chatPollTimer = null;

if (!token) {
    window.location.href = '/login';
} else {
    try {
        const base64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
        const payload = JSON.parse(window.atob(base64));
        myUserId = parseInt(payload.sub);
    } catch (e) {}
}

document.addEventListener('DOMContentLoaded', initChat);

function escChatHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Convert ISO UTC timestamps to human relative labels ("Just now", "5 mins ago", etc.)
function formatRelativeTime(isoStr) {
    if (!isoStr) return '';
    let normalized = String(isoStr).trim();
    if (!normalized.endsWith('Z') && !normalized.includes('+')) {
        normalized += 'Z';
    }
    const ts = new Date(normalized).getTime();
    if (isNaN(ts)) return '';

    const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diffSec < 60) return 'Just now';
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin === 1) return '1 min ago';
    if (diffMin < 60) return `${diffMin} mins ago`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr === 1) return '1 hr ago';
    if (diffHr < 24) return `${diffHr} hrs ago`;
    const diffDay = Math.floor(diffHr / 24);
    if (diffDay === 1) return '1 day ago';
    if (diffDay < 30) return `${diffDay} days ago`;
    return new Date(ts).toLocaleDateString();
}

function refreshRelativeTimestamps() {
    document.querySelectorAll('[data-ts]').forEach(el => {
        const ts = el.getAttribute('data-ts');
        if (ts) {
            const prefix = el.getAttribute('data-ts-prefix') || '';
            el.innerText = prefix + formatRelativeTime(ts);
        }
    });
}

function handleIncomingRestMessage(data) {
    const msgThreadId = parseInt(data.thread_id || currentThreadId);
    const senderId = parseInt(data.sender_id);
    const msgId = parseInt(data.id || 0);
    if (msgId && msgId > lastLoadedMessageId) {
        lastLoadedMessageId = msgId;
    }
    const isCurrentThread = msgThreadId === parseInt(currentThreadId);
    if (isCurrentThread) {
        if (msgId && document.querySelector(`[data-msg-id="${msgId}"]`)) {
            return;
        }
        const emptyBox = document.querySelector('.chat-empty-convo');
        if (emptyBox) emptyBox.remove();
        if (senderId !== myUserId) {
            hidePartnerTyping();
            markThreadAsRead(msgThreadId);
        }
        appendMessage(
            data.message,
            senderId === myUserId,
            data.created_at,
            data.image_url,
            data.attachment_type,
            data.attachment_url,
            data.attachment_name,
            data.id,
            !!data.deleted_for_everyone
        );
    }

    const match = allThreadsData.find(t => parseInt(t.thread_id) === msgThreadId);
    if (match) {
        const attLabels = { audio: '[Voice Note]', video: '[Video]', file: '[Document]', image: '[Photo]' };
        match.last_message = data.message || (data.attachment_url || data.image_url ? (attLabels[data.attachment_type] || '[Photo]') : '');
        match.last_message_at = data.created_at || new Date().toISOString();
        if (!isCurrentThread && senderId !== myUserId) {
            match.unread_count = (parseInt(match.unread_count) || 0) + 1;
        } else if (isCurrentThread) {
            match.unread_count = 0;
        }
        renderThreadList();
        syncGlobalUnreadDot();
    }
}

async function pollCurrentThreadMessages() {
    if (!currentThreadId || viewingAdminNotices) return;
    try {
        const qs = lastLoadedMessageId > 0 ? `?after_id=${lastLoadedMessageId}` : '';
        const res = await fetch(`/api/chat/messages/${currentThreadId}${qs}`, {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        if (!res.ok) return;
        const list = await res.json();
        if (Array.isArray(list)) {
            list.forEach(m => {
                m.thread_id = currentThreadId;
                handleIncomingRestMessage(m);
            });
        }
    } catch (e) {}
}

function ensureSocket() {
    return null;
}

async function initChat() {
    setInterval(refreshRelativeTimestamps, 30000);
    if (chatPollTimer) clearInterval(chatPollTimer);
    chatPollTimer = setInterval(pollCurrentThreadMessages, 3500);

    const searchInput = document.getElementById('chat-search-input');
    if (searchInput) {
        searchInput.addEventListener('input', renderThreadList);
    }

    const input = document.getElementById('chat-msg-input');
    if (input) {
        input.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') sendMessage();
        });
        input.addEventListener('input', handleTypingInput);
    }

    const fileInput = document.getElementById('chat-file-input');
    if (fileInput) {
        fileInput.addEventListener('change', handleChatFileSelected);
    }

    const urlParams = new URLSearchParams(window.location.search);
    const threadIdParam = urlParams.get('thread_id');
    const productIdParam = urlParams.get('product_id');

    await loadThreads();

    if (threadIdParam) {
        joinThread(parseInt(threadIdParam));
    } else if (productIdParam) {
        initiateProductChat(parseInt(productIdParam));
    } else {
        showThreadList();
    }
}

function showThreadList() {
    document.getElementById('chat-list-view').classList.remove('hidden');
    document.getElementById('chat-thread-view').classList.add('hidden');
}

function showActiveThread() {
    document.getElementById('chat-list-view').classList.add('hidden');
    document.getElementById('chat-thread-view').classList.remove('hidden');
}

function backToThreadList() {
    const msgInput = document.getElementById('chat-msg-input');
    if (msgInput && typeof msgInput.blur === 'function') msgInput.blur();
    cancelVoiceRecording();
    stopTypingSignal();
    hidePartnerTyping();
    const photoBtn = document.getElementById('chat-photo-btn');
    const voiceBtn = document.getElementById('chat-voice-btn');
    const blockedBanner = document.getElementById('chat-blocked-banner');
    if (photoBtn) photoBtn.disabled = true;
    if (voiceBtn) voiceBtn.disabled = true;
    if (blockedBanner) blockedBanner.classList.add('hidden');
    currentThreadId = null;
    currentPartnerUserId = null;
    currentPartnerName = '';
    currentPartnerAvatarUrl = null;
    currentBlockedByMe = false;
    currentBlockedByPartner = false;
    currentProductId = null;
    currentThreadIsSeller = false;
    currentThreadBuyerId = null;
    currentProductIsActive = false;
    currentProductName = '';
    viewingAdminNotices = false;
    const soldBtn = document.getElementById('pinned-mark-sold-btn');
    if (soldBtn) soldBtn.classList.add('hidden');
    showThreadList();
    loadThreads();
}

function hidePartnerTyping() {
    if (partnerTypingFallbackTimer) {
        clearTimeout(partnerTypingFallbackTimer);
        partnerTypingFallbackTimer = null;
    }
    const el = document.getElementById('chat-typing-indicator');
    if (el) {
        el.classList.add('hidden');
        el.innerText = '';
    }
}

function handleTypingInput() {
    isCurrentlyTyping = true;
}

function stopTypingSignal() {
    if (typingTimeout) {
        clearTimeout(typingTimeout);
        typingTimeout = null;
    }
    isCurrentlyTyping = false;
}

function syncGlobalUnreadDot() {
    const dot = document.getElementById('kf-chat-unread');
    if (!dot) return;
    const threadUnread = allThreadsData.reduce((sum, t) => sum + (parseInt(t.unread_count) || 0), 0);
    const adminUnread = (allAdminNotices || []).filter(n => n.sender === 'admin' && !n.is_read).length;
    dot.hidden = (threadUnread + adminUnread) === 0;
}

function markAdminNoticesRead() {
    const hasUnread = (allAdminNotices || []).some(n => n.sender === 'admin' && !n.is_read);
    if (!hasUnread) return;
    allAdminNotices.forEach(n => {
        if (n.sender === 'admin') n.is_read = true;
    });
    try {
        sessionStorage.removeItem('kf_me_cache');
    } catch (e) {}
    renderThreadList();
    syncGlobalUnreadDot();
    fetch('/api/my-notices/read', {
        method: 'POST',
        headers: { 'Authorization': `Bearer ${token}` }
    }).catch(() => {});
}

async function markThreadAsRead(threadId) {
    if (!threadId) return;
    try {
        await fetch(`/api/chat/threads/${threadId}/read`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` }
        });
    } catch (e) {}
}

function dismissSafetyBanner() {
    const banner = document.getElementById('chat-safety-banner');
    if (banner) banner.classList.add('hidden');
    try {
        sessionStorage.setItem('kf_chat_safety_dismissed', '1');
    } catch (e) {}
}

function triggerChatPhotoUpload() {
    if (currentBlockedByMe || currentBlockedByPartner) return;
    const fileInput = document.getElementById('chat-file-input');
    if (fileInput && !fileInput.disabled) {
        fileInput.click();
    }
}

async function uploadAndEmitChatAttachment(fileObj, filenameHint) {
    const msgInput = document.getElementById('chat-msg-input');
    const formData = new FormData();
    formData.append('file', fileObj, filenameHint || fileObj.name || 'attachment');
    const res = await fetch('/api/chat/upload-file', {
        method: 'POST',
        headers: { 'Authorization': `Bearer ${token}` },
        body: formData
    });
    const data = await res.json();
    if (!res.ok) {
        if (typeof showKfToast === 'function') {
            showKfToast(data.error || 'Could not upload attachment.', 'error');
        }
        return false;
    }

    const caption = msgInput ? msgInput.value.trim() : '';
    stopTypingSignal();
    const sendRes = await fetch(`/api/chat/messages/${currentThreadId}/send`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({
            message: caption,
            image_filename: data.filename,
            attachment_type: data.attachment_type,
            attachment_name: data.attachment_name
        })
    });
    const sentData = await sendRes.json();
    if (sendRes.ok) {
        handleIncomingRestMessage(sentData);
        if (msgInput) msgInput.value = '';
        return true;
    }
    if (typeof showKfToast === 'function') {
        showKfToast(sentData.error || 'Could not send attachment.', 'error');
    }
    return false;
}

async function handleChatFileSelected(e) {
    const file = e.target.files && e.target.files[0];
    if (!file || !currentThreadId) return;

    const photoBtn = document.getElementById('chat-photo-btn');
    if (photoBtn) photoBtn.disabled = true;

    try {
        await uploadAndEmitChatAttachment(file, file.name);
    } catch (err) {
        if (typeof showKfToast === 'function') {
            showKfToast('Error uploading attachment.', 'error');
        }
    } finally {
        e.target.value = '';
        if (photoBtn && currentThreadId) photoBtn.disabled = false;
    }
}

function formatVoiceSeconds(sec) {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}:${String(s).padStart(2, '0')}`;
}

async function toggleVoiceRecording() {
    if (voiceRecorder && voiceRecorder.state === 'recording') {
        stopAndSendVoiceNote();
        return;
    }
    if (!currentThreadId || currentBlockedByMe || currentBlockedByPartner) return;
    if (!navigator.mediaDevices || typeof MediaRecorder === 'undefined') {
        if (typeof showKfToast === 'function') {
            showKfToast('Voice recording is not supported in this browser.', 'error');
        }
        return;
    }

    try {
        voiceStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        voiceChunks = [];
        cancelVoiceFlag = false;
        voiceSeconds = 0;

        const preferredMime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
            ? 'audio/webm;codecs=opus'
            : (MediaRecorder.isTypeSupported('audio/mp4') ? 'audio/mp4' : '');
        voiceRecorder = preferredMime ? new MediaRecorder(voiceStream, { mimeType: preferredMime }) : new MediaRecorder(voiceStream);

        voiceRecorder.ondataavailable = (ev) => {
            if (ev.data && ev.data.size > 0) voiceChunks.push(ev.data);
        };

        voiceRecorder.onstop = async () => {
            if (voiceTimerInterval) {
                clearInterval(voiceTimerInterval);
                voiceTimerInterval = null;
            }
            const recBar = document.getElementById('chat-recording-bar');
            if (recBar) recBar.classList.add('hidden');
            if (voiceStream) {
                voiceStream.getTracks().forEach(tr => tr.stop());
                voiceStream = null;
            }
            if (cancelVoiceFlag || voiceChunks.length === 0 || !currentThreadId) {
                voiceChunks = [];
                return;
            }
            const mime = (voiceRecorder && voiceRecorder.mimeType) || 'audio/webm';
            const ext = mime.includes('mp4') ? 'm4a' : 'webm';
            const blob = new Blob(voiceChunks, { type: mime });
            voiceChunks = [];
            await uploadAndEmitChatAttachment(blob, `voice_note.${ext}`);
        };

        voiceRecorder.start();
        const recBar = document.getElementById('chat-recording-bar');
        const timerEl = document.getElementById('chat-recording-timer');
        if (recBar) recBar.classList.remove('hidden');
        if (timerEl) timerEl.innerText = 'Recording voice note... 0:00';

        voiceTimerInterval = setInterval(() => {
            voiceSeconds += 1;
            if (timerEl) timerEl.innerText = `Recording voice note... ${formatVoiceSeconds(voiceSeconds)}`;
            if (voiceSeconds >= 60) {
                stopAndSendVoiceNote();
            }
        }, 1000);
    } catch (err) {
        if (typeof showKfToast === 'function') {
            showKfToast('Microphone permission denied or unavailable.', 'error');
        }
    }
}

function stopAndSendVoiceNote() {
    cancelVoiceFlag = false;
    if (voiceRecorder && voiceRecorder.state === 'recording') {
        voiceRecorder.stop();
    }
}

function cancelVoiceRecording() {
    cancelVoiceFlag = true;
    if (voiceTimerInterval) {
        clearInterval(voiceTimerInterval);
        voiceTimerInterval = null;
    }
    const recBar = document.getElementById('chat-recording-bar');
    if (recBar) recBar.classList.add('hidden');
    if (voiceRecorder && voiceRecorder.state === 'recording') {
        voiceRecorder.stop();
    } else if (voiceStream) {
        voiceStream.getTracks().forEach(tr => tr.stop());
        voiceStream = null;
    }
}

function applyChatBlockState(blockedByMe, blockedByPartner) {
    currentBlockedByMe = !!blockedByMe;
    currentBlockedByPartner = !!blockedByPartner;

    const actionsEl = document.getElementById('chat-header-actions');
    if (actionsEl && currentPartnerUserId) {
        actionsEl.innerHTML = '';
        const reportBtn = document.createElement('button');
        reportBtn.type = 'button';
        reportBtn.className = 'chat-header-action-btn';
        reportBtn.innerText = 'Report';
        reportBtn.onclick = () => {
            if (typeof openReportModal === 'function') {
                openReportModal('user', currentPartnerUserId, currentPartnerName);
            }
        };
        actionsEl.appendChild(reportBtn);

        const blockToggleBtn = document.createElement('button');
        blockToggleBtn.type = 'button';
        if (currentBlockedByMe) {
            blockToggleBtn.className = 'chat-header-action-btn unblock';
            blockToggleBtn.innerText = 'Unblock';
            blockToggleBtn.onclick = unblockChatPartner;
        } else {
            blockToggleBtn.className = 'chat-header-action-btn danger';
            blockToggleBtn.innerText = 'Block';
            blockToggleBtn.onclick = blockChatPartner;
        }
        actionsEl.appendChild(blockToggleBtn);
    }

    const input = document.getElementById('chat-msg-input');
    const sendBtn = document.getElementById('chat-send-btn');
    const photoBtn = document.getElementById('chat-photo-btn');
    const voiceBtn = document.getElementById('chat-voice-btn');
    const quickChips = document.getElementById('chat-quick-chips');
    const blockedBanner = document.getElementById('chat-blocked-banner');
    const blockedText = document.getElementById('chat-blocked-text');
    const unblockInlineBtn = document.getElementById('chat-unblock-inline-btn');

    if (currentBlockedByMe) {
        cancelVoiceRecording();
        stopTypingSignal();
        if (blockedBanner) blockedBanner.classList.remove('hidden');
        if (blockedText) blockedText.innerText = 'You blocked this user. Unblock them to resume messaging.';
        if (unblockInlineBtn) unblockInlineBtn.classList.remove('hidden');
        if (quickChips) quickChips.classList.add('hidden');
        if (input) {
            input.disabled = true;
            input.placeholder = 'Unblock this user to send messages...';
        }
        if (sendBtn) sendBtn.disabled = true;
        if (photoBtn) photoBtn.disabled = true;
        if (voiceBtn) voiceBtn.disabled = true;
    } else if (currentBlockedByPartner) {
        cancelVoiceRecording();
        stopTypingSignal();
        if (blockedBanner) blockedBanner.classList.remove('hidden');
        if (blockedText) blockedText.innerText = 'You cannot send messages to this user right now.';
        if (unblockInlineBtn) unblockInlineBtn.classList.add('hidden');
        if (quickChips) quickChips.classList.add('hidden');
        if (input) {
            input.disabled = true;
            input.placeholder = 'Messaging is currently unavailable';
        }
        if (sendBtn) sendBtn.disabled = true;
        if (photoBtn) photoBtn.disabled = true;
        if (voiceBtn) voiceBtn.disabled = true;
    } else {
        if (blockedBanner) blockedBanner.classList.add('hidden');
        if (unblockInlineBtn) unblockInlineBtn.classList.add('hidden');
        if (quickChips) quickChips.classList.remove('hidden');
        if (input) {
            input.disabled = false;
            input.placeholder = 'Write a message...';
        }
        if (sendBtn) sendBtn.disabled = false;
        if (photoBtn) photoBtn.disabled = false;
        if (voiceBtn) voiceBtn.disabled = false;
    }
}

async function blockChatPartner() {
    if (!currentPartnerUserId) return;
    const label = currentPartnerName || 'this user';
    if (!confirm(`Block ${label}? You will stop interacting with them.`)) return;

    try {
        const res = await fetch('/api/block', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ user_id: currentPartnerUserId })
        });
        const data = await res.json();
        if (res.ok) {
            applyChatBlockState(true, currentBlockedByPartner);
            const match = allThreadsData.find(t => parseInt(t.thread_id) === parseInt(currentThreadId));
            if (match) {
                match.blocked_by_me = true;
                match.is_blocked = true;
                renderThreadList();
            }
            if (typeof showKfToast === 'function') {
                showKfToast(`${label} has been blocked. You can unblock them anytime.`, 'success');
            }
        } else if (typeof showKfToast === 'function') {
            showKfToast(data.error || 'Could not block user.', 'error');
        }
    } catch (err) {
        if (typeof showKfToast === 'function') {
            showKfToast('Network error blocking user.', 'error');
        }
    }
}

async function unblockChatPartner() {
    if (!currentPartnerUserId) return;
    const label = currentPartnerName || 'this user';
    if (!confirm(`Unblock ${label}? You will be able to message each other again.`)) return;

    try {
        const res = await fetch('/api/unblock', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ user_id: currentPartnerUserId })
        });
        const data = await res.json();
        if (res.ok) {
            if (typeof showKfToast === 'function') {
                showKfToast(`${label} has been unblocked.`, 'success');
            }
            if (currentThreadId) {
                try {
                    const threadRes = await fetch(`/api/chat/thread/${currentThreadId}`, {
                        headers: { 'Authorization': `Bearer ${token}` }
                    });
                    if (threadRes.ok) {
                        const td = await threadRes.json();
                        applyChatBlockState(!!td.blocked_by_me, !!td.blocked_by_partner);
                    } else {
                        applyChatBlockState(false, currentBlockedByPartner);
                    }
                } catch (e) {
                    applyChatBlockState(false, currentBlockedByPartner);
                }
            } else {
                applyChatBlockState(false, currentBlockedByPartner);
            }
            loadThreads();
        } else if (typeof showKfToast === 'function') {
            showKfToast(data.error || 'Could not unblock user.', 'error');
        }
    } catch (err) {
        if (typeof showKfToast === 'function') {
            showKfToast('Network error unblocking user.', 'error');
        }
    }
}

async function initiateProductChat(productId) {
    try {
        const res = await fetch('/api/chat/thread', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ product_id: productId })
        });
        const data = await res.json();
        if (res.ok) {
            await loadThreads();
            joinThread(data.thread_id);
        } else if (typeof showKfToast === 'function') {
            showKfToast(data.error || 'Could not start chat.', 'error');
        }
    } catch (e) {
        console.error('Failed to initiate product chat', e);
    }
}

async function loadThreads() {
    const list = document.getElementById('thread-list');
    try {
        const [threadsRes, noticesRes] = await Promise.all([
            fetch('/api/chat/threads', { headers: { 'Authorization': `Bearer ${token}` } }),
            fetch('/api/my-notices', { headers: { 'Authorization': `Bearer ${token}` } }).catch(() => null),
        ]);
        const threads = threadsRes.ok ? await threadsRes.json() : [];
        const notices = (noticesRes && noticesRes.ok) ? await noticesRes.json() : [];
        allThreadsData = Array.isArray(threads) ? threads : [];
        allAdminNotices = Array.isArray(notices) ? notices : [];
        if (viewingAdminNotices) {
            markAdminNoticesRead();
        }
        renderThreadList();
        syncGlobalUnreadDot();
    } catch (e) {
        if (list) {
            list.innerHTML = '<p class="chat-placeholder-error">Error loading conversations.</p>';
        }
    }
}

function openAdminNoticesThread() {
    stopTypingSignal();
    hidePartnerTyping();
    cancelVoiceRecording();
    viewingAdminNotices = true;
    markAdminNoticesRead();
    currentThreadId = null;
    currentPartnerUserId = null;
    currentPartnerName = 'KFarmer Administration';
    currentPartnerAvatarUrl = null;
    currentBlockedByMe = false;
    currentBlockedByPartner = false;
    currentProductId = null;
    currentThreadIsSeller = false;
    currentThreadBuyerId = null;
    currentProductIsActive = false;
    currentProductName = '';

    showActiveThread();

    const titleEl = document.getElementById('chat-header-title');
    const avatarEl = document.getElementById('chat-header-avatar');
    const dotEl = document.getElementById('chat-header-dot');
    const statusEl = document.getElementById('chat-header-status');
    const actionsEl = document.getElementById('chat-header-actions');
    const pinnedEl = document.getElementById('pinned-product-banner');
    const safetyEl = document.getElementById('chat-safety-banner');
    const blockedEl = document.getElementById('chat-blocked-banner');
    const quickChips = document.getElementById('chat-quick-chips');
    const input = document.getElementById('chat-msg-input');
    const sendBtn = document.getElementById('chat-send-btn');
    const photoBtn = document.getElementById('chat-photo-btn');
    const voiceBtn = document.getElementById('chat-voice-btn');

    if (titleEl) {
        titleEl.innerText = 'KFarmer Administration';
        titleEl.classList.remove('clickable');
        titleEl.removeAttribute('title');
        titleEl.onclick = null;
    }
    if (avatarEl) {
        avatarEl.innerText = 'KF';
        avatarEl.classList.remove('clickable');
        avatarEl.onclick = null;
        avatarEl.removeAttribute('title');
    }
    if (dotEl) {
        dotEl.classList.remove('offline');
        dotEl.classList.add('online');
    }
    if (statusEl) {
        statusEl.classList.add('online');
        statusEl.removeAttribute('data-ts');
        statusEl.removeAttribute('data-ts-prefix');
        statusEl.innerText = 'Official Messages & Support Replies';
    }
    if (pinnedEl) pinnedEl.classList.add('hidden');
    if (safetyEl) safetyEl.classList.add('hidden');
    if (blockedEl) blockedEl.classList.add('hidden');
    if (quickChips) quickChips.classList.add('hidden');

    if (input) {
        input.disabled = false;
        input.value = '';
        input.placeholder = 'Reply directly to KFarmer Administration...';
    }
    if (sendBtn) sendBtn.disabled = false;
    if (photoBtn) photoBtn.disabled = true;
    if (voiceBtn) voiceBtn.disabled = true;

    if (actionsEl) {
        actionsEl.innerHTML = '';
        const supportBtn = document.createElement('button');
        supportBtn.type = 'button';
        supportBtn.className = 'chat-header-action-btn unblock';
        supportBtn.innerText = 'Contact Support';
        supportBtn.onclick = () => {
            if (typeof openSupportModal === 'function') openSupportModal();
            else window.location.href = '/settings?tab=support';
        };
        actionsEl.appendChild(supportBtn);
    }

    const box = document.getElementById('chat-history');
    if (!box) return;
    box.innerHTML = '';

    if (!allAdminNotices || allAdminNotices.length === 0) {
        box.innerHTML = `
            <div class="chat-empty-convo">
                <p>No administrative messages yet.</p>
                <p class="chat-empty-sub">Replies to your support tickets and account updates appear here.</p>
            </div>
        `;
        return;
    }

    const chronological = [...allAdminNotices].reverse();
    chronological.forEach(n => {
        const isUserReply = n.sender === 'user';
        const div = document.createElement('div');
        div.className = isUserReply ? 'msg-bubble msg-mine' : 'msg-bubble msg-admin-notice';

        if (!isUserReply && n.subject) {
            const subjEl = document.createElement('div');
            subjEl.className = 'msg-admin-subject';
            subjEl.innerText = n.subject;
            div.appendChild(subjEl);
        }

        const bodyEl = document.createElement('div');
        bodyEl.className = isUserReply ? 'msg-text' : 'msg-admin-body';
        bodyEl.innerText = n.message || '';
        div.appendChild(bodyEl);

        const timeEl = document.createElement('span');
        timeEl.className = 'msg-time';
        const tsIso = n.created_at || new Date().toISOString();
        timeEl.setAttribute('data-ts', tsIso);
        timeEl.innerText = formatRelativeTime(tsIso);
        div.appendChild(timeEl);

        box.appendChild(div);
    });
    box.scrollTop = box.scrollHeight;
}

function renderThreadList() {
    const list = document.getElementById('thread-list');
    if (!list) return;

    const q = (document.getElementById('chat-search-input')?.value || '').toLowerCase().trim();
    const filtered = allThreadsData.filter(t => {
        if (!q) return true;
        return (t.partner_name || '').toLowerCase().includes(q) ||
            (t.product_name || '').toLowerCase().includes(q) ||
            (t.last_message || '').toLowerCase().includes(q);
    });

    const latestNotice = allAdminNotices && allAdminNotices.length > 0 ? allAdminNotices[0] : null;
    const noticeMatchesQuery = !q || (latestNotice && allAdminNotices.some(n =>
        'kfarmer administration official support'.includes(q) ||
        (n.subject || '').toLowerCase().includes(q) ||
        (n.message || '').toLowerCase().includes(q)
    ));

    list.innerHTML = '';
    if (latestNotice && noticeMatchesQuery) {
        const adminRow = document.createElement('div');
        adminRow.className = 'thread-row thread-row-admin';
        adminRow.id = 'thread-item-admin-notices';
        const nTime = latestNotice.created_at ? formatRelativeTime(latestNotice.created_at) : '';
        const nPreview = escChatHtml(`${latestNotice.subject ? latestNotice.subject + ': ' : ''}${latestNotice.message || ''}`);
        const unreadAdminCount = allAdminNotices.filter(n => n.sender === 'admin' && !n.is_read).length;
        const adminBadgeHtml = unreadAdminCount > 0 ? `<span class="thread-unread-badge">${unreadAdminCount}</span>` : '';
        adminRow.innerHTML = `
            <div class="thread-avatar-wrap">
                <div class="thread-avatar thread-avatar-admin">KF</div>
                <span class="presence-dot online"></span>
            </div>
            <div class="thread-main">
                <div class="thread-top-line">
                    <span class="thread-partner-name">KFarmer Administration</span>
                    <div class="thread-top-right">
                        <span class="thread-time" ${latestNotice.created_at ? `data-ts="${escChatHtml(latestNotice.created_at)}"` : ''}>${escChatHtml(nTime)}</span>
                        ${adminBadgeHtml}
                    </div>
                </div>
                <div class="thread-mid-line">
                    <span class="thread-admin-pill">Official Inbox</span>
                </div>
                <div class="thread-bottom-line">
                    <span class="thread-preview">${nPreview}</span>
                    <span class="thread-status-label online">Verified Admin</span>
                </div>
            </div>
        `;
        adminRow.onclick = openAdminNoticesThread;
        list.appendChild(adminRow);
    }

    if (filtered.length === 0) {
        if (!latestNotice || !noticeMatchesQuery) {
            list.innerHTML = q
                ? '<p class="chat-placeholder-text">No matching conversations found.</p>'
                : '<p class="chat-placeholder-text">No conversations yet. Tap Message Seller on any product to start chatting!</p>';
        }
        return;
    }

    filtered.forEach(t => {
        const row = document.createElement('div');
        row.className = 'thread-row';
        row.id = `thread-item-${t.thread_id}`;

        const initial = escChatHtml((t.partner_name || 'U').trim().charAt(0).toUpperCase());
        const avatarInner = t.partner_avatar_url
            ? `<img src="${escChatHtml(t.partner_avatar_url)}" alt="${escChatHtml(t.partner_name || 'User')}" class="thread-avatar-img">`
            : initial;
        const dotClass = t.partner_online ? 'online' : 'offline';
        const statusLabel = t.partner_online
            ? '<span class="thread-status-label online">Online</span>'
            : (t.partner_last_seen
                ? `<span class="thread-status-label offline" data-ts="${escChatHtml(t.partner_last_seen)}" data-ts-prefix="Active ">Active ${escChatHtml(formatRelativeTime(t.partner_last_seen))}</span>`
                : '<span class="thread-status-label offline">Offline</span>');
        const timeText = t.last_message_at ? formatRelativeTime(t.last_message_at) : '';
        const preview = t.last_message ? escChatHtml(t.last_message) : 'Tap to start negotiation';
        const priceTag = t.product_price_ghs ? `GH₵ ${t.product_price_ghs}` : '';
        const unreadCount = parseInt(t.unread_count) || 0;
        const unreadBadge = unreadCount > 0 ? `<span class="thread-unread-badge">${unreadCount}</span>` : '';

        row.innerHTML = `
            <div class="thread-avatar-wrap">
                <div class="thread-avatar">${avatarInner}</div>
                <span class="presence-dot ${dotClass}"></span>
            </div>
            <div class="thread-main">
                <div class="thread-top-line">
                    <span class="thread-partner-name">${escChatHtml(t.partner_name || 'Market Participant')}</span>
                    <div class="thread-top-right">
                        <span class="thread-time" ${t.last_message_at ? `data-ts="${escChatHtml(t.last_message_at)}"` : ''}>${escChatHtml(timeText)}</span>
                        ${unreadBadge}
                    </div>
                </div>
                <div class="thread-mid-line">
                    <span class="thread-product-pill">${escChatHtml(t.product_name || 'Produce')}</span>
                    <span class="thread-price">${escChatHtml(priceTag)}</span>
                    ${t.is_blocked ? '<span class="thread-blocked-pill">Blocked</span>' : ''}
                </div>
                <div class="thread-bottom-line">
                    <span class="thread-preview">${preview}</span>
                    ${statusLabel}
                </div>
            </div>
        `;
        row.onclick = () => joinThread(t.thread_id);
        const avEl = row.querySelector('.thread-avatar');
        if (avEl && t.partner_avatar_url) {
            avEl.classList.add('clickable');
            avEl.title = 'Tap to view profile photo';
            avEl.addEventListener('click', (ev) => {
                ev.stopPropagation();
                if (typeof openAvatarModal === 'function') {
                    openAvatarModal(t.partner_avatar_url, t.partner_name || 'User');
                }
            });
        }
        list.appendChild(row);
    });
}

function updateHeaderPresence() {
    const dot = document.getElementById('chat-header-dot');
    const statusEl = document.getElementById('chat-header-status');
    if (dot) {
        dot.classList.remove('online', 'offline');
        dot.classList.add(currentPartnerOnline ? 'online' : 'offline');
    }
    if (statusEl) {
        statusEl.classList.remove('online');
        statusEl.removeAttribute('data-ts');
        statusEl.removeAttribute('data-ts-prefix');
        if (currentPartnerOnline) {
            statusEl.innerText = 'Online now';
            statusEl.classList.add('online');
        } else if (currentPartnerLastSeen) {
            statusEl.setAttribute('data-ts', currentPartnerLastSeen);
            statusEl.setAttribute('data-ts-prefix', 'Last seen ');
            statusEl.innerText = 'Last seen ' + formatRelativeTime(currentPartnerLastSeen);
        } else {
            statusEl.innerText = 'Offline';
        }
    }
}

async function joinThread(threadId) {
    stopTypingSignal();
    hidePartnerTyping();
    viewingAdminNotices = false;
    currentThreadId = threadId;
    showActiveThread();

    const input = document.getElementById('chat-msg-input');
    const sendBtn = document.getElementById('chat-send-btn');
    const photoBtn = document.getElementById('chat-photo-btn');
    const voiceBtn = document.getElementById('chat-voice-btn');
    const quickChips = document.getElementById('chat-quick-chips');
    const actionsEl = document.getElementById('chat-header-actions');
    const safetyBanner = document.getElementById('chat-safety-banner');
    const blockedBanner = document.getElementById('chat-blocked-banner');
    const soldBtnReset = document.getElementById('pinned-mark-sold-btn');
    currentBlockedByMe = false;
    currentBlockedByPartner = false;
    currentProductId = null;
    currentThreadIsSeller = false;
    currentThreadBuyerId = null;
    currentProductIsActive = false;
    currentProductName = '';
    if (blockedBanner) blockedBanner.classList.add('hidden');
    if (soldBtnReset) soldBtnReset.classList.add('hidden');
    input.disabled = false;
    input.placeholder = 'Write a message...';
    sendBtn.disabled = false;
    if (photoBtn) photoBtn.disabled = false;
    if (voiceBtn) voiceBtn.disabled = false;
    if (actionsEl) actionsEl.innerHTML = '';
    quickChips.classList.remove('hidden');
    if (safetyBanner) {
        const dismissed = sessionStorage.getItem('kf_chat_safety_dismissed') === '1';
        safetyBanner.classList.toggle('hidden', dismissed);
    }

    const match = allThreadsData.find(t => parseInt(t.thread_id) === parseInt(threadId));
    if (match) {
        match.unread_count = 0;
        syncGlobalUnreadDot();
    }

    const box = document.getElementById('chat-history');
    box.innerHTML = '<p class="chat-loading-text">Loading messages...</p>';

    try {
        const threadRes = await fetch(`/api/chat/thread/${threadId}`, {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        if (threadRes.ok) {
            const td = await threadRes.json();
            const partnerName = td.partner_name || 'Market Participant';
            currentPartnerName = partnerName;
            const titleEl = document.getElementById('chat-header-title');
            if (titleEl) {
                titleEl.innerText = partnerName;
                if (td.partner_seller_id) {
                    titleEl.classList.add('clickable');
                    titleEl.title = 'Tap to view seller profile & reviews';
                    titleEl.onclick = () => {
                        window.location.href = `/store/${td.partner_seller_id}`;
                    };
                } else if (td.partner_user_id) {
                    titleEl.classList.add('clickable');
                    titleEl.title = 'Tap to view member profile';
                    titleEl.onclick = () => {
                        if (typeof openUserProfileModal === 'function') {
                            openUserProfileModal(td.partner_user_id);
                        }
                    };
                } else {
                    titleEl.classList.remove('clickable');
                    titleEl.removeAttribute('title');
                    titleEl.onclick = null;
                }
            }
            const headerAv = document.getElementById('chat-header-avatar');
            currentPartnerAvatarUrl = td.partner_avatar_url || null;
            if (headerAv) {
                headerAv.innerHTML = '';
                if (currentPartnerAvatarUrl) {
                    const img = document.createElement('img');
                    img.src = currentPartnerAvatarUrl;
                    img.alt = partnerName;
                    img.className = 'thread-avatar-img';
                    headerAv.appendChild(img);
                    headerAv.classList.add('clickable');
                    headerAv.title = 'Click to view profile photo';
                    headerAv.onclick = () => {
                        if (typeof openAvatarModal === 'function') openAvatarModal(currentPartnerAvatarUrl, partnerName);
                    };
                } else {
                    headerAv.innerText = partnerName.trim().charAt(0).toUpperCase();
                    headerAv.classList.remove('clickable');
                    headerAv.onclick = null;
                    headerAv.removeAttribute('title');
                }
            }

            currentPartnerUserId = td.partner_user_id;
            currentPartnerOnline = !!td.partner_online;
            currentPartnerLastSeen = td.partner_last_seen || null;
            updateHeaderPresence();

            applyChatBlockState(!!td.blocked_by_me, !!td.blocked_by_partner);

            const banner = document.getElementById('pinned-product-banner');
            banner.classList.remove('hidden');
            document.getElementById('pinned-product-name').innerText = td.product_name;
            document.getElementById('pinned-product-price').innerText = `GH₵ ${td.product_price_ghs}`;
            currentProductId = td.product_id || null;
            currentThreadIsSeller = !!td.is_seller;
            currentThreadBuyerId = td.buyer_id || null;
            currentProductIsActive = !!td.product_is_active;
            currentProductName = td.product_name || 'this item';

            const soldBtn = document.getElementById('pinned-mark-sold-btn');
            if (soldBtn) {
                if (currentThreadIsSeller && currentProductId && currentThreadBuyerId) {
                    soldBtn.classList.remove('hidden');
                    if (currentProductIsActive) {
                        soldBtn.disabled = false;
                        soldBtn.innerText = 'Mark Sold';
                    } else {
                        soldBtn.disabled = true;
                        soldBtn.innerText = 'Sold';
                    }
                } else {
                    soldBtn.classList.add('hidden');
                }
            }

            const link = document.getElementById('pinned-product-link');
            if (link) {
                link.onclick = () => {
                    if (td.product_id && typeof openAdModal === 'function') {
                        openAdModal(td.product_id);
                    } else if (td.seller_id) {
                        window.location.href = `/store/${td.seller_id}`;
                    }
                };
            }
        }
    } catch (e) {}

    try {
        const response = await fetch(`/api/chat/messages/${threadId}`, {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const messages = await response.json();
        box.innerHTML = '';
        lastLoadedMessageId = 0;
        if (!Array.isArray(messages) || messages.length === 0) {
            box.innerHTML = `
                <div class="chat-empty-convo">
                    <p>This is the start of your conversation.</p>
                    <p class="chat-empty-sub">Send a message or tap a quick reply below to start!</p>
                </div>
            `;
        } else {
            messages.forEach(m => {
                if (parseInt(m.id) > lastLoadedMessageId) {
                    lastLoadedMessageId = parseInt(m.id);
                }
                appendMessage(
                    m.message,
                    parseInt(m.sender_id) === myUserId,
                    m.created_at,
                    m.image_url,
                    m.attachment_type,
                    m.attachment_url,
                    m.attachment_name,
                    m.id,
                    !!m.deleted_for_everyone
                );
            });
        }
    } catch (e) {
        box.innerHTML = '<p class="chat-placeholder-error">Failed to load messages.</p>';
    }

    if (!input.disabled && !(window.matchMedia && window.matchMedia('(pointer: coarse)').matches)) {
        input.focus();
    }
}

function sendQuickReply(text) {
    if (currentBlockedByMe || currentBlockedByPartner) return;
    const input = document.getElementById('chat-msg-input');
    input.value = text;
    sendMessage();
}

async function markProductSoldFromChat() {
    if (!currentThreadIsSeller || !currentProductId || !currentThreadBuyerId || !currentProductIsActive) return;
    const buyerLabel = currentPartnerName || 'this buyer';
    if (!confirm(`Mark "${currentProductName}" as SOLD to ${buyerLabel}?\n\nThis removes the ad from active listings and unlocks verified review access for this buyer.`)) {
        return;
    }

    const soldBtn = document.getElementById('pinned-mark-sold-btn');
    if (soldBtn) soldBtn.disabled = true;

    try {
        const idemKey = `sold-chat-${currentProductId}-${currentThreadBuyerId}-${Date.now()}`;
        const res = await fetch('/api/orders/accept-deal', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': idemKey
            },
            body: JSON.stringify({
                product_id: currentProductId,
                buyer_id: currentThreadBuyerId,
                complete_now: true
            })
        });
        const data = await res.json();
        if (res.ok) {
            currentProductIsActive = false;
            if (soldBtn) {
                soldBtn.innerText = 'Sold';
                soldBtn.disabled = true;
            }
            if (typeof showKfToast === 'function') {
                showKfToast(`Marked sold to ${buyerLabel}! They can now leave a verified review.`, 'success');
            } else {
                alert(`Marked sold to ${buyerLabel}!`);
            }
        } else {
            if (soldBtn) soldBtn.disabled = false;
            if (typeof showKfToast === 'function') {
                showKfToast(data.error || 'Could not mark item as sold.', 'error');
            } else {
                alert(data.error || 'Could not mark item as sold.');
            }
        }
    } catch (e) {
        if (soldBtn) soldBtn.disabled = false;
        if (typeof showKfToast === 'function') {
            showKfToast('Network error marking item as sold.', 'error');
        }
    }
}

async function sendMessage() {
    if (viewingAdminNotices) {
        const input = document.getElementById('chat-msg-input');
        const msgText = (input ? input.value : '').trim();
        if (!msgText) return;
        const sendBtn = document.getElementById('chat-send-btn');
        if (sendBtn) sendBtn.disabled = true;
        try {
            const res = await fetch('/api/my-notices/reply', {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    subject: 'Reply to KFarmer Administration',
                    message: msgText
                })
            });
            const data = await res.json();
            if (res.ok) {
                allAdminNotices.unshift(data);
                input.value = '';
                openAdminNoticesThread();
                renderThreadList();
            } else if (typeof showKfToast === 'function') {
                showKfToast(data.error || 'Could not send reply to Admin.', 'error');
            }
        } catch (err) {
            if (typeof showKfToast === 'function') {
                showKfToast('Network error replying to Admin.', 'error');
            }
        } finally {
            if (sendBtn) sendBtn.disabled = false;
            if (input) input.focus();
        }
        return;
    }

    if (currentBlockedByMe || currentBlockedByPartner) return;
    const input = document.getElementById('chat-msg-input');
    const msgText = input.value.trim();
    if (!msgText || !currentThreadId) return;

    stopTypingSignal();
    try {
        const res = await fetch(`/api/chat/messages/${currentThreadId}/send`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ message: msgText })
        });
        const data = await res.json();
        if (res.ok) {
            handleIncomingRestMessage(data);
            input.value = '';
        } else if (typeof showKfToast === 'function') {
            showKfToast(data.error || 'Could not send message.', 'error');
        }
    } catch (err) {
        if (typeof showKfToast === 'function') {
            showKfToast('Network error sending message.', 'error');
        }
    }
    input.focus();
}

let _pendingDeleteMsgId = null;

function applyDeletedEveryoneBubble(bubbleEl) {
    if (!bubbleEl) return;
    bubbleEl.classList.add('msg-deleted');
    bubbleEl.setAttribute('data-deleted-all', '1');
    const timeEl = bubbleEl.querySelector('.msg-time');
    const tsIso = timeEl ? timeEl.getAttribute('data-ts') : null;
    bubbleEl.innerHTML = '';

    const txt = document.createElement('span');
    txt.className = 'msg-deleted-text';
    txt.innerText = 'This message was deleted';
    bubbleEl.appendChild(txt);

    const footer = document.createElement('div');
    footer.className = 'msg-footer';
    const msgId = parseInt(bubbleEl.getAttribute('data-msg-id') || '0');
    const isMine = bubbleEl.classList.contains('msg-mine');
    if (msgId) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'msg-delete-btn';
        delBtn.title = 'Remove from your view';
        delBtn.innerText = 'Remove';
        delBtn.onclick = () => openDeleteMsgModal(msgId, isMine, true);
        footer.appendChild(delBtn);
    }
    const newTime = document.createElement('span');
    newTime.className = 'msg-time';
    if (tsIso) {
        newTime.setAttribute('data-ts', tsIso);
        newTime.innerText = formatRelativeTime(tsIso);
    }
    footer.appendChild(newTime);
    bubbleEl.appendChild(footer);
}

function openDeleteMsgModal(msgId, isMine, deletedForEveryone) {
    _pendingDeleteMsgId = msgId;
    const modal = document.getElementById('chat-delete-modal');
    const allBtn = document.getElementById('chat-del-all-btn');
    if (allBtn) {
        allBtn.classList.toggle('hidden', !(isMine && !deletedForEveryone));
    }
    if (modal) modal.classList.remove('hidden');
}

function closeDeleteMsgModal() {
    _pendingDeleteMsgId = null;
    const modal = document.getElementById('chat-delete-modal');
    if (modal) modal.classList.add('hidden');
}

async function confirmDeleteChatMessage(scope) {
    const mid = _pendingDeleteMsgId;
    if (!mid) return;
    const meBtn = document.getElementById('chat-del-me-btn');
    const allBtn = document.getElementById('chat-del-all-btn');
    if (meBtn) meBtn.disabled = true;
    if (allBtn) allBtn.disabled = true;
    try {
        const res = await fetch(`/api/chat/messages/${mid}/delete`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({ scope })
        });
        const data = await res.json();
        if (res.ok) {
            const bubble = document.querySelector(`[data-msg-id="${mid}"]`);
            if (scope === 'me') {
                if (bubble) bubble.remove();
            } else if (scope === 'everyone') {
                if (bubble) applyDeletedEveryoneBubble(bubble);
            }
            closeDeleteMsgModal();
            loadThreads();
        } else if (typeof showKfToast === 'function') {
            showKfToast(data.error || 'Could not delete message.', 'error');
        }
    } catch (e) {
        if (typeof showKfToast === 'function') {
            showKfToast('Network error deleting message.', 'error');
        }
    } finally {
        if (meBtn) meBtn.disabled = false;
        if (allBtn) allBtn.disabled = false;
    }
}

function appendMessage(text, isMine, createdAt, imageUrl, attachmentType, attachmentUrl, attachmentName, msgId, deletedForEveryone) {
    const historyBox = document.getElementById('chat-history');
    const div = document.createElement('div');
    div.className = 'msg-bubble ' + (isMine ? 'msg-mine' : 'msg-theirs');
    if (msgId) div.setAttribute('data-msg-id', String(msgId));

    if (deletedForEveryone) {
        const delSpan = document.createElement('span');
        delSpan.className = 'msg-deleted-text';
        delSpan.innerText = 'This message was deleted';
        div.classList.add('msg-deleted');
        div.appendChild(delSpan);
    } else {
        const mediaUrl = attachmentUrl || imageUrl;
        const mediaType = attachmentType || (imageUrl ? 'image' : null);

        if (mediaUrl && mediaType === 'image') {
            const imgEl = document.createElement('img');
            imgEl.src = imageUrl || mediaUrl;
            imgEl.alt = 'Shared produce photo';
            imgEl.className = 'msg-image clickable';
            imgEl.title = 'Tap to zoom photo';
            imgEl.onclick = () => {
                if (typeof openMediaLightbox === 'function') {
                    openMediaLightbox(imageUrl || mediaUrl, 'Shared Chat Photo');
                }
            };
            div.appendChild(imgEl);
        } else if (mediaUrl && mediaType === 'audio') {
            const audioEl = document.createElement('audio');
            audioEl.controls = true;
            audioEl.src = mediaUrl;
            audioEl.className = 'msg-audio';
            div.appendChild(audioEl);
        } else if (mediaUrl && mediaType === 'video') {
            const videoEl = document.createElement('video');
            videoEl.controls = true;
            videoEl.playsInline = true;
            videoEl.src = mediaUrl;
            videoEl.className = 'msg-video';
            div.appendChild(videoEl);
        } else if (mediaUrl && mediaType === 'file') {
            const fileLink = document.createElement('a');
            fileLink.href = mediaUrl;
            fileLink.target = '_blank';
            fileLink.rel = 'noopener';
            fileLink.download = attachmentName || 'document';
            fileLink.className = 'msg-file-card';
            fileLink.innerText = `Document: ${attachmentName || 'Download attachment'}`;
            div.appendChild(fileLink);
        }

        if (text) {
            const textEl = document.createElement('span');
            textEl.innerText = text;
            div.appendChild(textEl);
        }
    }

    const footerEl = document.createElement('div');
    footerEl.className = 'msg-footer';

    if (msgId) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'msg-delete-btn';
        delBtn.title = 'Delete message';
        delBtn.innerText = deletedForEveryone ? 'Remove' : 'Delete';
        delBtn.onclick = () => openDeleteMsgModal(msgId, isMine, !!deletedForEveryone);
        footerEl.appendChild(delBtn);
    }

    const tsIso = createdAt || new Date().toISOString();
    const timeEl = document.createElement('span');
    timeEl.className = 'msg-time';
    timeEl.setAttribute('data-ts', tsIso);
    timeEl.innerText = formatRelativeTime(tsIso);
    footerEl.appendChild(timeEl);
    div.appendChild(footerEl);

    historyBox.appendChild(div);
    historyBox.scrollTop = historyBox.scrollHeight;
}
