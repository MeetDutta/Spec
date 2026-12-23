from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def extract_document_snapshot(file_path: Path) -> dict[str, Any]:
    ext = file_path.suffix.lower()
    raw_text = ""
    headings: list[str] = []
    columns: list[str] = []
    sheets: list[str] = []
    json_keys: list[str] = []
    parse_error: str | None = None

    if ext in {".txt", ".md", ".csv", ".json"}:
        raw_text = file_path.read_text(encoding="utf-8-sig", errors="replace")
        if ext == ".csv":
            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
            if lines:
                columns = [c.strip() for c in lines[0].split(",")]
        elif ext == ".json":
            try:
                parsed = json.loads(raw_text)
                if isinstance(parsed, dict):
                    json_keys = sorted(str(k) for k in parsed.keys())
                elif isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                    json_keys = sorted(str(k) for k in parsed[0].keys())
            except json.JSONDecodeError as exc:
                parse_error = f"JSON parse error ({file_path.name}): {exc}"
    elif ext == ".docx":
        from docx import Document

        doc = Document(str(file_path))
        parts: list[str] = []
        for p in doc.paragraphs:
            txt = p.text.strip()
            if not txt:
                continue
            parts.append(txt)
            style_name = (p.style.name or "").lower() if p.style else ""
            if "heading" in style_name or (len(txt) <= 80 and txt.isupper()):
                headings.append(txt)
        for tbl in doc.tables:
            if tbl.rows:
                hdrs = [c.text.strip() for c in tbl.rows[0].cells if c.text.strip()]
                if hdrs:
                    columns.extend(hdrs)
        raw_text = "\n".join(parts)
    elif ext == ".pdf":
        import pymupdf

        pages: list[str] = []
        try:
            with pymupdf.open(str(file_path)) as pdf:
                for page in pdf:
                    txt = page.get_text("text") or ""
                    pages.append(txt)
                    for line in txt.splitlines():
                        s = line.strip()
                        if 3 <= len(s) <= 80 and s.isupper():
                            headings.append(s)
            raw_text = "\n".join(pages)
        except Exception as exc:
            raw_text = ""
            parse_error = f"PDF parse error ({file_path.name}): {exc}"
    elif ext == ".xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(str(file_path), data_only=True)
        sheets = list(wb.sheetnames)
        parts: list[str] = []
        for name in wb.sheetnames:
            ws = wb[name]
            rows = list(ws.iter_rows(values_only=True))
            if rows:
                first_non_empty = [str(v).strip() for v in rows[0] if v is not None and str(v).strip()]
                columns.extend(first_non_empty)
            for r in rows:
                vals = [str(v).strip() for v in r if v is not None and str(v).strip()]
                if vals:
                    parts.append(" | ".join(vals))
        raw_text = "\n".join(parts)

    if ext in {".txt", ".md"}:
        for line in raw_text.splitlines():
            candidate = line.strip()
            if not candidate:
                continue
            md_heading = re.match(r"^#{1,6}\s+(.+)$", candidate)
            numbered_heading = re.match(r"^(?:\d+(?:\.\d+)*|[IVXLC]+)[.)]?\s+(.+)$", candidate, re.IGNORECASE)
            if md_heading:
                headings.append(md_heading.group(1).strip())
            elif numbered_heading and len(candidate) <= 120:
                headings.append(candidate)
            elif 3 <= len(candidate) <= 80 and candidate.isupper():
                headings.append(candidate)

    lines = [ln.rstrip() for ln in raw_text.splitlines()]
    non_empty_lines = [ln.strip() for ln in lines if ln.strip()]
    words = re.findall(r"[A-Za-z0-9_./:-]+", raw_text)
    trailing_ws_lines = sum(1 for ln in lines if ln != ln.rstrip(" \t"))
    double_spaces = len(re.findall(r"[ \t]{2,}", raw_text))

    return {
        "file_name": file_path.name,
        "extension": ext,
        "char_count": len(raw_text),
        "line_count": len(lines),
        "non_empty_line_count": len(non_empty_lines),
        "word_count": len(words),
        "headings": list(dict.fromkeys(headings))[:50],
        "columns": list(dict.fromkeys(columns))[:100],
        "sheets": sheets[:50],
        "json_keys": json_keys[:100],
        "trailing_whitespace_lines": trailing_ws_lines,
        "repeated_space_count": double_spaces,
        "parse_error": parse_error,
    }


def build_format_profile(
    format_name: str,
    sample_paths: list[Path],
    output_dir: Path,
    version: str = "1.0.0",
) -> Path:
    if not sample_paths:
        raise ValueError("At least one sample document is required.")

    snapshots = [extract_document_snapshot(p) for p in sample_paths]
    total_samples = len(snapshots)

    heading_counts: Counter[str] = Counter()
    column_counts: Counter[str] = Counter()
    key_counts: Counter[str] = Counter()
    ext_counts: Counter[str] = Counter()

    for snap in snapshots:
        ext_counts[snap["extension"]] += 1
        heading_counts.update(snap["headings"])
        column_counts.update(snap["columns"])
        key_counts.update(snap["json_keys"])

    word_counts = [s["word_count"] for s in snapshots]
    line_counts = [s["non_empty_line_count"] for s in snapshots]

    profile = {
        "format_name": format_name,
        "version": version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sample_count": total_samples,
        "source_samples": [s["file_name"] for s in snapshots],
        "allowed_extensions": sorted(ext_counts.keys()),
        "structure": {
            "required_headings": [k for k, v in heading_counts.items() if v == total_samples],
            "optional_headings": [k for k, v in heading_counts.items() if v < total_samples],
            "required_columns": [k for k, v in column_counts.items() if v == total_samples],
            "optional_columns": [k for k, v in column_counts.items() if v < total_samples],
            "required_json_keys": [k for k, v in key_counts.items() if v == total_samples],
            "optional_json_keys": [k for k, v in key_counts.items() if v < total_samples],
        },
        "metrics": {
            "min_words": max(0, int(min(word_counts) * 0.5)),
            "max_words": int(max(word_counts) * 2.0) + 50,
            "avg_words": round(sum(word_counts) / total_samples, 2),
            "avg_non_empty_lines": round(sum(line_counts) / total_samples, 2),
            "min_non_empty_lines": min(line_counts),
            "max_non_empty_lines": max(line_counts),
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", format_name.strip()).strip("_").lower() or "format"
    profile_path = output_dir / f"{safe_slug}_profile.json"
    profile_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return profile_path


def match_format_profile(doc_path: Path, profiles: list[dict[str, Any]]) -> dict[str, Any]:
    if not profiles:
        return {
            "matched_profile": None,
            "confidence": 0.0,
            "warning": "No format profiles found.",
            "candidates": [],
        }

    snap = extract_document_snapshot(doc_path)
    doc_headings = {h.lower() for h in snap["headings"]}
    doc_cols = {c.lower() for c in snap["columns"]}
    doc_keys = {k.lower() for k in snap["json_keys"]}

    scored: list[tuple[float, dict[str, Any]]] = []
    for prof in profiles:
        score = 0.0
        max_points = 0.0

        allowed_exts = [e.lower() for e in prof.get("allowed_extensions", [])]
        if allowed_exts:
            max_points += 2.0
            if snap["extension"].lower() in allowed_exts:
                score += 2.0

        req_h = [h.lower() for h in prof.get("structure", {}).get("required_headings", [])]
        if req_h:
            max_points += 3.0
            score += 3.0 * (len(doc_headings & set(req_h)) / len(req_h))

        req_c = [c.lower() for c in prof.get("structure", {}).get("required_columns", [])]
        if req_c:
            max_points += 3.0
            score += 3.0 * (len(doc_cols & set(req_c)) / len(req_c))

        req_k = [k.lower() for k in prof.get("structure", {}).get("required_json_keys", [])]
        if req_k:
            max_points += 2.0
            score += 2.0 * (len(doc_keys & set(req_k)) / len(req_k))

        confidence = round(score / max_points, 3) if max_points > 0 else 0.5
        scored.append((confidence, prof))

    scored.sort(key=lambda item: item[0], reverse=True)
    best_conf, best_prof = scored[0]
    second_conf = scored[1][0] if len(scored) > 1 else 0.0

    warning = None
    if best_conf < 0.5:
        warning = f"Low match confidence ({best_conf:.0%}) for '{best_prof.get('format_name')}'. Confirm format manually."
    elif len(scored) > 1 and abs(best_conf - second_conf) < 0.1:
        second_name = scored[1][1].get("format_name")
        warning = (
            f"Ambiguous match between '{best_prof.get('format_name')}' ({best_conf:.0%}) "
            f"and '{second_name}' ({second_conf:.0%}). Confirm format before applying fixes."
        )

    return {
        "matched_profile": best_prof,
        "confidence": best_conf,
        "warning": warning,
        "candidates": [{"format_name": p.get("format_name"), "confidence": c} for c, p in scored],
    }