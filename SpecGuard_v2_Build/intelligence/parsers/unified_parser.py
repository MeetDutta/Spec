"""Single entry point dispatching all 7 supported formats without mutating originals."""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Optional

from intelligence.document_model import ParseResult, ParseStatus
from intelligence.parsers.base import detect_format, sha256_file
from intelligence.parsers.docx_parser import parse_docx_file
from intelligence.parsers.pdf_parser import parse_pdf_file
from intelligence.parsers.text_parsers import (
    parse_csv_file,
    parse_json_file,
    parse_markdown_file,
    parse_txt_file,
)
from intelligence.parsers.xlsx_parser import parse_xlsx_file


def parse_document(
    file_path: Path | str,
    document_id: Optional[str] = None,
    enable_ocr: bool = True,
) -> ParseResult:
    """Detect format, hash source immutably, and dispatch to structured format parser."""
    started = time.perf_counter()
    path = Path(file_path).resolve()
    doc_id = document_id or uuid.uuid4().hex

    fmt, err = detect_format(path)
    if err or not fmt:
        status = ParseStatus.UNSUPPORTED if (err and "Unsupported" in err) else ParseStatus.ERROR
        return ParseResult(
            status=status,
            error_type="FormatDetectionError",
            error_message=err or "Could not detect file format.",
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )

    size_bytes = path.stat().st_size
    digest = sha256_file(path)

    if fmt == "pdf":
        res = parse_pdf_file(path, doc_id, digest, size_bytes, enable_ocr=enable_ocr)
    elif fmt == "docx":
        res = parse_docx_file(path, doc_id, digest, size_bytes)
    elif fmt == "xlsx":
        res = parse_xlsx_file(path, doc_id, digest, size_bytes)
    elif fmt == "csv":
        res = parse_csv_file(path, doc_id, digest, size_bytes)
    elif fmt == "txt":
        res = parse_txt_file(path, doc_id, digest, size_bytes)
    elif fmt == "md":
        res = parse_markdown_file(path, doc_id, digest, size_bytes)
    elif fmt == "json":
        res = parse_json_file(path, doc_id, digest, size_bytes)
    else:
        res = ParseResult(
            status=ParseStatus.UNSUPPORTED,
            error_type="UnsupportedFormat",
            error_message=f"Format '{fmt}' has no registered parser.",
        )

    res.duration_ms = round((time.perf_counter() - started) * 1000, 3)
    return res
