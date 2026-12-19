from collections import OrderedDict
import threading
import time

_PRESENCE_LOCK = threading.Lock()
_ACTIVE_SESSIONS = OrderedDict()
_ACTIVE_TTL_SECONDS = 120
_MAX_ACTIVE_SESSIONS = 5000


def _prune_expired(now_mono=None):
    if now_mono is None:
        now_mono = time.monotonic()
    cutoff = now_mono - _ACTIVE_TTL_SECONDS
    expired = [k for k, v in _ACTIVE_SESSIONS.items() if v.get("ts", 0) < cutoff]
    for k in expired:
        _ACTIVE_SESSIONS.pop(k, None)


def record_site_activity(session_key, user_id=None, path=None):
    """Record a bounded heartbeat entry for live site pulse tracking."""
    if not session_key:
        return
    now_mono = time.monotonic()
    key = str(session_key)
    with _PRESENCE_LOCK:
        _prune_expired(now_mono)
        if key not in _ACTIVE_SESSIONS and len(_ACTIVE_SESSIONS) >= _MAX_ACTIVE_SESSIONS:
            _ACTIVE_SESSIONS.popitem(last=False)
        _ACTIVE_SESSIONS[key] = {
            "ts": now_mono,
            "user_id": int(user_id) if user_id else None,
            "path": (path or "")[:120],
        }
        _ACTIVE_SESSIONS.move_to_end(key)


def is_user_active_on_site(user_id):
    """Return True if the user sent a site heartbeat within the active TTL window."""
    if not user_id:
        return False
    now_mono = time.monotonic()
    with _PRESENCE_LOCK:
        _prune_expired(now_mono)
        return f"user:{int(user_id)}" in _ACTIVE_SESSIONS


def get_live_site_pulse_counts():
    """Return active member, guest, and total live site session counts."""
    now_mono = time.monotonic()
    with _PRESENCE_LOCK:
        _prune_expired(now_mono)
        member_ids = set()
        guest_keys = set()
        for key, info in _ACTIVE_SESSIONS.items():
            uid = info.get("user_id")
            if uid:
                member_ids.add(uid)
            else:
                guest_keys.add(key)
        return {
            "online_members": len(member_ids),
            "online_guests": len(guest_keys),
            "online_now": len(member_ids) + len(guest_keys),
        }
