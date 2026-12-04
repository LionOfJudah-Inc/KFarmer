let verifiedResetToken = null;

function createIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return window.crypto.randomUUID();
    }
    return 'kf-' + Date.now() + '-' + Math.random().toString(36).slice(2);
}

function setForgotStatus(message, isOk) {
    const statusEl = document.getElementById('kf_forgot_status_msg');
    if (!statusEl) return;
    statusEl.innerText = message;
    statusEl.classList.remove('hidden', 'ok', 'err');
    statusEl.classList.add(isOk ? 'ok' : 'err');
}

function clearForgotStatus() {
    const statusEl = document.getElementById('kf_forgot_status_msg');
    if (!statusEl) return;
    statusEl.innerText = '';
    statusEl.classList.add('hidden');
    statusEl.classList.remove('ok', 'err');
}

document.addEventListener('DOMContentLoaded', () => {
    const params = new URLSearchParams(window.location.search);
    const infoMsg = document.getElementById('kf_login_info_msg');
    if (params.get('verified') && infoMsg) {
        infoMsg.style.display = 'block';
        infoMsg.innerText = "Email verified successfully! You can now sign in to KFarmer.";
    } else if (params.get('registered') && infoMsg) {
        infoMsg.style.display = 'block';
        infoMsg.innerText = "Account created successfully! Please sign in with your email or phone number and password.";
    }

    const loginForm = document.getElementById('kfarmer-login-form');
    const forgotPanel = document.getElementById('kf-forgot-panel');
    const headingEl = document.getElementById('kf_panel_heading');
    const subEl = document.getElementById('kf_panel_sub');
    const openForgotBtn = document.getElementById('kf-open-forgot-btn');
    const backToLoginBtn = document.getElementById('kf-back-to-login-btn');
    const sendOtpBtn = document.getElementById('kf-send-otp-btn');
    const verifyOtpBtn = document.getElementById('kf-verify-otp-btn');
    const resendOtpBtn = document.getElementById('kf-resend-otp-btn');
    const confirmResetBtn = document.getElementById('kf-confirm-reset-btn');
    const step1 = document.getElementById('kf-forgot-step-1');
    const step2 = document.getElementById('kf-forgot-step-2');
    const step3 = document.getElementById('kf-forgot-step-3');

    function resetForgotViews() {
        verifiedResetToken = null;
        if (step1) step1.classList.remove('hidden');
        if (step2) step2.classList.add('hidden');
        if (step3) step3.classList.add('hidden');
        const otpInput = document.getElementById('kf_reset_otp');
        const npInput = document.getElementById('kf_reset_new_password');
        const cpInput = document.getElementById('kf_reset_confirm_password');
        if (otpInput) otpInput.value = '';
        if (npInput) npInput.value = '';
        if (cpInput) cpInput.value = '';
    }

    if (openForgotBtn) {
        openForgotBtn.addEventListener('click', () => {
            loginForm.classList.add('hidden');
            forgotPanel.classList.remove('hidden');
            resetForgotViews();
            clearForgotStatus();
            if (headingEl) headingEl.innerText = 'Reset Your Password';
            if (subEl) subEl.innerText = 'Enter your email or phone number to receive a 6-digit OTP code.';
            const loginIdent = document.getElementById('kf_user_email').value.trim();
            if (loginIdent) {
                document.getElementById('kf_forgot_email').value = loginIdent;
            }
        });
    }

    if (backToLoginBtn) {
        backToLoginBtn.addEventListener('click', () => {
            forgotPanel.classList.add('hidden');
            loginForm.classList.remove('hidden');
            resetForgotViews();
            clearForgotStatus();
            if (headingEl) headingEl.innerText = 'Access Your Account';
            if (subEl) subEl.innerText = 'Sign in to message sellers, post ads and track orders.';
        });
    }

    async function requestForgotOtp(triggerBtn) {
        const identVal = document.getElementById('kf_forgot_email').value.trim();
        const channelVal = document.getElementById('kf_forgot_channel')?.value || 'auto';
        if (!identVal) {
            setForgotStatus('Please enter your email address or phone number.', false);
            return;
        }

        verifiedResetToken = null;
        if (step3) step3.classList.add('hidden');

        if (triggerBtn) {
            triggerBtn.disabled = true;
            triggerBtn.innerText = 'Sending Code...';
        }
        clearForgotStatus();

        try {
            const res = await fetch('/api/auth/forgot-password', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Idempotency-Key': createIdempotencyKey()
                },
                body: JSON.stringify({ identifier: identVal, channel: channelVal })
            });
            const data = await res.json();
            if (res.ok) {
                setForgotStatus(data.message || '6-digit reset code sent.', true);
                if (step2) step2.classList.remove('hidden');
                if (subEl) subEl.innerText = 'Enter your 6-digit OTP code below to unlock password reset.';
                const otpInput = document.getElementById('kf_reset_otp');
                if (otpInput) otpInput.focus();
            } else {
                setForgotStatus(data.error || 'Could not send reset code.', false);
            }
        } catch (err) {
            setForgotStatus('Network connection failed. Check if server is running.', false);
        } finally {
            if (triggerBtn) {
                triggerBtn.disabled = false;
                triggerBtn.innerText = triggerBtn.id === 'kf-resend-otp-btn'
                    ? 'Resend OTP Code'
                    : 'Send 6-Digit Reset Code';
            }
        }
    }

    if (sendOtpBtn) {
        sendOtpBtn.addEventListener('click', () => requestForgotOtp(sendOtpBtn));
    }

    if (resendOtpBtn) {
        resendOtpBtn.addEventListener('click', () => requestForgotOtp(resendOtpBtn));
    }

    if (verifyOtpBtn) {
        verifyOtpBtn.addEventListener('click', async () => {
            const identVal = document.getElementById('kf_forgot_email').value.trim();
            const otpVal = document.getElementById('kf_reset_otp').value.trim();

            if (!identVal || !otpVal) {
                setForgotStatus('Please enter the 6-digit OTP code first.', false);
                return;
            }

            verifyOtpBtn.disabled = true;
            verifyOtpBtn.innerText = 'Verifying OTP...';
            clearForgotStatus();

            try {
                const res = await fetch('/api/auth/verify-reset-otp', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Idempotency-Key': createIdempotencyKey()
                    },
                    body: JSON.stringify({ identifier: identVal, otp: otpVal })
                });
                const data = await res.json();
                if (res.ok && data.reset_token) {
                    verifiedResetToken = data.reset_token;
                    if (step2) step2.classList.add('hidden');
                    if (step3) step3.classList.remove('hidden');
                    if (subEl) subEl.innerText = 'OTP verified! Enter and confirm your new password.';
                    setForgotStatus(data.message || 'OTP verified! You can now set your new password.', true);
                    const npInput = document.getElementById('kf_reset_new_password');
                    if (npInput) npInput.focus();
                } else {
                    verifiedResetToken = null;
                    if (step3) step3.classList.add('hidden');
                    setForgotStatus(data.error || 'Invalid or expired OTP code.', false);
                }
            } catch (err) {
                setForgotStatus('Network connection failed. Check if server is running.', false);
            } finally {
                verifyOtpBtn.disabled = false;
                verifyOtpBtn.innerText = 'Verify OTP Code';
            }
        });
    }

    if (confirmResetBtn) {
        confirmResetBtn.addEventListener('click', async () => {
            const identVal = document.getElementById('kf_forgot_email').value.trim();
            const newPwd = document.getElementById('kf_reset_new_password').value;
            const confirmPwd = document.getElementById('kf_reset_confirm_password').value;

            if (!verifiedResetToken) {
                setForgotStatus('Please verify your 6-digit OTP code first.', false);
                if (step3) step3.classList.add('hidden');
                if (step2) step2.classList.remove('hidden');
                return;
            }
            if (!newPwd || newPwd.length < 6) {
                setForgotStatus('New password must be at least 6 characters.', false);
                return;
            }
            if (newPwd !== confirmPwd) {
                setForgotStatus('Passwords do not match.', false);
                return;
            }

            confirmResetBtn.disabled = true;
            confirmResetBtn.innerText = 'Saving New Password...';
            clearForgotStatus();

            try {
                const res = await fetch('/api/auth/reset-password', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Idempotency-Key': createIdempotencyKey()
                    },
                    body: JSON.stringify({
                        reset_token: verifiedResetToken,
                        new_password: newPwd
                    })
                });
                const data = await res.json();
                if (res.ok) {
                    resetForgotViews();
                    forgotPanel.classList.add('hidden');
                    loginForm.classList.remove('hidden');
                    if (headingEl) headingEl.innerText = 'Access Your Account';
                    if (subEl) subEl.innerText = 'Sign in to message sellers, post ads and track orders.';
                    document.getElementById('kf_user_email').value = identVal;

                    const infoMsg = document.getElementById('kf_login_info_msg');
                    if (infoMsg) {
                        infoMsg.style.display = 'block';
                        infoMsg.innerText = data.message || 'Password reset successfully! You can now sign in.';
                    }
                } else {
                    setForgotStatus(data.error || 'Failed to reset password.', false);
                }
            } catch (err) {
                setForgotStatus('Network connection failed. Check if server is running.', false);
            } finally {
                confirmResetBtn.disabled = false;
                confirmResetBtn.innerText = 'Save New Password';
            }
        });
    }
});

document.getElementById('kfarmer-login-form').addEventListener('submit', async function(event) {
    // Stop the browser from reloading the page
    event.preventDefault();
    
    const identValue = document.getElementById('kf_user_email').value;
    const passwordValue = document.getElementById('kf_user_password').value;
    const errorDisplay = document.getElementById('kf_login_error_msg');
    
    try {
        // Talk to the backend API we built
        const serverResponse = await fetch('/api/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ identifier: identValue, email: identValue, password: passwordValue })
        });
        
        const responseData = await serverResponse.json();
        
        if (serverResponse.ok) {
            // Victory: Save tokens securely in browser memory
            localStorage.setItem('kfarmer_access', responseData.access_token);
            localStorage.setItem('kfarmer_refresh', responseData.refresh_token);
            
            // PHASE 3 SMART REDIRECT: Send Admins straight to God-Mode
            try {
                let payload = JSON.parse(window.atob(responseData.access_token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
                if (payload.role === 'admin') {
                    window.location.href = '/admin';
                    return;
                }
            } catch(e) {}
            
            // Redirect regular users to intended page or catalog
            const nextUrl = new URLSearchParams(window.location.search).get('next');
            window.location.href = (nextUrl && nextUrl.startsWith('/')) ? nextUrl : '/'; 
        } else {
            // Display backend security errors (e.g. "Invalid credentials")
            errorDisplay.style.display = 'block';
            errorDisplay.innerText = responseData.error || 'Authentication failed.';
        }
    } catch (err) {
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = 'Network connection failed. Check if server is running.';
    }
});
