"""Stdlib HMAC-SHA256 signed opaque server-side SQLite sessions.

Zero dependency on itsdangerous. Browser cookies contain only:
    <kid>.<opaque_session_id>.<hmac_sha256_b64url>
No username, role, CSRF token, or user data is ever stored in the cookie.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Dict, Optional, Tuple

from specguard_app.database import AppDatabase
from specguard_app.security.keys import SigningKeyManager

_DOMAIN_SEP = b"specguard-session-v2:"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def sign_session_id(session_id: str, key_manager: SigningKeyManager) -> str:
    kid, key_bytes = key_manager.active_key()
    msg = _DOMAIN_SEP + f"{kid}.{session_id}".encode("ascii")
    sig = _b64url(hmac.new(key_bytes, msg, hashlib.sha256).digest())
    return f"{kid}.{session_id}.{sig}"


def verify_signed_session_id(token: str, key_manager: SigningKeyManager) -> Optional[str]:
    if not token or len(token) > 256:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    kid, session_id, supplied_sig = parts
    if not kid or not session_id or not supplied_sig:
        return None
    if len(session_id) < 20 or len(session_id) > 128:
        return None
    key_bytes = key_manager.get_key(kid)
    if key_bytes is None:
        return None
    msg = _DOMAIN_SEP + f"{kid}.{session_id}".encode("ascii")
    expected_sig = _b64url(hmac.new(key_bytes, msg, hashlib.sha256).digest())
    if not hmac.compare_digest(supplied_sig, expected_sig):
        return None
    return session_id


class SessionStore:
    """Server-side SQLite session persistence with expiration and invalidation."""

    def __init__(
        self,
        db: AppDatabase,
        key_manager: SigningKeyManager,
        max_age_seconds: int = 8 * 60 * 60,
        cookie_name: str = "specguard_session",
        cookie_secure: bool = False,
        cookie_samesite: str = "lax",
    ):
        self.db = db
        self.key_manager = key_manager
        self.max_age_seconds = max(1, int(max_age_seconds))
        self.cookie_name = cookie_name
        self.cookie_secure = bool(cookie_secure)
        self.cookie_samesite = cookie_samesite

    def cleanup_expired(self, now_ts: Optional[int] = None) -> int:
        ts = int(time.time()) if now_ts is None else int(now_ts)
        conn = self.db.connect()
        try:
            cur = conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (ts,))
            return int(cur.rowcount or 0)
        finally:
            conn.close()

    def create_session(
        self,
        user_id: int,
        username: str,
        role: str,
        ip_addr: str = "",
        user_agent: str = "",
        extra_data: Optional[Dict[str, Any]] = None,
        now_ts: Optional[int] = None,
    ) -> Tuple[str, str, str]:
        """Create a new server-side session. Returns (session_id, signed_cookie, csrf_token)."""
        ts = int(time.time()) if now_ts is None else int(now_ts)
        session_id = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        payload = json.dumps(extra_data or {}, separators=(",", ":"), ensure_ascii=False)
        conn = self.db.connect()
        try:
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (ts,))
            conn.execute(
                """
                INSERT INTO sessions(
                    session_id, user_id, username, role, csrf_token,
                    data_json, created_at, expires_at, last_seen_at, ip_addr, user_agent
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    int(user_id),
                    str(username),
                    str(role),
                    csrf_token,
                    payload,
                    ts,
                    ts + self.max_age_seconds,
                    ts,
                    ip_addr[:64],
                    user_agent[:256],
                ),
            )
        finally:
            conn.close()
        return session_id, sign_session_id(session_id, self.key_manager), csrf_token

    def get_session(self, signed_cookie: str, now_ts: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Validate cookie signature, check DB expiry and active user status."""
        session_id = verify_signed_session_id(signed_cookie, self.key_manager)
        if not session_id:
            return None
        ts = int(time.time()) if now_ts is None else int(now_ts)
        conn = self.db.connect()
        try:
            row = conn.execute(
                """
                SELECT s.session_id, s.user_id, u.username, u.role, u.active,
                       u.must_change_password, s.csrf_token, s.data_json,
                       s.created_at, s.expires_at, s.last_seen_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.session_id = ?
                """,
                (session_id,),
            ).fetchone()
            if not row:
                return None
            if int(row["expires_at"]) <= ts or not int(row["active"]):
                conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
                return None
            conn.execute("UPDATE sessions SET last_seen_at = ? WHERE session_id = ?", (ts, session_id))
            try:
                data = json.loads(row["data_json"] or "{}")
            except json.JSONDecodeError:
                data = {}
            return {
                "session_id": row["session_id"],
                "user_id": int(row["user_id"]),
                "username": row["username"],
                "role": row["role"],
                "must_change_password": bool(row["must_change_password"]),
                "csrf_token": row["csrf_token"],
                "data": data if isinstance(data, dict) else {},
                "created_at": int(row["created_at"]),
                "expires_at": int(row["expires_at"]),
                "last_seen_at": ts,
            }
        finally:
            conn.close()

    def invalidate_session(self, session_id: str) -> None:
        if not session_id:
            return
        conn = self.db.connect()
        try:
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
        finally:
            conn.close()

    def invalidate_user_sessions(self, user_id: int, except_session_id: Optional[str] = None) -> int:
        conn = self.db.connect()
        try:
            if except_session_id:
                cur = conn.execute(
                    "DELETE FROM sessions WHERE user_id = ? AND session_id != ?",
                    (int(user_id), except_session_id),
                )
            else:
                cur = conn.execute("DELETE FROM sessions WHERE user_id = ?", (int(user_id),))
            return int(cur.rowcount or 0)
        finally:
            conn.close()

    def set_cookie_on_response(self, response, signed_cookie: str) -> None:
        response.set_cookie(
            key=self.cookie_name,
            value=signed_cookie,
            max_age=self.max_age_seconds,
            path="/",
            httponly=True,
            samesite=self.cookie_samesite,
            secure=self.cookie_secure,
        )

    def clear_cookie_on_response(self, response) -> None:
        response.delete_cookie(
            key=self.cookie_name,
            path="/",
            httponly=True,
            samesite=self.cookie_samesite,
            secure=self.cookie_secure,
        )
