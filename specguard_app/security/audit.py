"""Append-only tamper-evident SHA-256 hash-chained audit logger.

Note: Hash chaining plus SQLite BEFORE UPDATE/DELETE triggers provide
*tamper-evident* audit history at the application level. They are NOT
tamper-proof against an OS administrator with full write access to the
SQLite file and database schema.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional

from specguard_app.database import AppDatabase, utc_now_iso

GENESIS_HASH = "0" * 64
_SENSITIVE_DETAIL = re.compile(
    r"(?i)\b(password|passwd|secret|csrf_token|session_id|cookie)\s*[:=]\s*([^\s,;\"']+)"
)


def _compute_entry_hash(
    prev_hash: str,
    timestamp: str,
    username: Optional[str],
    user_id: Optional[int],
    action: str,
    resource_type: str,
    resource_id: str,
    detail: str,
    ip_addr: str,
) -> str:
    canonical = json.dumps(
        [
            prev_hash,
            timestamp,
            username or "",
            "" if user_id is None else int(user_id),
            action,
            resource_type,
            resource_id,
            detail,
            ip_addr,
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class AuditTrail:
    """Writes and verifies SHA-256 hash-chained audit log entries."""

    def __init__(self, db: AppDatabase):
        self.db = db

    def log(
        self,
        action: str,
        username: Optional[str] = None,
        user_id: Optional[int] = None,
        resource_type: str = "",
        resource_id: str = "",
        detail: str = "",
        ip_addr: str = "",
    ) -> str:
        safe_detail = _SENSITIVE_DETAIL.sub(r"\1=[REDACTED]", str(detail))[:3000]
        timestamp = utc_now_iso()
        conn = self.db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                last = conn.execute(
                    "SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1"
                ).fetchone()
                prev_hash = str(last["entry_hash"]) if last else GENESIS_HASH
                entry_hash = _compute_entry_hash(
                    prev_hash,
                    timestamp,
                    username,
                    user_id,
                    str(action),
                    str(resource_type),
                    str(resource_id),
                    safe_detail,
                    str(ip_addr)[:64],
                )
                conn.execute(
                    """
                    INSERT INTO audit_logs(
                        timestamp, username, user_id, action, resource_type,
                        resource_id, detail, ip_addr, prev_hash, entry_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        timestamp,
                        username,
                        user_id,
                        str(action),
                        str(resource_type),
                        str(resource_id),
                        safe_detail,
                        str(ip_addr)[:64],
                        prev_hash,
                        entry_hash,
                    ),
                )
                conn.execute("COMMIT")
                return entry_hash
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def list_recent(self, limit: int = 200) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(1000, int(limit)))
        conn = self.db.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (safe_limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def verify_chain(self) -> Dict[str, Any]:
        """Verify every link and entry hash across the entire audit_logs table."""
        conn = self.db.connect()
        try:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
        finally:
            conn.close()

        expected_prev = GENESIS_HASH
        for idx, row in enumerate(rows, start=1):
            if str(row["prev_hash"]) != expected_prev:
                return {
                    "valid": False,
                    "entries_checked": idx,
                    "broken_at_id": int(row["id"]),
                    "reason": "prev_hash linkage mismatch",
                    "assurance_note": "Tamper-evident hash chain (not tamper-proof against OS admin).",
                }
            recomputed = _compute_entry_hash(
                str(row["prev_hash"]),
                str(row["timestamp"]),
                row["username"],
                row["user_id"],
                str(row["action"]),
                str(row["resource_type"] or ""),
                str(row["resource_id"] or ""),
                str(row["detail"] or ""),
                str(row["ip_addr"] or ""),
            )
            if recomputed != str(row["entry_hash"]):
                return {
                    "valid": False,
                    "entries_checked": idx,
                    "broken_at_id": int(row["id"]),
                    "reason": "entry_hash content mismatch",
                    "assurance_note": "Tamper-evident hash chain (not tamper-proof against OS admin).",
                }
            expected_prev = recomputed

        return {
            "valid": True,
            "entries_checked": len(rows),
            "head_hash": expected_prev,
            "assurance_note": "Tamper-evident hash chain (not tamper-proof against OS admin).",
        }
