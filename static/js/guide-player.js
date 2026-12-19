// ==========================================================================
// guide-player.js  -  KFarmer 60-Second Interactive Walkthrough Player
// 6 animated KFarmer scenes x 10s = 60s (1:00), with timeline scrub,
// Play/Pause, Restart, Prev/Next, captions, and optional voice narration.
// ==========================================================================

const KF_GUIDE_DURATION = 60;
const KF_GUIDE_SCENE_SEC = 10;

const KF_GUIDE_SCENES = [
    {
        badge: 'Scene 1 of 6 • Welcome',
        title: 'KFarmer Agricultural Hub',
        caption: 'Connect directly with farms, verified warehouses, and agro-shops across all 16 regions of Ghana.',
        narration: 'Welcome to KFarmer Agricultural Hub. Trade directly with farms, verified warehouses, and agro-shops across all sixteen regions of Ghana.',
        visual: `
            <div class="kf-gp-mock-hero">
                <div class="kf-gp-mock-pill">ALL 16 REGIONS • DIRECT TRADE</div>
                <div class="kf-gp-mock-cards">
                    <div class="kf-gp-mini-card">
                        <span class="kf-gp-tag">Tubers</span>
                        <strong>Pona Yams</strong>
                        <span class="kf-gp-price">GHS 100.00</span>
                    </div>
                    <div class="kf-gp-mini-card">
                        <span class="kf-gp-tag">Grains</span>
                        <strong>White Maize</strong>
                        <span class="kf-gp-price">GHS 430.00</span>
                    </div>
                </div>
            </div>
        `
    },
    {
        badge: 'Scene 2 of 6 • Discover',
        title: 'Browse & Filter by Region',
        caption: 'Search produce or filter by Ashanti, Northern, Oti, Volta, or Greater Accra—and spot live Flash Deals.',
        narration: 'Search yams, grains, livestock, or fertilizers, filter by region, and catch limited-time Flash Deals every day.',
        visual: `
            <div class="kf-gp-mock-search">
                <div class="kf-gp-search-bar">
                    <span>Search yams, maize, onions...</span>
                    <span class="kf-gp-chip">All Regions</span>
                    <span class="kf-gp-btn-mini">Search</span>
                </div>
                <div class="kf-gp-region-row">
                    <span class="kf-gp-chip is-active">Ashanti</span>
                    <span class="kf-gp-chip">Northern</span>
                    <span class="kf-gp-chip">Oti</span>
                    <span class="kf-gp-chip kf-gp-deal">Flash Deals</span>
                </div>
            </div>
        `
    },
    {
        badge: 'Scene 3 of 6 • Inspect',
        title: 'Zoom Photos & Verified Stores',
        caption: 'Tap any listing photo to zoom up to 3x, check weights and delivery options, and visit verified storefronts.',
        narration: 'Open any ad to zoom produce photos up to three times, check weight and delivery terms, and inspect verified seller stores.',
        visual: `
            <div class="kf-gp-mock-inspect">
                <div class="kf-gp-zoom-box">
                    <span class="kf-gp-zoom-pill">3.0x Zoom Ready</span>
                    <strong>Fresh Harvest Preview</strong>
                    <span>Seller Delivery • 50 kg</span>
                </div>
                <div class="kf-gp-store-badge">
                    <span class="kf-gp-shield">&#10003;</span>
                    <div>
                        <strong>Verified Warehouse</strong>
                        <span>Accredited Storefront</span>
                    </div>
                </div>
            </div>
        `
    },
    {
        badge: 'Scene 4 of 6 • Negotiate',
        title: 'Unified Buyer-Seller Chat',
        caption: 'Message sellers directly. Inquiries on multiple ads from the same farm stay together in one clean thread.',
        narration: 'Message any farmer or buyer directly. Inquiries on multiple products from the same seller stay inside one clean chat thread.',
        visual: `
            <div class="kf-gp-mock-chat">
                <div class="kf-gp-bubble is-buyer">Hello! Are 20 bags of maize available?</div>
                <div class="kf-gp-bubble is-seller">Yes, freshly dried and ready in Oti-Krachi.</div>
                <div class="kf-gp-bubble is-buyer">Great—let us finalize delivery today!</div>
            </div>
        `
    },
    {
        badge: 'Scene 5 of 6 • Sell & Track',
        title: 'Post Produce & Mark as Sold',
        caption: 'Upgrade to a seller shop, post produce from the bottom dock, and tap Mark as Sold to record the buyer.',
        narration: 'Farmers upgrade in seconds, tap Post Ad to list produce, and tap Mark as Sold once the deal closes to record the buyer.',
        visual: `
            <div class="kf-gp-mock-sell">
                <div class="kf-gp-fab-row">
                    <span class="kf-gp-fab-demo">+ Post Ad</span>
                    <span class="kf-gp-arrow">&rarr;</span>
                    <span class="kf-gp-sold-demo">Mark as Sold</span>
                </div>
                <div class="kf-gp-order-tag">Order Recorded • Buyer Tracked</div>
            </div>
        `
    },
    {
        badge: 'Scene 6 of 6 • Trust',
        title: '5-Star Verified Reviews',
        caption: 'Verified buyers rate completed orders up to 5 stars, while sellers reply openly inside the review thread.',
        narration: 'Verified buyers rate completed purchases up to five stars, and sellers can respond publicly inside each review thread. Welcome to KFarmer!',
        visual: `
            <div class="kf-gp-mock-review">
                <div class="kf-gp-stars">&#9733;&#9733;&#9733;&#9733;&#9733; <span>5.0 / 5 Verified Purchase</span></div>
                <div class="kf-gp-review-quote">"Clean produce, accurate weight, fast delivery!"</div>
                <div class="kf-gp-review-reply">Seller Reply: "Thank you for trading with our farm."</div>
            </div>
        `
    }
];

let kfGuideTimer = null;
let kfGuideElapsed = 0;
let kfGuidePlaying = false;
let kfGuideActiveScene = -1;
let kfGuideVoiceOn = false;

function formatGuideTime(sec) {
    const s = Math.max(0, Math.min(KF_GUIDE_DURATION, Math.floor(sec)));
    const mins = Math.floor(s / 60);
    const rem = String(s % 60).padStart(2, '0');
    return `${mins}:${rem}`;
}

function stopGuideSpeech() {
    try {
        if ('speechSynthesis' in window) {
            window.speechSynthesis.cancel();
        }
    } catch (e) {}
}

function speakGuideScene(sceneIdx) {
    if (!kfGuideVoiceOn) return;
    const scene = KF_GUIDE_SCENES[sceneIdx];
    if (!scene) return;
    try {
        if ('speechSynthesis' in window) {
            window.speechSynthesis.cancel();
            const utter = new SpeechSynthesisUtterance(scene.narration || scene.caption);
            utter.rate = 1.02;
            window.speechSynthesis.speak(utter);
        }
    } catch (e) {}
}

function buildGuideEmbedHtml(rawUrl) {
    const url = String(rawUrl || '').trim();
    if (!url) return '';
    try {
        const parsed = new URL(url, window.location.origin);
        let ytId = '';
        if (parsed.hostname.includes('youtube.com')) {
            ytId = parsed.searchParams.get('v') || (parsed.pathname.startsWith('/embed/') ? parsed.pathname.split('/embed/')[1] : '');
        } else if (parsed.hostname === 'youtu.be') {
            ytId = parsed.pathname.slice(1);
        }
        if (ytId) {
            const cleanId = ytId.replace(/[^A-Za-z0-9_-]/g, '');
            return `<iframe class="kf-guide-video-frame" src="https://www.youtube-nocookie.com/embed/${cleanId}?rel=0&autoplay=1" title="How KFarmer Works" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen></iframe>`;
        }
        if (/\.(mp4|webm|ogg)(\?|$)/i.test(parsed.pathname)) {
            const safeUrl = parsed.href.replace(/"/g, '&quot;');
            return `<video class="kf-guide-video-frame" controls autoplay playsinline preload="metadata" src="${safeUrl}"></video>`;
        }
    } catch (e) {}
    return '';
}

function renderBuiltInGuidePlayer(wrap) {
    wrap.innerHTML = `
        <div class="kf-gp-player" id="kf-gp-player">
            <div class="kf-gp-stage" id="kf-gp-stage">
                <div class="kf-gp-scene-top">
                    <span class="kf-gp-scene-badge" id="kf-gp-badge"></span>
                    <span class="kf-gp-live-pill">1:00 Walkthrough</span>
                </div>
                <div class="kf-gp-scene-main" id="kf-gp-scene-main">
                    <h4 class="kf-gp-scene-title" id="kf-gp-title"></h4>
                    <div class="kf-gp-visual" id="kf-gp-visual"></div>
                </div>
                <div class="kf-gp-caption-bar" id="kf-gp-caption"></div>
            </div>
            <div class="kf-gp-progress-wrap" id="kf-gp-progress-wrap" onclick="seekGuideTimeline(event)" role="slider" aria-label="Walkthrough progress" aria-valuemin="0" aria-valuemax="60" aria-valuenow="0" tabindex="0">
                <div class="kf-gp-progress-fill" id="kf-gp-progress-fill"></div>
            </div>
            <div class="kf-gp-controls">
                <div class="kf-gp-ctrl-group">
                    <button type="button" class="kf-gp-btn" onclick="stepGuideScene(-1)" aria-label="Previous scene">&laquo;</button>
                    <button type="button" class="kf-gp-btn kf-gp-btn-play" id="kf-gp-play-btn" onclick="toggleGuidePlay()">Pause</button>
                    <button type="button" class="kf-gp-btn" onclick="stepGuideScene(1)" aria-label="Next scene">&raquo;</button>
                    <button type="button" class="kf-gp-btn" onclick="restartGuideVideo()" aria-label="Restart walkthrough">Restart</button>
                </div>
                <div class="kf-gp-ctrl-group">
                    <button type="button" class="kf-gp-btn" id="kf-gp-voice-btn" onclick="toggleGuideVoice()">Voice: Off</button>
                    <span class="kf-gp-time" id="kf-gp-time">0:00 / 1:00</span>
                </div>
            </div>
        </div>
    `;
}

function syncGuideFrame(forceSceneRender) {
    const idx = Math.min(KF_GUIDE_SCENES.length - 1, Math.floor(kfGuideElapsed / KF_GUIDE_SCENE_SEC));
    const fill = document.getElementById('kf-gp-progress-fill');
    const slider = document.getElementById('kf-gp-progress-wrap');
    const timeEl = document.getElementById('kf-gp-time');
    const playBtn = document.getElementById('kf-gp-play-btn');

    if (fill) {
        const pct = Math.min(100, (kfGuideElapsed / KF_GUIDE_DURATION) * 100);
        fill.style.width = `${pct.toFixed(2)}%`;
    }
    if (slider) {
        slider.setAttribute('aria-valuenow', String(Math.floor(kfGuideElapsed)));
    }
    if (timeEl) {
        timeEl.innerText = `${formatGuideTime(kfGuideElapsed)} / ${formatGuideTime(KF_GUIDE_DURATION)}`;
    }
    if (playBtn) {
        if (kfGuidePlaying) {
            playBtn.innerText = 'Pause';
        } else if (kfGuideElapsed >= KF_GUIDE_DURATION) {
            playBtn.innerText = 'Replay';
        } else {
            playBtn.innerText = 'Play';
        }
    }

    if (idx !== kfGuideActiveScene || forceSceneRender) {
        kfGuideActiveScene = idx;
        const scene = KF_GUIDE_SCENES[idx];
        const badgeEl = document.getElementById('kf-gp-badge');
        const titleEl = document.getElementById('kf-gp-title');
        const visualEl = document.getElementById('kf-gp-visual');
        const capEl = document.getElementById('kf-gp-caption');
        const mainEl = document.getElementById('kf-gp-scene-main');

        if (badgeEl) badgeEl.innerText = scene.badge;
        if (titleEl) titleEl.innerText = scene.title;
        if (visualEl) visualEl.innerHTML = scene.visual;
        if (capEl) capEl.innerText = scene.caption;
        if (mainEl) {
            mainEl.classList.remove('is-animating');
            void mainEl.offsetWidth;
            mainEl.classList.add('is-animating');
        }
        if (kfGuidePlaying) {
            speakGuideScene(idx);
        }
    }
}

function stopGuidePlayback() {
    kfGuidePlaying = false;
    if (kfGuideTimer) {
        clearInterval(kfGuideTimer);
        kfGuideTimer = null;
    }
    stopGuideSpeech();
}

function startGuidePlayback() {
    if (kfGuideElapsed >= KF_GUIDE_DURATION) {
        kfGuideElapsed = 0;
        kfGuideActiveScene = -1;
    }
    stopGuidePlayback();
    kfGuidePlaying = true;
    syncGuideFrame(true);
    kfGuideTimer = setInterval(() => {
        if (!kfGuidePlaying) return;
        kfGuideElapsed += 0.1;
        if (kfGuideElapsed >= KF_GUIDE_DURATION) {
            kfGuideElapsed = KF_GUIDE_DURATION;
            stopGuidePlayback();
            syncGuideFrame(false);
            return;
        }
        syncGuideFrame(false);
    }, 100);
}

function toggleGuidePlay() {
    if (kfGuidePlaying) {
        stopGuidePlayback();
        syncGuideFrame(false);
    } else {
        startGuidePlayback();
    }
}

function restartGuideVideo() {
    kfGuideElapsed = 0;
    kfGuideActiveScene = -1;
    startGuidePlayback();
}

function stepGuideScene(delta) {
    const currentIdx = Math.min(KF_GUIDE_SCENES.length - 1, Math.floor(kfGuideElapsed / KF_GUIDE_SCENE_SEC));
    const nextIdx = Math.max(0, Math.min(KF_GUIDE_SCENES.length - 1, currentIdx + delta));
    kfGuideElapsed = nextIdx * KF_GUIDE_SCENE_SEC;
    kfGuideActiveScene = -1;
    syncGuideFrame(true);
}

function seekGuideTimeline(evt) {
    const bar = document.getElementById('kf-gp-progress-wrap');
    if (!bar || !evt) return;
    const rect = bar.getBoundingClientRect();
    if (!rect.width) return;
    const ratio = Math.max(0, Math.min(1, (evt.clientX - rect.left) / rect.width));
    kfGuideElapsed = ratio * KF_GUIDE_DURATION;
    kfGuideActiveScene = -1;
    syncGuideFrame(true);
}

function toggleGuideVoice() {
    kfGuideVoiceOn = !kfGuideVoiceOn;
    const btn = document.getElementById('kf-gp-voice-btn');
    if (btn) {
        btn.innerText = kfGuideVoiceOn ? 'Voice: On' : 'Voice: Off';
        btn.classList.toggle('is-active', kfGuideVoiceOn);
    }
    if (kfGuideVoiceOn && kfGuidePlaying) {
        speakGuideScene(Math.max(0, kfGuideActiveScene));
    } else {
        stopGuideSpeech();
    }
}

function switchGuideRole(role) {
    const buyerBtn = document.getElementById('kf-guide-tab-buyer');
    const sellerBtn = document.getElementById('kf-guide-tab-seller');
    const buyerPanel = document.getElementById('kf-guide-buyer-steps');
    const sellerPanel = document.getElementById('kf-guide-seller-steps');
    const isSeller = role === 'seller';
    if (buyerBtn) buyerBtn.classList.toggle('active', !isSeller);
    if (sellerBtn) sellerBtn.classList.toggle('active', isSeller);
    if (buyerPanel) buyerPanel.classList.toggle('hidden', isSeller);
    if (sellerPanel) sellerPanel.classList.toggle('hidden', !isSeller);
}

function openGuideModal() {
    if (typeof closeMoreDrawer === 'function') closeMoreDrawer();
    const modal = document.getElementById('kf-guide-modal');
    const wrap = document.getElementById('kf-guide-player-wrap');
    if (!modal) return;
    if (wrap) {
        const videoUrl = wrap.getAttribute('data-video-url') || '';
        const embedHtml = buildGuideEmbedHtml(videoUrl);
        if (embedHtml) {
            stopGuidePlayback();
            wrap.innerHTML = embedHtml;
        } else {
            renderBuiltInGuidePlayer(wrap);
            kfGuideElapsed = 0;
            kfGuideActiveScene = -1;
            startGuidePlayback();
        }
        wrap.classList.remove('hidden');
    }
    switchGuideRole('buyer');
    modal.classList.remove('hidden');
    document.body.style.overflow = 'hidden';
}

function closeGuideModal(e) {
    if (e && e.target !== e.currentTarget) return;
    stopGuidePlayback();
    kfGuideVoiceOn = false;
    const modal = document.getElementById('kf-guide-modal');
    const wrap = document.getElementById('kf-guide-player-wrap');
    if (wrap) wrap.innerHTML = '';
    if (modal) modal.classList.add('hidden');
    document.body.style.overflow = '';
}
