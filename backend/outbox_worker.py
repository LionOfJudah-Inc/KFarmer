from datetime import datetime, timedelta, timezone
import threading

from mailer import deliver_outbox_message
from models import OutboxMessage, db
from observability import logger

_WORKER_LOCK = threading.Lock()
_STARTED_APPS = set()


def process_pending_outbox(batch_size=20):
    """Process due undispatched OutboxMessage rows outside transaction locks."""
    now_utc = datetime.now(timezone.utc)
    rows = (
        OutboxMessage.query.filter(
            OutboxMessage.is_dispatched == False,
            OutboxMessage.attempts < 5,
            db.or_(OutboxMessage.next_retry_at.is_(None), OutboxMessage.next_retry_at <= now_utc),
        )
        .order_by(OutboxMessage.id.asc())
        .limit(batch_size)
        .all()
    )
    dispatched_count = 0
    for row in rows:
        ok = deliver_outbox_message(row.id)
        if ok:
            dispatched_count += 1
        else:
            refreshed = db.session.get(OutboxMessage, row.id)
            if refreshed and not refreshed.is_dispatched:
                backoff_sec = min(300, 10 * (2 ** max(0, int(refreshed.attempts or 1) - 1)))
                refreshed.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=backoff_sec)
                db.session.commit()
    return dispatched_count


def start_outbox_worker(app, poll_interval=5.0):
    """Launch a background daemon thread polling the transactional outbox."""
    app_id = id(app)
    with _WORKER_LOCK:
        if app_id in _STARTED_APPS:
            return None
        _STARTED_APPS.add(app_id)

    stop_evt = threading.Event()

    def _loop():
        while not stop_evt.is_set():
            try:
                with app.app_context():
                    process_pending_outbox()
            except Exception as exc:
                logger.warning(f"Outbox worker cycle error: {exc}")
            stop_evt.wait(poll_interval)

    thread = threading.Thread(target=_loop, daemon=True, name="kfarmer-outbox-worker")
    thread.start()
    return thread
