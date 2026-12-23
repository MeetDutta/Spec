"""Dedicated adapters for all 10 DocReady Offline v2.2.0 engines + Contextual Intelligence.

Preserves original engine behavior verbatim and retains all coordinates, block
spans, excerpts, and confidence labels without fabricating missing metadata.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from engines.adapters.base import EngineAdapter
from engines.reference_core.intelligence import run_intelligence_checks
from engines.reference_core.models import DocBlock
from engines.reference_core.suite import run_all_engines
from engines.schemas import (
    DocBlockView,
    EngineInput,
    NormalizedFinding,
    ProvenanceStatus,
)

_ENGINE_META: List[Tuple[str, str, str, str, str, Tuple[str, ...], bool]] = [
    # (ref_key, engine_id, display_name, rule_id, category, req_caps, is_required)
    ("formatting", "ref.formatting", "DocReady Formatting Engine", "REF-FMT-001", "Formatting", ("blocks",), True),
    ("hierarchy", "ref.hierarchy", "DocReady Structural Hierarchy Engine", "REF-HIER-001", "Structure", ("blocks",), True),
    ("toc_table", "ref.toc_table", "DocReady TOC & Table Engine", "REF-TOC-001", "Table of Contents", ("blocks",), True),
    ("grammar_vocab", "ref.grammar_vocab", "DocReady Grammar & Vocabulary Engine", "REF-GRM-001", "Grammar & Spelling", ("blocks",), True),
    ("unit_param", "ref.unit_param", "DocReady Unit & Parameter Engine", "REF-UNIT-001", "Engineering Parameter", ("blocks",), True),
    ("template", "ref.template", "DocReady Template Compliance Engine", "REF-TMPL-001", "Template Compliance", ("blocks", "template_profile"), False),
    ("ambiguity", "ref.ambiguity", "DocReady Ambiguity Detection Engine", "REF-AMB-001", "Semantic Ambiguity", ("blocks",), True),
    ("consistency", "ref.consistency", "DocReady Consistency Engine", "REF-CON-001", "Logical Consistency", ("blocks",), True),
    ("standards", "ref.standards", "DocReady Standards Notation Engine", "REF-STD-001", "Standards Notation", ("blocks",), True),
    ("duplicate_content", "ref.duplicate_content", "DocReady Duplicate Content Engine", "REF-DUP-001", "Duplicate Content", ("blocks",), True),
]

_INTEL_RULE_MAP = {
    "numeric_validation": "CTX-DATE-001",
    "cross_reference": "CTX-XREF-001",
    "consistency": "CTX-MEAS-001",
    "grammar_vocab": "CTX-GRAM-001",
    "unit_param": "REF-UNIT-001",
    "hierarchy": "CTX-NUM-001",
    "formatting": "CTX-WS-001",
}


def _to_doc_blocks(views: List[DocBlockView]) -> List[DocBlock]:
    return [DocBlock(b.block_id, b.location, b.text, dict(b.meta or {})) for b in views]


def _bbox_dict_from_meta(meta: dict) -> Optional[Dict[str, float]]:
    raw = meta.get("bbox")
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        return {"x0": float(raw[0]), "y0": float(raw[1]), "x1": float(raw[2]), "y1": float(raw[3])}
    if isinstance(raw, dict) and {"x0", "y0", "x1", "y1"}.issubset(raw.keys()):
        return {k: float(raw[k]) for k in ("x0", "y0", "x1", "y1")}
    return None


def _excerpt_for_original(block_text: str, original: str) -> Optional[str]:
    if not block_text:
        return None
    if original and original.casefold() in block_text.casefold():
        pos = block_text.casefold().find(original.casefold())
        start = max(0, pos - 60)
        end = min(len(block_text), pos + len(original) + 60)
        return ("…" if start else "") + block_text[start:end].strip() + ("…" if end < len(block_text) else "")
    return block_text[:140].strip() + ("…" if len(block_text) > 140 else "")


def _infer_semantic_key(reason: str) -> Optional[str]:
    low = (reason or "").lower()
    if "duplicate consecutive word" in low or "repeated consecutive word" in low:
        return "duplicate_consecutive_word"
    if "multiple consecutive spaces" in low:
        return "multiple_consecutive_spaces"
    if "repeated punctuation" in low:
        return "repeated_punctuation"
    if "missing space between numeric value" in low or "separating space between the numeric value" in low:
        return "missing_unit_space"
    if "trailing whitespace" in low or "leading or trailing whitespace" in low:
        return "trailing_whitespace"
    if "toc page reference" in low:
        return "toc_page_mismatch"
    if "numbering" in low and "jump" in low:
        return "heading_sequence_jump"
    return None


class ReferenceEngineAdapter(EngineAdapter):
    """Wraps a single DocReady Offline v2.2.0 deterministic engine."""

    engine_version = "2.2.0"
    source_suite = "reference"
    supported_doc_types = ("docx", "pdf", "xlsx", "csv", "txt", "md", "json")

    def __init__(
        self,
        ref_key: str,
        engine_id: str,
        engine_name: str,
        rule_id: str,
        category: str,
        required_capabilities: Tuple[str, ...],
        required: bool = True,
    ):
        self.ref_key = ref_key
        self.engine_id = engine_id
        self.engine_name = engine_name
        self.rule_id = rule_id
        self.category = category
        self.required_capabilities = required_capabilities
        self.required = required

    def _execute(self, engine_input: EngineInput) -> Tuple[List[NormalizedFinding], int]:
        blocks = _to_doc_blocks(engine_input.blocks)
        raw_errors = run_all_engines(
            blocks=blocks,
            enabled_engines={self.ref_key},
            template_profile=engine_input.template_profile,
            include_intelligence=False,  # Executed cleanly via ContextualIntelligenceAdapter
        )
        findings: List[NormalizedFinding] = []
        for idx, err in enumerate(raw_errors, start=1):
            block = blocks[err.block_idx] if 0 <= err.block_idx < len(blocks) else None
            meta = block.meta if block else {}
            bbox = _bbox_dict_from_meta(meta)
            page_num = int(meta["page"]) if meta.get("page") is not None else None
            span = {
                "block_idx": err.block_idx,
                "block_id": block.block_id if block else None,
            }
            for extra_key in ("t", "r", "sheet", "path", "start_line", "col", "pdf_block_no"):
                if extra_key in meta:
                    span[extra_key] = meta[extra_key]

            provenance = (
                ProvenanceStatus.TEMPLATE_PROFILE.value
                if self.ref_key == "template"
                else (
                    ProvenanceStatus.LEGACY_SPEC_HEURISTIC.value
                    if self.ref_key == "standards"
                    else ProvenanceStatus.DETERMINISTIC_RULE.value
                )
            )
            sem_key = _infer_semantic_key(err.reason)
            findings.append(NormalizedFinding(
                finding_id=f"{self.engine_id}:{err.error_id}",
                rule_id=self.rule_id,
                engine_id=self.engine_id,
                document_id=engine_input.document_id,
                title=f"{self.engine_name}: {err.err_type}",
                description=err.reason,
                severity=str(err.confidence),
                category=self.category,
                page_number=page_num,
                location=err.location,
                bbox=bbox,
                bounding_boxes=[bbox] if bbox else [],
                source_span=span,
                detected_value=err.original,
                expected_value=err.probable,  # None when engine gave no probable correction
                evidence=err.original,
                source_excerpt=_excerpt_for_original(block.text if block else "", err.original or ""),
                confidence=None,  # DocReady emits High/Medium/Low labels, not numeric probability
                confidence_label=str(err.confidence),
                suggested_correction=err.probable,
                standard_reference=None,  # Never fabricate standard clause references
                provenance_source=f"DocReady Offline v2.2.0 engines/suite.py ({self.ref_key})",
                provenance_status=provenance,
                is_demo=False,
                is_contextual=self.ref_key in {"ambiguity", "consistency"},
                engine_version=self.engine_version,
                diagnostic={"source_error_id": err.error_id, "engine_key": self.ref_key},
                raw_metadata={
                    "semantic_key": sem_key,
                    "original_block_meta": dict(meta),
                },
            ))
        return findings, len(blocks)


class ContextualIntelligenceAdapter(EngineAdapter):
    """Wraps DocReady engines/intelligence.py as an explicit contextual check engine."""

    engine_id = "ref.contextual_intelligence"
    engine_name = "DocReady Contextual Intelligence Engine"
    engine_version = "2.2.0"
    source_suite = "contextual"
    supported_doc_types = ("docx", "pdf", "xlsx", "csv", "txt", "md", "json")
    required_capabilities = ("blocks",)
    required = True

    def _execute(self, engine_input: EngineInput) -> Tuple[List[NormalizedFinding], int]:
        blocks = _to_doc_blocks(engine_input.blocks)
        raw_items = run_intelligence_checks(blocks, validation_profile=engine_input.template_profile)
        findings: List[NormalizedFinding] = []
        for seq, item in enumerate(raw_items, start=1):
            bidx = int(item["block_idx"])
            block = blocks[bidx] if 0 <= bidx < len(blocks) else None
            meta = block.meta if block else {}
            bbox = _bbox_dict_from_meta(meta)
            page_num = int(meta["page"]) if meta.get("page") is not None else None
            cat = str(item["category"])
            reason = str(item["reason"])

            # Assign precise contextual rule ID without fabricating standards clauses
            if "calendar date" in reason.lower():
                rule_id = "CTX-DATE-001"
            elif "percentage" in reason.lower():
                rule_id = "CTX-PCT-001"
            elif "profile's configured" in reason.lower():
                rule_id = "CTX-LIMIT-001"
            elif "capitalization" in reason.lower():
                rule_id = "CTX-CASE-001"
            elif "trailing whitespace" in reason.lower():
                rule_id = "CTX-WS-001"
            elif "same hierarchy level jump" in reason.lower():
                rule_id = "CTX-NUM-001"
            else:
                rule_id = _INTEL_RULE_MAP.get(cat, "CTX-GRAM-001")

            findings.append(NormalizedFinding(
                finding_id=f"{self.engine_id}:CTX-{seq:04d}",
                rule_id=rule_id,
                engine_id=self.engine_id,
                document_id=engine_input.document_id,
                title=f"Contextual Check: {cat.replace('_', ' ').title()}",
                description=reason,
                severity=str(item["severity"]),
                category=cat,
                page_number=page_num,
                location=block.location if block else "Document",
                bbox=bbox,
                bounding_boxes=[bbox] if bbox else [],
                source_span={
                    "block_idx": bidx,
                    "block_id": block.block_id if block else None,
                },
                detected_value=item.get("original"),
                expected_value=item.get("suggestion"),
                evidence=item.get("original"),
                source_excerpt=_excerpt_for_original(block.text if block else "", str(item.get("original") or "")),
                confidence=None,
                confidence_label=str(item["severity"]),
                suggested_correction=item.get("suggestion"),
                standard_reference=None,
                provenance_source="DocReady Offline v2.2.0 engines/intelligence.py",
                provenance_status=(
                    ProvenanceStatus.TEMPLATE_PROFILE.value
                    if rule_id == "CTX-LIMIT-001"
                    else ProvenanceStatus.HEURISTIC_CONTEXTUAL.value
                ),
                is_demo=False,
                is_contextual=True,
                engine_version=self.engine_version,
                diagnostic={"contextual_category": cat},
                raw_metadata={
                    "semantic_key": _infer_semantic_key(reason),
                    "original_block_meta": dict(meta),
                },
            ))
        return findings, len(blocks)


def build_reference_adapters() -> List[EngineAdapter]:
    adapters: List[EngineAdapter] = [
        ReferenceEngineAdapter(*meta) for meta in _ENGINE_META
    ]
    adapters.append(ContextualIntelligenceAdapter())
    return adapters
