"""Versioned SQLite database manager for SpecGuard v2 (data/app_data.db).

Strictly independent from legacy data/specguard.db. Enforces foreign keys,
WAL mode, busy timeouts, transaction-safe numbered migrations, append-only
audit log triggers, and verified online backup/restore.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Tuple


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _migration_v1(conn: sqlite3.Connection) -> None:
    """Initial SpecGuard v2 schema: users, sessions, login_attempts, documents, audit_logs.

    Uses individual conn.execute() statements instead of executescript() so the
    caller's explicit BEGIN IMMEDIATE ... COMMIT/ROLLBACK transaction remains atomic.
    """
    statements = [
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin', 'reviewer')),
            active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
            must_change_password INTEGER NOT NULL DEFAULT 0 CHECK(must_change_password IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            role TEXT NOT NULL,
            csrf_token TEXT NOT NULL,
            data_json TEXT NOT NULL DEFAULT '{}',
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL,
            last_seen_at INTEGER NOT NULL,
            ip_addr TEXT DEFAULT '',
            user_agent TEXT DEFAULT '',
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at)",
        "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)",
        """
        CREATE TABLE IF NOT EXISTS login_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL COLLATE NOCASE,
            ip_addr TEXT NOT NULL,
            succeeded INTEGER NOT NULL CHECK(succeeded IN (0, 1)),
            attempted_at INTEGER NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_login_attempts_lookup ON login_attempts(username, ip_addr, attempted_at)",
        "CREATE INDEX IF NOT EXISTS idx_login_attempts_ip ON login_attempts(ip_addr, attempted_at)",
        """
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            stored_path TEXT NOT NULL,
            mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
            size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
            sha256 TEXT NOT NULL,
            owner_user_id INTEGER NOT NULL,
            visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('private', 'shared')),
            status TEXT NOT NULL DEFAULT 'uploaded',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE RESTRICT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_user_id)",
        "CREATE INDEX IF NOT EXISTS idx_documents_visibility ON documents(visibility)",
        "CREATE INDEX IF NOT EXISTS idx_documents_sha256 ON documents(sha256)",
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            username TEXT,
            user_id INTEGER,
            action TEXT NOT NULL,
            resource_type TEXT DEFAULT '',
            resource_id TEXT DEFAULT '',
            detail TEXT DEFAULT '',
            ip_addr TEXT DEFAULT '',
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_timestamp ON audit_logs(timestamp)",
        """
        CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
        BEFORE UPDATE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'audit_logs is append-only');
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
        BEFORE DELETE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'audit_logs is append-only');
        END
        """,
    ]
    for stmt in statements:
        conn.execute(stmt)


def _migration_v2(conn: sqlite3.Connection) -> None:
    """Phase 5 schema: analysis sessions, structured previews, and normalized findings."""
    statements = [
        """
        CREATE TABLE IF NOT EXISTS analysis_sessions (
            session_id TEXT PRIMARY KEY,
            document_id TEXT NOT NULL,
            owner_user_id INTEGER NOT NULL,
            profile_id TEXT DEFAULT '',
            profile_name TEXT DEFAULT 'General (no profile)',
            profile_version TEXT DEFAULT '',
            domain TEXT DEFAULT '',
            completeness TEXT NOT NULL DEFAULT 'PENDING' CHECK(completeness IN ('PENDING', 'RUNNING', 'COMPLETE', 'PARTIAL', 'FAILED', 'NOT_APPLICABLE')),
            fully_verified INTEGER NOT NULL DEFAULT 0 CHECK(fully_verified IN (0, 1)),
            parse_status TEXT DEFAULT '',
            ocr_summary_status TEXT DEFAULT '',
            total_findings INTEGER NOT NULL DEFAULT 0,
            critical_count INTEGER NOT NULL DEFAULT 0,
            high_count INTEGER NOT NULL DEFAULT 0,
            medium_count INTEGER NOT NULL DEFAULT 0,
            low_count INTEGER NOT NULL DEFAULT 0,
            info_count INTEGER NOT NULL DEFAULT 0,
            mandatory_compliant INTEGER,
            stages_json TEXT NOT NULL DEFAULT '[]',
            diagnostics_json TEXT NOT NULL DEFAULT '[]',
            compliance_json TEXT,
            document_stats_json TEXT NOT NULL DEFAULT '{}',
            warnings_json TEXT NOT NULL DEFAULT '[]',
            document_blocks_json TEXT NOT NULL DEFAULT '[]',
            document_pages_json TEXT NOT NULL DEFAULT '[]',
            document_sheets_json TEXT NOT NULL DEFAULT '[]',
            demo_rules_enabled INTEGER NOT NULL DEFAULT 0 CHECK(demo_rules_enabled IN (0, 1)),
            error_message TEXT DEFAULT '',
            current_stage TEXT DEFAULT 'Queued',
            progress_pct INTEGER NOT NULL DEFAULT 0,
            duration_ms REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL,
            completed_at TEXT,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
            FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE RESTRICT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_asess_doc ON analysis_sessions(document_id)",
        "CREATE INDEX IF NOT EXISTS idx_asess_owner ON analysis_sessions(owner_user_id)",
        "CREATE INDEX IF NOT EXISTS idx_asess_created ON analysis_sessions(created_at)",
        """
        CREATE TABLE IF NOT EXISTS session_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            finding_id TEXT NOT NULL,
            rule_id TEXT NOT NULL,
            engine_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            severity TEXT NOT NULL,
            category TEXT NOT NULL,
            finding_kind TEXT NOT NULL DEFAULT 'violation' CHECK(finding_kind IN ('violation', 'recommendation', 'warning', 'informational', 'not_evaluated')),
            page_number INTEGER,
            location TEXT,
            bbox_json TEXT,
            bounding_boxes_json TEXT NOT NULL DEFAULT '[]',
            source_span_json TEXT,
            detected_value TEXT,
            expected_value TEXT,
            evidence TEXT,
            source_excerpt TEXT,
            confidence REAL,
            confidence_label TEXT,
            suggested_correction TEXT,
            standard_reference TEXT,
            provenance_source TEXT DEFAULT '',
            provenance_status TEXT DEFAULT '',
            is_demo INTEGER NOT NULL DEFAULT 0 CHECK(is_demo IN (0, 1)),
            is_contextual INTEGER NOT NULL DEFAULT 0 CHECK(is_contextual IN (0, 1)),
            priority_score REAL,
            review_status TEXT NOT NULL DEFAULT 'pending' CHECK(review_status IN ('pending', 'approved', 'manual', 'rejected', 'kept')),
            final_text TEXT,
            reviewer_comment TEXT DEFAULT '',
            contributing_engines_json TEXT NOT NULL DEFAULT '[]',
            contributing_rules_json TEXT NOT NULL DEFAULT '[]',
            merge_reason TEXT DEFAULT '',
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES analysis_sessions(session_id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_sfind_session ON session_findings(session_id)",
        "CREATE INDEX IF NOT EXISTS idx_sfind_severity ON session_findings(severity)",
        "CREATE INDEX IF NOT EXISTS idx_sfind_review ON session_findings(review_status)",
    ]
    for stmt in statements:
        conn.execute(stmt)


def _migration_v3(conn: sqlite3.Connection) -> None:
    """Phase 7 schema: revision comparisons and report export audit records."""
    statements = [
        """
        CREATE TABLE IF NOT EXISTS document_comparisons (
            comparison_id TEXT PRIMARY KEY,
            owner_user_id INTEGER NOT NULL,
            doc_a_id TEXT NOT NULL,
            doc_b_id TEXT NOT NULL,
            doc_a_name TEXT NOT NULL,
            doc_b_name TEXT NOT NULL,
            doc_a_sha256 TEXT NOT NULL,
            doc_b_sha256 TEXT NOT NULL,
            overall_similarity REAL NOT NULL DEFAULT 0.0,
            change_count INTEGER NOT NULL DEFAULT 0,
            whitespace_ignored INTEGER NOT NULL DEFAULT 0,
            report_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (doc_a_id) REFERENCES documents(id) ON DELETE CASCADE,
            FOREIGN KEY (doc_b_id) REFERENCES documents(id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_cmp_owner ON document_comparisons(owner_user_id)",
        "CREATE INDEX IF NOT EXISTS idx_cmp_created ON document_comparisons(created_at)",
        """
        CREATE TABLE IF NOT EXISTS report_exports (
            export_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            format TEXT NOT NULL CHECK(format IN ('json', 'csv', 'html', 'pdf', 'xlsx')),
            backend TEXT NOT NULL,
            byte_size INTEGER NOT NULL CHECK(byte_size >= 0),
            exported_by_user_id INTEGER NOT NULL,
            exported_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES analysis_sessions(session_id) ON DELETE CASCADE,
            FOREIGN KEY (exported_by_user_id) REFERENCES users(id) ON DELETE RESTRICT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_rexp_session ON report_exports(session_id)",
    ]
    for stmt in statements:
        conn.execute(stmt)


MIGRATIONS: List[Tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "Initial SpecGuard v2 core schema (users, sessions, login_attempts, documents, audit_logs)", _migration_v1),
    (2, "Phase 5 workspace schema (analysis_sessions, session_findings)", _migration_v2),
    (3, "Phase 7 reporting and revision comparison schema (document_comparisons, report_exports)", _migration_v3),
]


class AppDatabase:
    """Manages data/app_data.db lifecycle, migrations, backups, and health checks."""

    def __init__(self, db_path: Path, legacy_db_path: Path | None = None):
        self.db_path = Path(db_path).resolve()
        self.legacy_db_path = Path(legacy_db_path).resolve() if legacy_db_path else None
        # Safety guardrail: refuse to operate directly on legacy specguard.db
        if self.db_path.name == "specguard.db":
            raise ValueError("Refusing to initialize v2 schema on legacy specguard.db.")
        if self.legacy_db_path and self.db_path == self.legacy_db_path:
            raise ValueError("New database path must differ from legacy database path.")

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def initialize(self) -> int:
        """Create schema_migrations and apply pending migrations transaction-safely."""
        conn = self.connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    description TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            applied = {
                int(row["version"])
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            current = max(applied) if applied else 0
            for version, description, fn in MIGRATIONS:
                if version in applied:
                    continue
                conn.execute("BEGIN IMMEDIATE")
                try:
                    fn(conn)
                    conn.execute(
                        "INSERT INTO schema_migrations(version, description, applied_at) VALUES (?, ?, ?)",
                        (version, description, utc_now_iso()),
                    )
                    conn.execute("COMMIT")
                    current = version
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
            return current
        finally:
            conn.close()

    def schema_version(self) -> int:
        conn = self.connect()
        try:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"]) if row and row["v"] is not None else 0
        except sqlite3.Error:
            return 0
        finally:
            conn.close()

    def integrity_check(self) -> str:
        conn = self.connect()
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            return str(row[0]) if row else "unknown"
        finally:
            conn.close()

    def backup_to(self, backup_dir: Path, label: str = "manual") -> dict:
        """Perform a consistent online SQLite backup and return path + SHA-256."""
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_label = "".join(c if c.isalnum() or c in "-_" else "_" for c in label)[:32] or "backup"
        target = backup_dir / f"app_data_{safe_label}_{stamp}.db"
        if target.exists():
            target = backup_dir / f"app_data_{safe_label}_{stamp}_{datetime.now(timezone.utc).microsecond}.db"

        src = self.connect()
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        digest = _sha256_file(target)
        checksum_file = target.with_suffix(".db.sha256")
        checksum_file.write_text(f"{digest}  {target.name}\n", encoding="utf-8")

        return {
            "backup_path": str(target),
            "checksum_path": str(checksum_file),
            "sha256": digest,
            "size_bytes": target.stat().st_size,
        }

    @staticmethod
    def restore_from(backup_path: Path, target_db_path: Path, expected_sha256: str | None = None) -> dict:
        """Verify backup SHA-256 and SQLite integrity before restoring to target_db_path."""
        backup_path = Path(backup_path).resolve()
        target_db_path = Path(target_db_path).resolve()
        if not backup_path.is_file():
            raise FileNotFoundError(f"Backup not found: {backup_path}")
        if target_db_path.name == "specguard.db":
            raise ValueError("Refusing to restore over legacy specguard.db.")

        actual_sha = _sha256_file(backup_path)
        if expected_sha256 and actual_sha.lower() != expected_sha256.lower():
            raise ValueError("Backup SHA-256 verification failed.")

        # Verify SQLite integrity before touching destination
        chk = sqlite3.connect(str(backup_path))
        try:
            status = chk.execute("PRAGMA integrity_check").fetchone()[0]
            if status != "ok":
                raise ValueError(f"Backup SQLite integrity check failed: {status}")
        finally:
            chk.close()

        target_db_path.parent.mkdir(parents=True, exist_ok=True)
        temp_restore = target_db_path.with_suffix(".db.restore_tmp")
        shutil.copy2(backup_path, temp_restore)
        # Clean stale WAL/SHM companions on target before atomic replace
        for suffix in ("-wal", "-shm"):
            Path(str(target_db_path) + suffix).unlink(missing_ok=True)
        temp_restore.replace(target_db_path)

        return {
            "restored_to": str(target_db_path),
            "sha256": actual_sha,
            "integrity": "ok",
        }
