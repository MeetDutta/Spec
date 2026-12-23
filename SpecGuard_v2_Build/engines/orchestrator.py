"""Unified Verification Engine Orchestrator for SpecGuard Phase 3.

Runs all registered reference engines, contextual intelligence, and preserved
SpecGuard analyzers in isolation, scores findings with the preserved
SeverityEngine, deduplicates deterministically with full provenance retention,
and NEVER reports a document as fully verified if required engines failed or
were skipped.
"""
from __future__ import annotations

import time
from typing import List, Optional

from engines.adapters.base import EngineAdapter
from engines.adapters.engineering_intelligence_adapter import EngineeringIntelligenceAdapter
from engines.adapters.reference_adapters import build_reference_adapters
from engines.adapters.specguard_adapters import build_specguard_adapters
from engines.deduplicator import deduplicate_findings
from engines.rule_registry import RuleRegistry, build_default_registry
from engines.schemas import (
    EngineInput,
    EngineStatus,
    NormalizedFinding,
    VerificationCompleteness,
    VerificationRunReport,
)


def _apply_legacy_severity_scoring(findings: List[NormalizedFinding]) -> None:
    """Apply SpecGuard's preserved SeverityEngine priority formula cleanly."""
    from specguard.analyzers.severity import SeverityEngine
    from specguard.core.models import Finding

    scorer = SeverityEngine()
    for nf in findings:
        if nf.priority_score is not None:
            continue
        temp = Finding(
            finding_id=nf.finding_id,
            category=nf.category,
            domain=str(nf.raw_metadata.get("domain") or "General"),
            location=nf.location or "",
            page=int(nf.page_number or 1),
            detected_value=nf.detected_value or "",
            expected_value=nf.expected_value or "",
            deviation=nf.diagnostic.get("deviation"),
            severity=nf.severity,
            confidence=nf.confidence if nf.confidence is not None else 0.75,
            explanation=nf.description,
            suggested_correction=nf.suggested_correction or "",
            rule_reference=nf.standard_reference,
        )
        nf.priority_score = scorer.calculate_priority(temp)


class UnifiedVerificationOrchestrator:
    """Isolated multi-engine verification pipeline with honest completeness reporting."""

    def __init__(
        self,
        adapters: Optional[List[EngineAdapter]] = None,
        registry: Optional[RuleRegistry] = None,
    ):
        self.registry = registry or build_default_registry()
        if adapters is None:
            from intelligence.ml_intelligence import MLAdvisoryAdapter

            self.adapters: List[EngineAdapter] = (
                build_reference_adapters()
                + build_specguard_adapters()
                + [EngineeringIntelligenceAdapter(), MLAdvisoryAdapter()]
            )
        else:
            self.adapters = list(adapters)

    def run(self, engine_input: EngineInput) -> VerificationRunReport:
        started = time.perf_counter()
        diagnostics = []
        raw_findings: List[NormalizedFinding] = []
        errored: List[str] = []
        skipped: List[str] = []
        incomplete_required: List[str] = []
        passed = 0
        failed_findings = 0

        enabled = engine_input.enabled_engines

        for adapter in self.adapters:
            if enabled is not None and adapter.engine_id not in enabled:
                continue
            result = adapter.run(engine_input)
            diag = result.diagnostic
            diagnostics.append(diag)
            raw_findings.extend(result.findings)

            if diag.status == EngineStatus.PASS:
                passed += 1
            elif diag.status == EngineStatus.FAIL:
                failed_findings += 1
            elif diag.status == EngineStatus.SKIPPED:
                skipped.append(diag.engine_id)
                if diag.required:
                    incomplete_required.append(diag.engine_id)
            elif diag.status == EngineStatus.ERROR:
                errored.append(diag.engine_id)
                if diag.required:
                    incomplete_required.append(diag.engine_id)

        # Deterministic ordering before priority scoring & deduplication
        raw_findings.sort(
            key=lambda f: (
                f.page_number if f.page_number is not None else -1,
                f.source_span.get("block_idx", -1) if f.source_span else -1,
                f.engine_id,
                f.rule_id,
                f.finding_id,
            )
        )

        # Apply preserved SpecGuard SeverityEngine formula (engine #16)
        _apply_legacy_severity_scoring(raw_findings)

        consolidated, dedup_decisions = deduplicate_findings(raw_findings)
        # Rank consolidated findings descending by priority_score, then ID for determinism
        consolidated.sort(
            key=lambda c: (-(c.primary_finding.priority_score or 0.0), c.consolidated_id)
        )

        executed_ok = passed + failed_findings
        if not diagnostics or (executed_ok == 0 and errored):
            completeness = VerificationCompleteness.FAILED
        elif errored or incomplete_required:
            completeness = VerificationCompleteness.PARTIAL
        elif executed_ok == 0:
            completeness = VerificationCompleteness.PARTIAL
        else:
            completeness = VerificationCompleteness.COMPLETE

        return VerificationRunReport(
            document_id=engine_input.document_id,
            doc_type=engine_input.doc_type,
            completeness=completeness,
            fully_verified=(completeness == VerificationCompleteness.COMPLETE),
            total_duration_ms=round((time.perf_counter() - started) * 1000, 3),
            engines_total=len(diagnostics),
            engines_passed=passed,
            engines_failed_findings=failed_findings,
            engines_skipped=len(skipped),
            engines_errored=len(errored),
            incomplete_required_engines=sorted(incomplete_required),
            errored_engines=sorted(errored),
            skipped_engines=sorted(skipped),
            diagnostics=diagnostics,
            raw_findings=raw_findings,
            consolidated_findings=consolidated,
            dedup_decisions=dedup_decisions,
            demo_rules_evaluated=bool(engine_input.include_demo_rules),
        )
