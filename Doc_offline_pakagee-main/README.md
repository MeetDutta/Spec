# DocReady Offline

Offline-first document auditing workspace with a retained PySide6 desktop UI and an additional FastAPI web interface.

- 10 deterministic verification engines
- Optional ML structural/anomaly signals
- Optional local LLM fallback resolver (disabled by default)
- Multi-sample format profile learning and matching
- Document/profile and profile/profile comparison
- Native-format reviewed-copy export with original preservation
- SQLite users, roles and audit logs
- Local-only web server with no CDN dependency

Start here: read [OFFLINE_SETUP.md](OFFLINE_SETUP.md). Audit/testing details: [AUDIT_REPORT.md](AUDIT_REPORT.md).


## Live side-by-side review (desktop)

The desktop reviewer displays the untouched original on the left and a live reviewed
render on the right. Confirm Probable Value and Apply Manual Value immediately update
the reviewed pane; Keep Original leaves that text unchanged. Selecting an issue
highlights the source and reviewed values and jumps to the relevant block. Scrolling
either preview now synchronizes the other pane. Use Save New Copy to export accepted
changes; the source file is not modified.
