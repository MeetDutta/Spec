"""Centralized configuration and runtime path resolution for SpecGuard v2.

Designed for Python 3.11 Windows x64 Conda-Pack production runtime with full
100% offline guarantees. Does not modify or migrate legacy data/specguard.db.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from specguard_app import __app_name__, __version__


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def resolve_base_dir() -> Path:
    env_app = os.getenv("SPECGUARD_APP_DIR", "").strip()
    if env_app:
        return Path(env_app).resolve()
    return Path(__file__).resolve().parent.parent


@dataclass
class AppSettings:
    app_name: str = __app_name__
    version: str = __version__
    offline_mode: bool = True  # Non-negotiable invariant

    base_dir: Path = field(default_factory=resolve_base_dir)
    data_dir: Path = field(init=False)
    db_path: Path = field(init=False)
    legacy_db_path: Path = field(init=False)
    uploads_dir: Path = field(init=False)
    exports_dir: Path = field(init=False)
    backups_dir: Path = field(init=False)
    logs_dir: Path = field(init=False)
    keys_path: Path = field(init=False)
    profiles_dir: Path = field(init=False)

    package_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent)
    templates_dir: Path = field(init=False)
    static_dir: Path = field(init=False)

    # Server defaults (Phase 2 requirement: 127.0.0.1:8765)
    host: str = field(default_factory=lambda: os.getenv("SPECGUARD_HOST", "127.0.0.1").strip() or "127.0.0.1")
    port: int = field(default_factory=lambda: _env_int("SPECGUARD_PORT", 8765, minimum=1))

    # Session & cookie security
    cookie_name: str = field(default_factory=lambda: os.getenv("SPECGUARD_COOKIE_NAME", "specguard_session").strip() or "specguard_session")
    cookie_secure: bool = field(default_factory=lambda: _env_bool("SPECGUARD_COOKIE_SECURE", False))
    cookie_samesite: str = "lax"
    session_seconds: int = field(default_factory=lambda: _env_int("SPECGUARD_SESSION_SECONDS", 8 * 60 * 60, minimum=1))
    session_secret_override: Optional[str] = field(default_factory=lambda: os.getenv("SPECGUARD_SECRET", "").strip() or None)

    # Password policy (OWASP PBKDF2-HMAC-SHA256)
    pbkdf2_iterations: int = field(default_factory=lambda: _env_int("SPECGUARD_PBKDF2_ITERATIONS", 310_000, minimum=100_000))
    min_password_length: int = 12

    # Login rate limiting (sliding window)
    rate_limit_max_attempts: int = field(default_factory=lambda: _env_int("SPECGUARD_RATE_LIMIT_MAX", 5, minimum=1))
    rate_limit_window_seconds: int = field(default_factory=lambda: _env_int("SPECGUARD_RATE_LIMIT_WINDOW", 300, minimum=10))

    # Upload limits
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MB

    # Optional headless first-run bootstrap (never universal defaults!)
    bootstrap_admin_user: Optional[str] = field(default_factory=lambda: os.getenv("SPECGUARD_ADMIN_USER", "").strip() or None)
    bootstrap_admin_password: Optional[str] = field(default_factory=lambda: os.getenv("SPECGUARD_ADMIN_PASSWORD", "").strip() or None)

    def __post_init__(self) -> None:
        env_data = os.getenv("SPECGUARD_DATA_DIR", "").strip()
        self.data_dir = Path(env_data).resolve() if env_data else (self.base_dir / "data")

        env_db = os.getenv("SPECGUARD_DB_PATH", "").strip()
        self.db_path = Path(env_db).resolve() if env_db else (self.data_dir / "app_data.db")

        # Read-only reference to legacy database (never written or auto-migrated)
        self.legacy_db_path = self.data_dir / "specguard.db"

        self.uploads_dir = self.data_dir / "uploads_v2"
        self.exports_dir = self.data_dir / "exports"
        self.backups_dir = self.data_dir / "backups"
        self.logs_dir = self.data_dir / "logs"

        env_keys = os.getenv("SPECGUARD_KEYS_PATH", "").strip()
        self.keys_path = Path(env_keys).resolve() if env_keys else (self.data_dir / "session_secret.keys.json")
        self.profiles_dir = (self.base_dir / "rules" / "profiles").resolve()

        self.templates_dir = self.package_dir / "templates"
        self.static_dir = self.package_dir / "static"

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.db_path.parent,
            self.uploads_dir,
            self.exports_dir,
            self.backups_dir,
            self.logs_dir,
            self.keys_path.parent,
        ):
            path.mkdir(parents=True, exist_ok=True)
