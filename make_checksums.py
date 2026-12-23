#!/usr/bin/env python
"""
SpecGuard Checksum Generator.

Calculates SHA-256 hashes for all critical distribution artifacts and generates
SHA256SUMS.txt conforming to Rule 03 Phase 5 and Rule 01 §4.
"""

import sys
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def compute_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def generate_checksums():
    print("[*] Generating SHA-256 checksums for SpecGuard distribution...")

    tracked_files = [
        "environment/specguard-conda.tar.gz",
        "environment.yml",
        "requirements-conda.txt",
        "MODEL_MANIFEST.json",
        "CONDA_RUNTIME_AUDIT.md",
        "OFFLINE_TEST_REPORT.md",
        "WINDOWS_OFFLINE_DEPLOYMENT.md",
        "CLEANUP_REPORT.md",
        "README.txt",
        "START_SPECguard.bat",
        "STOP_SPECguard.bat",
        "CHECK_SPECguard.bat",
        "check_specguard.py",
        "verify_environment.py",
        "offline_e2e_test.py",
        "runtime/tesseract/tesseract.exe",
        "runtime/tesseract/tessdata/eng.traineddata",
    ]

    lines = []
    # Check both root and SpecGuard-Offline-Conda
    for rel_path in tracked_files:
        target = ROOT / rel_path
        if not target.exists():
            # Check inside SpecGuard-Offline-Conda
            alt_target = ROOT / "SpecGuard-Offline-Conda" / rel_path
            if alt_target.exists():
                target = alt_target

        if target.exists() and target.is_file():
            digest = compute_sha256(target)
            lines.append(f"{digest}  {rel_path}")
            print(f"  [OK] {rel_path} -> {digest[:16]}...")
        else:
            print(f"  [SKIP] Optional/absent: {rel_path}")

    sums_file = ROOT / "SHA256SUMS.txt"
    sums_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n[PASS] Successfully written checksums to: {sums_file}")

    # Also update SpecGuard-Offline-Conda/SHA256SUMS.txt if directory exists
    pkg_sums = ROOT / "SpecGuard-Offline-Conda" / "SHA256SUMS.txt"
    if pkg_sums.parent.exists():
        pkg_sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"[PASS] Successfully synchronized to: {pkg_sums}")

    return 0


if __name__ == "__main__":
    sys.exit(generate_checksums())
