"""Optional ML signals. Rule-based operation never depends on this module."""
from __future__ import annotations
from pathlib import Path
from typing import Any

def check_ml_status() -> dict[str, Any]:
    try:
        import sklearn  # noqa: F401
        return {"available": True, "status": "Optional ML libraries available."}
    except Exception:
        return {"available": False, "status": "ML unavailable: scikit-learn is not installed; deterministic checks remain active."}

def analyze_document(path: Path, profile: dict | None = None) -> dict[str, Any]:
    from format_profiler import extract_document_snapshot
    snap = extract_document_snapshot(path)
    signals = {
        "word_count": snap["word_count"],
        "line_count": snap["line_count"],
        "heading_count": len(snap["headings"]),
        "column_count": len(snap["columns"]),
        "trailing_whitespace_lines": snap["trailing_whitespace_lines"],
        "repeated_space_count": snap["repeated_space_count"],
    }
    notes = []
    if profile:
        metrics = profile.get("metrics", {})
        lo, hi = metrics.get("min_words"), metrics.get("max_words")
        if lo is not None and signals["word_count"] < lo:
            notes.append("Document is below the profile's word-count range.")
        if hi is not None and signals["word_count"] > hi:
            notes.append("Document is above the profile's word-count range.")
    status = check_ml_status()
    if status["available"] and profile:
        # Small, optional unsupervised signal. A profile built from a single sample
        # is not enough to train a statistically meaningful anomaly model.
        try:
            from sklearn.ensemble import IsolationForest
            import numpy as np
            if int(profile.get("sample_count", 0)) >= 3:
                samples = profile.get("sample_snapshots", [])
                rows = [[s.get(k, 0) for k in ("word_count", "line_count", "char_count")] for s in samples]
                if len(rows) >= 3:
                    model = IsolationForest(random_state=42, contamination="auto").fit(np.asarray(rows, dtype=float))
                    pred = int(model.predict(np.asarray([[signals["word_count"], signals["line_count"], snap["char_count"]]], dtype=float))[0])
                    if pred < 0: notes.append("Optional ML model flagged a document-size anomaly; review manually.")
        except Exception as exc:
            status = {"available": False, "status": f"ML signal skipped safely: {type(exc).__name__}."}
    return {"available": status["available"], "status": status["status"], "signals": signals, "notes": notes}
