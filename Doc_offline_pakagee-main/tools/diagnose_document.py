"""Run the production parser and each detector independently for diagnostics.
Usage: python tools/diagnose_document.py <document-path>
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from parsers import parse_file  # noqa: E402
from engines.suite import run_all_engines_with_report  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python tools/diagnose_document.py <document-path>")
        return 2
    source = Path(sys.argv[1]).expanduser().resolve()
    if not source.is_file():
        print(f"ERROR: File not found: {source}")
        return 2
    try:
        blocks = parse_file(source)
        report = run_all_engines_with_report(blocks)
    except Exception as exc:
        print(f"PIPELINE FAILED: {type(exc).__name__}: {exc}")
        return 1

    print(f"File: {source.name}")
    print(f"Blocks parsed: {report['blocks_received']}")
    print(f"Total findings: {report['findings_total']}")
    print(f"Elapsed: {report['elapsed_ms']} ms")
    print("\nENGINE STATUS")
    for name, data in report["engines"].items():
        print(f"- {name:20} {data['status']:10} blocks={data['blocks_scanned']:5} findings={data['findings']:4} time={data.get('elapsed_ms', 0):8} ms")
        if data.get("error"):
            print(f"    ERROR: {data['error']}")
    print("\nFINDINGS")
    for finding in report["findings"]:
        print(f"[{finding.error_id}] {finding.err_type} / {finding.confidence}: {finding.original!r}")
        print(f"    {finding.reason}")
        if finding.probable is not None:
            print(f"    Suggested: {finding.probable!r}")
    return 1 if report["status"] != "completed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
