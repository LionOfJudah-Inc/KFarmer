document.addEventListener('DOMContentLoaded', () => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('registered')) {
        const infoMsg = document.getElementById('kf_login_info_msg');
        if (infoMsg) {
            infoMsg.style.display = 'block';
            infoMsg.innerText = "Account created successfully! Please sign in with your email and password to access the marketplace.";
        }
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