# SpecGuard — Phase 6 Engineering Intelligence & ML Audit

**Date:** 2026-12-23  
**Scope:** Pre-implementation audit for Phase 6 (Engineering Intelligence & Advanced ML Enhancements)  
**Host Environment:** `macOS-27.2.1-arm64`, CPython `3.9.6`  
**Target Production Runtime:** Windows x64 Python 3.11 Conda-Pack (`SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz`)

---

## 1. Existing Capability Inventory

### A. Preserved SpecGuard Analyzers (`specguard/analyzers/`, 16 analyzers + `base.py`)
All 16 analyzers are pure Python (zero mandatory 3rd-party imports) and already wrapped via Phase 3 adapters (`engines/adapters/specguard_adapters.py`):

| Module | Capability | Current Status | Phase 6 Reuse Plan |
|---|---|---|---|
| `formatting.py` | Fonts, sizes, margins, line spacing | Integrated (`sg.formatting`, PDF/DOCX only) | Reuse unchanged |
| `structure.py` | Multi-level outline tree, depth jumps, duplicate headers | Integrated (`sg.structure`, PDF/DOCX only) | Reuse + add 7-format structural parity |
| `toc.py` | Multi-level TOC drift, gaps | Integrated (`sg.toc`, PDF/DOCX only) | Reuse unchanged |
| `tables.py` | Empty cells, jagged rows, unit cols, captions | Integrated (`sg.tables`, PDF/DOCX only) | Reuse unchanged |
| `figures.py` | Figure captions, duplicates, placement | Integrated (`sg.figures`, PDF/DOCX only) | Reuse unchanged |
| `equations.py` | Equation numbering, labels | Integrated (`sg.equations`, PDF/DOCX only) | Reuse unchanged |
| `cross_references.py` | Citation & cross-reference graph (Phase 4 fix applied) | Integrated (`sg.cross_references`, PDF/DOCX only) | Reuse + add 7-format Fig/Tbl/Eq/Sec/App coverage |
| `ieee.py` | Title, abstract, keywords, 2-col, Roman tables | Integrated (`sg.ieee`, PDF/DOCX only) | Reuse unchanged |
| `grammar.py` | Grammar/spelling + 500+ term whitelist | Integrated (`sg.grammar`, PDF/DOCX only) | Reuse unchanged |
| `engineering.py` | `UnitNormalizer` + parameter extraction | Integrated (`sg.engineering`, PDF/DOCX only) | **Directly reuse `UnitNormalizer`** in Phase 6 engine & revision comparator |
| `semantic.py` | Gauge/absolute ambiguity, missing phase | Integrated (`sg.semantic`, PDF/DOCX only) | Reuse unchanged |
| `logical.py` | Cross-page contradictions, Min > Max | Integrated (`sg.logical`, PDF/DOCX only) | Reuse unchanged |
| `standards.py` | Local JSON rule evaluator | Integrated (`sg.standards`, DEMO gated) | Reuse; **do not** promote unverified rules |
| `template_analyzer.py` | Fixed domain template checks | Integrated (`sg.template`, PDF/DOCX only) | Reuse unchanged |
| `custom_template_analyzer.py` | Custom template drift | Integrated (`sg.custom_template`, PDF/DOCX only) | Reuse unchanged |
| `severity.py` | Multi-factor priority scoring | Integrated in orchestrator post-processor | Reuse unchanged |

### B. Unified Engine Layer (`engines/`)
- **10 Reference Deterministic Engines** (`ref.*`) + **Contextual Intelligence** (`ref.contextual_intelligence`): run across all 7 formats via `DocBlockView`.
- **Rule Registry** (`engines/rule_registry.py`): unique IDs, provenance tags, `DEMO_UNVERIFIED` disabled by default, `authoritative_rules = 0`.
- **Deduplicator** (`engines/deduplicator.py`): deterministic `(location, semantic_key, evidence)` signature preserving all contributing engines and raw findings.
- **Orchestrator** (`engines/orchestrator.py`): isolated per-engine execution, `PASS/FAIL/SKIPPED/ERROR`, honest `COMPLETE/PARTIAL/FAILED` reporting.

### C. Document & Template Intelligence (`intelligence/`)
- **7-format parsers** (`PDF`, `DOCX`, `XLSX`, `CSV`, `TXT`, `MD`, `JSON`) producing `UnifiedDocument`.
- **Multi-sample Template Profiler** (`template_profiler.py`): enforces explicit `approved=True, approved_by=...`, prevents single-sample mandatory promotion, records conflicts & provenance.
- **Versioned Profile Store** (`profile_store.py`): immutable approved versions, `EditableProfilePreview`, `compare_profile_versions()`.
- **4-tier Compliance** (`compliance.py`): `MANDATORY`, `RECOMMENDED`, `OPTIONAL`, `SIMILARITY` (similarity never triggers mandatory failure).

### D. Existing Comparison & Tolerance Modules (`specguard/core/`)
- `document_comparator.py`: compares legacy `DocumentModel` pages, sections, tables/figures captions, and text blocks.
- `tolerance.py`: calculates normalized Tolerance Index (`Raw / max(1.0, Pages/10)`), publication readiness profiles (`publication`, `strict_compliance`, `internal_review`, `academic`, `client`).
- `specguard/repository/diff_engine.py`: repository revision diffing.

### E. Existing ML & ONNX Assets (`models/`, `specguard/models/`)
- `models/model_registry.json`: **68 registered models**:
  - `domain_classifier`: 52 entries (`models/onnx/domain_classifier.onnx` + `.onnx.data`, `models/checkpoints/domain_classifier.pt`)
  - `ner`: 6 entries
  - `engineering_ner`: 6 entries (`models/checkpoints/engineering_ner.pt`)
  - `logical`: 1 entry (`models/onnx/logical_classifier.onnx` + `.onnx.data`)
  - `logical_contradiction`: 3 entries (`models/checkpoints/logical_classifier.pt`)
- **Runtime availability comparison:**
  - macOS arm64 dev host: `torch=False`, `onnx=False`, `onnxruntime=False`, `sklearn=True`, `numpy=True`, `scipy=True`.
  - Windows x64 Conda-Pack (per `CONDA_RUNTIME_AUDIT.md`): `torch=2.13.0`, `onnx=1.23.0`, `onnxruntime=1.30.0`, `numpy` bundled; `sklearn` **absent**.

### F. Existing Rules & Standards Assets (`rules/`, `standards/`)
- `standards/{mechanical,electrical,chemical}/*_demo.json`: explicitly marked `DEMO STANDARD` (`DEMO_UNVERIFIED`, disabled by default).
- `rules/{mechanical,electrical,chemical}/rules.json`: **Critical Audit Finding** — contain hardcoded thresholds citing standards like `ASME Y14.5-2018 §2.4` (`±0.05 mm` bearing journal tolerance), `IEC 60364-4-41 §4.2` (`415 V` nominal voltage), `IEC 60034-1` (`50 Hz`), and `OSHA 1910.119` (`120 °C` reactor core). These lack clause-verified edition/scope traceability (e.g., `415 V / 50 Hz` are regional grid norms, not universal IEC clauses; `ASME Y14.5` governs GD&T methodology, not a blanket `±0.05 mm` bearing rule). **Phase 6 rule:** classify these strictly as **`UNVERIFIED_RULE`** (`authoritative=False`, `enabled=False`) without modifying the original JSON files.

---

## 2. Gap Analysis Matrix

| Area | Already Implemented | Partially Implemented | Missing (Phase 6 Target) | Duplicate Risk & Mitigation |
|---|---|---|---|---|
| Technical terminology | `sg.grammar` whitelist (PDF/DOCX), `REF-AMB-001` | `CTX-CASE-001` casing check | Undefined acronyms, variant unit/term spellings, hyphenation consistency across all 7 formats | Keep rule IDs distinct (`ENG-TERM-*`); reuse dedup signatures |
| Numerical & unit consistency | `UnitNormalizer`, `REF-UNIT-001`, `sg.logical` | `CTX-MEAS-001` simple value mismatch | Normalized cross-unit comparison (`12 bar` vs `1500 kPa`), **suspicious parenthetical conversions** (`10 bar (100 psi)`), precision consistency | Directly import `UnitNormalizer` from `specguard.analyzers.engineering` |
| Cross-references | `sg.cross_references` (PDF/DOCX) | `CTX-XREF-001` Fig/Table prose check | Full **Figure, Table, Equation, Section, Appendix** dangling + unreferenced + duplicate checks across all 7 formats | Emit semantic tags without replacing `sg.cross_references` |
| Structural consistency | `sg.structure`, `sg.toc`, `REF-HIER-001` | `CTX-NUM-001` sibling jumps | Unified heading depth skip, Fig/Table/Eq/Appendix sequence gaps & caption prefix consistency on `UnifiedDocument` | Reuse `REF-HIER-001` semantics for major jumps |
| Rule traceability | Unique IDs, `is_demo`, `authoritative=False` | Edition/clause on DEMO JSONs | Explicit 5-class taxonomy (`VERIFIED_REQUIREMENT`, `INTERNAL_TEMPLATE_REQUIREMENT`, `RECOMMENDATION`, `UNVERIFIED_RULE`, `NOT_EVALUATED`) + read-only audit of `rules/*/rules.json` | Zero mutation of existing JSON files |
| Document revision comparison | Legacy `DocumentComparator` (PDF/DOCX `DocumentModel`) | `diff_engine.py` | **7-format `UnifiedDocument` comparator** detecting added/removed sections, modified paragraphs (whitespace-normalized), changed numerical values & units (using `UnitNormalizer`), modified table cells, changed captions/figures, heading shifts, formatting regressions | Wrap/reuse concepts without replacing `DocumentComparator` |
| Template learning | Approval gate, single-sample safeguard, conflicts | Basic confidence ratio | Explicit **statistical sample outlier detection** (`>= 3` samples, pure stdlib IQR/consensus) + **admin-only profile promotion gate** | Additive helpers in `intelligence/template_profiler.py` & `profile_store.py` |
| Optional ML / ONNX | 68 artifacts + `ModelRegistry` + DocReady `ml_checker.py` | Separate unlinked modules | Unified offline CPU-only advisory adapter (`intelligence/ml_intelligence.py`) with SHA-256 verification, `onnxruntime` CPU path, optional `sklearn` IsolationForest, confidence tracking, `low_confidence` flag, graceful fallback when unavailable | Disabled by default; never overrides deterministic rules |
| Tolerance & numerical checks | `ToleranceCalculator` (index), `UnitNormalizer` | Legacy `standards.py` | Conflicting tolerances, invalid tolerance notation (`±-0.5`, `±0`), precision mismatch, missing units on spec clauses, explicit **`NOT_EVALUATED`** when no verified limit spec exists | Never invent acceptable numerical ranges |

---

## 3. Technical Constraints & Preservation Guarantees
- **Additive only:** Keep `app.py`, `data/specguard.db`, `specguard/analyzers/*`, `rules/*`, `standards/*`, `models/*`, `SpecGuard-Offline-Conda/`, and `Doc_offline_pakagee-main/` untouched.
- **Zero new mandatory dependencies:** No installs, no internet, no cloud APIs, no external downloads.
- **Honest verification:** On macOS arm64, `onnxruntime` and `torch` execution are **BLOCKED**; `sklearn` anomaly signal is **executable** locally. Never mark an ML model as executed unless actually run with evidence.
- **Phase 5 UI compatibility:** All Phase 6 engine findings emit standard `NormalizedFinding` / `ConsolidatedFinding` objects, rendered cleanly by the existing Phase 5 results workspace without destructive UI edits.
