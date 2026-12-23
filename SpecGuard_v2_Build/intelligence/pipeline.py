"""End-to-end Phase 4 Unified Document & Template Intelligence Pipeline.

Flow:
  Uploaded Document -> Format Detection -> Parser -> Unified Document Model
  -> Template/Profile Resolution -> Phase 3 Verification Orchestrator
  -> Four-Tier Compliance Evaluation -> Consolidated Findings

Strictly distinguishes: COMPLETE, PARTIAL, FAILED, NOT_APPLICABLE.
Never mutates source documents; parser failures never masquerade as success.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from engines.orchestrator import UnifiedVerificationOrchestrator
from engines.schemas import EngineStatus, VerificationRunReport
from intelligence.compliance import evaluate_document_against_profile
from intelligence.document_model import (
    ParseResult,
    ParseStatus,
    PipelineCompleteness,
    UnifiedDocument,
)
from intelligence.parsers.unified_parser import parse_document


@dataclass
class Phase4PipelineResult:
    source_path: str
    completeness: PipelineCompleteness
    fully_verified: bool
    failure_stage: Optional[str] = None  # None | "parsing" | "verification"
    parse_result: Optional[ParseResult] = None
    document: Optional[UnifiedDocument] = None
    verification_report: Optional[VerificationRunReport] = None
    compliance_report: Optional[Dict[str, Any]] = None
    not_applicable_engines: List[str] = field(default_factory=list)
    required_skipped_engines: List[str] = field(default_factory=list)
    errored_engines: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def run_unified_pipeline(
    file_path: Path | str,
    template_profile: Optional[Dict[str, Any]] = None,
    domain: Optional[str] = None,
    include_demo_rules: bool = False,
    enable_ocr: bool = True,
    orchestrator: Optional[UnifiedVerificationOrchestrator] = None,
) -> Phase4PipelineResult:
    path = Path(file_path).resolve()
    parse_res = parse_document(path, enable_ocr=enable_ocr)

    if parse_res.status == ParseStatus.UNSUPPORTED:
        return Phase4PipelineResult(
            source_path=str(path),
            completeness=PipelineCompleteness.NOT_APPLICABLE,
            fully_verified=False,
            failure_stage="parsing",
            parse_result=parse_res,
            notes=[parse_res.error_message or "Unsupported document format."],
        )

    if parse_res.status == ParseStatus.ERROR or (parse_res.status == ParseStatus.EMPTY and parse_res.document is None):
        return Phase4PipelineResult(
            source_path=str(path),
            completeness=PipelineCompleteness.FAILED if parse_res.status == ParseStatus.ERROR else PipelineCompleteness.NOT_APPLICABLE,
            fully_verified=False,
            failure_stage="parsing",
            parse_result=parse_res,
            notes=[parse_res.error_message or f"Parse status: {parse_res.status.value}"],
        )

    doc = parse_res.document
    assert doc is not None
    orch = orchestrator or UnifiedVerificationOrchestrator()
    engine_input = doc.to_engine_input(
        template_profile=template_profile,
        domain=domain,
        include_demo_rules=include_demo_rules,
    )
    report = orch.run(engine_input)

    # Accurately separate NOT_APPLICABLE engines from required-but-skipped engines
    not_applicable: List[str] = []
    req_skipped: List[str] = []
    errored: List[str] = []
    for d in report.diagnostics:
        if d.status == EngineStatus.ERROR:
            errored.append(d.engine_id)
        elif d.status == EngineStatus.SKIPPED:
            if (
                "not supported by" in d.message.lower()
                or "no template_profile" in d.message.lower()
                or "demo standards rules are disabled" in d.message.lower()
                or "ml advisory is disabled" in d.message.lower()
                or ("no legacy documentmodel" in d.message.lower() and doc.format not in {"pdf", "docx"})
            ):
                not_applicable.append(d.engine_id)
            elif d.required:
                req_skipped.append(d.engine_id)
            else:
                not_applicable.append(d.engine_id)

    compliance = evaluate_document_against_profile(doc, template_profile) if template_profile else None

    notes: List[str] = []
    if parse_res.status == ParseStatus.PARTIAL:
        notes.append("Parsing completed with PARTIAL status (e.g., scanned/low-confidence/unavailable OCR).")
    if errored:
        notes.append(f"Verification engine error(s): {', '.join(errored)}")
    if req_skipped:
        notes.append(f"Required engine(s) skipped: {', '.join(req_skipped)}")

    if parse_res.status == ParseStatus.PARTIAL or errored or req_skipped:
        completeness = PipelineCompleteness.PARTIAL
    elif report.engines_passed + report.engines_failed_findings == 0:
        completeness = PipelineCompleteness.FAILED
    else:
        completeness = PipelineCompleteness.COMPLETE

    return Phase4PipelineResult(
        source_path=str(path),
        completeness=completeness,
        fully_verified=(completeness == PipelineCompleteness.COMPLETE),
        failure_stage="verification" if errored else None,
        parse_result=parse_res,
        document=doc,
        verification_report=report,
        compliance_report=compliance,
        not_applicable_engines=sorted(not_applicable),
        required_skipped_engines=sorted(req_skipped),
        errored_engines=sorted(errored),
        notes=notes,
    )
