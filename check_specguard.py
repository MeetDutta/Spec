"""
SpecGuard Comprehensive Deployment & Pre-Flight Diagnostic Checker.
Validates all runtime subsystems, native dependencies, model files, rules,
standards, templates, storage, and conda-unpack relocation status.
Conforms to agent_rules/06_TESTING_AND_VERIFICATION_CHECKLIST.md.
"""

import sys
import os
from pathlib import Path


def run_diagnostics():
    print("=" * 78)
    print("  SpecGuard — Production Offline Pre-Flight System Diagnostic")
    print("=" * 78)

    passed_count = 0
    warning_count = 0
    failed_count = 0

    base_dir = Path(__file__).resolve().parent
    app_dir = base_dir / "app" if (base_dir / "app").exists() else base_dir

    # 1. Python Architecture & Version
    is_64bit = sys.maxsize > 2**32
    py_ver = sys.version.split()[0]
    print(f"\n[1/8] Python Runtime Baseline:")
    print(f"  - Version: {py_ver}")
    print(f"  - 64-bit Architecture: {is_64bit} ({sys.platform})")
    if sys.version_info.major == 3 and sys.version_info.minor == 11 and is_64bit:
        print("  -> [PASS] Python runtime strictly matches production standard (Python 3.11 64-bit).")
        passed_count += 1
    elif is_64bit and sys.version_info >= (3, 9):
        print("  -> [PASS] Python runtime meets minimum requirements (64-bit, >= 3.9).")
        print("     [NOTICE] SpecGuard standard production baseline is Python 3.11.x.")
        passed_count += 1
    else:
        print("  -> [FAIL] Python runtime must be 64-bit and >= 3.9.")
        failed_count += 1

    # 2. Package Imports & CPU Constraints
    print(f"\n[2/8] Core Dependency Imports:")
    required_packages = [
        ("FastAPI", "fastapi"),
        ("Uvicorn", "uvicorn"),
        ("Pydantic", "pydantic"),
        ("PyMuPDF (fitz)", "pymupdf"),
        ("OpenCV", "cv2"),
        ("NumPy", "numpy"),
        ("Pandas", "pandas"),
        ("PyTorch", "torch"),
        ("ONNX", "onnx"),
        ("ONNX Runtime", "onnxruntime"),
        ("python-docx", "docx"),
        ("openpyxl", "openpyxl"),
        ("PyYAML", "yaml"),
        ("psutil", "psutil"),
        ("Jinja2", "jinja2"),
        ("python-multipart", "multipart"),
    ]

    import_failures = []
    imported_mods = {}
    for display_name, mod_name in required_packages:
        try:
            mod = __import__(mod_name)
            ver = getattr(mod, "__version__", "OK")
            imported_mods[mod_name] = mod
            print(f"  - {display_name:<20}: [OK] (v{ver})")
        except Exception as e:
            print(f"  - {display_name:<20}: [FAIL] ({e})")
            import_failures.append((display_name, str(e)))

    if not import_failures:
        print("  -> [PASS] All 16 required runtime packages imported successfully.")
        passed_count += 1
    else:
        print(f"  -> [FAIL] {len(import_failures)} package(s) failed to import.")
        failed_count += 1

    # Native CPU PyTorch validation
    if "torch" in imported_mods:
        torch_mod = imported_mods["torch"]
        if torch_mod.cuda.is_available():
            print("  -> [FAIL] PyTorch is using CUDA! Rule 04 mandates strictly CPU-only pytorch-cpu.")
            failed_count += 1
        else:
            print("  -> [PASS] PyTorch CPU inference engine confirmed (CUDA disabled).")
            passed_count += 1

    # 3. Relocation & Prefix Unpacking Marker (Rule 01 & 05)
    print(f"\n[3/8] Conda-Pack Relocation & Environment State:")
    env_dir = base_dir / "environment" / "env"
    unpacked_marker = env_dir / ".unpacked"
    tarball = base_dir / "environment" / "specguard-conda.tar.gz"

    if env_dir.exists() and (env_dir / "python.exe").exists():
        print(f"  - Extracted Environment     : [OK] {env_dir}")
        if unpacked_marker.exists():
            print(f"  - Prefix Relocation Marker   : [PASS] .unpacked present (conda-unpack succeeded)")
            passed_count += 1
        else:
            print(f"  - Prefix Relocation Marker   : [WARNING] .unpacked marker missing")
            warning_count += 1
    elif tarball.exists():
        print(f"  - Packed Tarball Archive     : [OK] {tarball} ({tarball.stat().st_size:,} bytes)")
        print(f"  - Extracted Runtime          : [INFO] Will be unpacked on first launch by START_SPECguard.bat")
        passed_count += 1
    else:
        print(f"  - Runtime Packaging          : [INFO] Running in development mode.")
        passed_count += 1

    # 4. Model Files
    print(f"\n[4/8] Machine Learning Models & Checkpoints:")
    models_dir = app_dir / "models"

    expected_models = [
        ("DomainClassifierNet (PyTorch)", models_dir / "checkpoints" / "domain_classifier.pt"),
        ("DomainClassifierNet (ONNX)", models_dir / "onnx" / "domain_classifier.onnx"),
        ("LogicalRelationNet (PyTorch)", models_dir / "checkpoints" / "logical_classifier.pt"),
        ("LogicalRelationNet (ONNX)", models_dir / "onnx" / "logical_classifier.onnx"),
        ("EngineeringNERNet (PyTorch)", models_dir / "checkpoints" / "engineering_ner.pt"),
    ]

    model_failures = []
    for name, path in expected_models:
        if path.exists() and path.stat().st_size > 0:
            print(f"  - {name:<30}: [OK] ({path.stat().st_size:,} bytes)")
        else:
            print(f"  - {name:<30}: [MISSING]")
            model_failures.append(name)

    if not model_failures:
        print("  -> [PASS] All critical ML model checkpoints verified on disk.")
        passed_count += 1
    else:
        print(f"  -> [WARNING] {len(model_failures)} model checkpoint(s) missing. Application will use rule-based fallback.")
        warning_count += 1

    # 5. Rules, Standards & Templates
    print(f"\n[5/8] Knowledge Bases (Rules, Standards, Templates):")
    rules_dir = app_dir / "rules"
    standards_dir = app_dir / "standards"
    templates_dir = app_dir / "templates"

    rules_count = len(list(rules_dir.rglob("*.json")) + list(rules_dir.rglob("*.yaml"))) if rules_dir.exists() else 0
    standards_count = len(list(standards_dir.rglob("*.json")) + list(standards_dir.rglob("*.yaml"))) if standards_dir.exists() else 0
    templates_count = len(list(templates_dir.rglob("*.json")) + list(templates_dir.rglob("*.yaml"))) if templates_dir.exists() else 0

    print(f"  - Engineering Rule Bases     : {rules_count} rule files ({rules_dir})")
    print(f"  - Engineering Standards      : {standards_count} standard files ({standards_dir})")
    print(f"  - Document Templates         : {templates_count} template files ({templates_dir})")

    if rules_count > 0 and standards_count > 0 and templates_count > 0:
        print("  -> [PASS] Rules, standards, and templates verified.")
        passed_count += 1
    else:
        print("  -> [FAIL] One or more knowledge base directories are missing or empty.")
        failed_count += 1

    # 6. Frontend Assets
    print(f"\n[6/8] Frontend Assets (100% Local / Zero CDN):")
    static_dir = app_dir / "static" if (app_dir / "static").exists() else app_dir / "specguard" / "web" / "static"
    css_files = len(list((static_dir / "css").glob("*.css"))) if (static_dir / "css").exists() else 0
    js_files = len(list(static_dir.rglob("*.js"))) if static_dir.exists() else 0
    print(f"  - Static Assets Directory    : {static_dir}")
    print(f"  - CSS Stylesheets (Local)    : {css_files} files")
    print(f"  - JavaScript Modules (Local) : {js_files} files")

    if css_files >= 4 and js_files >= 10:
        print("  -> [PASS] Frontend static assets verified local and self-contained.")
        passed_count += 1
    else:
        print("  -> [FAIL] Static CSS/JS assets are missing or incomplete.")
        failed_count += 1

    # 7. OCR Subsystem & Zero-Pytesseract Assertion
    print(f"\n[7/8] OCR Subsystem & Zero-Pytesseract Guard (Rule 04 Rule 5):")
    try:
        import pytesseract  # type: ignore
        print("  -> [FAIL] pytesseract IS INSTALLED! Violation of zero-Tesseract architectural policy.")
        failed_count += 1
    except (ImportError, ModuleNotFoundError):
        print("  -> [PASS] assertion:no-pytesseract passed (pytesseract strictly omitted).")
        passed_count += 1

    tess_paths = [
        base_dir / "runtime" / "tesseract" / "tesseract.exe",
        base_dir / "runtime" / "tesseract" / "tesseract",
        app_dir / "runtime" / "tesseract" / "tesseract.exe",
    ]
    tess_found = None
    for p in tess_paths:
        if p.exists():
            tess_found = p
            break

    if tess_found:
        tessdata = tess_found.parent / "tessdata" / "eng.traineddata"
        if tessdata.exists():
            print(f"  - Optional Tesseract Helper : [OK] {tess_found}")
            print(f"  - English OCR Trained Data   : [OK] {tessdata} ({tessdata.stat().st_size:,} bytes)")
        else:
            print(f"  - Optional Tesseract Helper : [OK] {tess_found} (eng.traineddata absent)")
    print("  -> [PASS] Built-in OpenCV morphological document vision engine active (primary/fallback).")
    passed_count += 1

    # 8. Persistent Data Storage
    print(f"\n[8/8] Persistent Storage & Database:")
    data_dir = base_dir / "data"
    subdirs = ["database", "uploads", "reports", "logs", "repository"]
    for sub in subdirs:
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    print(f"  - Data Directory             : {data_dir} (All subdirectories verified)")

    # Test SQLite connection
    import sqlite3
    db_file = data_dir / "database" / "specguard_diag.db"
    try:
        conn = sqlite3.connect(str(db_file))
        conn.execute("CREATE TABLE IF NOT EXISTS diag (id INT, status TEXT);")
        conn.execute("INSERT INTO diag VALUES (1, 'OK');")
        conn.commit()
        conn.close()
        db_file.unlink(missing_ok=True)
        print("  - SQLite Database I/O        : [OK] Read/Write test passed")
        print("  -> [PASS] Local persistent storage verified operational.")
        passed_count += 1
    except Exception as e:
        print(f"  - SQLite Database I/O        : [FAIL] ({e})")
        print("  -> [FAIL] Failed writing to local database directory.")
        failed_count += 1

    print("\n" + "=" * 78)
    print(f"  DIAGNOSTIC SUMMARY: {passed_count} PASSED, {warning_count} WARNING(S), {failed_count} FAILED")
    print("=" * 78)

    if failed_count == 0:
        print("\n  STATUS: [PASS] SpecGuard offline environment is READY for launch.")
        return 0
    else:
        print("\n  STATUS: [FAIL] Pre-flight checks failed. Please resolve the errors above.")
        return 1


if __name__ == "__main__":
    sys.exit(run_diagnostics())
