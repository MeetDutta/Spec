"""Deep python-docx + XML parser preserving run-level formatting, tables,
nested tables, headers/footers, captions, numbering, images, and style drift."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from intelligence.document_model import (
    ExtractionWarning,
    ParseResult,
    ParseStatus,
    UnifiedBlock,
    UnifiedCell,
    UnifiedDocument,
    UnifiedEquation,
    UnifiedFigure,
    UnifiedRun,
    UnifiedTable,
)

_CAPTION_RE = re.compile(r"^\s*(Figure|Fig\.?|Table)\s+(\d+(?:\.\d+)*)\s*[:.\-–—]?\s*(.*)$", re.I)
_EQ_RE = re.compile(r"\((\d+(?:\.\d+)*)\)\s*$")
_WP_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _pt_from_length(val) -> Optional[float]:
    if val is None:
        return None
    try:
        return round(float(val.pt), 2)
    except Exception:
        return None


def _color_hex(font) -> Optional[str]:
    try:
        if font and font.color and font.color.rgb:
            return str(font.color.rgb)
    except Exception:
        pass
    return None


def parse_docx_file(path: Path, document_id: str, sha256: str, size_bytes: int) -> ParseResult:
    try:
        from docx import Document
    except ImportError:
        return ParseResult(
            status=ParseStatus.ERROR,
            error_type="MissingDependency",
            error_message="python-docx is required to parse .docx files.",
            missing_dependencies=["python-docx"],
        )

    warnings: List[ExtractionWarning] = []
    try:
        doc = Document(str(path))
    except Exception as exc:
        return ParseResult(
            status=ParseStatus.ERROR,
            error_type=type(exc).__name__,
            error_message=f"Failed to open DOCX: {exc}",
        )

    # Extract section geometry (page size & margins)
    page_meta: Dict[str, object] = {}
    headers_text: List[str] = []
    footers_text: List[str] = []
    if doc.sections:
        sec = doc.sections[0]
        page_meta = {
            "page_width_pt": _pt_from_length(sec.page_width),
            "page_height_pt": _pt_from_length(sec.page_height),
            "margins_pt": {
                "top": _pt_from_length(sec.top_margin),
                "bottom": _pt_from_length(sec.bottom_margin),
                "left": _pt_from_length(sec.left_margin),
                "right": _pt_from_length(sec.right_margin),
            },
            "orientation": "landscape" if getattr(sec, "orientation", 0) == 1 else "portrait",
        }
        for s_idx, s in enumerate(doc.sections, start=1):
            for hp in s.header.paragraphs:
                if hp.text.strip():
                    headers_text.append(hp.text.strip())
            for fp in s.footer.paragraphs:
                if fp.text.strip():
                    footers_text.append(fp.text.strip())

    blocks: List[UnifiedBlock] = []
    headings: List[str] = []
    tables: List[UnifiedTable] = []
    figures: List[UnifiedFigure] = []
    equations: List[UnifiedEquation] = []
    font_families: Counter = Counter()
    font_sizes: Counter = Counter()
    order = 0

    # Paragraphs with full run-level formatting
    for p_idx, p in enumerate(doc.paragraphs, start=1):
        raw_text = p.text or ""
        stripped = raw_text.strip()

        # Detect embedded images inside XML drawing/blip nodes
        try:
            blips = p._p.findall(f".//{{{_R_NS}}}embed")
        except Exception:
            blips = []
        # Check attributes with r:embed via XML namespaces safely
        xml_str = ""
        try:
            xml_str = p._p.xml or ""
        except Exception:
            pass
        embed_ids = re.findall(r'r:embed="([^"]+)"', xml_str)
        for rid in embed_ids:
            target = None
            try:
                rel = doc.part.rels.get(rid)
                target = str(rel.target_ref) if rel else None
            except Exception:
                pass
            figures.append(UnifiedFigure(
                figure_id=f"DOCX-IMG-{len(figures) + 1}",
                figure_type="image",
                source_location=f"Paragraph {p_idx} (rel:{rid})",
                image_ref=target or rid,
            ))

        if not stripped:
            continue

        style_name = p.style.name if p.style is not None else None
        h_level = None
        if style_name and "heading" in style_name.lower():
            m_lvl = re.search(r"(\d+)", style_name)
            h_level = int(m_lvl.group(1)) if m_lvl else 1

        runs: List[UnifiedRun] = []
        run_fonts: List[str] = []
        run_sizes: List[float] = []
        for r in p.runs:
            fname = r.font.name if r.font else None
            fsize = _pt_from_length(r.font.size) if r.font else None
            if fname:
                run_fonts.append(fname)
                font_families[fname] += 1
            if fsize is not None:
                run_sizes.append(fsize)
                font_sizes[fsize] += 1
            runs.append(UnifiedRun(
                text=r.text or "",
                font_name=fname,
                font_size_pt=fsize,
                bold=r.bold,
                italic=r.italic,
                underline=bool(r.underline) if r.underline is not None else None,
                color_hex=_color_hex(r.font),
            ))

        # Check hyperlink elements in XML
        if "w:hyperlink" in xml_str:
            for h_rid in re.findall(r'w:hyperlink[^>]*r:id="([^"]+)"', xml_str):
                rel = doc.part.rels.get(h_rid)
                target = str(rel.target_ref) if rel else h_rid
                runs.append(UnifiedRun(text="", is_hyperlink=True, hyperlink_target=target))

        has_numbering = "w:numPr" in xml_str
        pf = p.paragraph_format
        avg_size = round(sum(run_sizes) / len(run_sizes), 2) if run_sizes else None
        dom_font = Counter(run_fonts).most_common(1)[0][0] if run_fonts else None

        kind = "paragraph"
        if h_level is not None:
            kind = "heading"
            headings.append(stripped)
        elif _CAPTION_RE.match(stripped):
            kind = "caption"
            mc = _CAPTION_RE.match(stripped)
            if mc and mc.group(1).lower().startswith("fig"):
                figures.append(UnifiedFigure(
                    figure_id=f"DOCX-FIG-{len(figures) + 1}",
                    caption=stripped,
                    label=f"{mc.group(1)} {mc.group(2)}",
                    figure_type="caption_reference",
                    source_location=f"Paragraph {p_idx}",
                ))
        elif _EQ_RE.search(stripped) and any(sym in stripped for sym in ("=", "∑", "∫", "√", "Δ")):
            me = _EQ_RE.search(stripped)
            equations.append(UnifiedEquation(
                equation_id=f"DOCX-EQ-{len(equations) + 1}",
                text=stripped,
                label=f"({me.group(1)})" if me else None,
                source_location=f"Paragraph {p_idx}",
            ))

        blocks.append(UnifiedBlock(
            block_id=f"B{order + 1}",
            kind=kind,
            text=stripped,
            raw_text=raw_text,
            location=f"Story/Para {p_idx}",
            reading_order=order,
            heading_level=h_level,
            style_name=style_name,
            font_name=dom_font,
            font_size_pt=avg_size,
            alignment=str(p.alignment) if p.alignment is not None else None,
            space_before_pt=_pt_from_length(pf.space_before) if pf else None,
            space_after_pt=_pt_from_length(pf.space_after) if pf else None,
            line_spacing=float(pf.line_spacing) if (pf and isinstance(pf.line_spacing, (int, float))) else None,
            indent_left_pt=_pt_from_length(pf.left_indent) if pf else None,
            runs=runs,
            meta={
                "kind": "para",
                "para_index": p_idx,
                "style_name": style_name,
                "has_numbering": has_numbering,
                "run_count": len(runs),
            },
        ))
        order += 1

    # Tables (including nested table metadata)
    columns: List[str] = []
    for t_idx, tbl in enumerate(doc.tables, start=1):
        expected_cols = len(tbl.columns)
        t_rows: List[List[str]] = []
        t_cells: List[UnifiedCell] = []
        for r_idx, row in enumerate(tbl.rows, start=1):
            row_vals: List[str] = []
            for c_idx, cell in enumerate(row.cells, start=1):
                ctext = cell.text.strip()
                row_vals.append(ctext)
                nested_info = []
                for nt_idx, nt in enumerate(cell.tables, start=1):
                    nested_info.append({
                        "nested_table_index": nt_idx,
                        "rows": len(nt.rows),
                        "cols": len(nt.columns),
                        "preview": [[nc.text.strip() for nc in nr.cells] for nr in nt.rows[:3]],
                    })
                t_cells.append(UnifiedCell(
                    row=r_idx,
                    col=c_idx,
                    value=ctext,
                    nested_tables=nested_info,
                ))
            t_rows.append(row_vals)
            if r_idx == 1:
                columns.extend([v for v in row_vals if v])
            row_joined = " | ".join(row_vals)
            if row_joined.strip(" |"):
                blocks.append(UnifiedBlock(
                    block_id=f"B{order + 1}",
                    kind="table_row",
                    text=row_joined,
                    raw_text=row_joined,
                    location=f"Grid T{t_idx} R{r_idx}",
                    reading_order=order,
                    meta={"kind": "table", "t": t_idx, "r": r_idx, "cols": len(row_vals), "expected_cols": expected_cols},
                ))
                order += 1
        tables.append(UnifiedTable(
            table_id=f"DOCX-T{t_idx}",
            rows=t_rows,
            cells=t_cells,
            headers=t_rows[0] if t_rows else [],
            source_location=f"Table {t_idx}",
            row_count=len(t_rows),
            col_count=expected_cols,
        ))

    if len(font_families) > 2:
        warnings.append(ExtractionWarning(
            "docx_multiple_fonts",
            f"Multiple font families detected across runs: {dict(font_families.most_common(5))}",
            severity="info",
        ))
    if not blocks:
        return ParseResult(status=ParseStatus.EMPTY, warnings=warnings)

    # Note: legacy DOCX pagination is uncertain without LibreOffice headless rendering
    warnings.append(ExtractionWarning(
        "docx_pagination_uncertain",
        "DOCX native XML does not store definitive rendered page breaks; page numbers require LibreOffice rendering.",
        severity="info",
    ))

    # Optional bridge to existing SpecGuard DocumentModel when available
    legacy_model = None
    try:
        from specguard.core.docx_extractor import DocxExtractor
        legacy_model = DocxExtractor.extract_docx(str(path))
    except Exception:
        pass

    udoc = UnifiedDocument(
        document_id=document_id,
        filename=path.name,
        file_path=str(path),
        format="docx",
        sha256=sha256,
        size_bytes=size_bytes,
        extraction_method="python_docx_xml_runs",
        extraction_confidence=0.95,
        ocr_summary_status="NOT_NEEDED",
        blocks=blocks,
        tables=tables,
        figures=figures,
        equations=equations,
        headers=list(dict.fromkeys(headers_text)),
        footers=list(dict.fromkeys(footers_text)),
        headings=headings,
        columns=list(dict.fromkeys(columns)),
        metadata={
            **page_meta,
            "dominant_font": font_families.most_common(1)[0][0] if font_families else None,
            "dominant_font_size_pt": font_sizes.most_common(1)[0][0] if font_sizes else None,
            "font_family_counts": dict(font_families),
            "font_size_counts": {str(k): v for k, v in font_sizes.items()},
        },
        warnings=warnings,
        legacy_document_model=legacy_model,
    )
    return ParseResult(status=ParseStatus.OK, document=udoc, warnings=warnings)
