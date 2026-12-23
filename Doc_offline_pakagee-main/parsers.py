import csv
import json
from pathlib import Path
from typing import List
import pymupdf as fitz
from docx import Document
from openpyxl import load_workbook
from models import DocBlock

SUPPORTED_EXTS = {".docx", ".pdf", ".xlsx", ".csv", ".txt", ".md", ".json"}


def parse_file(file_path: Path) -> List[DocBlock]:
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise ValueError(f"Unsupported format: {ext}")
    if ext == ".docx":
        return _parse_docx(file_path)
    if ext == ".pdf":
        return _parse_pdf_columns(file_path)
    if ext == ".xlsx":
        return _parse_xlsx(file_path)
    if ext == ".csv":
        return _parse_csv(file_path)
    if ext == ".json":
        return _parse_json(file_path)
    return _parse_story_text(file_path)


def _parse_docx(path: Path) -> List[DocBlock]:
    doc = Document(path)
    blocks: List[DocBlock] = []
    idx = 1
    for p in doc.paragraphs:
        if p.text.strip():
            sizes = [r.font.size.pt for r in p.runs if r.font and r.font.size]
            avg_sz = round(sum(sizes) / len(sizes), 1) if sizes else None
            blocks.append(
                DocBlock(f"B{idx}", f"Story/Para {idx}", p.text.strip(), {"kind": "para", "font_size": avg_sz, "raw_text": p.text})
            )
            idx += 1
    for t_i, table in enumerate(doc.tables, start=1):
        expected_cols = len(table.columns)
        for r_i, row in enumerate(table.rows, start=1):
            cells = [c.text.strip() for c in row.cells]
            row_txt = " | ".join(cells)
            if row_txt.strip(" |"):
                blocks.append(
                    DocBlock(
                        f"B{idx}",
                        f"Grid T{t_i} R{r_i}",
                        row_txt,
                        {"kind": "table", "t": t_i, "r": r_i, "cols": len(cells), "expected_cols": expected_cols, "raw_text": " | ".join(cells)},
                    )
                )
                idx += 1
    return blocks


def _parse_pdf_columns(path: Path) -> List[DocBlock]:
    """Reads PDF in textbook column order (left column top-to-bottom, then right column top-to-bottom)
    and groups lines into cohesive story/paragraph blocks per column."""
    blocks: List[DocBlock] = []
    idx = 1
    with fitz.open(path) as pdf:
        for page_num, page in enumerate(pdf, start=1):
            rect = page.rect
            mid_x = rect.width / 2.0
            raw_blocks = page.get_text("blocks")  # (x0, y0, x1, y1, text, block_no, block_type)
            text_blocks = [b for b in raw_blocks if b[6] == 0 and b[4].strip()]

            # Detect if multi-column by checking blocks on left vs right of page center
            left_cols = [b for b in text_blocks if ((b[0] + b[2]) / 2.0) < mid_x]
            right_cols = [b for b in text_blocks if ((b[0] + b[2]) / 2.0) >= mid_x]

            if left_cols and right_cols:
                ordered = sorted(left_cols, key=lambda b: (b[1], b[0])) + sorted(
                    right_cols, key=lambda b: (b[1], b[0])
                )
            else:
                ordered = sorted(text_blocks, key=lambda b: (b[1], b[0]))

            for b in ordered:
                col_side = "Col-L" if ((b[0] + b[2]) / 2.0) < mid_x else "Col-R"
                clean_story = " ".join(line.strip() for line in b[4].splitlines() if line.strip())
                if clean_story:
                    blocks.append(
                        DocBlock(
                            f"B{idx}",
                            f"P{page_num} {col_side}",
                            clean_story,
                            {"kind": "pdf_col", "page": page_num, "col": col_side, "bbox": [float(b[0]), float(b[1]), float(b[2]), float(b[3])], "pdf_block_no": int(b[5])},
                        )
                    )
                    idx += 1
    return blocks


def _parse_story_text(path: Path) -> List[DocBlock]:
    """Groups consecutive non-empty lines into a single story/paragraph block;
    blank lines separate distinct story paragraphs/columns."""
    raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    blocks: List[DocBlock] = []
    buf: List[str] = []
    raw_buf: List[str] = []
    start_line = 1
    idx = 1

    for line_no, line in enumerate(raw_lines, start=1):
        if line.strip():
            if not buf:
                start_line = line_no
            buf.append(line.strip())
            raw_buf.append(line)
        else:
            if buf:
                merged = " ".join(buf)
                blocks.append(
                    DocBlock(
                        f"B{idx}",
                        f"Story L{start_line}-{line_no - 1}",
                        merged,
                        {"kind": "story", "start_line": start_line, "raw_text": "\n".join(raw_buf)},
                    )
                )
                idx += 1
                buf = []
                raw_buf = []

    if buf:
        merged = " ".join(buf)
        blocks.append(
            DocBlock(
                f"B{idx}",
                f"Story L{start_line}-{len(raw_lines)}",
                merged,
                {"kind": "story", "start_line": start_line, "raw_text": "\n".join(raw_buf)},
            )
        )
    return blocks


def _parse_xlsx(path: Path) -> List[DocBlock]:
    wb = load_workbook(path, data_only=True)
    blocks: List[DocBlock] = []
    idx = 1
    for sheet in wb.sheetnames:
        ws = wb[sheet]
        for r in range(1, ws.max_row + 1):
            row_vals = [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
            non_empty = [str(v).strip() for v in row_vals if v is not None and str(v).strip()]
            if non_empty:
                blocks.append(
                    DocBlock(
                        f"B{idx}",
                        f"{sheet}!R{r}",
                        " | ".join(non_empty),
                        {"kind": "xlsx", "sheet": sheet, "r": r, "cols": len(non_empty)},
                    )
                )
                idx += 1
    return blocks


def _parse_csv(path: Path) -> List[DocBlock]:
    blocks: List[DocBlock] = []
    idx = 1
    with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.reader(f))
    col_counts = [len(r) for r in rows if any(c.strip() for c in r)]
    expected_cols = max(col_counts) if col_counts else 0
    for r_i, row in enumerate(rows, start=1):
        if any(c.strip() for c in row):
            blocks.append(
                DocBlock(
                    f"B{idx}",
                    f"Row {r_i}",
                    " | ".join(c.strip() for c in row),
                    {"kind": "csv", "r": r_i, "cols": len(row), "expected_cols": expected_cols, "raw_text": " | ".join(row)},
                )
            )
            idx += 1
    return blocks


def _parse_json(path: Path) -> List[DocBlock]:
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    blocks: List[DocBlock] = []
    idx = 1

    def walk(obj, trail: str):
        nonlocal idx
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(v, f"{trail}.{k}" if trail else k)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                walk(item, f"{trail}[{i}]")
        elif isinstance(obj, str) and obj.strip():
            blocks.append(DocBlock(f"B{idx}", trail or "root", obj, {"kind": "json", "path": trail, "raw_text": obj}))
            idx += 1

    walk(data, "")
    return blocks
