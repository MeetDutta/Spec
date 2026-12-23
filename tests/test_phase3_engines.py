"""Comprehensive Phase 3 Unified Verification Engine test suite (all 16 requirements)."""
from __future__ import annotations

import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import List, Tuple

from engines import (
    DocBlockView,
    EngineInput,
    EngineStatus,
    NormalizedFinding,
    ProvenanceStatus,
    RuleDefinition,
    RuleRegistry,
    UnifiedVerificationOrchestrator,
    VerificationCompleteness,
    build_default_registry,
)
from engines.adapters import (
    EngineAdapter,
    build_reference_adapters,
    build_specguard_adapters,
)
from engines.deduplicator import deduplicate_findings

from specguard.core.models import (
    BBox,
    DocumentModel,
    EquationData,
    FigureData,
    LineModel,
    PageModel,
    TableData,
    TextBlock,
    TOCItem,
    TOCModel,
    WordModel,
)
from specguard.core.profiles import ProfileRegistry
from specguard.templates.custom_manager import CustomTemplateManager

ROOT = Path(__file__).resolve().parent.parent
PHASE1_MANIFEST = ROOT / "backups" / "phase1_baseline_20261223" / "MANIFEST_BEFORE_SHA256.json"


def _make_legacy_doc(text_lines: List[str], page_count: int = 1, include_assets: bool = False) -> DocumentModel:
    pages = []
    for pno in range(1, page_count + 1):
        blocks = []
        y = 72.0
        for idx, line in enumerate(text_lines):
            bb = BBox(x0=72.0, y0=y, x1=520.0, y1=y + 14.0)
            fname = "Arial" if idx == 0 else "Times-Roman"
            fsize = 18.0 if idx == 0 else 11.0
            words = [
                WordModel(
                    text=w,
                    bbox=BBox(x0=72.0 + i * 35.0, y0=y, x1=100.0 + i * 35.0, y1=y + 12.0),
                    font_size=fsize,
                    font_name=fname,
                )
                for i, w in enumerate(line.split())
            ]
            ln = LineModel(text=line, bbox=bb, words=words, font_size=fsize)
            blocks.append(TextBlock(
                text=line, bbox=bb, font_name=fname, font_size=fsize,
                lines=[ln], words=words, line_num=idx + 1, block_id=idx, column_id=0,
            ))
            y += 20.0
        tables = []
        figures = []
        equations = []
        if include_assets and pno == 1:
            tables.append(TableData(
                table_id="T1", page_num=1, bbox=BBox(72, 300, 500, 400),
                headers=["Param", "Value", "Unit"],
                rows=[["Param", "Value", "Unit"], ["Pressure", "", "bar"], ["Pressure", "", "bar"]],
                caption="Table 2: Duplicate Row Table", label="Table 2",
            ))
            figures.append(FigureData(
                figure_id="F1", page_num=1, bbox=BBox(72, 420, 400, 520),
                caption="Fig. 3: Missing Preceding Figures", label="Fig. 3",
            ))
            equations.append(EquationData(
                equation_id="EQ1", page_num=1, bbox=BBox(72, 540, 400, 570),
                text="E = mc^2", label="(3)", is_numbered=True,
            ))
        pages.append(PageModel(
            page_num=pno, width=595.0, height=842.0,
            text="\n".join(text_lines), blocks=blocks,
            tables=tables, figures=figures, equations=equations,
        ))
    doc = DocumentModel(
        file_path="/tmp/synthetic.pdf", file_type="PDF", file_hash="abc123",
        file_size=1024, page_count=page_count, pages=pages,
    )
    if include_assets:
        doc.toc = TOCModel(
            exists=True,
            is_genuine=True,
            page_num=1,
            items=[TOCItem(level=1, title="Introduction", page_num=1, target_page_num=5, raw_text="1. Introduction ..... 5")],
        )
    return doc


class _FailingAdapter(EngineAdapter):
    engine_id = "test.boom"
    engine_name = "Synthetic Failing Engine"
    required = True

    def _execute(self, engine_input: EngineInput) -> Tuple[List[NormalizedFinding], int]:
        raise RuntimeError("Simulated engine crash")


class Phase3EngineTests(unittest.TestCase):
    def setUp(self):
        self.orchestrator = UnifiedVerificationOrchestrator()

    def test_01_rule_registry_unique_ids_and_validation(self):
        reg = build_default_registry()
        summary = reg.summary()
        self.assertGreaterEqual(summary["total_rules"], 35)
        self.assertEqual(summary["authoritative_rules"], 0)
        self.assertGreaterEqual(summary["demo_unverified_rules"], 8)

        # Duplicate ID rejected
        r = RuleDefinition(
            rule_id="TEST-001", name="Test", description="D", engine_id="e",
            category="C", severity="Low", applicable_doc_types=("txt",),
            applicable_templates=("*",), required_capabilities=("blocks",),
            rule_version="1.0", source="unit-test",
        )
        reg.register(r)
        with self.assertRaises(ValueError):
            reg.register(r)
        # Missing source rejected
        with self.assertRaises(ValueError):
            reg.register(RuleDefinition(
                rule_id="TEST-002", name="NoSrc", description="D", engine_id="e",
                category="C", severity="Low", applicable_doc_types=("txt",),
                applicable_templates=("*",), required_capabilities=("blocks",),
                rule_version="1.0", source="   ",
            ))
        # DEMO + authoritative rejected
        with self.assertRaises(ValueError):
            reg.register(RuleDefinition(
                rule_id="TEST-003", name="BadDemo", description="D", engine_id="e",
                category="C", severity="High", applicable_doc_types=("txt",),
                applicable_templates=("*",), required_capabilities=("blocks",),
                rule_version="1.0", source="demo.json", is_demo=True, authoritative=True,
            ))

    def test_02_demo_rules_explicitly_marked_and_disabled_by_default(self):
        reg = build_default_registry()
        demo_rules = [r for r in reg.all_rules() if r.is_demo]
        self.assertGreater(len(demo_rules), 0)
        for r in demo_rules:
            self.assertEqual(r.provenance_status, ProvenanceStatus.DEMO_UNVERIFIED.value)
            self.assertFalse(r.authoritative)
            self.assertFalse(r.enabled)
            self.assertIn("DEMO", r.name)

    def test_03_adapter_input_validation(self):
        adapter = build_reference_adapters()[0]
        res = adapter.run(EngineInput(document_id="", doc_type=""))
        self.assertEqual(res.diagnostic.status, EngineStatus.ERROR)
        self.assertEqual(res.diagnostic.error_type, "ValidationError")
        self.assertEqual(len(res.diagnostic.validation_errors), 2)

    def test_04_all_10_reference_engines_trigger_individually(self):
        long_dup = "Repeated paragraph used for duplicate block detection test with well over forty five chars."
        blocks = [
            DocBlockView("B1", "P1 Col-L", "  1.0 Introduction", {"page": 1, "font_size": 11.0, "bbox": [10, 20, 300, 40]}),
            DocBlockView("B2", "P1 Col-L", "3.0 Results", {"page": 1, "font_size": 18.0, "bbox": [10, 50, 300, 70]}),
            DocBlockView("B3", "P1 Col-L", "Introduction ..... 9", {"page": 1, "font_size": 11.0}),
            DocBlockView("B4", "P1 Col-L", "The the teh sensor uses 32mm and 68 °F.", {"page": 1, "font_size": 11.0}),
            DocBlockView("B5", "P1 Col-L", "System response shall be adequate for operation.", {"page": 1, "font_size": 11.0}),
            DocBlockView("B6", "P1 Col-L", "Pressure = 10", {"page": 1, "font_size": 11.0}),
            DocBlockView("B7", "P1 Col-L", "Pressure = 25", {"page": 1, "font_size": 11.0}),
            DocBlockView("B8", "P1 Col-L", "Abstract-- summary with sensor TI101.", {"page": 1, "font_size": 11.0}),
            DocBlockView("B9", "P1 Col-L", long_dup, {"page": 1, "font_size": 11.0}),
            DocBlockView("B10", "P1 Col-L", long_dup, {"page": 1, "font_size": 11.0}),
        ]
        profile = {"structure": {"required_headings": ["Conclusion"]}}
        ref_adapters = [a for a in build_reference_adapters() if a.source_suite == "reference"]
        self.assertEqual(len(ref_adapters), 10)
        for adapter in ref_adapters:
            res = adapter.run(EngineInput(
                document_id="doc-ref-10", doc_type="pdf", blocks=blocks, template_profile=profile,
            ))
            self.assertEqual(
                res.diagnostic.status, EngineStatus.FAIL,
                f"Expected findings from {adapter.engine_id}, got {res.diagnostic.status} ({res.diagnostic.message})",
            )
            self.assertGreater(len(res.findings), 0)

    def test_05_all_16_preserved_specguard_analyzers_integrated(self):
        sg_adapters = build_specguard_adapters()
        self.assertEqual(len(sg_adapters), 15)  # + SeverityEngine = 16 total

        doc = _make_legacy_doc([
            "1. Introduction",
            "The teh pressure is 25 bar and tolerance ±0.1 mm.",
            "Voltage = 400 V and frequency 55 Hz.",
            "Minimum pressure = 20 bar. Maximum pressure = 10 bar.",
            "As shown in Fig. 9 and Table 7, Eq. (8) confirms adequate flow.",
            "4. Jumping Section",
            "Abstract-- this paper ignores IEEE formatting.",
        ], page_count=2, include_assets=True)

        # Configure one temporary custom template so CustomTemplateAnalyzer also runs
        ctx = {
            "domain": "mechanical",
            "profile_config": ProfileRegistry.get_profile("ieee_research"),
        }
        inp = EngineInput(
            document_id="sg-reg-doc", doc_type="pdf",
            document_model=doc, domain="mechanical",
            context=ctx, include_demo_rules=True,
        )
        orch = UnifiedVerificationOrchestrator(adapters=sg_adapters)
        report = orch.run(inp)
        self.assertEqual(report.engines_total, 15)
        self.assertEqual(report.engines_skipped, 0)
        # After Phase 4 authorized fix to specguard/analyzers/cross_references.py,
        # all 15 preserved finding adapters run cleanly with 0 errors!
        self.assertEqual(report.errored_engines, [])
        self.assertEqual(report.completeness, VerificationCompleteness.COMPLETE)
        self.assertTrue(report.fully_verified)
        self.assertGreater(len(report.raw_findings), 0)

        # Ensure DEMO standards findings carry explicit DEMO_UNVERIFIED provenance
        std_findings = [f for f in report.raw_findings if f.engine_id == "sg.standards"]
        self.assertGreater(len(std_findings), 0)
        for sf in std_findings:
            self.assertTrue(sf.is_demo)
            self.assertEqual(sf.provenance_status, ProvenanceStatus.DEMO_UNVERIFIED.value)
            self.assertIn("[DEMO", sf.description)

        # Confirm SeverityEngine (#16) populated priority_score on every finding
        for rf in report.raw_findings:
            self.assertIsNotNone(rf.priority_score)

        # Confirm DEMO standards are SKIPPED by default when include_demo_rules=False
        inp_no_demo = EngineInput(
            document_id="sg-no-demo", doc_type="pdf",
            document_model=doc, domain="mechanical",
            include_demo_rules=False,
        )
        rep_no_demo = orch.run(inp_no_demo)
        self.assertIn("sg.standards", rep_no_demo.skipped_engines)
        self.assertFalse(rep_no_demo.demo_rules_evaluated)

    def test_06_and_07_normalization_preserves_evidence_no_fabrication(self):
        blocks = [
            DocBlockView("B1", "P1 Col-L", "System response shall be adequate.", {"page": 1, "bbox": [12.0, 34.0, 200.0, 56.0]}),
        ]
        adapter = [a for a in build_reference_adapters() if a.engine_id == "ref.ambiguity"][0]
        res = adapter.run(EngineInput(document_id="norm-doc", doc_type="pdf", blocks=blocks))
        self.assertEqual(len(res.findings), 1)
        f = res.findings[0]
        # Preserved real coordinates & metadata
        self.assertEqual(f.bbox, {"x0": 12.0, "y0": 34.0, "x1": 200.0, "y1": 56.0})
        self.assertEqual(f.page_number, 1)
        self.assertEqual(f.source_span["block_id"], "B1")
        # Never fabricated missing fields
        self.assertIsNone(f.expected_value)
        self.assertIsNone(f.suggested_correction)
        self.assertIsNone(f.confidence)
        self.assertIsNone(f.standard_reference)

    def test_08_deduplication_merges_true_dups_and_keeps_unrelated_separate(self):
        f1 = NormalizedFinding(
            finding_id="A1", rule_id="REF-GRM-001", engine_id="ref.grammar_vocab",
            document_id="d1", title="Dup word", description="Duplicate consecutive word.",
            severity="High", category="Grammar", page_number=1, location="B1",
            source_span={"block_idx": 0}, detected_value="the the",
            raw_metadata={"semantic_key": "duplicate_consecutive_word"},
        )
        f2 = NormalizedFinding(
            finding_id="B1", rule_id="SG-GRM-001", engine_id="sg.grammar",
            document_id="d1", title="Repeated word", description="Repeated consecutive word.",
            severity="Medium", category="Grammar", page_number=1, location="B1",
            source_span={"block_idx": 0}, detected_value="the the",
            bbox={"x0": 1.0, "y0": 2.0, "x1": 3.0, "y1": 4.0},
            raw_metadata={"semantic_key": "duplicate_consecutive_word"},
        )
        f3_unrelated = NormalizedFinding(
            finding_id="C1", rule_id="SG-EQ-001", engine_id="sg.equations",
            document_id="d1", title="Equation gap", description="Equation numbering gap.",
            severity="Medium", category="Equation", page_number=1, location="B1",
            source_span={"block_idx": 0}, detected_value="(3)",
        )
        consolidated, decisions = deduplicate_findings([f1, f2, f3_unrelated])
        self.assertEqual(len(consolidated), 2)
        merged = next(c for c in consolidated if c.merged_count == 2)
        self.assertEqual(merged.contributing_engine_ids, ["ref.grammar_vocab", "sg.grammar"])
        self.assertEqual(merged.contributing_rule_ids, ["REF-GRM-001", "SG-GRM-001"])
        self.assertEqual(len(merged.original_findings), 2)
        # Unrelated finding on same page/block stays separate!
        kept = next(c for c in consolidated if c.merged_count == 1)
        self.assertEqual(kept.primary_finding.finding_id, "C1")
        self.assertEqual(sum(1 for d in decisions if d["action"] == "merged"), 1)
        self.assertEqual(sum(1 for d in decisions if d["action"] == "kept_separate"), 1)

    def test_09_contextual_intelligence_positive_and_negative_guards(self):
        blocks = [
            DocBlockView("B1", "L1", "Calibration date 2026-02-30 exceeded duty cycle 125%.", {"raw_text": "Calibration date 2026-02-30 exceeded duty cycle 125%.   "}),
            DocBlockView("B2", "L2", "Reference to Figure 99 missing caption. Change rate was 140%.", {}),
            DocBlockView("B3", "L3", "Chamber pressure was 15 bar, but later recorded as 22 bar.", {}),
            DocBlockView("B4", "L4", "There is many sensors.Value was 10mm.", {}),
        ]
        adapter = [a for a in build_reference_adapters() if a.engine_id == "ref.contextual_intelligence"][0]
        res = adapter.run(EngineInput(
            document_id="ctx-doc", doc_type="txt", blocks=blocks,
            template_profile={"validation_rules": {"numeric_limits": [{"terms": ["chamber pressure"], "units": ["bar"], "min": 0, "max": 12, "severity": "High"}]}},
        ))
        descs = "\n".join(f.description for f in res.findings)
        self.assertIn("calendar date", descs.lower())
        self.assertIn("100%", descs)
        self.assertIn("figure caption", descs.lower())
        self.assertIn("profile's configured maximum 12", descs.lower())
        self.assertIn("differing numeric values", descs.lower())
        self.assertIn("trailing whitespace", descs.lower())
        # Negative guard: unbounded "Change rate was 140%" must NOT be flagged as bounded percentage violation
        pct_hits = [f for f in res.findings if f.detected_value == "140%"]
        self.assertEqual(len(pct_hits), 0)
        for f in res.findings:
            self.assertTrue(f.is_contextual)

    def test_10_and_11_engine_isolation_and_partial_reporting(self):
        blocks = [DocBlockView("B1", "L1", "The the value.", {})]
        adapters = [_FailingAdapter()] + [a for a in build_reference_adapters() if a.engine_id == "ref.grammar_vocab"]
        orch = UnifiedVerificationOrchestrator(adapters=adapters)
        report = orch.run(EngineInput(document_id="iso-doc", doc_type="txt", blocks=blocks))
        self.assertEqual(report.completeness, VerificationCompleteness.PARTIAL)
        self.assertFalse(report.fully_verified)
        self.assertIn("test.boom", report.errored_engines)
        self.assertIn("test.boom", report.incomplete_required_engines)
        # Healthy engine STILL ran and reported findings!
        self.assertGreater(len(report.raw_findings), 0)

    def test_12_deterministic_repeatability(self):
        blocks = [DocBlockView("B1", "L1", "The the sensor uses 32mm.", {})]
        inp = EngineInput(document_id="det-doc", doc_type="txt", blocks=blocks, enabled_engines={"ref.grammar_vocab", "ref.unit_param", "ref.contextual_intelligence"})
        r1 = self.orchestrator.run(inp).to_dict()
        r2 = self.orchestrator.run(inp).to_dict()
        r1.pop("total_duration_ms"); r2.pop("total_duration_ms")
        for d in r1["diagnostics"]: d.pop("duration_ms")
        for d in r2["diagnostics"]: d.pop("duration_ms")
        self.assertEqual(json.dumps(r1, sort_keys=True), json.dumps(r2, sort_keys=True))

    def test_13_and_14_unsupported_types_and_empty_inputs(self):
        # Unsupported doc type -> SKIPPED
        report_bad = self.orchestrator.run(EngineInput(document_id="u1", doc_type="exe", blocks=[DocBlockView("B1", "L1", "abc", {})]))
        self.assertEqual(report_bad.engines_skipped, report_bad.engines_total)
        self.assertFalse(report_bad.fully_verified)
        # Empty blocks + no DocumentModel -> clean SKIPPED, zero crash
        report_empty = self.orchestrator.run(EngineInput(document_id="e1", doc_type="txt", blocks=[]))
        self.assertEqual(report_empty.engines_errored, 0)
        self.assertFalse(report_empty.fully_verified)

    def test_15_large_finding_set_performance(self):
        blocks = [DocBlockView(f"B{i}", f"L{i}", f"The the sensor {i} reads {i}mm with adequate precision.", {}) for i in range(500)]
        t0 = time.perf_counter()
        report = self.orchestrator.run(EngineInput(
            document_id="large-500", doc_type="txt", blocks=blocks,
            enabled_engines={"ref.grammar_vocab", "ref.unit_param", "ref.ambiguity", "ref.contextual_intelligence"},
        ))
        elapsed = (time.perf_counter() - t0) * 1000
        self.assertGreater(len(report.raw_findings), 1000)
        self.assertLess(elapsed, 15_000, f"500-block run took too long: {elapsed:.1f}ms")

    def test_16_legacy_files_and_reference_project_untouched(self):
        manifest = json.loads(PHASE1_MANIFEST.read_text(encoding="utf-8"))
        expected = {r["path"]: r["sha256"] for r in manifest["files"]}
        critical = [
            "app.py",
            "data/specguard.db",
            "specguard/core/pipeline.py",
            "specguard/analyzers/standards.py",
            "standards/mechanical/asme_y14_demo.json",
            "Doc_offline_pakagee-main/models.py",
            "Doc_offline_pakagee-main/engines/suite.py",
            "Doc_offline_pakagee-main/engines/intelligence.py",
            "SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz",
        ]
        for rel in critical:
            actual = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
            self.assertEqual(actual, expected[rel], f"Preserved file changed: {rel}")


if __name__ == "__main__":
    unittest.main()
