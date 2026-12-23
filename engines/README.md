# SpecGuard Unified Verification Engines (Staged — Phase 1 Placeholder)

This directory is scaffolded during **Phase 1** without modifying any existing SpecGuard runtime files.

Planned contents (Phase 3+):
- `suite.py`: 10 core deterministic verification engines + `run_all_engines_with_report()`
- `intelligence.py`: Shared contextual intelligence checks
- `rule_registry.py`: Canonical versioned rule registry (with provenance, edition, scope, and deduplication)
- `adapters/`: Adapters wrapping existing `specguard/analyzers/*` engines (Equations, Figures, Tables, TOC depth, IEEE, Engineering/UnitNormalizer, Standards, Semantic, Logical, Grammar whitelist, Scanned/OCR) so zero legacy capabilities are lost

Current status: **NOT ACTIVE** — legacy `specguard/core/pipeline.py` remains active until Phase 3 parity testing passes.
