(function () {
    let deferredInstallPrompt = null;

    function urlBase64ToUint8Array(base64String) {
        const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
        const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
        const rawData = window.atob(base64);
        const outputArray = new Uint8Array(rawData.length);
        for (let i = 0; i < rawData.length; ++i) {
            outputArray[i] = rawData.charCodeAt(i);
        }
        return outputArray;
    }

    function updatePushPillText(text) {
        const pill = document.getElementById('kf-pwa-push-status');
        if (pill) pill.innerText = text;
    }

    async function syncPushPillFromSubscription() {
        if (!('Notification' in window)) {
            updatePushPillText('Off');
            return;
        }
        if (Notification.permission === 'denied') {
            updatePushPillText('Blocked');
            return;
        }
        if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
            updatePushPillText('Off');
            return;
        }
        try {
            const reg = await navigator.serviceWorker.ready;
            const sub = await reg.pushManager.getSubscription();
            updatePushPillText(sub ? 'Enabled' : 'Off');
        } catch (e) {
            updatePushPillText('Off');
        }
    }

    window.addEventListener('beforeinstallprompt', (e) => {
        e.preventDefault();
        deferredInstallPrompt = e;
        const installBtn = document.getElementById('kf-pwa-install-btn');
        if (installBtn) {
            installBtn.hidden = false;
        }
    });

    window.addEventListener('appinstalled', () => {
        deferredInstallPrompt = null;
        const installBtn = document.getElementById('kf-pwa-install-btn');
        if (installBtn) {
            installBtn.hidden = true;
        }
    });

    window.triggerKFarmerInstall = async function () {
        if (!deferredInstallPrompt) {
            alert('To install KFarmer, use your browser menu ("Add to Home Screen" or "Install App").');
            return;
        }
        deferredInstallPrompt.prompt();
        try {
            await deferredInstallPrompt.userChoice;
        } catch (e) {}
        deferredInstallPrompt = null;
        const installBtn = document.getElementById('kf-pwa-install-btn');
        if (installBtn) installBtn.hidden = true;
    };

    window.toggleKFarmerPushAlerts = async function () {
        const token = localStorage.getItem('kfarmer_access');
        if (!token) {
            window.location.href = '/login';
            return;
        }
        if (!('Notification' in window)) {
            alert('This browser does not support notifications.');
            return;
        }
        if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
            alert('Push alerts require a modern browser supporting Service Workers and Web Push.');
            return;
        }

        try {
            const reg = await navigator.serviceWorker.ready;
            const existingSub = await reg.pushManager.getSubscription();

            if (existingSub) {
                const wantsPause = confirm('Push alerts are currently enabled on this device. Would you like to pause them?');
                if (!wantsPause) return;
                const endpoint = existingSub.endpoint;
                try {
                    await existingSub.unsubscribe();
                } catch (e) {}
                await fetch('/api/push/unsubscribe', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': `Bearer ${token}`
                    },
                    body: JSON.stringify({ endpoint })
                }).catch(() => {});
                updatePushPillText('Off');
                alert('Push notification alerts paused on this device.');
                return;
            }

            const permission = await Notification.requestPermission();
            if (permission !== 'granted') {
                updatePushPillText('Blocked');
                alert('Please enable Notifications in your browser site settings to receive instant KFarmer alerts.');
                return;
            }

            const pkRes = await fetch('/api/push/public-key');
            const pkData = pkRes.ok ? await pkRes.json() : {};

            if (!pkData.configured || !pkData.public_key) {
                updatePushPillText('Off');
                if (typeof reg.showNotification === 'function') {
                    reg.showNotification('KFarmer Notifications Allowed', {
                        body: 'Browser permission is granted, but server VAPID keys are not configured yet.',
                        icon: '/static/icons/kfarmer-icon.svg',
                        badge: '/static/icons/kfarmer-icon.svg'
                    }).catch(() => {});
                }
                alert('Push notifications need VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY configured in the server environment (Render) before background push alerts can be delivered.');
                return;
            }

            const sub = await reg.pushManager.subscribe({
                userVisibleOnly: true,
                applicationServerKey: urlBase64ToUint8Array(pkData.public_key)
            });
            const subscriptionPayload = sub.toJSON();

            const saveRes = await fetch('/api/push/subscribe', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${token}`
                },
                body: JSON.stringify(subscriptionPayload)
            });
            const saveData = await saveRes.json().catch(() => ({}));
            if (saveRes.ok) {
                updatePushPillText('Enabled');
                if (typeof reg.showNotification === 'function') {
                    reg.showNotification('KFarmer Alerts Enabled', {
                        body: 'You will receive instant order, chat, and admin alerts on this device.',
                        icon: '/static/icons/kfarmer-icon.svg',
                        badge: '/static/icons/kfarmer-icon.svg',
                        data: { url: '/chat' }
                    }).catch(() => {});
                }
                alert(saveData.message || 'Push notification alerts enabled!');
            } else {
                try {
                    await sub.unsubscribe();
                } catch (e) {}
                updatePushPillText('Off');
                alert(saveData.error || 'Could not enable push alerts.');
            }
        } catch (err) {
            console.error(err);
            alert('Unable to enable push notifications right now.');
        }
    };

    document.addEventListener('DOMContentLoaded', () => {
        if ('serviceWorker' in navigator) {
            navigator.serviceWorker.register('/sw.js', { scope: '/' })
                .then(() => syncPushPillFromSubscription())
                .catch((err) => {
                    console.warn('SW registration notice:', err);
                });
        } else {
            syncPushPillFromSubscription();
        }
        const installBtn = document.getElementById('kf-pwa-install-btn');
        if (installBtn) {
            installBtn.addEventListener('click', window.triggerKFarmerInstall);
        }
        const pushBtn = document.getElementById('kf-pwa-push-btn');
        if (pushBtn) {
            pushBtn.addEventListener('click', window.toggleKFarmerPushAlerts);
        }
    });
})();
