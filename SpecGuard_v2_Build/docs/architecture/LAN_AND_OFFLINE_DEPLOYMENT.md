# SpecGuard v2 — Offline & LAN Deployment Operations Guide

## 1. Default Safe Binding (Localhost Only)
SpecGuard v2 binds strictly to **`127.0.0.1:8765`** by default. It never exposes itself to a local area network unless explicitly configured by an administrator.

## 2. Explicit LAN Configuration (Optional)
To enable authenticated department LAN access:
```powershell
set SPECGUARD_HOST=0.0.0.0
set SPECGUARD_PORT=8765
set SPECGUARD_COOKIE_SECURE=false   # Set true when behind local HTTPS reverse proxy
environment\env\python.exe app_v2.py
```
- **Firewall:** Allow inbound TCP `8765` strictly on the internal Private/Domain network profile only. Never expose directly to the public internet.
- **Authentication:** First-run setup creates the administrator account (PBKDF2-HMAC-SHA256, 310,000 iterations, no default passwords). All routes enforce server-side HMAC-signed opaque sessions, CSRF tokens, login rate limiting (5 failures / 5 min), RBAC, and per-user document/session/report/comparison isolation.

## 3. Data, Backup, Restore & Log Locations
| Asset | Location | Notes |
|---|---|---|
| Active v2 database | `data/app_data.db` | SQLite WAL, FK ON, schema v3 |
| Legacy database | `data/specguard.db` | **Read-only preserved baseline — never overwritten** |
| Session signing keys | `data/session_secret.keys.json` | CSPRNG keys, supports live key rotation; **exclude from release sharing** |
| Uploaded originals (v2) | `data/uploads_v2/` | Immutable source files; SHA-256 recorded |
| Logs | `data/logs/specguard_v2.jsonl` | Structured JSONL logs (zero secrets) |
| Database backups | `data/backups/` | Online SQLite backup copies |
| Approved custom profiles | `rules/profiles/` | Immutable versioned JSON files |

### Backup Procedure
1. Use `AppDatabase.backup_to(Path("data/backups"), label="scheduled")` (SQLite online backup API — safe while running; also writes `.db.sha256`).
2. Also archive `data/uploads_v2/` and `rules/profiles/` together with a SHA-256 manifest.

### Restore Procedure
1. Stop SpecGuard v2 cleanly (`Ctrl+C` or `STOP_SPECGUARD_V2.bat`).
2. Move current `data/app_data.db` (and `-wal` / `-shm`) aside as a safety copy.
3. Copy the verified backup `.db` file to `data/app_data.db` and restart `START_SPECGUARD_V2.bat`.
4. Verify `/health` and `/health/ready` return HTTP `200`.

## 4. Shutdown & Restart
- Press `Ctrl+C` in the server console (triggers FastAPI lifespan clean shutdown).
- Verify no orphaned `python.exe` holds port `8765`, then relaunch.
- Database WAL checkpoints cleanly and persists all sessions, findings, decisions, comparisons, and tamper-evident audit logs across restarts.

## 5. Offline Air-Gap Guarantees
- Zero runtime `pip install`, zero external CDNs, zero Google Fonts, zero cloud APIs, zero telemetry.
- Optional ML/ONNX models load strictly from local `models/` with path containment and SHA-256 verification.
