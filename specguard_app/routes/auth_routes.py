"""Authentication, first-run administrator setup, and account security routes."""
from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from specguard_app.security.auth import (
    create_user,
    get_current_user,
    has_any_users,
    require_user,
)
from specguard_app.security.csrf import (
    CSRF_COOKIE_NAME,
    get_csrf_token,
    set_anon_csrf_cookie,
    validate_csrf,
)
from specguard_app.security.passwords import (
    hash_password,
    validate_password_strength,
    verify_password,
)

router = APIRouter()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _render_with_csrf(request: Request, template_name: str, status_code: int = 200, **ctx):
    templates = request.app.state.templates
    settings = request.app.state.settings
    user = get_current_user(request)
    csrf_token = get_csrf_token(request)
    html = templates.get_template(template_name).render(
        request=request,
        app_name=settings.app_name,
        app_version=settings.version,
        user=user,
        csrf_token=csrf_token,
        **ctx,
    )
    response = HTMLResponse(html, status_code=status_code)
    if user is None:
        set_anon_csrf_cookie(response, csrf_token, secure=settings.cookie_secure, samesite=settings.cookie_samesite)
    return response


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    db = request.app.state.db
    if has_any_users(db):
        return RedirectResponse("/login", status_code=303)
    return _render_with_csrf(request, "setup.html", error=None)


@router.post("/setup", response_class=HTMLResponse)
async def setup_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    db = request.app.state.db
    audit = request.app.state.audit
    settings = request.app.state.settings

    if has_any_users(db):
        audit.log("setup_blocked", username=username.strip(), detail="Setup attempted after initialization", ip_addr=_client_ip(request))
        return RedirectResponse("/login", status_code=303)

    if password != confirm_password:
        return _render_with_csrf(request, "setup.html", status_code=400, error="Passwords do not match.")

    try:
        user = create_user(
            db=db,
            username=username,
            password=password,
            role="admin",
            iterations=settings.pbkdf2_iterations,
            min_password_length=settings.min_password_length,
        )
    except ValueError as exc:
        return _render_with_csrf(request, "setup.html", status_code=400, error=str(exc))

    audit.log(
        "first_run_admin_created",
        username=user["username"],
        user_id=user["id"],
        resource_type="user",
        resource_id=str(user["id"]),
        detail="Initial administrator account created via first-run setup.",
        ip_addr=_client_ip(request),
    )
    return RedirectResponse("/login?setup=complete", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    db = request.app.state.db
    if not has_any_users(db):
        return RedirectResponse("/setup", status_code=303)
    if get_current_user(request):
        return RedirectResponse("/", status_code=303)
    notice = "Administrator account created. Please sign in." if request.query_params.get("setup") == "complete" else None
    return _render_with_csrf(request, "login.html", error=None, notice=notice)


@router.post("/login")
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    db = request.app.state.db
    sessions = request.app.state.sessions
    limiter = request.app.state.rate_limiter
    audit = request.app.state.audit
    ip_addr = _client_ip(request)
    clean_user = username.strip()

    if not has_any_users(db):
        return RedirectResponse("/setup", status_code=303)

    limited, retry_after = limiter.is_limited(clean_user, ip_addr)
    if limited:
        audit.log(
            "login_rate_limited",
            username=clean_user,
            detail=f"Blocked for {retry_after}s due to repeated failures.",
            ip_addr=ip_addr,
        )
        return _render_with_csrf(
            request,
            "login.html",
            status_code=429,
            error=f"Too many failed attempts. Please wait {retry_after} seconds and try again.",
            notice=None,
        )

    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT id, username, password_hash, role, active FROM users WHERE username = ?",
            (clean_user,),
        ).fetchone()
    finally:
        conn.close()

    if not row or not int(row["active"]) or not verify_password(password, str(row["password_hash"])):
        limiter.record(clean_user, ip_addr, succeeded=False)
        audit.log("login_failed", username=clean_user or "unknown", detail="Invalid credentials.", ip_addr=ip_addr)
        return _render_with_csrf(
            request,
            "login.html",
            status_code=401,
            error="Invalid username or password.",
            notice=None,
        )

    limiter.record(clean_user, ip_addr, succeeded=True)
    # Invalidate any pre-existing session cookie (session fixation protection)
    old_session = getattr(request.state, "session", None)
    if old_session:
        sessions.invalidate_session(old_session["session_id"])

    ua = request.headers.get("user-agent", "")
    _, signed_cookie, _ = sessions.create_session(
        user_id=int(row["id"]),
        username=row["username"],
        role=row["role"],
        ip_addr=ip_addr,
        user_agent=ua,
    )
    audit.log(
        "login_succeeded",
        username=row["username"],
        user_id=int(row["id"]),
        resource_type="session",
        detail="Authenticated session created.",
        ip_addr=ip_addr,
    )
    response = RedirectResponse("/", status_code=303)
    sessions.set_cookie_on_response(response, signed_cookie)
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/")
    return response


@router.post("/logout")
async def logout(request: Request, csrf_token: str = Form("")):
    await validate_csrf(request, form_token=csrf_token)
    sessions = request.app.state.sessions
    audit = request.app.state.audit
    session = getattr(request.state, "session", None)
    if session:
        sessions.invalidate_session(session["session_id"])
        audit.log(
            "logout",
            username=session["username"],
            user_id=session["user_id"],
            resource_type="session",
            detail="Session invalidated on logout.",
            ip_addr=_client_ip(request),
        )
    response = RedirectResponse("/login", status_code=303)
    sessions.clear_cookie_on_response(response)
    return response


@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request):
    if not get_current_user(request):
        return RedirectResponse("/login", status_code=303)
    return _render_with_csrf(request, "account.html", error=None, message=None)


@router.post("/account/password", response_class=HTMLResponse)
async def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    user = require_user(request)
    db = request.app.state.db
    sessions = request.app.state.sessions
    audit = request.app.state.audit
    settings = request.app.state.settings

    if new_password != confirm_password:
        return _render_with_csrf(request, "account.html", status_code=400, error="New passwords do not match.", message=None)
    ok, msg = validate_password_strength(new_password, min_length=settings.min_password_length)
    if not ok:
        return _render_with_csrf(request, "account.html", status_code=400, error=msg, message=None)

    conn = db.connect()
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not row or not verify_password(current_password, str(row["password_hash"])):
            return _render_with_csrf(request, "account.html", status_code=400, error="Current password is incorrect.", message=None)
        from specguard_app.database import utc_now_iso
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0, updated_at = ? WHERE id = ?",
            (hash_password(new_password, iterations=settings.pbkdf2_iterations), utc_now_iso(), user["id"]),
        )
    finally:
        conn.close()

    current_sid = getattr(request.state, "session", {}).get("session_id")
    revoked = sessions.invalidate_user_sessions(user["id"], except_session_id=current_sid)
    audit.log(
        "password_changed",
        username=user["username"],
        user_id=user["id"],
        resource_type="user",
        resource_id=str(user["id"]),
        detail=f"Password updated; invalidated {revoked} other session(s).",
        ip_addr=_client_ip(request),
    )
    return _render_with_csrf(request, "account.html", error=None, message="Password updated successfully.")
