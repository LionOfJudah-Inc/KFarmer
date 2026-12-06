const RATING_LABELS = {
    1: '1 / 5 Stars — Poor',
    2: '2 / 5 Stars — Fair',
    3: '3 / 5 Stars — Good',
    4: '4 / 5 Stars — Very Good',
    5: '5 / 5 Stars — Excellent'
};

function setStarRating(val) {
    const score = Math.max(1, Math.min(5, parseInt(val) || 5));
    const hiddenInput = document.getElementById('kf_rev_rating');
    const labelEl = document.getElementById('kf-star-label');
    if (hiddenInput) hiddenInput.value = String(score);
    if (labelEl) labelEl.innerText = RATING_LABELS[score] || `${score} / 5 Stars`;
    document.querySelectorAll('#kf-star-picker .kf-star-btn').forEach(btn => {
        const bVal = parseInt(btn.getAttribute('data-value')) || 0;
        btn.classList.toggle('active', bVal <= score);
    });
}

document.addEventListener('DOMContentLoaded', () => {
    const params = new URLSearchParams(window.location.search);
    const orderParam = params.get('order_code') || params.get('order_id');
    const orderInput = document.getElementById('kf_rev_order_id');
    if (orderParam && orderInput) {
        orderInput.value = orderParam;
    }

    document.querySelectorAll('#kf-star-picker .kf-star-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            setStarRating(btn.getAttribute('data-value'));
        });
    });
    setStarRating(5);
});

document.getElementById('kfarmer-review-form').addEventListener('submit', async function(event) {
    event.preventDefault();

    const orderRef = (document.getElementById('kf_rev_order_id').value || '').trim();
    const rating = document.getElementById('kf_rev_rating').value;
    const comment = document.getElementById('kf_rev_comment').value;
    const msgDisplay = document.getElementById('kf_rev_msg');
    const linkWrap = document.getElementById('kf_rev_store_link_wrap');
    const linkEl = document.getElementById('kf_rev_store_link');

    const token = localStorage.getItem('kfarmer_access');
    if (!token) {
        msgDisplay.className = 'kf-msg kf-msg-err';
        msgDisplay.innerText = "You must be logged in to leave a review.";
        return;
    }

    if (linkWrap) linkWrap.classList.add('hidden');

    try {
        const response = await fetch('/api/reviews', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`
            },
            body: JSON.stringify({
                order_code: orderRef,
                order_id: orderRef,
                rating: parseInt(rating),
                comment: comment
            })
        });

        const data = await response.json();

        if (response.ok) {
            msgDisplay.className = 'kf-msg kf-msg-ok';
            msgDisplay.innerText = `Review published for ${data.order_code || orderRef}! Other buyers can now see it on the seller's storefront.`;
            if (linkWrap && linkEl && data.seller_id) {
                linkEl.href = `/store/${parseInt(data.seller_id)}#store-reviews`;
                linkWrap.classList.remove('hidden');
            }
        } else {
            msgDisplay.className = 'kf-msg kf-msg-err';
            msgDisplay.innerText = data.error || 'Failed to submit review.';
        }
    } catch (err) {
        msgDisplay.className = 'kf-msg kf-msg-err';
        msgDisplay.innerText = 'Network error.';
    }
});