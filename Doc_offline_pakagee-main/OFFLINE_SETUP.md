# DocReady Offline — CPython 3.15 / Windows x64 Deployment

## Target
- CPython **3.15.x**, 64-bit (`win_amd64`)
- Windows x64
- SQLite database and server-side SQLite sessions; no database server required
- Local-only web server (`127.0.0.1`) and retained PySide6 desktop UI
- No runtime internet or CDN requirement

Do not use this wheelhouse on Python 3.14, 3.13, ARM64, or 32-bit Windows.

## One-time wheelhouse preparation (internet-connected Windows PC)
1. Install CPython 3.15.x **64-bit** and ensure the Python launcher `py` is available.
2. Extract this project.
3. Run `prepare_wheelhouse_py315.bat`.
4. It downloads binary wheels only (`--only-binary=:all:`) for the complete app: FastAPI, Uvicorn, Jinja2, multipart handling, ItsDangerous, python-docx, PyMuPDF, openpyxl, PySide6, NumPy, pandas, scikit-learn and their transitive dependencies. It also downloads pytest/httpx for offline test verification.
5. If pip reports that any dependency has no compatible wheel, preparation stops. Do not copy a partial wheelhouse as a complete deployment package.
6. Run `verify_wheelhouse.bat`. This creates a clean temporary venv, installs exclusively from wheelhouse using `--no-index`, imports the runtime packages, compiles the project and runs the tests. Only treat the wheelhouse as verified if this command exits with code 0.
7. Copy the entire project folder, including the populated `wheelhouse`, to encrypted removable media according to DRDO media-transfer policy.

The wheelhouse manifest contains each wheel's filename, byte size and SHA-256 hash.

## Air-gapped installation
On the DRDO system:
```cmd
install_offline.bat
```
This verifies CPython 3.15 x64 and installs from local wheel files only. It does not contact PyPI.

## Start
```cmd
start_desktop.bat
```
or
```cmd
start_web.bat
```
Web UI: `http://127.0.0.1:8000` (localhost only).

## Initial accounts and security
On first initialization, DocReady creates local `admin` and `reviewer` accounts with unique randomly generated passwords. It writes these one-time credentials to `data/INITIAL_CREDENTIALS.txt`. Read that file locally, sign in, and immediately change both passwords using Account. Protect or securely delete the credentials file after changing the passwords.

For unattended staging, set `DOC_AUDIT_ADMIN_PASSWORD` and `DOC_AUDIT_REVIEWER_PASSWORD` before first startup; these values are used instead of generating credentials. Never use shared default passwords in an operational deployment. Existing databases are not silently reset or overwritten by an application update.

Remove the generated `data/` folder only before first production initialization; do not remove it after operational use because it contains the database and session signing secret.

Session identities are stored server-side in `data/app_data.db`; the browser cookie contains only a signed opaque session ID. Logout deletes the SQLite session. Sessions expire after 8 hours by default (`DOC_AUDIT_SESSION_SECONDS`). A random persistent signing key is created in `data/session_secret.key` unless `DOC_AUDIT_SECRET` is supplied.

## SQLite storage
- `data/app_data.db`: users, roles, documents, profiles, audit logs and sessions.
- `data/uploads/`: uploaded source copies.
- `data/exports/`: reviewed copies.
- `rules/profiles/`: learned format profiles.

## Optional ML and LLM
- ML is an optional signal layer; deterministic engines continue if scikit-learn is absent. The deployment wheelhouse includes ML packages.
- LLM fallback is disabled by default. Configure a local Ollama-compatible endpoint or a GGUF model only if permitted and separately staged. GGUF runtime/model files are not included in this wheelhouse. No LLM suggestion is auto-applied.

## Verification commands
On the connected staging machine:
```cmd
verify_wheelhouse.bat
```
On the installed offline machine:
```cmd
verify_application.bat
```
`verify_application.bat` requires pytest to have been installed from the wheelhouse. The install script installs the application runtime packages only; if you want to run tests on the target, install `requirements-test.txt` from wheelhouse first:
```cmd
.venv\Scripts\python -m pip install --no-index --find-links=wheelhouse -r requirements-test.txt
```

## Important functional limits
- PDF reviewed-copy export adds highlights and correction-note comments for approved findings that can be located precisely. The underlying PDF text is preserved; automatic text replacement/reflow is not claimed. Review the annotations and apply final edits in an approved PDF editor.
- DOCX replacements preserve formatting on unaffected runs in the affected paragraph; complex Word layouts (for example floating text boxes, fields, and tracked changes) still require manual verification.
- GGUF local model inference requires a separate model file and optional `llama-cpp-python` build compatible with the exact Windows/Python target.
- This is a local document-review system, not a hardened network-facing multi-user service. Keep it bound to localhost.

## Automated Windows CI
The GitHub Actions workflow `.github/workflows/windows-tests.yml` runs dependency installation, bytecode compilation and pytest on a Windows x64 runner with CPython 3.15 for pushes and pull requests. A successful hosted CI run is useful verification, but it does not replace building and running the actual offline wheelhouse on the target-class staging PC.

## CI wheelhouse artifact
The Windows GitHub Actions workflow also builds the complete CPython 3.15 x64 wheelhouse, runs the existing `verify_wheelhouse.bat` (which installs with `--no-index` in a clean venv and runs pytest), and uploads the wheelhouse as a short-lived Actions artifact named `docready-py315-win-x64-wheelhouse`. This is a staging artifact for validation/transfer testing, not a signed production release. Verify its manifest and follow the organization's approved media-transfer and integrity-check process before use.
