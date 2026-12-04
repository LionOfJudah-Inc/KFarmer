function createIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return window.crypto.randomUUID();
    }
    return 'kf-' + Date.now() + '-' + Math.random().toString(36).slice(2);
}

let pendingVerifyEmail = '';

function setVerifyStatus(message, isOk) {
    const el = document.getElementById('kf_verify_status_msg');
    if (!el) return;
    el.innerText = message;
    el.classList.remove('hidden', 'ok', 'err');
    el.classList.add(isOk ? 'ok' : 'err');
}

// Modal controls for Terms & Conditions
const termsModal = document.getElementById('kf-terms-modal');
const openTermsLink = document.getElementById('kf_open_terms_modal');
const closeTermsBtn = document.getElementById('kf_close_terms_modal_btn');
const modalDeclineBtn = document.getElementById('kf_modal_decline_btn');
const modalAcceptBtn = document.getElementById('kf_modal_accept_btn');
const termsCheckbox = document.getElementById('kf_reg_terms');
const errorDisplay = document.getElementById('kf_reg_error_msg');

function showTermsModal(e) {
    if (e) e.preventDefault();
    if (termsModal) termsModal.style.display = 'flex';
}

function hideTermsModal() {
    if (termsModal) termsModal.style.display = 'none';
}

if (openTermsLink) {
    openTermsLink.addEventListener('click', showTermsModal);
}
if (closeTermsBtn) {
    closeTermsBtn.addEventListener('click', hideTermsModal);
}
if (modalDeclineBtn) {
    modalDeclineBtn.addEventListener('click', hideTermsModal);
}
if (modalAcceptBtn) {
    modalAcceptBtn.addEventListener('click', function() {
        if (termsCheckbox) {
            termsCheckbox.checked = true;
        }
        if (errorDisplay) {
            errorDisplay.style.display = 'none';
        }
        hideTermsModal();
    });
}
if (termsModal) {
    termsModal.addEventListener('click', function(e) {
        if (e.target === termsModal) {
            hideTermsModal();
        }
    });
}

// Form Submission & Validation
document.getElementById('kfarmer-register-form').addEventListener('submit', async function(event) {
    event.preventDefault();
    
    const fullNameValue = document.getElementById('kf_reg_fullname').value.trim();
    const dobValue = document.getElementById('kf_reg_dob').value;
    const genderValue = document.getElementById('kf_reg_gender').value;
    const regionValue = document.getElementById('kf_reg_region').value;
    const emailValue = document.getElementById('kf_reg_email').value.trim();
    const phoneValue = document.getElementById('kf_reg_phone')?.value.trim() || '';
    const passwordValue = document.getElementById('kf_reg_password').value;
    const confirmValue = document.getElementById('kf_reg_confirm').value;
    const termsChecked = termsCheckbox ? termsCheckbox.checked : false;
    
    // 1. Passwords match check
    if (passwordValue !== confirmValue) {
        errorDisplay.style.color = 'var(--red-600)';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = "Passwords do not match!";
        return;
    }

    // 2. Region check
    if (!regionValue) {
        errorDisplay.style.color = 'var(--red-600)';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = "Please select your region in Ghana.";
        return;
    }

    // 3. Mandatory Terms & Conditions Agreement check
    if (!termsChecked) {
        errorDisplay.style.color = 'var(--red-600)';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = "You must read and agree to the Terms and Conditions before signing up.";
        if (termsCheckbox) termsCheckbox.focus();
        return;
    }
    
    try {
        // 4. Send complete payload with terms_agreed to Python /api/register route
        const serverResponse = await fetch('/api/register', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Idempotency-Key': createIdempotencyKey()
            },
            body: JSON.stringify({ 
                full_name: fullNameValue,
                dob: dobValue,
                gender: genderValue,
                region: regionValue,
                email: emailValue, 
                phone: phoneValue || undefined,
                password: passwordValue,
                terms_agreed: true
            })
        });
        
        const responseData = await serverResponse.json();
        
        if (serverResponse.ok) {
            if (responseData.requires_verification) {
                pendingVerifyEmail = responseData.email || emailValue.toLowerCase();
                const regForm = document.getElementById('kfarmer-register-form');
                const verifyPanel = document.getElementById('kf-verify-panel');
                const verifySub = document.getElementById('kf_verify_sub');
                if (regForm) regForm.classList.add('hidden');
                if (verifyPanel) verifyPanel.classList.remove('hidden');
                if (verifySub) verifySub.innerText = `Enter the 6-digit verification code sent to ${pendingVerifyEmail}.`;
                setVerifyStatus(responseData.message || 'Verification code sent. Check your inbox.', true);
                return;
            }

            // Redirect to Login page after 1.2 seconds
            errorDisplay.style.color = 'var(--green-700)';
            errorDisplay.style.display = 'block';
            errorDisplay.innerText = "Account created successfully! Redirecting you to the Login page...";
            setTimeout(() => { window.location.href = '/login?registered=true'; }, 1200);
        } else {
            errorDisplay.style.color = 'var(--red-600)';
            errorDisplay.style.display = 'block';
            errorDisplay.innerText = responseData.error || 'Registration failed.';
        }
    } catch (err) {
        errorDisplay.style.color = 'var(--red-600)';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = 'Network connection failed.';
    }
});

const verifyOtpBtn = document.getElementById('kf-verify-otp-btn');
const resendOtpBtn = document.getElementById('kf-resend-otp-btn');

if (verifyOtpBtn) {
    verifyOtpBtn.addEventListener('click', async () => {
        const otpVal = document.getElementById('kf_verify_otp').value.trim();
        if (!pendingVerifyEmail || !otpVal) {
            setVerifyStatus('Please enter the 6-digit verification code.', false);
            return;
        }
        verifyOtpBtn.disabled = true;
        verifyOtpBtn.innerText = 'Verifying...';
        try {
            const res = await fetch('/api/auth/verify-email', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Idempotency-Key': createIdempotencyKey()
                },
                body: JSON.stringify({ email: pendingVerifyEmail, otp: otpVal })
            });
            const data = await res.json();
            if (res.ok) {
                setVerifyStatus(data.message || 'Email verified! Redirecting to login...', true);
                setTimeout(() => { window.location.href = '/login?verified=true'; }, 1000);
            } else {
                setVerifyStatus(data.error || 'Verification failed.', false);
            }
        } catch (err) {
            setVerifyStatus('Network connection failed.', false);
        } finally {
            verifyOtpBtn.disabled = false;
            verifyOtpBtn.innerText = 'Verify Email';
        }
    });
}

if (resendOtpBtn) {
    resendOtpBtn.addEventListener('click', async () => {
        if (!pendingVerifyEmail) return;
        resendOtpBtn.disabled = true;
        resendOtpBtn.innerText = 'Sending...';
        try {
            const res = await fetch('/api/auth/resend-verification', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Idempotency-Key': createIdempotencyKey()
                },
                body: JSON.stringify({ email: pendingVerifyEmail })
            });
            const data = await res.json();
            if (res.ok) {
                setVerifyStatus(data.message || 'A fresh verification code has been sent.', true);
            } else {
                setVerifyStatus(data.error || data.message || 'Could not resend verification code.', false);
            }
        } catch (err) {
            setVerifyStatus('Network connection failed.', false);
        } finally {
            resendOtpBtn.disabled = false;
            resendOtpBtn.innerText = 'Resend Code';
        }
    });
}
