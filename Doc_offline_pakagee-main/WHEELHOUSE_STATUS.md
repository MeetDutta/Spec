# Wheelhouse Status — CPython 3.15 / Windows x64

**Status: NOT POPULATED in this build.**

This environment has no outbound package-index/network access, so actual `.whl` binaries could not be downloaded here. No dummy files or incompatible wheels have been substituted.

To generate the real wheelhouse:
1. Use an internet-connected Windows x64 machine.
2. Install CPython 3.15.x 64-bit and ensure `py -3.15` works.
3. Run `prepare_wheelhouse_py315.bat`.
4. Run `verify_wheelhouse.bat`.
5. Confirm the verification exits with code `0` and `wheelhouse/WHEELHOUSE_MANIFEST.json` lists all wheel files.
6. Only then copy the complete project to the air-gapped machine.

The preparation script uses binary wheels only. If a package has no compatible wheel for CPython 3.15 / Windows x64, the script fails rather than silently creating a source-only or wrong-platform package.

The wheelhouse is intentionally not described as complete until that test succeeds.
