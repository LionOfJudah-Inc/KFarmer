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
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ 
                full_name: fullNameValue,
                dob: dobValue,
                gender: genderValue,
                region: regionValue,
                email: emailValue, 
                password: passwordValue,
                terms_agreed: true
            })
        });
        
        const responseData = await serverResponse.json();
        
        if (serverResponse.ok) {
            // Do NOT auto-login. Redirect user to Login page first
            errorDisplay.style.color = 'var(--green-700)';
            errorDisplay.style.display = 'block';
            errorDisplay.innerText = "Account created successfully! Redirecting you to the Login page...";
            
            // Redirect to Login page after 1.2 seconds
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
