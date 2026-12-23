# SpecGuard — Target Unified Directory Blueprint (Phase 1 Additive Scaffold)

Directories added **additively** in Phase 1 (zero deletions, zero overwrites, legacy SPA remains active):

- `engines/` — Placeholder for Phase 3 unified 10-engine suite + contextual intelligence + rule registry
- `engines/adapters/` — Placeholder for Phase 3 adapters wrapping existing `specguard/analyzers/*`
- `rules/profiles/` — Directory for learned/versioned format profiles (leaves `rules/{mechanical,electrical,chemical}/` untouched)
- `data/exports/` — Directory for non-destructive reviewed-copy exports (leaves `data/specguard.db` untouched)
- `data/backups/` — Directory for automated dual-DB backups
- `tools/` — Placeholder for diagnostic & optional migration utilities
- `scripts/` — Placeholder for repeatable canonical-source-to-bundle sync tooling
- `docs/architecture/` — Architecture, canonical source, and sync documentation
- `archive/` — Empty placeholder (no legacy files archived in Phase 1)
- `backups/phase1_baseline_20261223/` — Complete verified pre-change snapshot + SHA-256 manifests

## Preserved Unchanged Operational Components

- `app.py`, `run_web.py`, `specguard/` (entire package including SPA under `specguard/web/` and all 16 analyzers)
- `static/` (current root mirror of SPA static assets)
- `templates/{mechanical,electrical,chemical}/`
- `standards/{mechanical,electrical,chemical}/` (all DEMO rules untouched and remain labeled DEMO)
- `rules/{mechanical,electrical,chemical}/` and `rules/scripts/`
- `models/` and `MODEL_MANIFEST.json`
- `data/specguard.db`, `data/uploads/`, `data/repository/`, `data/reports/`, `data/logs/`
- `SpecGuard-Offline-Conda/` (including `environment/specguard-conda.tar.gz` and `runtime/tesseract/`)
- `SpecGuard-Dataset-v1/`
- `agent_rules/`
- All `.bat` and `.sh` launchers, `check_specguard.py`, `verify_environment.py`, `offline_e2e_test.py`
- `Doc_offline_pakagee-main/` (read-only reference)
