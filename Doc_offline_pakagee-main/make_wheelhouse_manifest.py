from __future__ import annotations
import hashlib, json, platform, sys
from datetime import datetime, timezone
from pathlib import Path

root = Path(__file__).resolve().parent
wheelhouse = root / "wheelhouse"
files = []
for path in sorted(wheelhouse.glob("*.whl")):
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    files.append({"filename": path.name, "size_bytes": path.stat().st_size, "sha256": digest})
manifest = {
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "python": sys.version,
    "implementation": platform.python_implementation(),
    "architecture_bits": platform.architecture()[0],
    "platform": platform.platform(),
    "target": "CPython 3.15 / Windows x86-64",
    "wheel_count": len(files),
    "wheels": files,
}
(wheelhouse / "WHEELHOUSE_MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(f"Manifest written: {len(files)} wheels")
