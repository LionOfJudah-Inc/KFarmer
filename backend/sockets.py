from datetime import datetime, timezone
import threading
import time
import jwt
from flask import request
from flask_socketio import emit, join_room
from models import db, ChatMessage, ChatThread, User, SellerProfile, UserBlock, TokenBlocklist
from utils import SECRET_KEY


def _decode_active_socket_user(token):
    """Validate an access JWT, ensure it is unrevoked, and return active non-deleted user_id or None."""
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        if payload.get("type") != "access":
            return None
        jti = payload.get("jti")
        if jti and TokenBlocklist.query.filter_by(jti=jti).first():
            return None
        uid = int(payload["sub"])
    except Exception:
        return None
    user = User.query.get(uid)
    if not user or not user.is_active or getattr(user, "is_deleted", False):
        return None
    return user.id


def _socket_is_participant(thread, user_id):
    if not thread or not user_id:
        return False
    if int(thread.buyer_id) == int(user_id):
        return True
    sp = SellerProfile.query.get(thread.seller_id)
    return bool(sp and int(sp.user_id) == int(user_id))


def _socket_is_blocked(thread, sender_user_id):
    if not thread or not sender_user_id:
        return False
    sp = SellerProfile.query.get(thread.seller_id)
    partner_uid = sp.user_id if (int(thread.buyer_id) == int(sender_user_id) and sp) else thread.buyer_id
    if not partner_uid:
        return False
    blk = UserBlock.query.filter(
        ((UserBlock.blocker_id == sender_user_id) & (UserBlock.blocked_id == partner_uid))
        | ((UserBlock.blocker_id == partner_uid) & (UserBlock.blocked_id == sender_user_id))
    ).first()
    return blk is not None

_PRESENCE_LOCK = threading.Lock()
_SOCKETIO_REF = None
ONLINE_USERS = {}
SID_TO_USER = {}
USER_LAST_SEEN = {}
ACTIVE_SITE_SESSIONS = {}
_ACTIVE_TTL_SECONDS = 120
_MAX_ACTIVE_SESSIONS = 5000


def _prune_expired_site_sessions(now_mono=None):
    if now_mono is None:
        now_mono = time.monotonic()
    cutoff = now_mono - _ACTIVE_TTL_SECONDS
    expired = [k for k, v in ACTIVE_SITE_SESSIONS.items() if v.get("ts", 0) < cutoff]
    for k in expired:
        ACTIVE_SITE_SESSIONS.pop(k, None)


def record_site_activity(session_key, user_id=None, path=None):
    """Record a recent active page or API heartbeat for live pulse detection."""
    if not session_key:
        return
    now_mono = time.monotonic()
    with _PRESENCE_LOCK:
        _prune_expired_site_sessions(now_mono)
        if len(ACTIVE_SITE_SESSIONS) >= _MAX_ACTIVE_SESSIONS:
            ACTIVE_SITE_SESSIONS.clear()
        ACTIVE_SITE_SESSIONS[str(session_key)] = {
            "ts": now_mono,
            "user_id": int(user_id) if user_id else None,
            "path": (path or "")[:120],
        }


def is_user_active_on_site(user_id):
    """Return True if the user is connected via SocketIO or sent a recent heartbeat."""
    if not user_id:
        return False
    uid = int(user_id)
    now_mono = time.monotonic()
    with _PRESENCE_LOCK:
        if len(ONLINE_USERS.get(uid, ())) > 0:
            return True
        _prune_expired_site_sessions(now_mono)
        return f"user:{uid}" in ACTIVE_SITE_SESSIONS


def get_live_site_pulse_counts():
    """Return active member, guest, and combined live online visitor counts."""
    now_mono = time.monotonic()
    with _PRESENCE_LOCK:
        _prune_expired_site_sessions(now_mono)
        member_ids = {uid for uid, sids in ONLINE_USERS.items() if sids}
        guest_keys = set()
        for key, info in ACTIVE_SITE_SESSIONS.items():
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


def is_user_online(user_id):
    """Return True if the user currently has at least one active socket session."""
    if not user_id:
        return False
    with _PRESENCE_LOCK:
        return len(ONLINE_USERS.get(int(user_id), ())) > 0


def get_last_seen_iso(user_id):
    """Return ISO UTC timestamp of when the user was last seen offline, or None."""
    if not user_id:
        return None
    with _PRESENCE_LOCK:
        dt = USER_LAST_SEEN.get(int(user_id))
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def emit_to_room(event_name, payload, room_id):
    """Emit a Socket.IO event safely to a chat room from REST endpoints."""
    if _SOCKETIO_REF is None or room_id is None:
        return
    try:
        _SOCKETIO_REF.emit(event_name, payload, room=str(room_id))
    except Exception:
        pass


def init_sockets(socketio):
    global _SOCKETIO_REF
    _SOCKETIO_REF = socketio

    @socketio.on("identify")
    def on_identify(data):
        token = (data or {}).get("token")
        user_id = _decode_active_socket_user(token)
        if not user_id:
            return

        sid = request.sid
        with _PRESENCE_LOCK:
            SID_TO_USER[sid] = user_id
            sids = ONLINE_USERS.setdefault(user_id, set())
            sids.add(sid)
            USER_LAST_SEEN.pop(user_id, None)

        emit("presence_update", {"user_id": user_id, "online": True, "last_seen": None}, broadcast=True)

    @socketio.on("disconnect")
    def on_disconnect():
        sid = request.sid
        user_id = None
        last_seen_iso = None
        went_offline = False

        with _PRESENCE_LOCK:
            user_id = SID_TO_USER.pop(sid, None)
            if user_id is not None:
                sids = ONLINE_USERS.get(user_id)
                if sids:
                    sids.discard(sid)
                    if not sids:
                        ONLINE_USERS.pop(user_id, None)
                        now_utc = datetime.now(timezone.utc)
                        USER_LAST_SEEN[user_id] = now_utc
                        last_seen_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                        went_offline = True

        if went_offline and user_id is not None:
            emit(
                "presence_update",
                {"user_id": user_id, "online": False, "last_seen": last_seen_iso},
                broadcast=True,
            )

    @socketio.on("join")
    def on_join(data):
        token = (data or {}).get("token")
        room_raw = (data or {}).get("room")
        user_id = _decode_active_socket_user(token)
        if not user_id or not room_raw:
            emit("error", {"msg": "Unauthorized room access"})
            return
        try:
            thread_id = int(room_raw)
        except Exception:
            emit("error", {"msg": "Unauthorized room access"})
            return

        thread = ChatThread.query.get(thread_id)
        if not _socket_is_participant(thread, user_id):
            emit("error", {"msg": "Forbidden: You are not a participant in this chat."})
            return
        join_room(str(thread_id))

    @socketio.on("typing")
    def on_typing(data):
        token = (data or {}).get("token")
        thread_id = (data or {}).get("thread_id")
        user_id = _decode_active_socket_user(token)
        if not user_id or not thread_id:
            return
        try:
            tid = int(thread_id)
        except Exception:
            return

        thread = ChatThread.query.get(tid)
        if not _socket_is_participant(thread, user_id):
            return

        emit(
            "user_typing",
            {
                "thread_id": tid,
                "user_id": user_id,
                "is_typing": bool((data or {}).get("is_typing")),
            },
            room=str(tid),
            include_self=False,
        )

    @socketio.on("send_message")
    def handle_message(data):
        token = (data or {}).get("token")
        if not token:
            emit("error", {"msg": "Unauthorized"})
            return

        user_id = _decode_active_socket_user(token)
        if not user_id:
            emit("error", {"msg": "Invalid or revoked token"})
            return

        thread_id = (data or {}).get("thread_id")
        message = ((data or {}).get("message") or "").strip()
        image_filename = ((data or {}).get("image_filename") or "").strip() or None
        attachment_type = ((data or {}).get("attachment_type") or "").strip() or None
        attachment_name = ((data or {}).get("attachment_name") or "").strip() or None

        if image_filename and not attachment_type:
            attachment_type = "image"

        if not thread_id or (not message and not image_filename):
            return

        try:
            tid = int(thread_id)
        except (TypeError, ValueError):
            return

        thread = ChatThread.query.get(tid)
        if not _socket_is_participant(thread, user_id):
            emit("error", {"msg": "Forbidden: You are not a participant in this chat."})
            return

        if _socket_is_blocked(thread, user_id):
            emit("error", {"msg": "Messaging disabled because one participant has blocked the other."})
            return

        now_utc = datetime.now(timezone.utc)
        new_msg = ChatMessage(
            thread_id=tid,
            sender_id=user_id,
            message=message,
            image_filename=image_filename,
            attachment_type=attachment_type,
            attachment_name=attachment_name,
            is_read=False,
            created_at=now_utc,
        )
        db.session.add(new_msg)
        thread.updated_at = now_utc
        db.session.commit()

        att_url = f"/api/chat/file/{image_filename}" if image_filename else None
        emit(
            "receive_message",
            {
                "id": new_msg.id,
                "sender_id": user_id,
                "message": message,
                "image_filename": image_filename,
                "image_url": (f"/api/chat/image/{image_filename}" if (image_filename and attachment_type == "image") else None),
                "attachment_type": attachment_type,
                "attachment_name": attachment_name,
                "attachment_url": att_url,
                "thread_id": tid,
                "created_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            room=str(tid),
        )
