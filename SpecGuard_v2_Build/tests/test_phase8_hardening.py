"""Phase 8 tests: Security Hardening, DB Safety & Concurrency, Performance, Offline Audit, Model Integrity, Rule Safety."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import tempfile
import time
import unittest
from pathlib import Path

from engines.rule_registry import build_default_registry
from intelligence.ml_intelligence import run_onnx_domain_classification, verify_model_artifact
from specguard_app.app import create_app
from specguard_app.config import AppSettings
from specguard_app.database import utc_now_iso
from specguard_app.services.report_service import export_report_csv, export_report_html, export_report_pdf
from tests.test_phase2_foundation import MiniASMIClient, _extract_csrf

ROOT = Path(__file__).resolve().parent.parent


class Phase8HardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_p8_"))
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

    def _setup_admin(self) -> MiniASMIClient:
        c = MiniASMIClient(self.app)
        csrf = _extract_csrf(c.request("GET", "/setup")[2])
        c.request("POST", "/setup", data={"username": "sec_admin", "password": "Strong!AdminPassword1", "confirm_password": "Strong!AdminPassword1", "csrf_token": csrf})
        csrf = _extract_csrf(c.request("GET", "/login")[2])
        c.request("POST", "/login", data={"username": "sec_admin", "password": "Strong!AdminPassword1", "csrf_token": csrf})
        return c

    def test_01_sqli_xss_path_traversal_and_headers(self):
        admin = self._setup_admin()
        # Security headers on health & pages
        st, hdrs, _ = admin.request("GET", "/health")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
        self.assertIn("script-src 'self'", hdrs.get("content-security-policy", ""))

        # SQL injection probe on search endpoint does not error or leak rows
        st_sql, _, body_sql = admin.request("GET", "/api/documents?q=' OR '1'='1' --")
        self.assertEqual(st_sql, 200)
        self.assertEqual(json.loads(body_sql)["count"], 0)

        # Path traversal probes rejected
        for bad in ("..%2F..%2Fetc%2Fpasswd", "../../etc/passwd"):
            st_t, _, _ = admin.request("GET", f"/documents/{bad}/source")
            self.assertIn(st_t, (400, 404))

        # CSRF enforced on POST /compare
        self.assertEqual(admin.request("POST", "/compare", data={"doc_a_id": "A", "doc_b_id": "B"})[0], 403)

        # XSS payload escaped inside HTML report export
        evil_rep = {
            "report_schema_version": "1.0",
            "generated_at": utc_now_iso(),
            "document": {"id": "DOC-XSS", "filename": "<script>alert(1)</script>.txt", "format": "txt", "size_bytes": 10, "sha256": "0" * 64},
            "session": {"session_id": "SES-XSS", "profile_name": "<b>bad</b>", "profile_version": "v1", "completeness": "COMPLETE", "ocr_summary_status": "NOT_NEEDED"},
            "summary": {"total_findings": 1, "severity_counts": {"Critical": 0, "High": 1, "Medium": 0, "Low": 0, "Informational": 0}, "not_evaluated_count": 0, "unverified_rule_count": 0},
            "tolerance_index": {"acceptance_status": "OK", "tolerance_index": 1.0, "maximum_acceptable_tolerance": 10.0, "tolerance_utilization_pct": 10.0, "raw_tolerance": 1.0, "normalization_factor": 1.0, "formula_documentation": "", "human_disclaimer": ""},
            "limitations": ["<img src=x onerror=alert(1)>"],
            "findings": [{"finding_id": "F1", "rule_id": "R1", "engine_id": "e", "severity": "High", "verification_classification": "RECOMMENDATION", "location": "L1", "title": "<script>x</script>", "description": "d", "evidence": "<svg onload=alert(1)>", "suggested_correction": "fix"}],
        }
        html_bytes, _, _ = export_report_html(evil_rep)
        html_text = html_bytes.decode("utf-8")
        self.assertNotIn("<script>alert(1)</script>", html_text)
        self.assertNotIn("<img src=x onerror=alert(1)>", html_text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_text)

    def test_02_database_concurrency_backup_restore_and_legacy_untouched(self):
        # Legacy specguard.db exact baseline hash check
        legacy = ROOT / "data" / "specguard.db"
        h = hashlib.sha256(legacy.read_bytes()).hexdigest()
        self.assertEqual(h, "d511acb5bac035f3e5f2a6af87d5227a565a9aa558829626328d77612855de4e")

        # Concurrent writes to audit log remain hash-chain valid
        def write_entry(i: int):
            return self.app.state.audit.log("concurrent_test", username="worker", detail=f"entry-{i}")

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(write_entry, range(12)))
        self.assertTrue(self.app.state.audit.verify_chain()["valid"])

        # Online backup & restore integrity
        binfo = self.app.state.db.backup_to(self.settings.backups_dir, label="p8_test")
        bpath = Path(binfo["backup_path"])
        self.assertTrue(bpath.is_file())
        self.assertGreater(binfo["size_bytes"], 0)
        self.assertEqual(len(binfo["sha256"]), 64)
        restore_target = self.tmp / "restored_app_data.db"
        rinfo = self.app.state.db.restore_from(bpath, restore_target, expected_sha256=binfo["sha256"])
        self.assertEqual(rinfo["integrity"], "ok")

    def test_03_offline_dependency_audit(self):
        bad_patterns = [
            re.compile(r"https?://(?!127\.0\.0\.1|localhost|0\.0\.0\.0|www\.w3\.org|schemas\.openxmlformats\.org)", re.I),
            re.compile(r"\bpip\s+install\b", re.I),
            re.compile(r"fonts\.googleapis\.com|cdn\.jsdelivr|cdnjs\.cloudflare|unpkg\.com", re.I),
        ]
        offenders = []
        for folder in ("specguard_app", "engines", "intelligence"):
            for p in (ROOT / folder).rglob("*"):
                if p.suffix not in {".py", ".html", ".css", ".js"}:
                    continue
                if "reference_core" in p.parts:
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
                for line_no, line in enumerate(text.splitlines(), 1):
                    if "bad_patterns" in line or "re.compile" in line:
                        continue
                    for pat in bad_patterns:
                        if pat.search(line):
                            # Allow harmless comment/docstring mentioning absence of URLs
                            if "http" in line and ("test" in line.lower() or "no external" in line.lower() or "disallow" in line.lower() or "reject" in line.lower()):
                                continue
                            offenders.append(f"{p.relative_to(ROOT)}:{line_no}: {line.strip()[:90]}")
        self.assertEqual(offenders, [], f"Offline violations found: {offenders}")

    def test_04_model_path_containment_and_sha256_integrity(self):
        # Path traversal blocked
        bad = verify_model_artifact("../app.py")
        self.assertFalse(bad["safe"])
        self.assertEqual(bad["reason"], "path_traversal_blocked")

        # Existing ONNX file contained and SHA-256 computed
        ok = verify_model_artifact("onnx/domain_classifier.onnx")
        self.assertTrue(ok["safe"])
        self.assertTrue(ok["exists"])
        self.assertEqual(len(ok["actual_sha256"]), 64)

        # Inference stays honest UNAVAILABLE on macOS without onnxruntime
        pred = run_onnx_domain_classification("Hydraulic pump 15 bar")
        self.assertIn(pred.status, ("UNAVAILABLE", "EXECUTED"))
        self.assertTrue(pred.is_advisory)

    def test_05_standards_and_rule_safety(self):
        reg = build_default_registry()
        s = reg.summary()
        self.assertEqual(s["authoritative_rules"], 0)
        for r in reg.all_rules(include_demo=True):
            if r.is_demo or r.rule_id.startswith("LEGACY-UNVERIFIED-"):
                self.assertFalse(r.enabled)
                self.assertFalse(r.authoritative)

    def test_06_large_export_performance_500_findings(self):
        rep = {
            "generated_at": utc_now_iso(),
            "document": {"id": "DOC-500", "filename": "stress_500.pdf", "format": "pdf", "size_bytes": 102400, "sha256": "e" * 64},
            "session": {"session_id": "SES-500", "profile_name": "Mechanical", "profile_version": "v1", "completeness": "COMPLETE", "ocr_summary_status": "NATIVE_TEXT"},
            "summary": {"total_findings": 500, "severity_counts": {"Critical": 5, "High": 95, "Medium": 200, "Low": 150, "Informational": 50}, "not_evaluated_count": 5, "unverified_rule_count": 0},
            "tolerance_index": {"acceptance_status": "NOT ELIGIBLE", "tolerance_index": 99.0, "maximum_acceptable_tolerance": 10.0, "tolerance_utilization_pct": 990.0, "raw_tolerance": 99.0, "normalization_factor": 1.0, "formula_documentation": "", "human_disclaimer": "Human review required."},
            "limitations": ["Stress benchmark."],
            "findings": [
                {"finding_id": f"F-{i:04d}", "rule_id": "ENG-NUM-001", "engine_id": "sg.engineering_intelligence", "severity": "Medium", "verification_classification": "RECOMMENDATION", "location": f"P{(i % 100) + 1}", "title": f"Issue {i}", "description": "Desc", "evidence": f"val {i}", "suggested_correction": "Review"}
                for i in range(500)
            ],
        }
        t0 = time.perf_counter()
        pdf_b, _, _ = export_report_pdf(rep)
        csv_b, _, _ = export_report_csv(rep)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        self.assertTrue(pdf_b.startswith(b"%PDF-1.4"))
        self.assertEqual(len(csv_b.decode("utf-8-sig").splitlines()), 501)
        self.assertLess(elapsed_ms, 5000.0)


if __name__ == "__main__":
    unittest.main()
