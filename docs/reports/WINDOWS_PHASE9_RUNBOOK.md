# SpecGuard v2 — Windows x64 Offline Phase 9 Verification Runbook

Execute these steps on a **clean Windows x64 machine with network/internet disconnected**.

## Step 1 — Extract Bundled Conda-Pack (One Time)
```powershell
cd C:\SpecGuard\SpecGuard-v2.0-win64-offline
mkdir -Force environment\env
tar -xzf SpecGuard-Offline-Conda\environment\specguard-conda.tar.gz -C environment\env
environment\env\Scripts\conda-unpack.exe
```
No separate Python, Conda, Node.js, Docker, or internet access is required.

## Step 2 — Run Turnkey Phase 9 Automated Verification
```powershell
environment\env\python.exe scripts\verify_phase9_windows.py
```
Inspect generated report: `data\reports\phase9_windows_verification.json`.

## Step 3 — Run Phase 4 Real PDF/XLSX/OCR/20-50-100p Benchmark Gate
```powershell
environment\env\python.exe scripts\verify_phase4_gate_windows.py
```
Inspect: `data\reports\phase4_gate_windows_report.json`.

## Step 4 — Launch & Health Check
1. Double-click **`START_SPECGUARD_V2.bat`** (binds to `127.0.0.1:8765`).
2. In a second PowerShell window, run **`CHECK_SPECGUARD_V2.bat`** and verify HTTP `200` on `/health/ready`.

## Step 5 — Interactive Browser E2E Checklist (Manual Sign-Off)
Open `http://127.0.0.1:8765` in Edge or Chrome and verify:
- [ ] First-run administrator setup (no default credentials)
- [ ] Login / logout / invalid login rate limiting
- [ ] Dashboard loads real counts and empty states
- [ ] Upload PDF, DOCX, XLSX, CSV, TXT, MD, JSON (drag-and-drop & file picker)
- [ ] Profile/template selection & background analysis progress updates
- [ ] Results workspace: severity/engine/category/page filters & search
- [ ] PDF rendered page preview with scaled SVG overlays & multi-page navigation
- [ ] XLSX multi-sheet tabs, formula vs cached value, merged cells, single-cell highlight
- [ ] Finding Details & reviewer decisions (approve / manual / keep / reject)
- [ ] Revision comparison (`/compare`) showing numeric/unit/table/caption/section diffs
- [ ] Formal report view & exports: **PDF (ReportLab)**, **XLSX (OpenPyXL)**, **CSV**, **JSON**, **HTML**
- [ ] Unauthorized reviewer access returns `403` on private documents/reports/exports/comparisons
- [ ] Clean stop via **`STOP_SPECGUARD_V2.bat`** and restart persistence verified

## Step 6 — Air-Gap Verification
Confirm firewall blocks outbound internet during Steps 2–5 and zero external requests or downloads occur.
