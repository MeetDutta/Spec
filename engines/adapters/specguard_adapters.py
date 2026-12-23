"""Dedicated adapters for ALL 16 preserved SpecGuard analyzers.

Wraps every analyzer in specguard/analyzers/ WITHOUT modifying any legacy file,
preserving exact bounding boxes, character indices, coordinates, rule references,
and confidence scores verbatim. DEMO standards rules are strictly gated behind
`include_demo_rules=True` and explicitly tagged DEMO_UNVERIFIED.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from engines.adapters.base import EngineAdapter
from engines.schemas import (
    EngineInput,
    NormalizedFinding,
    ProvenanceStatus,
)


def _bbox_to_dict(bbox: Any) -> Optional[Dict[str, float]]:
    if bbox is None:
        return None
    if isinstance(bbox, dict) and {"x0", "y0", "x1", "y1"}.issubset(bbox.keys()):
        return {k: float(bbox[k]) for k in ("x0", "y0", "x1", "y1")}
    if hasattr(bbox, "x0") and hasattr(bbox, "y0") and hasattr(bbox, "x1") and hasattr(bbox, "y1"):
        return {"x0": float(bbox.x0), "y0": float(bbox.y0), "x1": float(bbox.x1), "y1": float(bbox.y1)}
    return None


def _normalize_legacy_finding(
    finding: Any,
    engine_id: str,
    rule_id: str,
    document_id: str,
    provenance_status: str = ProvenanceStatus.LEGACY_SPEC_HEURISTIC.value,
    is_demo: bool = False,
    is_contextual: bool = False,
) -> NormalizedFinding:
    bbox = _bbox_to_dict(getattr(finding, "bbox", None))
    raw_boxes = getattr(finding, "bounding_boxes", []) or []
    boxes = [b for b in (_bbox_to_dict(x) for x in raw_boxes) if b is not None]
    if bbox and not boxes:
        boxes = [bbox]

    span: Dict[str, Any] = {}
    for attr in (
        "start_character_index",
        "end_character_index",
        "word_start_index",
        "word_end_index",
        "block_id",
        "line_id",
        "source_object_id",
        "target_object_id",
        "location_precision",
    ):
        val = getattr(finding, attr, None)
        if val is not None:
            span[attr] = val

    rule_ref = getattr(finding, "rule_reference", None)
    orig_val = getattr(finding, "detected_value", None) or getattr(finding, "original_content", None)
    exp_val = getattr(finding, "expected_value", None) or None
    if exp_val == "":
        exp_val = None

    title_text = str(getattr(finding, "issue_type", "") or getattr(finding, "category", "Finding"))
    desc_text = str(getattr(finding, "explanation", "") or getattr(finding, "message", ""))
    if is_demo and "[DEMO" not in desc_text:
        desc_text = f"[DEMO — UNVERIFIED] {desc_text}"

    conf = getattr(finding, "confidence", None)
    conf_num = float(conf) if conf is not None else None

    return NormalizedFinding(
        finding_id=f"{engine_id}:{finding.finding_id}",
        rule_id=f"STD-DEMO-{finding.finding_id}" if is_demo else rule_id,
        engine_id=engine_id,
        document_id=document_id,
        title=title_text,
        description=desc_text,
        severity=str(getattr(finding, "severity", "Medium")),
        category=str(getattr(finding, "category", "General")),
        page_number=int(finding.page) if getattr(finding, "page", None) is not None else None,
        location=getattr(finding, "location", None) or None,
        bbox=bbox,
        bounding_boxes=boxes,
        source_span=span or None,
        detected_value=str(orig_val) if orig_val not in (None, "") else None,
        expected_value=str(exp_val) if exp_val is not None else None,
        evidence=getattr(finding, "evidence", None) or getattr(finding, "original_content", None) or None,
        source_excerpt=getattr(finding, "original_content", None) or None,
        confidence=conf_num,
        confidence_label=None,
        suggested_correction=getattr(finding, "suggested_correction", None) or getattr(finding, "suggested_fix", None) or None,
        standard_reference=str(rule_ref) if rule_ref else None,
        provenance_source=f"SpecGuard preserved analyzer ({engine_id})",
        provenance_status=provenance_status,
        is_demo=is_demo,
        is_contextual=is_contextual,
        priority_score=float(getattr(finding, "priority_score", 0.0)) if getattr(finding, "priority_score", None) else None,
        engine_version="1.0.0",
        diagnostic={
            "legacy_finding_id": finding.finding_id,
            "detection_method": getattr(finding, "detection_method", "deterministic"),
            "deviation": getattr(finding, "deviation", None),
        },
        raw_metadata={
            "domain": getattr(finding, "domain", None),
            "related_finding_ids": list(getattr(finding, "related_finding_ids", []) or []),
            "matched_text": getattr(finding, "matched_text", None),
            "expected_text": getattr(finding, "expected_text", None),
        },
    )


class SpecGuardAnalyzerAdapter(EngineAdapter):
    """Wraps any preserved BaseAnalyzer subclass from specguard/analyzers/."""

    engine_version = "1.0.0"
    source_suite = "specguard_legacy"
    supported_doc_types = ("pdf", "docx")
    required_capabilities = ("document_model",)

    def __init__(
        self,
        engine_id: str,
        engine_name: str,
        rule_id: str,
        factory: Callable[[], Any],
        required: bool = True,
        is_contextual: bool = False,
        custom_runner: Optional[Callable[[Any, EngineInput], List[Any]]] = None,
        gate_demo: bool = False,
    ):
        self.engine_id = engine_id
        self.engine_name = engine_name
        self.rule_id = rule_id
        self._factory = factory
        self.required = required
        self.is_contextual = is_contextual
        self._custom_runner = custom_runner
        self._gate_demo = gate_demo

    def can_run(self, engine_input: EngineInput) -> Tuple[bool, str]:
        ok, reason = super().can_run(engine_input)
        if not ok:
            return False, reason
        if self._gate_demo and not engine_input.include_demo_rules:
            return False, "DEMO standards rules are disabled by default (opt-in via include_demo_rules=True)"
        return True, ""

    def _execute(self, engine_input: EngineInput) -> Tuple[List[NormalizedFinding], int]:
        analyzer = self._factory()
        doc_model = engine_input.document_model
        ctx = dict(engine_input.context or {})
        if engine_input.domain and "domain" not in ctx:
            ctx["domain"] = engine_input.domain

        if self._custom_runner is not None:
            raw_findings = self._custom_runner(analyzer, engine_input)
        else:
            raw_findings = analyzer.analyze(doc_model, ctx)

        normalized: List[NormalizedFinding] = []
        for rf in raw_findings or []:
            is_demo = self._gate_demo or ("demo" in str(getattr(rf, "rule_reference", "") or "").lower())
            prov = ProvenanceStatus.DEMO_UNVERIFIED.value if is_demo else ProvenanceStatus.LEGACY_SPEC_HEURISTIC.value
            normalized.append(_normalize_legacy_finding(
                rf,
                engine_id=self.engine_id,
                rule_id=self.rule_id,
                document_id=engine_input.document_id,
                provenance_status=prov,
                is_demo=is_demo,
                is_contextual=self.is_contextual,
            ))

        pages_scanned = len(getattr(doc_model, "pages", []) or [])
        return normalized, pages_scanned


def _run_custom_template(analyzer: Any, engine_input: EngineInput) -> List[Any]:
    profile_cfg = (engine_input.context or {}).get("profile_config")
    if profile_cfg is None:
        return []
    return analyzer.analyze(engine_input.document_model, profile_cfg)


def _run_engineering_and_store_params(analyzer: Any, engine_input: EngineInput) -> List[Any]:
    params = analyzer.extract_parameters(engine_input.document_model)
    engine_input.context.setdefault("parameters", params)
    ctx = dict(engine_input.context)
    ctx.setdefault("domain", engine_input.domain or "mechanical")
    return analyzer.analyze(engine_input.document_model, ctx)


def _run_standards_with_params(analyzer: Any, engine_input: EngineInput) -> List[Any]:
    ctx = dict(engine_input.context)
    ctx.setdefault("domain", engine_input.domain or "mechanical")
    if "parameters" not in ctx:
        from specguard.analyzers.engineering import EngineeringAnalyzer
        ctx["parameters"] = EngineeringAnalyzer().extract_parameters(
            engine_input.document_model
        )
    return analyzer.analyze(engine_input.document_model, ctx)


def build_specguard_adapters() -> List[EngineAdapter]:
    """Build adapters for all 15 finding-producing preserved SpecGuard analyzers.

    Note: The 16th analyzer (`SeverityEngine` in `specguard/analyzers/severity.py`)
    is a priority-ranking post-processor invoked by `UnifiedVerificationOrchestrator`.
    """
    from specguard.analyzers.cross_references import CrossReferenceAnalyzer
    from specguard.analyzers.custom_template_analyzer import CustomTemplateAnalyzer
    from specguard.analyzers.engineering import EngineeringAnalyzer
    from specguard.analyzers.equations import EquationAnalyzer
    from specguard.analyzers.figures import FigureAnalyzer
    from specguard.analyzers.formatting import FormattingAnalyzer
    from specguard.analyzers.grammar import GrammarAnalyzer
    from specguard.analyzers.ieee import IEEEAnalyzer
    from specguard.analyzers.logical import LogicalAnalyzer
    from specguard.analyzers.semantic import SemanticAnalyzer
    from specguard.analyzers.standards import StandardsAnalyzer
    from specguard.analyzers.structure import StructureAnalyzer
    from specguard.analyzers.tables import TableAnalyzer
    from specguard.analyzers.template_analyzer import TemplateAnalyzer
    from specguard.analyzers.toc import TOCAnalyzer

    return [
        SpecGuardAnalyzerAdapter("sg.formatting", "SpecGuard Formatting Analyzer", "SG-FMT-001", FormattingAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.structure", "SpecGuard Structure Analyzer", "SG-STR-001", StructureAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.toc", "SpecGuard TOC Analyzer", "SG-TOC-001", TOCAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.tables", "SpecGuard Table Analyzer", "SG-TBL-001", TableAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.figures", "SpecGuard Figure Analyzer", "SG-FIG-001", FigureAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.equations", "SpecGuard Equation Analyzer", "SG-EQ-001", EquationAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.cross_references", "SpecGuard Cross-Reference Analyzer", "SG-XREF-001", CrossReferenceAnalyzer, required=False, is_contextual=True),
        SpecGuardAnalyzerAdapter("sg.ieee", "SpecGuard IEEE Analyzer", "SG-IEEE-001", IEEEAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.grammar", "SpecGuard Technical Grammar Analyzer", "SG-GRM-001", GrammarAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.engineering", "SpecGuard Engineering Parameter Analyzer", "SG-ENG-001", EngineeringAnalyzer, required=False, custom_runner=_run_engineering_and_store_params),
        SpecGuardAnalyzerAdapter("sg.semantic", "SpecGuard Semantic Analyzer", "SG-SEM-001", SemanticAnalyzer, required=False, is_contextual=True),
        SpecGuardAnalyzerAdapter("sg.logical", "SpecGuard Logical Analyzer", "SG-LOG-001", LogicalAnalyzer, required=False, is_contextual=True),
        SpecGuardAnalyzerAdapter("sg.standards", "SpecGuard Standards Analyzer (DEMO-gated)", "SG-STD-001", StandardsAnalyzer, required=False, custom_runner=_run_standards_with_params, gate_demo=True),
        SpecGuardAnalyzerAdapter("sg.template", "SpecGuard Fixed Template Analyzer", "SG-TMPL-001", TemplateAnalyzer, required=False),
        SpecGuardAnalyzerAdapter("sg.custom_template", "SpecGuard Custom Template Drift Analyzer", "SG-CTMPL-001", CustomTemplateAnalyzer, required=False, custom_runner=_run_custom_template),
    ]
