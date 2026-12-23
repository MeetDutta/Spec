"""Phase 5 web workspace routes: Dashboard, Upload, Analysis, Results, Paper Inspector, History.

Reuses Phase 2 security controls (auth, RBAC, CSRF, IDOR isolation, audit trail),
Phase 3 verification orchestrator, and Phase 4 document/template intelligence.
Zero analysis logic duplicated here; zero internal filesystem paths exposed.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from specguard_app.security.auth import get_current_user, has_any_users, require_user
from specguard_app.security.csrf import get_csrf_token, validate_csrf
from specguard_app.services.document_service import to_public_document

router = APIRouter()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _render(request: Request, template_name: str, status_code: int = 200, **ctx):
    templates = request.app.state.templates
    settings = request.app.state.settings
    user = get_current_user(request)
    html = templates.get_template(template_name).render(
        request=request,
        app_name=settings.app_name,
        app_version=settings.version,
        user=user,
        csrf_token=get_csrf_token(request),
        active_nav=ctx.pop("active_nav", ""),
        **ctx,
    )
    return HTMLResponse(html, status_code=status_code)


def _require_html_or_redirect(request: Request):
    db = request.app.state.db
    if not has_any_users(db):
        return None, RedirectResponse("/setup", status_code=303)
    user = get_current_user(request)
    if not user:
        return None, RedirectResponse("/login", status_code=303)
    return user, None


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    stats = request.app.state.analysis_service.get_dashboard_stats(user)
    return _render(request, "dashboard.html", active_nav="dashboard", stats=stats)


@router.get("/api/dashboard")
def api_dashboard(request: Request):
    user = require_user(request)
    return request.app.state.analysis_service.get_dashboard_stats(user)


@router.get("/upload", response_class=HTMLResponse)
def upload_page(request: Request):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    profiles = request.app.state.analysis_service.list_available_profiles()
    return _render(
        request,
        "upload.html",
        active_nav="upload",
        profiles=profiles,
        error=None,
    )


@router.get("/api/profiles")
def api_list_profiles(request: Request):
    require_user(request)
    return request.app.state.analysis_service.list_available_profiles()


@router.post("/documents/upload")
async def upload_and_optionally_analyze(
    request: Request,
    file: UploadFile = File(...),
    visibility: str = Form("private"),
    profile_selection: str = Form("builtin:mechanical"),
    include_demo_rules: str = Form("0"),
    run_analysis_now: str = Form("0"),
    background_mode: str = Form("1"),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    user = require_user(request)
    settings = request.app.state.settings
    doc_service = request.app.state.doc_service
    analysis_service = request.app.state.analysis_service
    audit = request.app.state.audit

    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="File exceeds 50 MB upload limit.")

    try:
        doc = doc_service.store_bytes(
            owner_user_id=user["id"],
            filename=file.filename or "upload.txt",
            content=content,
            mime_type=file.content_type or "application/octet-stream",
            visibility=visibility,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    audit.log(
        "document_uploaded",
        username=user["username"],
        user_id=user["id"],
        resource_type="document",
        resource_id=doc["id"],
        detail=f"{doc['filename']} ({doc['size_bytes']} bytes, visibility={doc['visibility']})",
        ip_addr=_client_ip(request),
    )

    accept = (request.headers.get("accept") or "").lower()
    if run_analysis_now == "1":
        try:
            session_id = analysis_service.create_session(
                doc=doc,
                user=user,
                profile_selection=profile_selection,
                include_demo_rules=(include_demo_rules == "1"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        audit.log(
            "analysis_started",
            username=user["username"],
            user_id=user["id"],
            resource_type="session",
            resource_id=session_id,
            detail=f"doc={doc['id']}, profile={profile_selection}",
            ip_addr=_client_ip(request),
        )
        if background_mode == "1":
            analysis_service.start_session_background(
                session_id=session_id,
                doc=doc,
                profile_selection=profile_selection,
                include_demo_rules=(include_demo_rules == "1"),
            )
            if "application/json" in accept:
                return JSONResponse({"document": to_public_document(doc), "session_id": session_id, "redirect": f"/sessions/{session_id}/progress"}, status_code=202)
            return RedirectResponse(f"/sessions/{session_id}/progress", status_code=303)
        analysis_service.run_session_sync(
            session_id=session_id,
            doc=doc,
            profile_selection=profile_selection,
            include_demo_rules=(include_demo_rules == "1"),
        )
        if "application/json" in accept:
            return JSONResponse({"document": to_public_document(doc), "session_id": session_id, "redirect": f"/sessions/{session_id}"}, status_code=201)
        return RedirectResponse(f"/sessions/{session_id}", status_code=303)

    if "application/json" in accept:
        return JSONResponse({"document": to_public_document(doc)}, status_code=201)
    return RedirectResponse(f"/documents/{doc['id']}", status_code=303)


@router.post("/documents/{doc_id}/analyze")
async def analyze_existing_document(
    request: Request,
    doc_id: str,
    profile_selection: str = Form("builtin:mechanical"),
    include_demo_rules: str = Form("0"),
    background_mode: str = Form("1"),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    user = require_user(request)
    doc, allowed = request.app.state.doc_service.get_if_allowed(user, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not allowed:
        request.app.state.audit.log(
            "unauthorized_document_analyze",
            username=user["username"],
            user_id=user["id"],
            resource_type="document",
            resource_id=doc_id,
            detail="Denied unauthorized analyze attempt.",
            ip_addr=_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Access denied.")

    analysis_service = request.app.state.analysis_service
    try:
        session_id = analysis_service.create_session(
            doc=doc,
            user=user,
            profile_selection=profile_selection,
            include_demo_rules=(include_demo_rules == "1"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    request.app.state.audit.log(
        "analysis_started",
        username=user["username"],
        user_id=user["id"],
        resource_type="session",
        resource_id=session_id,
        detail=f"doc={doc_id}, profile={profile_selection}",
        ip_addr=_client_ip(request),
    )

    if background_mode == "1":
        analysis_service.start_session_background(
            session_id=session_id,
            doc=doc,
            profile_selection=profile_selection,
            include_demo_rules=(include_demo_rules == "1"),
        )
        return RedirectResponse(f"/sessions/{session_id}/progress", status_code=303)

    analysis_service.run_session_sync(
        session_id=session_id,
        doc=doc,
        profile_selection=profile_selection,
        include_demo_rules=(include_demo_rules == "1"),
    )
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


@router.get("/documents", response_class=HTMLResponse)
def documents_history(request: Request, q: str = ""):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    docs_raw = request.app.state.doc_service.list_accessible(user, search=q)
    docs = [to_public_document(d) for d in docs_raw]
    # Attach latest session status per document without exposing internal paths
    sessions = request.app.state.analysis_service.list_sessions_for_user(user, limit=300)
    latest_by_doc: Dict[str, Dict[str, Any]] = {}
    for s in sessions:
        latest_by_doc.setdefault(s["document_id"], s)
    for d in docs:
        d["latest_session"] = latest_by_doc.get(d["id"])
    return _render(request, "documents.html", active_nav="documents", docs=docs, query=q)


@router.get("/api/documents")
def api_list_documents(request: Request, q: str = ""):
    user = require_user(request)
    docs = [to_public_document(d) for d in request.app.state.doc_service.list_accessible(user, search=q)]
    return {"documents": docs, "count": len(docs)}


@router.get("/documents/{doc_id}", response_class=HTMLResponse)
def document_detail(request: Request, doc_id: str):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    doc, allowed = request.app.state.doc_service.get_if_allowed(user, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not allowed:
        request.app.state.audit.log(
            "unauthorized_document_access",
            username=user["username"],
            user_id=user["id"],
            resource_type="document",
            resource_id=doc_id,
            detail="Denied IDOR access attempt.",
            ip_addr=_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Access denied.")
    all_sessions = request.app.state.analysis_service.list_sessions_for_user(user, limit=200)
    doc_sessions = [s for s in all_sessions if s["document_id"] == doc_id]
    profiles = request.app.state.analysis_service.list_available_profiles()
    return _render(
        request,
        "document_detail.html",
        active_nav="documents",
        doc=to_public_document(doc),
        sessions=doc_sessions,
        profiles=profiles,
    )


@router.get("/api/documents/{doc_id}")
def api_document_detail(request: Request, doc_id: str):
    user = require_user(request)
    doc, allowed = request.app.state.doc_service.get_if_allowed(user, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied.")
    return {"document": to_public_document(doc)}


@router.get("/documents/{doc_id}/source")
def download_source_document(request: Request, doc_id: str):
    user = require_user(request)
    doc, allowed = request.app.state.doc_service.get_if_allowed(user, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not allowed:
        request.app.state.audit.log(
            "unauthorized_document_download",
            username=user["username"],
            user_id=user["id"],
            resource_type="document",
            resource_id=doc_id,
            detail="Denied unauthorized source download.",
            ip_addr=_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Access denied.")
    stored = Path(doc["stored_path"]).resolve()
    if stored.parent != request.app.state.doc_service.uploads_dir or not stored.is_file():
        raise HTTPException(status_code=404, detail="Stored file not available.")
    request.app.state.audit.log(
        "document_downloaded",
        username=user["username"],
        user_id=user["id"],
        resource_type="document",
        resource_id=doc_id,
        detail=f"Downloaded original {doc['filename']}.",
        ip_addr=_client_ip(request),
    )
    return FileResponse(path=str(stored), filename=doc["filename"], media_type="application/octet-stream")


@router.post("/documents/{doc_id}/delete")
async def delete_document(request: Request, doc_id: str, csrf_token: str = Form("")):
    await validate_csrf(request, form_token=csrf_token)
    user = require_user(request)
    result = request.app.state.doc_service.delete_if_allowed(user, doc_id)
    if result == "not_found":
        raise HTTPException(status_code=404, detail="Document not found.")
    if result == "forbidden":
        raise HTTPException(status_code=403, detail="Only owner or administrator may delete this document.")
    request.app.state.audit.log(
        "document_deleted",
        username=user["username"],
        user_id=user["id"],
        resource_type="document",
        resource_id=doc_id,
        detail="Document deleted.",
        ip_addr=_client_ip(request),
    )
    return RedirectResponse("/documents", status_code=303)


@router.get("/history", response_class=HTMLResponse)
def session_history(request: Request):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    sessions = request.app.state.analysis_service.list_sessions_for_user(user, limit=200)
    return _render(request, "history.html", active_nav="history", sessions=sessions)


@router.get("/sessions/{session_id}/progress", response_class=HTMLResponse)
def session_progress_page(request: Request, session_id: str):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    sess, allowed = request.app.state.analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied.")
    if sess["completeness"] in {"COMPLETE", "PARTIAL", "FAILED", "NOT_APPLICABLE"}:
        return RedirectResponse(f"/sessions/{session_id}", status_code=303)
    stages = json.loads(sess.get("stages_json") or "[]")
    return _render(request, "session_progress.html", active_nav="history", sess=sess, stages=stages)


@router.get("/api/sessions/{session_id}/status")
def api_session_status(request: Request, session_id: str):
    user = require_user(request)
    sess, allowed = request.app.state.analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied.")
    return {
        "session_id": sess["session_id"],
        "document_id": sess["document_id"],
        "completeness": sess["completeness"],
        "fully_verified": bool(sess["fully_verified"]),
        "current_stage": sess.get("current_stage", ""),
        "progress_pct": int(sess.get("progress_pct", 0)),
        "total_findings": int(sess.get("total_findings", 0)),
        "stages": json.loads(sess.get("stages_json") or "[]"),
        "warnings": json.loads(sess.get("warnings_json") or "[]"),
        "error_message": sess.get("error_message", ""),
        "done": sess["completeness"] in {"COMPLETE", "PARTIAL", "FAILED", "NOT_APPLICABLE"},
    }


@router.get("/sessions/{session_id}", response_class=HTMLResponse)
def session_results_page(
    request: Request,
    session_id: str,
    severity: str = "",
    engine: str = "",
    category: str = "",
    page: str = "",
    review_status: str = "",
    q: str = "",
    sort: str = "priority",
):
    user, redir = _require_html_or_redirect(request)
    if redir:
        return redir
    analysis_service = request.app.state.analysis_service
    sess, allowed = analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        request.app.state.audit.log(
            "unauthorized_session_access",
            username=user["username"],
            user_id=user["id"],
            resource_type="session",
            resource_id=session_id,
            detail="Denied cross-user session access.",
            ip_addr=_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Access denied.")

    all_findings = analysis_service.get_session_findings(session_id)
    filtered = analysis_service.get_session_findings(
        session_id=session_id,
        severity=severity,
        engine=engine,
        category=category,
        page=page,
        review_status=review_status,
        search=q,
        sort_by=sort,
    )

    blocks = json.loads(sess.get("document_blocks_json") or "[]")
    pages = json.loads(sess.get("document_pages_json") or "[]")
    sheets = json.loads(sess.get("document_sheets_json") or "[]")
    stages = json.loads(sess.get("stages_json") or "[]")
    diagnostics = json.loads(sess.get("diagnostics_json") or "[]")
    warnings = json.loads(sess.get("warnings_json") or "[]")
    doc_stats = json.loads(sess.get("document_stats_json") or "{}")
    compliance = json.loads(sess["compliance_json"]) if sess.get("compliance_json") else None

    # Build precise block / page-overlay / cell lookups (never highlights whole page or whole sheet!)
    findings_by_block: Dict[str, List[Dict[str, Any]]] = {}
    findings_by_page: Dict[int, List[Dict[str, Any]]] = {}
    findings_by_cell: Dict[str, List[Dict[str, Any]]] = {}
    for f in all_findings:
        span = f.get("source_span") or {}
        if span.get("block_id"):
            findings_by_block.setdefault(str(span["block_id"]), []).append(f)
        if f.get("page_number") is not None:
            findings_by_page.setdefault(int(f["page_number"]), []).append(f)
        loc_str = str(f.get("location") or "")
        if "!" in loc_str:
            findings_by_cell.setdefault(loc_str, []).append(f)
        if span.get("coordinate") and span.get("sheet"):
            findings_by_cell.setdefault(f"{span['sheet']}!{span['coordinate']}", []).append(f)

    # Pre-build exact SVG overlay coordinates for PDF pages (ONLY for findings with real bboxes!)
    pdf_overlays_by_page: Dict[int, Dict[str, Any]] = {}
    for pg in pages:
        pno = int(pg.get("page_number", 0))
        w_pt = float(pg.get("width_pt") or 0.0)
        h_pt = float(pg.get("height_pt") or 0.0)
        rects: List[Dict[str, Any]] = []
        unlocalized: List[str] = []
        for f in findings_by_page.get(pno, []):
            bb = f.get("bbox")
            if bb and w_pt > 0 and h_pt > 0 and {"x0", "y0", "x1", "y1"}.issubset(bb.keys()):
                x0 = max(0.0, min(w_pt, float(bb["x0"])))
                y0 = max(0.0, min(h_pt, float(bb["y0"])))
                x1 = max(x0, min(w_pt, float(bb["x1"])))
                y1 = max(y0, min(h_pt, float(bb["y1"])))
                rects.append({
                    "finding_id": f["finding_id"],
                    "severity": str(f["severity"]).lower(),
                    "title": f["title"],
                    "x": round(x0, 2),
                    "y": round(y0, 2),
                    "width": round(max(1.0, x1 - x0), 2),
                    "height": round(max(1.0, y1 - y0), 2),
                    "x_pct": round(100.0 * x0 / w_pt, 3),
                    "y_pct": round(100.0 * y0 / h_pt, 3),
                    "w_pct": round(100.0 * max(1.0, x1 - x0) / w_pt, 3),
                    "h_pct": round(100.0 * max(1.0, y1 - y0) / h_pt, 3),
                })
            else:
                unlocalized.append(f["finding_id"])
        pdf_overlays_by_page[pno] = {
            "page_number": pno,
            "width_pt": w_pt,
            "height_pt": h_pt,
            "rects": rects,
            "unlocalized": unlocalized,
        }

    # Pre-build exact XLSX coordinate grid per sheet for clean cell-level highlighting
    xlsx_sheet_grids: List[Dict[str, Any]] = []
    for sh in sheets:
        cell_map: Dict[tuple, Dict[str, Any]] = {}
        max_r = 0
        max_c = 0
        for c in sh.get("cells", []):
            r_i, c_i = int(c.get("row", 0)), int(c.get("col", 0))
            if r_i > 0 and c_i > 0:
                cell_map[(r_i, c_i)] = c
                max_r = max(max_r, r_i)
                max_c = max(max_c, c_i)
        col_letters = []
        for ci in range(1, max_c + 1):
            label = ""
            n = ci
            while n > 0:
                n, rem = divmod(n - 1, 26)
                label = chr(65 + rem) + label
            col_letters.append((ci, label))
        grid_rows = []
        for ri in range(1, max_r + 1):
            row_key = f"{sh['name']}!R{ri}"
            row_hits = findings_by_cell.get(row_key, [])
            row_cells = []
            for ci, col_lbl in col_letters:
                coord = f"{col_lbl}{ri}"
                cobj = cell_map.get((ri, ci))
                exact_hits = findings_by_cell.get(f"{sh['name']}!{coord}", [])
                # Only mark exact cell hit when finding explicitly targets coordinate;
                # otherwise match row-level evidence ONLY when cell value contains detected text.
                matched_hits = list(exact_hits)
                if not matched_hits and cobj and row_hits:
                    cval = str(cobj.get("value") or "")
                    cform = str(cobj.get("formula") or "")
                    for rh in row_hits:
                        needle = str(rh.get("detected_value") or rh.get("evidence") or "").strip()
                        if needle and (needle.casefold() in cval.casefold() or needle.casefold() in cform.casefold()):
                            matched_hits.append(rh)
                row_cells.append({
                    "coordinate": coord,
                    "cell": cobj,
                    "hits": matched_hits,
                    "hit_precision": "cell" if exact_hits else ("value_match" if matched_hits else None),
                })
            grid_rows.append({"row": ri, "cells": row_cells, "row_has_unmatched": bool(row_hits and not any(rc["hits"] for rc in row_cells))})
        xlsx_sheet_grids.append({
            "name": sh["name"],
            "max_row": sh.get("max_row", max_r),
            "max_col": sh.get("max_col", max_c),
            "formula_count": sh.get("formula_count", 0),
            "merged_ranges": sh.get("merged_ranges", []),
            "columns": [lbl for _, lbl in col_letters],
            "rows": grid_rows,
        })

    engines_available = sorted({f["engine_id"] for f in all_findings})
    categories_available = sorted({f["category"] for f in all_findings})
    pages_available = sorted({f["page_number"] for f in all_findings if f["page_number"] is not None})

    return _render(
        request,
        "results.html",
        active_nav="history",
        sess=sess,
        stages=stages,
        diagnostics=diagnostics,
        warnings=warnings,
        doc_stats=doc_stats,
        compliance=compliance,
        blocks=blocks,
        pages=pages,
        sheets=sheets,
        xlsx_sheet_grids=xlsx_sheet_grids,
        pdf_overlays_by_page=pdf_overlays_by_page,
        findings=filtered,
        all_findings_count=len(all_findings),
        findings_by_block=findings_by_block,
        findings_by_page=findings_by_page,
        findings_by_cell=findings_by_cell,
        engines_available=engines_available,
        categories_available=categories_available,
        pages_available=pages_available,
        filters={
            "severity": severity,
            "engine": engine,
            "category": category,
            "page": page,
            "review_status": review_status,
            "q": q,
            "sort": sort,
        },
        doc_format=Path(str(sess.get("filename", ""))).suffix.lower().lstrip("."),
    )


@router.get("/api/sessions/{session_id}/pages/{page_num}/overlays")
def api_pdf_page_overlays(request: Request, session_id: str, page_num: int):
    """Return exact scaled SVG overlay boxes for one PDF page (never invents coordinates)."""
    user = require_user(request)
    sess, allowed = request.app.state.analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied.")
    if page_num < 1:
        raise HTTPException(status_code=400, detail="Page number must be >= 1.")

    pages = json.loads(sess.get("document_pages_json") or "[]")
    page_meta = next((p for p in pages if int(p.get("page_number", 0)) == int(page_num)), None)
    if page_meta is None:
        raise HTTPException(status_code=404, detail=f"Page {page_num} metadata not found in session.")

    w_pt = float(page_meta.get("width_pt") or 0.0)
    h_pt = float(page_meta.get("height_pt") or 0.0)
    findings = request.app.state.analysis_service.get_session_findings(session_id, page=str(page_num))
    overlays = []
    unlocalized = []
    for f in findings:
        bb = f.get("bbox")
        if bb and w_pt > 0 and h_pt > 0 and {"x0", "y0", "x1", "y1"}.issubset(bb.keys()):
            x0 = max(0.0, min(w_pt, float(bb["x0"])))
            y0 = max(0.0, min(h_pt, float(bb["y0"])))
            x1 = max(x0, min(w_pt, float(bb["x1"])))
            y1 = max(y0, min(h_pt, float(bb["y1"])))
            overlays.append({
                "finding_id": f["finding_id"],
                "severity": f["severity"],
                "bbox_pt": {"x0": x0, "y0": y0, "x1": x1, "y1": y1},
                "svg_rect": {"x": round(x0, 2), "y": round(y0, 2), "width": round(max(1.0, x1 - x0), 2), "height": round(max(1.0, y1 - y0), 2)},
                "pct": {
                    "left": round(100.0 * x0 / w_pt, 3),
                    "top": round(100.0 * y0 / h_pt, 3),
                    "width": round(100.0 * max(1.0, x1 - x0) / w_pt, 3),
                    "height": round(100.0 * max(1.0, y1 - y0) / h_pt, 3),
                },
            })
        else:
            unlocalized.append(f["finding_id"])

    return {
        "session_id": session_id,
        "page_number": page_num,
        "width_pt": w_pt,
        "height_pt": h_pt,
        "overlays": overlays,
        "unlocalized_findings": unlocalized,
    }


@router.get("/api/sessions/{session_id}/pages/{page_num}/image")
def api_pdf_page_image(request: Request, session_id: str, page_num: int, dpi: int = 130):
    """Render an actual PDF page PNG using existing PyMuPDF (zero external services)."""
    user = require_user(request)
    sess, allowed = request.app.state.analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied.")
    if page_num < 1:
        raise HTTPException(status_code=400, detail="Page number must be >= 1.")

    doc = request.app.state.doc_service.get_raw(sess["document_id"])
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    if Path(doc["filename"]).suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Page image rendering is only supported for PDF documents.")
    stored = Path(doc["stored_path"]).resolve()
    if stored.parent != request.app.state.doc_service.uploads_dir or not stored.is_file():
        raise HTTPException(status_code=404, detail="Stored PDF not available.")

    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:
        return JSONResponse(
            {"status": "renderer_unavailable", "detail": "PyMuPDF is not installed on this host. Available in Windows x64 Conda-Pack."},
            status_code=503,
        )

    safe_dpi = max(72, min(200, int(dpi)))
    try:
        with fitz.open(str(stored)) as pdf:
            if page_num > len(pdf):
                raise HTTPException(status_code=404, detail=f"Page {page_num} out of range (1..{len(pdf)}).")
            page = pdf[page_num - 1]
            pix = page.get_pixmap(dpi=safe_dpi)
            png_bytes = pix.tobytes("png")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF page render failed: {type(exc).__name__}")

    return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@router.get("/api/sessions/{session_id}/findings")
def api_session_findings(
    request: Request,
    session_id: str,
    severity: str = "",
    engine: str = "",
    category: str = "",
    page: str = "",
    review_status: str = "",
    q: str = "",
    sort: str = "priority",
):
    user = require_user(request)
    sess, allowed = request.app.state.analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied.")
    items = request.app.state.analysis_service.get_session_findings(
        session_id=session_id,
        severity=severity,
        engine=engine,
        category=category,
        page=page,
        review_status=review_status,
        search=q,
        sort_by=sort,
    )
    return {"session_id": session_id, "completeness": sess["completeness"], "findings": items, "count": len(items)}


@router.post("/sessions/{session_id}/findings/{finding_id}/decide")
async def decide_finding(
    request: Request,
    session_id: str,
    finding_id: str,
    decision: str = Form(...),
    manual_text: str = Form(""),
    comment: str = Form(""),
    csrf_token: str = Form(""),
):
    await validate_csrf(request, form_token=csrf_token)
    user = require_user(request)
    analysis_service = request.app.state.analysis_service
    sess, allowed = analysis_service.get_session_if_allowed(user, session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Analysis session not found.")
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied.")
    try:
        updated = analysis_service.update_finding_decision(
            session_id=session_id,
            finding_id=finding_id,
            decision=decision,
            manual_text=manual_text,
            comment=comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if updated is None:
        raise HTTPException(status_code=404, detail="Finding not found.")

    request.app.state.audit.log(
        "finding_decision_updated",
        username=user["username"],
        user_id=user["id"],
        resource_type="finding",
        resource_id=f"{session_id}:{finding_id}",
        detail=f"decision={decision}",
        ip_addr=_client_ip(request),
    )
    accept = (request.headers.get("accept") or "").lower()
    if "application/json" in accept:
        return JSONResponse({"finding": updated})
    return RedirectResponse(f"/sessions/{session_id}#finding-{finding_id}", status_code=303)
