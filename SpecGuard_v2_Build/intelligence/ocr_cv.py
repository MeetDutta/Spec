"""OCR and Computer Vision integration bridge (bundled Tesseract CLI — ZERO pytesseract).

Uses SpecGuard's bundled Tesseract executable (`runtime/tesseract/tesseract.exe`
on Windows x64 Conda-Pack) and OpenCV preprocessing (`specguard/core/scanned_pipeline.py`).
Never imports `pytesseract`, never downloads models, never silently treats low-
confidence or unavailable OCR as certain native text.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from intelligence.document_model import OCRStatus

LOW_CONFIDENCE_THRESHOLD = 65.0  # percent (0–100)


@dataclass
class OCRPageResult:
    status: str
    text: str = ""
    mean_confidence: Optional[float] = None
    words: List[Dict[str, object]] = field(default_factory=list)
    engine: str = "none"
    error: Optional[str] = None


def find_tesseract_binary(base_dir: Optional[Path] = None) -> Optional[Path]:
    """Locate bundled Tesseract CLI first, then system PATH (never pytesseract)."""
    root = Path(base_dir) if base_dir else Path(__file__).resolve().parent.parent
    candidates = [
        root / "SpecGuard-Offline-Conda" / "runtime" / "tesseract" / "tesseract.exe",
        root / "runtime" / "tesseract" / "tesseract.exe",
        root / "runtime" / "tesseract" / "tesseract",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    found = shutil.which("tesseract")
    return Path(found) if found else None


def find_tessdata_dir(tesseract_bin: Optional[Path]) -> Optional[Path]:
    if not tesseract_bin:
        return None
    local = tesseract_bin.parent / "tessdata"
    if local.is_dir() and (local / "eng.traineddata").is_file():
        return local
    return None


def ocr_status_report(base_dir: Optional[Path] = None) -> Dict[str, object]:
    bin_path = find_tesseract_binary(base_dir)
    tessdata = find_tessdata_dir(bin_path)
    cv_ok = False
    try:
        import cv2  # noqa: F401
        cv_ok = True
    except Exception:
        pass
    return {
        "tesseract_found": bin_path is not None,
        "tesseract_path": str(bin_path) if bin_path else None,
        "tessdata_found": tessdata is not None,
        "tessdata_path": str(tessdata) if tessdata else None,
        "opencv_available": cv_ok,
        "pytesseract_used": False,
        "offline_only": True,
    }


def run_tesseract_tsv_on_image(
    image_path: Path,
    tesseract_bin: Optional[Path] = None,
    lang: str = "eng",
    timeout_seconds: int = 30,
) -> OCRPageResult:
    """Invoke bundled Tesseract CLI emitting TSV with word bboxes & confidences."""
    exe = tesseract_bin or find_tesseract_binary()
    if not exe or not exe.is_file():
        return OCRPageResult(
            status=OCRStatus.OCR_UNAVAILABLE.value,
            error="Bundled Tesseract executable not found (no pytesseract used).",
        )

    cmd = [str(exe), str(image_path), "stdout", "-l", lang, "tsv"]
    tessdata = find_tessdata_dir(exe)
    if tessdata:
        cmd.extend(["--tessdata-dir", str(tessdata)])

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return OCRPageResult(
            status=OCRStatus.OCR_FAILED.value,
            engine=str(exe.name),
            error=f"{type(exc).__name__}: {exc}",
        )

    if proc.returncode != 0:
        return OCRPageResult(
            status=OCRStatus.OCR_FAILED.value,
            engine=str(exe.name),
            error=(proc.stderr or f"exit code {proc.returncode}").strip()[:500],
        )

    lines = proc.stdout.splitlines()
    if len(lines) <= 1:
        return OCRPageResult(
            status=OCRStatus.OCR_LOW_CONFIDENCE.value,
            text="",
            mean_confidence=0.0,
            engine="tesseract-cli",
            error="Tesseract produced no word tokens.",
        )

    words: List[Dict[str, object]] = []
    confs: List[float] = []
    text_parts: List[str] = []
    for row in lines[1:]:
        cols = row.split("\t")
        if len(cols) < 12:
            continue
        word_text = cols[11].strip()
        if not word_text:
            continue
        try:
            conf = float(cols[10])
            left, top, width, height = float(cols[6]), float(cols[7]), float(cols[8]), float(cols[9])
        except ValueError:
            continue
        if conf >= 0:
            confs.append(conf)
        words.append({
            "text": word_text,
            "confidence": conf,
            "bbox": {"x0": left, "y0": top, "x1": left + width, "y1": top + height},
        })
        text_parts.append(word_text)

    mean_conf = round(sum(confs) / len(confs), 2) if confs else None
    status = (
        OCRStatus.OCR_APPLIED.value
        if (mean_conf is not None and mean_conf >= LOW_CONFIDENCE_THRESHOLD)
        else OCRStatus.OCR_LOW_CONFIDENCE.value
    )
    return OCRPageResult(
        status=status,
        text=" ".join(text_parts),
        mean_confidence=mean_conf,
        words=words,
        engine="tesseract-cli",
    )


def ocr_pdf_page_via_cv(fitz_page, page_num: int, dpi: int = 200, base_dir: Optional[Path] = None) -> OCRPageResult:
    """Render a scanned PDF page, apply OpenCV preprocessing if available, and run Tesseract CLI."""
    exe = find_tesseract_binary(base_dir)
    if not exe:
        return OCRPageResult(
            status=OCRStatus.OCR_UNAVAILABLE.value,
            error="Bundled Tesseract executable not available in this environment.",
        )
    try:
        pix = fitz_page.get_pixmap(dpi=dpi)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            img_path = Path(tf.name)
        try:
            pix.save(str(img_path))
            # Optional OpenCV enhancement via preserved ScannedDocumentPipeline
            try:
                import cv2
                from specguard.core.scanned_pipeline import ScannedDocumentPipeline
                img = cv2.imread(str(img_path))
                if img is not None:
                    pre = ScannedDocumentPipeline.preprocess_image(img)
                    deskewed, _ = ScannedDocumentPipeline.deskew_image(pre)
                    binary = ScannedDocumentPipeline.binarize(deskewed)
                    cv2.imwrite(str(img_path), binary)
            except Exception:
                pass  # Fall back cleanly to raw rendered PNG if OpenCV absent
            return run_tesseract_tsv_on_image(img_path, tesseract_bin=exe)
        finally:
            img_path.unlink(missing_ok=True)
    except Exception as exc:
        return OCRPageResult(
            status=OCRStatus.OCR_FAILED.value,
            engine="tesseract-cli",
            error=f"{type(exc).__name__}: {exc}",
        )
