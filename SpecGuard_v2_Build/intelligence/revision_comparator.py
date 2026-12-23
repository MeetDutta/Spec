"""Phase 6 Enhanced Revision Comparator for 7-format `UnifiedDocument`.

Reuses `specguard.analyzers.engineering.UnitNormalizer` for SI-aware numerical
comparison and preserves full before/after evidence without ever mutating
source documents. Harmless whitespace-only changes are ignored as major diffs.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from intelligence.document_model import UnifiedDocument
from specguard.analyzers.engineering import UnitNormalizer

_SPEC_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9 _/-]{2,36}?)\s*(?::|=|\bis\b)\s*"
    r"([+-]?\d+(?:\.\d+)?)\s*"
    r"(MPa|kPa|Pa|bar|psi|kV|mV|V|kA|mA|A|kW|MW|W|kHz|MHz|Hz|mm|cm|m|μm|um|in|°C|°F|K|Nm|kg|g|s|ms|%)",
    re.IGNORECASE,
)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _norm_unit_val(val: float, unit: str) -> Tuple[float, str, bool]:
    u_low = unit.lower().strip().replace(" ", "")
    if u_low in {"°c", "degc"}:
        return val, "°C", True
    if u_low in {"°f", "degf"}:
        return (val - 32.0) * 5.0 / 9.0, "°C", True
    nv, nu = UnitNormalizer.normalize(val, unit)
    known = nu != unit or u_low in {
        "v", "kv", "mv", "a", "ka", "ma", "hz", "khz", "w", "kw", "mw",
        "bar", "mpa", "kpa", "psi", "mm", "m", "cm", "um", "μm", "in",
    }
    return nv, nu, known


@dataclass
class RevisionChange:
    change_category: str  # section | heading | paragraph | numeric_value | unit_change | table | caption | figure | formatting
    change_type: str      # added | removed | modified | moved
    severity: str         # high | medium | low | info
    identifier: str
    description: str
    before: Optional[str] = None
    after: Optional[str] = None
    location_before: Optional[str] = None
    location_after: Optional[str] = None
    similarity: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RevisionComparisonReport:
    doc_a_id: str
    doc_b_id: str
    doc_a_name: str
    doc_b_name: str
    overall_similarity: float
    whitespace_only_diffs_ignored: int
    changes: List[RevisionChange] = field(default_factory=list)
    summary_counts: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "doc_a_id": self.doc_a_id,
            "doc_b_id": self.doc_b_id,
            "doc_a_name": self.doc_a_name,
            "doc_b_name": self.doc_b_name,
            "overall_similarity": round(self.overall_similarity, 4),
            "whitespace_only_diffs_ignored": self.whitespace_only_diffs_ignored,
            "summary_counts": dict(self.summary_counts),
            "changes": [c.to_dict() for c in self.changes],
        }


def compare_unified_documents(doc_a: UnifiedDocument, doc_b: UnifiedDocument) -> RevisionComparisonReport:
    """Compare two `UnifiedDocument` revisions with SI-aware value/unit diffing."""
    changes: List[RevisionChange] = []
    ws_ignored = 0

    # 1. Sections & Heading hierarchy shifts
    head_a = { _norm_ws(b.text).casefold(): b for b in doc_a.blocks if b.kind == "heading" and _norm_ws(b.text) }
    head_b = { _norm_ws(b.text).casefold(): b for b in doc_b.blocks if b.kind == "heading" and _norm_ws(b.text) }
    for key, ba in head_a.items():
        if key not in head_b:
            changes.append(RevisionChange(
                "section", "removed", "high", ba.block_id,
                f"Section removed: '{_norm_ws(ba.text)}'",
                before=_norm_ws(ba.text), after=None,
                location_before=ba.location, location_after="Not present",
            ))
        else:
            bb = head_b[key]
            if ba.heading_level and bb.heading_level and ba.heading_level != bb.heading_level:
                changes.append(RevisionChange(
                    "heading", "modified", "medium", bb.block_id,
                    f"Heading level changed H{ba.heading_level} → H{bb.heading_level} for '{_norm_ws(bb.text)}'",
                    before=f"H{ba.heading_level}: {_norm_ws(ba.text)}",
                    after=f"H{bb.heading_level}: {_norm_ws(bb.text)}",
                    location_before=ba.location, location_after=bb.location,
                ))
    for key, bb in head_b.items():
        if key not in head_a:
            changes.append(RevisionChange(
                "section", "added", "medium", bb.block_id,
                f"Section added: '{_norm_ws(bb.text)}'",
                before=None, after=_norm_ws(bb.text),
                location_before="Not present", location_after=bb.location,
            ))

    # 2. Paragraphs (whitespace-normalized; track ignored whitespace-only diffs)
    raw_pa = [b.text for b in doc_a.blocks if b.kind == "paragraph" and b.text.strip()]
    raw_pb = [b.text for b in doc_b.blocks if b.kind == "paragraph" and b.text.strip()]
    norm_pa = [_norm_ws(t) for t in raw_pa]
    norm_pb = [_norm_ws(t) for t in raw_pb]

    for a, b in zip(raw_pa, raw_pb):
        if a != b and _norm_ws(a) == _norm_ws(b):
            ws_ignored += 1

    pm = difflib.SequenceMatcher(None, norm_pa, norm_pb)
    for tag, i1, i2, j1, j2 in pm.get_opcodes():
        if tag == "replace":
            before_s = " | ".join(norm_pa[i1:i2])
            after_s = " | ".join(norm_pb[j1:j2])
            sim = round(difflib.SequenceMatcher(None, before_s, after_s).ratio(), 3)
            changes.append(RevisionChange(
                "paragraph", "modified", "medium" if sim < 0.92 else "low", f"P-{i1 + 1}",
                f"Modified paragraph block ({i2 - i1} → {j2 - j1})",
                before=before_s[:300], after=after_s[:300],
                location_before=f"Paragraph {i1 + 1}", location_after=f"Paragraph {j1 + 1}",
                similarity=sim,
            ))
        elif tag == "delete":
            changes.append(RevisionChange(
                "paragraph", "removed", "medium", f"P-DEL-{i1 + 1}",
                f"Removed {i2 - i1} paragraph(s)",
                before=" | ".join(norm_pa[i1:i2])[:300], after=None,
                location_before=f"Paragraph {i1 + 1}", location_after="Not present",
            ))
        elif tag == "insert":
            changes.append(RevisionChange(
                "paragraph", "added", "low", f"P-INS-{j1 + 1}",
                f"Added {j2 - j1} paragraph(s)",
                before=None, after=" | ".join(norm_pb[j1:j2])[:300],
                location_before="Not present", location_after=f"Paragraph {j1 + 1}",
            ))

    # 3. Numerical value & unit changes (SI-aware)
    def extract_specs(doc: UnifiedDocument) -> Dict[str, Tuple[float, str, str, str]]:
        out: Dict[str, Tuple[float, str, str, str]] = {}
        for b in doc.blocks:
            for m in _SPEC_RE.finditer(b.text):
                k = _norm_ws(m.group(1)).lower()
                if k in {"figure", "table", "section", "page", "rev", "version"}:
                    continue
                out.setdefault(k, (float(m.group(2)), m.group(3), _norm_ws(m.group(0)), b.location))
        return out

    sa = extract_specs(doc_a)
    sb = extract_specs(doc_b)
    for k in sorted(set(sa) & set(sb)):
        va, ua, raw_a, loc_a = sa[k]
        vb, ub, raw_b, loc_b = sb[k]
        na, nua, ka = _norm_unit_val(va, ua)
        nb, nub, kb = _norm_unit_val(vb, ub)
        if ua != ub:
            equiv = ka and kb and nua == nub and abs(na - nb) / max(1.0, abs(na), abs(nb)) <= 0.01
            changes.append(RevisionChange(
                "unit_change", "modified", "info" if equiv else "high", k,
                f"Unit changed for '{k}': {ua} → {ub}" + (" (physically equivalent)" if equiv else " (value ALSO changed)"),
                before=raw_a, after=raw_b, location_before=loc_a, location_after=loc_b,
                metadata={"physically_equivalent": equiv},
            ))
        elif abs(va - vb) > 1e-9:
            changes.append(RevisionChange(
                "numeric_value", "modified", "high", k,
                f"Numerical value changed for '{k}': {va} {ua} → {vb} {ub}",
                before=raw_a, after=raw_b, location_before=loc_a, location_after=loc_b,
                metadata={"delta": round(vb - va, 6), "unit": ub},
            ))

    # 4. Tables & cell diffs
    ta_map = { _norm_ws(t.caption or t.table_id).casefold(): t for t in doc_a.tables }
    tb_map = { _norm_ws(t.caption or t.table_id).casefold(): t for t in doc_b.tables }
    for key, ta in ta_map.items():
        if key not in tb_map:
            changes.append(RevisionChange(
                "table", "removed", "high", ta.table_id,
                f"Table removed: '{ta.caption or ta.table_id}'",
                before=f"{ta.row_count}×{ta.col_count}", after=None,
                location_before=f"Page {ta.page_number}" if ta.page_number else ta.table_id,
            ))
        else:
            tb = tb_map[key]
            cell_a = [[_norm_ws(c) for c in r] for r in ta.rows]
            cell_b = [[_norm_ws(c) for c in r] for r in tb.rows]
            if cell_a != cell_b:
                changes.append(RevisionChange(
                    "table", "modified", "high", tb.table_id,
                    f"Table content changed: '{tb.caption or tb.table_id}' ({ta.row_count}×{ta.col_count} → {tb.row_count}×{tb.col_count})",
                    before=str(cell_a[:3])[:200], after=str(cell_b[:3])[:200],
                    location_before=f"Page {ta.page_number}" if ta.page_number else ta.table_id,
                    location_after=f"Page {tb.page_number}" if tb.page_number else tb.table_id,
                ))
    for key, tb in tb_map.items():
        if key not in ta_map:
            changes.append(RevisionChange(
                "table", "added", "medium", tb.table_id,
                f"Table added: '{tb.caption or tb.table_id}'",
                before=None, after=f"{tb.row_count}×{tb.col_count}",
                location_after=f"Page {tb.page_number}" if tb.page_number else tb.table_id,
            ))

    # 5. Figures & captions
    fa_map = { f.figure_id: f for f in doc_a.figures }
    fb_map = { f.figure_id: f for f in doc_b.figures }
    for fid, fa in fa_map.items():
        if fid not in fb_map:
            changes.append(RevisionChange("figure", "removed", "medium", fid, f"Figure removed: {fa.caption or fid}", before=fa.caption or fid))
        elif _norm_ws(fa.caption or "") != _norm_ws(fb_map[fid].caption or ""):
            changes.append(RevisionChange(
                "caption", "modified", "low", fid,
                f"Figure caption changed for {fid}",
                before=fa.caption, after=fb_map[fid].caption,
            ))
    for fid, fb in fb_map.items():
        if fid not in fa_map:
            changes.append(RevisionChange("figure", "added", "low", fid, f"Figure added: {fb.caption or fid}", after=fb.caption or fid))

    # 6. Formatting regressions (dominant font, font size, headers/footers, OCR quality)
    def dom_style(doc: UnifiedDocument) -> Tuple[Optional[str], Optional[float]]:
        fonts = Counter(b.font_name for b in doc.blocks if b.font_name)
        sizes = Counter(b.font_size_pt for b in doc.blocks if b.font_size_pt is not None)
        return (fonts.most_common(1)[0][0] if fonts else None, sizes.most_common(1)[0][0] if sizes else None)

    fa_font, fa_sz = dom_style(doc_a)
    fb_font, fb_sz = dom_style(doc_b)
    if fa_font and fb_font and fa_font != fb_font:
        changes.append(RevisionChange(
            "formatting", "modified", "low", "dominant_font",
            f"Dominant font changed: {fa_font} → {fb_font}",
            before=fa_font, after=fb_font,
        ))
    if fa_sz is not None and fb_sz is not None and abs(fa_sz - fb_sz) >= 1.0:
        changes.append(RevisionChange(
            "formatting", "modified", "low", "dominant_font_size",
            f"Dominant font size changed: {fa_sz}pt → {fb_sz}pt",
            before=f"{fa_sz}pt", after=f"{fb_sz}pt",
        ))
    if doc_a.headers and not doc_b.headers:
        changes.append(RevisionChange("formatting", "removed", "medium", "headers", "Document headers removed in revision", before=str(doc_a.headers[:2]), after="None"))
    if doc_a.footers and not doc_b.footers:
        changes.append(RevisionChange("formatting", "removed", "medium", "footers", "Document footers removed in revision", before=str(doc_a.footers[:2]), after="None"))

    full_a = " ".join(norm_pa)
    full_b = " ".join(norm_pb)
    overall_sim = difflib.SequenceMatcher(None, full_a, full_b).ratio() if (full_a or full_b) else 1.0
    counts = dict(Counter(c.change_category for c in changes))

    return RevisionComparisonReport(
        doc_a_id=doc_a.document_id,
        doc_b_id=doc_b.document_id,
        doc_a_name=doc_a.filename,
        doc_b_name=doc_b.filename,
        overall_similarity=overall_sim,
        whitespace_only_diffs_ignored=ws_ignored,
        changes=changes,
        summary_counts=counts,
    )
