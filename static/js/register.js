document.getElementById('kfarmer-register-form').addEventListener('submit', async function(event) {
    event.preventDefault();
    
    const fullNameValue = document.getElementById('kf_reg_fullname').value.trim();
    const dobValue = document.getElementById('kf_reg_dob').value;
    const genderValue = document.getElementById('kf_reg_gender').value;
    const regionValue = document.getElementById('kf_reg_region').value;
    const emailValue = document.getElementById('kf_reg_email').value.trim();
    const passwordValue = document.getElementById('kf_reg_password').value;
    const confirmValue = document.getElementById('kf_reg_confirm').value;
    const errorDisplay = document.getElementById('kf_reg_error_msg');
    
    // 1. Frontend validation: passwords match
    if (passwordValue !== confirmValue) {
        errorDisplay.style.color = 'var(--red-600)';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = "Passwords do not match!";
        return;
    }

    if (!regionValue) {
        errorDisplay.style.color = 'var(--red-600)';
        errorDisplay.style.display = 'block';
        errorDisplay.innerText = "Please select your region in Ghana.";
        return;
    }
    
    try {
        // 2. Shoot complete payload to our Python /api/register route
        const serverResponse = await fetch('/api/register', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ 
                full_name: fullNameValue,
                dob: dobValue,
                gender: genderValue,
                region: regionValue,
                email: emailValue, 
                password: passwordValue 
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