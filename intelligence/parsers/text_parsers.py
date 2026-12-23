"""Structured parsers for CSV, TXT, Markdown, and JSON (no fake PDF coordinates)."""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, List

from intelligence.document_model import (
    ExtractionWarning,
    ParseResult,
    ParseStatus,
    UnifiedBlock,
    UnifiedCell,
    UnifiedDocument,
    UnifiedFigure,
    UnifiedTable,
)

_CAPTION_RE = re.compile(r"^\s*(Figure|Fig\.?|Table)\s+(\d+(?:\.\d+)*)\s*[:.\-–—]?\s*(.*)$", re.I)
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_NUM_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+([A-Z][^\n]{1,120})$")


def parse_csv_file(path: Path, document_id: str, sha256: str, size_bytes: int) -> ParseResult:
    if size_bytes == 0:
        return ParseResult(status=ParseStatus.EMPTY)
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    if not raw.strip():
        return ParseResult(status=ParseStatus.EMPTY)

    warnings: List[ExtractionWarning] = []
    sample = raw[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample)
    except csv.Error:
        dialect = csv.excel
        warnings.append(ExtractionWarning("csv_dialect_fallback", "CSV Sniffer fell back to default excel dialect."))

    rows = list(csv.reader(raw.splitlines(), dialect))
    non_empty_rows = [(i + 1, r) for i, r in enumerate(rows) if any(c.strip() for c in r)]
    if not non_empty_rows:
        return ParseResult(status=ParseStatus.EMPTY, warnings=warnings)

    expected_cols = max(len(r) for _, r in non_empty_rows)
    headers = [c.strip() for c in non_empty_rows[0][1]]
    blocks: List[UnifiedBlock] = []
    cells: List[UnifiedCell] = []
    table_rows: List[List[str]] = []

    order = 0
    for row_num, row in non_empty_rows:
        if len(row) != expected_cols:
            warnings.append(ExtractionWarning(
                "csv_jagged_row",
                f"Row {row_num} has {len(row)} columns (expected {expected_cols}).",
                location=f"Row {row_num}",
            ))
        table_rows.append([c for c in row])
        for col_idx, val in enumerate(row, start=1):
            cells.append(UnifiedCell(row=row_num, col=col_idx, value=val.strip()))
        blocks.append(UnifiedBlock(
            block_id=f"B{order + 1}",
            kind="table_row",
            text=" | ".join(c.strip() for c in row),
            raw_text=",".join(row),
            location=f"Row {row_num}",
            reading_order=order,
            line_start=row_num,
            line_end=row_num,
            meta={"r": row_num, "cols": len(row), "expected_cols": expected_cols},
        ))
        order += 1

    table = UnifiedTable(
        table_id="CSV-T1",
        rows=table_rows,
        cells=cells,
        headers=headers,
        source_location=f"Rows 1-{non_empty_rows[-1][0]}",
        row_count=len(table_rows),
        col_count=expected_cols,
    )
    doc = UnifiedDocument(
        document_id=document_id,
        filename=path.name,
        file_path=str(path),
        format="csv",
        sha256=sha256,
        size_bytes=size_bytes,
        extraction_method="stdlib_csv_dialect",
        extraction_confidence=1.0,
        blocks=blocks,
        tables=[table],
        columns=[h for h in headers if h],
        warnings=warnings,
    )
    return ParseResult(status=ParseStatus.OK, document=doc, warnings=warnings)


def parse_txt_file(path: Path, document_id: str, sha256: str, size_bytes: int) -> ParseResult:
    if size_bytes == 0:
        return ParseResult(status=ParseStatus.EMPTY)
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    if not raw.strip():
        return ParseResult(status=ParseStatus.EMPTY)

    lines = raw.splitlines()
    blocks: List[UnifiedBlock] = []
    headings: List[str] = []
    figures: List[UnifiedFigure] = []
    buf: List[str] = []
    raw_buf: List[str] = []
    start_line = 1
    order = 0

    def flush(end_line: int) -> None:
        nonlocal order, buf, raw_buf
        if not buf:
            return
        text = " ".join(buf)
        raw_text = "\n".join(raw_buf)
        kind = "paragraph"
        h_level = None
        m_num = _NUM_HEADING_RE.match(text)
        if m_num and len(buf) == 1:
            kind = "heading"
            h_level = len(m_num.group(1).split("."))
            headings.append(text)
        elif len(buf) == 1 and 3 <= len(text) <= 80 and text.isupper():
            kind = "heading"
            h_level = 1
            headings.append(text)
        elif len(buf) == 1 and _CAPTION_RE.match(text):
            kind = "caption"
            mc = _CAPTION_RE.match(text)
            if mc and mc.group(1).lower().startswith("fig"):
                figures.append(UnifiedFigure(
                    figure_id=f"FIG-{len(figures)+1}",
                    caption=text,
                    label=f"{mc.group(1)} {mc.group(2)}",
                    figure_type="caption_reference",
                    source_location=f"L{start_line}-{end_line}",
                ))
        blocks.append(UnifiedBlock(
            block_id=f"B{order + 1}",
            kind=kind,
            text=text,
            raw_text=raw_text,
            location=f"Story L{start_line}-{end_line}",
            reading_order=order,
            line_start=start_line,
            line_end=end_line,
            heading_level=h_level,
            meta={"kind": "story", "start_line": start_line, "end_line": end_line},
        ))
        order += 1
        buf = []
        raw_buf = []

    for line_no, line in enumerate(lines, start=1):
        if line.strip():
            if not buf:
                start_line = line_no
            buf.append(line.strip())
            raw_buf.append(line)
        else:
            flush(line_no - 1)
    flush(len(lines))

    doc = UnifiedDocument(
        document_id=document_id,
        filename=path.name,
        file_path=str(path),
        format="txt",
        sha256=sha256,
        size_bytes=size_bytes,
        extraction_method="stdlib_text_blocks",
        extraction_confidence=1.0,
        blocks=blocks,
        headings=headings,
        figures=figures,
    )
    return ParseResult(status=ParseStatus.OK, document=doc)


def parse_markdown_file(path: Path, document_id: str, sha256: str, size_bytes: int) -> ParseResult:
    if size_bytes == 0:
        return ParseResult(status=ParseStatus.EMPTY)
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    if not raw.strip():
        return ParseResult(status=ParseStatus.EMPTY)

    lines = raw.splitlines()
    blocks: List[UnifiedBlock] = []
    headings: List[str] = []
    tables: List[UnifiedTable] = []
    figures: List[UnifiedFigure] = []
    in_code = False
    code_buf: List[str] = []
    code_start = 1
    para_buf: List[str] = []
    para_raw: List[str] = []
    para_start = 1
    tbl_rows: List[List[str]] = []
    tbl_start = 1
    order = 0

    def flush_para(end_line: int) -> None:
        nonlocal order, para_buf, para_raw
        if not para_buf:
            return
        blocks.append(UnifiedBlock(
            block_id=f"B{order + 1}",
            kind="paragraph",
            text=" ".join(para_buf),
            raw_text="\n".join(para_raw),
            location=f"L{para_start}-{end_line}",
            reading_order=order,
            line_start=para_start,
            line_end=end_line,
            meta={"kind": "story"},
        ))
        order += 1
        para_buf = []
        para_raw = []

    def flush_table(end_line: int) -> None:
        nonlocal order, tbl_rows
        if not tbl_rows:
            return
        # Remove separator row (--- | ---) from data rows
        data_rows = [r for r in tbl_rows if not all(re.fullmatch(r":?-+:?", c.strip()) for c in r if c.strip())]
        headers = data_rows[0] if data_rows else []
        tables.append(UnifiedTable(
            table_id=f"MD-T{len(tables)+1}",
            rows=data_rows,
            headers=headers,
            source_location=f"L{tbl_start}-{end_line}",
            row_count=len(data_rows),
            col_count=max((len(r) for r in data_rows), default=0),
        ))
        for r_idx, row in enumerate(data_rows, start=1):
            blocks.append(UnifiedBlock(
                block_id=f"B{order + 1}",
                kind="table_row",
                text=" | ".join(row),
                location=f"MD-T{len(tables)} R{r_idx} (L{tbl_start}-{end_line})",
                reading_order=order,
                line_start=tbl_start,
                line_end=end_line,
                meta={"kind": "table", "cols": len(row), "expected_cols": len(headers)},
            ))
            order += 1
        tbl_rows = []

    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_para(line_no - 1)
            flush_table(line_no - 1)
            if in_code:
                blocks.append(UnifiedBlock(
                    block_id=f"B{order + 1}",
                    kind="code",
                    text="\n".join(code_buf),
                    raw_text="\n".join(code_buf),
                    location=f"Code L{code_start}-{line_no}",
                    reading_order=order,
                    line_start=code_start,
                    line_end=line_no,
                ))
                order += 1
                code_buf = []
                in_code = False
            else:
                in_code = True
                code_start = line_no
            continue
        if in_code:
            code_buf.append(line)
            continue

        if "|" in stripped and stripped.startswith("|") and stripped.endswith("|"):
            flush_para(line_no - 1)
            if not tbl_rows:
                tbl_start = line_no
            tbl_rows.append([c.strip() for c in stripped.strip("|").split("|")])
            continue
        flush_table(line_no - 1)

        m_h = _MD_HEADING_RE.match(stripped)
        if m_h:
            flush_para(line_no - 1)
            lvl = len(m_h.group(1))
            htext = m_h.group(2).strip()
            headings.append(htext)
            blocks.append(UnifiedBlock(
                block_id=f"B{order + 1}",
                kind="heading",
                text=htext,
                raw_text=line,
                location=f"H{lvl} L{line_no}",
                reading_order=order,
                line_start=line_no,
                line_end=line_no,
                heading_level=lvl,
                style_name=f"Heading {lvl}",
            ))
            order += 1
            continue

        for img_m in _MD_IMAGE_RE.finditer(stripped):
            figures.append(UnifiedFigure(
                figure_id=f"MD-F{len(figures)+1}",
                caption=img_m.group(1) or None,
                image_ref=img_m.group(2),
                source_location=f"L{line_no}",
            ))

        if stripped:
            if not para_buf:
                para_start = line_no
            para_buf.append(stripped)
            para_raw.append(line)
        else:
            flush_para(line_no - 1)

    flush_para(len(lines))
    flush_table(len(lines))

    doc = UnifiedDocument(
        document_id=document_id,
        filename=path.name,
        file_path=str(path),
        format="md",
        sha256=sha256,
        size_bytes=size_bytes,
        extraction_method="markdown_structural",
        extraction_confidence=1.0,
        blocks=blocks,
        tables=tables,
        figures=figures,
        headings=headings,
    )
    return ParseResult(status=ParseStatus.OK, document=doc)


def parse_json_file(path: Path, document_id: str, sha256: str, size_bytes: int) -> ParseResult:
    if size_bytes == 0:
        return ParseResult(status=ParseStatus.EMPTY)
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    if not raw.strip():
        return ParseResult(status=ParseStatus.EMPTY)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return ParseResult(
            status=ParseStatus.ERROR,
            error_type="JSONDecodeError",
            error_message=f"Malformed JSON at line {exc.lineno}, col {exc.colno}: {exc.msg}",
        )

    blocks: List[UnifiedBlock] = []
    keys: List[str] = []
    order = 0

    def walk(obj: Any, trail: str) -> None:
        nonlocal order
        if isinstance(obj, dict):
            for k, v in obj.items():
                key_path = f"{trail}.{k}" if trail else str(k)
                keys.append(key_path)
                walk(v, key_path)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                walk(item, f"{trail}[{i}]")
        else:
            text_val = json.dumps(obj, ensure_ascii=False) if not isinstance(obj, str) else obj
            if isinstance(obj, str) and not obj.strip():
                return
            blocks.append(UnifiedBlock(
                block_id=f"B{order + 1}",
                kind="json_value",
                text=text_val,
                raw_text=text_val,
                location=trail or "$",
                reading_order=order,
                meta={"kind": "json", "path": trail or "$", "value_type": type(obj).__name__},
            ))
            order += 1

    walk(data, "")
    if not blocks:
        return ParseResult(status=ParseStatus.EMPTY)

    doc = UnifiedDocument(
        document_id=document_id,
        filename=path.name,
        file_path=str(path),
        format="json",
        sha256=sha256,
        size_bytes=size_bytes,
        extraction_method="stdlib_json_path_walk",
        extraction_confidence=1.0,
        blocks=blocks,
        json_keys=sorted(set(keys))[:500],
    )
    return ParseResult(status=ParseStatus.OK, document=doc)
