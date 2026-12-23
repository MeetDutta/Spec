"""Admin-only routes (users, signing key rotation, tamper-evident audit logs)."""
from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from specguard_app.security.auth import create_user, get_current_user, require_admin
from specguard_app.security.csrf import get_csrf_token, validate_csrf

router = APIRouter()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _render(request: Request, template_name: str, status_code: int = 200, **ctx):
    templates = request.app.state.templates
    settings = request.app.state.settings
    user = get_current_user(request)
    html = templates.get_template(template_name).render(
        request=request,
        app_name=settings.app_name,
        app_version=settings.version,
        user=user,
        csrf_token=get_csrf_token(request),
        active_nav=ctx.pop("active_nav", ""),
        **ctx,
    )
    return HTMLResponse(html, status_code=status_code)


@router.get("/admin/users", response_class=HTMLResponse)
def admin_users_page(request: Request):
    require_admin(request)
    conn = request.app.state.db.connect()
    try:
        users = [
            dict(r)
            for r in conn.execute(
                "SELECT id, username, role, active, created_at FROM users ORDER BY username"
            ).fetchall()
        ]
    finally:
        conn.close()
    key_status = request.app.state.key_manager.public_status()
    return _render(
        request,
        "admin_users.html",
        active_nav="admin_users",
        users=users,
        key_status=key_status,
        error=None,
        message=None,
    )


@router.post("/admin/users/create", response_class=HTMLResponse)
async def admin_create_user(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    role: str = Form("reviewer"),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    admin = require_admin(request)
    db = request.app.state.db
    settings = request.app.state.settings
    try:
        new_user = create_user(
            db=db,
            username=username,
            password=password,
            role=role,
            iterations=settings.pbkdf2_iterations,
            min_password_length=settings.min_password_length,
            must_change_password=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    request.app.state.audit.log(
        "user_created",
        username=admin["username"],
        user_id=admin["id"],
        resource_type="user",
        resource_id=str(new_user["id"]),
        detail=f"Created user '{new_user['username']}' with role={new_user['role']}.",
        ip_addr=_client_ip(request),
    )
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/keys/rotate")
async def admin_rotate_keys(request: Request, drop_previous: str = Form("0"), csrf_token: str = Form("")):
    await validate_csrf(request, form_token=csrf_token)
    admin = require_admin(request)
    key_manager = request.app.state.key_manager
    try:
        result = key_manager.rotate_key(drop_previous=(drop_previous == "1"))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    request.app.state.audit.log(
        "signing_key_rotated",
        username=admin["username"],
        user_id=admin["id"],
        resource_type="signing_key",
        resource_id=str(result["active_kid"]),
        detail=f"Rotated signing key; dropped_previous={result['dropped_previous']}.",
        ip_addr=_client_ip(request),
    )
    return JSONResponse(result, status_code=200)


@router.get("/admin/audit", response_class=HTMLResponse)
def admin_audit_page(request: Request):
    require_admin(request)
    audit = request.app.state.audit
    entries = audit.list_recent(limit=250)
    chain_status = audit.verify_chain()
    return _render(request, "admin_audit.html", active_nav="admin_audit", entries=entries, chain_status=chain_status)


@router.get("/admin/audit/verify")
def admin_audit_verify(request: Request):
    require_admin(request)
    return request.app.state.audit.verify_chain()
