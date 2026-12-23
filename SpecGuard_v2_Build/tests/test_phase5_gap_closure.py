"""Phase 5 Final Gap Closure tests: PDF SVG overlays, PDF raster path, XLSX cell grid, security."""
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
from tests.test_phase2_foundation import MiniASMIClient, _extract_csrf

ROOT = Path(__file__).resolve().parent.parent


class Phase5GapClosureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_p5gap_"))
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

    def _setup_admin(self, client: MiniASMIClient):
        csrf = _extract_csrf(client.request("GET", "/setup")[2])
        client.request("POST", "/setup", data={"username": "gap_admin", "password": "Strong!AdminPassword1", "confirm_password": "Strong!AdminPassword1", "csrf_token": csrf})
        csrf = _extract_csrf(client.request("GET", "/login")[2])
        st, _, _ = client.request("POST", "/login", data={"username": "gap_admin", "password": "Strong!AdminPassword1", "csrf_token": csrf})
        self.assertEqual(st, 303)

    def _create_reviewer(self, admin: MiniASMIClient, username: str, password: str) -> MiniASMIClient:
        csrf = _extract_csrf(admin.request("GET", "/admin/users")[2])
        admin.request("POST", "/admin/users/create", data={"username": username, "password": password, "role": "reviewer", "csrf_token": csrf})
        c = MiniASMIClient(self.app)
        csrf_r = _extract_csrf(c.request("GET", "/login")[2])
        c.request("POST", "/login", data={"username": username, "password": password, "csrf_token": csrf_r})
        return c

    def _seed_pdf_session(self, admin_id: int, pdf_bytes: bytes = b"%PDF-1.4\n%%EOF\n"):
        doc = self.app.state.doc_service.store_bytes(admin_id, "multi_col.pdf", pdf_bytes, "application/pdf", visibility="private")
        sid = "SES-PDFTEST001"
        now = utc_now_iso()
        pages = [
            {"page_number": 1, "width_pt": 595.0, "height_pt": 842.0, "ocr_status": "NATIVE_TEXT", "ocr_confidence": None, "column_count": 2},
            {"page_number": 2, "width_pt": 595.0, "height_pt": 842.0, "ocr_status": "OCR_LOW_CONFIDENCE", "ocr_confidence": 51.2, "column_count": 1},
        ]
        blocks = [
            {"block_id": "B1", "kind": "paragraph", "text": "Left col 12mm sensor reading", "location": "P1 Col-L", "page_number": 1, "bbox": {"x0": 40, "y0": 100, "x1": 260, "y1": 130}, "text_source": "native"},
            {"block_id": "B2", "kind": "paragraph", "text": "Right col adequate tolerance", "location": "P1 Col-R", "page_number": 1, "bbox": {"x0": 320, "y0": 100, "x1": 550, "y1": 130}, "text_source": "native"},
            {"block_id": "B3", "kind": "paragraph", "text": "Scanned low confidence line", "location": "P2 OCR", "page_number": 2, "bbox": None, "text_source": "ocr"},
        ]
        conn = self.app.state.db.connect()
        try:
            conn.execute(
                """
                INSERT INTO analysis_sessions(
                    session_id, document_id, owner_user_id, profile_id, profile_name, profile_version,
                    domain, completeness, fully_verified, parse_status, ocr_summary_status,
                    total_findings, high_count, medium_count, stages_json, diagnostics_json,
                    document_blocks_json, document_pages_json, document_sheets_json, created_at, completed_at
                ) VALUES (?, ?, ?, 'mechanical', 'Mechanical Spec', 'built-in', 'mechanical',
                          'PARTIAL', 0, 'PARTIAL', 'MIXED', 3, 1, 2, '[]', '[]', ?, ?, '[]', ?, ?)
                """,
                (sid, doc["id"], admin_id, json.dumps(blocks), json.dumps(pages), now, now),
            )
            for fid, pno, loc, sev, bb, ev, bid in [
                ("CF-0001", 1, "P1 Col-L", "High", {"x0": 40.0, "y0": 100.0, "x1": 260.0, "y1": 130.0}, "12mm", "B1"),
                ("CF-0002", 1, "P1 Col-R", "Medium", {"x0": 320.0, "y0": 100.0, "x1": 550.0, "y1": 130.0}, "adequate", "B2"),
                ("CF-0003", 1, "P1 Document", "Medium", None, "Missing fig", None),  # Unlocalized finding!
            ]:
                conn.execute(
                    """
                    INSERT INTO session_findings(
                        session_id, finding_id, rule_id, engine_id, title, description, severity, category,
                        finding_kind, page_number, location, bbox_json, bounding_boxes_json, source_span_json,
                        detected_value, evidence, provenance_source, provenance_status, updated_at
                    ) VALUES (?, ?, 'R1', 'ref.unit_param', 'Test finding', 'Desc', ?, 'Cat',
                              'violation', ?, ?, ?, '[]', ?, ?, ?, 'unit', 'DETERMINISTIC_RULE', ?)
                    """,
                    (
                        sid, fid, sev, pno, loc,
                        json.dumps(bb) if bb else None,
                        json.dumps({"block_id": bid} if bid else {}),
                        ev, ev, now,
                    ),
                )
        finally:
            conn.close()
        return doc["id"], sid

    def _seed_xlsx_session(self, admin_id: int):
        doc = self.app.state.doc_service.store_bytes(admin_id, "calc.xlsx", b"PK\x03\x04dummy", "application/octet-stream", visibility="private")
        # Wait: real OOXML signature guard requires xl/ entry; insert metadata directly for pure UI grid contract test
        return doc

    def test_01_pdf_overlay_scaling_multiple_findings_and_unlocalized(self):
        admin = MiniASMIClient(self.app)
        self._setup_admin(admin)
        admin_id = self.app.state.db.connect().execute("SELECT id FROM users WHERE username='gap_admin'").fetchone()[0]
        doc_id, sid = self._seed_pdf_session(admin_id)

        st, _, body = admin.request("GET", f"/api/sessions/{sid}/pages/1/overlays")
        self.assertEqual(st, 200)
        ov = json.loads(body)
        self.assertEqual(ov["width_pt"], 595.0)
        self.assertEqual(ov["height_pt"], 842.0)
        self.assertEqual(len(ov["overlays"]), 2)
        self.assertEqual(ov["unlocalized_findings"], ["CF-0003"])
        # Verify exact scaling math (40/595 * 100 = 6.723%, width 220/595 * 100 = 36.975%)
        r1 = next(x for x in ov["overlays"] if x["finding_id"] == "CF-0001")
        self.assertAlmostEqual(r1["pct"]["left"], round(100.0 * 40.0 / 595.0, 3), places=2)
        self.assertAlmostEqual(r1["pct"]["width"], round(100.0 * 220.0 / 595.0, 3), places=2)

        # Verify HTML renders SVG overlay layer + page switcher + unlocalized notice
        st, _, html = admin.request("GET", f"/sessions/{sid}")
        self.assertEqual(st, 200)
        self.assertIn(b'viewBox="0 0 595.0 842.0"', html)
        self.assertIn(b'data-overlay-finding="CF-0001"', html)
        self.assertIn(b'data-overlay-finding="CF-0002"', html)
        self.assertIn(b"Unlocalized findings on page 1", html)
        self.assertIn(b"CF-0003", html)
        self.assertIn(b"OCR_LOW_CONFIDENCE", html)

        # Security: reviewer CANNOT access private PDF overlays or images!
        rev = self._create_reviewer(admin, "rev_sec", "Strong!RevPass123")
        self.assertEqual(rev.request("GET", f"/api/sessions/{sid}/pages/1/overlays")[0], 403)
        self.assertEqual(rev.request("GET", f"/api/sessions/{sid}/pages/1/image")[0], 403)

    def test_02_pdf_page_image_graceful_503_and_mocked_pymupdf_png(self):
        admin = MiniASMIClient(self.app)
        self._setup_admin(admin)
        admin_id = self.app.state.db.connect().execute("SELECT id FROM users WHERE username='gap_admin'").fetchone()[0]
        _, sid = self._seed_pdf_session(admin_id)

        # Without pymupdf on dev Mac -> honest 503 JSON
        st, _, body = admin.request("GET", f"/api/sessions/{sid}/pages/1/image")
        if st == 503:
            self.assertEqual(json.loads(body)["status"], "renderer_unavailable")

        # Mocked pymupdf path -> returns PNG bytes with image/png header
        fake_png = b"\x89PNG\r\n\x1a\nFAKEPNG"
        class _FakePix:
            def tobytes(self, fmt): return fake_png
        class _FakePage:
            def get_pixmap(self, dpi=130): return _FakePix()
        class _FakePdf:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def __len__(self): return 2
            def __getitem__(self, idx): return _FakePage()
        fake_fitz = types.SimpleNamespace(open=lambda path: _FakePdf())
        with patch.dict(sys.modules, {"pymupdf": fake_fitz}):
            st, hdrs, png_out = admin.request("GET", f"/api/sessions/{sid}/pages/1/image?dpi=150")
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("content-type"), "image/png")
            self.assertEqual(png_out, fake_png)
            # Out-of-range page -> 404
            self.assertEqual(admin.request("GET", f"/api/sessions/{sid}/pages/9/image")[0], 404)

    def test_03_xlsx_multi_sheet_tabs_and_exact_cell_highlighting(self):
        admin = MiniASMIClient(self.app)
        self._setup_admin(admin)
        admin_id = self.app.state.db.connect().execute("SELECT id FROM users WHERE username='gap_admin'").fetchone()[0]
        now = utc_now_iso()
        # Insert XLSX doc metadata + session directly (bypasses missing openpyxl on dev Mac)
        conn = self.app.state.db.connect()
        try:
            conn.execute(
                """
                INSERT INTO documents(id, filename, stored_path, mime_type, size_bytes, sha256, owner_user_id, visibility, status, created_at, updated_at)
                VALUES ('DOC-XLSX01', 'engineering.xlsx', '/nonexistent', 'application/octet-stream', 100, 'abc', ?, 'private', 'awaiting_review', ?, ?)
                """,
                (admin_id, now, now),
            )
            sheets = [
                {
                    "name": "Specs",
                    "max_row": 3, "max_col": 2, "formula_count": 1, "merged_ranges": ["A1:B1"],
                    "cells": [
                        {"row": 1, "col": 1, "coordinate": "A1", "value": "Title", "formula": None, "number_format": "General", "is_merged": True},
                        {"row": 2, "col": 1, "coordinate": "A2", "value": "Pressure", "formula": None, "number_format": "General", "is_merged": False},
                        {"row": 2, "col": 2, "coordinate": "B2", "value": "12mm", "formula": None, "number_format": "0.00", "is_merged": False},
                        {"row": 3, "col": 1, "coordinate": "A3", "value": "Total", "formula": None, "number_format": "General", "is_merged": False},
                        {"row": 3, "col": 2, "coordinate": "B3", "value": "20", "formula": "=B2*2", "number_format": "0.00", "is_merged": False},
                    ],
                },
                {
                    "name": "Notes",
                    "max_row": 1, "max_col": 1, "formula_count": 0, "merged_ranges": [],
                    "cells": [{"row": 1, "col": 1, "coordinate": "A1", "value": "All OK", "formula": None, "number_format": "General", "is_merged": False}],
                },
            ]
            conn.execute(
                """
                INSERT INTO analysis_sessions(
                    session_id, document_id, owner_user_id, profile_id, profile_name, profile_version,
                    domain, completeness, fully_verified, parse_status, ocr_summary_status,
                    total_findings, high_count, stages_json, diagnostics_json,
                    document_blocks_json, document_pages_json, document_sheets_json, created_at, completed_at
                ) VALUES ('SES-XLSX01', 'DOC-XLSX01', ?, 'mechanical', 'Mechanical Spec', 'built-in', 'mechanical',
                          'COMPLETE', 1, 'OK', 'NOT_NEEDED', 1, 1, '[]', '[]', '[]', '[]', ?, ?, ?)
                """,
                (admin_id, json.dumps(sheets), now, now),
            )
            conn.execute(
                """
                INSERT INTO session_findings(
                    session_id, finding_id, rule_id, engine_id, title, description, severity, category,
                    finding_kind, location, source_span_json, detected_value, evidence,
                    provenance_source, provenance_status, updated_at
                ) VALUES ('SES-XLSX01', 'CF-X1', 'REF-UNIT-001', 'ref.unit_param', 'Unit spacing', 'Missing space',
                          'High', 'Engineering Parameter', 'violation', 'Specs!B2', ?, '12mm', '12mm',
                          'unit', 'DETERMINISTIC_RULE', ?)
                """,
                (json.dumps({"sheet": "Specs", "coordinate": "B2"}), now),
            )
        finally:
            conn.close()

        st, _, body = admin.request("GET", "/sessions/SES-XLSX01")
        self.assertEqual(st, 200)
        html = body.decode("utf-8")
        # Both worksheet tabs rendered
        self.assertIn('data-sheet-target="sheet-panel-1"', html)
        self.assertIn('data-sheet-target="sheet-panel-2"', html)
        # Merged range & formula vs cached value distinct
        self.assertIn("A1:B1", html)
        self.assertIn("=B2*2", html)
        self.assertIn("0.00", html)
        # Exact single cell highlighted (ONLY 1 cell-hit, NEVER the whole worksheet!)
        self.assertEqual(html.count("cell-hit"), 1)
        self.assertIn('id="cell-Specs-B2"', html)
        # No internal path leaked
        self.assertNotIn("/nonexistent", html)


if __name__ == "__main__":
    unittest.main()
