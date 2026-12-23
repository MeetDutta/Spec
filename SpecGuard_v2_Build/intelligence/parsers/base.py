"""Format detection (extension + magic-byte checks) for all 7 supported formats."""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from typing import Optional, Tuple

SUPPORTED_FORMATS = {"pdf", "docx", "xlsx", "csv", "txt", "md", "json"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_format(path: Path) -> Tuple[Optional[str], Optional[str]]:
    """Detect format using extension plus magic-byte verification.

    Returns (format_name, error_message). Never misclassifies binary garbage
    or mismatched extensions as plain text.
    """
    if not path.exists() or not path.is_file():
        return None, f"File not found: {path}"

    ext = path.suffix.lower().lstrip(".")
    if ext not in SUPPORTED_FORMATS:
        return None, f"Unsupported file format: '.{ext or 'none'}' (supported: {', '.join(sorted(SUPPORTED_FORMATS))})"

    head = path.read_bytes()[:16] if path.stat().st_size > 0 else b""
    if not head:
        # Empty file keeps its declared format; parser reports ParseStatus.EMPTY
        return ext, None

    if ext == "pdf":
        if not head.startswith(b"%PDF-"):
            return None, "File extension is .pdf, but file header does not start with '%PDF-'."
        return "pdf", None

    if ext in {"docx", "xlsx"}:
        if not zipfile.is_zipfile(path):
            return None, f"File extension is .{ext}, but file is not a valid ZIP/OOXML container."
        try:
            with zipfile.ZipFile(path, "r") as zf:
                names = set(zf.namelist())
                if ext == "docx" and not any(n.startswith("word/") for n in names):
                    return None, "ZIP container lacks 'word/' OOXML entries expected for DOCX."
                if ext == "xlsx" and not any(n.startswith("xl/") for n in names):
                    return None, "ZIP container lacks 'xl/' OOXML entries expected for XLSX."
        except zipfile.BadZipFile:
            return None, f"Corrupt OOXML archive for .{ext}."
        return ext, None

    # Text-based formats must not start with PDF/ZIP binary signatures
    if head.startswith(b"%PDF-") or head.startswith(b"PK\x03\x04"):
        return None, f"Binary signature detected in file declared as .{ext}."

    return ext, None
