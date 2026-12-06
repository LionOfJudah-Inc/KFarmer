document.addEventListener('DOMContentLoaded', () => {
    const orderParam = new URLSearchParams(window.location.search).get('order_id');
    const orderInput = document.getElementById('kf_rev_order_id');
    if (orderParam && orderInput) {
        orderInput.value = orderParam;
    }
});

document.getElementById('kfarmer-review-form').addEventListener('submit', async function(event) {
    event.preventDefault();
    
    const orderId = document.getElementById('kf_rev_order_id').value;
    const rating = document.getElementById('kf_rev_rating').value;
    const comment = document.getElementById('kf_rev_comment').value;
    const msgDisplay = document.getElementById('kf_rev_msg');
    
    const token = localStorage.getItem('kfarmer_access');
    
    if (!token) {
        msgDisplay.style.color = 'red';
        msgDisplay.innerText = "You must be logged in to leave a review.";
        return;
    }
    
    try {
        const response = await fetch('/api/reviews', {
            method: 'POST',
            headers: { 
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}` 
            },
            // We force parseInt because the database strictly expects Integers!
            body: JSON.stringify({ 
                order_id: parseInt(orderId), 
                rating: parseInt(rating),
                comment: comment
            })
        });
        
        const data = await response.json();
        
        if (response.ok) {
            msgDisplay.style.color = 'green';
            msgDisplay.innerText = "Review submitted successfully! Thank you for the feedback.";
        } else {
            // This is where Rule 8 gets visually enforced if they cheat
            msgDisplay.style.color = 'red';
            msgDisplay.innerText = data.error || 'Failed to submit review.';
        }
    } catch (err) {
        msgDisplay.style.color = 'red';
        msgDisplay.innerText = 'Network error.';
    }
});