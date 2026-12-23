#!/usr/bin/env python3
"""SpecGuard v2 Server Entry Point (Phase 2 Foundation).

Runs independently alongside legacy app.py without modifying legacy files or
data/specguard.db. Default bind: 127.0.0.1:8765.
"""
from __future__ import annotations

import argparse
import atexit
import os
import sys
from pathlib import Path

import uvicorn

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from specguard_app import __version__
from specguard_app.app import create_app
from specguard_app.config import AppSettings


def main() -> None:
    defaults = AppSettings()
    parser = argparse.ArgumentParser(
        description="SpecGuard v2 — Offline Document Intelligence & Engineering Compliance Foundation"
    )
    parser.add_argument("--host", type=str, default=defaults.host, help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=defaults.port, help="Port number (default: 8765)")
    parser.add_argument("--reload", action="store_true", help="Enable dev auto-reload")
    parser.add_argument("--version", action="store_true", help="Display version and exit")
    args = parser.parse_args()

    if args.version:
        print(f"SpecGuard v{__version__} (100% Offline Foundation)")
        return

    os.environ["SPECGUARD_HOST"] = args.host
    os.environ["SPECGUARD_PORT"] = str(args.port)

    settings = AppSettings(host=args.host, port=args.port)
    settings.ensure_directories()

    pid_file = settings.data_dir / "specguard_v2.pid"
    try:
        pid_file.write_text(str(os.getpid()), encoding="utf-8")
        atexit.register(lambda: pid_file.unlink(missing_ok=True))
    except OSError:
        pass

    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        print(
            "[NOTICE] Non-localhost binding enabled. Authentication, CSRF, RBAC, and "
            "document ownership isolation are active. Use HTTPS when feasible."
        )

    if args.reload:
        uvicorn.run("specguard_app.app:create_app", factory=True, host=args.host, port=args.port, reload=True)
    else:
        app = create_app(settings)
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
