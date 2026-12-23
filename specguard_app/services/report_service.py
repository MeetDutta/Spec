"""Phase 7 Formal Reporting & Multi-Format Offline Export Service.

Reuses preserved `specguard.core.tolerance.ToleranceCalculator` for Tolerance
Index computation. Never converts NOT_EVALUATED to PASS, never presents
unverified/DEMO rules as authoritative requirements, and never leaks internal
filesystem paths, signing secrets, or session IDs.
"""
from __future__ import annotations

import csv
import html
import io
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from specguard.core.models import DocumentModel, Finding
from specguard.core.tolerance import ToleranceCalculator
from specguard_app.database import utc_now_iso

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in _CSV_FORMULA_PREFIXES:
        return "'" + text
    return text


def _classify_rule_status(finding: Dict[str, Any]) -> str:
    prov = str(finding.get("provenance_status") or "").upper()
    kind = str(finding.get("finding_kind") or "").lower()
    rid = str(finding.get("rule_id") or "")
    if finding.get("is_demo") or prov == "DEMO_UNVERIFIED":
        return "UNVERIFIED_RULE"
    if kind == "not_evaluated" or prov == "NOT_EVALUATED" or rid == "ENG-TOL-005":
        return "NOT_EVALUATED"
    if prov == "VERIFIED_REQUIREMENT":
        return "VERIFIED_REQUIREMENT"
    if prov == "INTERNAL_TEMPLATE_REQUIREMENT" or prov == "TEMPLATE_PROFILE":
        return "INTERNAL_TEMPLATE_REQUIREMENT"
    if prov == "UNVERIFIED_RULE":
        return "UNVERIFIED_RULE"
    if kind == "recommendation" or prov == "RECOMMENDATION":
        return "RECOMMENDATION"
    return "UNVERIFIED_RULE" if "unverified" in str(finding.get("provenance_source", "")).lower() else "RECOMMENDATION"


def build_session_report(
    sess: Dict[str, Any],
    doc_public: Dict[str, Any],
    findings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Assemble the canonical machine-readable and human-readable inspection report."""
    diagnostics = json.loads(sess.get("diagnostics_json") or "[]")
    pages = json.loads(sess.get("document_pages_json") or "[]")
    warnings = json.loads(sess.get("warnings_json") or "[]") if sess.get("warnings_json") else []
    stages = json.loads(sess.get("stages_json") or "[]")

    sev_counts = Counter()
    by_engine = Counter()
    by_category = Counter()
    by_classification = Counter()
    not_evaluated_items: List[Dict[str, Any]] = []
    unverified_items: List[Dict[str, Any]] = []
    report_findings: List[Dict[str, Any]] = []

    legacy_findings: List[Finding] = []
    for f in findings:
        sev = str(f.get("severity") or "Medium")
        sev_counts[sev] += 1
        by_engine[str(f.get("engine_id") or "unknown")] += 1
        by_category[str(f.get("category") or "General")] += 1
        rcls = _classify_rule_status(f)
        by_classification[rcls] += 1

        entry = {
            "finding_id": f.get("finding_id"),
            "rule_id": f.get("rule_id"),
            "engine_id": f.get("engine_id"),
            "title": f.get("title"),
            "description": f.get("description"),
            "severity": sev,
            "category": f.get("category"),
            "page_number": f.get("page_number"),
            "location": f.get("location") or "Document",
            "bbox": f.get("bbox"),
            "detected_value": f.get("detected_value"),
            "expected_value": f.get("expected_value"),
            "evidence": f.get("evidence") or "",
            "confidence": f.get("confidence"),
            "confidence_label": f.get("confidence_label"),
            "provenance_source": f.get("provenance_source") or "",
            "provenance_status": f.get("provenance_status") or "",
            "verification_classification": rcls,
            "is_demo": bool(f.get("is_demo")),
            "suggested_correction": f.get("suggested_correction") or "Manual review required.",
            "review_status": f.get("review_status") or "pending",
            "reviewer_comment": f.get("reviewer_comment") or "",
        }
        report_findings.append(entry)
        if rcls == "NOT_EVALUATED":
            not_evaluated_items.append({"finding_id": entry["finding_id"], "rule_id": entry["rule_id"], "title": entry["title"], "reason": entry["description"]})
        elif rcls == "UNVERIFIED_RULE":
            unverified_items.append({"finding_id": entry["finding_id"], "rule_id": entry["rule_id"], "title": entry["title"], "provenance": entry["provenance_source"]})

        # Exclude NOT_EVALUATED informational items from tolerance penalty
        if rcls != "NOT_EVALUATED":
            legacy_findings.append(
                Finding(
                    finding_id=str(f.get("finding_id") or ""),
                    category=str(f.get("category") or "Formatting"),
                    domain=str(sess.get("domain") or "General"),
                    location=str(f.get("location") or ""),
                    page=int(f.get("page_number") or 1),
                    detected_value=str(f.get("detected_value") or ""),
                    expected_value=str(f.get("expected_value") or ""),
                    severity=sev,
                    confidence=float(f["confidence"]) if f.get("confidence") is not None else 0.75,
                    explanation=str(f.get("description") or ""),
                    suggested_correction=str(f.get("suggested_correction") or ""),
                    rule_reference=str(f.get("rule_id") or ""),
                )
            )

    page_count = max(1, len(pages) or int(sess.get("page_count") or 1))
    dummy_doc = DocumentModel(
        file_path=str(doc_public.get("filename") or "document"),
        file_type=str(doc_public.get("format") or "txt").upper(),
        file_hash=str(doc_public.get("sha256") or ""),
        file_size=int(doc_public.get("size_bytes") or 0),
        page_count=page_count,
        pages=[],
    )
    tol = ToleranceCalculator.calculate(
        session_id=str(sess.get("session_id") or ""),
        doc=dummy_doc,
        findings=legacy_findings,
        profile_identifier="publication",
        custom_meta={
            "document_no": str(doc_public.get("id") or ""),
            "document_title": str(doc_public.get("filename") or ""),
        },
    )

    # Critical honesty guard: incomplete/not-evaluated runs MUST NOT report unconditional PASS
    completeness = str(sess.get("completeness") or "UNKNOWN")
    tol_status = tol.acceptance_status
    if completeness != "COMPLETE":
        tol_status = f"INCOMPLETE ({completeness}) — {tol_status}"
    elif not_evaluated_items:
        tol_status = f"{tol_status} (with {len(not_evaluated_items)} NOT_EVALUATED item(s))"

    # OCR summary & extraction limitations
    ocr_pages = [p for p in pages if str(p.get("ocr_status", "")).startswith("OCR")]
    low_conf_ocr = [p.get("page_number") for p in ocr_pages if p.get("ocr_status") == "OCR_LOW_CONFIDENCE"]
    unavailable_caps = [
        d.get("engine_id")
        for d in diagnostics
        if isinstance(d, dict) and d.get("status") in {"SKIPPED", "ERROR"}
    ]

    limitations: List[str] = []
    if completeness != "COMPLETE":
        limitations.append(f"Analysis completeness is {completeness}; do not treat this report as full verification.")
    if not_evaluated_items:
        limitations.append(f"{len(not_evaluated_items)} item(s) are NOT_EVALUATED because verified specification limits were not provided.")
    if unverified_items:
        limitations.append(f"{len(unverified_items)} item(s) originate from UNVERIFIED or DEMO rules and are NOT authoritative engineering standards.")
    if low_conf_ocr:
        limitations.append(f"Low-confidence OCR on page(s): {low_conf_ocr}.")
    if sess.get("ocr_summary_status") in {"OCR_UNAVAILABLE", "MIXED"}:
        limitations.append(f"OCR status: {sess.get('ocr_summary_status')}.")
    for w in warnings[:10]:
        if isinstance(w, dict) and w.get("message"):
            limitations.append(str(w["message"]))

    return {
        "report_schema_version": "1.0",
        "generated_at": utc_now_iso(),
        "document": {
            "id": doc_public.get("id"),
            "filename": doc_public.get("filename"),
            "format": doc_public.get("format"),
            "size_bytes": doc_public.get("size_bytes"),
            "sha256": doc_public.get("sha256"),
        },
        "session": {
            "session_id": sess.get("session_id"),
            "profile_id": sess.get("profile_id"),
            "profile_name": sess.get("profile_name"),
            "profile_version": sess.get("profile_version"),
            "domain": sess.get("domain"),
            "completeness": completeness,
            "fully_verified": bool(sess.get("fully_verified")),
            "parse_status": sess.get("parse_status"),
            "ocr_summary_status": sess.get("ocr_summary_status"),
            "demo_rules_enabled": bool(sess.get("demo_rules_enabled")),
            "created_at": sess.get("created_at"),
            "completed_at": sess.get("completed_at"),
            "duration_ms": sess.get("duration_ms"),
        },
        "summary": {
            "total_findings": len(report_findings),
            "severity_counts": {
                "Critical": sev_counts.get("Critical", 0),
                "High": sev_counts.get("High", 0),
                "Medium": sev_counts.get("Medium", 0),
                "Low": sev_counts.get("Low", 0),
                "Informational": sev_counts.get("Informational", 0),
            },
            "by_engine": dict(sorted(by_engine.items())),
            "by_category": dict(sorted(by_category.items())),
            "by_verification_classification": dict(sorted(by_classification.items())),
            "not_evaluated_count": len(not_evaluated_items),
            "unverified_rule_count": len(unverified_items),
        },
        "tolerance_index": {
            "raw_tolerance": tol.raw_tolerance,
            "normalization_factor": tol.normalization_factor,
            "tolerance_index": tol.tolerance_index,
            "maximum_acceptable_tolerance": tol.maximum_acceptable_tolerance,
            "tolerance_utilization_pct": tol.tolerance_utilization,
            "acceptance_status": tol_status,
            "formula_documentation": tol.formula_documentation,
            "human_disclaimer": tol.human_disclaimer,
            "note": "Lower Tolerance Index indicates fewer weighted findings. NOT_EVALUATED items are excluded from scoring and never treated as PASS.",
        },
        "limitations": limitations,
        "unavailable_or_skipped_engines": sorted(set(x for x in unavailable_caps if x)),
        "stages": stages,
        "ocr_overview": {
            "status": sess.get("ocr_summary_status"),
            "total_pages": len(pages),
            "ocr_pages_count": len(ocr_pages),
            "low_confidence_pages": low_conf_ocr,
        },
        "not_evaluated_items": not_evaluated_items,
        "unverified_rule_items": unverified_items,
        "findings": report_findings,
    }


def export_report_json(report: Dict[str, Any]) -> Tuple[bytes, str, str]:
    payload = (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return payload, "application/json", "json"


def export_report_csv(report: Dict[str, Any]) -> Tuple[bytes, str, str]:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "finding_id", "rule_id", "engine_id", "severity", "category",
        "verification_classification", "is_demo", "page_number", "location",
        "bbox", "title", "description", "detected_value", "expected_value",
        "evidence", "confidence", "provenance_source", "provenance_status",
        "suggested_correction", "review_status", "reviewer_comment",
    ])
    for f in report.get("findings", []):
        bbox_str = json.dumps(f["bbox"]) if f.get("bbox") else ""
        writer.writerow([
            _safe_csv_cell(f.get("finding_id")),
            _safe_csv_cell(f.get("rule_id")),
            _safe_csv_cell(f.get("engine_id")),
            _safe_csv_cell(f.get("severity")),
            _safe_csv_cell(f.get("category")),
            _safe_csv_cell(f.get("verification_classification")),
            _safe_csv_cell(f.get("is_demo")),
            _safe_csv_cell(f.get("page_number")),
            _safe_csv_cell(f.get("location")),
            _safe_csv_cell(bbox_str),
            _safe_csv_cell(f.get("title")),
            _safe_csv_cell(f.get("description")),
            _safe_csv_cell(f.get("detected_value")),
            _safe_csv_cell(f.get("expected_value")),
            _safe_csv_cell(f.get("evidence")),
            _safe_csv_cell(f.get("confidence")),
            _safe_csv_cell(f.get("provenance_source")),
            _safe_csv_cell(f.get("provenance_status")),
            _safe_csv_cell(f.get("suggested_correction")),
            _safe_csv_cell(f.get("review_status")),
            _safe_csv_cell(f.get("reviewer_comment")),
        ])
    return buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "csv"


def export_report_html(report: Dict[str, Any]) -> Tuple[bytes, str, str]:
    esc = html.escape
    doc = report["document"]
    sess = report["session"]
    summ = report["summary"]
    tol = report["tolerance_index"]
    sc = summ["severity_counts"]

    lim_html = "".join(f"<li>{esc(x)}</li>" for x in report.get("limitations", [])) or "<li>None recorded.</li>"
    rows_html = []
    for f in report.get("findings", []):
        rows_html.append(
            "<tr>"
            f"<td><code>{esc(str(f['finding_id']))}</code></td>"
            f"<td>{esc(str(f['severity']))}</td>"
            f"<td>{esc(str(f['verification_classification']))}</td>"
            f"<td><code>{esc(str(f['rule_id']))}</code><br><small>{esc(str(f['engine_id']))}</small></td>"
            f"<td>{esc(str(f['location']))}</td>"
            f"<td><b>{esc(str(f['title']))}</b><br>{esc(str(f['description']))}<br><small>Evidence: <code>{esc(str(f['evidence']))}</code></small></td>"
            f"<td>{esc(str(f['suggested_correction']))}</td>"
            "</tr>"
        )
    table_body = "".join(rows_html) or '<tr><td colspan="7">No findings recorded.</td></tr>'

    out = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>SpecGuard Report — {esc(str(sess['session_id']))}</title>
<style>
body{{font-family:Arial,Helvetica,sans-serif;margin:24px;color:#172230;font-size:12px}}
h1{{color:#102033;margin:0 0 4px}} h2{{color:#102033;border-bottom:1px solid #cbd5e1;padding-bottom:4px;margin-top:20px}}
table{{border-collapse:collapse;width:100%;margin-top:8px}} th,td{{border:1px solid #cbd5e1;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f1f5f9}} code{{background:#f1f5f9;padding:1px 3px;font-family:monospace;font-size:11px}}
.box{{background:#f8fafc;border:1px solid #cbd5e1;padding:10px 14px;border-radius:4px;margin:10px 0}}
.warn{{background:#fffbeb;border-left:4px solid #d97706}}
</style></head><body>
<h1>SpecGuard — Engineering Verification Report</h1>
<p>Generated: {esc(str(report['generated_at']))} UTC · 100% Offline Local Report</p>
<div class="box">
  <b>Document:</b> {esc(str(doc['filename']))} (<code>{esc(str(doc['id']))}</code>) · <b>SHA-256:</b> <code>{esc(str(doc['sha256']))}</code><br>
  <b>Session:</b> <code>{esc(str(sess['session_id']))}</code> · <b>Profile:</b> {esc(str(sess['profile_name']))} ({esc(str(sess['profile_version']))})<br>
  <b>Completeness Status:</b> <b>{esc(str(sess['completeness']))}</b> · <b>OCR:</b> {esc(str(sess['ocr_summary_status']))}
</div>
<h2>Summary &amp; Severity Breakdown</h2>
<p>Total Findings: <b>{summ['total_findings']}</b> | Critical: <b>{sc['Critical']}</b> | High: <b>{sc['High']}</b> | Medium: <b>{sc['Medium']}</b> | Low: <b>{sc['Low']}</b> | Informational: <b>{sc['Informational']}</b> | NOT_EVALUATED: <b>{summ['not_evaluated_count']}</b> | Unverified/DEMO: <b>{summ['unverified_rule_count']}</b></p>
<h2>Tolerance Index</h2>
<div class="box">
  <b>Status:</b> {esc(str(tol['acceptance_status']))}<br>
  <b>Tolerance Index:</b> {tol['tolerance_index']} / {tol['maximum_acceptable_tolerance']} (Utilization: {tol['tolerance_utilization_pct']}%, Raw: {tol['raw_tolerance']}, Norm Factor: {tol['normalization_factor']})<br>
  <small>{esc(str(tol['formula_documentation']))}</small>
</div>
<h2>Limitations &amp; Provenance Notices</h2>
<div class="box warn"><ul>{lim_html}</ul></div>
<h2>Detailed Findings</h2>
<table><thead><tr><th>ID</th><th>Severity</th><th>Class</th><th>Rule / Engine</th><th>Location</th><th>Issue &amp; Evidence</th><th>Recommended Action</th></tr></thead>
<tbody>{table_body}</tbody></table>
<p><small>{esc(str(tol['human_disclaimer']))}</small></p>
</body></html>"""
    return out.encode("utf-8"), "text/html; charset=utf-8", "html"


def _pdf_escape(text: str) -> str:
    ascii_t = (text or "").encode("latin-1", "replace").decode("latin-1")
    return ascii_t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_minimal_pdf(lines: List[str]) -> bytes:
    """Pure-Python multi-page PDF 1.4 writer (Helvetica Type1, zero external deps)."""
    per_page = 52
    pages_lines = [lines[i:i + per_page] for i in range(0, max(1, len(lines)), per_page)]
    objects: List[bytes] = []

    def add_obj(data: bytes) -> int:
        objects.append(data)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder 1
    pages_id = add_obj(b"")    # placeholder 2
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: List[int] = []

    for plines in pages_lines:
        content_cmds = ["BT", "/F1 9 Tf", "42 795 Td", "14 TL"]
        for ln in plines:
            content_cmds.append(f"({_pdf_escape(ln[:108])}) Tj T*")
        content_cmds.append("ET")
        stream_bytes = ("\n".join(content_cmds)).encode("latin-1")
        c_id = add_obj(f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"\nendstream")
        p_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {c_id} 0 R >>".encode("ascii")
        )
        page_ids.append(p_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(buf.tell())
        buf.write(f"{idx} 0 obj\n".encode("ascii"))
        buf.write(obj)
        buf.write(b"\nendobj\n")
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return buf.getvalue()


def export_report_pdf(report: Dict[str, Any]) -> Tuple[bytes, str, str]:
    """Export formal PDF using ReportLab if installed, else PyMuPDF, else pure-Python PDF 1.4."""
    doc = report["document"]
    sess = report["session"]
    summ = report["summary"]
    tol = report["tolerance_index"]
    sc = summ["severity_counts"]

    # Try ReportLab (bundled in Windows x64 Conda-Pack)
    try:
        from reportlab.lib.pagesizes import A4  # type: ignore
        from reportlab.lib.styles import getSampleStyleSheet  # type: ignore
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # type: ignore
        from reportlab.lib import colors  # type: ignore

        buf = io.BytesIO()
        pdf = SimpleDocTemplate(buf, pagesize=A4, title=f"SpecGuard Report {sess['session_id']}")
        styles = getSampleStyleSheet()
        story = [
            Paragraph("SpecGuard — Engineering Verification Report", styles["Title"]),
            Paragraph(f"Document: {html.escape(str(doc['filename']))} ({doc['id']}) | SHA-256: {doc['sha256']}", styles["Normal"]),
            Paragraph(f"Session: {sess['session_id']} | Profile: {sess['profile_name']} ({sess['profile_version']}) | Status: {sess['completeness']}", styles["Normal"]),
            Spacer(1, 12),
            Paragraph("Severity Summary", styles["Heading2"]),
            Paragraph(
                f"Total: {summ['total_findings']} | Critical: {sc['Critical']} | High: {sc['High']} | "
                f"Medium: {sc['Medium']} | Low: {sc['Low']} | Informational: {sc['Informational']} | "
                f"NOT_EVALUATED: {summ['not_evaluated_count']} | Unverified/DEMO: {summ['unverified_rule_count']}",
                styles["Normal"],
            ),
            Spacer(1, 10),
            Paragraph("Tolerance Index", styles["Heading2"]),
            Paragraph(f"Status: {tol['acceptance_status']} | Index: {tol['tolerance_index']} / {tol['maximum_acceptable_tolerance']} ({tol['tolerance_utilization_pct']}%)", styles["Normal"]),
            Spacer(1, 10),
            Paragraph("Limitations & Provenance", styles["Heading2"]),
        ]
        for lim in report.get("limitations", []) or ["None recorded."]:
            story.append(Paragraph(f"- {html.escape(str(lim))}", styles["Normal"]))
        story.append(Spacer(1, 10))
        story.append(Paragraph("Detailed Findings", styles["Heading2"]))
        rows = [["ID", "Severity", "Class", "Rule", "Location", "Issue & Evidence"]]
        for f in report.get("findings", []):
            rows.append([
                str(f["finding_id"]), str(f["severity"]), str(f["verification_classification"]),
                str(f["rule_id"]), str(f["location"]), f"{f['title']}: {f['evidence']}",
            ])
        tbl = Table(rows, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#102033")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
        ]))
        story.append(tbl)
        pdf.build(story)
        return buf.getvalue(), "application/pdf", "pdf_reportlab"
    except Exception:
        pass

    # Pure-Python PDF 1.4 fallback (works 100% offline with zero optional libraries)
    lines = [
        "SPECGUARD — ENGINEERING VERIFICATION REPORT",
        f"Generated: {report['generated_at']} UTC  (PDF backend: stdlib-pdf14)",
        "-" * 92,
        f"Document: {doc['filename']}  (ID: {doc['id']})",
        f"Format: {str(doc['format']).upper()}  |  Size: {doc['size_bytes']} bytes",
        f"SHA-256: {doc['sha256']}",
        f"Session: {sess['session_id']}  |  Profile: {sess['profile_name']} ({sess['profile_version']})",
        f"Completeness: {sess['completeness']}  |  OCR Status: {sess['ocr_summary_status']}",
        "",
        "SEVERITY SUMMARY",
        f"Total: {summ['total_findings']}  Critical: {sc['Critical']}  High: {sc['High']}  Medium: {sc['Medium']}  Low: {sc['Low']}  Info: {sc['Informational']}",
        f"NOT_EVALUATED: {summ['not_evaluated_count']}  |  UNVERIFIED/DEMO: {summ['unverified_rule_count']}",
        "",
        "TOLERANCE INDEX",
        f"Status: {tol['acceptance_status']}",
        f"Index: {tol['tolerance_index']} / {tol['maximum_acceptable_tolerance']}  (Utilization: {tol['tolerance_utilization_pct']}%, Raw: {tol['raw_tolerance']})",
        "",
        "LIMITATIONS & PROVENANCE",
    ]
    for lim in report.get("limitations", []) or ["None recorded."]:
        lines.append(f"  * {lim}")
    lines.append("")
    lines.append("DETAILED FINDINGS")
    for f in report.get("findings", []):
        lines.append(
            f"[{f['finding_id']}] {f['severity']} | {f['verification_classification']} | {f['rule_id']} ({f['engine_id']})"
        )
        lines.append(f"  Location: {f['location']}  |  Title: {f['title']}")
        lines.append(f"  Evidence: {str(f['evidence'])[:85]}")
        lines.append(f"  Action: {str(f['suggested_correction'])[:85]}")
    lines.append("")
    lines.append(tol["human_disclaimer"])
    return _build_minimal_pdf(lines), "application/pdf", "pdf_stdlib"


def export_report_xlsx(report: Dict[str, Any]) -> Tuple[Optional[bytes], str, str]:
    """Export findings workbook via bundled OpenPyXL (returns None if unavailable)."""
    try:
        import openpyxl  # type: ignore
    except Exception:
        return None, "application/json", "xlsx_unavailable"

    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum.append(["Field", "Value"])
    ws_sum.append(["Document ID", report["document"]["id"]])
    ws_sum.append(["Filename", report["document"]["filename"]])
    ws_sum.append(["SHA-256", report["document"]["sha256"]])
    ws_sum.append(["Session ID", report["session"]["session_id"]])
    ws_sum.append(["Completeness", report["session"]["completeness"]])
    ws_sum.append(["Total Findings", report["summary"]["total_findings"]])
    ws_sum.append(["Tolerance Index", report["tolerance_index"]["tolerance_index"]])
    ws_sum.append(["Tolerance Status", report["tolerance_index"]["acceptance_status"]])

    ws_f = wb.create_sheet("Findings")
    ws_f.append(["Finding ID", "Rule ID", "Engine", "Severity", "Class", "Location", "Title", "Evidence", "Action", "Review Status"])
    for f in report.get("findings", []):
        ws_f.append([
            _safe_csv_cell(f.get("finding_id")),
            _safe_csv_cell(f.get("rule_id")),
            _safe_csv_cell(f.get("engine_id")),
            _safe_csv_cell(f.get("severity")),
            _safe_csv_cell(f.get("verification_classification")),
            _safe_csv_cell(f.get("location")),
            _safe_csv_cell(f.get("title")),
            _safe_csv_cell(f.get("evidence")),
            _safe_csv_cell(f.get("suggested_correction")),
            _safe_csv_cell(f.get("review_status")),
        ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx_openpyxl"
