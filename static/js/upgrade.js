document.getElementById('kfarmer-upgrade-form').addEventListener('submit', async function(event) {
    event.preventDefault();
    
    const bizName = document.getElementById('kf_biz_name').value.trim();
    const bizType = document.getElementById('kf_biz_type').value;
    const bizRegion = document.getElementById('kf_biz_region').value;
    const bizTown = document.getElementById('kf_biz_town').value.trim();
    const msgDisplay = document.getElementById('kf_upgrade_msg');
    
    const token = localStorage.getItem('kfarmer_access');
    
    if (!token) {
        msgDisplay.style.color = 'var(--red-600)';
        msgDisplay.innerText = "You must be logged in to upgrade.";
        return;
    }

    if (!bizRegion) {
        msgDisplay.style.color = 'var(--red-600)';
        msgDisplay.innerText = "Please select your operating region in Ghana.";
        return;
    }
    
    msgDisplay.style.color = 'var(--ink-500)';
    msgDisplay.innerText = "Creating your seller profile...";

    try {
        const response = await fetch('/api/upgrade-seller', {
            method: 'POST',
            headers: { 
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}` 
            },
            body: JSON.stringify({
                business_name: bizName,
                seller_type: bizType,
                region: bizRegion,
                town: bizTown
            })
        });
        
        const data = await response.json();
        
        if (response.ok) {
            msgDisplay.style.color = 'var(--green-700)';
            msgDisplay.innerText = "Application submitted! Your seller upgrade is pending Admin approval. Redirecting to settings...";
            setTimeout(() => {
                window.location.href = '/settings?tab=store';
            }, 2000);
        } else {
            msgDisplay.style.color = 'var(--red-600)';
            msgDisplay.innerText = data.error || 'Upgrade failed.';
        }
    } catch (err) {
        msgDisplay.style.color = 'var(--red-600)';
        msgDisplay.innerText = 'Network error: could not connect to server.';
    }
});