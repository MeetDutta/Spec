"""Deep openpyxl XLSX parser preserving formulas DISTINCT from cached values,
sheet names, cell coordinates, merged ranges, number formats, styles, and tables."""
from __future__ import annotations

from pathlib import Path
from typing import List

from intelligence.document_model import (
    ExtractionWarning,
    ParseResult,
    ParseStatus,
    UnifiedBlock,
    UnifiedCell,
    UnifiedDocument,
    UnifiedSheet,
    UnifiedTable,
)


def parse_xlsx_file(path: Path, document_id: str, sha256: str, size_bytes: int) -> ParseResult:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError:
        return ParseResult(
            status=ParseStatus.ERROR,
            error_type="MissingDependency",
            error_message="openpyxl is required to parse .xlsx files. Available in Windows x64 Conda-Pack.",
            missing_dependencies=["openpyxl"],
        )

    warnings: List[ExtractionWarning] = []
    try:
        # Load twice: formulas (`data_only=False`) and cached values (`data_only=True`)
        wb_f = load_workbook(str(path), data_only=False)
        wb_v = load_workbook(str(path), data_only=True)
    except Exception as exc:
        return ParseResult(
            status=ParseStatus.ERROR,
            error_type=type(exc).__name__,
            error_message=f"Failed to open XLSX workbook: {exc}",
        )

    sheets: List[UnifiedSheet] = []
    blocks: List[UnifiedBlock] = []
    tables: List[UnifiedTable] = []
    columns: List[str] = []
    order = 0

    try:
        for sname in wb_f.sheetnames:
            ws_f = wb_f[sname]
            ws_v = wb_v[sname]
            merged_ranges = [str(rng) for rng in ws_f.merged_cells.ranges]
            merged_coords = set()
            for rng in ws_f.merged_cells.ranges:
                for row in ws_f.iter_rows(min_row=rng.min_row, max_row=rng.max_row, min_col=rng.min_col, max_col=rng.max_col):
                    for c in row:
                        merged_coords.add(c.coordinate)

            table_names = list(ws_f.tables.keys()) if hasattr(ws_f, "tables") else []
            s_cells: List[UnifiedCell] = []
            sheet_rows: List[List[str]] = []
            headers: List[str] = []
            formula_count = 0

            for r_idx in range(1, (ws_f.max_row or 0) + 1):
                row_display: List[str] = []
                for c_idx in range(1, (ws_f.max_column or 0) + 1):
                    cf = ws_f.cell(r_idx, c_idx)
                    cv = ws_v.cell(r_idx, c_idx)
                    raw_f = cf.value
                    cached_v = cv.value
                    formula_str = raw_f if isinstance(raw_f, str) and raw_f.startswith("=") else None
                    if formula_str:
                        formula_count += 1
                    display_val = cached_v if formula_str else raw_f
                    if display_val is None and formula_str is None:
                        row_display.append("")
                        continue
                    row_display.append(str(display_val if display_val is not None else formula_str).strip())
                    s_cells.append(UnifiedCell(
                        row=r_idx,
                        col=c_idx,
                        coordinate=cf.coordinate,
                        value=display_val,
                        formula=formula_str,
                        number_format=cf.number_format,
                        font_name=cf.font.name if cf.font else None,
                        font_size_pt=float(cf.font.size) if (cf.font and cf.font.size) else None,
                        bold=bool(cf.font.bold) if (cf.font and cf.font.bold is not None) else None,
                        is_merged=(cf.coordinate in merged_coords),
                    ))
                non_empty = [x for x in row_display if x]
                if non_empty:
                    if not headers:
                        headers = non_empty
                        columns.extend(headers)
                    sheet_rows.append(row_display)
                    blocks.append(UnifiedBlock(
                        block_id=f"B{order + 1}",
                        kind="table_row",
                        text=" | ".join(non_empty),
                        location=f"{sname}!R{r_idx}",
                        reading_order=order,
                        sheet_name=sname,
                        meta={"kind": "xlsx", "sheet": sname, "r": r_idx, "cols": len(non_empty)},
                    ))
                    order += 1

            usheet = UnifiedSheet(
                name=sname,
                max_row=int(ws_f.max_row or 0),
                max_col=int(ws_f.max_column or 0),
                headers=headers,
                merged_ranges=merged_ranges,
                table_names=table_names,
                formula_count=formula_count,
                cells=s_cells,
            )
            sheets.append(usheet)
            if sheet_rows:
                tables.append(UnifiedTable(
                    table_id=f"XLSX-{sname}",
                    rows=sheet_rows,
                    cells=s_cells,
                    headers=headers,
                    sheet_name=sname,
                    merged_ranges=merged_ranges,
                    source_location=f"Sheet '{sname}'",
                    row_count=len(sheet_rows),
                    col_count=int(ws_f.max_column or 0),
                ))
    finally:
        wb_f.close()
        wb_v.close()

    if not blocks:
        return ParseResult(status=ParseStatus.EMPTY, warnings=warnings)

    doc = UnifiedDocument(
        document_id=document_id,
        filename=path.name,
        file_path=str(path),
        format="xlsx",
        sha256=sha256,
        size_bytes=size_bytes,
        extraction_method="openpyxl_formulas_and_values",
        extraction_confidence=1.0,
        sheets=sheets,
        blocks=blocks,
        tables=tables,
        columns=list(dict.fromkeys(columns)),
        warnings=warnings,
    )
    return ParseResult(status=ParseStatus.OK, document=doc, warnings=warnings)
