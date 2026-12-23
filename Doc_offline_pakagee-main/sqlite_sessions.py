"""SQLite-backed server-side sessions for fully offline deployments."""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Callable, Awaitable, Any

from itsdangerous import BadSignature, URLSafeSerializer


class SQLiteSessionMiddleware:
    """Stores session payloads in SQLite; browser cookie contains only a signed ID."""

    def __init__(
        self,
        app,
        database_path: str | Path,
        secret_key: str,
        cookie_name: str = "docready_session",
        max_age: int = 8 * 60 * 60,
        same_site: str = "lax",
        https_only: bool = False,
    ):
        self.app = app
        self.database_path = str(database_path)
        self.signer = URLSafeSerializer(secret_key, salt="docready-sqlite-session-v1")
        self.cookie_name = cookie_name
        self.max_age = int(max_age)
        self.same_site = same_site
        self.https_only = https_only

    def _connect(self):
        con = sqlite3.connect(self.database_path, timeout=15)
        con.execute("PRAGMA busy_timeout=15000")
        return con

    def _ensure_table(self):
        with self._connect() as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    data_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                )
            """)
            con.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at)")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        self._ensure_table()
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        cookie_header = headers.get(b"cookie", b"").decode("latin1")
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
            signed_id = cookies[self.cookie_name].value if self.cookie_name in cookies else ""
        except Exception:
            signed_id = ""

        session_id = None
        session_data: dict[str, Any] = {}
        if signed_id:
            try:
                candidate = self.signer.loads(signed_id)
                if isinstance(candidate, str) and len(candidate) <= 128:
                    with self._connect() as con:
                        row = con.execute(
                            "SELECT data_json FROM sessions WHERE session_id=? AND expires_at>?",
                            (candidate, int(time.time())),
                        ).fetchone()
                    if row:
                        session_id = candidate
                        loaded = json.loads(row[0])
                        if isinstance(loaded, dict):
                            session_data = loaded
            except (BadSignature, ValueError, TypeError, json.JSONDecodeError):
                session_id = None
                session_data = {}

        scope.setdefault("session", session_data)

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                now = int(time.time())
                if session_data:
                    if not session_id:
                        current_id = secrets.token_urlsafe(32)
                    else:
                        current_id = session_id
                    payload = json.dumps(session_data, separators=(",", ":"), ensure_ascii=False)
                    with self._connect() as con:
                        con.execute(
                            "INSERT INTO sessions(session_id,data_json,created_at,expires_at) VALUES(?,?,?,?) "
                            "ON CONFLICT(session_id) DO UPDATE SET data_json=excluded.data_json, expires_at=excluded.expires_at",
                            (current_id, payload, now, now + self.max_age),
                        )
                        con.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
                    value = self.signer.dumps(current_id)
                    cookie = f"{self.cookie_name}={value}; Path=/; Max-Age={self.max_age}; HttpOnly; SameSite={self.same_site}"
                    if self.https_only:
                        cookie += "; Secure"
                    message.setdefault("headers", []).append((b"set-cookie", cookie.encode("latin1")))
                elif session_id:
                    with self._connect() as con:
                        con.execute("DELETE FROM sessions WHERE session_id=?", (session_id,))
                    cookie = f"{self.cookie_name}=; Path=/; Max-Age=0; HttpOnly; SameSite={self.same_site}"
                    if self.https_only:
                        cookie += "; Secure"
                    message.setdefault("headers", []).append((b"set-cookie", cookie.encode("latin1")))
            await send(message)

        await self.app(scope, receive, send_wrapper)
