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
        infoMsg.innerText = "Account created successfully! Please sign in with your email and password to access the marketplace.";
    }

    const loginForm = document.getElementById('kfarmer-login-form');
    const forgotPanel = document.getElementById('kf-forgot-panel');
    const headingEl = document.getElementById('kf_panel_heading');
    const subEl = document.getElementById('kf_panel_sub');
    const openForgotBtn = document.getElementById('kf-open-forgot-btn');
    const backToLoginBtn = document.getElementById('kf-back-to-login-btn');
    const sendOtpBtn = document.getElementById('kf-send-otp-btn');
    const confirmResetBtn = document.getElementById('kf-confirm-reset-btn');
    const step1 = document.getElementById('kf-forgot-step-1');
    const step2 = document.getElementById('kf-forgot-step-2');

    if (openForgotBtn) {
        openForgotBtn.addEventListener('click', () => {
            loginForm.classList.add('hidden');
            forgotPanel.classList.remove('hidden');
            step1.classList.remove('hidden');
            step2.classList.add('hidden');
            clearForgotStatus();
            if (headingEl) headingEl.innerText = 'Reset Your Password';
            if (subEl) subEl.innerText = 'Enter your email address to receive a 6-digit verification code.';
            const loginEmail = document.getElementById('kf_user_email').value.trim();
            if (loginEmail) {
                document.getElementById('kf_forgot_email').value = loginEmail;
            }
        });
    }

    if (backToLoginBtn) {
        backToLoginBtn.addEventListener('click', () => {
            forgotPanel.classList.add('hidden');
            loginForm.classList.remove('hidden');
            clearForgotStatus();
            if (headingEl) headingEl.innerText = 'Access Your Account';
            if (subEl) subEl.innerText = 'Sign in to message sellers, post ads and track orders.';
        });
    }

    if (sendOtpBtn) {
        sendOtpBtn.addEventListener('click', async () => {
            const emailVal = document.getElementById('kf_forgot_email').value.trim();
            if (!emailVal) {
                setForgotStatus('Please enter your account email address.', false);
                return;
            }

            sendOtpBtn.disabled = true;
            sendOtpBtn.innerText = 'Sending Code...';
            clearForgotStatus();

            try {
                const res = await fetch('/api/auth/forgot-password', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Idempotency-Key': createIdempotencyKey()
                    },
                    body: JSON.stringify({ email: emailVal })
                });
                const data = await res.json();
                if (res.ok) {
                    setForgotStatus(data.message || '6-digit reset code sent. Check your email.', true);
                    step2.classList.remove('hidden');
                } else {
                    setForgotStatus(data.error || 'Could not send reset code.', false);
                }
            } catch (err) {
                setForgotStatus('Network connection failed. Check if server is running.', false);
            } finally {
                sendOtpBtn.disabled = false;
                sendOtpBtn.innerText = 'Send 6-Digit Reset Code';
            }
        });
    }

    if (confirmResetBtn) {
        confirmResetBtn.addEventListener('click', async () => {
            const emailVal = document.getElementById('kf_forgot_email').value.trim();
            const otpVal = document.getElementById('kf_reset_otp').value.trim();
            const newPwd = document.getElementById('kf_reset_new_password').value;
            const confirmPwd = document.getElementById('kf_reset_confirm_password').value;

            if (!emailVal || !otpVal || !newPwd) {
                setForgotStatus('Please fill in your email, 6-digit OTP code, and new password.', false);
                return;
            }
            if (newPwd.length < 6) {
                setForgotStatus('New password must be at least 6 characters.', false);
                return;
            }
            if (newPwd !== confirmPwd) {
                setForgotStatus('Passwords do not match.', false);
                return;
            }

            confirmResetBtn.disabled = true;
            confirmResetBtn.innerText = 'Resetting Password...';
            clearForgotStatus();

            try {
                const res = await fetch('/api/auth/reset-password', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Idempotency-Key': createIdempotencyKey()
                    },
                    body: JSON.stringify({
                        email: emailVal,
                        otp: otpVal,
                        new_password: newPwd
                    })
                });
                const data = await res.json();
                if (res.ok) {
                    document.getElementById('kf_reset_otp').value = '';
                    document.getElementById('kf_reset_new_password').value = '';
                    document.getElementById('kf_reset_confirm_password').value = '';
                    forgotPanel.classList.add('hidden');
                    loginForm.classList.remove('hidden');
                    if (headingEl) headingEl.innerText = 'Access Your Account';
                    if (subEl) subEl.innerText = 'Sign in to message sellers, post ads and track orders.';
                    document.getElementById('kf_user_email').value = emailVal;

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
                confirmResetBtn.innerText = 'Reset Password';
            }
        });
    }
});

document.getElementById('kfarmer-login-form').addEventListener('submit', async function(event) {
    // Stop the browser from reloading the page
    event.preventDefault();
    
    const emailValue = document.getElementById('kf_user_email').value;
    const passwordValue = document.getElementById('kf_user_password').value;
    const errorDisplay = document.getElementById('kf_login_error_msg');
    
    try {
        // Talk to the backend API we built
        const serverResponse = await fetch('/api/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ email: emailValue, password: passwordValue })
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
