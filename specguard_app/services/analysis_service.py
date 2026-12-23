"""Analysis execution, session persistence, and review decision service (Phase 5).

Reuses Phase 3 (`engines.UnifiedVerificationOrchestrator`) and Phase 4
(`intelligence.pipeline.run_unified_pipeline`, `intelligence.profile_store.VersionedProfileStore`,
`specguard.core.profiles.ProfileRegistry`). Zero duplicated analysis logic.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from intelligence.document_model import ParseStatus, PipelineCompleteness
from intelligence.pipeline import run_unified_pipeline
from intelligence.profile_store import VersionedProfileStore
from specguard.core.profiles import ProfileRegistry
from specguard_app.database import AppDatabase, utc_now_iso
from specguard_app.security.auth import can_access_document

_SEVERITY_CANON = {
    "critical": "Critical",
    "high": "High",
    "medium": "Medium",
    "low": "Low",
    "informational": "Informational",
    "info": "Informational",
}
VALID_REVIEW_STATUSES = {"pending", "approved", "manual", "rejected", "kept"}


def _canon_severity(val: Optional[str]) -> str:
    return _SEVERITY_CANON.get(str(val or "Medium").strip().lower(), "Medium")


def _classify_finding_kind(primary: Any) -> str:
    sev = _canon_severity(primary.severity)
    if primary.provenance_status == "NOT_EVALUATED" or "not evaluated" in primary.description.lower():
        return "not_evaluated"
    if primary.is_contextual:
        return "recommendation" if sev in {"Low", "Informational"} else "warning"
    if sev == "Informational":
        return "informational"
    if sev == "Low":
        return "recommendation"
    if sev == "Medium":
        return "warning"
    return "violation"


def _build_stage_list(
    parse_status: str = "PENDING",
    ocr_status: str = "NOT_APPLICABLE",
    completeness: str = "PENDING",
    compliance_present: bool = False,
) -> List[Dict[str, str]]:
    return [
        {"name": "Document Detection", "status": "COMPLETE" if parse_status not in {"PENDING", "RUNNING"} else parse_status},
        {"name": "Format Parsing", "status": parse_status if parse_status in {"COMPLETE", "PARTIAL", "FAILED", "NOT_APPLICABLE", "PENDING", "RUNNING"} else ("COMPLETE" if parse_status == "OK" else ("PARTIAL" if parse_status == "PARTIAL" else "FAILED"))},
        {"name": "OCR / CV Processing", "status": ocr_status},
        {"name": "Template & Rule Registry", "status": "COMPLETE" if completeness in {"COMPLETE", "PARTIAL"} else ("NOT_APPLICABLE" if completeness == "NOT_APPLICABLE" else completeness)},
        {"name": "Unified Verification Engines", "status": completeness},
        {"name": "Deduplication & Severity", "status": "COMPLETE" if completeness in {"COMPLETE", "PARTIAL"} else completeness},
        {"name": "Compliance Evaluation", "status": "COMPLETE" if (compliance_present and completeness in {"COMPLETE", "PARTIAL"}) else ("NOT_APPLICABLE" if not compliance_present else completeness)},
    ]


class AnalysisService:
    """Orchestrates analysis runs, stores real sessions/findings, and enforces access control."""

    def __init__(self, db: AppDatabase, profiles_dir: Path):
        self.db = db
        self.profiles_dir = Path(profiles_dir).resolve()
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.profile_store = VersionedProfileStore(self.profiles_dir)

    def list_available_profiles(self) -> Dict[str, Any]:
        """Return built-in SpecGuard profiles plus APPROVED versioned custom profiles."""
        builtin = []
        for p in ProfileRegistry.list_profiles():
            builtin.append({
                "key": f"builtin:{p['profile_id']}",
                "profile_id": p["profile_id"],
                "name": p["display_name"],
                "version": "built-in",
                "domain": p["domain"].lower(),
                "source": "SpecGuard ProfileRegistry",
                "description": p["description"],
            })

        custom_approved = []
        seen_ids = set()
        for path in sorted(self.profiles_dir.glob("*_v*.json")):
            m = re.match(r"^(.+)_v(\d+)\.json$", path.name)
            if not m:
                continue
            pid = m.group(1)
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
            prof = self.profile_store.load_latest_approved(pid)
            if prof:
                custom_approved.append({
                    "key": f"custom:{prof['profile_id']}:v{prof['version']}",
                    "profile_id": prof["profile_id"],
                    "name": prof.get("profile_name", pid),
                    "version": f"v{prof['version']}",
                    "domain": prof.get("domain", "general"),
                    "source": "Approved Learned Profile",
                    "description": f"{prof.get('sample_count', 0)} approved sample(s)",
                })

        return {
            "builtin_profiles": builtin,
            "approved_custom_profiles": custom_approved,
            "has_custom_approved": bool(custom_approved),
        }

    def resolve_profile_selection(self, selection_key: str) -> Tuple[str, str, str, str, Optional[Dict[str, Any]]]:
        """Return (profile_id, profile_name, profile_version, domain, template_profile_dict)."""
        key = (selection_key or "builtin:mechanical").strip()
        if key.startswith("custom:"):
            parts = key.split(":")
            if len(parts) >= 3 and parts[2].startswith("v"):
                pid = parts[1]
                ver = int(parts[2][1:])
                prof = self.profile_store.load_version(pid, ver)
                if prof.get("approval_status") != "APPROVED":
                    raise ValueError(f"Profile '{pid}' v{ver} is not approved and cannot be activated.")
                return (
                    str(prof["profile_id"]),
                    str(prof.get("profile_name", pid)),
                    f"v{prof['version']}",
                    str(prof.get("domain", "general")).lower(),
                    prof,
                )
            raise ValueError("Invalid custom profile selection.")

        if key == "none":
            return ("", "No profile selected (general checks only)", "", "general", None)

        pid = key.split(":", 1)[1] if key.startswith("builtin:") else key
        cfg = ProfileRegistry.get_profile(pid)
        return (
            cfg.profile_id,
            cfg.display_name,
            "built-in",
            cfg.domain.lower(),
            None,  # Built-in domain profiles govern analyzer context without inventing mandatory thresholds
        )

    def create_session(
        self,
        doc: Dict[str, Any],
        user: Dict[str, Any],
        profile_selection: str = "builtin:mechanical",
        include_demo_rules: bool = False,
    ) -> str:
        pid, pname, pver, domain, _ = self.resolve_profile_selection(profile_selection)
        session_id = f"SES-{uuid.uuid4().hex[:10].upper()}"
        now = utc_now_iso()
        conn = self.db.connect()
        try:
            conn.execute(
                """
                INSERT INTO analysis_sessions(
                    session_id, document_id, owner_user_id, profile_id, profile_name,
                    profile_version, domain, completeness, fully_verified,
                    demo_rules_enabled, stages_json, current_stage, progress_pct, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?, 'Queued', 5, ?)
                """,
                (
                    session_id,
                    doc["id"],
                    int(user["id"]),
                    pid,
                    pname,
                    pver,
                    domain,
                    1 if include_demo_rules else 0,
                    json.dumps(_build_stage_list("PENDING", "NOT_APPLICABLE", "PENDING")),
                    now,
                ),
            )
            conn.execute(
                "UPDATE documents SET status = 'queued', updated_at = ? WHERE id = ?",
                (now, doc["id"]),
            )
        finally:
            conn.close()
        return session_id

    def run_session_sync(
        self,
        session_id: str,
        doc: Dict[str, Any],
        profile_selection: str = "builtin:mechanical",
        include_demo_rules: bool = False,
    ) -> Dict[str, Any]:
        """Execute unified Phase 4 -> Phase 3 pipeline synchronously and persist real results."""
        started = time.perf_counter()
        pid, pname, pver, domain, template_prof = self.resolve_profile_selection(profile_selection)

        def _update_progress(stage_label: str, pct: int, status: str = "RUNNING") -> None:
            conn = self.db.connect()
            try:
                conn.execute(
                    "UPDATE analysis_sessions SET completeness = ?, current_stage = ?, progress_pct = ? WHERE session_id = ?",
                    (status, stage_label, pct, session_id),
                )
            finally:
                conn.close()

        _update_progress("Parsing & OCR/CV extraction", 25, "RUNNING")
        file_path = Path(doc["stored_path"])
        try:
            res = run_unified_pipeline(
                file_path=file_path,
                template_profile=template_prof,
                domain=domain,
                include_demo_rules=bool(include_demo_rules),
                enable_ocr=True,
            )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            conn = self.db.connect()
            try:
                conn.execute(
                    """
                    UPDATE analysis_sessions
                    SET completeness = 'FAILED', fully_verified = 0, current_stage = 'Failed',
                        progress_pct = 100, error_message = ?, duration_ms = ?,
                        stages_json = ?, completed_at = ?
                    WHERE session_id = ?
                    """,
                    (
                        f"{type(exc).__name__}: {exc}",
                        duration_ms,
                        json.dumps(_build_stage_list("FAILED", "NOT_APPLICABLE", "FAILED")),
                        utc_now_iso(),
                        session_id,
                    ),
                )
                conn.execute("UPDATE documents SET status = 'failed', updated_at = ? WHERE id = ?", (utc_now_iso(), doc["id"]))
            finally:
                conn.close()
            return self.get_session_raw(session_id)  # type: ignore[return-value]

        _update_progress("Persisting findings & diagnostics", 85, "RUNNING")

        parse_res = res.parse_result
        parse_status = parse_res.status.value if parse_res else "ERROR"
        udoc = res.document
        ocr_summary = udoc.ocr_summary_status if udoc else "NOT_APPLICABLE"
        if ocr_summary in {"NOT_NEEDED", "NATIVE_TEXT"}:
            ocr_stage = "NOT_APPLICABLE"
        elif ocr_summary in {"OCR_APPLIED"}:
            ocr_stage = "COMPLETE"
        elif ocr_summary in {"OCR_UNAVAILABLE", "OCR_LOW_CONFIDENCE", "MIXED"}:
            ocr_stage = "PARTIAL"
        else:
            ocr_stage = "FAILED"

        blocks_payload = []
        pages_payload = []
        sheets_payload = []
        doc_stats = {}
        warnings_payload = [asdict(w) for w in (parse_res.warnings if parse_res else [])]

        if udoc:
            doc_stats = udoc.stats()
            for b in udoc.blocks:
                blocks_payload.append({
                    "block_id": b.block_id,
                    "kind": b.kind,
                    "text": b.text,
                    "location": b.location,
                    "page_number": b.page_number,
                    "sheet_name": b.sheet_name,
                    "line_start": b.line_start,
                    "line_end": b.line_end,
                    "heading_level": b.heading_level,
                    "style_name": b.style_name,
                    "font_name": b.font_name,
                    "font_size_pt": b.font_size_pt,
                    "bbox": b.bbox,
                    "text_source": b.text_source,
                    "extraction_confidence": b.extraction_confidence,
                    "meta": b.meta,
                })
            for p in udoc.pages:
                pages_payload.append({
                    "page_number": p.page_number,
                    "width_pt": p.width_pt,
                    "height_pt": p.height_pt,
                    "ocr_status": p.ocr_status,
                    "ocr_confidence": p.ocr_confidence,
                    "column_count": p.column_count,
                })
            for s in udoc.sheets:
                sheets_payload.append({
                    "name": s.name,
                    "max_row": s.max_row,
                    "max_col": s.max_col,
                    "headers": s.headers,
                    "merged_ranges": s.merged_ranges,
                    "formula_count": s.formula_count,
                    "cells": [
                        {
                            "row": c.row,
                            "col": c.col,
                            "coordinate": c.coordinate,
                            "value": str(c.value) if c.value is not None else "",
                            "formula": c.formula,
                            "number_format": c.number_format,
                            "is_merged": c.is_merged,
                        }
                        for c in s.cells[:400]
                    ],
                })

        vr = res.verification_report
        consolidated = vr.consolidated_findings if vr else []
        diagnostics_payload = [d.to_dict() for d in (vr.diagnostics if vr else [])]

        counts = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0, "Informational": 0}
        now = utc_now_iso()
        finding_rows = []
        for cf in consolidated:
            pf = cf.primary_finding
            sev = _canon_severity(pf.severity)
            counts[sev] = counts.get(sev, 0) + 1
            fkind = _classify_finding_kind(pf)
            finding_rows.append((
                session_id,
                cf.consolidated_id,
                pf.rule_id,
                pf.engine_id,
                pf.title,
                pf.description,
                sev,
                pf.category,
                fkind,
                pf.page_number,
                pf.location,
                json.dumps(pf.bbox) if pf.bbox else None,
                json.dumps(pf.bounding_boxes or []),
                json.dumps(pf.source_span) if pf.source_span else None,
                pf.detected_value,
                pf.expected_value,
                pf.evidence,
                pf.source_excerpt,
                pf.confidence,
                pf.confidence_label,
                pf.suggested_correction,
                pf.standard_reference,
                pf.provenance_source,
                pf.provenance_status,
                1 if pf.is_demo else 0,
                1 if pf.is_contextual else 0,
                pf.priority_score,
                "pending",
                None,
                "",
                json.dumps(cf.contributing_engine_ids),
                json.dumps(cf.contributing_rule_ids),
                cf.merge_reason,
                now,
            ))

        comp = res.compliance_report
        mandatory_compliant = None if comp is None else (1 if comp.get("mandatory_compliant") else 0)
        stages = _build_stage_list(
            parse_status=parse_status,
            ocr_status=ocr_stage,
            completeness=res.completeness.value,
            compliance_present=(comp is not None),
        )
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        err_msg = "; ".join(res.notes) if res.notes else ""
        if parse_res and parse_res.error_message and parse_res.error_message not in err_msg:
            err_msg = f"{parse_res.error_message}" + (f" | {err_msg}" if err_msg else "")

        doc_status = "reviewed" if res.completeness == PipelineCompleteness.COMPLETE and not finding_rows else (
            "awaiting_review" if finding_rows else ("failed" if res.completeness == PipelineCompleteness.FAILED else "partial")
        )

        conn = self.db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DELETE FROM session_findings WHERE session_id = ?", (session_id,))
                conn.executemany(
                    """
                    INSERT INTO session_findings(
                        session_id, finding_id, rule_id, engine_id, title, description,
                        severity, category, finding_kind, page_number, location,
                        bbox_json, bounding_boxes_json, source_span_json,
                        detected_value, expected_value, evidence, source_excerpt,
                        confidence, confidence_label, suggested_correction,
                        standard_reference, provenance_source, provenance_status,
                        is_demo, is_contextual, priority_score, review_status,
                        final_text, reviewer_comment, contributing_engines_json,
                        contributing_rules_json, merge_reason, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    finding_rows,
                )
                conn.execute(
                    """
                    UPDATE analysis_sessions
                    SET completeness = ?, fully_verified = ?, parse_status = ?,
                        ocr_summary_status = ?, total_findings = ?,
                        critical_count = ?, high_count = ?, medium_count = ?,
                        low_count = ?, info_count = ?, mandatory_compliant = ?,
                        stages_json = ?, diagnostics_json = ?, compliance_json = ?,
                        document_stats_json = ?, warnings_json = ?,
                        document_blocks_json = ?, document_pages_json = ?,
                        document_sheets_json = ?, error_message = ?,
                        current_stage = 'Finished', progress_pct = 100,
                        duration_ms = ?, completed_at = ?
                    WHERE session_id = ?
                    """,
                    (
                        res.completeness.value,
                        1 if res.fully_verified else 0,
                        parse_status,
                        ocr_summary,
                        len(finding_rows),
                        counts["Critical"],
                        counts["High"],
                        counts["Medium"],
                        counts["Low"],
                        counts["Informational"],
                        mandatory_compliant,
                        json.dumps(stages),
                        json.dumps(diagnostics_payload),
                        json.dumps(comp) if comp is not None else None,
                        json.dumps(doc_stats),
                        json.dumps(warnings_payload),
                        json.dumps(blocks_payload),
                        json.dumps(pages_payload),
                        json.dumps(sheets_payload),
                        err_msg[:2000],
                        duration_ms,
                        now,
                        session_id,
                    ),
                )
                conn.execute(
                    "UPDATE documents SET status = ?, updated_at = ? WHERE id = ?",
                    (doc_status, now, doc["id"]),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

        return self.get_session_raw(session_id)  # type: ignore[return-value]

    def start_session_background(
        self,
        session_id: str,
        doc: Dict[str, Any],
        profile_selection: str = "builtin:mechanical",
        include_demo_rules: bool = False,
    ) -> threading.Thread:
        thread = threading.Thread(
            target=self.run_session_sync,
            args=(session_id, doc, profile_selection, include_demo_rules),
            daemon=True,
            name=f"sg-analysis-{session_id}",
        )
        thread.start()
        return thread

    def get_session_raw(self, session_id: str) -> Optional[Dict[str, Any]]:
        conn = self.db.connect()
        try:
            row = conn.execute(
                """
                SELECT s.*, d.filename, d.sha256 AS doc_sha256, d.size_bytes AS doc_size_bytes,
                       d.owner_user_id AS doc_owner_user_id, d.visibility AS doc_visibility,
                       u.username AS owner_username
                FROM analysis_sessions s
                JOIN documents d ON d.id = s.document_id
                JOIN users u ON u.id = d.owner_user_id
                WHERE s.session_id = ?
                """,
                (session_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_session_if_allowed(self, user: Dict[str, Any], session_id: str) -> Tuple[Optional[Dict[str, Any]], bool]:
        sess = self.get_session_raw(session_id)
        if not sess:
            return None, False
        fake_doc = {"owner_user_id": sess["doc_owner_user_id"], "visibility": sess["doc_visibility"]}
        return sess, can_access_document(user, fake_doc)

    def get_session_findings(
        self,
        session_id: str,
        severity: str = "",
        engine: str = "",
        category: str = "",
        page: str = "",
        review_status: str = "",
        search: str = "",
        sort_by: str = "priority",
    ) -> List[Dict[str, Any]]:
        clauses = ["session_id = ?"]
        params: List[Any] = [session_id]
        if severity:
            clauses.append("LOWER(severity) = LOWER(?)")
            params.append(severity.strip())
        if engine:
            clauses.append("engine_id = ?")
            params.append(engine.strip())
        if category:
            clauses.append("LOWER(category) = LOWER(?)")
            params.append(category.strip())
        if page and page.isdigit():
            clauses.append("page_number = ?")
            params.append(int(page))
        if review_status:
            clauses.append("review_status = ?")
            params.append(review_status.strip().lower())
        if search:
            like = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR description LIKE ? OR evidence LIKE ? OR finding_id LIKE ? OR location LIKE ?)")
            params.extend([like, like, like, like, like])

        order_map = {
            "priority": "COALESCE(priority_score, 0) DESC, finding_id ASC",
            "severity": "CASE severity WHEN 'Critical' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 WHEN 'Low' THEN 4 ELSE 5 END, finding_id ASC",
            "page": "COALESCE(page_number, 999999) ASC, finding_id ASC",
            "id": "finding_id ASC",
        }
        order_sql = order_map.get(sort_by, order_map["priority"])

        conn = self.db.connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM session_findings WHERE {' AND '.join(clauses)} ORDER BY {order_sql}",
                params,
            ).fetchall()
        finally:
            conn.close()

        out = []
        for r in rows:
            d = dict(r)
            d["bbox"] = json.loads(d["bbox_json"]) if d.get("bbox_json") else None
            d["bounding_boxes"] = json.loads(d["bounding_boxes_json"] or "[]")
            d["source_span"] = json.loads(d["source_span_json"]) if d.get("source_span_json") else None
            d["contributing_engines"] = json.loads(d["contributing_engines_json"] or "[]")
            d["contributing_rules"] = json.loads(d["contributing_rules_json"] or "[]")
            out.append(d)
        return out

    def update_finding_decision(
        self,
        session_id: str,
        finding_id: str,
        decision: str,
        manual_text: str = "",
        comment: str = "",
    ) -> Optional[Dict[str, Any]]:
        status = decision.strip().lower()
        if status not in VALID_REVIEW_STATUSES:
            raise ValueError(f"Invalid review decision: '{decision}'.")
        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT * FROM session_findings WHERE session_id = ? AND finding_id = ?",
                (session_id, finding_id),
            ).fetchone()
            if not row:
                return None
            final_text = None
            if status == "approved":
                if row["suggested_correction"] is None:
                    raise ValueError("No automated suggestion exists for this finding; use manual correction instead.")
                final_text = row["suggested_correction"]
            elif status == "manual":
                if not manual_text.strip():
                    raise ValueError("Manual correction text cannot be empty.")
                final_text = manual_text.strip()
            elif status in {"kept", "rejected"}:
                final_text = row["detected_value"]
            conn.execute(
                """
                UPDATE session_findings
                SET review_status = ?, final_text = ?, reviewer_comment = ?, updated_at = ?
                WHERE session_id = ? AND finding_id = ?
                """,
                (status, final_text, (comment or "")[:1000], utc_now_iso(), session_id, finding_id),
            )
            updated = conn.execute(
                "SELECT * FROM session_findings WHERE session_id = ? AND finding_id = ?",
                (session_id, finding_id),
            ).fetchone()
            return dict(updated) if updated else None
        finally:
            conn.close()

    def list_sessions_for_user(self, user: Dict[str, Any], limit: int = 100) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(500, int(limit)))
        conn = self.db.connect()
        try:
            if user["role"] == "admin":
                rows = conn.execute(
                    """
                    SELECT s.session_id, s.document_id, d.filename, s.profile_name, s.profile_version,
                           s.completeness, s.fully_verified, s.total_findings,
                           s.critical_count, s.high_count, s.medium_count, s.low_count, s.info_count,
                           s.duration_ms, s.created_at, s.completed_at, u.username AS owner_username
                    FROM analysis_sessions s
                    JOIN documents d ON d.id = s.document_id
                    JOIN users u ON u.id = d.owner_user_id
                    ORDER BY s.created_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT s.session_id, s.document_id, d.filename, s.profile_name, s.profile_version,
                           s.completeness, s.fully_verified, s.total_findings,
                           s.critical_count, s.high_count, s.medium_count, s.low_count, s.info_count,
                           s.duration_ms, s.created_at, s.completed_at, u.username AS owner_username
                    FROM analysis_sessions s
                    JOIN documents d ON d.id = s.document_id
                    JOIN users u ON u.id = d.owner_user_id
                    WHERE d.owner_user_id = ? OR d.visibility = 'shared'
                    ORDER BY s.created_at DESC
                    LIMIT ?
                    """,
                    (int(user["id"]), safe_limit),
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_dashboard_stats(self, user: Dict[str, Any]) -> Dict[str, Any]:
        """Compute 100% real dashboard metrics scoped to the authenticated user."""
        conn = self.db.connect()
        try:
            if user["role"] == "admin":
                doc_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
                sess_count = conn.execute("SELECT COUNT(*) FROM analysis_sessions").fetchone()[0]
                awaiting = conn.execute(
                    "SELECT COUNT(DISTINCT session_id) FROM session_findings WHERE review_status = 'pending'"
                ).fetchone()[0]
                sev_rows = conn.execute(
                    "SELECT severity, COUNT(*) AS cnt FROM session_findings GROUP BY severity"
                ).fetchall()
                recent_activity = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT timestamp, username, action, resource_type, resource_id, detail FROM audit_logs ORDER BY id DESC LIMIT 10"
                    ).fetchall()
                ]
            else:
                uid = int(user["id"])
                doc_count = conn.execute(
                    "SELECT COUNT(*) FROM documents WHERE owner_user_id = ? OR visibility = 'shared'", (uid,)
                ).fetchone()[0]
                sess_count = conn.execute(
                    """
                    SELECT COUNT(*) FROM analysis_sessions s
                    JOIN documents d ON d.id = s.document_id
                    WHERE d.owner_user_id = ? OR d.visibility = 'shared'
                    """,
                    (uid,),
                ).fetchone()[0]
                awaiting = conn.execute(
                    """
                    SELECT COUNT(DISTINCT sf.session_id) FROM session_findings sf
                    JOIN analysis_sessions s ON s.session_id = sf.session_id
                    JOIN documents d ON d.id = s.document_id
                    WHERE sf.review_status = 'pending' AND (d.owner_user_id = ? OR d.visibility = 'shared')
                    """,
                    (uid,),
                ).fetchone()[0]
                sev_rows = conn.execute(
                    """
                    SELECT sf.severity, COUNT(*) AS cnt FROM session_findings sf
                    JOIN analysis_sessions s ON s.session_id = sf.session_id
                    JOIN documents d ON d.id = s.document_id
                    WHERE d.owner_user_id = ? OR d.visibility = 'shared'
                    GROUP BY sf.severity
                    """,
                    (uid,),
                ).fetchall()
                recent_activity = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT timestamp, username, action, resource_type, resource_id, detail FROM audit_logs WHERE user_id = ? ORDER BY id DESC LIMIT 10",
                        (uid,),
                    ).fetchall()
                ]
        finally:
            conn.close()

        severity_counts = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0, "Informational": 0}
        for r in sev_rows:
            k = _canon_severity(r[0])
            severity_counts[k] = severity_counts.get(k, 0) + int(r[1])

        return {
            "total_documents": int(doc_count),
            "total_sessions": int(sess_count),
            "awaiting_review": int(awaiting),
            "severity_counts": severity_counts,
            "recent_sessions": self.list_sessions_for_user(user, limit=8),
            "recent_activity": recent_activity,
        }
