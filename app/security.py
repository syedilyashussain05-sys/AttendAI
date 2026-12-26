"""Security utilities: Argon2id password hashing, JWT cookies, Fernet vault, RBAC & rate limiting."""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import AuditLog, User

# OWASP-aligned Argon2id password hasher
_ph = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)


def hash_password(plain_password: str) -> str:
    return _ph.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, Exception):
        return False


def _get_fernet() -> Fernet:
    settings = get_settings()
    return Fernet(settings.biometric_encryption_key.encode("ascii"))


def encrypt_biometric_json(payload: Any) -> str:
    """Encrypt embedding payload at rest using Fernet (AES-128-CBC + HMAC-SHA256)."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return _get_fernet().encrypt(raw).decode("ascii")


def decrypt_biometric_json(token: str) -> Any:
    """Decrypt stored biometric embedding payload strictly inside server memory."""
    try:
        raw = _get_fernet().decrypt(token.encode("ascii"))
    except InvalidToken as exc:
        raise ValueError("Stored biometric template cannot be decrypted with current key.") from exc
    return json.loads(raw.decode("utf-8"))


def create_access_token(user: User) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials.",
        ) from exc


def set_auth_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(key=settings.auth_cookie_name, path="/")


def extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    settings = get_settings()
    cookie_token = request.cookies.get(settings.auth_cookie_name)
    if cookie_token:
        return cookie_token
    return None


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    token = extract_token(request)
    if not token:
        return None
    try:
        payload = decode_access_token(token)
        user_id = int(payload.get("sub", ""))
    except (HTTPException, ValueError):
        return None
    user = db.get(User, user_id)
    if not user or not user.is_active:
        return None
    return user


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please log in.",
        )
    payload = decode_access_token(token)
    try:
        user_id = int(payload.get("sub", ""))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session token.",
        ) from exc

    user = db.get(User, user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account no longer exists.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has been deactivated. Contact an administrator.",
        )
    return user


def require_roles(*allowed_roles: str, require_approved: bool = False):
    """FastAPI dependency enforcing strict backend RBAC and account approval."""

    def _checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied. You do not have permission for this resource.",
            )
        if require_approved and user.approval_status != "approved":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Your account is pending administrator approval. "
                    "You cannot perform this action until an admin approves your registration."
                    if user.approval_status == "pending"
                    else "Your account registration was rejected. Contact an administrator."
                ),
            )
        return user

    return _checker


require_admin = require_roles("admin", require_approved=True)
# Unapproved/pending teacher registrations must NEVER be able to approve students,
# create sessions, create subjects or access teacher dashboards.
require_teacher = require_roles("teacher", require_approved=True)
require_student = require_roles("student")
require_teacher_or_admin = require_roles("teacher", "admin", require_approved=True)


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    if request.client:
        return request.client.host[:64]
    return "unknown"


def log_audit(
    db: Session,
    action: str,
    actor: User | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    details: str | None = None,
    ip_address: str | None = None,
) -> None:
    entry = AuditLog(
        actor_id=actor.id if actor else None,
        actor_role=actor.role if actor else None,
        action=action[:80],
        target_type=target_type[:40] if target_type else None,
        target_id=str(target_id)[:64] if target_id is not None else None,
        details=details[:500] if details else None,
        ip_address=ip_address[:64] if ip_address else None,
    )
    db.add(entry)
    db.commit()


def role_home_url(role: str) -> str:
    if role == "admin":
        return "/admin"
    if role == "teacher":
        return "/teacher"
    return "/student"


class SlidingWindowRateLimiter:
    """Lightweight thread-safe in-memory rate limiter for auth and biometric endpoints."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= max_requests:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests. Please wait a moment and try again.",
                )
            dq.append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()
