"""Turnkey Phase 9 Windows x64 Offline Verification Runner.

Execute on the target Windows x64 machine using the bundled Conda-Pack:
    environment\\env\\python.exe scripts\\verify_phase9_windows.py

Records honest PASS / FAIL / BLOCKED / NOT_TESTED statuses into JSON without
ever faking Windows runtime checks or installing packages.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PROTECTED_BASELINES = {
    "data/specguard.db": "d511acb5bac035f3e5f2a6af87d5227a565a9aa558829626328d77612855de4e",
    "app.py": "acce6a594702c0735bf309d5c07aac9b435c52109a6e92630b6c90ef74c6de05",
    "SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz": "8c4d0d084d85a421491276c3bea2b9096a85a4c4f79cbcc9d3c3a58262ff3824",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for c in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(c)
    return h.hexdigest()


def _check_pkg(name: str) -> Dict[str, Any]:
    try:
        mod = __import__(name)
        ver = getattr(mod, "__version__", getattr(mod, "version", "installed"))
        return {"status": "PASS", "version": str(ver)}
    except Exception as exc:
        return {"status": "BLOCKED", "reason": f"{type(exc).__name__}: {exc}"}


def run_verification(out_path: Path) -> Dict[str, Any]:
    is_win = platform.system().lower() == "windows"
    is_py311 = sys.version_info[:2] == (3, 11)

    report: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": {
            "os": platform.platform(),
            "system": platform.system(),
            "machine": platform.machine(),
            "python_version": sys.version,
            "python_executable": sys.executable,
            "is_windows_x64": is_win and platform.machine().lower() in {"amd64", "x86_64"},
            "is_python_311": is_py311,
        },
        "dependencies": {},
        "checks": {},
        "protected_files": {},
        "recommendation": "PENDING",
    }

    for pkg in ("fastapi", "uvicorn", "jinja2", "sqlite3", "pymupdf", "docx", "openpyxl", "cv2", "numpy", "torch", "onnx", "onnxruntime", "reportlab", "PIL", "sklearn"):
        report["dependencies"][pkg] = _check_pkg(pkg)

    # Bundled Tesseract check
    tess = ROOT / "SpecGuard-Offline-Conda" / "runtime" / "tesseract" / "tesseract.exe"
    tessdata = ROOT / "SpecGuard-Offline-Conda" / "runtime" / "tesseract" / "tessdata" / "eng.traineddata"
    if is_win and tess.is_file() and tessdata.is_file():
        try:
            proc = subprocess.run([str(tess), "--version"], capture_output=True, text=True, timeout=10)
            report["checks"]["tesseract_cli"] = {
                "status": "PASS" if proc.returncode == 0 else "FAIL",
                "output": (proc.stdout or proc.stderr).splitlines()[:2],
            }
        except Exception as exc:
            report["checks"]["tesseract_cli"] = {"status": "FAIL", "reason": str(exc)}
    else:
        report["checks"]["tesseract_cli"] = {
            "status": "BLOCKED",
            "reason": f"Windows host={is_win}, tesseract.exe exists={tess.is_file()}, eng.traineddata exists={tessdata.is_file()}",
        }

    # ONNX CPU inference check
    from intelligence.ml_intelligence import run_onnx_domain_classification, verify_model_artifact
    report["checks"]["onnx_integrity"] = verify_model_artifact("onnx/domain_classifier.onnx")
    onnx_pred = run_onnx_domain_classification("Hydraulic pump shaft bearing pressure 16 bar")
    report["checks"]["onnx_cpu_inference"] = onnx_pred.to_dict()

    # ReportLab PDF export check
    from specguard_app.services.report_service import export_report_pdf, export_report_xlsx
    sample_rep = {
        "generated_at": report["generated_at"],
        "document": {"id": "DOC-P9", "filename": "p9_check.pdf", "format": "pdf", "size_bytes": 100, "sha256": "0" * 64},
        "session": {"session_id": "SES-P9", "profile_name": "Mechanical", "profile_version": "built-in", "completeness": "COMPLETE", "ocr_summary_status": "NATIVE_TEXT"},
        "summary": {"total_findings": 0, "severity_counts": {"Critical": 0, "High": 0, "Medium": 0, "Low": 0, "Informational": 0}, "not_evaluated_count": 0, "unverified_rule_count": 0},
        "tolerance_index": {"acceptance_status": "WITHIN ACCEPTABLE TOLERANCE", "tolerance_index": 0.0, "maximum_acceptable_tolerance": 10.0, "tolerance_utilization_pct": 0.0, "raw_tolerance": 0.0, "human_disclaimer": "Verification smoke test."},
        "limitations": [],
        "findings": [],
    }
    pdf_b, _, pdf_backend = export_report_pdf(sample_rep)
    report["checks"]["pdf_export"] = {
        "status": "PASS" if pdf_b.startswith(b"%PDF") else "FAIL",
        "backend": pdf_backend,
        "bytes": len(pdf_b),
    }
    xlsx_b, _, xlsx_backend = export_report_xlsx(sample_rep)
    report["checks"]["xlsx_export"] = {
        "status": "PASS" if xlsx_b else "BLOCKED",
        "backend": xlsx_backend,
        "bytes": len(xlsx_b) if xlsx_b else 0,
    }

    # Protected file SHA-256 verification
    all_protected_ok = True
    for rel, expected in PROTECTED_BASELINES.items():
        fp = ROOT / rel
        if fp.is_file():
            actual = _sha256(fp)
            ok = actual == expected
            report["protected_files"][rel] = {"status": "PASS" if ok else "FAIL", "sha256": actual}
            if not ok:
                all_protected_ok = False
        else:
            report["protected_files"][rel] = {"status": "BLOCKED", "reason": "file_missing"}
            all_protected_ok = False

    # Run all 9 automated suites
    suites = [
        "tests/test_phase2_foundation.py",
        "tests/test_phase3_engines.py",
        "tests/test_phase4_intelligence.py",
        "tests/test_phase4_gate.py",
        "tests/test_phase5_web.py",
        "tests/test_phase5_gap_closure.py",
        "tests/test_phase6_engineering.py",
        "tests/test_phase7_reporting.py",
        "tests/test_phase8_hardening.py",
    ]
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, "-m", "unittest"] + suites, capture_output=True, text=True, cwd=str(ROOT))
    report["checks"]["regression_suites"] = {
        "status": "PASS" if proc.returncode == 0 else "FAIL",
        "duration_s": round(time.perf_counter() - t0, 2),
        "tail": (proc.stderr or proc.stdout).splitlines()[-5:],
    }

    # Real interactive browser E2E cannot be auto-claimed by CLI script
    report["checks"]["interactive_browser_e2e"] = {
        "status": "NOT_TESTED",
        "reason": "Execute manual browser checklist in docs/reports/WINDOWS_PHASE9_RUNBOOK.md on target Windows host.",
    }

    if not report["environment"]["is_windows_x64"] or not is_py311:
        report["recommendation"] = "PENDING_WINDOWS_X64_EXECUTION"
    elif (
        all_protected_ok
        and report["checks"]["regression_suites"]["status"] == "PASS"
        and report["checks"]["tesseract_cli"]["status"] == "PASS"
        and report["dependencies"]["pymupdf"]["status"] == "PASS"
        and report["dependencies"]["openpyxl"]["status"] == "PASS"
        and report["dependencies"]["reportlab"]["status"] == "PASS"
    ):
        report["recommendation"] = "CONDITIONAL_PENDING_MANUAL_BROWSER_AND_REAL_DOC_SIGN_OFF"
    else:
        report["recommendation"] = "NOT_APPROVED"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote verification report: {out_path} (recommendation={report['recommendation']})")
    return report


if __name__ == "__main__":
    out = ROOT / "data" / "reports" / "phase9_windows_verification.json"
    if len(sys.argv) >= 3 and sys.argv[1] == "--out":
        out = Path(sys.argv[2]).resolve()
    run_verification(out)
