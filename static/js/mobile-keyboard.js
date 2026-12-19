/* ==========================================================================
   mobile-keyboard.js - Dismiss soft keyboard on mobile Back button / swipe
   ========================================================================== */
(function () {
    'use strict';

    const isMobileDevice =
        (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) ||
        /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '');

    if (!isMobileDevice) return;

    const NON_TEXT_INPUT_TYPES = new Set([
        'button',
        'submit',
        'reset',
        'checkbox',
        'radio',
        'file',
        'range',
        'color',
        'hidden',
        'image'
    ]);

    function isTextEditable(el) {
        if (!el || el.nodeType !== 1) return false;
        if (el.disabled || el.readOnly) return false;
        if (el.isContentEditable) return true;
        if (el.tagName === 'TEXTAREA') return true;
        if (el.tagName === 'INPUT') {
            const inputType = String(el.type || 'text').toLowerCase();
            return !NON_TEXT_INPUT_TYPES.has(inputType);
        }
        return false;
    }

    let guardActive = false;
    let suppressNextPop = false;
    let suppressResetTimer = null;
    let blurCleanupTimer = null;
    let activeInput = null;
    let isUnloading = false;
    let navLinkOrFormUntil = 0;
    let baselineViewportHeight =
        (window.visualViewport && window.visualViewport.height) || window.innerHeight || 0;
    let keyboardVisiblyOpened = false;

    function dismissActiveKeyboard() {
        if (isTextEditable(document.activeElement)) {
            try {
                document.activeElement.blur();
            } catch (e) {}
        } else if (activeInput && typeof activeInput.blur === 'function') {
            try {
                activeInput.blur();
            } catch (e) {}
        }
        activeInput = null;

        if (navigator.virtualKeyboard && typeof navigator.virtualKeyboard.hide === 'function') {
            try {
                navigator.virtualKeyboard.hide();
            } catch (e) {}
        }
    }

    function pushGuardEntry() {
        if (guardActive || isUnloading) return;
        if (!window.history || typeof window.history.pushState !== 'function') return;

        const currentState = window.history.state;
        if (!(currentState && currentState.__kfKeyboardGuard === true)) {
            const nextState =
                currentState && typeof currentState === 'object'
                    ? Object.assign({}, currentState, { __kfKeyboardGuard: true })
                    : { __kfKeyboardGuard: true };
            window.history.pushState(nextState, '', window.location.href);
        }
        guardActive = true;
    }

    function cleanupGuardEntry() {
        if (!guardActive || isUnloading) return;
        const currentState = window.history.state;
        if (!(currentState && currentState.__kfKeyboardGuard === true)) {
            guardActive = false;
            return;
        }
        guardActive = false;
        suppressNextPop = true;
        if (suppressResetTimer) clearTimeout(suppressResetTimer);
        suppressResetTimer = setTimeout(() => {
            suppressNextPop = false;
            suppressResetTimer = null;
        }, 400);
        window.history.back();
    }

    document.addEventListener(
        'focusin',
        (e) => {
            if (!isTextEditable(e.target)) return;
            if (blurCleanupTimer) {
                clearTimeout(blurCleanupTimer);
                blurCleanupTimer = null;
            }
            activeInput = e.target;
            if (!guardActive && window.visualViewport) {
                baselineViewportHeight = Math.max(
                    baselineViewportHeight,
                    window.visualViewport.height
                );
            }
            pushGuardEntry();
        },
        true
    );

    document.addEventListener(
        'focusout',
        (e) => {
            if (!isTextEditable(e.target)) return;
            if (blurCleanupTimer) clearTimeout(blurCleanupTimer);
            blurCleanupTimer = setTimeout(() => {
                blurCleanupTimer = null;
                if (isUnloading || isTextEditable(document.activeElement)) return;
                activeInput = null;
                keyboardVisiblyOpened = false;
                if (Date.now() >= navLinkOrFormUntil) {
                    cleanupGuardEntry();
                }
            }, 180);
        },
        true
    );

    document.addEventListener(
        'pointerdown',
        (e) => {
            if (
                e.target &&
                e.target.closest &&
                e.target.closest('a[href], input[type="submit"], button[type="submit"]')
            ) {
                navLinkOrFormUntil = Date.now() + 1200;
            }
        },
        true
    );

    document.addEventListener(
        'submit',
        () => {
            navLinkOrFormUntil = Date.now() + 1500;
        },
        true
    );

    window.addEventListener('popstate', () => {
        if (suppressNextPop) {
            suppressNextPop = false;
            if (suppressResetTimer) {
                clearTimeout(suppressResetTimer);
                suppressResetTimer = null;
            }
            return;
        }
        if (guardActive) {
            guardActive = false;
            keyboardVisiblyOpened = false;
            if (blurCleanupTimer) {
                clearTimeout(blurCleanupTimer);
                blurCleanupTimer = null;
            }
            dismissActiveKeyboard();
        }
    });

    if (window.visualViewport) {
        window.visualViewport.addEventListener('resize', () => {
            const h = window.visualViewport.height;
            if (!guardActive) {
                baselineViewportHeight = Math.max(baselineViewportHeight, h);
                return;
            }
            if (baselineViewportHeight - h >= 120) {
                keyboardVisiblyOpened = true;
            } else if (keyboardVisiblyOpened && baselineViewportHeight - h <= 80) {
                keyboardVisiblyOpened = false;
                dismissActiveKeyboard();
                if (Date.now() >= navLinkOrFormUntil) {
                    cleanupGuardEntry();
                }
            }
        });
    }

    window.addEventListener('orientationchange', () => {
        keyboardVisiblyOpened = false;
        setTimeout(() => {
            baselineViewportHeight =
                (window.visualViewport && window.visualViewport.height) || window.innerHeight || 0;
        }, 350);
    });

    window.addEventListener('pagehide', () => {
        isUnloading = true;
        if (blurCleanupTimer) {
            clearTimeout(blurCleanupTimer);
            blurCleanupTimer = null;
        }
    });

    window.addEventListener('beforeunload', () => {
        isUnloading = true;
        if (blurCleanupTimer) {
            clearTimeout(blurCleanupTimer);
            blurCleanupTimer = null;
        }
    });

    document.addEventListener('click', (e) => {
        if (!isTextEditable(document.activeElement)) return;
        const target = e.target;
        if (!target || isTextEditable(target)) return;
        if (
            target.closest &&
            target.closest(
                'input, textarea, select, label, button, a, [role="button"], [contenteditable="true"]'
            )
        ) {
            return;
        }
        dismissActiveKeyboard();
    });
})();
