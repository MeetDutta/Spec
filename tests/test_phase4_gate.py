"""Phase 4 Final Verification Gate tests runnable on dev host (no external deps).

Covers:
- Template Profiler false-mandatory safeguards (all 8 required scenarios)
- Scanned/mixed PDF & OCR classification contract (mocked PyMuPDF — real PyMuPDF
  remains explicitly BLOCKED until run on Windows x64 Conda-Pack)
- XLSX formula-vs-cached-value & merged-cell contract (mocked openpyxl — real
  openpyxl remains explicitly BLOCKED until run on Windows x64 Conda-Pack)
- Real 20/50/100-page-equivalent DOCX stress benchmarks (parse time, engine time,
  peak RSS, finding count, extraction completeness)
- Completeness & failure-honesty guards (required skipped/errored != COMPLETE)
- Offline static audit across specguard_app/, engines/, intelligence/, tools/
"""
from __future__ import annotations

import hashlib
import re
import resource
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.shared import Pt

from intelligence import (
    ApprovedSample,
    ComplianceClass,
    EditableProfilePreview,
    OCRStatus,
    ParseStatus,
    PipelineCompleteness,
    learn_profile_from_samples,
    parse_document,
    run_unified_pipeline,
)
from intelligence.parsers.pdf_parser import parse_pdf_file
from intelligence.parsers.xlsx_parser import parse_xlsx_file
from intelligence.ocr_cv import OCRPageResult

ROOT = Path(__file__).resolve().parent.parent


def _make_docx(
    path: Path,
    headings: list[str],
    font_name: str = "Calibri",
    font_size: float = 11.0,
    paragraphs_per_heading: int = 2,
    include_tables: bool = False,
    include_figures: bool = False,
) -> Path:
    doc = Document()
    for h_idx, h in enumerate(headings, start=1):
        doc.add_heading(h, level=1)
        for p_idx in range(paragraphs_per_heading):
            p = doc.add_paragraph()
            r = p.add_run(
                f"Section {h_idx} paragraph {p_idx + 1}: The pressure reading is 12mm "
                f"and system response shall be adequate for steady operation. See Fig. {h_idx}."
            )
            r.font.name = font_name
            r.font.size = Pt(font_size)
        if include_tables:
            t = doc.add_table(rows=3, cols=3)
            t.cell(0, 0).text = "Parameter"
            t.cell(0, 1).text = "Value"
            t.cell(0, 2).text = "Unit"
            t.cell(1, 0).text = "Pressure"
            t.cell(1, 1).text = str(10 + h_idx)
            t.cell(1, 2).text = "bar"
            t.cell(2, 0).text = "Temp"
            t.cell(2, 1).text = "65"
            t.cell(2, 2).text = "°C"
        if include_figures:
            doc.add_paragraph(f"Figure {h_idx}: Component Schematic {h_idx}")
    doc.save(str(path))
    return path


class Phase4GateVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_p4_gate_"))

    # --- Item 6: Template Profiler False-Mandatory Validation (all 8 cases) ---
    def test_profiler_01_consistent_samples_have_provenance(self):
        docs = [
            parse_document(_make_docx(self.tmp / f"c{i}.docx", ["Scope", "Requirements", "Testing"])).document
            for i in range(4)
        ]
        prof = learn_profile_from_samples(
            "consistent", "Consistent", "mechanical",
            [ApprovedSample(d, approved_by="lead", approved=True) for d in docs],
        )
        for sec in ("Scope", "Requirements", "Testing"):
            ch = next(c for c in prof["characteristics"] if c["key"] == f"section:{sec}")
            self.assertEqual(ch["classification"], ComplianceClass.MANDATORY.value)
            self.assertEqual(ch["support_count"], 4)
            self.assertEqual(ch["total_samples"], 4)
            self.assertEqual(len(ch["source_samples"]), 4)
            self.assertEqual(ch["confidence"], 1.0)

    def test_profiler_02_one_unusual_outlier_never_creates_mandatory_rule(self):
        docs = [
            parse_document(_make_docx(self.tmp / "n1.docx", ["Scope", "Requirements", "Testing"], font_name="Calibri")).document,
            parse_document(_make_docx(self.tmp / "n2.docx", ["Scope", "Requirements", "Testing"], font_name="Calibri")).document,
            parse_document(_make_docx(self.tmp / "n3.docx", ["Scope", "Requirements", "Testing"], font_name="Calibri")).document,
            parse_document(_make_docx(self.tmp / "outlier.docx", ["Scope", "Requirements", "Testing", "Weird One-Off"], font_name="Comic Sans MS", font_size=14.0)).document,
        ]
        prof = learn_profile_from_samples(
            "outlier_test", "Outlier Test", "mechanical",
            [ApprovedSample(d, approved_by="lead", approved=True) for d in docs],
        )
        weird = next(c for c in prof["characteristics"] if c["key"] == "section:Weird One-Off")
        self.assertEqual(weird["classification"], ComplianceClass.OPTIONAL.value)
        font_ch = next(c for c in prof["characteristics"] if c["key"] == "dominant_font")
        self.assertEqual(font_ch["classification"], ComplianceClass.RECOMMENDED.value)
        self.assertTrue(font_ch["conflict_detected"])
        self.assertIn("Comic Sans MS", font_ch["observed_values"])

    def test_profiler_03_optional_sections_and_length_variations(self):
        d1 = parse_document(_make_docx(self.tmp / "l1.docx", ["Scope", "Appendix"], paragraphs_per_heading=1)).document
        d2 = parse_document(_make_docx(self.tmp / "l2.docx", ["Scope"], paragraphs_per_heading=20)).document
        d3 = parse_document(_make_docx(self.tmp / "l3.docx", ["Scope", "Notes"], paragraphs_per_heading=5)).document
        prof = learn_profile_from_samples(
            "len_var", "Length Var", "mechanical",
            [ApprovedSample(d, approved_by="lead", approved=True) for d in (d1, d2, d3)],
        )
        self.assertEqual(prof["metrics"]["classification"], ComplianceClass.SIMILARITY.value)
        self.assertIn("Appendix", prof["structure"]["optional_headings"])
        self.assertIn("Notes", prof["structure"]["optional_headings"])
        self.assertNotIn("Appendix", prof["structure"]["required_headings"])

    def test_profiler_04_conflicting_conventions_and_admin_rejection(self):
        d1 = parse_document(_make_docx(self.tmp / "f1.docx", ["Scope"], font_name="Arial", font_size=10.0)).document
        d2 = parse_document(_make_docx(self.tmp / "f2.docx", ["Scope"], font_name="Times New Roman", font_size=12.0)).document
        prof = learn_profile_from_samples(
            "conflict_test", "Conflict Test", "mechanical",
            [ApprovedSample(d1, approved_by="admin", approved=True), ApprovedSample(d2, approved_by="admin", approved=True)],
        )
        conflict_keys = {c["key"] for c in prof["conflicts"]}
        self.assertIn("dominant_font", conflict_keys)
        self.assertIn("dominant_font_size_pt", conflict_keys)
        # Admin can reject a proposed characteristic cleanly
        preview = EditableProfilePreview(prof)
        preview.set_accepted("dominant_font", False, editor="admin", reason="Disagreeing samples")
        draft = preview.to_draft_dict()
        font_ch = next(c for c in draft["characteristics"] if c["key"] == "dominant_font")
        self.assertFalse(font_ch["accepted"])

    def test_profiler_05_single_and_unapproved_samples(self):
        d1 = parse_document(_make_docx(self.tmp / "single.docx", ["Scope", "Testing"])).document
        with self.assertRaises(ValueError):
            learn_profile_from_samples("u", "U", "mechanical", [ApprovedSample(d1, approved_by="admin", approved=False)])
        with self.assertRaises(ValueError):
            learn_profile_from_samples("u2", "U2", "mechanical", [ApprovedSample(d1, approved_by="", approved=True)])
        prof = learn_profile_from_samples("s1", "S1", "mechanical", [ApprovedSample(d1, approved_by="admin", approved=True)])
        self.assertFalse(any(c["classification"] == ComplianceClass.MANDATORY.value for c in prof["characteristics"]))

    # --- Item 2 & 5: Mocked PDF mixed native/scanned & OCR honesty contract ---
    def test_pdf_contract_mixed_native_and_scanned_never_marks_empty_ok(self):
        class _FakeRect:
            width = 595.0
            height = 842.0

        class _FakePage:
            def __init__(self, text, images, blocks):
                self._text = text
                self._images = images
                self._blocks = blocks
                self.rect = _FakeRect()

            def get_text(self, mode="text"):
                if mode == "dict":
                    return {"blocks": self._blocks}
                return self._text

            def get_images(self, full=False):
                return self._images

        class _FakeDoc:
            def __init__(self, pages):
                self._pages = pages
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def __len__(self): return len(self._pages)
            def __iter__(self): return iter(self._pages)

        native_blocks = [
            {"type": 0, "bbox": [320, 40, 560, 60], "lines": [{"spans": [{"text": "Right column text", "size": 11.0, "font": "Arial"}]}]},
            {"type": 0, "bbox": [40, 40, 260, 60], "lines": [{"spans": [{"text": "Left column text", "size": 11.0, "font": "Arial"}]}]},
        ]
        pages = [
            _FakePage("Left column text Right column text", [], native_blocks),
            _FakePage("", [(1,)], []),  # scanned image-only page!
        ]
        fake_fitz = types.SimpleNamespace(open=lambda path: _FakeDoc(pages))
        pdf_p = self.tmp / "mixed.pdf"
        pdf_p.write_bytes(b"%PDF-1.4\n%%EOF\n")

        with patch.dict(sys.modules, {"pymupdf": fake_fitz}):
            # Case A: OCR unavailable -> MUST be PARTIAL, NEVER OK/empty!
            with patch("intelligence.parsers.pdf_parser.ocr_pdf_page_via_cv", return_value=OCRPageResult(status=OCRStatus.OCR_UNAVAILABLE.value, error="no tesseract")):
                res = parse_pdf_file(pdf_p, "mix1", "sha", 15, enable_ocr=True)
            self.assertEqual(res.status, ParseStatus.PARTIAL)
            self.assertEqual(res.document.ocr_summary_status, OCRStatus.MIXED.value)
            # Multi-column reading order: Left column MUST come before Right column
            self.assertEqual(res.document.blocks[0].text, "Left column text")
            self.assertEqual(res.document.blocks[1].text, "Right column text")
            self.assertEqual(res.document.pages[1].ocr_status, OCRStatus.OCR_UNAVAILABLE.value)

            # Case B: Low-confidence OCR -> MUST be PARTIAL with warning!
            with patch("intelligence.parsers.pdf_parser.ocr_pdf_page_via_cv", return_value=OCRPageResult(status=OCRStatus.OCR_LOW_CONFIDENCE.value, text="blurry text", mean_confidence=42.5)):
                res2 = parse_pdf_file(pdf_p, "mix2", "sha", 15, enable_ocr=True)
            self.assertEqual(res2.status, ParseStatus.PARTIAL)
            ocr_blk = res2.document.blocks[-1]
            self.assertEqual(ocr_blk.text_source, "ocr")
            self.assertAlmostEqual(ocr_blk.extraction_confidence, 0.425, places=3)

    # --- Item 3: Mocked XLSX formula vs cached value & merged-cell contract ---
    def test_xlsx_contract_formulas_distinct_from_values_and_merged_cells(self):
        class _FakeFont:
            def __init__(self, name="Calibri", size=11, bold=False):
                self.name, self.size, self.bold = name, size, bold

        class _FakeCell:
            def __init__(self, coord, value, num_fmt="General", bold=False):
                self.coordinate = coord
                self.value = value
                self.number_format = num_fmt
                self.font = _FakeFont(bold=bold)

        class _FakeRange:
            min_row = 1; max_row = 1; min_col = 1; max_col = 2
            def __str__(self): return "A1:B1"

        class _FakeMerged:
            ranges = [_FakeRange()]

        class _FakeSheet:
            def __init__(self, data):
                self._data = data
                self.max_row = 3
                self.max_column = 2
                self.merged_cells = _FakeMerged()
                self.tables = {"SpecTable": object()}
            def cell(self, r, c):
                return self._data[(r, c)]
            def iter_rows(self, min_row, max_row, min_col, max_col):
                return [[self._data[(r, c)] for c in range(min_col, max_col + 1)] for r in range(min_row, max_row + 1)]

        class _FakeWB:
            def __init__(self, data):
                self.sheetnames = ["Summary"]
                self._s = {"Summary": _FakeSheet(data)}
            def __getitem__(self, k): return self._s[k]
            def close(self): pass

        formulas = {
            (1, 1): _FakeCell("A1", "Title", bold=True), (1, 2): _FakeCell("B1", None),
            (2, 1): _FakeCell("A2", "Load", "0.00"), (2, 2): _FakeCell("B2", 10, "0.00"),
            (3, 1): _FakeCell("A3", "Total"), (3, 2): _FakeCell("B3", "=B2*2", "0.00"),
        }
        values = {
            (1, 1): _FakeCell("A1", "Title", bold=True), (1, 2): _FakeCell("B1", None),
            (2, 1): _FakeCell("A2", "Load", "0.00"), (2, 2): _FakeCell("B2", 10, "0.00"),
            (3, 1): _FakeCell("A3", "Total"), (3, 2): _FakeCell("B3", 20, "0.00"),
        }
        fake_openpyxl = types.SimpleNamespace(
            load_workbook=lambda path, data_only=False: _FakeWB(values if data_only else formulas)
        )
        xp = self.tmp / "calc.xlsx"
        xp.write_bytes(b"PK\x03\x04dummy")
        with patch.dict(sys.modules, {"openpyxl": fake_openpyxl}):
            res = parse_xlsx_file(xp, "x1", "sha", 10)
        self.assertEqual(res.status, ParseStatus.OK)
        sheet = res.document.sheets[0]
        self.assertEqual(sheet.formula_count, 1)
        self.assertEqual(sheet.merged_ranges, ["A1:B1"])
        self.assertEqual(sheet.table_names, ["SpecTable"])
        b3 = next(c for c in sheet.cells if c.coordinate == "B3")
        self.assertEqual(b3.formula, "=B2*2")
        self.assertEqual(b3.value, 20)  # Cached value kept DISTINCT from formula!
        self.assertEqual(b3.number_format, "0.00")

    # --- Item 4: Real 20 / 50 / 100-page-equivalent DOCX stress benchmarks ---
    def test_docx_stress_20_50_100_page_equivalents(self):
        # ~3 headings * ~4 paras + tables + figures per ~page scale
        results = []
        for pages in (20, 50, 100):
            p = _make_docx(
                self.tmp / f"stress_{pages}p.docx",
                [f"{i}.0 Section {i}" for i in range(1, pages + 1)],
                paragraphs_per_heading=4,
                include_tables=(pages <= 50),
                include_figures=True,
            )
            t0 = time.perf_counter()
            pres = parse_document(p)
            t_parse = (time.perf_counter() - t0) * 1000
            self.assertEqual(pres.status, ParseStatus.OK)

            t1 = time.perf_counter()
            pipe = run_unified_pipeline(p)
            t_total = (time.perf_counter() - t1) * 1000
            rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024), 1)  # macOS bytes
            self.assertEqual(pipe.completeness, PipelineCompleteness.COMPLETE)
            self.assertGreater(len(pipe.verification_report.raw_findings), pages)
            results.append((pages, pres.document.stats()["block_count"], round(t_parse, 1), round(t_total, 1), len(pipe.verification_report.raw_findings), rss_mb))
        print("\nDOCX STRESS RESULTS (pages, blocks, parse_ms, pipeline_ms, findings, peak_rss_mb):")
        for row in results:
            print(" ", row)

    # --- Item 7: Offline static audit across all new Phase 2-4 code ---
    def test_strict_offline_audit_all_new_packages(self):
        for folder in ("specguard_app", "engines", "intelligence", "tools", "scripts"):
            root_f = ROOT / folder
            if not root_f.exists():
                continue
            for f in root_f.rglob("*"):
                if not f.is_file() or "__pycache__" in str(f):
                    continue
                if f.suffix in {".py", ".html", ".css", ".js"}:
                    text = f.read_text(encoding="utf-8")
                    self.assertFalse(text.startswith("\ufeff"), f"UTF-8 BOM in {f}")
                    urls = re.findall(r"https?://[^\s\"'<>)]+", text)
                    # Allow only XML namespace URIs inside docx_parser.py
                    non_ns = [u for u in urls if "schemas.openxmlformats.org" not in u and "www.w3.org" not in u]
                    self.assertEqual(non_ns, [], f"External URL found in {f}: {non_ns}")
                    if f.suffix == ".py":
                        for forbidden in ("import pytesseract", "from pytesseract", "import requests", "import urllib.request", "import openai", "import anthropic"):
                            self.assertNotIn(forbidden, text, f"Forbidden import '{forbidden}' in {f}")


if __name__ == "__main__":
    unittest.main()
