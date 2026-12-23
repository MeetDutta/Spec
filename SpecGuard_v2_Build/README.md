# SpecGuard v2 — Standalone New Project Build

This folder contains **only the new SpecGuard v2 build** (Phases 0–9), cleanly separated from:
- Legacy `app.py`, legacy SPA (`static/`, `specguard/server/`, `specguard/web/`)
- Reference project (`Doc_offline_pakagee-main/`)
- Historical database (`data/specguard.db`), personal uploads, session secrets, caches, and backups

## Quick Start (macOS / Linux)
```bash
./start_specguard_v2.sh
```
Open: `http://127.0.0.1:8765` (first-run setup: `/setup`).

## Quick Start (Windows x64 Offline Conda-Pack)
1. Extract `specguard-conda.tar.gz` into `environment\env\` and run `environment\env\Scripts\conda-unpack.exe`.
2. Double-click `START_SPECGUARD_V2.bat` (binds to `127.0.0.1:8765`).
3. Run `CHECK_SPECGUARD_V2.bat` to verify `/health/ready`, and `STOP_SPECGUARD_V2.bat` to stop cleanly.

## Run Automated Tests (inside this folder)
```bash
python3 -m unittest tests/test_phase2_foundation.py tests/test_phase3_engines.py tests/test_phase4_intelligence.py tests/test_phase4_gate.py tests/test_phase5_web.py tests/test_phase5_gap_closure.py tests/test_phase6_engineering.py tests/test_phase7_reporting.py tests/test_phase8_hardening.py
```
