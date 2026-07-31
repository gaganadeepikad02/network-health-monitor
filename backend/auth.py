"""
auth.py - NetGuardian AI Phase 3: Authentication helpers

- Real bcrypt password hashing (via passlib) - never store plaintext passwords
- Real JWT access tokens (via PyJWT) - signed, expiring session tokens
- Reset tokens for Forgot Password (random, single-use, time-limited)

CHANGE SECRET_KEY before using this anywhere beyond your own machine.
"""

import os
import secrets
import datetime
import jwt
import bcrypt

# In a real deployment this comes from an environment variable, never hardcoded.
SECRET_KEY = os.environ.get("NETGUARDIAN_SECRET_KEY", "dev-secret-change-me")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 8  # 8 hour session
RESET_TOKEN_EXPIRE_MINUTES = 30


# ---------- Password hashing ----------
def hash_password(plain_password: str) -> str:
    # bcrypt has a hard 72-byte input limit - truncate safely rather than erroring
    pw_bytes = plain_password.encode("utf-8")[:72]
    return bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    pw_bytes = plain_password.encode("utf-8")[:72]
    return bcrypt.checkpw(pw_bytes, password_hash.encode("utf-8"))


# ---------- JWT access tokens ----------
def create_access_token(user_id: int, username: str) -> str:
    expire = datetime.datetime.utcnow() + datetime.timedelta(
        minutes=ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload = {"sub": str(user_id), "username": username, "exp": expire}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str):
    """Returns the payload dict if valid, or None if invalid/expired."""
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None


# ---------- Password reset tokens ----------
def generate_reset_token() -> str:
    return secrets.token_urlsafe(32)


def reset_token_expiry():
    # Use local time (not UTC) - MySQL's NOW() returns time in the system's
    # local timezone by default, so this must match or expires_at will look
    # "already expired" the instant it's created if your local timezone is
    # ahead of UTC (e.g. IST is UTC+5:30).
    return datetime.datetime.now() + datetime.timedelta(
        minutes=RESET_TOKEN_EXPIRE_MINUTES
    )