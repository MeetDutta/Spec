"""Controlled, deterministic finding deduplication for SpecGuard Phase 3.

Consolidates findings ONLY when rule semantics, normalized location, and
normalized detected evidence agree. Never merges unrelated findings merely
because they share a page. Preserves every contributing engine ID, rule ID,
and original finding verbatim, and records why items were merged or kept separate.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from engines.schemas import ConsolidatedFinding, NormalizedFinding

# Canonical semantic equivalence groups for intentional overlap between
# reference engines and preserved SpecGuard analyzers.
_SEMANTIC_ALIASES = {
    "duplicate_word": "duplicate_consecutive_word",
    "multiple_spaces": "multiple_consecutive_spaces",
    "unit_spacing": "missing_unit_space",
    "trailing_whitespace": "trailing_whitespace",
    "leading_trailing_whitespace": "trailing_whitespace",
    "repeated_punctuation": "repeated_punctuation",
    "toc_page_drift": "toc_page_mismatch",
    "section_numbering_jump": "heading_sequence_jump",
}

_SEVERITY_RANK = {
    "critical": 5,
    "high": 4,
    "medium": 3,
    "low": 2,
    "informational": 1,
}


def _norm_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip().casefold()


def _semantic_key(finding: NormalizedFinding) -> str:
    """Derive a conservative semantic check key without conflating distinct defects."""
    explicit = finding.raw_metadata.get("semantic_key")
    if explicit:
        base = str(explicit).strip().casefold()
        return _SEMANTIC_ALIASES.get(base, base)

    desc = _norm_text(finding.description)
    title = _norm_text(finding.title)
    combined = f"{title} {desc}"

    if "duplicate consecutive word" in combined or "repeated consecutive word" in combined:
        return "duplicate_consecutive_word"
    if "multiple consecutive spaces" in combined:
        return "multiple_consecutive_spaces"
    if "repeated punctuation" in combined:
        return "repeated_punctuation"
    if "missing space between numeric value" in combined or "separating space between the numeric value" in combined:
        return "missing_unit_space"
    if "trailing whitespace" in combined:
        return "trailing_whitespace"
    if "toc page" in combined and ("differs" in combined or "drift" in combined or "mismatch" in combined):
        return "toc_page_mismatch"
    if "numbering" in combined and "jump" in combined:
        return "heading_sequence_jump"

    # Default: do NOT collapse unrelated rules across engines
    return f"rule:{finding.rule_id.casefold()}"


def _location_key(finding: NormalizedFinding) -> str:
    """Conservative location key: prefers exact block/span, else page+location text."""
    span = finding.source_span or {}
    if "block_idx" in span:
        return f"blk:{span['block_idx']}"
    if finding.page_number is not None and finding.location:
        return f"p:{finding.page_number}|loc:{_norm_text(finding.location)}"
    if finding.page_number is not None:
        return f"p:{finding.page_number}"
    if finding.location:
        return f"loc:{_norm_text(finding.location)}"
    return "doc"


def _signature(finding: NormalizedFinding) -> Tuple[str, str, str]:
    ev = _norm_text(finding.detected_value or finding.evidence)
    return (_location_key(finding), _semantic_key(finding), ev)


def _pick_primary(group: List[NormalizedFinding]) -> NormalizedFinding:
    """Pick the richest, highest-severity finding deterministically."""
    def score(f: NormalizedFinding) -> Tuple[int, int, int, str, str]:
        has_bbox = 1 if (f.bbox or f.bounding_boxes) else 0
        has_ref = 1 if f.standard_reference else 0
        sev = _SEVERITY_RANK.get(str(f.severity).casefold(), 0)
        return (sev, has_bbox, has_ref, f.engine_id, f.finding_id)

    return sorted(group, key=score, reverse=True)[0]


def deduplicate_findings(
    findings: List[NormalizedFinding],
) -> Tuple[List[ConsolidatedFinding], List[Dict[str, Any]]]:
    """Deterministically consolidate duplicate findings while preserving full provenance."""
    buckets: Dict[Tuple[str, str, str], List[NormalizedFinding]] = {}
    order: List[Tuple[str, str, str]] = []

    for f in findings:
        sig = _signature(f)
        if sig not in buckets:
            buckets[sig] = []
            order.append(sig)
        buckets[sig].append(f)

    consolidated: List[ConsolidatedFinding] = []
    decisions: List[Dict[str, Any]] = []

    for idx, sig in enumerate(order, start=1):
        group = buckets[sig]
        primary = _pick_primary(group)
        engine_ids = sorted({f.engine_id for f in group})
        rule_ids = sorted({f.rule_id for f in group})
        cid = f"CF-{idx:04d}"

        if len(group) == 1:
            reason = "unique: no matching (location, semantic_key, evidence) signature"
        else:
            reason = f"merged {len(group)} findings sharing location='{sig[0]}', semantic='{sig[1]}', evidence='{sig[2][:60]}'"

        consolidated.append(ConsolidatedFinding(
            consolidated_id=cid,
            primary_finding=primary,
            contributing_engine_ids=engine_ids,
            contributing_rule_ids=rule_ids,
            original_findings=list(group),
            merge_reason=reason,
        ))
        decisions.append({
            "consolidated_id": cid,
            "action": "merged" if len(group) > 1 else "kept_separate",
            "count": len(group),
            "signature": {"location": sig[0], "semantic": sig[1], "evidence": sig[2][:80]},
            "engine_ids": engine_ids,
            "rule_ids": rule_ids,
            "reason": reason,
        })

    return consolidated, decisions
