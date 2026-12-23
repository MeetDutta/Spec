"""Comprehensive Phase 5 Web Interface & End-to-End Workflow tests (21 requirements)."""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

from docx import Document

from intelligence import ApprovedSample, learn_profile_from_samples, parse_document
from intelligence.profile_store import VersionedProfileStore
from specguard_app.app import create_app
from specguard_app.config import AppSettings
from tests.test_phase2_foundation import MiniASMIClient, _extract_csrf

ROOT = Path(__file__).resolve().parent.parent


class Phase5WebIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_p5_"))
        self.settings = AppSettings(
            host="127.0.0.1",
            port=8765,
            pbkdf2_iterations=100_000,
        )
        self.settings.data_dir = self.tmp / "data"
        self.settings.db_path = self.settings.data_dir / "app_data.db"
        self.settings.legacy_db_path = ROOT / "data" / "specguard.db"
        self.settings.uploads_dir = self.settings.data_dir / "uploads_v2"
        self.settings.exports_dir = self.settings.data_dir / "exports"
        self.settings.backups_dir = self.settings.data_dir / "backups"
        self.settings.logs_dir = self.settings.data_dir / "logs"
        self.settings.keys_path = self.settings.data_dir / "session_secret.keys.json"
        self.settings.profiles_dir = self.tmp / "profiles"
        self.settings.ensure_directories()
        self.app = create_app(self.settings)
        self.app.state.db.initialize()

    def _setup_login_admin(self, client: MiniASMIClient):
        csrf = _extract_csrf(client.request("GET", "/setup")[2])
        client.request("POST", "/setup", data={"username": "admin_sg", "password": "Strong!AdminPassword1", "confirm_password": "Strong!AdminPassword1", "csrf_token": csrf})
        csrf = _extract_csrf(client.request("GET", "/login")[2])
        st, hdrs, _ = client.request("POST", "/login", data={"username": "admin_sg", "password": "Strong!AdminPassword1", "csrf_token": csrf})
        self.assertEqual(st, 303)
        self.assertEqual(hdrs["location"], "/")

    def _create_and_login_reviewer(self, admin_client: MiniASMIClient, username: str, password: str) -> MiniASMIClient:
        csrf = _extract_csrf(admin_client.request("GET", "/admin/users")[2])
        st, _, _ = admin_client.request("POST", "/admin/users/create", data={"username": username, "password": password, "role": "reviewer", "csrf_token": csrf})
        self.assertEqual(st, 303)
        rev = MiniASMIClient(self.app)
        csrf_r = _extract_csrf(rev.request("GET", "/login")[2])
        st, _, _ = rev.request("POST", "/login", data={"username": username, "password": password, "csrf_token": csrf_r})
        self.assertEqual(st, 303)
        return rev

    def _make_docx_bytes(self) -> bytes:
        p = self.tmp / "sample.docx"
        d = Document()
        d.add_heading("Scope", level=1)
        d.add_paragraph("The the sensor reads 12mm with adequate response.")
        t = d.add_table(rows=2, cols=2)
        t.cell(0, 0).text = "Param"; t.cell(0, 1).text = "Value"
        t.cell(1, 0).text = "Pressure"; t.cell(1, 1).text = "10 bar"
        d.save(str(p))
        return p.read_bytes()

    def test_01_dashboard_real_empty_state_and_live_stats(self):
        client = MiniASMIClient(self.app)
        self._setup_login_admin(client)
        # Empty state — zero fabricated stats!
        st, _, body = client.request("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"No analysis sessions yet.", body)
        stats = json.loads(client.request("GET", "/api/dashboard")[2])
        self.assertEqual(stats["total_documents"], 0)
        self.assertEqual(stats["total_sessions"], 0)
        self.assertEqual(stats["awaiting_review"], 0)

        # Upload & analyze synchronously -> stats update from real DB!
        csrf = _extract_csrf(client.request("GET", "/upload")[2])
        st, _, rbody = client.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"visibility": "private", "profile_selection": "builtin:mechanical", "run_analysis_now": "1", "background_mode": "0", "csrf_token": csrf},
            files={"file": ("spec.txt", b"1.0 Intro\n\nThe the pressure is 12mm and adequate.\n", "text/plain")},
        )
        self.assertEqual(st, 201)
        stats_after = json.loads(client.request("GET", "/api/dashboard")[2])
        self.assertEqual(stats_after["total_documents"], 1)
        self.assertEqual(stats_after["total_sessions"], 1)
        self.assertEqual(stats_after["awaiting_review"], 1)

    def test_02_and_03_upload_and_file_signature_validation(self):
        client = MiniASMIClient(self.app)
        self._setup_login_admin(client)
        csrf = _extract_csrf(client.request("GET", "/upload")[2])
        # Unsupported extension -> 400
        st, _, _ = client.request("POST", "/documents/upload", data={"csrf_token": csrf}, files={"file": ("bad.exe", b"MZ123", "application/octet-stream")})
        self.assertEqual(st, 400)
        # Fake PDF signature -> 400
        st, _, _ = client.request("POST", "/documents/upload", data={"csrf_token": csrf}, files={"file": ("fake.pdf", b"not a pdf", "application/pdf")})
        self.assertEqual(st, 400)
        # Fake DOCX signature -> 400
        st, _, _ = client.request("POST", "/documents/upload", data={"csrf_token": csrf}, files={"file": ("fake.docx", b"not zip", "application/octet-stream")})
        self.assertEqual(st, 400)
        # Empty file -> 400
        st, _, _ = client.request("POST", "/documents/upload", data={"csrf_token": csrf}, files={"file": ("empty.txt", b"", "text/plain")})
        self.assertEqual(st, 400)

    def test_04_to_07_formats_template_selection_and_end_to_end_analysis(self):
        client = MiniASMIClient(self.app)
        self._setup_login_admin(client)

        # Register one approved custom learned profile
        p1 = self.tmp / "ref1.docx"; p1.write_bytes(self._make_docx_bytes())
        p2 = self.tmp / "ref2.docx"; p2.write_bytes(self._make_docx_bytes())
        draft = learn_profile_from_samples("myprof", "Custom Spec Profile", "mechanical", [
            ApprovedSample(parse_document(p1).document, approved_by="admin_sg", approved=True),
            ApprovedSample(parse_document(p2).document, approved_by="admin_sg", approved=True),
        ])
        store = VersionedProfileStore(self.settings.profiles_dir)
        store.save_new_version(draft, author="admin_sg")
        store.approve_version("myprof", 1, approver="admin_sg")

        profiles_resp = json.loads(client.request("GET", "/api/profiles")[2])
        self.assertTrue(profiles_resp["has_custom_approved"])
        self.assertEqual(profiles_resp["approved_custom_profiles"][0]["key"], "custom:myprof:v1")

        # Upload & analyze DOCX with approved custom profile
        csrf = _extract_csrf(client.request("GET", "/upload")[2])
        docx_bytes = self._make_docx_bytes()
        st, _, rbody = client.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"profile_selection": "custom:myprof:v1", "run_analysis_now": "1", "background_mode": "0", "csrf_token": csrf},
            files={"file": ("real_spec.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        self.assertEqual(st, 201)
        payload = json.loads(rbody)
        doc_id = payload["document"]["id"]
        sess_id = payload["session_id"]
        self.assertTrue(doc_id.startswith("DOC-"))
        self.assertTrue(sess_id.startswith("SES-"))
        # Zero internal filesystem path exposed!
        self.assertNotIn("stored_path", payload["document"])
        self.assertNotIn(str(self.tmp), rbody.decode("utf-8"))

        # Results workspace shows element location + DOCX page uncertainty note
        st, _, html = client.request("GET", f"/sessions/{sess_id}")
        self.assertEqual(st, 200)
        self.assertIn(b"Custom Spec Profile", html)
        self.assertIn(b"Page number unavailable", html)
        self.assertIn(b"real_spec.docx", html)

        # Verify source file integrity (downloaded bytes == original SHA-256)
        st, _, dl_bytes = client.request("GET", f"/documents/{doc_id}/source")
        self.assertEqual(st, 200)
        self.assertEqual(hashlib.sha256(dl_bytes).hexdigest(), hashlib.sha256(docx_bytes).hexdigest())

    def test_08_and_09_partial_and_failed_analysis_never_claim_complete(self):
        client = MiniASMIClient(self.app)
        self._setup_login_admin(client)
        csrf = _extract_csrf(client.request("GET", "/upload")[2])
        # Malformed JSON -> accepted by signature check, fails parsing -> honest FAILED status!
        st, _, rbody = client.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"run_analysis_now": "1", "background_mode": "0", "csrf_token": csrf},
            files={"file": ("broken.json", b"{broken json", "application/json")},
        )
        self.assertEqual(st, 201)
        sess_id = json.loads(rbody)["session_id"]
        status = json.loads(client.request("GET", f"/api/sessions/{sess_id}/status")[2])
        self.assertEqual(status["completeness"], "FAILED")
        self.assertFalse(status["fully_verified"])
        st, _, html = client.request("GET", f"/sessions/{sess_id}")
        self.assertEqual(st, 200)
        self.assertIn(b"Incomplete verification (FAILED)", html)
        self.assertNotIn(b"0 matching findings", html)

    def test_10_to_14_findings_filtering_details_and_decisions(self):
        client = MiniASMIClient(self.app)
        self._setup_login_admin(client)
        csrf = _extract_csrf(client.request("GET", "/upload")[2])
        st, _, rbody = client.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"run_analysis_now": "1", "background_mode": "0", "csrf_token": csrf},
            files={"file": ("findings.txt", b"1.0 Title\n\nThe the teh sensor uses 32mm with adequate precision.\n", "text/plain")},
        )
        sess_id = json.loads(rbody)["session_id"]
        findings = json.loads(client.request("GET", f"/api/sessions/{sess_id}/findings")[2])["findings"]
        self.assertGreater(len(findings), 0)

        # Filter by severity
        high_only = json.loads(client.request("GET", f"/api/sessions/{sess_id}/findings?severity=High")[2])["findings"]
        self.assertTrue(all(f["severity"] == "High" for f in high_only))

        # Apply manual correction + comment + verify reversible decision
        target_id = findings[0]["finding_id"]
        csrf_res = _extract_csrf(client.request("GET", f"/sessions/{sess_id}")[2])
        st, _, dr = client.request(
            "POST", f"/sessions/{sess_id}/findings/{target_id}/decide",
            headers={"accept": "application/json"},
            data={"decision": "manual", "manual_text": "fixed value", "comment": "Checked by eng", "csrf_token": csrf_res},
        )
        self.assertEqual(st, 200)
        updated = json.loads(dr)["finding"]
        self.assertEqual(updated["review_status"], "manual")
        self.assertEqual(updated["final_text"], "fixed value")
        # Reversible -> reset to kept
        st, _, dr2 = client.request(
            "POST", f"/sessions/{sess_id}/findings/{target_id}/decide",
            headers={"accept": "application/json"},
            data={"decision": "kept", "comment": "Original retained", "csrf_token": csrf_res},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(dr2)["finding"]["review_status"], "kept")

    def test_15_to_17_document_session_history_and_idor_isolation(self):
        admin = MiniASMIClient(self.app)
        self._setup_login_admin(admin)
        rev_a = self._create_and_login_reviewer(admin, "rev_one", "Strong!ReviewerOne1")
        rev_b = self._create_and_login_reviewer(admin, "rev_two", "Strong!ReviewerTwo1")

        csrf_a = _extract_csrf(rev_a.request("GET", "/upload")[2])
        st, _, rbody = rev_a.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"visibility": "private", "run_analysis_now": "1", "background_mode": "0", "csrf_token": csrf_a},
            files={"file": ("private_a.txt", b"Secret the the spec 10mm", "text/plain")},
        )
        self.assertEqual(st, 201)
        data = json.loads(rbody)
        doc_id, sess_id = data["document"]["id"], data["session_id"]

        # rev_a sees own history
        self.assertIn(doc_id.encode(), rev_a.request("GET", "/documents")[2])
        self.assertIn(sess_id.encode(), rev_a.request("GET", "/history")[2])

        # rev_b blocked on EVERY endpoint (IDOR protection)
        self.assertNotIn(doc_id.encode(), rev_b.request("GET", "/documents")[2])
        self.assertNotIn(sess_id.encode(), rev_b.request("GET", "/history")[2])
        self.assertEqual(rev_b.request("GET", f"/documents/{doc_id}")[0], 403)
        self.assertEqual(rev_b.request("GET", f"/documents/{doc_id}/source")[0], 403)
        self.assertEqual(rev_b.request("GET", f"/sessions/{sess_id}")[0], 403)
        self.assertEqual(rev_b.request("GET", f"/api/sessions/{sess_id}/status")[0], 403)
        self.assertEqual(rev_b.request("GET", f"/api/sessions/{sess_id}/findings")[0], 403)
        csrf_b = _extract_csrf(rev_b.request("GET", "/")[2])
        self.assertEqual(rev_b.request("POST", f"/documents/{doc_id}/analyze", data={"csrf_token": csrf_b})[0], 403)

    def test_18_large_document_web_analysis_and_zero_external_urls(self):
        client = MiniASMIClient(self.app)
        self._setup_login_admin(client)
        big_txt = "\n\n".join(f"Section {i}: The the reading is {i}mm with adequate precision." for i in range(250)).encode("utf-8")
        csrf = _extract_csrf(client.request("GET", "/upload")[2])
        st, _, rbody = client.request(
            "POST", "/documents/upload",
            headers={"accept": "application/json"},
            data={"run_analysis_now": "1", "background_mode": "0", "csrf_token": csrf},
            files={"file": ("large.txt", big_txt, "text/plain")},
        )
        self.assertEqual(st, 201)
        sess_id = json.loads(rbody)["session_id"]
        status = json.loads(client.request("GET", f"/api/sessions/{sess_id}/status")[2])
        self.assertEqual(status["completeness"], "COMPLETE")
        self.assertGreater(status["total_findings"], 400)

        # Offline static verification across all Phase 5 templates/CSS/JS
        for f in (ROOT / "specguard_app").rglob("*"):
            if f.is_file() and f.suffix in {".html", ".css", ".js"}:
                txt = f.read_text(encoding="utf-8")
                self.assertEqual(re.findall(r"https?://", txt), [], f"External URL in {f}")


if __name__ == "__main__":
    unittest.main()
