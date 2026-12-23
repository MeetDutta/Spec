# SpecGuard Phase 5 — Web Interface & End-to-End Workflow Architecture

## 1. End-to-End Request & Analysis Flow

```text
Browser (100% Local CSS + JS, Zero CDN, Strict CSP)
   │
   ▼
specguard_app/ (FastAPI + Jinja2 SSR, 127.0.0.1:8765)
   ├── Phase 2 Security Middleware (HMAC-SHA256 SQLite Sessions, CSRF, RBAC, IDOR, Rate Limit, Hash-Chained Audit)
   ├── workspace_routes.py  ──► Dashboard (/), Upload (/upload), Documents (/documents),
   │                            History (/history), Progress (/sessions/{id}/progress),
   │                            Results & Paper Inspector (/sessions/{id}), Safe Download (/documents/{id}/source)
   ├── services/document_service.py  ──► Extension + Magic-Byte Validation (detect_format) + Immutable SHA-256 Storage
   └── services/analysis_service.py  ──► Reuses Phase 4 pipeline (intelligence/pipeline.py)
                                          ├── intelligence/parsers/ (7 formats + OCR/CV)
                                          ├── intelligence/profile_store.py & ProfileRegistry
                                          ├── engines/orchestrator.py (10 ref + contextual + 16 SpecGuard analyzers)
                                          └── intelligence/compliance.py (4-tier MANDATORY/RECOMMENDED/OPTIONAL/SIMILARITY)
                                          ▼
                                     data/app_data.db (Schema v2: analysis_sessions, session_findings)
```

## 2. Database Migration v2 (Non-Destructive, Additive Only)

Added `_migration_v2` to `specguard_app/database.py` using atomic `conn.execute()` calls:
- `analysis_sessions`: stores real session metadata, profile/version, completeness (`COMPLETE|PARTIAL|FAILED|NOT_APPLICABLE`), severity counts, stages, diagnostics, compliance JSON, extraction warnings, and structured blocks/pages/sheets for UI preview.
- `session_findings`: stores consolidated findings with precise location, `bbox_json`, `source_span_json`, evidence, provenance, `finding_kind` (`violation|recommendation|warning|informational|not_evaluated`), reversible `review_status` (`pending|approved|manual|rejected|kept`), `final_text`, and `reviewer_comment`.
- Legacy `data/specguard.db` remains **completely untouched**.

## 3. Individual Finding Highlighting Contract

- **PDF:** displays page numbers and exact extracted bounding-box coordinates (`x0,y0–x1,y1`) per element/finding.
- **DOCX:** highlights the exact paragraph/table row element and displays explicit page-uncertainty notice where rendered page breaks are unavailable.
- **XLSX:** renders worksheet rows/cells with formulas distinct from cached values and highlights affected row/cell keys.
- **Fallback:** when precise visual coordinates are unavailable, displays extracted evidence, location metadata, and explicitly explains why visual coordinates are absent.
- **Never** highlights entire pages for localized defects, and **never** fabricates missing coordinates or page numbers.
