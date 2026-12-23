"""Health and readiness endpoints for SpecGuard v2."""
from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/health")
def health(request: Request):
    settings = request.app.state.settings
    return {
        "status": "ok",
        "service": "specguard-v2",
        "name": settings.app_name,
        "version": settings.version,
        "phase": 2,
        "offline": True,
        "external_calls": "none",
    }


@router.get("/health/ready")
def health_ready(request: Request):
    settings = request.app.state.settings
    db = request.app.state.db
    key_manager = request.app.state.key_manager
    audit = request.app.state.audit

    db_integrity = "error"
    schema_version = 0
    try:
        schema_version = db.schema_version()
        db_integrity = db.integrity_check()
    except Exception:
        pass

    try:
        key_status = key_manager.public_status()
        keys_ok = bool(key_status.get("active_kid"))
    except Exception:
        key_status = {"source": "error"}
        keys_ok = False

    storage_ok = settings.uploads_dir.exists() and settings.exports_dir.exists() and settings.backups_dir.exists()
    db_ok = db_integrity == "ok" and schema_version >= 1
    chain_ok = audit.verify_chain().get("valid", False) if db_ok else False

    ready = db_ok and keys_ok and storage_ok and chain_ok
    return {
        "status": "ready" if ready else "not_ready",
        "service": "specguard-v2",
        "version": settings.version,
        "offline": True,
        "components": {
            "database": "OK" if db_ok else "ERROR",
            "database_integrity": db_integrity,
            "schema_version": schema_version,
            "signing_keys": "OK" if keys_ok else "ERROR",
            "signing_key_source": key_status.get("source"),
            "storage": "OK" if storage_ok else "ERROR",
            "audit_chain": "OK" if chain_ok else "ERROR",
            "legacy_db_preserved": settings.legacy_db_path.exists(),
        },
        "pending_phases": "Verification engines, parsers, Paper Inspector, and reports activate in Phases 3–7.",
    }
