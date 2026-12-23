"""Document metadata and ownership-isolated storage service.

Validates BOTH file extensions AND actual file signatures (magic bytes /
OOXML structure) via Phase 4 `detect_format`. Never exposes internal filesystem
paths in public dicts. Never modifies original uploaded files.
"""
from __future__ import annotations

import hashlib
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from intelligence.parsers.base import SUPPORTED_FORMATS, detect_format
from specguard_app.database import AppDatabase, utc_now_iso
from specguard_app.security.auth import can_access_document

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
SUPPORTED_EXTS = {f".{f}" for f in SUPPORTED_FORMATS}


def sanitize_filename(filename: str) -> str:
    base = Path(filename or "document").name
    cleaned = _SAFE_NAME_RE.sub("_", base).strip("._")
    return (cleaned or "document")[:180]


def to_public_document(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Strip internal filesystem paths before returning document metadata to UI/API."""
    ext = Path(str(doc.get("filename", ""))).suffix.lower().lstrip(".")
    return {
        "id": doc["id"],
        "filename": doc["filename"],
        "format": ext,
        "mime_type": doc.get("mime_type", "application/octet-stream"),
        "size_bytes": int(doc.get("size_bytes", 0)),
        "sha256": doc.get("sha256", ""),
        "owner_user_id": int(doc["owner_user_id"]),
        "owner_username": doc.get("owner_username", ""),
        "visibility": doc.get("visibility", "private"),
        "status": doc.get("status", "uploaded"),
        "created_at": doc.get("created_at", ""),
        "updated_at": doc.get("updated_at", ""),
    }


class DocumentService:
    """Ownership-aware CRUD service for immutable uploaded documents."""

    def __init__(self, db: AppDatabase, uploads_dir: Path, max_upload_bytes: int = 50 * 1024 * 1024):
        self.db = db
        self.uploads_dir = Path(uploads_dir).resolve()
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.max_upload_bytes = int(max_upload_bytes)

    def store_bytes(
        self,
        owner_user_id: int,
        filename: str,
        content: bytes,
        mime_type: str = "application/octet-stream",
        visibility: str = "private",
    ) -> Dict[str, Any]:
        if visibility not in {"private", "shared"}:
            raise ValueError("Visibility must be 'private' or 'shared'.")
        if not content:
            raise ValueError("Uploaded file is empty.")
        if len(content) > self.max_upload_bytes:
            raise ValueError(f"File exceeds {self.max_upload_bytes} byte limit.")

        safe_name = sanitize_filename(filename)
        ext = Path(safe_name).suffix.lower()
        if ext not in SUPPORTED_EXTS:
            raise ValueError(
                f"Unsupported file format '{ext or 'none'}'. Supported: {', '.join(sorted(SUPPORTED_EXTS))}."
            )

        # Validate actual file signature / OOXML container BEFORE saving permanently
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
            tmp_path = Path(tf.name)
            tf.write(content)
        try:
            detected_fmt, sig_error = detect_format(tmp_path)
            if sig_error or not detected_fmt:
                raise ValueError(sig_error or "File signature validation failed.")
        finally:
            tmp_path.unlink(missing_ok=True)

        doc_id = f"DOC-{uuid.uuid4().hex[:12].upper()}"
        digest = hashlib.sha256(content).hexdigest()
        dest = (self.uploads_dir / f"{doc_id}{ext}").resolve()
        if dest.parent != self.uploads_dir:
            raise ValueError("Invalid upload destination path.")
        dest.write_bytes(content)

        now = utc_now_iso()
        conn = self.db.connect()
        try:
            conn.execute(
                """
                INSERT INTO documents(
                    id, filename, stored_path, mime_type, size_bytes, sha256,
                    owner_user_id, visibility, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'uploaded', ?, ?)
                """,
                (
                    doc_id,
                    safe_name,
                    str(dest),
                    mime_type[:120],
                    len(content),
                    digest,
                    int(owner_user_id),
                    visibility,
                    now,
                    now,
                ),
            )
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        finally:
            conn.close()

        return self.get_raw(doc_id)  # type: ignore[return-value]

    def get_raw(self, doc_id: str) -> Optional[Dict[str, Any]]:
        conn = self.db.connect()
        try:
            row = conn.execute(
                """
                SELECT d.*, u.username AS owner_username
                FROM documents d
                JOIN users u ON u.id = d.owner_user_id
                WHERE d.id = ?
                """,
                (doc_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_accessible(self, user: Dict[str, Any], limit: int = 200, search: str = "") -> List[Dict[str, Any]]:
        safe_limit = max(1, min(500, int(limit)))
        q = (search or "").strip()
        like = f"%{q}%"
        conn = self.db.connect()
        try:
            if user["role"] == "admin":
                if q:
                    rows = conn.execute(
                        """
                        SELECT d.*, u.username AS owner_username
                        FROM documents d
                        JOIN users u ON u.id = d.owner_user_id
                        WHERE d.filename LIKE ? OR d.id LIKE ? OR u.username LIKE ?
                        ORDER BY d.created_at DESC
                        LIMIT ?
                        """,
                        (like, like, like, safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT d.*, u.username AS owner_username
                        FROM documents d
                        JOIN users u ON u.id = d.owner_user_id
                        ORDER BY d.created_at DESC
                        LIMIT ?
                        """,
                        (safe_limit,),
                    ).fetchall()
            else:
                if q:
                    rows = conn.execute(
                        """
                        SELECT d.*, u.username AS owner_username
                        FROM documents d
                        JOIN users u ON u.id = d.owner_user_id
                        WHERE (d.owner_user_id = ? OR d.visibility = 'shared')
                          AND (d.filename LIKE ? OR d.id LIKE ?)
                        ORDER BY d.created_at DESC
                        LIMIT ?
                        """,
                        (int(user["id"]), like, like, safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT d.*, u.username AS owner_username
                        FROM documents d
                        JOIN users u ON u.id = d.owner_user_id
                        WHERE d.owner_user_id = ? OR d.visibility = 'shared'
                        ORDER BY d.created_at DESC
                        LIMIT ?
                        """,
                        (int(user["id"]), safe_limit),
                    ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_if_allowed(self, user: Dict[str, Any], doc_id: str) -> tuple[Optional[Dict[str, Any]], bool]:
        doc = self.get_raw(doc_id)
        if not doc:
            return None, False
        return doc, can_access_document(user, doc)

    def delete_if_allowed(self, user: Dict[str, Any], doc_id: str) -> str:
        doc = self.get_raw(doc_id)
        if not doc:
            return "not_found"
        if user["role"] != "admin" and int(doc["owner_user_id"]) != int(user["id"]):
            return "forbidden"
        conn = self.db.connect()
        try:
            conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        finally:
            conn.close()
        stored = Path(doc["stored_path"])
        try:
            if stored.resolve().parent == self.uploads_dir and stored.exists():
                stored.unlink()
        except Exception:
            pass
        return "deleted"
