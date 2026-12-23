"""Phase 7 routes: Formal Reports, Offline Exports, and Revision Comparison."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from intelligence.parsers.unified_parser import parse_document
from intelligence.revision_comparator import compare_unified_documents
from specguard_app.database import utc_now_iso
from specguard_app.security.auth import get_current_user, require_user
from specguard_app.security.csrf import validate_csrf
from specguard_app.services.document_service import to_public_document
from specguard_app.services.report_service import (
    build_session_report,
    export_report_csv,
    export_report_html,
    export_report_json,
    export_report_pdf,
    export_report_xlsx,
)

router = APIRouter()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _render(request: Request, template_name: str, **ctx):
    user = get_current_user(request)
    sess = getattr(request.state, "session", None)
    cfg = request.app.state.settings
    html = request.app.state.templates.get_template(template_name).render(
        request=request,
        app_name=cfg.app_name,
        app_version=cfg.version,
        user=user,
        csrf_token=(sess.get("csrf_token", "") if sess else ""),
        **ctx,
    )
    return HTMLResponse(html)


def _require_html_or_redirect(request: Request):
    user = get_current_user(request)
    if not user:
        return None, RedirectResponse("/login", status_code=303)
    return user, None


def _safe_filename_stem(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(str(name)).stem).strip("._")
    return stem[:60] or "specguard_report"


def _load_report_for_user(request: Request, session_id: str, user: Dict[str, Any]):
    sess, allowed = request.app.state.analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        request.app.state.audit.log(
            "unauthorized_report_access",
            username=user["username"],
            user_id=user["id"],
            resource_type="session",
            resource_id=session_id,
            detail="Denied unauthorized report/export attempt.",
            ip_addr=_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Access denied.")
    raw_doc = request.app.state.doc_service.get_raw(sess["document_id"])
    doc_pub = to_public_document(raw_doc) if raw_doc else {
        "id": sess["document_id"],
        "filename": sess.get("filename", "document"),
        "format": Path(str(sess.get("filename", ""))).suffix.lower().lstrip("."),
        "size_bytes": 0,
        "sha256": "",
    }
    findings = request.app.state.analysis_service.get_session_findings(session_id)
    return build_session_report(sess, doc_pub, findings)


@router.get("/sessions/{session_id}/report", response_class=HTMLResponse)
def view_session_report(request: Request, session_id: str):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    report = _load_report_for_user(request, session_id, user)
    request.app.state.audit.log(
        "report_viewed",
        username=user["username"],
        user_id=user["id"],
        resource_type="session",
        resource_id=session_id,
        detail=f"total_findings={report['summary']['total_findings']}",
        ip_addr=_client_ip(request),
    )
    return _render(request, "report_view.html", active_nav="history", report=report)


@router.get("/api/sessions/{session_id}/report")
def api_session_report(request: Request, session_id: str):
    user = require_user(request)
    report = _load_report_for_user(request, session_id, user)
    request.app.state.audit.log(
        "report_api_accessed",
        username=user["username"],
        user_id=user["id"],
        resource_type="session",
        resource_id=session_id,
        detail=f"total_findings={report['summary']['total_findings']}",
        ip_addr=_client_ip(request),
    )
    return JSONResponse(report)


@router.get("/sessions/{session_id}/export/{fmt}")
def export_session_report(request: Request, session_id: str, fmt: str):
    user = require_user(request)
    fmt_clean = (fmt or "").strip().lower()
    if fmt_clean not in {"json", "csv", "html", "pdf", "xlsx"}:
        raise HTTPException(status_code=400, detail=f"Unsupported export format '{fmt}'.")

    report = _load_report_for_user(request, session_id, user)
    if fmt_clean == "json":
        payload, ctype, backend = export_report_json(report)
    elif fmt_clean == "csv":
        payload, ctype, backend = export_report_csv(report)
    elif fmt_clean == "html":
        payload, ctype, backend = export_report_html(report)
    elif fmt_clean == "pdf":
        payload, ctype, backend = export_report_pdf(report)
    else:
        payload, ctype, backend = export_report_xlsx(report)
        if payload is None:
            return JSONResponse(
                {"status": "exporter_unavailable", "detail": "OpenPyXL is not installed on this host. Available in Windows x64 Conda-Pack."},
                status_code=503,
            )

    conn = request.app.state.db.connect()
    try:
        conn.execute(
            """
            INSERT INTO report_exports(export_id, session_id, format, backend, byte_size, exported_by_user_id, exported_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (f"EXP-{uuid.uuid4().hex[:10].upper()}", session_id, fmt_clean, backend, len(payload), int(user["id"]), utc_now_iso()),
        )
    finally:
        conn.close()

    request.app.state.audit.log(
        "report_exported",
        username=user["username"],
        user_id=user["id"],
        resource_type="session",
        resource_id=session_id,
        detail=f"format={fmt_clean}, backend={backend}, bytes={len(payload)}",
        ip_addr=_client_ip(request),
    )

    stem = _safe_filename_stem(report["document"]["filename"])
    fname = f"{stem}_{session_id}.{fmt_clean}"
    return Response(
        content=payload,
        media_type=ctype,
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "X-SpecGuard-Export-Backend": backend,
        },
    )


@router.get("/compare", response_class=HTMLResponse)
def compare_page(request: Request):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    docs = [to_public_document(d) for d in request.app.state.doc_service.list_accessible(user)]
    conn = request.app.state.db.connect()
    try:
        if user["role"] == "admin":
            rows = conn.execute("SELECT comparison_id, doc_a_name, doc_b_name, overall_similarity, change_count, created_at FROM document_comparisons ORDER BY created_at DESC LIMIT 30").fetchall()
        else:
            rows = conn.execute("SELECT comparison_id, doc_a_name, doc_b_name, overall_similarity, change_count, created_at FROM document_comparisons WHERE owner_user_id = ? ORDER BY created_at DESC LIMIT 30", (int(user["id"]),)).fetchall()
        history = [dict(r) for r in rows]
    finally:
        conn.close()
    return _render(request, "compare.html", active_nav="compare", docs=docs, history=history, error=None)


@router.post("/compare")
async def run_document_comparison(
    request: Request,
    doc_a_id: str = Form(...),
    doc_b_id: str = Form(...),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    user = require_user(request)
    ds = request.app.state.doc_service

    doc_a, allow_a = ds.get_if_allowed(user, doc_a_id)
    doc_b, allow_b = ds.get_if_allowed(user, doc_b_id)
    if doc_a is None or doc_b is None:
        raise HTTPException(status_code=404, detail="One or both documents not found.")
    if not allow_a or not allow_b:
        request.app.state.audit.log(
            "unauthorized_comparison_access",
            username=user["username"],
            user_id=user["id"],
            resource_type="comparison",
            resource_id=f"{doc_a_id}:{doc_b_id}",
            detail="Denied unauthorized document comparison attempt.",
            ip_addr=_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Access denied.")

    res_a = parse_document(Path(doc_a["stored_path"]))
    res_b = parse_document(Path(doc_b["stored_path"]))
    if res_a.document is None or res_b.document is None:
        raise HTTPException(status_code=400, detail="Could not parse one or both documents for comparison.")

    rep = compare_unified_documents(res_a.document, res_b.document)
    rep_dict = rep.to_dict()
    cid = f"CMP-{uuid.uuid4().hex[:10].upper()}"
    conn = request.app.state.db.connect()
    try:
        conn.execute(
            """
            INSERT INTO document_comparisons(
                comparison_id, owner_user_id, doc_a_id, doc_b_id, doc_a_name, doc_b_name,
                doc_a_sha256, doc_b_sha256, overall_similarity, change_count,
                whitespace_ignored, report_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid, int(user["id"]), doc_a["id"], doc_b["id"], doc_a["filename"], doc_b["filename"],
                doc_a["sha256"], doc_b["sha256"], rep.overall_similarity, len(rep.changes),
                rep.whitespace_only_diffs_ignored, json.dumps(rep_dict), utc_now_iso(),
            ),
        )
    finally:
        conn.close()

    request.app.state.audit.log(
        "document_compared",
        username=user["username"],
        user_id=user["id"],
        resource_type="comparison",
        resource_id=cid,
        detail=f"{doc_a['id']} vs {doc_b['id']}: {len(rep.changes)} changes",
        ip_addr=_client_ip(request),
    )
    return RedirectResponse(f"/comparisons/{cid}", status_code=303)


def _get_comparison_if_allowed(request: Request, comparison_id: str, user: Dict[str, Any]):
    conn = request.app.state.db.connect()
    try:
        row = conn.execute("SELECT * FROM document_comparisons WHERE comparison_id = ?", (comparison_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail="Comparison not found.")
    rec = dict(row)
    if user["role"] != "admin" and int(rec["owner_user_id"]) != int(user["id"]):
        request.app.state.audit.log(
            "unauthorized_comparison_access",
            username=user["username"],
            user_id=user["id"],
            resource_type="comparison",
            resource_id=comparison_id,
            detail="Denied IDOR comparison access.",
            ip_addr=_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Access denied.")
    return rec


@router.get("/comparisons/{comparison_id}", response_class=HTMLResponse)
def view_comparison(request: Request, comparison_id: str):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    rec = _get_comparison_if_allowed(request, comparison_id, user)
    report = json.loads(rec["report_json"])
    return _render(request, "compare_result.html", active_nav="compare", rec=rec, report=report)


@router.get("/api/comparisons/{comparison_id}")
def api_comparison(request: Request, comparison_id: str):
    user = require_user(request)
    rec = _get_comparison_if_allowed(request, comparison_id, user)
    return JSONResponse({
        "comparison_id": rec["comparison_id"],
        "doc_a_id": rec["doc_a_id"],
        "doc_b_id": rec["doc_b_id"],
        "doc_a_sha256": rec["doc_a_sha256"],
        "doc_b_sha256": rec["doc_b_sha256"],
        "created_at": rec["created_at"],
        "report": json.loads(rec["report_json"]),
    })
