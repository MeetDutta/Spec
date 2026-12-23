"""Authentication, RBAC, first-run bootstrap, and document ownership helpers."""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

from specguard_app.database import AppDatabase, utc_now_iso
from specguard_app.security.passwords import hash_password, validate_password_strength

VALID_ROLES = {"admin", "reviewer"}


def has_any_users(db: AppDatabase) -> bool:
    conn = db.connect()
    try:
        row = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        return row is not None
    finally:
        conn.close()


def count_users(db: AppDatabase) -> int:
    conn = db.connect()
    try:
        row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"]) if row else 0
    finally:
        conn.close()


def create_user(
    db: AppDatabase,
    username: str,
    password: str,
    role: str = "reviewer",
    iterations: int = 310_000,
    min_password_length: int = 12,
    must_change_password: bool = False,
) -> Dict[str, Any]:
    clean_user = (username or "").strip()
    if len(clean_user) < 3 or len(clean_user) > 64:
        raise ValueError("Username must be between 3 and 64 characters.")
    if not all(c.isalnum() or c in "._-" for c in clean_user):
        raise ValueError("Username may only contain letters, digits, '.', '_', and '-'.")
    if role not in VALID_ROLES:
        raise ValueError("Role must be 'admin' or 'reviewer'.")
    ok, msg = validate_password_strength(password, min_length=min_password_length)
    if not ok:
        raise ValueError(msg)

    now = utc_now_iso()
    pw_hash = hash_password(password, iterations=iterations)
    conn = db.connect()
    try:
        cur = conn.execute(
            """
            INSERT INTO users(username, password_hash, role, active, must_change_password, created_at, updated_at)
            VALUES (?, ?, ?, 1, ?, ?, ?)
            """,
            (clean_user, pw_hash, role, 1 if must_change_password else 0, now, now),
        )
        return {"id": int(cur.lastrowid), "username": clean_user, "role": role, "active": True, "created_at": now}
    except sqlite3.IntegrityError as exc:
        raise ValueError("Username already exists.") from exc
    finally:
        conn.close()


def bootstrap_admin_from_env(
    db: AppDatabase,
    username: Optional[str],
    password: Optional[str],
    iterations: int = 310_000,
    min_password_length: int = 12,
) -> Optional[Dict[str, Any]]:
    """Optionally create the first admin from environment variables ONLY when DB has no users."""
    if not username or not password:
        return None
    if has_any_users(db):
        return None
    return create_user(
        db=db,
        username=username,
        password=password,
        role="admin",
        iterations=iterations,
        min_password_length=min_password_length,
        must_change_password=False,
    )


def get_current_user(request: Request) -> Optional[Dict[str, Any]]:
    session = getattr(request.state, "session", None)
    if not session:
        return None
    return {
        "id": session["user_id"],
        "username": session["username"],
        "role": session["role"],
        "must_change_password": session.get("must_change_password", False),
    }


def require_user(request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user


def require_admin(request: Request) -> Dict[str, Any]:
    user = require_user(request)
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator role required.")
    return user


def can_access_document(user: Dict[str, Any], document: Dict[str, Any]) -> bool:
    """Enforce ownership isolation: admin sees all; owner sees own; shared visible to reviewers."""
    if user["role"] == "admin":
        return True
    if int(document["owner_user_id"]) == int(user["id"]):
        return True
    if str(document.get("visibility", "private")) == "shared":
        return True
    return False
