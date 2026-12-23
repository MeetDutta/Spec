"""Multi-sample Template Profiler (pure stdlib — zero ML/AI dependencies).

Enforces explicit human approval before any document can be used as a training
reference. Extracts structural, typographical, layout, caption, numbering, and
length characteristics, separating common rules from optional variations and
reporting conflicts, supporting sample counts, confidence, and provenance.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from intelligence.document_model import ComplianceClass, UnifiedDocument


@dataclass
class ApprovedSample:
    """Explicitly approved reference document wrapper."""
    document: UnifiedDocument
    approved_by: str
    approved: bool = False
    approval_note: str = ""


@dataclass
class LearnedCharacteristic:
    key: str
    category: str
    proposed_value: Any
    classification: str  # MANDATORY | RECOMMENDED | OPTIONAL | SIMILARITY
    support_count: int
    total_samples: int
    confidence: float
    conflict_detected: bool
    observed_values: Dict[str, int] = field(default_factory=dict)
    source_samples: List[str] = field(default_factory=list)
    rationale: str = ""
    accepted: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "category": self.category,
            "proposed_value": self.proposed_value,
            "classification": self.classification,
            "support_count": self.support_count,
            "total_samples": self.total_samples,
            "confidence": self.confidence,
            "conflict_detected": self.conflict_detected,
            "observed_values": dict(self.observed_values),
            "source_samples": list(self.source_samples),
            "rationale": self.rationale,
            "accepted": self.accepted,
        }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _detect_numbering_pattern(headings: List[str]) -> Optional[str]:
    if not headings:
        return None
    roman = sum(1 for h in headings if re.match(r"^[IVX]+\.\s+", h))
    numeric = sum(1 for h in headings if re.match(r"^\d+(?:\.\d+)*\.?\s+", h))
    letter = sum(1 for h in headings if re.match(r"^[A-Z]\.\s+", h))
    counts = [("roman", roman), ("numeric", numeric), ("letter", letter)]
    best, best_cnt = max(counts, key=lambda x: x[1])
    return best if best_cnt > 0 else "unnumbered"


def _detect_caption_prefix(texts: List[str], kind: str) -> Optional[str]:
    pat = re.compile(r"^\s*(Figure|Fig\.)\s+\d+", re.I) if kind == "figure" else re.compile(r"^\s*(Table|TABLE)\s+(?:\d+|[IVX]+)")
    prefixes = Counter()
    for t in texts:
        m = pat.match(t)
        if m:
            prefixes[m.group(1)] += 1
    return prefixes.most_common(1)[0][0] if prefixes else None


def _classify_consensus(support: int, total: int, force_similarity: bool = False) -> Tuple[str, str]:
    if force_similarity:
        return ComplianceClass.SIMILARITY.value, "Statistical baseline from reference samples (never triggers mandatory violation)."
    if total == 1:
        # Safeguard: never treat a single sample as a universal mandatory rule!
        return ComplianceClass.RECOMMENDED.value, "Observed in only 1 approved sample; cannot promote to mandatory without consensus or admin approval."
    ratio = support / float(total)
    if support == total:
        return ComplianceClass.MANDATORY.value, f"Consistent across all {total}/{total} approved samples."
    if ratio >= 0.6:
        return ComplianceClass.RECOMMENDED.value, f"Observed in {support}/{total} approved samples (majority consensus, with variation)."
    return ComplianceClass.OPTIONAL.value, f"Observed in {support}/{total} approved samples (minority/optional variation)."


def learn_profile_from_samples(
    profile_id: str,
    profile_name: str,
    domain: str,
    samples: List[ApprovedSample],
) -> Dict[str, Any]:
    """Learn a draft profile strictly from explicitly approved reference samples."""
    if not samples:
        raise ValueError("At least one approved reference sample is required.")
    unapproved = [s.document.filename for s in samples if not s.approved or not (s.approved_by or "").strip()]
    if unapproved:
        raise ValueError(
            f"Refusing to learn from unapproved sample(s): {', '.join(unapproved)}. "
            "Explicit user/admin approval (approved=True, approved_by=...) is required."
        )

    docs = [s.document for s in samples]
    total = len(docs)
    sample_refs = [
        {
            "document_id": s.document.document_id,
            "filename": s.document.filename,
            "sha256": s.document.sha256,
            "format": s.document.format,
            "approved_by": s.approved_by,
            "approval_note": s.approval_note,
        }
        for s in samples
    ]

    characteristics: List[LearnedCharacteristic] = []
    conflicts: List[Dict[str, Any]] = []

    def add_scalar_char(key: str, category: str, values: List[Tuple[str, Any]], force_similarity: bool = False) -> None:
        present = [(fn, v) for fn, v in values if v is not None and v != ""]
        if not present:
            return
        counts = Counter(str(v) for _, v in present)
        top_str, top_count = counts.most_common(1)[0]
        # Recover typed representative value
        rep_val = next(v for _, v in present if str(v) == top_str)
        conflict = len(counts) > 1
        cls, rationale = _classify_consensus(top_count, total, force_similarity=force_similarity)
        sources = [fn for fn, v in present if str(v) == top_str]
        ch = LearnedCharacteristic(
            key=key,
            category=category,
            proposed_value=rep_val,
            classification=cls,
            support_count=top_count,
            total_samples=total,
            confidence=round(top_count / float(total), 3),
            conflict_detected=conflict,
            observed_values=dict(counts),
            source_samples=sources,
            rationale=rationale,
        )
        characteristics.append(ch)
        if conflict:
            conflicts.append({
                "key": key,
                "category": category,
                "observed_values": dict(counts),
                "note": f"Samples disagree on '{key}'; review before approving.",
            })

    # Format / extension
    add_scalar_char("allowed_extension", "format", [(d.filename, f".{d.format}") for d in docs])

    # Page geometry & margins (PDF / DOCX)
    widths = []
    heights = []
    orientations = []
    fonts = []
    font_sizes = []
    spacings = []
    indents = []
    has_headers = []
    has_footers = []
    numbering_styles = []
    fig_prefixes = []
    tbl_prefixes = []
    table_styles = []

    heading_sets: Counter = Counter()
    heading_sources: Dict[str, List[str]] = {}
    column_sets: Counter = Counter()
    column_sources: Dict[str, List[str]] = {}
    json_key_sets: Counter = Counter()
    word_counts: List[int] = []
    line_counts: List[int] = []

    for d in docs:
        st = d.stats()
        word_counts.append(st["word_count"])
        line_counts.append(len(d.blocks))

        pw = d.metadata.get("page_width_pt") or (d.pages[0].width_pt if d.pages else None)
        ph = d.metadata.get("page_height_pt") or (d.pages[0].height_pt if d.pages else None)
        ori = d.metadata.get("orientation") or (d.pages[0].orientation if d.pages else None)
        widths.append((d.filename, round(float(pw), 1) if pw else None))
        heights.append((d.filename, round(float(ph), 1) if ph else None))
        orientations.append((d.filename, ori))

        dom_font = d.metadata.get("dominant_font")
        dom_size = d.metadata.get("dominant_font_size_pt")
        if not dom_font:
            bf = Counter(b.font_name for b in d.blocks if b.font_name)
            dom_font = bf.most_common(1)[0][0] if bf else None
        if dom_size is None:
            bs = Counter(b.font_size_pt for b in d.blocks if b.font_size_pt is not None)
            dom_size = bs.most_common(1)[0][0] if bs else None
        fonts.append((d.filename, dom_font))
        font_sizes.append((d.filename, dom_size))

        sp = [b.line_spacing for b in d.blocks if b.line_spacing is not None]
        spacings.append((d.filename, round(sum(sp) / len(sp), 2) if sp else None))
        ind = [b.indent_left_pt for b in d.blocks if b.indent_left_pt is not None]
        indents.append((d.filename, round(sum(ind) / len(ind), 1) if ind else None))

        has_headers.append((d.filename, bool(d.headers)))
        has_footers.append((d.filename, bool(d.footers)))
        numbering_styles.append((d.filename, _detect_numbering_pattern(d.headings)))

        fig_caps = [f.caption for f in d.figures if f.caption]
        tbl_caps = [t.caption for t in d.tables if t.caption]
        fig_prefixes.append((d.filename, _detect_caption_prefix(fig_caps, "figure")))
        tbl_prefixes.append((d.filename, _detect_caption_prefix(tbl_caps, "table")))
        if d.tables:
            col_sig = sorted({t.col_count for t in d.tables if t.col_count})
            table_styles.append((d.filename, f"cols:{col_sig}"))
        else:
            table_styles.append((d.filename, None))

        for h in dict.fromkeys(h.strip() for h in d.headings if h.strip()):
            heading_sets[h] += 1
            heading_sources.setdefault(h, []).append(d.filename)
        for c in dict.fromkeys(c.strip() for c in d.columns if c.strip()):
            column_sets[c] += 1
            column_sources.setdefault(c, []).append(d.filename)
        for k in dict.fromkeys(d.json_keys):
            json_key_sets[k] += 1

    add_scalar_char("page_width_pt", "layout", widths)
    add_scalar_char("page_height_pt", "layout", heights)
    add_scalar_char("orientation", "layout", orientations)
    add_scalar_char("dominant_font", "typography", fonts)
    add_scalar_char("dominant_font_size_pt", "typography", font_sizes)
    add_scalar_char("avg_line_spacing", "typography", spacings)
    add_scalar_char("avg_indent_left_pt", "typography", indents)
    add_scalar_char("has_header", "header_footer", has_headers)
    add_scalar_char("has_footer", "header_footer", has_footers)
    add_scalar_char("numbering_style", "structure", numbering_styles)
    add_scalar_char("figure_caption_prefix", "captions", fig_prefixes)
    add_scalar_char("table_caption_prefix", "captions", tbl_prefixes)
    add_scalar_char("table_column_signature", "tables", table_styles, force_similarity=True)

    # Headings (required vs recommended vs optional)
    req_headings: List[str] = []
    opt_headings: List[str] = []
    for h, cnt in heading_sets.items():
        cls, rationale = _classify_consensus(cnt, total)
        characteristics.append(LearnedCharacteristic(
            key=f"section:{h}",
            category="sections",
            proposed_value=h,
            classification=cls,
            support_count=cnt,
            total_samples=total,
            confidence=round(cnt / float(total), 3),
            conflict_detected=(cnt < total),
            observed_values={"present": cnt, "absent": total - cnt},
            source_samples=heading_sources[h],
            rationale=rationale,
        ))
        if cls == ComplianceClass.MANDATORY.value:
            req_headings.append(h)
        else:
            opt_headings.append(h)

    # Columns & JSON keys
    req_cols: List[str] = []
    opt_cols: List[str] = []
    for c, cnt in column_sets.items():
        cls, rationale = _classify_consensus(cnt, total)
        characteristics.append(LearnedCharacteristic(
            key=f"column:{c}",
            category="columns",
            proposed_value=c,
            classification=cls,
            support_count=cnt,
            total_samples=total,
            confidence=round(cnt / float(total), 3),
            conflict_detected=(cnt < total),
            observed_values={"present": cnt, "absent": total - cnt},
            source_samples=column_sources[c],
            rationale=rationale,
        ))
        if cls == ComplianceClass.MANDATORY.value:
            req_cols.append(c)
        else:
            opt_cols.append(c)

    req_keys = [k for k, cnt in json_key_sets.items() if cnt == total and total >= 2]
    opt_keys = [k for k, cnt in json_key_sets.items() if k not in req_keys]

    # Length metrics strictly classified as SIMILARITY (never mandatory failure!)
    metrics = {
        "min_words": max(0, int(min(word_counts) * 0.5)),
        "max_words": int(max(word_counts) * 2.0) + 50,
        "avg_words": round(sum(word_counts) / float(total), 2),
        "avg_block_count": round(sum(line_counts) / float(total), 2),
        "classification": ComplianceClass.SIMILARITY.value,
    }

    return {
        "profile_id": profile_id,
        "profile_name": profile_name,
        "domain": domain,
        "version": 1,
        "approval_status": "DRAFT",
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "sample_count": total,
        "approved_samples": sample_refs,
        "allowed_extensions": sorted({f".{d.format}" for d in docs}),
        "structure": {
            "required_headings": req_headings,
            "optional_headings": opt_headings,
            "required_columns": req_cols,
            "optional_columns": opt_cols,
            "required_json_keys": req_keys,
            "optional_json_keys": opt_keys,
            "section_order_samples": [d.headings for d in docs if d.headings],
        },
        "metrics": metrics,
        "characteristics": [c.to_dict() for c in characteristics],
        "conflicts": conflicts,
        "outliers": detect_sample_outliers(samples),
        "change_history": [
            {"version": 1, "timestamp": _utc_now(), "action": "created_draft_from_approved_samples", "sample_count": total}
        ],
    }


def detect_sample_outliers(samples: List[ApprovedSample]) -> List[Dict[str, Any]]:
    """Pure-stdlib outlier detection across >= 3 approved samples (never drops samples)."""
    if len(samples) < 3:
        return []
    word_counts = [s.document.stats()["word_count"] for s in samples]
    sorted_wc = sorted(word_counts)
    n = len(sorted_wc)
    q1 = sorted_wc[n // 4]
    q3 = sorted_wc[(3 * n) // 4]
    iqr = max(1.0, float(q3 - q1))
    lo = q1 - 1.5 * iqr
    hi = q3 + 1.5 * iqr
    med = sorted_wc[n // 2]

    # Consensus heading set (>= 60% of samples)
    hc: Counter = Counter()
    for s in samples:
        for h in set(h.strip().lower() for h in s.document.headings if h.strip()):
            hc[h] += 1
    consensus_headings = {h for h, cnt in hc.items() if cnt / float(len(samples)) >= 0.6}

    outliers: List[Dict[str, Any]] = []
    for s, wc in zip(samples, word_counts):
        reasons: List[str] = []
        if wc < lo or wc > hi:
            reasons.append(f"word_count={wc} outside IQR band [{lo:.1f}, {hi:.1f}] (median={med})")
        if len(consensus_headings) >= 2:
            present = {h.strip().lower() for h in s.document.headings if h.strip()}
            missing = sorted(consensus_headings - present)
            if len(missing) >= max(1, len(consensus_headings) // 2 + 1):
                reasons.append(f"missing consensus heading(s): {', '.join(missing[:4])}")
        if reasons:
            outliers.append({
                "document_id": s.document.document_id,
                "filename": s.document.filename,
                "reasons": reasons,
                "confidence": round(min(0.95, 0.60 + 0.15 * len(reasons)), 2),
                "action": "flagged_for_admin_review_only",
            })
    return outliers
