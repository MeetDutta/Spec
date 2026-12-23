"""Comprehensive Phase 2 foundation & security tests (pure stdlib ASGI client — no httpx needed)."""
from __future__ import annotations

import asyncio
import hashlib
import http.cookies
import json
import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlencode

from specguard_app.app import create_app
from specguard_app.config import AppSettings
from specguard_app.database import AppDatabase
from specguard_app.security.audit import AuditTrail
from specguard_app.security.keys import SigningKeyManager
from specguard_app.security.passwords import hash_password, verify_password
from specguard_app.security.rate_limit import LoginRateLimiter
from specguard_app.security.sessions import SessionStore

ROOT = Path(__file__).resolve().parent.parent
PHASE1_MANIFEST = ROOT / "backups" / "phase1_baseline_20261223" / "MANIFEST_BEFORE_SHA256.json"


class MiniASMIClient:
    """Minimal pure-stdlib ASGI HTTP client supporting cookies, forms, and multipart uploads."""

    def __init__(self, app):
        self.app = app
        self.cookies: Dict[str, str] = {}

    async def _lifespan_start_stop(self, fn):
        started = asyncio.Event()
        stop_event = asyncio.Event()

        async def receive():
            if not started.is_set():
                return {"type": "lifespan.startup"}
            await stop_event.wait()
            return {"type": "lifespan.shutdown"}

        async def send(msg):
            if msg["type"] == "lifespan.startup.complete":
                started.set()

        lifespan_task = asyncio.create_task(
            self.app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)
        )
        await started.wait()
        try:
            return await fn()
        finally:
            stop_event.set()
            await lifespan_task

    def request(
        self,
        method: str,
        path: str,
        data: Optional[Dict[str, str]] = None,
        headers: Optional[Dict[str, str]] = None,
        files: Optional[Dict[str, Tuple[str, bytes, str]]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        query = b""
        if "?" in path:
            path, qs = path.split("?", 1)
            query = qs.encode("ascii")

        req_headers = dict(headers or {})
        body = b""
        if files:
            boundary = "----SpecGuardTestBoundary7MA4YWxkTrZu0gW"
            parts: List[bytes] = []
            for k, v in (data or {}).items():
                parts.append(
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
                )
            for field_name, (filename, content, ctype) in files.items():
                parts.append(
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field_name}\"; filename=\"{filename}\"\r\n"
                    f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
                    + content
                    + b"\r\n"
                )
            parts.append(f"--{boundary}--\r\n".encode("utf-8"))
            body = b"".join(parts)
            req_headers["content-type"] = f"multipart/form-data; boundary={boundary}"
        elif data is not None:
            body = urlencode(data).encode("utf-8")
            req_headers["content-type"] = "application/x-www-form-urlencoded"

        if self.cookies:
            req_headers["cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        req_headers["host"] = "127.0.0.1:8765"

        asgi_headers = [(k.lower().encode("latin1"), str(v).encode("latin1")) for k, v in req_headers.items()]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": query,
            "headers": asgi_headers,
            "client": ("127.0.0.1", 54321),
            "server": ("127.0.0.1", 8765),
        }

        sent_body = False

        async def receive():
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        status_code = 500
        resp_headers: Dict[str, str] = {}
        set_cookies: List[str] = []
        resp_body = bytearray()

        async def send(msg):
            nonlocal status_code
            if msg["type"] == "http.response.start":
                status_code = int(msg["status"])
                for k, v in msg.get("headers", []):
                    key = k.decode("latin1").lower()
                    val = v.decode("latin1")
                    if key == "set-cookie":
                        set_cookies.append(val)
                    resp_headers[key] = val
            elif msg["type"] == "http.response.body":
                resp_body.extend(msg.get("body", b""))

        async def run():
            await self.app(scope, receive, send)

        asyncio.run(run())

        for raw_sc in set_cookies:
            sc = http.cookies.SimpleCookie()
            sc.load(raw_sc)
            for name, morsel in sc.items():
                if morsel["max-age"] == "0" or morsel.value == "":
                    self.cookies.pop(name, None)
                else:
                    self.cookies[name] = morsel.value
        if set_cookies:
            resp_headers["set-cookie"] = " || ".join(set_cookies)
        return status_code, resp_headers, bytes(resp_body)


def _extract_csrf(html_bytes: bytes) -> str:
    text = html_bytes.decode("utf-8", errors="replace")
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', text)
    assert m, f"CSRF token not found in HTML: {text[:400]}"
    return m.group(1)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class Phase2FoundationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_p2_"))
        self.settings = AppSettings(
            host="127.0.0.1",
            port=8765,
            rate_limit_max_attempts=3,
            rate_limit_window_seconds=60,
            pbkdf2_iterations=100_000,  # OWASP floor; keeps unit test suite crisp while prod defaults 310_000
        )
        # Override paths strictly into temp dir
        self.settings.data_dir = self.tmp / "data"
        self.settings.db_path = self.settings.data_dir / "app_data.db"
        self.settings.legacy_db_path = ROOT / "data" / "specguard.db"
        self.settings.uploads_dir = self.settings.data_dir / "uploads_v2"
        self.settings.exports_dir = self.settings.data_dir / "exports"
        self.settings.backups_dir = self.settings.data_dir / "backups"
        self.settings.logs_dir = self.settings.data_dir / "logs"
        self.settings.keys_path = self.settings.data_dir / "session_secret.keys.json"
        self.app = create_app(self.settings)
        self.app.state.db.initialize()

    def _setup_and_login_admin(self, client: MiniASMIClient, username="sgadmin", password="Strong!AdminPassword1"):
        st, _, body = client.request("GET", "/setup")
        self.assertEqual(st, 200)
        csrf = _extract_csrf(body)
        st, hdrs, _ = client.request(
            "POST",
            "/setup",
            data={"username": username, "password": password, "confirm_password": password, "csrf_token": csrf},
        )
        self.assertEqual(st, 303)
        self.assertIn("/login", hdrs["location"])

        st, _, body = client.request("GET", "/login")
        self.assertEqual(st, 200)
        csrf = _extract_csrf(body)
        st, hdrs, _ = client.request("POST", "/login", data={"username": username, "password": password, "csrf_token": csrf})
        self.assertEqual(st, 303)
        self.assertEqual(hdrs["location"], "/")
        return hdrs

    def _login(self, client: MiniASMIClient, username: str, password: str):
        st, _, body = client.request("GET", "/login")
        csrf = _extract_csrf(body)
        return client.request("POST", "/login", data={"username": username, "password": password, "csrf_token": csrf})

    def test_01_database_migrations_fk_wal_backup_restore(self):
        from specguard_app.database import MIGRATIONS
        db = self.app.state.db
        expected_ver = max(m[0] for m in MIGRATIONS)
        self.assertEqual(db.schema_version(), expected_ver)
        self.assertEqual(db.integrity_check(), "ok")
        conn = db.connect()
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            self.assertEqual(fk, 1)
            # Idempotent re-initialize
            self.assertEqual(db.initialize(), expected_ver)
            # Guardrail: refuse to touch legacy specguard.db
            with self.assertRaises(ValueError):
                AppDatabase(self.tmp / "specguard.db")
        finally:
            conn.close()

        # Online backup & verified restore
        backup_info = db.backup_to(self.settings.backups_dir, label="unit")
        self.assertTrue(Path(backup_info["backup_path"]).is_file())
        restored_path = self.tmp / "restored_app_data.db"
        res = AppDatabase.restore_from(Path(backup_info["backup_path"]), restored_path, expected_sha256=backup_info["sha256"])
        self.assertEqual(res["integrity"], "ok")
        with self.assertRaises(ValueError):
            AppDatabase.restore_from(Path(backup_info["backup_path"]), restored_path, expected_sha256="0" * 64)

    def test_02_first_run_admin_setup_and_lockout(self):
        client = MiniASMIClient(self.app)
        # Uninitialized app redirects / -> /setup
        st, hdrs, _ = client.request("GET", "/")
        self.assertEqual(st, 303)
        self.assertEqual(hdrs["location"], "/setup")

        # Weak password rejected
        st, _, body = client.request("GET", "/setup")
        csrf = _extract_csrf(body)
        st, _, _ = client.request("POST", "/setup", data={"username": "admin1", "password": "weak", "confirm_password": "weak", "csrf_token": csrf})
        self.assertEqual(st, 400)

        # Valid admin creation succeeds
        self._setup_and_login_admin(client)

        # Second attempt at /setup is permanently locked out
        st, hdrs, _ = client.request("GET", "/setup")
        self.assertEqual(st, 303)
        self.assertEqual(hdrs["location"], "/login")

    def test_03_login_logout_cookie_flags_and_expiry(self):
        client = MiniASMIClient(self.app)
        hdrs = self._setup_and_login_admin(client, username="alice_admin", password="Strong!AdminPassword1")
        sc = hdrs.get("set-cookie", "")
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=lax", sc)
        # Cookie must NOT contain username, role, or plaintext session data
        cookie_val = client.cookies[self.settings.cookie_name]
        self.assertNotIn("alice_admin", cookie_val)
        self.assertNotIn("admin", cookie_val)

        # Session expiration test via SessionStore
        store: SessionStore = self.app.state.sessions
        now_ts = int(time.time())
        sid, signed, _ = store.create_session(1, "alice_admin", "admin", now_ts=now_ts - 40_000)
        self.assertIsNone(store.get_session(signed, now_ts=now_ts))

        # Logout invalidates DB session
        st, _, body = client.request("GET", "/")
        csrf = _extract_csrf(body)
        st, _, _ = client.request("POST", "/logout", data={"csrf_token": csrf})
        self.assertEqual(st, 303)
        self.assertNotIn(self.settings.cookie_name, client.cookies)
        # Re-using old signed cookie fails
        client.cookies[self.settings.cookie_name] = cookie_val
        st, hdrs, _ = client.request("GET", "/")
        self.assertEqual(st, 303)
        self.assertEqual(hdrs["location"], "/login")

    def test_04_session_invalidation_and_key_rotation(self):
        client = MiniASMIClient(self.app)
        self._setup_and_login_admin(client)
        old_cookie = client.cookies[self.settings.cookie_name]

        # Tampered cookie rejected
        tampered = old_cookie[:-1] + ("A" if old_cookie[-1] != "A" else "B")
        t_client = MiniASMIClient(self.app)
        t_client.cookies[self.settings.cookie_name] = tampered
        st, _, _ = t_client.request("GET", "/api/documents")
        self.assertEqual(st, 401)

        # Rotate key keeping previous valid -> existing session STILL works
        st, _, body = client.request("GET", "/admin/users")
        csrf = _extract_csrf(body)
        st, _, rbody = client.request("POST", "/admin/keys/rotate", data={"drop_previous": "0", "csrf_token": csrf})
        self.assertEqual(st, 200)
        rot = json.loads(rbody)
        self.assertFalse(rot["dropped_previous"])
        st, _, _ = client.request("GET", "/api/documents")
        self.assertEqual(st, 200)

        # Rotate key dropping previous -> old cookie immediately invalidated!
        st, _, body = client.request("GET", "/admin/users")
        csrf = _extract_csrf(body)
        st, _, _ = client.request("POST", "/admin/keys/rotate", data={"drop_previous": "1", "csrf_token": csrf})
        self.assertEqual(st, 200)
        st, _, _ = client.request("GET", "/api/documents")
        self.assertEqual(st, 401)

    def test_05_csrf_protection(self):
        client = MiniASMIClient(self.app)
        # Missing CSRF on /setup -> 403
        st, _, _ = client.request("POST", "/setup", data={"username": "adminx", "password": "Strong!AdminPassword1", "confirm_password": "Strong!AdminPassword1"})
        self.assertEqual(st, 403)
        self._setup_and_login_admin(client)
        # Wrong CSRF on /logout -> 403
        st, _, _ = client.request("POST", "/logout", data={"csrf_token": "bad-token"})
        self.assertEqual(st, 403)
        # Wrong CSRF on /admin/users/create -> 403
        st, _, _ = client.request("POST", "/admin/users/create", data={"username": "rev1", "password": "Strong!ReviewerPass1", "role": "reviewer", "csrf_token": "nope"})
        self.assertEqual(st, 403)
        # Wrong CSRF on /documents/upload -> 403
        st, _, _ = client.request("POST", "/documents/upload", data={"csrf_token": "nope"}, files={"file": ("a.txt", b"hello", "text/plain")})
        self.assertEqual(st, 403)

    def test_06_login_rate_limiting(self):
        client = MiniASMIClient(self.app)
        self._setup_and_login_admin(client)
        # Log out
        st, _, body = client.request("GET", "/")
        client.request("POST", "/logout", data={"csrf_token": _extract_csrf(body)})
        # 3 wrong attempts (configured max=3)
        for _ in range(3):
            st, _, _ = self._login(client, "sgadmin", "Wrong!Password999")
            self.assertEqual(st, 401)
        # 4th attempt rate-limited with 429
        st, _, body = self._login(client, "sgadmin", "Strong!AdminPassword1")
        self.assertEqual(st, 429)
        self.assertIn(b"Too many failed attempts", body)

    def test_07_and_08_rbac_and_idor_document_isolation(self):
        admin_client = MiniASMIClient(self.app)
        self._setup_and_login_admin(admin_client)
        st, _, body = admin_client.request("GET", "/admin/users")
        csrf = _extract_csrf(body)
        # Create two reviewers: rev_a and rev_b
        for name, pw in (("rev_a", "Strong!ReviewerA1"), ("rev_b", "Strong!ReviewerB1")):
            st, _, _ = admin_client.request(
                "POST",
                "/admin/users/create",
                data={"username": name, "password": pw, "role": "reviewer", "csrf_token": csrf},
            )
            self.assertEqual(st, 303)

        rev_a = MiniASMIClient(self.app)
        rev_b = MiniASMIClient(self.app)
        self.assertEqual(self._login(rev_a, "rev_a", "Strong!ReviewerA1")[0], 303)
        self.assertEqual(self._login(rev_b, "rev_b", "Strong!ReviewerB1")[0], 303)

        # RBAC: reviewer cannot access admin routes
        for route in ("/admin/users", "/admin/audit", "/admin/audit/verify"):
            st, _, _ = rev_a.request("GET", route)
            self.assertEqual(st, 403, f"Expected 403 for reviewer on {route}")

        # rev_a uploads a private doc and a shared doc
        csrf_a = _extract_csrf(rev_a.request("GET", "/")[2])
        st, _, body = rev_a.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"visibility": "private", "csrf_token": csrf_a},
            files={"file": ("../secret.txt", b"confidential spec", "text/plain")},
        )
        self.assertEqual(st, 201)
        priv_doc = json.loads(body)["document"]
        # Safe filename sanitization check
        self.assertEqual(priv_doc["filename"], "secret.txt")

        st, _, body = rev_a.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"visibility": "shared", "csrf_token": csrf_a},
            files={"file": ("shared_note.txt", b"shared spec", "text/plain")},
        )
        self.assertEqual(st, 201)
        shared_doc = json.loads(body)["document"]

        # IDOR: rev_b cannot see private doc in list, view HTML, read API, or delete it
        rev_b_list = json.loads(rev_b.request("GET", "/api/documents")[2])["documents"]
        rev_b_ids = {d["id"] for d in rev_b_list}
        self.assertNotIn(priv_doc["id"], rev_b_ids)
        self.assertIn(shared_doc["id"], rev_b_ids)
        self.assertEqual(rev_b.request("GET", f"/documents/{priv_doc['id']}")[0], 403)
        self.assertEqual(rev_b.request("GET", f"/api/documents/{priv_doc['id']}")[0], 403)
        csrf_b = _extract_csrf(rev_b.request("GET", "/")[2])
        self.assertEqual(rev_b.request("POST", f"/documents/{priv_doc['id']}/delete", data={"csrf_token": csrf_b})[0], 403)
        self.assertEqual(rev_b.request("POST", f"/documents/{shared_doc['id']}/delete", data={"csrf_token": csrf_b})[0], 403)

        # Admin can access both
        self.assertEqual(admin_client.request("GET", f"/api/documents/{priv_doc['id']}")[0], 200)

    def test_09_audit_log_append_only_and_hash_chain(self):
        audit: AuditTrail = self.app.state.audit
        audit.log("test_event", username="tester", detail="password=TopSecret123! hello")
        entries = audit.list_recent(limit=10)
        self.assertEqual(len(entries), 1)
        # Secret redaction check
        self.assertNotIn("TopSecret123!", entries[0]["detail"])
        self.assertIn("[REDACTED]", entries[0]["detail"])

        # SQLite append-only triggers block UPDATE and DELETE
        conn = self.app.state.db.connect()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE audit_logs SET detail = 'tampered' WHERE id = ?", (entries[0]["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM audit_logs WHERE id = ?", (entries[0]["id"],))
        finally:
            conn.close()

        self.assertTrue(audit.verify_chain()["valid"])

        # Simulate OS-level tamper on isolated copy (drop trigger, mutate row) -> verify_chain MUST detect it
        tamper_copy = self.tmp / "tamper_test.db"
        bk = self.app.state.db.backup_to(self.settings.backups_dir, label="tamper")
        AppDatabase.restore_from(Path(bk["backup_path"]), tamper_copy)
        tc = sqlite3.connect(str(tamper_copy))
        tc.execute("DROP TRIGGER trg_audit_logs_no_update")
        tc.execute("UPDATE audit_logs SET detail = 'forged'")
        tc.commit()
        tc.close()
        tampered_audit = AuditTrail(AppDatabase(tamper_copy))
        res = tampered_audit.verify_chain()
        self.assertFalse(res["valid"])
        self.assertEqual(res["reason"], "entry_hash content mismatch")

    def test_10_health_and_security_headers(self):
        client = MiniASMIClient(self.app)
        st, hdrs, body = client.request("GET", "/health")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["offline"], True)
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertIn("default-src 'self'", hdrs.get("content-security-policy", ""))

        st, _, body = client.request("GET", "/health/ready")
        self.assertEqual(st, 200)
        ready = json.loads(body)
        self.assertEqual(ready["status"], "ready")
        self.assertEqual(ready["components"]["database"], "OK")
        self.assertEqual(ready["components"]["audit_chain"], "OK")

    def test_11_and_12_legacy_app_and_db_completely_untouched(self):
        manifest = json.loads(PHASE1_MANIFEST.read_text(encoding="utf-8"))
        expected = {r["path"]: r["sha256"] for r in manifest["files"]}
        critical = [
            "app.py",
            "run_web.py",
            "check_specguard.py",
            "verify_environment.py",
            "START_SPECguard.bat",
            "STOP_SPECguard.bat",
            "CHECK_SPECguard.bat",
            "start_specguard.sh",
            "stop_specguard.sh",
            "check_specguard.sh",
            "data/specguard.db",
            "specguard/web/templates/index.html",
            "standards/mechanical/asme_y14_demo.json",
            "standards/electrical/iec_60364_demo.json",
            "standards/chemical/process_safety_demo.json",
            "SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz",
        ]
        for rel in critical:
            actual = _sha256(ROOT / rel)
            self.assertEqual(actual, expected[rel], f"Legacy file changed unexpectedly: {rel}")

    def test_13_no_external_urls_and_no_forbidden_imports(self):
        pkg = ROOT / "specguard_app"
        for f in pkg.rglob("*"):
            if not f.is_file():
                continue
            if f.suffix in {".html", ".css", ".js"}:
                text = f.read_text(encoding="utf-8")
                self.assertEqual(re.findall(r"https?://", text), [], f"External URL found in {f}")
            if f.suffix == ".py":
                text = f.read_text(encoding="utf-8")
                self.assertFalse(text.startswith("\ufeff"), f"UTF-8 BOM found in {f}")
                for forbidden in ("itsdangerous", "pytesseract", "PySide6", "llama_cpp", "sklearn", "openai", "anthropic"):
                    self.assertNotIn(f"import {forbidden}", text, f"Unexpected dep {forbidden} in {f}")
                    self.assertNotIn(f"from {forbidden}", text, f"Unexpected dep {forbidden} in {f}")

    def test_password_hashing_work_factor(self):
        hashed = hash_password("My!SecurePass123", iterations=100_000)
        self.assertTrue(hashed.startswith("pbkdf2_sha256$100000$"))
        self.assertTrue(verify_password("My!SecurePass123", hashed))
        self.assertFalse(verify_password("Wrong!Pass123", hashed))


if __name__ == "__main__":
    unittest.main()
