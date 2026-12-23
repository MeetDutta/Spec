# SpecGuard — Canonical Application Source & Repeatable Sync Policy

## 1. Single Canonical Source of Truth

The **repository root** (`/Users/meet/Desktop/SpecGuard_Project_Offline`) is the **single canonical application source** for all future SpecGuard development.

| Location | Role | Mutability Policy |
| :--- | :--- | :--- |
| **Repository Root** (`app.py`, `specguard/`, `engines/`, `rules/`, `standards/`, `templates/`, `static/`, `models/`, `tools/`, `tests/`) | **Canonical Source** | All approved code, rules, UI, and tests are edited here **only** |
| **`SpecGuard-Offline-Conda/app/`** | **Packaged Mirror (Derived Artifact)** | Never edited directly; refreshed solely by the repeatable sync script from the canonical source |
| **`SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz`** | **Production Runtime (Windows x64 Python 3.11)** | Immutable unless a documented technical requirement explicitly justifies rebuilding |
| **`SpecGuard-Offline-Conda/runtime/tesseract/`** | **Bundled OCR Binary** | Immutable read-only runtime asset |
| **`data/specguard.db`** | **Historical Legacy Database** | Preserved untouched; never overwritten, deleted, or auto-migrated |
| **`data/app_data.db`** | **New Unified App Database (Phase 2+)** | Separate versioned SQLite database with explicit `schema_migrations` |
| **`Doc_offline_pakagee-main/`** | **Read-Only Reference Snapshot** | Never edited or imported directly at runtime |
| **`backups/phase1_baseline_20261223/`** | **Immutable Phase 1 Rollback Snapshot** | Never modified; SHA-256 verified baseline for rollback |
| **`archive/`** | **Future Archive (Empty in Phase 1)** | Only populated after feature-parity tests pass in later phases |

## 2. Repeatable Packaging & Synchronization Contract (to be automated in Phase 8)

Once Phases 2–7 pass verification, a single deterministic script (`scripts/sync_offline_bundle.py`) will:

1. **Validate clean inputs**: Confirm Python 3.11 syntax compatibility (`compileall`), verify zero `U+FEFF` BOM bytes in `.py` files, verify zero external CDN URLs in `templates/` & `static/`, and verify zero `pytesseract` references.
2. **Allowlist-sync** canonical source into `SpecGuard-Offline-Conda/app/`:
   - **Included:** `app.py`, `run_web.py`, `check_specguard.py`, `pyproject.toml`, `engines/`, `specguard/`, `models/` (read-only), `rules/` (excluding test fixtures), `standards/`, `templates/`, `static/`, `tools/`, plus new unified root modules (`models.py`, `parsers.py`, `exporter.py`, `format_profiler.py`, `format_comparison.py`, `profile_checker.py`, `ml_checker.py`, `ml_format_pipeline.py`, `llm_resolver.py`, `gguf_llm_assistant.py`, `sqlite_sessions.py`) as they land.
   - **Excluded:** `data/` (never overwrite user data on target!), `backups/`, `archive/`, `Doc_offline_pakagee-main/`, `SpecGuard-Dataset-v1/`, `__pycache__/`, `*.pyc`, `.DS_Store`, `*.key`, `INITIAL_CREDENTIALS.txt`.
3. **Sync root launchers & metadata** (`START_SPECguard.bat`, `STOP_SPECguard.bat`, `CHECK_SPECguard.bat`, `verify_environment.py`, `offline_e2e_test.py`, `README.txt`, `environment.yml`, `requirements-conda.txt`) into `SpecGuard-Offline-Conda/`.
4. **Never overwrite** `SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz` or `SpecGuard-Offline-Conda/runtime/tesseract/`.
5. **Support `--dry-run` and `--verify` modes** comparing SHA-256 of every synced file between root and `SpecGuard-Offline-Conda/app/`.
6. **Regenerate `SHA256SUMS.txt`** (both root and `SpecGuard-Offline-Conda/SHA256SUMS.txt`) and record sync timestamp + version + manifest diff.

## 3. Rollback Contract

To roll back from any later phase to the exact Phase 1 baseline:
1. Stop any running SpecGuard server (`STOP_SPECguard.bat` / `./stop_specguard.sh`).
2. Restore files from `backups/phase1_baseline_20261223/snapshot/` verifying against `backups/phase1_baseline_20261223/MANIFEST_BEFORE_SHA256.txt`.
3. Confirm `data/specguard.db` and `SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz` SHA-256 hashes match the Phase 1 baseline manifest.
