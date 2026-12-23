"""Unified schemas for SpecGuard Phase 3 Verification Engine.

Preserves original engine evidence, coordinates, spans, and provenance verbatim.
Never manufactures missing coordinates, confidence values, expected values, or
standard references.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class EngineStatus(str, Enum):
    PASS = "PASS"        # Executed cleanly, 0 findings
    FAIL = "FAIL"        # Executed cleanly, >=1 finding reported
    SKIPPED = "SKIPPED"  # Intentionally skipped (unsupported type / disabled / missing required context)
    ERROR = "ERROR"      # Exception, timeout, or invalid input


class VerificationCompleteness(str, Enum):
    COMPLETE = "COMPLETE"  # All required engines executed without ERROR or required SKIPPED
    PARTIAL = "PARTIAL"    # One or more engines errored or required engines were skipped
    FAILED = "FAILED"      # Pipeline could not execute any required engine


class ProvenanceStatus(str, Enum):
    DETERMINISTIC_RULE = "DETERMINISTIC_RULE"
    HEURISTIC_CONTEXTUAL = "HEURISTIC_CONTEXTUAL"
    VERIFIED_STANDARD = "VERIFIED_STANDARD"
    DEMO_UNVERIFIED = "DEMO_UNVERIFIED"
    TEMPLATE_PROFILE = "TEMPLATE_PROFILE"
    LEGACY_SPEC_HEURISTIC = "LEGACY_SPEC_HEURISTIC"
    # Phase 6 explicit traceability taxonomy
    VERIFIED_REQUIREMENT = "VERIFIED_REQUIREMENT"
    INTERNAL_TEMPLATE_REQUIREMENT = "INTERNAL_TEMPLATE_REQUIREMENT"
    RECOMMENDATION = "RECOMMENDATION"
    UNVERIFIED_RULE = "UNVERIFIED_RULE"
    NOT_EVALUATED = "NOT_EVALUATED"


@dataclass
class DocBlockView:
    """Lightweight format-neutral text block (mirrors DocReady DocBlock, BOM-free)."""
    block_id: str
    location: str
    text: str
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class EngineInput:
    """Unified input container passed to every engine adapter.

    Either `blocks` (reference DocBlockView list) or `document_model` (legacy
    SpecGuard DocumentModel) or both may be populated. Adapters declare which
    representation they require and skip cleanly when unavailable.
    """
    document_id: str
    doc_type: str  # lowercase extension without dot, e.g. "pdf", "docx", "txt", "xlsx", "csv", "md", "json"
    filename: str = ""
    blocks: List[DocBlockView] = field(default_factory=list)
    document_model: Optional[Any] = None  # specguard.core.models.DocumentModel
    template_profile: Optional[Dict[str, Any]] = None
    domain: Optional[str] = None
    context: Dict[str, Any] = field(default_factory=dict)
    include_demo_rules: bool = False
    enabled_engines: Optional[set] = None


@dataclass
class NormalizedFinding:
    """Single canonical finding schema preserving all source evidence & provenance."""
    finding_id: str
    rule_id: str
    engine_id: str
    document_id: str
    title: str
    description: str
    severity: str
    category: str

    # Source location (strictly None when not provided by engine)
    page_number: Optional[int] = None
    location: Optional[str] = None
    bbox: Optional[Dict[str, float]] = None
    bounding_boxes: List[Dict[str, float]] = field(default_factory=list)
    source_span: Optional[Dict[str, Any]] = None  # e.g. block_idx, block_id, start_char, end_char, table/row

    # Values & evidence (strictly None when not provided by engine)
    detected_value: Optional[str] = None
    expected_value: Optional[str] = None
    evidence: Optional[str] = None
    source_excerpt: Optional[str] = None
    confidence: Optional[float] = None
    confidence_label: Optional[str] = None
    suggested_correction: Optional[str] = None

    # Provenance & standards metadata
    standard_reference: Optional[str] = None
    standard_edition: Optional[str] = None
    standard_clause: Optional[str] = None
    verification_method: Optional[str] = None
    required_evidence: Optional[str] = None
    requirement_class: Optional[str] = None  # VERIFIED_REQUIREMENT | INTERNAL_TEMPLATE_REQUIREMENT | RECOMMENDATION | UNVERIFIED_RULE | NOT_EVALUATED
    provenance_source: str = ""
    provenance_status: str = ProvenanceStatus.DETERMINISTIC_RULE.value
    is_demo: bool = False
    is_contextual: bool = False
    priority_score: Optional[float] = None

    # Diagnostics & raw payload preservation
    engine_version: str = "1.0.0"
    diagnostic: Dict[str, Any] = field(default_factory=dict)
    raw_metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ConsolidatedFinding:
    """Deduplicated view preserving every contributing engine, rule, and raw finding."""
    consolidated_id: str
    primary_finding: NormalizedFinding
    contributing_engine_ids: List[str] = field(default_factory=list)
    contributing_rule_ids: List[str] = field(default_factory=list)
    original_findings: List[NormalizedFinding] = field(default_factory=list)
    merge_reason: str = "unique"

    @property
    def merged_count(self) -> int:
        return len(self.original_findings)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "consolidated_id": self.consolidated_id,
            "merged_count": self.merged_count,
            "merge_reason": self.merge_reason,
            "contributing_engine_ids": list(self.contributing_engine_ids),
            "contributing_rule_ids": list(self.contributing_rule_ids),
            "primary_finding": self.primary_finding.to_dict(),
            "original_findings": [f.to_dict() for f in self.original_findings],
        }


@dataclass
class EngineDiagnostic:
    engine_id: str
    engine_name: str
    engine_version: str
    source_suite: str  # "reference" | "specguard_legacy" | "contextual"
    required: bool
    status: EngineStatus
    duration_ms: float
    items_scanned: int
    findings_count: int
    message: str = ""
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    validation_errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d


@dataclass
class EngineResult:
    diagnostic: EngineDiagnostic
    findings: List[NormalizedFinding] = field(default_factory=list)


@dataclass
class VerificationRunReport:
    document_id: str
    doc_type: str
    completeness: VerificationCompleteness
    fully_verified: bool
    total_duration_ms: float
    engines_total: int
    engines_passed: int
    engines_failed_findings: int
    engines_skipped: int
    engines_errored: int
    incomplete_required_engines: List[str] = field(default_factory=list)
    errored_engines: List[str] = field(default_factory=list)
    skipped_engines: List[str] = field(default_factory=list)
    diagnostics: List[EngineDiagnostic] = field(default_factory=list)
    raw_findings: List[NormalizedFinding] = field(default_factory=list)
    consolidated_findings: List[ConsolidatedFinding] = field(default_factory=list)
    dedup_decisions: List[Dict[str, Any]] = field(default_factory=list)
    demo_rules_evaluated: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "document_id": self.document_id,
            "doc_type": self.doc_type,
            "completeness": self.completeness.value,
            "fully_verified": self.fully_verified,
            "total_duration_ms": self.total_duration_ms,
            "demo_rules_evaluated": self.demo_rules_evaluated,
            "summary": {
                "engines_total": self.engines_total,
                "engines_passed": self.engines_passed,
                "engines_failed_findings": self.engines_failed_findings,
                "engines_skipped": self.engines_skipped,
                "engines_errored": self.engines_errored,
                "raw_findings_total": len(self.raw_findings),
                "consolidated_findings_total": len(self.consolidated_findings),
                "incomplete_required_engines": list(self.incomplete_required_engines),
                "errored_engines": list(self.errored_engines),
                "skipped_engines": list(self.skipped_engines),
            },
            "diagnostics": [d.to_dict() for d in self.diagnostics],
            "consolidated_findings": [c.to_dict() for c in self.consolidated_findings],
            "dedup_decisions": list(self.dedup_decisions),
        }
