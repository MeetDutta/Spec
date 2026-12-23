"""Phase 7 tests: Formal Reporting, PDF/CSV/JSON/HTML/XLSX Exports, Revision Comparison, Tolerance Index, Audit & IDOR."""
from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from specguard_app.app import create_app
from specguard_app.config import AppSettings
from specguard_app.database import utc_now_iso
from specguard_app.services.report_service import export_report_csv, export_report_pdf, export_report_xlsx
from tests.test_phase2_foundation import MiniASMIClient, _extract_csrf

ROOT = Path(__file__).resolve().parent.parent


class Phase7ReportingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_p7_"))
        self.settings = AppSettings(host="127.0.0.1", port=8765, pbkdf2_iterations=100_000)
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

    def _admin(self) -> MiniASMIClient:
        c = MiniASMIClient(self.app)
        csrf = _extract_csrf(c.request("GET", "/setup")[2])
        c.request("POST", "/setup", data={"username": "rep_admin", "password": "Strong!AdminPassword1", "confirm_password": "Strong!AdminPassword1", "csrf_token": csrf})
        csrf = _extract_csrf(c.request("GET", "/login")[2])
        st, _, _ = c.request("POST", "/login", data={"username": "rep_admin", "password": "Strong!AdminPassword1", "csrf_token": csrf})
        self.assertEqual(st, 303)
        return c

    def _reviewer(self, admin: MiniASMIClient, name: str) -> MiniASMIClient:
        csrf = _extract_csrf(admin.request("GET", "/admin/users")[2])
        admin.request("POST", "/admin/users/create", data={"username": name, "password": "Strong!RevPassword1", "role": "reviewer", "csrf_token": csrf})
        c = MiniASMIClient(self.app)
        csrf_r = _extract_csrf(c.request("GET", "/login")[2])
        c.request("POST", "/login", data={"username": name, "password": "Strong!RevPassword1", "csrf_token": csrf_r})
        return c

    def _upload_and_analyze(self, client: MiniASMIClient, filename: str, content: bytes) -> tuple[str, str]:
        csrf = _extract_csrf(client.request("GET", "/upload")[2])
        st, hdrs, _ = client.request(
            "POST", "/documents/upload",
            data={"csrf_token": csrf, "profile_selection": "builtin:mechanical", "run_analysis_now": "1", "background_mode": "0"},
            files={"file": (filename, content, "text/plain")},
        )
        self.assertEqual(st, 303)
        sid = hdrs["location"].split("/")[-1]
        sess = self.app.state.analysis_service.get_session_raw(sid)
        return sess["document_id"], sid

    def test_01_zero_findings_report(self):
        admin = self._admin()
        _, sid = self._upload_and_analyze(admin, "clean.txt", b"All requirements are verified cleanly.\n")
        st, _, body = admin.request("GET", f"/api/sessions/{sid}/report")
        self.assertEqual(st, 200)
        rep = json.loads(body)
        self.assertIn("tolerance_index", rep)
        self.assertIn("document", rep)
        self.assertEqual(rep["document"]["sha256"].__len__(), 64)
        self.assertEqual(rep["session"]["session_id"], sid)

    def test_02_multi_severity_not_evaluated_unverified_and_exports(self):
        admin = self._admin()
        admin_id = self.app.state.db.connect().execute("SELECT id FROM users WHERE username='rep_admin'").fetchone()[0]
        doc = self.app.state.doc_service.store_bytes(admin_id, "rich_findings.txt", b"Design Pressure: 12 bar\n", "text/plain", visibility="private")
        sid = "SES-P7RICH"
        now = utc_now_iso()
        conn = self.app.state.db.connect()
        try:
            conn.execute(
                """INSERT INTO analysis_sessions(
                    session_id, document_id, owner_user_id, profile_id, profile_name, profile_version,
                    domain, completeness, fully_verified, parse_status, ocr_summary_status,
                    total_findings, critical_count, high_count, medium_count, low_count, info_count,
                    stages_json, diagnostics_json, document_blocks_json, document_pages_json, document_sheets_json, created_at, completed_at
                ) VALUES (?, ?, ?, 'mechanical', 'Mechanical Spec', 'built-in', 'mechanical',
                          'COMPLETE', 1, 'OK', 'OCR_LOW_CONFIDENCE', 5, 1, 1, 1, 1, 1, '[]', '[]', '[]', '[]', '[]', ?, ?)""",
                (sid, doc["id"], admin_id, now, now),
            )
            rows = [
                ("F1", "R-CRIT", "sg.standards", "Critical", "Standards Deviation", "violation", "DEMO rule hit", "=EVIL()", "DEMO_UNVERIFIED", 1),
                ("F2", "ENG-NUM-003", "sg.engineering_intelligence", "High", "Engineering Parameter", "violation", "Bad conversion", "10 bar (100 psi)", "INTERNAL_TEMPLATE_REQUIREMENT", 0),
                ("F3", "ENG-TOL-004", "sg.engineering_intelligence", "Medium", "Tolerance Verification", "warning", "Missing unit", "", "RECOMMENDATION", 0),
                ("F4", "ENG-TERM-001", "sg.engineering_intelligence", "Low", "Consistency", "recommendation", "Undefined acronym", "NPSH", "RECOMMENDATION", 0),
                ("F5", "ENG-TOL-005", "sg.engineering_intelligence", "Informational", "Tolerance Verification", "not_evaluated", "Limit not evaluated", "", "NOT_EVALUATED", 0),
            ]
            for fid, rid, eng, sev, cat, fkind, title, ev, pstat, is_demo in rows:
                conn.execute(
                    """INSERT INTO session_findings(
                        session_id, finding_id, rule_id, engine_id, title, description, severity, category,
                        finding_kind, location, evidence, provenance_source, provenance_status, is_demo, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'Detail', ?, ?, ?, 'Sec 1', ?, 'test_src', ?, ?, ?)""",
                    (sid, fid, rid, eng, title, sev, cat, fkind, ev, pstat, is_demo, now),
                )
        finally:
            conn.close()

        # HTML report view
        st_h, _, html_body = admin.request("GET", f"/sessions/{sid}/report")
        self.assertEqual(st_h, 200)
        self.assertIn(b"NOT_EVALUATED", html_body)
        self.assertIn(b"UNVERIFIED", html_body)

        # JSON export
        st_j, hj, jbytes = admin.request("GET", f"/sessions/{sid}/export/json")
        self.assertEqual(st_j, 200)
        self.assertIn("attachment;", hj.get("content-disposition", ""))
        rep = json.loads(jbytes)
        self.assertEqual(rep["summary"]["total_findings"], 5)
        self.assertEqual(rep["summary"]["not_evaluated_count"], 1)
        self.assertEqual(rep["summary"]["unverified_rule_count"], 1)
        # Never unconditional PASS when NOT_EVALUATED present!
        self.assertIn("NOT_EVALUATED", rep["tolerance_index"]["acceptance_status"])
        # No secret / internal stored_path leaks
        self.assertNotIn("uploads_v2", jbytes.decode("utf-8"))

        # CSV export + formula injection neutralization
        st_c, _, cbytes = admin.request("GET", f"/sessions/{sid}/export/csv")
        self.assertEqual(st_c, 200)
        csv_text = cbytes.decode("utf-8-sig")
        self.assertIn("'=EVIL()", csv_text)

        # HTML export
        st_he, _, hebytes = admin.request("GET", f"/sessions/{sid}/export/html")
        self.assertEqual(st_he, 200)
        self.assertIn(b"SpecGuard", hebytes)

        # PDF export (stdlib PDF 1.4 works 100% offline even without ReportLab!)
        st_p, hp, pbytes = admin.request("GET", f"/sessions/{sid}/export/pdf")
        self.assertEqual(st_p, 200)
        self.assertEqual(hp.get("content-type"), "application/pdf")
        self.assertTrue(pbytes.startswith(b"%PDF-1.4"))
        self.assertIn(b"%%EOF", pbytes)

        # XLSX export graceful 503 when openpyxl missing
        st_x, _, xbody = admin.request("GET", f"/sessions/{sid}/export/xlsx")
        self.assertIn(st_x, (200, 503))
        if st_x == 503:
            self.assertEqual(json.loads(xbody)["status"], "exporter_unavailable")

        # Audit records & hash-chain intact
        verify = self.app.state.audit.verify_chain()
        self.assertTrue(verify["valid"])
        actions = {e["action"] for e in self.app.state.audit.list_recent(100)}
        self.assertIn("report_exported", actions)
        self.assertIn("report_viewed", actions)

        # Security: reviewer CANNOT access private report or exports (403 IDOR!)
        rev = self._reviewer(admin, "rep_rev")
        self.assertEqual(rev.request("GET", f"/sessions/{sid}/report")[0], 403)
        self.assertEqual(rev.request("GET", f"/api/sessions/{sid}/report")[0], 403)
        self.assertEqual(rev.request("GET", f"/sessions/{sid}/export/pdf")[0], 403)
        self.assertEqual(rev.request("GET", f"/sessions/{sid}/export/csv")[0], 403)
        self.assertEqual(rev.request("GET", f"/sessions/{sid}/export/json")[0], 403)

    def test_03_large_findings_collection_and_pdf_multipage(self):
        rep = {
            "generated_at": utc_now_iso(),
            "document": {"id": "DOC-BIG", "filename": "big.pdf", "format": "pdf", "size_bytes": 50000, "sha256": "f" * 64},
            "session": {"session_id": "SES-BIG", "profile_name": "Mechanical", "profile_version": "v1", "completeness": "COMPLETE", "ocr_summary_status": "NATIVE_TEXT"},
            "summary": {"total_findings": 120, "severity_counts": {"Critical": 0, "High": 60, "Medium": 60, "Low": 0, "Informational": 0}, "not_evaluated_count": 0, "unverified_rule_count": 0},
            "tolerance_index": {"acceptance_status": "ABOVE ACCEPTABLE TOLERANCE", "tolerance_index": 42.0, "maximum_acceptable_tolerance": 10.0, "tolerance_utilization_pct": 420.0, "raw_tolerance": 42.0, "human_disclaimer": "Disclaimer."},
            "limitations": [],
            "findings": [
                {"finding_id": f"F-{i:04d}", "rule_id": "ENG-NUM-001", "engine_id": "sg.engineering_intelligence", "severity": "High" if i % 2 == 0 else "Medium", "verification_classification": "INTERNAL_TEMPLATE_REQUIREMENT", "location": f"P{i+1}", "title": f"Finding {i}", "evidence": f"val {i}", "suggested_correction": "Fix"}
                for i in range(120)
            ],
        }
        pdf_bytes, _, backend = export_report_pdf(rep)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertGreater(len(pdf_bytes), 2000)
        self.assertIn(backend, ("pdf_stdlib", "pdf_reportlab"))
        csv_bytes, _, _ = export_report_csv(rep)
        self.assertEqual(len(csv_bytes.decode("utf-8-sig").splitlines()), 121)

    def test_04_revision_comparison_workflow_and_idor(self):
        admin = self._admin()
        doc_a_id, _ = self._upload_and_analyze(admin, "rev_a.txt", b"1. Scope\nDesign Pressure: 12 bar\nTest Pressure: 10 bar\n")
        doc_b_id, _ = self._upload_and_analyze(admin, "rev_b.txt", b"1. Scope\nDesign Pressure: 15 bar\nTest Pressure: 1000 kPa\n")

        csrf = _extract_csrf(admin.request("GET", "/compare")[2])
        st, hdrs, _ = admin.request("POST", "/compare", data={"doc_a_id": doc_a_id, "doc_b_id": doc_b_id, "csrf_token": csrf})
        self.assertEqual(st, 303)
        cmp_url = hdrs["location"]
        cid = cmp_url.split("/")[-1]

        st_v, _, html = admin.request("GET", cmp_url)
        self.assertEqual(st_v, 200)
        self.assertIn(b"numeric_value", html)
        self.assertIn(b"unit_change", html)

        st_a, _, api_body = admin.request("GET", f"/api/comparisons/{cid}")
        self.assertEqual(st_a, 200)
        payload = json.loads(api_body)
        self.assertEqual(len(payload["doc_a_sha256"]), 64)
        self.assertEqual(len(payload["doc_b_sha256"]), 64)

        # Reviewer cannot access private comparison (403 IDOR!)
        rev = self._reviewer(admin, "cmp_rev")
        self.assertEqual(rev.request("GET", cmp_url)[0], 403)
        self.assertEqual(rev.request("GET", f"/api/comparisons/{cid}")[0], 403)

        # Audit log recorded comparison + hash chain valid
        self.assertTrue(self.app.state.audit.verify_chain()["valid"])
        actions = {e["action"] for e in self.app.state.audit.list_recent(100)}
        self.assertIn("document_compared", actions)


if __name__ == "__main__":
    unittest.main()
