"""FastAPI application factory for SpecGuard v2 (Phase 2 foundation)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from specguard_app.config import AppSettings
from specguard_app.database import AppDatabase
from specguard_app.logging_setup import configure_logging
from specguard_app.routes import auth_routes, health, report_routes, web_routes, workspace_routes
from specguard_app.security.audit import AuditTrail
from specguard_app.security.auth import bootstrap_admin_from_env, get_current_user
from specguard_app.security.keys import SigningKeyManager
from specguard_app.security.rate_limit import LoginRateLimiter
from specguard_app.security.sessions import SessionStore
from specguard_app.services.analysis_service import AnalysisService
from specguard_app.services.document_service import DocumentService


def create_app(settings: Optional[AppSettings] = None) -> FastAPI:
    cfg = settings or AppSettings()
    cfg.ensure_directories()
    logger = configure_logging(cfg.logs_dir)

    db = AppDatabase(cfg.db_path, legacy_db_path=cfg.legacy_db_path)
    key_manager = SigningKeyManager(cfg.keys_path, env_secret=cfg.session_secret_override)
    sessions = SessionStore(
        db=db,
        key_manager=key_manager,
        max_age_seconds=cfg.session_seconds,
        cookie_name=cfg.cookie_name,
        cookie_secure=cfg.cookie_secure,
        cookie_samesite=cfg.cookie_samesite,
    )
    rate_limiter = LoginRateLimiter(
        db=db,
        max_attempts=cfg.rate_limit_max_attempts,
        window_seconds=cfg.rate_limit_window_seconds,
    )
    audit = AuditTrail(db)
    doc_service = DocumentService(db, cfg.uploads_dir, max_upload_bytes=cfg.max_upload_bytes)
    analysis_service = AnalysisService(db, cfg.profiles_dir)
    templates = Environment(
        loader=FileSystemLoader(str(cfg.templates_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        version = db.initialize()
        expired = sessions.cleanup_expired()
        created = bootstrap_admin_from_env(
            db=db,
            username=cfg.bootstrap_admin_user,
            password=cfg.bootstrap_admin_password,
            iterations=cfg.pbkdf2_iterations,
            min_password_length=cfg.min_password_length,
        )
        if created:
            audit.log(
                "env_bootstrap_admin_created",
                username=created["username"],
                user_id=created["id"],
                resource_type="user",
                resource_id=str(created["id"]),
                detail="Initial admin created from environment variables.",
            )
        logger.info(
            "SpecGuard v2 started (version=%s, schema_v=%d, expired_sessions_cleaned=%d, offline=True)",
            cfg.version,
            version,
            expired,
        )
        yield
        logger.info("SpecGuard v2 shutting down cleanly.")

    app = FastAPI(
        title="SpecGuard v2 — Offline Document Intelligence Foundation",
        version=cfg.version,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )

    app.state.settings = cfg
    app.state.db = db
    app.state.key_manager = key_manager
    app.state.sessions = sessions
    app.state.rate_limiter = rate_limiter
    app.state.audit = audit
    app.state.doc_service = doc_service
    app.state.analysis_service = analysis_service
    app.state.templates = templates

    # Populate request.state.session & add strict offline security headers.
    @app.middleware("http")
    async def session_and_security_headers(request: Request, call_next):
        raw_cookie = request.cookies.get(cfg.cookie_name, "")
        request.state.session = sessions.get_session(raw_cookie) if raw_cookie else None
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        accept = (request.headers.get("accept") or "").lower()
        if request.url.path.startswith("/api/") or "application/json" in accept:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        html = templates.get_template("error.html").render(
            request=request,
            app_name=cfg.app_name,
            app_version=cfg.version,
            user=get_current_user(request),
            csrf_token="",
            status_code=exc.status_code,
            detail=exc.detail,
        )
        return HTMLResponse(html, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logging.getLogger("specguard_app").exception("Unhandled error on %s", request.url.path)
        return JSONResponse({"detail": "Internal server error."}, status_code=500)

    if cfg.static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(cfg.static_dir)), name="static")

    app.include_router(health.router)
    app.include_router(auth_routes.router)
    app.include_router(report_routes.router)
    app.include_router(workspace_routes.router)
    app.include_router(web_routes.router)

    return app
