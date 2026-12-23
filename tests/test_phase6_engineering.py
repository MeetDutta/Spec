"""Phase 6 deterministic test suite covering Engineering Intelligence, Rule Traceability,
Revision Comparison, Template Outlier/Promotion Guards, Tolerance Verification,
Optional Offline ML/ONNX Advisory, and Phase 5 Integration.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engines.adapters.engineering_intelligence_adapter import EngineeringIntelligenceAdapter
from engines.orchestrator import UnifiedVerificationOrchestrator
from engines.rule_registry import build_default_registry
from engines.schemas import DocBlockView, EngineInput, EngineStatus, ProvenanceStatus
from intelligence.document_model import UnifiedBlock, UnifiedDocument, UnifiedFigure, UnifiedTable
from intelligence.ml_intelligence import (
    LOW_CONFIDENCE_THRESHOLD,
    MLAdvisoryAdapter,
    compute_similarity_revision_signal,
    detect_profile_anomaly_sklearn,
    probe_ml_capabilities,
    run_onnx_domain_classification,
)
from intelligence.profile_store import EditableProfilePreview, VersionedProfileStore
from intelligence.revision_comparator import compare_unified_documents
from intelligence.template_profiler import ApprovedSample, detect_sample_outliers, learn_profile_from_samples
from specguard_app.app import create_app
from specguard_app.config import AppSettings
from tests.test_phase2_foundation import MiniASMIClient, _extract_csrf

ROOT = Path(__file__).resolve().parent.parent


def _eng_run(lines: list[tuple[str, str, dict | None]], template_profile=None):
    blocks = [
        DocBlockView(block_id=f"B{i+1}", location=loc, text=txt, meta=meta or {})
        for i, (loc, txt, meta) in enumerate(lines)
    ]
    ei = EngineInput(document_id="DOC-P6", doc_type="txt", blocks=blocks, template_profile=template_profile)
    return EngineeringIntelligenceAdapter().run(ei)


def _udoc(doc_id: str, filename: str, blocks: list[UnifiedBlock], tables=None, figures=None, headers=None, footers=None) -> UnifiedDocument:
    return UnifiedDocument(
        document_id=doc_id,
        filename=filename,
        file_path=f"/synthetic/{filename}",
        format="txt",
        size_bytes=sum(len(b.text.encode("utf-8")) for b in blocks),
        extraction_method="synthetic",
        sha256="a" * 64,
        blocks=blocks,
        tables=tables or [],
        figures=figures or [],
        headers=headers or [],
        footers=footers or [],
        headings=[b.text for b in blocks if b.kind == "heading"],
    )


class Phase6EngineeringTests(unittest.TestCase):
    # 1. Engineering terminology
    def test_01_engineering_terminology(self):
        res = _eng_run([
            ("Line 1", "The NPSH margin must be reviewed. Check NPSH before startup.", {}),
            ("Line 2", "Normal operating temp is 40 °C and shutdown temp is 80 deg C.", {}),
            ("Line 3", "Install a non-return valve and inspect the nonreturn assembly.", {}),
        ])
        rids = {f.rule_id for f in res.findings}
        self.assertIn("ENG-TERM-001", rids)  # undefined NPSH
        self.assertIn("ENG-TERM-002", rids)  # °C vs deg C
        self.assertIn("ENG-TERM-003", rids)  # non-return vs nonreturn

    # 2 & 3. Unit consistency, cross-unit numerical conflict & suspicious conversion
    def test_02_and_03_unit_and_numerical_consistency(self):
        res = _eng_run([
            ("Sec 1", "Design Pressure: 12 bar", {}),
            ("Sec 2", "Design Pressure: 1500 kPa", {}),  # 15 bar != 12 bar -> conflict + mixed units
            ("Sec 3", "Proof level is 10 bar (100 psi).", {}),  # real is ~145.04 psi -> suspicious conversion
        ])
        rids = {f.rule_id for f in res.findings}
        self.assertIn("ENG-NUM-001", rids)
        self.assertIn("ENG-NUM-002", rids)
        self.assertIn("ENG-NUM-003", rids)

        # Physically equivalent conversion should NOT trigger ENG-NUM-001 or ENG-NUM-003
        res_ok = _eng_run([
            ("Sec 1", "Test Pressure: 10 bar", {}),
            ("Sec 2", "Test Pressure: 1000 kPa", {}),
            ("Sec 3", "Reference is 10 bar (145.0 psi).", {}),
        ])
        rids_ok = {f.rule_id for f in res_ok.findings}
        self.assertNotIn("ENG-NUM-001", rids_ok)
        self.assertNotIn("ENG-NUM-003", rids_ok)

    # 4, 5, 6, 7. Cross-references: Figure, Table, Equation, Section, Appendix
    def test_04_to_07_cross_references_all_five_types(self):
        res = _eng_run([
            ("H1", "1.1 Scope", {"kind": "heading", "heading_level": 1}),
            ("C1", "Figure 1: Valve cutaway", {}),
            ("C2", "Figure 1: Duplicate caption", {}),
            ("C3", "Figure 3: Skipped Fig 2", {}),
            ("C4", "Table 1: Material list", {}),
            ("C5", "Equation 1: P = F/A", {}),
            ("C6", "Appendix A: Symbols", {}),
            ("C7", "Appendix C: Skipped B", {}),
            ("P1", "See Figure 9, refer to Table 4, using Equation 5, in Section 9.9, and per Appendix D.", {}),
            ("P2", "Refer to Figure 1 and Table 1.", {}),
        ])
        broken = [f.detected_value for f in res.findings if f.rule_id == "ENG-XREF-001"]
        self.assertIn("Figure 9", broken)
        self.assertIn("Table 4", broken)
        self.assertIn("Equation 5", broken)
        self.assertIn("Section 9.9", broken)
        self.assertIn("Appendix D", broken)
        # Duplicate & unreferenced & sequence gaps
        rids = {f.rule_id for f in res.findings}
        self.assertIn("ENG-XREF-003", rids)  # Duplicate Figure 1
        self.assertIn("ENG-XREF-002", rids)  # Unreferenced Eq 1 / App A / Fig 3
        self.assertIn("ENG-STR-002", rids)   # Fig 1->3 and App A->C gaps

    # 8, 9, 10. Revision comparison: added/removed sections, changed values/units, tables, whitespace suppression
    def test_08_to_10_revision_comparison(self):
        doc_a = _udoc(
            "D1", "spec_revA.txt",
            blocks=[
                UnifiedBlock("B1", "heading", "1. Scope", location="Sec 1", heading_level=1, font_name="Arial", font_size_pt=12.0),
                UnifiedBlock("B2", "heading", "2. Removed Safety Section", location="Sec 2", heading_level=2, font_name="Arial", font_size_pt=12.0),
                UnifiedBlock("B3", "paragraph", "Design Pressure: 12 bar.  Extra   space.", location="P1", font_name="Arial", font_size_pt=11.0),
                UnifiedBlock("B4", "paragraph", "Test Pressure: 10 bar", location="P2", font_name="Arial", font_size_pt=11.0),
            ],
            tables=[UnifiedTable("T1", caption="Table 1", rows=[["Item", "Val"], ["Bolt", "10 mm"]], row_count=2, col_count=2)],
            figures=[UnifiedFigure("FIG-1", caption="Figure 1: Layout")],
            headers=["SpecGuard Header"],
        )
        doc_b = _udoc(
            "D2", "spec_revB.txt",
            blocks=[
                UnifiedBlock("B1", "heading", "1. Scope", location="Sec 1", heading_level=2, font_name="Calibri", font_size_pt=10.0),
                UnifiedBlock("B2", "heading", "3. Added Testing Section", location="Sec 3", heading_level=2, font_name="Calibri", font_size_pt=10.0),
                UnifiedBlock("B3", "paragraph", "Design Pressure: 15 bar. Extra space.", location="P1", font_name="Calibri", font_size_pt=10.0),
                UnifiedBlock("B4", "paragraph", "Test Pressure: 1000 kPa", location="P2", font_name="Calibri", font_size_pt=10.0),
            ],
            tables=[UnifiedTable("T1", caption="Table 1", rows=[["Item", "Val"], ["Bolt", "12 mm"]], row_count=2, col_count=2)],
            figures=[UnifiedFigure("FIG-1", caption="Figure 1: Updated Layout")],
            headers=[],
        )
        rep = compare_unified_documents(doc_a, doc_b)
        cats = {c.change_category for c in rep.changes}
        self.assertIn("section", cats)
        self.assertIn("heading", cats)
        self.assertIn("numeric_value", cats)
        self.assertIn("unit_change", cats)
        self.assertIn("table", cats)
        self.assertIn("caption", cats)
        self.assertIn("formatting", cats)
        # Verify equivalent unit conversion tagged info & physically_equivalent=True
        unit_chg = next(c for c in rep.changes if c.change_category == "unit_change")
        self.assertTrue(unit_chg.metadata.get("physically_equivalent"))
        self.assertEqual(unit_chg.severity, "info")

        # Pure whitespace-only doc diff creates ZERO major changes
        ws_a = _udoc("WA", "a.txt", [UnifiedBlock("B1", "paragraph", "Pump   pressure   is   10 bar.", location="P1")])
        ws_b = _udoc("WB", "b.txt", [UnifiedBlock("B1", "paragraph", "Pump pressure is 10 bar.", location="P1")])
        rep_ws = compare_unified_documents(ws_a, ws_b)
        self.assertEqual(len(rep_ws.changes), 0)
        self.assertEqual(rep_ws.whitespace_only_diffs_ignored, 1)

    # 11, 12, 13. Template profiling, outlier detection, false-mandatory prevention & admin promotion guard
    def test_11_to_13_template_outliers_and_promotion_guards(self):
        def mk(doc_id, words, headings):
            return ApprovedSample(
                document=_udoc(doc_id, f"{doc_id}.txt", [UnifiedBlock("B1", "paragraph", "word " * words, location="P1")] + [UnifiedBlock(f"H{i}", "heading", h, location=f"H{i}") for i, h in enumerate(headings)]),
                approved_by="admin",
                approved=True,
            )

        samples = [
            mk("s1", 100, ["Scope", "Requirements", "References"]),
            mk("s2", 105, ["Scope", "Requirements", "References"]),
            mk("s3", 102, ["Scope", "Requirements", "References"]),
            mk("s4_outlier", 1500, ["Appendix Only"]),
        ]
        prof = learn_profile_from_samples("mech_p6", "Mechanical P6", "mechanical", samples)
        outliers = detect_sample_outliers(samples)
        self.assertEqual(len(outliers), 1)
        self.assertEqual(outliers[0]["document_id"], "s4_outlier")
        self.assertEqual(prof["outliers"][0]["document_id"], "s4_outlier")

        # False mandatory check: single-sample "Appendix Only" must NOT be MANDATORY
        app_char = next(c for c in prof["characteristics"] if c["key"] == "section:Appendix Only")
        self.assertNotEqual(app_char["classification"], "MANDATORY")

        # Admin promotion guard + single-sample mandatory block
        with tempfile.TemporaryDirectory() as td:
            store = VersionedProfileStore(Path(td))
            saved = store.save_new_version(prof, author="admin")
            with self.assertRaises(PermissionError):
                store.promote_profile_version("mech_p6", saved["version"], "bob", approver_role="reviewer")
            # Force a single-sample rule to MANDATORY via preview and verify guard rejects promotion
            prev = EditableProfilePreview(saved)
            prev.set_classification("section:Appendix Only", "MANDATORY", "admin", "test")
            bad = store.save_new_version(prev.to_draft_dict(), author="admin")
            with self.assertRaises(ValueError):
                store.promote_profile_version("mech_p6", bad["version"], "admin", approver_role="admin")
            # Valid consensus draft promotes cleanly
            promoted = store.promote_profile_version("mech_p6", saved["version"], "admin", approver_role="admin")
            self.assertEqual(promoted["approval_status"], "APPROVED")

    # 14 & 15. Rule provenance & DEMO / legacy unverified restrictions
    def test_14_and_15_rule_provenance_and_demo_restrictions(self):
        reg = build_default_registry()
        summary = reg.summary()
        self.assertEqual(summary["authoritative_rules"], 0)
        self.assertGreater(summary["demo_unverified_rules"], 0)
        self.assertGreater(summary["unverified_rules"], 0)
        # All DEMO rules disabled and non-authoritative
        for r in reg.all_rules(include_demo=True):
            if r.is_demo:
                self.assertFalse(r.enabled)
                self.assertFalse(r.authoritative)
                self.assertEqual(r.provenance_status, ProvenanceStatus.DEMO_UNVERIFIED.value)
        # Legacy rules/{mech,elec,chem}/rules.json audited as UNVERIFIED_RULE & disabled
        legacy_unv = [r for r in reg.all_rules(include_demo=True) if r.rule_id.startswith("LEGACY-UNVERIFIED-")]
        self.assertGreaterEqual(len(legacy_unv), 10)
        for r in legacy_unv:
            self.assertFalse(r.enabled)
            self.assertFalse(r.authoritative)
            self.assertEqual(r.requirement_class, "UNVERIFIED_RULE")
            self.assertEqual(r.provenance_status, ProvenanceStatus.UNVERIFIED_RULE.value)

    # 16, 17, 18. ML unavailable fallback, ONNX path (mocked if missing), sklearn anomaly & confidence handling
    def test_16_to_18_ml_unavailable_onnx_and_confidence(self):
        caps = probe_ml_capabilities()
        self.assertTrue(caps["advisory_only"])
        self.assertTrue(caps["network_disabled"])
        self.assertGreaterEqual(caps["registry_model_count"], 60)

        # Disabled by default inside MLAdvisoryAdapter
        ei_off = EngineInput(document_id="M1", doc_type="txt", blocks=[DocBlockView("B1", "L1", "Pump pressure 10 bar")])
        self.assertEqual(MLAdvisoryAdapter().run(ei_off).diagnostic.status, EngineStatus.SKIPPED)

        # Graceful UNAVAILABLE when onnxruntime absent
        with patch.dict(sys.modules, {"onnxruntime": None}):
            pred = run_onnx_domain_classification("Centrifugal pump shaft torque 120 Nm")
            self.assertEqual(pred.status, "UNAVAILABLE")
            self.assertTrue(pred.is_advisory)

        # Optional sklearn IsolationForest actually executes when sklearn is present
        if caps["packages"]["sklearn"]:
            res = detect_profile_anomaly_sklearn(
                [[100, 10, 500], [105, 11, 520], [98, 9, 490], [102, 10, 510]],
                [5000, 400, 28000],
            )
            self.assertEqual(res.status, "EXECUTED")
            self.assertEqual(res.label, "ANOMALY")
            self.assertTrue(res.is_advisory)
            self.assertIsNotNone(res.confidence)
            self.assertEqual(res.low_confidence, res.confidence < LOW_CONFIDENCE_THRESHOLD)

        # Pure-Python similarity advisory always executes
        sim = compute_similarity_revision_signal("Pressure is 10 bar.", "Pressure is 10 bar.")
        self.assertEqual(sim.status, "EXECUTED")
        self.assertEqual(sim.confidence, 1.0)

    # 19. Tolerance analysis & NOT_EVALUATED when verified limits missing
    def test_19_tolerance_analysis_and_not_evaluated(self):
        res = _eng_run([
            ("P1", "Shaft tolerance is ±-0.5 mm and bore tolerance is ±0 mm.", {}),
            ("P2", "Journal Clearance: 2.00 ±0.05 mm", {}),
            ("P3", "Journal Clearance: 2.0 ±0.10 mm", {}),
            ("P4", "Operating Pressure: 15", {}),  # Missing unit
        ])
        rids = {f.rule_id for f in res.findings}
        self.assertIn("ENG-TOL-001", rids)  # invalid notation
        self.assertIn("ENG-TOL-002", rids)  # conflicting tolerance ±0.05 vs ±0.10
        self.assertIn("ENG-TOL-003", rids)  # precision 2 vs 1 decimal
        self.assertIn("ENG-TOL-004", rids)  # missing unit
        self.assertIn("ENG-TOL-005", rids)  # NOT_EVALUATED (no verified numeric limits!)
        ne = next(f for f in res.findings if f.rule_id == "ENG-TOL-005")
        self.assertEqual(ne.provenance_status, ProvenanceStatus.NOT_EVALUATED.value)
        self.assertEqual(ne.requirement_class, "NOT_EVALUATED")

    # End-to-end Phase 5 UI compatibility with Phase 6 findings
    def test_phase5_integration_displays_phase6_findings(self):
        tmp = Path(tempfile.mkdtemp(prefix="sg_p6_"))
        settings = AppSettings(host="127.0.0.1", port=8765, pbkdf2_iterations=100_000)
        settings.data_dir = tmp / "data"
        settings.db_path = settings.data_dir / "app_data.db"
        settings.legacy_db_path = ROOT / "data" / "specguard.db"
        settings.uploads_dir = settings.data_dir / "uploads_v2"
        settings.exports_dir = settings.data_dir / "exports"
        settings.backups_dir = settings.data_dir / "backups"
        settings.logs_dir = settings.data_dir / "logs"
        settings.keys_path = settings.data_dir / "session_secret.keys.json"
        settings.profiles_dir = tmp / "profiles"
        settings.ensure_directories()
        app = create_app(settings)
        app.state.db.initialize()
        client = MiniASMIClient(app)
        csrf = _extract_csrf(client.request("GET", "/setup")[2])
        client.request("POST", "/setup", data={"username": "p6_admin", "password": "Strong!AdminPassword1", "confirm_password": "Strong!AdminPassword1", "csrf_token": csrf})
        csrf = _extract_csrf(client.request("GET", "/login")[2])
        client.request("POST", "/login", data={"username": "p6_admin", "password": "Strong!AdminPassword1", "csrf_token": csrf})

        sample_txt = (
            "1. Scope\n"
            "Design Pressure: 12 bar\n"
            "Design Pressure: 1500 kPa\n"
            "Proof level is 10 bar (100 psi).\n"
            "See Figure 9 for layout.\n"
            "Journal tolerance is ±-0.5 mm.\n"
        ).encode("utf-8")
        csrf_u = _extract_csrf(client.request("GET", "/upload")[2])
        st, hdrs, _ = client.request(
            "POST", "/documents/upload",
            data={
                "csrf_token": csrf_u,
                "profile_selection": "builtin:mechanical",
                "run_analysis_now": "1",
                "background_mode": "0",
            },
            files={"file": ("p6_spec.txt", sample_txt, "text/plain")},
        )
        self.assertEqual(st, 303)
        loc = hdrs.get("location", "")
        self.assertTrue(loc.startswith("/sessions/SES-"))
        st2, _, html_bytes = client.request("GET", loc)
        self.assertEqual(st2, 200)
        html = html_bytes.decode("utf-8")
        self.assertIn("sg.engineering_intelligence", html)
        self.assertIn("ENG-NUM-003", html)
        self.assertIn("ENG-XREF-001", html)
        self.assertIn("ENG-TOL-001", html)


if __name__ == "__main__":
    unittest.main()
