# SpecGuard Packaging & Sync Scripts (Staged — Phase 1 Placeholder)

Planned repeatable packaging/synchronization scripts (Phase 8):
- Synchronize the single canonical application source (repository root) into `SpecGuard-Offline-Conda/app/` using an explicit allowlist
- Exclude `data/`, `backups/`, `archive/`, `Doc_offline_pakagee-main/`, and temporary caches from bundle sync
- Regenerate `SHA256SUMS.txt` and verify parity between root canonical source and `SpecGuard-Offline-Conda/app/`
- Never rebuild or overwrite `SpecGuard-Offline-Conda/environment/specguard-conda.tar.gz`

See `docs/architecture/CANONICAL_SOURCE_AND_SYNC.md`.
