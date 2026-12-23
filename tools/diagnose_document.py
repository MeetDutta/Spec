#!/usr/bin/env python3
"""CLI diagnostic runner for SpecGuard Phase 3 Unified Verification Engine.

Usage: python3 tools/diagnose_document.py <path-to-txt|md|csv|json>
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines import DocBlockView, EngineInput, UnifiedVerificationOrchestrator  # noqa: E402


def _parse_text_only(path: Path) -> List[DocBlockView]:
    ext = path.suffix.lower()
    blocks: List[DocBlockView] = []
    if ext in {".txt", ".md"}:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        buf, raw_buf, start, idx = [], [], 1, 1
        for i, line in enumerate(lines, start=1):
            if line.strip():
                if not buf:
                    start = i
                buf.append(line.strip())
                raw_buf.append(line)
            elif buf:
                blocks.append(DocBlockView(f"B{idx}", f"Story L{start}-{i-1}", " ".join(buf), {"kind": "story", "raw_text": "\n".join(raw_buf)}))
                idx += 1
                buf, raw_buf = [], []
        if buf:
            blocks.append(DocBlockView(f"B{idx}", f"Story L{start}-{len(lines)}", " ".join(buf), {"kind": "story", "raw_text": "\n".join(raw_buf)}))
    elif ext == ".csv":
        with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            rows = list(csv.reader(f))
        exp_cols = max((len(r) for r in rows if any(c.strip() for c in r)), default=0)
        for idx, row in enumerate(rows, start=1):
            if any(c.strip() for c in row):
                blocks.append(DocBlockView(f"B{idx}", f"Row {idx}", " | ".join(c.strip() for c in row), {"kind": "csv", "r": idx, "cols": len(row), "expected_cols": exp_cols}))
    elif ext == ".json":
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        idx = 1

        def walk(obj, trail):
            nonlocal idx
            if isinstance(obj, dict):
                for k, v in obj.items():
                    walk(v, f"{trail}.{k}" if trail else k)
            elif isinstance(obj, list):
                for i, item in enumerate(obj):
                    walk(item, f"{trail}[{i}]")
            elif isinstance(obj, str) and obj.strip():
                blocks.append(DocBlockView(f"B{idx}", trail or "root", obj, {"kind": "json", "path": trail, "raw_text": obj}))
                idx += 1

        walk(data, "")
    else:
        raise ValueError(f"Phase 3 CLI supports .txt/.md/.csv/.json directly; full 7-format parser integrates in Phase 4.")
    return blocks


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python3 tools/diagnose_document.py <document-path>")
        return 2
    target = Path(sys.argv[1]).expanduser().resolve()
    if not target.is_file():
        print(f"ERROR: File not found: {target}")
        return 2
    blocks = _parse_text_only(target)
    orch = UnifiedVerificationOrchestrator()
    report = orch.run(EngineInput(
        document_id=target.name,
        doc_type=target.suffix.lower().lstrip("."),
        filename=target.name,
        blocks=blocks,
    ))
    print(f"File: {target.name} | Completeness: {report.completeness.value} | Fully Verified: {report.fully_verified}")
    print(f"Engines: total={report.engines_total} pass={report.engines_passed} fail={report.engines_failed_findings} skipped={report.engines_skipped} error={report.engines_errored}")
    print(f"Findings: raw={len(report.raw_findings)} consolidated={len(report.consolidated_findings)} | Time={report.total_duration_ms}ms")
    for d in report.diagnostics:
        print(f"  - {d.engine_id:<32} {d.status.value:<8} items={d.items_scanned:<4} findings={d.findings_count:<4} {d.duration_ms:7.2f}ms  {d.message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
