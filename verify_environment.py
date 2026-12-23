#!/usr/bin/env python
"""
SpecGuard Native Environment & Dependency Verifier (Tier 1).

Conforms strictly to agent_rules:
- 01_ARCHITECTURE_AND_CONDA_PACK_MECHANICS.md
- 03_STEP_BY_STEP_UPGRADE_WORKFLOW.md (Phase 3)
- 04_ENVIRONMENT_SPECIFICATION_STANDARDS.md
- 06_TESTING_AND_VERIFICATION_CHECKLIST.md (Tier 1)

Verifies Python interpreter, hard package imports, native C/C++ engine
integrity (OpenCV Canny, PyMuPDF rendering, PyTorch CPU matmul, ONNX Runtime
provider probe), and asserts zero external Tesseract dependencies.
"""

import sys
import os
import platform
from pathlib import Path


def run_verification() -> int:
    fatal_failures = 0
    warnings = 0

    print("=" * 80)
    print(" SpecGuard Offline Environment Verification (Tier 1 Native Probe)")
    print("=" * 80)

    # 1. Python Interpreter Baseline
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    is_64bit = sys.maxsize > 2**32
    if sys.version_info.major == 3 and sys.version_info.minor == 11:
        print(f"[PASS]  python-interpreter       {py_ver} (64-bit: {is_64bit})")
    elif sys.version_info >= (3, 9):
        print(f"[WARN]  python-interpreter       {py_ver} (Notice: SpecGuard standard baseline is 3.11.x)")
        warnings += 1
    else:
        print(f"[FAIL]  python-interpreter       {py_ver} - Python >= 3.9 required, 3.11 recommended")
        fatal_failures += 1

    # 2. Hard Python Package Imports
    core_imports = [
        ("fastapi", "FastAPI ASGI Web Framework", True),
        ("uvicorn", "Uvicorn ASGI Web Server", True),
        ("fitz", "PyMuPDF Document Engine", True),
        ("cv2", "OpenCV Computer Vision Engine", True),
        ("torch", "PyTorch Inference Engine (HARD requirement)", True),
        ("onnxruntime", "ONNX Runtime Inference Engine", True),
        ("docx", "python-docx Document Engine", False),
        ("openpyxl", "OpenPyXL Spreadsheet Engine", False),
        ("numpy", "NumPy Numerical Computing", True),
        ("pandas", "Pandas Tabular Engine", False),
        ("yaml", "PyYAML Configuration Parser", False),
        ("jinja2", "Jinja2 HTML Template Engine", False),
        ("multipart", "python-multipart Streaming Uploads", False),
        ("psutil", "psutil Hardware Diagnostics", False),
    ]

    imported_mods = {}
    for mod_name, desc, is_hard in core_imports:
        try:
            mod = __import__(mod_name)
            ver = getattr(mod, "__version__", "loaded")
            imported_mods[mod_name] = mod
            tag = f"import:{mod_name:<16}"
            print(f"[PASS]  {tag} {ver:<10} - {desc}")
        except Exception as e:
            tag = f"import:{mod_name:<16}"
            if is_hard:
                print(f"[FAIL]  {tag} FAILED     - {desc} ({e})")
                fatal_failures += 1
            else:
                print(f"[WARN]  {tag} MISSING    - {desc} ({e})")
                warnings += 1

    # 3. Native C/C++ Calculations & ABI Integrity Probes
    print("-" * 80)

    # 3a. Native OpenCV Canny Probe
    cv2_mod = imported_mods.get("cv2")
    if cv2_mod:
        try:
            import numpy as np
            # Run Canny on 8x8 synthetic matrix
            probe_mat = np.zeros((8, 8), dtype=np.uint8)
            probe_mat[2:6, 2:6] = 255
            edges = cv2_mod.Canny(probe_mat, 50, 150)
            if edges is not None and edges.shape == (8, 8):
                ver = getattr(cv2_mod, "__version__", "4.x")
                print(f"[PASS]  native:opencv            cv2 {ver} - Canny on 8x8 probe OK")
            else:
                print(f"[FAIL]  native:opencv            Canny edge probe returned unexpected output")
                fatal_failures += 1
        except Exception as e:
            print(f"[FAIL]  native:opencv            OpenCV native kernel execution failed: {e}")
            fatal_failures += 1
    else:
        print("[SKIP]  native:opencv            Skipped (cv2 import failed)")

    # 3b. Native PyMuPDF Render & Text-Extract Probe
    fitz_mod = imported_mods.get("fitz")
    if fitz_mod:
        try:
            doc = fitz_mod.open()
            page = doc.new_page(width=100, height=100)
            page.insert_text((10, 20), "SpecGuard Native Probe OK")
            extracted_text = page.get_text()
            pix = page.get_pixmap()
            doc.close()
            if "SpecGuard" in extracted_text and pix.width == 100:
                print(f"[PASS]  native:pymupdf           pymupdf - render+text-extract on synthetic page OK")
            else:
                print(f"[FAIL]  native:pymupdf           PyMuPDF synthetic page render failed")
                fatal_failures += 1
        except Exception as e:
            print(f"[FAIL]  native:pymupdf           PyMuPDF native engine execution failed: {e}")
            fatal_failures += 1
    else:
        print("[SKIP]  native:pymupdf           Skipped (fitz import failed)")

    # 3c. Native PyTorch CPU Matmul Probe (STRICTLY CPU ONLY)
    torch_mod = imported_mods.get("torch")
    if torch_mod:
        try:
            cuda_active = torch_mod.cuda.is_available()
            if cuda_active:
                print(f"[FAIL]  native:torch             CUDA is active! Violation of CPU-only deployment rule.")
                fatal_failures += 1
            else:
                t = torch_mod.randn(4, 4)
                res = t @ t
                ver = getattr(torch_mod, "__version__", "2.x")
                if res.shape == (4, 4):
                    print(f"[PASS]  native:torch             torch {ver} - matmul on CPU OK (cuda=False)")
                else:
                    print(f"[FAIL]  native:torch             CPU tensor matmul returned invalid shape")
                    fatal_failures += 1
        except Exception as e:
            print(f"[FAIL]  native:torch             PyTorch native tensor engine failed: {e}")
            fatal_failures += 1
    else:
        print("[SKIP]  native:torch             Skipped (torch import failed)")

    # 3d. Native ONNX Runtime Provider Probe
    ort_mod = imported_mods.get("onnxruntime")
    if ort_mod:
        try:
            providers = ort_mod.get_available_providers()
            ver = getattr(ort_mod, "__version__", "1.x")
            if "CPUExecutionProvider" in providers:
                print(f"[PASS]  native:onnxruntime       onnxruntime {ver} - providers: CPUExecutionProvider")
            else:
                print(f"[FAIL]  native:onnxruntime       CPUExecutionProvider not found in {providers}")
                fatal_failures += 1
        except Exception as e:
            print(f"[FAIL]  native:onnxruntime       ONNX Runtime provider query failed: {e}")
            fatal_failures += 1
    else:
        print("[SKIP]  native:onnxruntime       Skipped (onnxruntime import failed)")

    # 4. Zero Tesseract Regression Guard (Rule 04 Rule 5 & Rule 02 §9)
    print("-" * 80)
    try:
        import pytesseract  # type: ignore
        print("[FAIL]  assertion:no-pytesseract - VIOLATION: pytesseract is installed in environment!")
        fatal_failures += 1
    except (ImportError, ModuleNotFoundError):
        print("[PASS]  assertion:no-pytesseract PASS: pytesseract not present")

    # 5. Summary & Return Code
    print("-" * 80)
    if fatal_failures == 0:
        print(f"Environment verification: PASS (0 fatal failures, {warnings} warning(s))")
        print("=" * 80)
        return 0
    else:
        print(f"Environment verification: FAIL ({fatal_failures} fatal failure(s), {warnings} warning(s))")
        print("=" * 80)
        return 1


if __name__ == "__main__":
    sys.exit(run_verification())
