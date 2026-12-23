from __future__ import annotations
import hashlib, hmac, html, json, os, secrets, shutil, sqlite3, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from sqlite_sessions import SQLiteSessionMiddleware
from jinja2 import Environment, FileSystemLoader, select_autoescape

from models import DocBlock, DetectedError, DocumentSession
from parsers import parse_file, SUPPORTED_EXTS
from engines.suite import run_all_engines
from exporter import save_new_copy
from format_profiler import build_format_profile, match_format_profile
from format_comparison import compare_document_to_profile, compare_profiles
from ml_checker import analyze_document
from llm_resolver import resolve_issues

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
UPLOADS = DATA / "uploads"
EXPORTS = DATA / "exports"
PROFILES = BASE / "rules" / "profiles"
DB_PATH = DATA / "app_data.db"
for d in (DATA, UPLOADS, EXPORTS, PROFILES): d.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="DocReady Offline Document Audit", version="2.2.0")
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")

def load_session_secret() -> str:
    configured = os.getenv("DOC_AUDIT_SECRET", "").strip()
    if configured:
        return configured
    secret_file = DATA / "session_secret.key"
    if not secret_file.exists():
        secret_file.write_text(secrets.token_urlsafe(48), encoding="ascii")
    return secret_file.read_text(encoding="ascii").strip()

app.add_middleware(
    SQLiteSessionMiddleware,
    database_path=str(DB_PATH),
    secret_key=load_session_secret(),
    max_age=int(os.getenv("DOC_AUDIT_SESSION_SECONDS", "28800")),
    https_only=os.getenv("DOC_AUDIT_COOKIE_SECURE", "0") == "1",
)
templates = Environment(loader=FileSystemLoader(str(BASE / "templates")), autoescape=select_autoescape(["html","xml"]))

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con

def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return salt.hex() + "$" + digest.hex()

def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        candidate = hash_password(password, bytes.fromhex(salt_hex)).split("$",1)[1]
        return hmac.compare_digest(candidate, digest_hex)
    except Exception: return False

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'reviewer', active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, filename TEXT NOT NULL, stored_path TEXT NOT NULL, uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL, blocks_json TEXT NOT NULL, findings_json TEXT NOT NULL, ml_json TEXT, llm_json TEXT, profile_match_json TEXT);
        CREATE TABLE IF NOT EXISTS profiles(id INTEGER PRIMARY KEY, name TEXT NOT NULL, path TEXT UNIQUE NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, action TEXT NOT NULL, detail TEXT, timestamp TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(session_id TEXT PRIMARY KEY, data_json TEXT NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);
        """)
        con.execute("DELETE FROM sessions WHERE expires_at<=?", (__import__("time").time(),))
        bootstrap_credentials = []
        for username, role, env_name in (
            ("admin", "admin", "DOC_AUDIT_ADMIN_PASSWORD"),
            ("reviewer", "reviewer", "DOC_AUDIT_REVIEWER_PASSWORD"),
        ):
            if not con.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                password = os.getenv(env_name, "").strip() or secrets.token_urlsafe(18)
                con.execute(
                    "INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)",
                    (username, hash_password(password), role, now()),
                )
                if not os.getenv(env_name, "").strip():
                    bootstrap_credentials.append(f"{username}: {password}")
        if bootstrap_credentials:
            credentials_file = DATA / "INITIAL_CREDENTIALS.txt"
            credentials_file.write_text(
                "DocReady Offline initial local account credentials\n"
                "Change these passwords immediately after first login.\n\n"
                + "\n".join(bootstrap_credentials) + "\n",
                encoding="utf-8",
            )

def audit(username, action, detail=""):
    with db() as con: con.execute("INSERT INTO audit_logs(username,action,detail,timestamp) VALUES(?,?,?,?)", (username, action, str(detail)[:3000], now()))

def current_user(request: Request):
    username = request.session.get("username")
    if not username: return None
    with db() as con:
        row = con.execute("SELECT username,role,active FROM users WHERE username=?", (username,)).fetchone()
    if not row or not row["active"]:
        request.session.clear(); return None
    return dict(row)

def require_user(request: Request):
    user = current_user(request)
    if not user: raise HTTPException(status_code=401, detail="Login required")
    return user

def render(request: Request, template: str, **ctx):
    user = current_user(request)
    return templates.get_template(template).render(request=request, user=user, **ctx)

def profiles_list():
    items=[]
    with db() as con:
        rows=con.execute("SELECT * FROM profiles ORDER BY name").fetchall()
    for r in rows:
        try: p=json.loads(Path(r["path"]).read_text(encoding="utf-8")); items.append((r,p))
        except Exception: continue
    # Also discover profiles already in the folder.
    known={str(Path(r["path"]).resolve()) for r,p in items}
    for f in PROFILES.glob("*.json"):
        if str(f.resolve()) not in known:
            try: items.append(({"id":None,"name":f.stem,"path":str(f)},json.loads(f.read_text(encoding="utf-8"))))
            except Exception: pass
    return items

def jsonable_findings(errors):
    return [{"error_id":e.error_id,"block_idx":e.block_idx,"location":e.location,"err_type":e.err_type,"original":e.original,"probable":e.probable,"confidence":e.confidence,"reason":e.reason,"decision":e.decision,"final_text":e.final_text} for e in errors]

def get_doc(doc_id):
    with db() as con: row=con.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not row: raise HTTPException(404,"Document not found")
    return dict(row)

@app.on_event("startup")
def startup(): init_db()

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    if not current_user(request): return RedirectResponse("/login",303)
    with db() as con:
        docs=con.execute("SELECT id,filename,uploaded_by,created_at,findings_json FROM documents ORDER BY created_at DESC LIMIT 30").fetchall()
        logs=con.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 8").fetchall()
    summaries=[]
    for d in docs:
        try: count=len(json.loads(d["findings_json"]))
        except Exception: count=0
        summaries.append({**dict(d),"issue_count":count})
    return HTMLResponse(render(request,"dashboard.html",docs=summaries,profiles=profiles_list(),logs=logs))

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request): return HTMLResponse(render(request,"login.html",error=None))

@app.post("/login")
def login(request: Request, username: str=Form(...), password: str=Form(...)):
    with db() as con: row=con.execute("SELECT * FROM users WHERE username=? AND active=1",(username.strip(),)).fetchone()
    if not row or not verify_password(password,row["password_hash"]):
        audit(username.strip() or "unknown","login_failed","Invalid credentials")
        return HTMLResponse(render(request,"login.html",error="Invalid username or password."),status_code=401)
    request.session.clear(); request.session["username"]=row["username"]
    audit(row["username"],"login","Successful login")
    return RedirectResponse("/",303)

@app.post("/logout")
def logout(request: Request):
    user=current_user(request)
    if user: audit(user["username"],"logout","User logged out")
    request.session.clear()
    return RedirectResponse("/login",303)

@app.post("/upload")
async def upload(request: Request, file: UploadFile=File(...)):
    user=require_user(request)
    ext=Path(file.filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTS: raise HTTPException(400,f"Unsupported file type: {ext}")
    doc_id=uuid.uuid4().hex
    safe_name=Path(file.filename or "upload").name
    dest=UPLOADS/f"{doc_id}{ext}"
    max_upload_bytes = 50 * 1024 * 1024
    bytes_written = 0
    try:
        with dest.open("wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                bytes_written += len(chunk)
                if bytes_written > max_upload_bytes:
                    raise HTTPException(413, "File exceeds 50 MB limit.")
                output.write(chunk)
        if bytes_written == 0:
            raise HTTPException(400, "The uploaded file is empty.")
        blocks=parse_file(dest)
        match=match_format_profile(dest,[p for _,p in profiles_list()])
        profile=match.get("matched_profile")
        errors=run_all_engines(blocks, template_profile=profile)
        ml=analyze_document(dest,profile)
        payload=jsonable_findings(errors)
        with db() as con:
            con.execute("INSERT INTO documents(id,filename,stored_path,uploaded_by,created_at,blocks_json,findings_json,ml_json,profile_match_json) VALUES(?,?,?,?,?,?,?,?,?)",
                (doc_id,safe_name,str(dest),user["username"],now(),json.dumps([{"block_id":b.block_id,"location":b.location,"text":b.text,"meta":b.meta} for b in blocks]),json.dumps(payload),json.dumps(ml),json.dumps(match)))
        audit(user["username"],"document_inspected",f"{safe_name}; blocks={len(blocks)}; findings={len(errors)}")
    except Exception:
        dest.unlink(missing_ok=True); raise
    return RedirectResponse(f"/documents/{doc_id}/review",303)

@app.get("/documents/{doc_id}", response_class=HTMLResponse)
def document_page(request: Request, doc_id: str):
    require_user(request); row=get_doc(doc_id)
    return HTMLResponse(render(request,"document.html",doc=row,blocks=json.loads(row["blocks_json"]),findings=json.loads(row["findings_json"]),ml=json.loads(row["ml_json"] or "{}"),llm=json.loads(row["llm_json"] or "{}"),match=json.loads(row["profile_match_json"] or "{}")))

def _preview_block_html(text: str, findings: list[dict], block_idx: int, reviewed: bool) -> str:
    """Render exact, non-overlapping issue anchors for both review panes."""
    # Match against the original plain text, not already-generated HTML. This
    # prevents repeated/overlapping findings from nesting marks or drifting.
    candidates = []
    used_spans: list[tuple[int, int]] = []
    for item in findings:
        if int(item.get("block_idx", -1)) != block_idx:
            continue
        original = str(item.get("original") or "")
        if not original:
            continue
        folded_text = text.casefold()
        folded_needle = original.casefold()
        cursor = 0
        match = -1
        while cursor <= len(text):
            pos = folded_text.find(folded_needle, cursor)
            if pos < 0:
                break
            span = (pos, pos + len(original))
            if not any(span[0] < old_end and span[1] > old_start for old_start, old_end in used_spans):
                match = pos
                break
            cursor = pos + max(1, len(original))
        if match < 0:
            continue
        end = match + len(original)
        used_spans.append((match, end))
        candidates.append((match, end, item))

    candidates.sort(key=lambda entry: (entry[0], entry[1]))
    parts = []
    cursor = 0
    for start, end, item in candidates:
        if start < cursor:
            continue
        parts.append(html.escape(text[cursor:start]))
        confidence = str(item.get("confidence", "low")).lower()
        reason_text = str(item.get("reason", ""))
        issue_id = html.escape(str(item.get("error_id", "")), quote=True)
        err_type = html.escape(str(item.get("err_type", "Finding")), quote=True)
        probable = html.escape(str(item.get("probable") or "Manual review required"), quote=True)
        decision = item.get("decision", "pending")
        replacement = item.get("final_text") if decision in {"confirmed", "manual"} else None
        if reviewed and replacement is not None:
            visible = html.escape(str(replacement))
            css = "accepted"
        else:
            visible = html.escape(text[start:end])
            css = "kept" if decision == "ignored" else f"severity-{confidence}"
        tooltip = f"{err_type} | Severity: {confidence} | {reason_text} | Suggested: {item.get('probable') or 'Manual review required'}"
        parts.append(
            f'<mark class="{css}" data-issue-mark="1" data-issue-id="{issue_id}" '
            f'data-severity="{html.escape(confidence, quote=True)}" '
            f'title="{html.escape(tooltip, quote=True)}" tabindex="0">{visible}</mark>'
        )
        cursor = end
    parts.append(html.escape(text[cursor:]))
    return "".join(parts)

@app.get("/documents/{doc_id}/review", response_class=HTMLResponse)
def review_workspace(request: Request, doc_id: str):
    require_user(request); row=get_doc(doc_id)
    blocks=json.loads(row["blocks_json"]); findings=json.loads(row["findings_json"])
    previews=[]
    for idx, block in enumerate(blocks):
        meta = block.get("meta") or {}
        previews.append({
            "block_id": block.get("block_id", f"B{idx+1}"),
            "kind": meta.get("kind", "para"),
            "original_html": _preview_block_html(block.get("text", ""), findings, idx, False),
            "reviewed_html": _preview_block_html(block.get("text", ""), findings, idx, True),
        })
    # Give each finding a short natural-language excerpt instead of exposing parser
    # internals such as Story/Para or block IDs in the review UI.
    for item in findings:
        idx = int(item.get("block_idx", -1))
        source = blocks[idx].get("text", "") if 0 <= idx < len(blocks) else ""
        needle = str(item.get("original") or "")
        if source and needle and needle.casefold() in source.casefold():
            pos = source.casefold().find(needle.casefold())
            start, end = max(0, pos - 65), min(len(source), pos + len(needle) + 65)
            excerpt = source[start:end].strip()
            item["context"] = ("…" if start else "") + excerpt + ("…" if end < len(source) else "")
        else:
            item["context"] = source[:150].strip() + ("…" if len(source) > 150 else "")
    return HTMLResponse(render(request,"review_workspace.html",doc=row,blocks=previews,findings=findings,profile_match=json.loads(row["profile_match_json"] or "{}"),profiles=profiles_list()))

@app.post("/documents/{doc_id}/issue/{issue_id}")
def update_issue(request: Request, doc_id: str, issue_id: str, decision: str=Form(...), manual_text: str=Form(""), return_to: str=Form("document")):
    user=require_user(request); row=get_doc(doc_id); findings=json.loads(row["findings_json"])
    item=next((x for x in findings if x["error_id"]==issue_id),None)
    if not item: raise HTTPException(404,"Finding not found")
    if decision=="confirm":
        if item.get("probable") is None: raise HTTPException(400,"No probable correction exists.")
        item["decision"]="confirmed"; item["final_text"]=item["probable"]
    elif decision=="manual":
        item["decision"]="manual"; item["final_text"]=manual_text
    elif decision=="keep":
        item["decision"]="ignored"; item["final_text"]=item["original"]
    else: raise HTTPException(400,"Invalid decision")
    with db() as con: con.execute("UPDATE documents SET findings_json=? WHERE id=?",(json.dumps(findings),doc_id))
    audit(user["username"],"issue_reviewed",f"{row['filename']} {issue_id}: {decision}")
    destination = f"/documents/{doc_id}/review#issue-{issue_id}" if return_to == "review" else f"/documents/{doc_id}#issue-{issue_id}"
    return RedirectResponse(destination,303)

@app.post("/documents/{doc_id}/confirm-high")
def confirm_high_confidence(request: Request, doc_id: str):
    user=require_user(request); row=get_doc(doc_id); findings=json.loads(row["findings_json"])
    changed=0
    for item in findings:
        if item.get("decision", "pending") == "pending" and str(item.get("confidence", "")).lower() == "high" and item.get("probable") is not None:
            item["decision"]="confirmed"; item["final_text"]=item["probable"]; changed+=1
    with db() as con: con.execute("UPDATE documents SET findings_json=? WHERE id=?",(json.dumps(findings),doc_id))
    audit(user["username"],"bulk_issue_reviewed",f"{row['filename']}: confirmed {changed} high-confidence findings")
    return RedirectResponse(f"/documents/{doc_id}/review",303)

@app.post("/documents/{doc_id}/llm")
def run_llm(request: Request, doc_id: str):
    user=require_user(request); row=get_doc(doc_id); findings=json.loads(row["findings_json"])
    result=resolve_issues(findings, [b.get("text","") for b in json.loads(row["blocks_json"])])
    with db() as con: con.execute("UPDATE documents SET llm_json=? WHERE id=?",(json.dumps(result),doc_id))
    audit(user["username"],"llm_resolution",f"{row['filename']}: {result.get('status')}")
    return RedirectResponse(f"/documents/{doc_id}#llm",303)

@app.post("/documents/{doc_id}/export")
def export_doc(request: Request, doc_id: str):
    user=require_user(request); row=get_doc(doc_id); src=Path(row["stored_path"])
    blocks=[DocBlock(x["block_id"],x["location"],x["text"],x.get("meta",{})) for x in json.loads(row["blocks_json"])]
    sess=DocumentSession(src,blocks)
    for x in json.loads(row["findings_json"]):
        e=DetectedError(x["error_id"],int(x["block_idx"]),x["location"],x["err_type"],x["original"],x.get("probable"),x["confidence"],x["reason"],x.get("decision","pending"),x.get("final_text"))
        sess.errors.append(e)
    target=EXPORTS/f"{Path(row['filename']).stem}_reviewed{Path(row['filename']).suffix}"
    out=save_new_copy(sess,target)
    audit(user["username"],"copy_exported",f"{row['filename']} -> {out.name}")
    return FileResponse(out,filename=out.name,media_type="application/octet-stream")

@app.post("/profiles/create")
async def create_profile(request: Request, name: str=Form(...), samples: list[UploadFile]=File(...)):
    user=require_user(request)
    if not name.strip(): raise HTTPException(400,"Profile name is required.")
    tempdir=DATA/"profile_samples"/uuid.uuid4().hex; tempdir.mkdir(parents=True,exist_ok=True)
    paths=[]
    try:
        for sample in samples:
            ext=Path(sample.filename or "").suffix.lower()
            if ext not in SUPPORTED_EXTS: continue
            p=tempdir/(uuid.uuid4().hex+ext); p.write_bytes(await sample.read()); paths.append(p)
        if not paths: raise HTTPException(400,"Upload at least one supported sample.")
        out=build_format_profile(name.strip(),paths,PROFILES)
        profile=json.loads(out.read_text(encoding="utf-8"))
        # Store snapshots so optional ML can use them only when enough samples exist.
        from format_profiler import extract_document_snapshot
        profile["sample_snapshots"]=[extract_document_snapshot(p) for p in paths]
        out.write_text(json.dumps(profile,indent=2),encoding="utf-8")
        with db() as con:
            con.execute("INSERT OR REPLACE INTO profiles(name,path,created_by,created_at) VALUES(?,?,?,?)",(name.strip(),str(out),user["username"],now()))
        audit(user["username"],"profile_built",f"{name.strip()}; samples={len(paths)}")
    finally: shutil.rmtree(tempdir,ignore_errors=True)
    return RedirectResponse("/",303)

@app.get("/compare", response_class=HTMLResponse)
def compare_page(request: Request, doc_id: str | None=None, profile_path: str | None=None):
    require_user(request)
    result=None
    if doc_id and profile_path:
        row=get_doc(doc_id)
        candidate=Path(profile_path).resolve()
        if candidate.parent != PROFILES.resolve(): raise HTTPException(400,"Invalid profile path")
        profile=json.loads(candidate.read_text(encoding="utf-8"))
        result=compare_document_to_profile(Path(row["stored_path"]),profile)
        user=current_user(request); audit(user["username"],"profile_compared",f"{row['filename']} vs {profile.get('format_name')}")
    return HTMLResponse(render(request,"compare.html",docs=list_documents(),profiles=profiles_list(),result=result,selected_doc=doc_id,selected_profile=profile_path))

def list_documents():
    with db() as con: return [dict(r) for r in con.execute("SELECT id,filename FROM documents ORDER BY created_at DESC").fetchall()]


@app.get("/compare-profiles", response_class=HTMLResponse)
def compare_two_profiles(request: Request, profile_a: str | None=None, profile_b: str | None=None):
    require_user(request)
    result=None
    if profile_a and profile_b:
        pa=Path(profile_a).resolve(); pb=Path(profile_b).resolve()
        if pa.parent != PROFILES.resolve() or pb.parent != PROFILES.resolve():
            raise HTTPException(400,"Invalid profile path")
        result=compare_profiles(json.loads(pa.read_text(encoding="utf-8")),json.loads(pb.read_text(encoding="utf-8")))
        user=current_user(request); audit(user["username"],"profiles_compared",f"{result['profile_a']} vs {result['profile_b']}")
    return HTMLResponse(render(request,"compare_profiles.html",profiles=profiles_list(),result=result,selected_a=profile_a,selected_b=profile_b))

@app.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request):
    user=require_user(request)
    if user["role"]!="admin": raise HTTPException(403,"Admin role required.")
    with db() as con: logs=[dict(r) for r in con.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 500").fetchall()]
    return HTMLResponse(render(request,"logs.html",logs=logs))


@app.get("/account", response_class=HTMLResponse)
def account_page(request: Request):
    user=require_user(request)
    return HTMLResponse(render(request,"account.html",message=None,error=None))

@app.post("/account/password")
def change_password(request: Request, current_password: str=Form(...), new_password: str=Form(...), confirm_password: str=Form(...)):
    user=require_user(request)
    if len(new_password)<12:
        return HTMLResponse(render(request,"account.html",message=None,error="New password must be at least 12 characters."),status_code=400)
    if new_password != confirm_password:
        return HTMLResponse(render(request,"account.html",message=None,error="New passwords do not match."),status_code=400)
    with db() as con:
        row=con.execute("SELECT password_hash FROM users WHERE username=?",(user["username"],)).fetchone()
        if not row or not verify_password(current_password,row["password_hash"]):
            return HTMLResponse(render(request,"account.html",message=None,error="Current password is incorrect."),status_code=400)
        con.execute("UPDATE users SET password_hash=? WHERE username=?",(hash_password(new_password),user["username"]))
    audit(user["username"],"password_changed","Account password updated")
    return HTMLResponse(render(request,"account.html",message="Password updated successfully.",error=None))

@app.get("/health")
def health(): return {"status":"ok","app":"DocReady Offline","llm_default":"disabled","ml":__import__("ml_checker").check_ml_status()}


@app.get("/admin/users", response_class=HTMLResponse)
def admin_users_page(request: Request):
    user=require_user(request)
    if user["role"] != "admin":
        raise HTTPException(403, "Admin role required.")
    with db() as con:
        users=[dict(r) for r in con.execute("SELECT id,username,role,active,created_at FROM users ORDER BY username").fetchall()]
    body = ["<!doctype html><html><head><meta charset='utf-8'><title>User administration</title><link rel='stylesheet' href='/static/style.css'></head><body><main class='container'><h1>User administration</h1><p>Admin-only local account management.</p><form method='post' action='/admin/users/create'><label>Username <input name='username' required minlength='3'></label><label>Password <input name='password' type='password' required minlength='12'></label><label>Role <select name='role'><option value='reviewer'>Reviewer</option><option value='admin'>Admin</option></select></label><button type='submit'>Create user</button></form><table><thead><tr><th>Username</th><th>Role</th><th>Active</th><th>Created</th></tr></thead><tbody>"]
    import html as _html
    for item in users:
        body.append("<tr><td>"+_html.escape(item["username"])+"</td><td>"+_html.escape(item["role"])+"</td><td>"+str(item["active"])+"</td><td>"+_html.escape(item["created_at"])+"</td></tr>")
    body.append("</tbody></table><p><a href='/'>Back to dashboard</a></p></main></body></html>")
    return HTMLResponse("".join(body))

@app.post("/admin/users/create")
def admin_create_user(request: Request, username: str=Form(...), password: str=Form(...), role: str=Form("reviewer")):
    admin=require_user(request)
    if admin["role"] != "admin":
        raise HTTPException(403, "Admin role required.")
    username=username.strip()
    if len(username)<3 or len(password)<12 or role not in {"admin","reviewer"}:
        raise HTTPException(400,"Username must be 3+ chars, password 12+ chars, and role admin/reviewer.")
    try:
        with db() as con:
            con.execute("INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)",
                        (username,hash_password(password),role,now()))
    except sqlite3.IntegrityError:
        raise HTTPException(409,"Username already exists.")
    audit(admin["username"],"user_created",f"{username}; role={role}")
    return RedirectResponse("/admin/users",303)
