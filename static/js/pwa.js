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

        const permission = await Notification.requestPermission();
        if (permission !== 'granted') {
            updatePushPillText('Blocked');
            alert('Please enable Notifications in your browser site settings to receive instant KFarmer alerts.');
            return;
        }

        try {
            const pkRes = await fetch('/api/push/public-key');
            const pkData = await pkRes.json();

            let subscriptionPayload = null;
            if ('serviceWorker' in navigator && 'PushManager' in window && pkData.configured && pkData.public_key) {
                const reg = await navigator.serviceWorker.ready;
                let sub = await reg.pushManager.getSubscription();
                if (!sub) {
                    sub = await reg.pushManager.subscribe({
                        userVisibleOnly: true,
                        applicationServerKey: urlBase64ToUint8Array(pkData.public_key)
                    });
                }
                subscriptionPayload = sub.toJSON();
            } else {
                // Local / fallback registration record when VAPID keys are not configured
                subscriptionPayload = {
                    endpoint: `browser-local://${window.location.host}/uid-${Date.now()}`,
                    keys: { p256dh: 'local-browser-permission', auth: 'granted' }
                };
            }

            const saveRes = await fetch('/api/push/subscribe', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${token}`
                },
                body: JSON.stringify(subscriptionPayload)
            });
            const saveData = await saveRes.json();
            if (saveRes.ok) {
                updatePushPillText('Enabled');
                alert(saveData.message || 'Push notification alerts enabled!');
            } else {
                alert(saveData.error || 'Could not enable push alerts.');
            }
        } catch (err) {
            console.error(err);
            alert('Unable to enable push notifications right now.');
        }
    };

    document.addEventListener('DOMContentLoaded', () => {
        if ('serviceWorker' in navigator) {
            navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch((err) => {
                console.warn('SW registration notice:', err);
            });
        }
        if ('Notification' in window && Notification.permission === 'granted') {
            updatePushPillText('Enabled');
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
