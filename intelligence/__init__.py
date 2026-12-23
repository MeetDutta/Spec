"""SpecGuard Phase 4 — Document & Template Intelligence package."""
from intelligence.compliance import evaluate_document_against_profile
from intelligence.document_model import (
    ComplianceClass,
    ExtractionWarning,
    OCRStatus,
    ParseResult,
    ParseStatus,
    PipelineCompleteness,
    UnifiedBlock,
    UnifiedCell,
    UnifiedDocument,
    UnifiedEquation,
    UnifiedFigure,
    UnifiedPage,
    UnifiedRun,
    UnifiedSheet,
    UnifiedTable,
)
from intelligence.ocr_cv import ocr_status_report
from intelligence.parsers.unified_parser import parse_document
from intelligence.pipeline import Phase4PipelineResult, run_unified_pipeline
from intelligence.profile_store import (
    EditableProfilePreview,
    VersionedProfileStore,
    compare_profile_versions,
)
from intelligence.template_profiler import ApprovedSample, learn_profile_from_samples

__all__ = [
    "ApprovedSample",
    "ComplianceClass",
    "EditableProfilePreview",
    "ExtractionWarning",
    "OCRStatus",
    "ParseResult",
    "ParseStatus",
    "Phase4PipelineResult",
    "PipelineCompleteness",
    "UnifiedBlock",
    "UnifiedCell",
    "UnifiedDocument",
    "UnifiedEquation",
    "UnifiedFigure",
    "UnifiedPage",
    "UnifiedRun",
    "UnifiedSheet",
    "UnifiedTable",
    "VersionedProfileStore",
    "compare_profile_versions",
    "evaluate_document_against_profile",
    "learn_profile_from_samples",
    "ocr_status_report",
    "parse_document",
    "run_unified_pipeline",
]
