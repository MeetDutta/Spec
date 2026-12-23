from __future__ import annotations
from pathlib import Path
from typing import Any
from format_profiler import extract_document_snapshot

def compare_document_to_profile(path: Path, profile: dict[str, Any]) -> dict[str, Any]:
    snap = extract_document_snapshot(path)
    st = profile.get("structure", {})
    def diff(required, actual):
        actual_map = {str(x).casefold(): str(x) for x in actual}
        matched = [x for x in required if str(x).casefold() in actual_map]
        missing = [x for x in required if str(x).casefold() not in actual_map]
        return {"matched": matched, "missing": missing}
    ext = snap["extension"].lower()
    allowed = [x.lower() for x in profile.get("allowed_extensions", [])]
    metrics = profile.get("metrics", {})
    minw, maxw = metrics.get("min_words"), metrics.get("max_words")
    checks = {
        "headings": diff(st.get("required_headings", []), snap.get("headings", [])),
        "columns": diff(st.get("required_columns", []), snap.get("columns", [])),
        "json_keys": diff(st.get("required_json_keys", []), snap.get("json_keys", [])),
    }
    checks["extensions"] = {"matched": [ext] if ext in allowed else [], "missing": [] if ext in allowed else allowed}
    checks["word_count"] = {"actual": snap["word_count"], "min": minw, "max": maxw, "within_bounds": (minw is None or snap["word_count"] >= minw) and (maxw is None or snap["word_count"] <= maxw)}
    checks["line_count"] = {"actual": snap["non_empty_line_count"], "min": metrics.get("min_non_empty_lines"), "max": metrics.get("max_non_empty_lines"), "within_bounds": (metrics.get("min_non_empty_lines") is None or snap["non_empty_line_count"] >= metrics["min_non_empty_lines"]) and (metrics.get("max_non_empty_lines") is None or snap["non_empty_line_count"] <= metrics["max_non_empty_lines"])}
    total = 0; passed = 0
    for k in ("headings","columns","json_keys"):
        req = st.get({"headings":"required_headings","columns":"required_columns","json_keys":"required_json_keys"}[k], [])
        total += len(req); passed += len(checks[k]["matched"])
    total += 1; passed += int(bool(checks["extensions"]["matched"]))
    total += 2; passed += int(checks["word_count"]["within_bounds"]) + int(checks["line_count"]["within_bounds"])
    return {"file": path.name, "profile": profile.get("format_name"), "confidence": round(passed / total, 3) if total else 1.0, "checks": checks, "snapshot": snap}

def compare_profiles(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    sa, sb = a.get("structure", {}), b.get("structure", {})
    def delta(key):
        av, bv = set(sa.get(key, [])), set(sb.get(key, []))
        return {"common": sorted(av & bv), "only_a": sorted(av - bv), "only_b": sorted(bv - av)}
    return {
        "profile_a": a.get("format_name"), "profile_b": b.get("format_name"),
        "extensions": {"common": sorted(set(a.get("allowed_extensions", [])) & set(b.get("allowed_extensions", []))), "only_a": sorted(set(a.get("allowed_extensions", [])) - set(b.get("allowed_extensions", []))), "only_b": sorted(set(b.get("allowed_extensions", [])) - set(a.get("allowed_extensions", [])))},
        "headings": delta("required_headings"), "columns": delta("required_columns"), "json_keys": delta("required_json_keys"),
        "metrics": {"a": a.get("metrics", {}), "b": b.get("metrics", {})}
    }
