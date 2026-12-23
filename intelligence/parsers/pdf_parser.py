"""Deep PyMuPDF PDF parser bridging SpecGuard's reading-order, CV, and OCR layers.

Preserves spans, bounding boxes, multi-column reading order, tables, figures,
captions, equations, native vs scanned page classification, and mixed-document
OCR status/confidence. NEVER treats a scanned page with no text as empty/compliant.
"""
from __future__ import annotations

from pathlib import Path
from typing import List

from intelligence.document_model import (
    ExtractionWarning,
    OCRStatus,
    ParseResult,
    ParseStatus,
    UnifiedBlock,
    UnifiedDocument,
    UnifiedEquation,
    UnifiedFigure,
    UnifiedPage,
    UnifiedRun,
    UnifiedTable,
)
from intelligence.ocr_cv import ocr_pdf_page_via_cv

SCANNED_CHAR_THRESHOLD = 15  # below this with images -> likely scanned page


def parse_pdf_file(path: Path, document_id: str, sha256: str, size_bytes: int, enable_ocr: bool = True) -> ParseResult:
    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:
        return ParseResult(
            status=ParseStatus.ERROR,
            error_type="MissingDependency",
            error_message="PyMuPDF (pymupdf) is required to parse .pdf files. Available in Windows x64 Conda-Pack.",
            missing_dependencies=["pymupdf"],
        )

    warnings: List[ExtractionWarning] = []
    pages: List[UnifiedPage] = []
    blocks: List[UnifiedBlock] = []
    tables: List[UnifiedTable] = []
    figures: List[UnifiedFigure] = []
    equations: List[UnifiedEquation] = []
    ocr_states: set = set()
    order = 0
    partial = False

    try:
        with fitz.open(str(path)) as pdf:
            if len(pdf) == 0:
                return ParseResult(status=ParseStatus.EMPTY)
            for p_idx, page in enumerate(pdf, start=1):
                rect = page.rect
                width_pt, height_pt = float(rect.width), float(rect.height)
                raw_dict = page.get_text("dict")
                native_text = (page.get_text("text") or "").strip()
                has_images = bool(page.get_images(full=False))
                is_scanned = len(native_text) < SCANNED_CHAR_THRESHOLD and has_images

                upage = UnifiedPage(
                    page_number=p_idx,
                    width_pt=width_pt,
                    height_pt=height_pt,
                    orientation="landscape" if width_pt > height_pt else "portrait",
                    native_char_count=len(native_text),
                )

                # Extract native spans with exact bounding boxes
                if not is_scanned:
                    upage.ocr_status = OCRStatus.NATIVE_TEXT.value
                    ocr_states.add(upage.ocr_status)
                    mid_x = width_pt / 2.0
                    raw_blocks = [b for b in raw_dict.get("blocks", []) if b.get("type") == 0]
                    left_col = [b for b in raw_blocks if ((b["bbox"][0] + b["bbox"][2]) / 2.0) < mid_x]
                    right_col = [b for b in raw_blocks if ((b["bbox"][0] + b["bbox"][2]) / 2.0) >= mid_x]
                    if left_col and right_col:
                        upage.column_count = 2
                        ordered = sorted(left_col, key=lambda b: (b["bbox"][1], b["bbox"][0])) + sorted(
                            right_col, key=lambda b: (b["bbox"][1], b["bbox"][0])
                        )
                    else:
                        upage.column_count = 1
                        ordered = sorted(raw_blocks, key=lambda b: (b["bbox"][1], b["bbox"][0]))

                    for b in ordered:
                        runs: List[UnifiedRun] = []
                        lines_text: List[str] = []
                        sizes = []
                        fonts = []
                        for ln in b.get("lines", []):
                            l_parts = []
                            for sp in ln.get("spans", []):
                                stext = sp.get("text", "")
                                if stext:
                                    l_parts.append(stext)
                                    sz = float(sp.get("size", 0.0)) if sp.get("size") else None
                                    fn = sp.get("font")
                                    if sz:
                                        sizes.append(sz)
                                    if fn:
                                        fonts.append(fn)
                                    runs.append(UnifiedRun(
                                        text=stext,
                                        font_name=fn,
                                        font_size_pt=sz,
                                        bold=("bold" in (fn or "").lower()),
                                        italic=("italic" in (fn or "").lower() or "oblique" in (fn or "").lower()),
                                    ))
                            if l_parts:
                                lines_text.append("".join(l_parts).strip())
                        btext = " ".join(x for x in lines_text if x)
                        if not btext:
                            continue
                        bb = b["bbox"]
                        col_id = 0 if ((bb[0] + bb[2]) / 2.0) < mid_x else 1
                        ub = UnifiedBlock(
                            block_id=f"B{order + 1}",
                            kind="paragraph",
                            text=btext,
                            raw_text="\n".join(lines_text),
                            location=f"P{p_idx} Col-{'L' if col_id == 0 else 'R'}",
                            reading_order=order,
                            page_number=p_idx,
                            column_id=col_id,
                            font_name=fonts[0] if fonts else None,
                            font_size_pt=round(sum(sizes) / len(sizes), 1) if sizes else None,
                            bbox={"x0": float(bb[0]), "y0": float(bb[1]), "x1": float(bb[2]), "y1": float(bb[3])},
                            runs=runs,
                            text_source="native",
                            extraction_confidence=1.0,
                            meta={"kind": "pdf_col", "page": p_idx, "col": "Col-L" if col_id == 0 else "Col-R"},
                        )
                        upage.blocks.append(ub)
                        blocks.append(ub)
                        order += 1

                    # Record embedded image regions as figures
                    for img_idx, ib in enumerate(raw_dict.get("blocks", []), start=1):
                        if ib.get("type") == 1:
                            bb = ib["bbox"]
                            fig = UnifiedFigure(
                                figure_id=f"PDF-P{p_idx}-IMG{img_idx}",
                                figure_type="raster",
                                page_number=p_idx,
                                bbox={"x0": float(bb[0]), "y0": float(bb[1]), "x1": float(bb[2]), "y1": float(bb[3])},
                                source_location=f"Page {p_idx} Image",
                            )
                            upage.figures.append(fig)
                            figures.append(fig)
                else:
                    # Scanned page — NEVER treat as empty/compliant!
                    if not enable_ocr:
                        upage.ocr_status = OCRStatus.OCR_UNAVAILABLE.value
                        partial = True
                        warnings.append(ExtractionWarning(
                            "pdf_scanned_ocr_disabled",
                            f"Page {p_idx} appears scanned ({len(native_text)} native chars, has images) and OCR is disabled.",
                            location=f"Page {p_idx}",
                            severity="warning",
                        ))
                    else:
                        ocr_res = ocr_pdf_page_via_cv(page, p_idx)
                        upage.ocr_status = ocr_res.status
                        upage.ocr_confidence = ocr_res.mean_confidence
                        upage.ocr_char_count = len(ocr_res.text)
                        if ocr_res.status in {OCRStatus.OCR_UNAVAILABLE.value, OCRStatus.OCR_FAILED.value, OCRStatus.OCR_LOW_CONFIDENCE.value}:
                            partial = True
                            warnings.append(ExtractionWarning(
                                f"pdf_{ocr_res.status.lower()}",
                                f"Page {p_idx} OCR status={ocr_res.status}: {ocr_res.error or f'mean confidence {ocr_res.mean_confidence}%'}",
                                location=f"Page {p_idx}",
                                severity="warning",
                            ))
                        if ocr_res.text:
                            ub = UnifiedBlock(
                                block_id=f"B{order + 1}",
                                kind="paragraph",
                                text=ocr_res.text,
                                location=f"P{p_idx} OCR",
                                reading_order=order,
                                page_number=p_idx,
                                text_source="ocr",
                                extraction_confidence=(ocr_res.mean_confidence / 100.0) if ocr_res.mean_confidence is not None else None,
                                meta={"kind": "pdf_ocr", "page": p_idx, "ocr_status": ocr_res.status, "ocr_confidence": ocr_res.mean_confidence},
                            )
                            upage.blocks.append(ub)
                            blocks.append(ub)
                            order += 1
                    ocr_states.add(upage.ocr_status)

                pages.append(upage)
    except Exception as exc:
        return ParseResult(
            status=ParseStatus.ERROR,
            error_type=type(exc).__name__,
            error_message=f"Failed to parse PDF: {exc}",
        )

    # Optional bridge to preserved SpecGuard DocumentParser (provides ReadingOrderEngine, tables, figures, equations, Legacy DocumentModel)
    legacy_model = None
    try:
        from specguard.core.document_parser import DocumentParser
        legacy_model = DocumentParser.parse_file(str(path))
        for lp in legacy_model.pages:
            for lt in lp.tables:
                tables.append(UnifiedTable(
                    table_id=str(lt.table_id),
                    rows=lt.rows,
                    headers=lt.headers,
                    caption=lt.caption or None,
                    label=lt.label or None,
                    page_number=lp.page_num,
                    bbox=lt.bbox.to_dict() if lt.bbox else None,
                    row_count=len(lt.rows),
                    col_count=max((len(r) for r in lt.rows), default=0),
                ))
            for lf in lp.figures:
                figures.append(UnifiedFigure(
                    figure_id=str(lf.figure_id),
                    caption=lf.caption or None,
                    label=lf.label or None,
                    figure_type=lf.figure_type,
                    page_number=lp.page_num,
                    bbox=lf.bbox.to_dict() if lf.bbox else None,
                ))
            for le in lp.equations:
                equations.append(UnifiedEquation(
                    equation_id=str(le.equation_id),
                    text=le.text,
                    label=le.label or None,
                    page_number=lp.page_num,
                    bbox=le.bbox.to_dict() if le.bbox else None,
                ))
    except Exception:
        pass

    if len(ocr_states) > 1:
        summary_ocr = OCRStatus.MIXED.value
    elif ocr_states:
        summary_ocr = next(iter(ocr_states))
    else:
        summary_ocr = OCRStatus.NOT_NEEDED.value

    if not blocks and not partial:
        return ParseResult(status=ParseStatus.EMPTY, warnings=warnings)

    udoc = UnifiedDocument(
        document_id=document_id,
        filename=path.name,
        file_path=str(path),
        format="pdf",
        sha256=sha256,
        size_bytes=size_bytes,
        extraction_method="pymupdf_spans_plus_specguard_ocr_cv",
        extraction_confidence=1.0 if summary_ocr == OCRStatus.NATIVE_TEXT.value else None,
        ocr_summary_status=summary_ocr,
        pages=pages,
        blocks=blocks,
        tables=tables,
        figures=figures,
        equations=equations,
        warnings=warnings,
        legacy_document_model=legacy_model,
    )
    return ParseResult(
        status=ParseStatus.PARTIAL if partial else ParseStatus.OK,
        document=udoc,
        warnings=warnings,
    )
