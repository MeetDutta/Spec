"""Four-tier Compliance & Similarity Evaluation Engine (Phase 4).

Classifications:
1. MANDATORY   — required by the selected approved profile.
2. RECOMMENDED — strongly preferred / consensus guideline.
3. OPTIONAL    — permitted variation.
4. SIMILARITY  — measured comparison against reference samples (NEVER causes mandatory violations!).

Safeguards:
- Missing document evidence is reported as `NOT_EVALUATED` / `INSUFFICIENT_EVIDENCE`,
  NEVER automatically treated as non-compliance.
- Unverified DEMO standards remain explicitly tagged and excluded unless opted in.
"""
from __future__ import annotations

from typing import Any, Dict, List

from intelligence.document_model import ComplianceClass, UnifiedDocument


def evaluate_document_against_profile(doc: UnifiedDocument, profile: Dict[str, Any]) -> Dict[str, Any]:
    results: Dict[str, List[Dict[str, Any]]] = {
        ComplianceClass.MANDATORY.value: [],
        ComplianceClass.RECOMMENDED.value: [],
        ComplianceClass.OPTIONAL.value: [],
        ComplianceClass.SIMILARITY.value: [],
    }

    doc_headings = {h.strip().casefold() for h in doc.headings}
    doc_cols = {c.strip().casefold() for c in doc.columns}
    doc_ext = f".{doc.format}"
    doc_font = doc.metadata.get("dominant_font")
    doc_font_size = doc.metadata.get("dominant_font_size_pt")
    doc_width = doc.metadata.get("page_width_pt") or (doc.pages[0].width_pt if doc.pages else None)
    doc_height = doc.metadata.get("page_height_pt") or (doc.pages[0].height_pt if doc.pages else None)
    doc_orientation = doc.metadata.get("orientation") or (doc.pages[0].orientation if doc.pages else None)

    for ch in profile.get("characteristics", []):
        if not ch.get("accepted", True):
            continue
        cls = str(ch.get("classification", ComplianceClass.OPTIONAL.value)).upper()
        if cls not in results:
            cls = ComplianceClass.OPTIONAL.value
        key = str(ch.get("key", ""))
        expected = ch.get("proposed_value")
        source = f"Profile '{profile.get('profile_name')}' v{profile.get('version')}"
        status = "NOT_EVALUATED"
        actual: Any = None
        detail = "Insufficient extracted evidence in document format to evaluate."

        if key == "allowed_extension":
            actual = doc_ext
            status = "PASS" if doc_ext.lower() == str(expected).lower() else "FAIL"
            detail = f"Format '{doc_ext}' vs profile '{expected}'."
        elif key.startswith("section:"):
            target = str(expected).strip().casefold()
            actual = "present" if target in doc_headings else "absent"
            status = "PASS" if target in doc_headings else "FAIL"
            detail = f"Section '{expected}' {'found' if target in doc_headings else 'not found'} in extracted headings."
        elif key.startswith("column:"):
            if doc.format in {"csv", "xlsx", "docx"} or doc.columns:
                target = str(expected).strip().casefold()
                actual = "present" if target in doc_cols else "absent"
                status = "PASS" if target in doc_cols else "FAIL"
                detail = f"Column '{expected}' {'found' if target in doc_cols else 'not found'}."
        elif key == "dominant_font":
            if doc_font is not None:
                actual = doc_font
                status = "PASS" if str(doc_font).casefold() == str(expected).casefold() else "FAIL"
                detail = f"Dominant font '{doc_font}' vs '{expected}'."
        elif key == "dominant_font_size_pt":
            if doc_font_size is not None:
                actual = doc_font_size
                status = "PASS" if abs(float(doc_font_size) - float(expected)) <= 1.0 else "FAIL"
                detail = f"Dominant font size {doc_font_size}pt vs {expected}pt (±1pt tolerance)."
        elif key == "page_width_pt":
            if doc_width is not None:
                actual = round(float(doc_width), 1)
                status = "PASS" if abs(float(doc_width) - float(expected)) <= 10.0 else "FAIL"
                detail = f"Page width {actual}pt vs {expected}pt (±10pt tolerance)."
        elif key == "page_height_pt":
            if doc_height is not None:
                actual = round(float(doc_height), 1)
                status = "PASS" if abs(float(doc_height) - float(expected)) <= 10.0 else "FAIL"
                detail = f"Page height {actual}pt vs {expected}pt (±10pt tolerance)."
        elif key == "orientation":
            if doc_orientation is not None:
                actual = doc_orientation
                status = "PASS" if str(doc_orientation).lower() == str(expected).lower() else "FAIL"
                detail = f"Orientation '{doc_orientation}' vs '{expected}'."
        elif key == "has_header":
            if doc.format in {"docx", "pdf"}:
                actual = bool(doc.headers)
                status = "PASS" if actual == bool(expected) else "FAIL"
                detail = f"Header present={actual} vs expected={bool(expected)}."
        elif key == "has_footer":
            if doc.format in {"docx", "pdf"}:
                actual = bool(doc.footers)
                status = "PASS" if actual == bool(expected) else "FAIL"
                detail = f"Footer present={actual} vs expected={bool(expected)}."

        # Similarity items are informational observations, NEVER FAIL violations!
        if cls == ComplianceClass.SIMILARITY.value and status == "FAIL":
            status = "INFO_DRIFT"

        results[cls].append({
            "key": key,
            "classification": cls,
            "status": status,
            "expected": expected,
            "actual": actual,
            "source": source,
            "rationale": ch.get("rationale", ""),
            "detail": detail,
        })

    # Measured similarity baseline (always SIMILARITY — never creates mandatory failure!)
    stats = doc.stats()
    metrics = profile.get("metrics", {})
    min_w, max_w = metrics.get("min_words"), metrics.get("max_words")
    within_w = (min_w is None or stats["word_count"] >= min_w) and (max_w is None or stats["word_count"] <= max_w)
    results[ComplianceClass.SIMILARITY.value].append({
        "key": "word_count_range",
        "classification": ComplianceClass.SIMILARITY.value,
        "status": "WITHIN_RANGE" if within_w else "INFO_DRIFT",
        "expected": f"{min_w}..{max_w}",
        "actual": stats["word_count"],
        "source": f"Profile '{profile.get('profile_name')}' v{profile.get('version')} metrics",
        "rationale": "Measured length similarity against reference samples; NEVER a mandatory failure.",
        "detail": f"Word count {stats['word_count']} vs reference range [{min_w}, {max_w}].",
    })

    # Compute distinct non-conflated summaries
    def _ratio(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        evaluated = [i for i in items if i["status"] in {"PASS", "FAIL"}]
        passed = sum(1 for i in evaluated if i["status"] == "PASS")
        failed = sum(1 for i in evaluated if i["status"] == "FAIL")
        not_eval = sum(1 for i in items if i["status"] == "NOT_EVALUATED")
        return {
            "total": len(items),
            "evaluated": len(evaluated),
            "passed": passed,
            "failed": failed,
            "not_evaluated": not_eval,
            "score_pct": round(100.0 * passed / len(evaluated), 1) if evaluated else None,
        }

    mandatory_sum = _ratio(results[ComplianceClass.MANDATORY.value])
    recommended_sum = _ratio(results[ComplianceClass.RECOMMENDED.value])
    optional_sum = _ratio(results[ComplianceClass.OPTIONAL.value])
    similarity_items = results[ComplianceClass.SIMILARITY.value]
    sim_ok = sum(1 for i in similarity_items if i["status"] in {"PASS", "WITHIN_RANGE"})
    sim_pct = round(100.0 * sim_ok / len(similarity_items), 1) if similarity_items else None

    return {
        "profile_id": profile.get("profile_id"),
        "profile_name": profile.get("profile_name"),
        "profile_version": profile.get("version"),
        "profile_approval_status": profile.get("approval_status"),
        "mandatory_compliant": (mandatory_sum["failed"] == 0),
        "summary": {
            "mandatory": mandatory_sum,
            "recommended": recommended_sum,
            "optional": optional_sum,
            "similarity_score_pct": sim_pct,
        },
        "checks": results,
    }
