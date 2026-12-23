# Python 3.15 compatibility notes

Target: standard CPython 3.15.x, 64-bit Windows (`win_amd64`), not free-threaded Python and not ARM64.

The project uses the Python standard-library `sqlite3` module, so SQLite itself has no third-party wheel requirement.

The deployment dependency set is pinned in `requirements-py315-win_amd64.txt` and split into core/web, desktop and optional ML manifests. The wheelhouse builder resolves the complete dependency graph on the actual CPython 3.15 Windows x64 host with `--only-binary=:all:`. This is the authoritative compatibility check.

References checked on 17 Dec 2026:
- PySide6 6.12.1 advertises Python >=3.10 and <3.16 and includes Windows x86-64 abi3 wheels: https://pypi.org/project/PySide6/6.12.1/
- PyMuPDF documents Windows wheels for Python 3.11–3.15: https://pypi.org/project/Pymupdf/
- Python 3.15 Windows x86-64 wheel coverage is still package-specific; do not infer compatibility from a Linux wheel or a free-threaded `cp315t` wheel.

Important: package metadata and published wheel listings do not replace running `verify_wheelhouse.bat` on the exact target architecture/interpreter.
