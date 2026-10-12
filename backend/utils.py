import jwt
from datetime import datetime, timezone, timedelta
from flask import request, jsonify
from functools import wraps
from models import User, TokenBlocklist

SECRET_KEY = "kfarmer_super_secret_phase3_v2"


def generate_tokens(user_id, role):
    # Generates Access (24h) and Refresh (14d) tokens
    access_token = jwt.encode(
        {
            "exp": datetime.now(timezone.utc) + timedelta(hours=24),
            "iat": datetime.now(timezone.utc),
            "sub": str(user_id),
            "role": role.value,
            "type": "access",
            "jti": "acc_" + str(datetime.now().timestamp()),
        },
        SECRET_KEY,
        algorithm="HS256",
    )
    refresh_token = jwt.encode(
        {
            "exp": datetime.now(timezone.utc) + timedelta(days=14),
            "iat": datetime.now(timezone.utc),
            "sub": str(user_id),
            "type": "refresh",
            "jti": "ref_" + str(datetime.now().timestamp()),
        },
        SECRET_KEY,
        algorithm="HS256",
    )
    return access_token, refresh_token


def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
        if not token:
            return jsonify({"error": "Token is missing! Unauthorized."}), 401
        try:
            data = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
            if (
                data.get("type") != "access"
                or TokenBlocklist.query.filter_by(jti=data["jti"]).first()
            ):
                return jsonify({"error": "Invalid token."}), 401
            current_user = User.query.get(data["sub"])
            if not current_user or not current_user.is_active:
                raise Exception("User not found")
        except Exception as e:
            return (
                jsonify({"error": f"Invalid token! Unauthorized. Exception: {str(e)}"}),
                401,
            )
        return f(current_user, *args, **kwargs)

    return decorated
