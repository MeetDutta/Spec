"""Comprehensive Phase 4 Document & Template Intelligence test suite."""
from __future__ import annotations

import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

from docx import Document
from docx.shared import Inches, Pt, RGBColor

from intelligence import (
    ApprovedSample,
    ComplianceClass,
    EditableProfilePreview,
    PipelineCompleteness,
    ParseStatus,
    VersionedProfileStore,
    compare_profile_versions,
    evaluate_document_against_profile,
    learn_profile_from_samples,
    ocr_status_report,
    parse_document,
    run_unified_pipeline,
)
from intelligence.parsers.base import detect_format
from specguard.analyzers.cross_references import CrossReferenceAnalyzer
from tests.test_phase3_engines import _make_legacy_doc

ROOT = Path(__file__).resolve().parent.parent


def _build_rich_docx(path: Path, title: str = "Scope", font_name: str = "Calibri", size_pt: float = 11.0, extra_heading: str | None = None, with_header: bool = True) -> Path:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Inches(8.5)
    sec.page_height = Inches(11.0)
    if with_header:
        sec.header.paragraphs[0].text = "SpecGuard Engineering Spec"
        sec.footer.paragraphs[0].text = "Confidential — Offline Review"
    doc.add_heading(title, level=1)
    p = doc.add_paragraph()
    r1 = p.add_run("The the pressure is 12mm ")
    r1.bold = True
    r1.font.name = font_name
    r1.font.size = Pt(size_pt)
    r1.font.color.rgb = RGBColor(0x12, 0x34, 0x56)
    r2 = p.add_run("and response is adequate.")
    r2.italic = True
    r2.font.name = font_name
    r2.font.size = Pt(size_pt)
    if extra_heading:
        doc.add_heading(extra_heading, level=1)
    doc.add_paragraph("Figure 1: System Architecture Overview")
    doc.add_paragraph("P = V * I (1)")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Parameter"
    tbl.cell(0, 1).text = "Value"
    tbl.cell(1, 0).text = "Voltage"
    tbl.cell(1, 1).text = "24 V"
    # Nested table inside cell (1,1)
    nested = tbl.cell(1, 1).add_table(rows=1, cols=2)
    nested.cell(0, 0).text = "Min"
    nested.cell(0, 1).text = "Max"
    doc.save(str(path))
    return path


class Phase4IntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_p4_"))

    def test_01_cross_reference_bug_regression(self):
        doc = _make_legacy_doc(["As shown in Fig. 9, Table 7, and Eq. (8)."])
        for profile_arg, expected_domain in [
            (None, "Mechanical"),
            ("mechanical", "Mechanical"),
            ("ieee_research", "Academic"),
            ("unknown_profile_xyz", "Mechanical"),
        ]:
            ctx = {} if profile_arg is None else {"profile": profile_arg}
            findings = CrossReferenceAnalyzer().analyze(doc, ctx)
            self.assertGreater(len(findings), 0)
            self.assertEqual({f.domain for f in findings}, {expected_domain})

    def test_02_format_detection_and_mismatch_guards(self):
        # Unsupported extension
        bad_ext = self.tmp / "malware.exe"
        bad_ext.write_bytes(b"MZ...")
        fmt, err = detect_format(bad_ext)
        self.assertIsNone(fmt)
        self.assertIn("Unsupported", err)

        # Fake PDF header
        fake_pdf = self.tmp / "fake.pdf"
        fake_pdf.write_bytes(b"NOT A PDF HEADER")
        fmt, err = detect_format(fake_pdf)
        self.assertIsNone(fmt)
        self.assertIn("%PDF-", err)

        # Fake DOCX (not a zip)
        fake_docx = self.tmp / "fake.docx"
        fake_docx.write_bytes(b"plain text disguised as docx")
        fmt, err = detect_format(fake_docx)
        self.assertIsNone(fmt)
        self.assertIn("OOXML", err)

        # Binary PDF disguised as .txt
        disguised = self.tmp / "wrong.txt"
        disguised.write_bytes(b"%PDF-1.7 fake")
        fmt, err = detect_format(disguised)
        self.assertIsNone(fmt)
        self.assertIn("Binary signature", err)

    def test_03_docx_deep_parsing_runs_nested_tables_headers_footers(self):
        p = _build_rich_docx(self.tmp / "rich.docx", title="Scope", extra_heading="Testing")
        orig_sha = hashlib.sha256(p.read_bytes()).hexdigest()
        res = parse_document(p)
        self.assertEqual(res.status, ParseStatus.OK)
        doc = res.document
        self.assertEqual(doc.format, "docx")
        self.assertEqual(doc.sha256, orig_sha)
        self.assertEqual(doc.headers, ["SpecGuard Engineering Spec"])
        self.assertEqual(doc.footers, ["Confidential — Offline Review"])
        self.assertIn("Scope", doc.headings)
        self.assertIn("Testing", doc.headings)
        # Run-level formatting preserved
        para = next(b for b in doc.blocks if "The the pressure" in b.text)
        self.assertTrue(any(r.bold and r.font_name == "Calibri" and r.color_hex == "123456" for r in para.runs))
        self.assertTrue(any(r.italic for r in para.runs))
        # Nested table preserved
        self.assertEqual(len(doc.tables), 1)
        self.assertTrue(any(c.nested_tables for c in doc.tables[0].cells))
        # Caption & equation extracted
        self.assertEqual(len(doc.figures), 1)
        self.assertEqual(doc.figures[0].label, "Figure 1")
        self.assertEqual(len(doc.equations), 1)
        self.assertEqual(doc.equations[0].label, "(1)")
        # Original file untouched
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), orig_sha)

    def test_04_csv_txt_md_json_structured_parsing(self):
        # CSV (with jagged row warning)
        csv_p = self.tmp / "data.csv"
        csv_p.write_text("Param,Value,Unit\nPressure,12,bar\nTemp,80\n", encoding="utf-8")
        cr = parse_document(csv_p)
        self.assertEqual(cr.status, ParseStatus.OK)
        self.assertEqual(cr.document.columns, ["Param", "Value", "Unit"])
        self.assertTrue(any(w.code == "csv_jagged_row" for w in cr.warnings))
        self.assertIsNone(cr.document.blocks[0].bbox)  # No fake PDF coords!

        # TXT
        txt_p = self.tmp / "spec.txt"
        txt_p.write_text("1.0 Introduction\n\nThe the value is 12mm.   \n\nFigure 1: Layout\n", encoding="utf-8")
        tr = parse_document(txt_p)
        self.assertEqual(tr.status, ParseStatus.OK)
        self.assertIn("1.0 Introduction", tr.document.headings)
        self.assertEqual(len(tr.document.figures), 1)
        self.assertTrue(any(b.raw_text and b.raw_text.endswith("   ") for b in tr.document.blocks))

        # Markdown
        md_p = self.tmp / "spec.md"
        md_p.write_text("# Scope\n\n![Diagram](arch.png)\n\n| Key | Val |\n| --- | --- |\n| V | 24 |\n\n```python\nx = 1\n```\n", encoding="utf-8")
        mr = parse_document(md_p)
        self.assertEqual(mr.status, ParseStatus.OK)
        self.assertEqual(mr.document.headings, ["Scope"])
        self.assertEqual(len(mr.document.tables), 1)
        self.assertEqual(len(mr.document.figures), 1)
        self.assertTrue(any(b.kind == "code" for b in mr.document.blocks))

        # JSON + malformed JSON
        json_p = self.tmp / "cfg.json"
        json_p.write_text(json.dumps({"system": {"voltage": "24V", "note": "adequate"}}), encoding="utf-8")
        jr = parse_document(json_p)
        self.assertEqual(jr.status, ParseStatus.OK)
        self.assertIn("system.voltage", jr.document.json_keys)

        bad_json = self.tmp / "bad.json"
        bad_json.write_text("{broken json", encoding="utf-8")
        bjr = parse_document(bad_json)
        self.assertEqual(bjr.status, ParseStatus.ERROR)
        self.assertEqual(bjr.error_type, "JSONDecodeError")

    def test_05_empty_and_missing_dependency_honest_reporting(self):
        empty_txt = self.tmp / "empty.txt"
        empty_txt.write_text("   \n\n", encoding="utf-8")
        self.assertEqual(parse_document(empty_txt).status, ParseStatus.EMPTY)

        # PDF & XLSX honestly report MissingDependency on dev Mac (never fake empty OK!)
        pdf_p = self.tmp / "sample.pdf"
        pdf_p.write_bytes(b"%PDF-1.4\n%%EOF\n")
        pdf_res = parse_document(pdf_p)
        if pdf_res.status == ParseStatus.ERROR:
            self.assertIn("pymupdf", pdf_res.missing_dependencies)

        # Invalid/unsupported returns NOT_APPLICABLE in pipeline
        exe = self.tmp / "x.exe"
        exe.write_bytes(b"binary")
        pipe_res = run_unified_pipeline(exe)
        self.assertEqual(pipe_res.completeness, PipelineCompleteness.NOT_APPLICABLE)
        self.assertEqual(pipe_res.failure_stage, "parsing")

    def test_06_ocr_cv_status_and_zero_pytesseract(self):
        rep = ocr_status_report(ROOT)
        self.assertFalse(rep["pytesseract_used"])
        self.assertTrue(rep["offline_only"])
        # Bundled Windows Tesseract binary & tessdata exist inside Conda-Pack folder!
        self.assertTrue(rep["tesseract_found"])
        self.assertTrue(rep["tessdata_found"])

    def test_07_multi_sample_profiler_safeguards_and_conflicts(self):
        d1 = parse_document(_build_rich_docx(self.tmp / "s1.docx", title="Scope", font_name="Calibri", extra_heading="Testing")).document
        d2 = parse_document(_build_rich_docx(self.tmp / "s2.docx", title="Scope", font_name="Arial", extra_heading="Results")).document

        # Unapproved sample MUST be refused!
        with self.assertRaises(ValueError):
            learn_profile_from_samples("eng_spec", "Eng Spec", "mechanical", [ApprovedSample(d1, approved_by="", approved=False)])

        # Single approved sample MUST NOT auto-promote to MANDATORY
        single = learn_profile_from_samples("single", "Single", "mechanical", [ApprovedSample(d1, approved_by="admin", approved=True)])
        for ch in single["characteristics"]:
            self.assertNotEqual(ch["classification"], ComplianceClass.MANDATORY.value)

        # Multi-sample detects consensus AND conflicts cleanly
        prof = learn_profile_from_samples(
            "eng_spec", "Eng Spec", "mechanical",
            [
                ApprovedSample(d1, approved_by="admin", approved=True),
                ApprovedSample(d2, approved_by="admin", approved=True),
            ],
        )
        self.assertEqual(prof["approval_status"], "DRAFT")
        self.assertEqual(prof["sample_count"], 2)
        self.assertIn("Scope", prof["structure"]["required_headings"])
        self.assertIn("Testing", prof["structure"]["optional_headings"])
        self.assertIn("Results", prof["structure"]["optional_headings"])
        self.assertTrue(any(c["key"] == "dominant_font" for c in prof["conflicts"]))

    def test_08_versioning_editable_preview_and_comparison(self):
        d1 = parse_document(_build_rich_docx(self.tmp / "v1a.docx", title="Scope")).document
        d2 = parse_document(_build_rich_docx(self.tmp / "v1b.docx", title="Scope")).document
        draft = learn_profile_from_samples("mech_v", "Mech Spec", "mechanical", [
            ApprovedSample(d1, approved_by="admin", approved=True),
            ApprovedSample(d2, approved_by="admin", approved=True),
        ])
        store = VersionedProfileStore(self.tmp / "profiles")
        v1 = store.save_new_version(draft, author="admin", note="Initial draft")
        self.assertEqual(v1["version"], 1)
        self.assertEqual(v1["approval_status"], "DRAFT")

        approved_v1 = store.approve_version("mech_v", 1, approver="chief_eng")
        self.assertEqual(approved_v1["approval_status"], "APPROVED")
        # Approved version is immutable!
        with self.assertRaises(ValueError):
            store.approve_version("mech_v", 1, approver="someone")

        # Editable preview creates a NEW version v2 without mutating approved v1
        preview = EditableProfilePreview(approved_v1)
        preview.set_classification("section:Scope", ComplianceClass.RECOMMENDED.value, editor="admin", reason="Optional in drafts")
        preview.edit_value("dominant_font_size_pt", 12.0, editor="admin", reason="Readability")
        preview.set_accepted("has_footer", False, editor="admin", reason="Not required")
        v2 = store.save_new_version(preview.to_draft_dict(), author="admin", note="Relaxed draft rules")
        self.assertEqual(v2["version"], 2)
        self.assertEqual(v2["approval_status"], "DRAFT")  # Never silently activated!
        self.assertEqual(store.load_latest_approved("mech_v")["version"], 1)

        diff = compare_profile_versions(approved_v1, v2)
        changed_keys = {c["key"] for c in diff["changed"]}
        self.assertIn("section:Scope", changed_keys)
        self.assertIn("dominant_font_size_pt", changed_keys)
        self.assertIn("has_footer", changed_keys)

    def test_09_compliance_four_tier_and_similarity_never_fails_mandatory(self):
        d1 = parse_document(_build_rich_docx(self.tmp / "ref1.docx", title="Scope")).document
        d2 = parse_document(_build_rich_docx(self.tmp / "ref2.docx", title="Scope")).document
        prof = learn_profile_from_samples("comp", "Comp", "mechanical", [
            ApprovedSample(d1, approved_by="admin", approved=True),
            ApprovedSample(d2, approved_by="admin", approved=True),
        ])
        # Build a very long document with Scope present (breaks word-count SIMILARITY, passes MANDATORY!)
        long_p = _build_rich_docx(self.tmp / "long.docx", title="Scope")
        ld = Document(str(long_p))
        for i in range(40):
            ld.add_paragraph(f"Filler engineering specification paragraph {i} " * 5)
        ld.save(str(long_p))
        long_doc = parse_document(long_p).document

        comp = evaluate_document_against_profile(long_doc, prof)
        self.assertTrue(comp["mandatory_compliant"])
        self.assertEqual(comp["summary"]["mandatory"]["failed"], 0)
        sim_item = next(x for x in comp["checks"]["SIMILARITY"] if x["key"] == "word_count_range")
        self.assertEqual(sim_item["status"], "INFO_DRIFT")

    def test_10_end_to_end_pipeline_and_large_doc_performance(self):
        large_txt = self.tmp / "large.txt"
        large_txt.write_text("\n\n".join(f"Section block {i}: the the reading is {i}mm." for i in range(400)), encoding="utf-8")
        orig_sha = hashlib.sha256(large_txt.read_bytes()).hexdigest()
        t0 = time.perf_counter()
        res = run_unified_pipeline(large_txt)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        self.assertEqual(res.completeness, PipelineCompleteness.COMPLETE)
        self.assertTrue(res.fully_verified)
        self.assertGreater(len(res.verification_report.raw_findings), 500)
        self.assertGreater(len(res.not_applicable_engines), 0)
        self.assertEqual(res.required_skipped_engines, [])
        self.assertEqual(hashlib.sha256(large_txt.read_bytes()).hexdigest(), orig_sha)
        self.assertLess(elapsed_ms, 15_000)


if __name__ == "__main__":
    unittest.main()
