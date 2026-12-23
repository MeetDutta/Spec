"""Adapter registry package for SpecGuard Phase 3."""
from engines.adapters.base import EngineAdapter
from engines.adapters.reference_adapters import (
    ContextualIntelligenceAdapter,
    ReferenceEngineAdapter,
    build_reference_adapters,
)
from engines.adapters.specguard_adapters import (
    SpecGuardAnalyzerAdapter,
    build_specguard_adapters,
)

__all__ = [
    "EngineAdapter",
    "ReferenceEngineAdapter",
    "ContextualIntelligenceAdapter",
    "SpecGuardAnalyzerAdapter",
    "build_reference_adapters",
    "build_specguard_adapters",
]
