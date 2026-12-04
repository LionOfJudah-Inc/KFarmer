/* ==========================================================================
   chats.js - Live negotiation and messaging engine
   ========================================================================== */

const token = localStorage.getItem('kfarmer_access');
let socket;
let currentThreadId = null;
let myUserId = null;

if (!token) {
    window.location.href = '/login';
} else {
    try {
        const base64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
        const payload = JSON.parse(window.atob(base64));
        myUserId = parseInt(payload.sub);
    } catch(e) {}
}

document.addEventListener('DOMContentLoaded', initChat);

// Initializes chat application on page load and checks URL query parameters.
async function initChat() {
    const urlParams = new URLSearchParams(window.location.search);
    const threadIdParam = urlParams.get('thread_id');
    const productIdParam = urlParams.get('product_id');

    await loadThreads();

    if (threadIdParam) {
        joinThread(parseInt(threadIdParam));
    } else if (productIdParam) {
        initiateProductChat(parseInt(productIdParam));
    }

    const input = document.getElementById('chat-msg-input');
    if (input) {
        input.addEventListener('keypress', function (e) {
            if (e.key === 'Enter') sendMessage();
        });
    }
}

// Toggles sidebar drawer on mobile viewport.
function toggleChatSidebar() {
    const sidebar = document.getElementById('chat-sidebar');
    const closeBtn = document.getElementById('sidebar-close-btn');
    if (sidebar) {
        sidebar.classList.toggle('mobile-open');
        if (closeBtn) {
            if (sidebar.classList.contains('mobile-open')) {
                closeBtn.classList.add('visible');
            } else {
                closeBtn.classList.remove('visible');
            }
        }
    }
}

// Starts or fetches an active conversation thread for a specific product.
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
        if (res.ok) {
            const data = await res.json();
            joinThread(data.thread_id);
        }
    } catch(e) {
        console.error('Failed to initiate product chat', e);
    }
}

// Fetches all active conversation threads for the logged-in user.
async function loadThreads() {
    try {
        const response = await fetch('/api/chat/threads', {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const threads = await response.json();
        const list = document.getElementById('thread-list');
        list.innerHTML = '';

        if (!Array.isArray(threads) || threads.length === 0) {
            list.innerHTML = '<p class="chat-placeholder-text">No conversations yet. Message sellers from the catalog to start negotiating!</p>';
            return;
        }

        threads.forEach(t => {
            const div = document.createElement('div');
            div.className = 'thread-box' + (currentThreadId === t.thread_id ? ' active' : '');
            div.id = `thread-item-${t.thread_id}`;
            div.innerHTML = `
                <span class="thread-product-name">${t.product_name}</span>
                <div class="thread-partner-info">
                    <span>with <strong>${t.partner_name}</strong></span>
                    <span class="thread-price">${t.product_price_ghs ? 'GH₵ ' + t.product_price_ghs : ''}</span>
                </div>
            `;
            div.onclick = () => {
                joinThread(t.thread_id);
                const sidebar = document.getElementById('chat-sidebar');
                if (sidebar) sidebar.classList.remove('mobile-open');
            };
            list.appendChild(div);
        });
    } catch (e) {
        document.getElementById('thread-list').innerHTML = '<p class="chat-placeholder-error">Error loading conversations.</p>';
    }
}

// Connects to a chat thread room and retrieves message history and product banner.
async function joinThread(threadId) {
    if (socket) socket.disconnect();
    currentThreadId = threadId;

    document.querySelectorAll('.thread-box').forEach(b => b.classList.remove('active'));
    const activeBox = document.getElementById(`thread-item-${threadId}`);
    if (activeBox) activeBox.classList.add('active');

    const input = document.getElementById('chat-msg-input');
    const sendBtn = document.getElementById('chat-send-btn');
    const quickChips = document.getElementById('chat-quick-chips');
    input.disabled = false;
    sendBtn.disabled = false;
    quickChips.classList.remove('hidden');
    input.focus();

    const box = document.getElementById('chat-history');
    box.innerHTML = '<p class="chat-loading-text">Loading messages...</p>';

    try {
        const threadRes = await fetch(`/api/chat/thread/${threadId}`, {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        if (threadRes.ok) {
            const td = await threadRes.json();
            document.getElementById('chat-header-title').innerText = td.partner_name || 'Market Participant';
            
            const banner = document.getElementById('pinned-product-banner');
            banner.classList.remove('hidden');
            document.getElementById('pinned-product-name').innerText = td.product_name;
            document.getElementById('pinned-product-price').innerText = `GH₵ ${td.product_price_ghs}`;
            const link = document.getElementById('pinned-product-link');
            if (td.seller_id) {
                link.href = `/store/${td.seller_id}?highlight=${td.product_id}`;
            } else if (td.product_id) {
                link.href = `/product/${td.product_id}`;
            } else {
                link.href = '/';
            }
        }
    } catch(e) {}

    try {
        const response = await fetch(`/api/chat/messages/${threadId}`, {
            headers: { 'Authorization': `Bearer ${token}` }
        });
        const messages = await response.json();
        box.innerHTML = '';
        if (messages.length === 0) {
            box.innerHTML = `
                <div class="chat-empty-convo">
                    <p>This is the start of your conversation.</p>
                    <p class="chat-empty-sub">Send a message or pick a suggestion below to start!</p>
                </div>
            `;
        } else {
            messages.forEach(m => appendMessage(m.message, parseInt(m.sender_id) === myUserId));
        }
    } catch (e) {
        box.innerHTML = '<p class="chat-placeholder-error">Failed to load messages.</p>';
    }

    socket = io();
    socket.emit('join', { room: threadId });
    socket.on('receive_message', function (data) {
        if (data.thread_id == currentThreadId) {
            appendMessage(data.message, parseInt(data.sender_id) === myUserId);
        }
    });
    socket.on('error', function (data) {
        console.error('Socket error:', data);
    });
}

// Fills input field with quick reply text and triggers send.
function sendQuickReply(text) {
    const input = document.getElementById('chat-msg-input');
    input.value = text;
    sendMessage();
}

// Emits new chat message through WebSocket to the active thread room.
function sendMessage() {
    const input = document.getElementById('chat-msg-input');
    const msgText = input.value.trim();
    if (!msgText || !currentThreadId) return;

    if (socket && socket.connected) {
        socket.emit('send_message', {
            token: token,
            thread_id: currentThreadId,
            message: msgText
        });
    } else {
        socket = io();
        socket.emit('join', { room: currentThreadId });
        socket.emit('send_message', {
            token: token,
            thread_id: currentThreadId,
            message: msgText
        });
    }

    input.value = '';
    input.focus();
}

// Renders a sent or received chat message bubble in the history container.
function appendMessage(text, isMine) {
    const historyBox = document.getElementById('chat-history');
    const div = document.createElement('div');
    div.className = 'msg-bubble ' + (isMine ? 'msg-mine' : 'msg-theirs');
    div.innerText = text;
    historyBox.appendChild(div);
    historyBox.scrollTop = historyBox.scrollHeight;
}
