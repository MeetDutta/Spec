"""Build clean Phase 9 offline Windows x64 release staging directory (non-destructive).

Never copies secrets (session_secret.keys.json), personal DBs, dev caches, or
duplicate obsolete checkpoints. Never overwrites the original Conda-Pack tarball.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parent.parent
RELEASE_DIR = ROOT / "release" / "SpecGuard-v2.0-win64-offline"

INCLUDE_FILES = [
    "app_v2.py",
    "app.py",  # Preserved legacy launcher for rollback
    "START_SPECGUARD_V2.bat",
    "STOP_SPECGUARD_V2.bat",
    "CHECK_SPECGUARD_V2.bat",
    "START_SPECguard.bat",
    "STOP_SPECguard.bat",
    "CHECK_SPECguard.bat",
    "WINDOWS_OFFLINE_DEPLOYMENT.md",
    "README.txt",
    "models/model_registry.json",
    "models/onnx/domain_classifier.onnx",
    "models/onnx/domain_classifier.onnx.data",
    "models/onnx/logical_classifier.onnx",
    "models/onnx/logical_classifier.onnx.data",
    "models/checkpoints/domain_tokenizer.json",
    "models/checkpoints/logical_tokenizer.json",
    "models/checkpoints/ner_vocab.json",
]

INCLUDE_DIRS = [
    "specguard_app",
    "engines",
    "intelligence",
    "specguard",
    "rules",
    "standards",
    "scripts",
    "docs",
    "tests",
]

EXCLUDE_NAMES = {"__pycache__", ".pytest_cache", ".DS_Store", "session_secret.keys.json", ".git"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".db", ".db-wal", ".db-shm"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for c in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(c)
    return h.hexdigest()


def build_release() -> Dict[str, object]:
    if RELEASE_DIR.exists():
        shutil.rmtree(RELEASE_DIR)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)

    # Create clean empty runtime directories (no personal data or secrets!)
    for d in ("data/uploads_v2", "data/exports", "data/backups", "data/logs", "data/reports"):
        (RELEASE_DIR / d).mkdir(parents=True, exist_ok=True)

    copied = 0
    total_bytes = 0
    manifest_files: List[Dict[str, object]] = []

    def copy_one(src: Path, rel: Path) -> None:
        nonlocal copied, total_bytes
        dst = RELEASE_DIR / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        sz = dst.stat().st_size
        copied += 1
        total_bytes += sz
        manifest_files.append({"path": rel.as_posix(), "size_bytes": sz, "sha256": _sha256(dst)})

    for rel_str in INCLUDE_FILES:
        src = ROOT / rel_str
        if src.is_file():
            copy_one(src, Path(rel_str))

    for dir_name in INCLUDE_DIRS:
        src_dir = ROOT / dir_name
        if not src_dir.is_dir():
            continue
        for p in sorted(src_dir.rglob("*")):
            if not p.is_file():
                continue
            if any(part in EXCLUDE_NAMES for part in p.parts):
                continue
            if p.suffix.lower() in EXCLUDE_SUFFIXES:
                continue
            copy_one(p, p.relative_to(ROOT))

    # Write Conda-Pack reference pointer (avoids duplicating 1.26 GB tarball inside repo)
    conda_tar = ROOT / "SpecGuard-Offline-Conda" / "environment" / "specguard-conda.tar.gz"
    conda_info = {
        "bundle_path": "SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz",
        "sha256": _sha256(conda_tar) if conda_tar.is_file() else None,
        "size_bytes": conda_tar.stat().st_size if conda_tar.is_file() else 0,
        "note": "Original Conda-Pack tarball preserved untouched outside staging dir to avoid 1.26 GB duplication. Copy alongside this folder onto target offline USB/server media.",
    }
    (RELEASE_DIR / "CONDA_PACK_REFERENCE.json").write_text(json.dumps(conda_info, indent=2) + "\n", encoding="utf-8")

    manifest = {
        "release_version": "SpecGuard v2.0.0-offline-rc1",
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target_platform": "Windows x64 / Python 3.11 Conda-Pack",
        "file_count": copied,
        "total_bytes": total_bytes,
        "conda_pack_reference": conda_info,
        "secrets_excluded": True,
        "files": manifest_files,
    }
    (RELEASE_DIR / "RELEASE_MANIFEST_SHA256.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Release staged: {RELEASE_DIR} ({copied} files, {total_bytes} bytes)")
    return manifest


if __name__ == "__main__":
    build_release()
