"""Safe, offline reference-based format model (JSON only; no pickle loading).

Artifacts are plain JSON so opening an untrusted model cannot execute code.
This lightweight scorer is intentionally advisory and never replaces rule engines.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from format_profiler import extract_document_snapshot

FEATURES = (
    "char_count", "word_count", "line_count", "heading_count",
    "column_count", "trailing_ws_ratio", "repeated_space_ratio", "avg_word_len",
)


def is_ml_available() -> bool:
    # This reference-based scorer uses only the Python standard library.
    return True


def _snapshot_to_feature_row(snap: dict[str, Any]) -> dict[str, float]:
    chars = max(1, int(snap.get("char_count", 0)))
    words = max(1, int(snap.get("word_count", 0)))
    lines = max(1, int(snap.get("line_count", 0)))
    return {
        "char_count": float(snap.get("char_count", 0)),
        "word_count": float(snap.get("word_count", 0)),
        "line_count": float(snap.get("line_count", 0)),
        "heading_count": float(len(snap.get("headings", []))),
        "column_count": float(len(snap.get("columns", []))),
        "trailing_ws_ratio": float(snap.get("trailing_whitespace_lines", 0)) / lines,
        "repeated_space_ratio": float(snap.get("repeated_space_count", 0)) / chars,
        "avg_word_len": chars / words,
    }


def _tokens(snap: dict[str, Any]) -> Counter:
    text = " ".join([
        str(snap.get("extension", "")),
        " ".join(snap.get("headings", [])),
        " ".join(snap.get("columns", [])),
        " ".join(snap.get("json_keys", [])),
    ]).lower()
    return Counter(re.findall(r"[a-z0-9_]+", text))


def _cosine(left: Counter, right: Counter) -> float:
    if not left or not right:
        return 0.0
    common = set(left) & set(right)
    dot = sum(left[k] * right[k] for k in common)
    norm_l = math.sqrt(sum(v * v for v in left.values()))
    norm_r = math.sqrt(sum(v * v for v in right.values()))
    return dot / (norm_l * norm_r) if norm_l and norm_r else 0.0


def train_ml_format_model(format_name: str, sample_paths: list[Path], model_dir: Path) -> Path:
    if not sample_paths:
        raise ValueError("At least one sample document is required.")
    snapshots = [extract_document_snapshot(p) for p in sample_paths]
    rows = [_snapshot_to_feature_row(s) for s in snapshots]
    artifact = {
        "artifact_version": 1,
        "artifact_type": "docready_reference_profile",
        "format_name": format_name,
        "sample_count": len(sample_paths),
        "source_samples": [p.name for p in sample_paths],
        "samples": [
            {"features": row, "tokens": dict(_tokens(snap))}
            for row, snap in zip(rows, snapshots)
        ],
        "feature_columns": list(FEATURES),
    }
    model_dir.mkdir(parents=True, exist_ok=True)
    slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in format_name.strip()).strip("_").lower() or "format"
    artifact_path = model_dir / f"{slug}_reference_model.json"
    artifact_path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return artifact_path


def score_document_with_ml(doc_path: Path, artifact_path: Path) -> dict[str, Any]:
    try:
        bundle = json.loads(artifact_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid reference model JSON: {exc}") from exc
    if bundle.get("artifact_type") != "docready_reference_profile" or bundle.get("artifact_version") != 1:
        raise ValueError("Unsupported or invalid DocReady reference model.")
    samples = bundle.get("samples")
    if not isinstance(samples, list) or not samples:
        raise ValueError("Reference model contains no samples.")

    snap = extract_document_snapshot(doc_path)
    row = _snapshot_to_feature_row(snap)
    query_tokens = _tokens(snap)
    similarities = [
        _cosine(query_tokens, Counter(item.get("tokens", {})))
        for item in samples
    ]
    max_sim = max(similarities, default=0.0)
    mean_sim = statistics.fmean(similarities) if similarities else 0.0

    reference_rows = [item.get("features", {}) for item in samples]
    deviations = []
    for feature in FEATURES:
        values = [float(item.get(feature, 0.0)) for item in reference_rows]
        median = statistics.median(values)
        mad = statistics.median(abs(value - median) for value in values)
        # Scale by robust MAD; a small floor avoids division by zero on identical samples.
        scale = max(1.4826 * mad, abs(median) * 0.05, 1.0)
        deviations.append(abs(row[feature] - median) / scale)
    anomaly_score = max(deviations, default=0.0)
    is_outlier = anomaly_score >= 3.5

    findings = []
    if max_sim < 0.25:
        findings.append({
            "code": "ml_low_format_similarity",
            "severity": "warning",
            "auto_fixable": False,
            "message": f"Low reference similarity ({max_sim:.2f}) to format '{bundle.get('format_name', 'unknown')}'.",
            "suggested_fix": "Verify whether a different sample format profile applies.",
        })
    if is_outlier:
        findings.append({
            "code": "ml_structural_outlier",
            "severity": "warning",
            "auto_fixable": False,
            "message": f"Document structure differs from reference samples (robust deviation={anomaly_score:.2f}).",
            "suggested_fix": "Review document size, headings, columns, and spacing against reference samples.",
        })
    return {
        "format_name": bundle.get("format_name", "unknown"),
        "max_cosine_similarity": round(max_sim, 4),
        "mean_cosine_similarity": round(mean_sim, 4),
        "is_outlier": is_outlier,
        "anomaly_score": round(anomaly_score, 4),
        "findings": findings,
    }
