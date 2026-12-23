"""Common adapter interface for SpecGuard Phase 3 Verification Engine."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import List, Tuple

from engines.schemas import (
    EngineDiagnostic,
    EngineInput,
    EngineResult,
    EngineStatus,
    NormalizedFinding,
)


class EngineAdapter(ABC):
    """Unified input/output contract with input validation and exception isolation."""

    engine_id: str = ""
    engine_name: str = ""
    engine_version: str = "1.0.0"
    source_suite: str = "reference"  # "reference" | "contextual" | "specguard_legacy"
    supported_doc_types: Tuple[str, ...] = ("docx", "pdf", "xlsx", "csv", "txt", "md", "json")
    required_capabilities: Tuple[str, ...] = ()
    required: bool = True

    def validate_input(self, engine_input: EngineInput) -> List[str]:
        errors: List[str] = []
        if not engine_input.document_id or not str(engine_input.document_id).strip():
            errors.append("document_id is required")
        if not engine_input.doc_type or not str(engine_input.doc_type).strip():
            errors.append("doc_type is required")
        return errors

    def can_run(self, engine_input: EngineInput) -> Tuple[bool, str]:
        """Return (can_run, skip_reason)."""
        dtype = (engine_input.doc_type or "").lower().lstrip(".")
        if self.supported_doc_types and dtype not in self.supported_doc_types:
            return False, f"Document type '{dtype}' not supported by {self.engine_id}"
        for cap in self.required_capabilities:
            if cap == "blocks" and not engine_input.blocks:
                return False, "No parsed text blocks provided"
            if cap == "document_model" and engine_input.document_model is None:
                return False, "No legacy DocumentModel provided"
            if cap == "template_profile" and not engine_input.template_profile:
                return False, "No template_profile supplied"
        return True, ""

    @abstractmethod
    def _execute(self, engine_input: EngineInput) -> Tuple[List[NormalizedFinding], int]:
        """Run adapter logic; return (normalized_findings, items_scanned)."""

    def run(self, engine_input: EngineInput) -> EngineResult:
        started = time.perf_counter()
        validation_errors = self.validate_input(engine_input)
        if validation_errors:
            return EngineResult(
                diagnostic=EngineDiagnostic(
                    engine_id=self.engine_id,
                    engine_name=self.engine_name,
                    engine_version=self.engine_version,
                    source_suite=self.source_suite,
                    required=self.required,
                    status=EngineStatus.ERROR,
                    duration_ms=round((time.perf_counter() - started) * 1000, 3),
                    items_scanned=0,
                    findings_count=0,
                    message="Input validation failed",
                    error_type="ValidationError",
                    error_message="; ".join(validation_errors),
                    validation_errors=validation_errors,
                ),
                findings=[],
            )

        ok, skip_reason = self.can_run(engine_input)
        if not ok:
            return EngineResult(
                diagnostic=EngineDiagnostic(
                    engine_id=self.engine_id,
                    engine_name=self.engine_name,
                    engine_version=self.engine_version,
                    source_suite=self.source_suite,
                    required=self.required,
                    status=EngineStatus.SKIPPED,
                    duration_ms=round((time.perf_counter() - started) * 1000, 3),
                    items_scanned=0,
                    findings_count=0,
                    message=skip_reason,
                ),
                findings=[],
            )

        try:
            findings, items_scanned = self._execute(engine_input)
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            status = EngineStatus.FAIL if findings else EngineStatus.PASS
            return EngineResult(
                diagnostic=EngineDiagnostic(
                    engine_id=self.engine_id,
                    engine_name=self.engine_name,
                    engine_version=self.engine_version,
                    source_suite=self.source_suite,
                    required=self.required,
                    status=status,
                    duration_ms=duration_ms,
                    items_scanned=items_scanned,
                    findings_count=len(findings),
                    message=f"Completed ({len(findings)} finding(s))" if findings else "Completed cleanly (0 findings)",
                ),
                findings=findings,
            )
        except Exception as exc:
            return EngineResult(
                diagnostic=EngineDiagnostic(
                    engine_id=self.engine_id,
                    engine_name=self.engine_name,
                    engine_version=self.engine_version,
                    source_suite=self.source_suite,
                    required=self.required,
                    status=EngineStatus.ERROR,
                    duration_ms=round((time.perf_counter() - started) * 1000, 3),
                    items_scanned=0,
                    findings_count=0,
                    message="Engine raised an unhandled exception",
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                ),
                findings=[],
            )
