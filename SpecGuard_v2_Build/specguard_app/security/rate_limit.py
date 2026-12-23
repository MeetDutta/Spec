"""SQLite-backed sliding-window login rate limiter (stdlib only)."""
from __future__ import annotations

import time
from typing import Optional, Tuple

from specguard_app.database import AppDatabase


class LoginRateLimiter:
    """Throttles repeated failed logins per (username, IP) and per IP."""

    def __init__(self, db: AppDatabase, max_attempts: int = 5, window_seconds: int = 300):
        self.db = db
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = max(10, int(window_seconds))
        self.ip_multiplier = 3  # broader IP cap across multiple usernames

    def is_limited(self, username: str, ip_addr: str, now_ts: Optional[int] = None) -> Tuple[bool, int]:
        """Return (is_limited, retry_after_seconds)."""
        ts = int(time.time()) if now_ts is None else int(now_ts)
        cutoff = ts - self.window_seconds
        user_key = (username or "").strip().lower()[:128]
        ip_key = (ip_addr or "unknown").strip()[:64]
        conn = self.db.connect()
        try:
            user_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, MIN(attempted_at) AS oldest
                FROM login_attempts
                WHERE username = ? AND ip_addr = ? AND succeeded = 0 AND attempted_at > ?
                """,
                (user_key, ip_key, cutoff),
            ).fetchone()
            ip_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, MIN(attempted_at) AS oldest
                FROM login_attempts
                WHERE ip_addr = ? AND succeeded = 0 AND attempted_at > ?
                """,
                (ip_key, cutoff),
            ).fetchone()
            user_cnt = int(user_row["cnt"]) if user_row else 0
            ip_cnt = int(ip_row["cnt"]) if ip_row else 0
            if user_cnt >= self.max_attempts:
                oldest = int(user_row["oldest"] or ts)
                return True, max(1, self.window_seconds - (ts - oldest))
            if ip_cnt >= self.max_attempts * self.ip_multiplier:
                oldest = int(ip_row["oldest"] or ts)
                return True, max(1, self.window_seconds - (ts - oldest))
            return False, 0
        finally:
            conn.close()

    def record(self, username: str, ip_addr: str, succeeded: bool, now_ts: Optional[int] = None) -> None:
        ts = int(time.time()) if now_ts is None else int(now_ts)
        user_key = (username or "").strip().lower()[:128]
        ip_key = (ip_addr or "unknown").strip()[:64]
        conn = self.db.connect()
        try:
            conn.execute(
                "INSERT INTO login_attempts(username, ip_addr, succeeded, attempted_at) VALUES (?, ?, ?, ?)",
                (user_key, ip_key, 1 if succeeded else 0, ts),
            )
            if succeeded:
                # Reset failed counter for this user/IP pair on legitimate login
                conn.execute(
                    "DELETE FROM login_attempts WHERE username = ? AND ip_addr = ? AND succeeded = 0",
                    (user_key, ip_key),
                )
            # Prune stale history older than 24h
            conn.execute("DELETE FROM login_attempts WHERE attempted_at < ?", (ts - 86400,))
        finally:
            conn.close()
