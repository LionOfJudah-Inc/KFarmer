// ==========================================================================
// wallet.js  -  KFarmer Credit Wallet, MoMo/Telecel Top-Up & Withdrawals
// ==========================================================================

let pendingTopupRef = null;

function escWalletHtml(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function makeWalletIdempKey(prefix) {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return `${prefix}-${window.crypto.randomUUID()}`;
    }
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

document.addEventListener('DOMContentLoaded', () => {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        window.location.href = '/login';
        return;
    }
    prefillWalletPhone(token);
    loadWallet();

    const topupForm = document.getElementById('kf-topup-form');
    if (topupForm) topupForm.addEventListener('submit', handleTopupSubmit);

    const withdrawForm = document.getElementById('kf-withdraw-form');
    if (withdrawForm) withdrawForm.addEventListener('submit', handleWithdrawSubmit);
});

async function prefillWalletPhone(token) {
    try {
        const res = await fetch('/api/me', { headers: { 'Authorization': `Bearer ${token}` } });
        if (!res.ok) return;
        const me = await res.json();
        const tp = document.getElementById('kf-topup-phone');
        const wp = document.getElementById('kf-withdraw-phone');
        const wn = document.getElementById('kf-withdraw-name');
        if (tp && !tp.value && me.phone) tp.value = me.phone;
        if (wp && !wp.value && me.phone) wp.value = me.phone;
        if (wn && !wn.value && me.full_name) wn.value = me.full_name;
    } catch (e) {}
}

async function loadWallet() {
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    const listEl = document.getElementById('kf-wallet-tx-list');
    try {
        const res = await fetch('/api/wallet', { headers: { 'Authorization': `Bearer ${token}` } });
        const data = await res.json();
        if (!res.ok) {
            if (listEl) listEl.innerHTML = `<p class="kf-wallet-status is-error">${escWalletHtml(data.error || 'Could not load wallet.')}</p>`;
            return;
        }
        const balEl = document.getElementById('kf-wallet-balance');
        const escEl = document.getElementById('kf-wallet-escrow');
        const modeEl = document.getElementById('kf-wallet-mode-badge');
        if (balEl) balEl.innerText = `GH₵ ${Number(data.balance_ghs || 0).toFixed(2)}`;
        if (escEl) escEl.innerText = `GH₵ ${Number(data.escrow_held_ghs || 0).toFixed(2)}`;
        if (modeEl) {
            modeEl.innerText = data.payment_mode === 'live' ? 'Paystack Live Mode' : 'Sandbox Test Mode (Instant Test)';
        }

        const txs = data.transactions || [];
        if (!listEl) return;
        if (!txs.length) {
            listEl.innerHTML = '<p class="kf-wallet-card-sub">No transactions recorded yet. Top up or complete an order to see your ledger.</p>';
            return;
        }
        listEl.innerHTML = txs.map((t) => {
            const amt = Number(t.amount_ghs || 0);
            const isCredit = amt >= 0 && t.tx_type !== 'ESCROW_HOLD';
            const sign = amt > 0 ? '+' : '';
            const amtClass = amt < 0 ? 'is-debit' : 'is-credit';
            const channel = String(t.payment_channel || t.provider || '').replace(/_/g, ' ').toUpperCase();
            const dt = t.created_at ? new Date(t.created_at).toLocaleString() : '';
            return `
                <div class="kf-wallet-tx-row">
                    <div class="kf-wallet-tx-main">
                        <div class="kf-wallet-tx-title">
                            <span class="kf-tx-type-pill">${escWalletHtml(t.tx_type)}</span>
                            <strong>${escWalletHtml(channel)}</strong>
                            ${t.order_code ? `<span class="kf-tx-order-tag">${escWalletHtml(t.order_code)}</span>` : ''}
                        </div>
                        <div class="kf-wallet-tx-note">${escWalletHtml(t.note || t.reference)}</div>
                        <small class="kf-wallet-tx-meta">Ref: ${escWalletHtml(t.reference)} &bull; Status: ${escWalletHtml((t.status || '').toUpperCase())}${dt ? ` &bull; ${escWalletHtml(dt)}` : ''}</small>
                    </div>
                    <div class="kf-wallet-tx-right">
                        <strong class="kf-tx-amount ${amtClass}">${sign}GH₵ ${amt.toFixed(2)}</strong>
                        <small>Bal: GH₵ ${Number(t.balance_after_ghs || 0).toFixed(2)}</small>
                    </div>
                </div>
            `;
        }).join('');
    } catch (e) {
        if (listEl) listEl.innerHTML = '<p class="kf-wallet-status is-error">Network error loading wallet.</p>';
    }
}

async function handleTopupSubmit(e) {
    e.preventDefault();
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    const statusEl = document.getElementById('kf-topup-status');
    const pendingBox = document.getElementById('kf-topup-pending-box');
    const pendingMsg = document.getElementById('kf-topup-pending-msg');
    const btn = document.getElementById('kf-topup-submit');
    const amount = parseFloat(document.getElementById('kf-topup-amount').value || '0');
    const provider = document.getElementById('kf-topup-provider').value;
    const phone = document.getElementById('kf-topup-phone').value.trim();

    if (btn) btn.disabled = true;
    if (statusEl) { statusEl.innerText = ''; statusEl.className = 'kf-wallet-status'; }
    try {
        const res = await fetch('/api/wallet/topup', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': makeWalletIdempKey('topup')
            },
            body: JSON.stringify({ amount_ghs: amount, provider, phone })
        });
        const data = await res.json();
        if (!res.ok) {
            if (statusEl) {
                statusEl.innerText = data.error || 'Could not initialize top-up.';
                statusEl.className = 'kf-wallet-status is-error';
            }
            return;
        }
        pendingTopupRef = data.reference;
        if (data.authorization_url) {
            window.open(data.authorization_url, '_blank', 'noopener');
            if (statusEl) {
                statusEl.innerText = `Checkout opened (${data.reference}). Complete payment in Paystack then click Refresh.`;
                statusEl.className = 'kf-wallet-status is-success';
            }
        } else if (pendingBox && pendingMsg) {
            pendingMsg.innerText = data.message || `Sandbox prompt ready (${data.reference}).`;
            pendingBox.classList.remove('hidden');
        }
        loadWallet();
    } catch (err) {
        if (statusEl) {
            statusEl.innerText = 'Network error starting top-up.';
            statusEl.className = 'kf-wallet-status is-error';
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function approvePendingTopup() {
    if (!pendingTopupRef) return;
    const token = localStorage.getItem('kfarmer_access');
    const statusEl = document.getElementById('kf-topup-status');
    const pendingBox = document.getElementById('kf-topup-pending-box');
    const btn = document.getElementById('kf-topup-sandbox-btn');
    if (btn) btn.disabled = true;
    try {
        const res = await fetch('/api/payments/sandbox/approve', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': makeWalletIdempKey('sbx-top')
            },
            body: JSON.stringify({ reference: pendingTopupRef })
        });
        const data = await res.json();
        if (res.ok) {
            pendingTopupRef = null;
            if (pendingBox) pendingBox.classList.add('hidden');
            if (statusEl) {
                statusEl.innerText = `Wallet topped up! New balance: GH₵ ${Number(data.balance_ghs || 0).toFixed(2)}.`;
                statusEl.className = 'kf-wallet-status is-success';
            }
            loadWallet();
        } else if (statusEl) {
            statusEl.innerText = data.error || 'Could not confirm sandbox payment.';
            statusEl.className = 'kf-wallet-status is-error';
        }
    } catch (e) {
        if (statusEl) {
            statusEl.innerText = 'Network error approving payment.';
            statusEl.className = 'kf-wallet-status is-error';
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function handleWithdrawSubmit(e) {
    e.preventDefault();
    const token = localStorage.getItem('kfarmer_access');
    if (!token) return;
    const statusEl = document.getElementById('kf-withdraw-status');
    const btn = document.getElementById('kf-withdraw-submit');
    const amount = parseFloat(document.getElementById('kf-withdraw-amount').value || '0');
    const provider = document.getElementById('kf-withdraw-provider').value;
    const phone = document.getElementById('kf-withdraw-phone').value.trim();
    const account_name = document.getElementById('kf-withdraw-name').value.trim();

    if (btn) btn.disabled = true;
    if (statusEl) { statusEl.innerText = ''; statusEl.className = 'kf-wallet-status'; }
    try {
        const res = await fetch('/api/wallet/withdraw', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
                'Idempotency-Key': makeWalletIdempKey('wdr')
            },
            body: JSON.stringify({ amount_ghs: amount, provider, phone, account_name })
        });
        const data = await res.json();
        if (res.ok) {
            if (statusEl) {
                statusEl.innerText = data.message || 'Withdrawal processed!';
                statusEl.className = 'kf-wallet-status is-success';
            }
            document.getElementById('kf-withdraw-amount').value = '';
            loadWallet();
        } else if (statusEl) {
            statusEl.innerText = data.error || 'Withdrawal failed.';
            statusEl.className = 'kf-wallet-status is-error';
        }
    } catch (err) {
        if (statusEl) {
            statusEl.innerText = 'Network error processing withdrawal.';
            statusEl.className = 'kf-wallet-status is-error';
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}
