"""
JWT Authentication
"""
import jwt
import datetime
from functools import wraps
from flask import request, jsonify, g
from app.config import Config
from app.database import get_cursor


def create_token(user_id: int, role: str) -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "sub": str(user_id),   # JWT spec requires sub to be a string
        "role": role,
        "iat": now,
        "exp": now + datetime.timedelta(hours=Config.JWT_EXPIRY_HOURS),
    }
    return jwt.encode(payload, Config.JWT_SECRET, algorithm=Config.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    return jwt.decode(token, Config.JWT_SECRET, algorithms=[Config.JWT_ALGORITHM])


def auth_required(f):
    """Decorator: requires a valid Bearer token."""

    @wraps(f)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Missing or invalid token"}), 401
        try:
            payload = decode_token(auth_header.split(" ", 1)[1])
            g.user_id = int(payload["sub"])
            g.user_role = payload["role"]
        except jwt.ExpiredSignatureError:
            return jsonify({"error": "Token expired"}), 401
        except jwt.InvalidTokenError:
            return jsonify({"error": "Invalid token"}), 401
        return f(*args, **kwargs)

    return wrapper


def admin_required(f):
    """Decorator: requires admin role."""

    @wraps(f)
    @auth_required
    def wrapper(*args, **kwargs):
        if g.user_role != "admin":
            return jsonify({"error": "Admin access required"}), 403
        return f(*args, **kwargs)

    return wrapper
