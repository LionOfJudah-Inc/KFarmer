from flask_socketio import emit, join_room, leave_room
from models import db, ChatMessage, ChatThread
import jwt
from utils import SECRET_KEY


def init_sockets(socketio):

    @socketio.on("join")
    def on_join(data):
        room = str(data["room"])  # the thread_id
        join_room(room)

    @socketio.on("send_message")
    def handle_message(data):
        token = data.get("token")
        if not token:
            emit("error", {"msg": "Unauthorized"})
            return

        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
            user_id = payload["sub"]
        except:
            emit("error", {"msg": "Invalid token"})
            return

        thread_id = data.get("thread_id")
        message = data.get("message")

        if not thread_id or not message:
            return

        # Create message in DB
        new_msg = ChatMessage(thread_id=thread_id, sender_id=user_id, message=message)
        db.session.add(new_msg)
        db.session.commit()

        # Broadcast to room instantly
        emit(
            "receive_message",
            {"sender_id": user_id, "message": message, "thread_id": thread_id},
            room=str(thread_id),
        )
