#!/usr/bin/env python3
"""Root-aware SHA-256 manifest verification helper.

Fixes the Phase 1 exclusion rule so ONLY the root-level `backups/` folder is
excluded, while `data/backups/` and nested project directories ARE tracked.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys
import time


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def scan_workspace(root: pathlib.Path):
    records = []
    symlinks = []
    total_bytes = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = pathlib.Path(dirpath)
        rel_dp = dp.relative_to(root)
        pruned = []
        for d in sorted(dirnames):
            p = dp / d
            # Exclude ONLY root-level `backups/` (NOT `data/backups/`!)
            if rel_dp == pathlib.Path(".") and d == "backups":
                continue
            if d in {"__pycache__", ".git"}:
                continue
            if p.is_symlink():
                symlinks.append({"path": str(p.relative_to(root)), "target": os.readlink(p)})
                continue
            pruned.append(d)
        dirnames[:] = pruned

        for fn in sorted(filenames):
            if fn == ".DS_Store":
                continue
            p = dp / fn
            rel = str(p.relative_to(root))
            if p.is_symlink():
                symlinks.append({"path": rel, "target": os.readlink(p)})
                continue
            size = p.stat().st_size
            records.append({"path": rel, "size": size, "sha256": sha256_file(p)})
            total_bytes += size
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(root),
        "file_count": len(records),
        "total_bytes": total_bytes,
        "symlinks": symlinks,
        "files": records,
    }


def main() -> int:
    root = pathlib.Path(__file__).resolve().parent.parent
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else root / "backups" / "phase2_manifest.json"
    manifest = scan_workspace(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    has_data_backups = any(r["path"].startswith("data/backups/") for r in manifest["files"])
    print(f"Manifest written: {out} ({manifest['file_count']} files, data/backups included={has_data_backups})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
