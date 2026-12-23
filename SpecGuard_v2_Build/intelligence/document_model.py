"""Unified structured document model for SpecGuard Phase 4.

Preserves pages, sheets, sections, paragraphs, run-level formatting, tables,
rows, cells, formulas vs values, figures, captions, equations, headers/footers,
spans, bounding boxes, reading order, OCR status/confidence, and warnings across
all 7 supported formats: PDF, DOCX, XLSX, CSV, TXT, Markdown, JSON.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from engines.schemas import DocBlockView, EngineInput


class ParseStatus(str, Enum):
    OK = "OK"
    PARTIAL = "PARTIAL"          # Parsed with warnings or unavailable optional OCR/subsystem
    EMPTY = "EMPTY"              # Valid file format, zero extractable content
    UNSUPPORTED = "UNSUPPORTED"  # Unsupported or mismatched extension/format
    ERROR = "ERROR"              # Corrupt/malformed file or missing required parser library


class OCRStatus(str, Enum):
    NOT_NEEDED = "NOT_NEEDED"            # Digital/native text format or page
    NATIVE_TEXT = "NATIVE_TEXT"          # PDF page with native vector text
    OCR_APPLIED = "OCR_APPLIED"          # Scanned page extracted via bundled Tesseract CLI
    OCR_LOW_CONFIDENCE = "OCR_LOW_CONFIDENCE"  # OCR succeeded below confidence threshold
    OCR_UNAVAILABLE = "OCR_UNAVAILABLE"  # Scanned page detected but Tesseract/OpenCV unavailable
    OCR_FAILED = "OCR_FAILED"            # Scanned page detected and OCR execution errored
    MIXED = "MIXED"                      # Document/page combines native text and scanned OCR content


class ComplianceClass(str, Enum):
    MANDATORY = "MANDATORY"
    RECOMMENDED = "RECOMMENDED"
    OPTIONAL = "OPTIONAL"
    SIMILARITY = "SIMILARITY"


class PipelineCompleteness(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


@dataclass
class ExtractionWarning:
    code: str
    message: str
    location: Optional[str] = None
    severity: str = "warning"  # info | warning | error


@dataclass
class UnifiedRun:
    text: str
    font_name: Optional[str] = None
    font_size_pt: Optional[float] = None
    bold: Optional[bool] = None
    italic: Optional[bool] = None
    underline: Optional[bool] = None
    color_hex: Optional[str] = None
    is_hyperlink: bool = False
    hyperlink_target: Optional[str] = None


@dataclass
class UnifiedCell:
    row: int
    col: int
    coordinate: Optional[str] = None  # e.g. "B3" for XLSX
    value: Any = None                 # Displayed/cached value
    formula: Optional[str] = None     # Distinct Excel formula string (e.g. "=SUM(A1:A5)")
    number_format: Optional[str] = None
    font_name: Optional[str] = None
    font_size_pt: Optional[float] = None
    bold: Optional[bool] = None
    is_merged: bool = False
    nested_tables: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class UnifiedTable:
    table_id: str
    rows: List[List[str]] = field(default_factory=list)
    cells: List[UnifiedCell] = field(default_factory=list)
    headers: List[str] = field(default_factory=list)
    caption: Optional[str] = None
    label: Optional[str] = None
    page_number: Optional[int] = None
    sheet_name: Optional[str] = None
    bbox: Optional[Dict[str, float]] = None
    source_location: Optional[str] = None
    merged_ranges: List[str] = field(default_factory=list)
    row_count: int = 0
    col_count: int = 0


@dataclass
class UnifiedFigure:
    figure_id: str
    caption: Optional[str] = None
    label: Optional[str] = None
    figure_type: str = "image"  # image | vector | diagram | chart
    page_number: Optional[int] = None
    bbox: Optional[Dict[str, float]] = None
    source_location: Optional[str] = None
    image_ref: Optional[str] = None


@dataclass
class UnifiedEquation:
    equation_id: str
    text: str
    label: Optional[str] = None
    page_number: Optional[int] = None
    bbox: Optional[Dict[str, float]] = None
    source_location: Optional[str] = None


@dataclass
class UnifiedBlock:
    block_id: str
    kind: str  # heading | paragraph | list_item | code | table_row | cell | json_value | header | footer | caption
    text: str
    raw_text: Optional[str] = None
    location: str = ""
    reading_order: int = 0
    page_number: Optional[int] = None
    sheet_name: Optional[str] = None
    section_path: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    heading_level: Optional[int] = None
    style_name: Optional[str] = None
    font_name: Optional[str] = None
    font_size_pt: Optional[float] = None
    alignment: Optional[str] = None
    space_before_pt: Optional[float] = None
    space_after_pt: Optional[float] = None
    line_spacing: Optional[float] = None
    indent_left_pt: Optional[float] = None
    bbox: Optional[Dict[str, float]] = None
    column_id: Optional[int] = None
    runs: List[UnifiedRun] = field(default_factory=list)
    text_source: str = "native"  # "native" | "ocr"
    extraction_confidence: Optional[float] = None
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class UnifiedPage:
    page_number: int
    width_pt: Optional[float] = None
    height_pt: Optional[float] = None
    margins_pt: Optional[Dict[str, float]] = None
    orientation: Optional[str] = None
    ocr_status: str = OCRStatus.NOT_NEEDED.value
    ocr_confidence: Optional[float] = None
    native_char_count: int = 0
    ocr_char_count: int = 0
    column_count: int = 1
    headers: List[str] = field(default_factory=list)
    footers: List[str] = field(default_factory=list)
    blocks: List[UnifiedBlock] = field(default_factory=list)
    tables: List[UnifiedTable] = field(default_factory=list)
    figures: List[UnifiedFigure] = field(default_factory=list)
    equations: List[UnifiedEquation] = field(default_factory=list)


@dataclass
class UnifiedSheet:
    name: str
    max_row: int = 0
    max_col: int = 0
    headers: List[str] = field(default_factory=list)
    merged_ranges: List[str] = field(default_factory=list)
    table_names: List[str] = field(default_factory=list)
    formula_count: int = 0
    cells: List[UnifiedCell] = field(default_factory=list)


@dataclass
class UnifiedDocument:
    document_id: str
    filename: str
    file_path: str
    format: str  # pdf | docx | xlsx | csv | txt | md | json
    sha256: str
    size_bytes: int
    extraction_method: str
    extraction_confidence: Optional[float] = None
    ocr_summary_status: str = OCRStatus.NOT_NEEDED.value
    pages: List[UnifiedPage] = field(default_factory=list)
    sheets: List[UnifiedSheet] = field(default_factory=list)
    blocks: List[UnifiedBlock] = field(default_factory=list)
    tables: List[UnifiedTable] = field(default_factory=list)
    figures: List[UnifiedFigure] = field(default_factory=list)
    equations: List[UnifiedEquation] = field(default_factory=list)
    headers: List[str] = field(default_factory=list)
    footers: List[str] = field(default_factory=list)
    headings: List[str] = field(default_factory=list)
    columns: List[str] = field(default_factory=list)
    json_keys: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    warnings: List[ExtractionWarning] = field(default_factory=list)
    legacy_document_model: Optional[Any] = None  # specguard.core.models.DocumentModel when available

    def to_doc_blocks(self) -> List[DocBlockView]:
        """Project structured blocks into Phase 3 DocBlockView without discarding metadata."""
        out: List[DocBlockView] = []
        for b in self.blocks:
            meta: Dict[str, Any] = dict(b.meta)
            meta.setdefault("kind", b.kind)
            if b.page_number is not None:
                meta["page"] = b.page_number
            if b.bbox is not None:
                meta["bbox"] = [b.bbox["x0"], b.bbox["y0"], b.bbox["x1"], b.bbox["y1"]]
            if b.font_size_pt is not None:
                meta["font_size"] = b.font_size_pt
            if b.font_name is not None:
                meta["font_name"] = b.font_name
            if b.raw_text is not None:
                meta["raw_text"] = b.raw_text
            if b.sheet_name is not None:
                meta["sheet"] = b.sheet_name
            if b.line_start is not None:
                meta["start_line"] = b.line_start
            meta["text_source"] = b.text_source
            if b.extraction_confidence is not None:
                meta["extraction_confidence"] = b.extraction_confidence
            out.append(DocBlockView(
                block_id=b.block_id,
                location=b.location,
                text=b.text,
                meta=meta,
            ))
        return out

    def to_engine_input(
        self,
        template_profile: Optional[Dict[str, Any]] = None,
        domain: Optional[str] = None,
        include_demo_rules: bool = False,
        enabled_engines: Optional[set] = None,
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> EngineInput:
        ctx = dict(extra_context or {})
        ctx["extraction_method"] = self.extraction_method
        ctx["ocr_summary_status"] = self.ocr_summary_status
        ctx["parse_warnings"] = [asdict(w) for w in self.warnings]
        return EngineInput(
            document_id=self.document_id,
            doc_type=self.format,
            filename=self.filename,
            blocks=self.to_doc_blocks(),
            document_model=self.legacy_document_model,
            template_profile=template_profile,
            domain=domain,
            context=ctx,
            include_demo_rules=include_demo_rules,
            enabled_engines=enabled_engines,
        )

    def stats(self) -> Dict[str, Any]:
        full_text = "\n".join(b.text for b in self.blocks)
        words = full_text.split()
        return {
            "format": self.format,
            "page_count": len(self.pages),
            "sheet_count": len(self.sheets),
            "block_count": len(self.blocks),
            "table_count": len(self.tables),
            "figure_count": len(self.figures),
            "equation_count": len(self.equations),
            "heading_count": len(self.headings),
            "word_count": len(words),
            "char_count": len(full_text),
            "warning_count": len(self.warnings),
            "ocr_summary_status": self.ocr_summary_status,
        }


@dataclass
class ParseResult:
    status: ParseStatus
    document: Optional[UnifiedDocument] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    warnings: List[ExtractionWarning] = field(default_factory=list)
    duration_ms: float = 0.0
    missing_dependencies: List[str] = field(default_factory=list)
