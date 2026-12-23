from __future__ import annotations
import json
import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple
from engines.reference_core.models import DocBlock, DetectedError
from engines.reference_core.intelligence import run_intelligence_checks

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
OFFLINE_RULES_PATH = RULES_DIR / "offline_rules.json"
TEMPLATE_RULES_PATH = RULES_DIR / "template_rules.json"

ENGINE_NAMES = {
    "formatting", "hierarchy", "toc_table", "grammar_vocab", "unit_param",
    "template", "ambiguity", "consistency", "standards", "duplicate_content",
}


def _load_json(path: Path, default: dict) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return default


def run_all_engines(
    blocks: List[DocBlock],
    enabled_engines: set[str] | None = None,
    template_profile: dict | None = None,
    include_intelligence: bool = True,
) -> List[DetectedError]:
    rules = _load_json(
        OFFLINE_RULES_PATH,
        {"tech_typos": {}, "ambiguous_terms": [], "unit_conversions": {}, "pid_tag_pattern": ""},
    )

    active = ENGINE_NAMES if enabled_engines is None else enabled_engines

    errors: List[DetectedError] = []
    seq = 1

    def add_err(
        block_idx: int,
        location: str,
        engine: str,
        original: str,
        probable: str | None,
        confidence: str,
        reason: str,
    ) -> None:
        nonlocal seq
        errors.append(
            DetectedError(
                error_id=f"E{seq:03d}",
                block_idx=block_idx,
                location=location,
                err_type=engine,
                original=original,
                probable=probable,
                confidence=confidence,
                reason=reason,
            )
        )
        seq += 1

    # --- 1. Formatting Analyzer (font sizes + leading/trailing whitespace) ---
    if "formatting" in active:
        sizes = [b.meta.get("font_size") for b in blocks if b.meta.get("font_size") is not None]
        common_sz = Counter(sizes).most_common(1)[0][0] if sizes else None
        for idx, b in enumerate(blocks):
            sz = b.meta.get("font_size")
            if common_sz is not None and sz is not None and abs(sz - common_sz) >= 3.0:
                add_err(
                    idx,
                    b.location,
                    "formatting",
                    f"{sz}pt",
                    f"{common_sz}pt",
                    "Medium",
                    f"Font size {sz}pt differs from dominant {common_sz}pt body size.",
                )
            if b.text != b.text.strip():
                add_err(
                    idx,
                    b.location,
                    "formatting",
                    b.text,
                    b.text.strip(),
                    "High",
                    "Leading or trailing whitespace detected.",
                )

    # --- 2. Structural Hierarchy Analyzer ---
    if "hierarchy" in active:
        last_sec_num: int | None = None
        for idx, b in enumerate(blocks):
            m = re.match(r"^\s*(\d+)\.0\b\s+(.+)", b.text)
            if m:
                sec_no = int(m.group(1))
                if last_sec_num is not None and sec_no != last_sec_num + 1:
                    expected_str = f"{last_sec_num + 1}.0"
                    add_err(
                        idx,
                        b.location,
                        "hierarchy",
                        f"{sec_no}.0",
                        expected_str,
                        "Medium",
                        f"Section numbering jump from {last_sec_num}.0 to {sec_no}.0; confirm {expected_str}.",
                    )
                last_sec_num = sec_no

    # --- 3. Table of Contents & Engineering Table Engine ---
    if "toc_table" in active:
        heading_pages: Dict[str, int] = {}
        for b in blocks:
            pg = b.meta.get("page")
            if pg is not None:
                m_sec = re.match(r"^\s*(?:[IVX]+\.|[0-9]+(?:\.[0-9]+)*)\s+(.+)$", b.text.strip())
                if m_sec:
                    key = m_sec.group(1).strip().lower()[:40]
                    heading_pages.setdefault(key, pg)

        for idx, b in enumerate(blocks):
            # TOC entry pattern: "Title ..... 12"
            m_toc = re.match(r"^\s*(.+?)\s*\.{3,}\s*(\d+)\s*$", b.text.strip())
            if m_toc:
                toc_title = m_toc.group(1).strip().lower()[:40]
                toc_pg = int(m_toc.group(2))
                for h_key, actual_pg in heading_pages.items():
                    if toc_title and (toc_title in h_key or h_key in toc_title) and toc_pg != actual_pg:
                        add_err(
                            idx,
                            b.location,
                            "toc_table",
                            f"p.{toc_pg}",
                            f"p.{actual_pg}",
                            "Medium",
                            f"TOC page reference p.{toc_pg} differs from detected section page p.{actual_pg}.",
                        )
                        break

            # Table column alignment check
            cols = b.meta.get("cols")
            exp_cols = b.meta.get("expected_cols")
            if cols is not None and exp_cols is not None and exp_cols > 1 and cols != exp_cols:
                add_err(
                    idx,
                    b.location,
                    "toc_table",
                    f"{cols} cols",
                    f"{exp_cols} cols",
                    "Medium",
                    f"Row has {cols} columns vs {exp_cols} expected columns in table.",
                )

    # --- 4. Technical Grammar & Vocabulary Engine ---
    if "grammar_vocab" in active:
        typos: Dict[str, str] = rules.get("tech_typos", {})
        for idx, b in enumerate(blocks):
            txt = b.text
            for m in re.finditer(r"\b([A-Za-z]+)\s+\1\b", txt, flags=re.IGNORECASE):
                add_err(idx, b.location, "grammar_vocab", m.group(0), m.group(1), "High", "Duplicate consecutive word.")

            for m in re.finditer(r"([.,!?;:])\1+", txt):
                add_err(idx, b.location, "grammar_vocab", m.group(0), m.group(1), "High", "Repeated punctuation mark.")

            for m in re.finditer(r"(?<!^)[ ]{2,}", txt):
                add_err(idx, b.location, "grammar_vocab", m.group(0), " ", "High", "Multiple consecutive spaces.")

            for m in re.finditer(r"\b([A-Za-z]+)\b", txt):
                w = m.group(1)
                low = w.lower()
                if low in typos:
                    fix = typos[low]
                    if w.istitle() and fix.islower():
                        fix = fix.capitalize()
                    add_err(idx, b.location, "grammar_vocab", w, fix, "High", f"Technical typo/spelling check -> '{fix}'.")

    # --- 5. Parameter Extraction & Unit Normalizer ---
    if "unit_param" in active:
        for idx, b in enumerate(blocks):
            txt = b.text
            for m in re.finditer(r"\b(\d+(?:\.\d+)?)(°C|°F|K|mm|cm|m|kg|g|bar|Pa|kPa|MPa|Hz|kHz|MHz|GHz)\b", txt):
                num, unit = m.group(1), m.group(2)
                add_err(
                    idx,
                    b.location,
                    "unit_param",
                    m.group(0),
                    f"{num} {unit}",
                    "High",
                    "Missing space between numeric value and SI/engineering unit.",
                )

            for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*°F\b", txt):
                f_val = float(m.group(1))
                c_val = round((f_val - 32.0) * 5.0 / 9.0, 2)
                add_err(
                    idx,
                    b.location,
                    "unit_param",
                    m.group(0),
                    f"{c_val} °C",
                    "Medium",
                    f"Imperial °F value ({f_val} °F) detected; probable SI equivalent is {c_val} °C.",
                )

    # --- 6. Fixed Template Analyzer ---
    if "template" in active and blocks and template_profile:
        # Template requirements are profile-specific. Never apply an IEEE-like
        # global section list to an arbitrary report, spreadsheet, or document.
        structure = template_profile.get("structure", {}) if isinstance(template_profile, dict) else {}
        req_sections = structure.get("required_headings", []) or template_profile.get("required_sections", [])
        full_text_low = "\n".join(b.text.lower() for b in blocks)
        for sec in req_sections:
            if sec.lower() not in full_text_low:
                add_err(
                    0,
                    "Document",
                    "template",
                    f"Missing '{sec}'",
                    None,
                    "High",
                    f"Required template section '{sec}' not found in document.",
                )

    # --- 7. Semantic Ambiguity Engine ---
    if "ambiguity" in active:
        amb_terms = [t.lower() for t in rules.get("ambiguous_terms", [])]
        for idx, b in enumerate(blocks):
            low_txt = b.text.lower()
            for term in amb_terms:
                if term in low_txt:
                    m = re.search(re.escape(term), b.text, flags=re.IGNORECASE)
                    if m:
                        add_err(
                            idx,
                            b.location,
                            "ambiguity",
                            m.group(0),
                            None,
                            "Medium",
                            f"Ambiguous/unmeasurable term '{m.group(0)}'; replace with concrete value manually.",
                        )

    # --- 8. Logical Consistency Analyzer ---
    if "consistency" in active:
        seen_params: Dict[str, Tuple[str, int, str]] = {}
        for idx, b in enumerate(blocks):
            for m in re.finditer(r"\b([A-Za-z][A-Za-z0-9_ -]{1,25}?)\s*[:=]\s*(\d+(?:\.\d+)?)\b", b.text):
                key = m.group(1).strip().lower()
                val = m.group(2)
                if key in seen_params and seen_params[key][0] != val:
                    prev_val, _, prev_loc = seen_params[key]
                    add_err(
                        idx,
                        b.location,
                        "consistency",
                        val,
                        prev_val,
                        "Medium",
                        f"Conflicting value for '{m.group(1).strip()}': '{val}' here vs '{prev_val}' at {prev_loc}.",
                    )
                else:
                    seen_params[key] = (val, idx, b.location)

    # --- 9. Local Standards Compliance (IEEE & P&ID) ---
    if "standards" in active:
        for idx, b in enumerate(blocks):
            if re.match(r"^\s*Abstract\s*--\s*", b.text):
                add_err(
                    idx,
                    b.location,
                    "standards",
                    "Abstract--",
                    "Abstract—",
                    "High",
                    "IEEE style uses em-dash (Abstract—) rather than double hyphen (--).",
                )
            for m in re.finditer(r"\b(TI|PI|FI|LI|FIC|PIC|TIC|XV|HV|PV)(\d{2,4})\b", b.text):
                prefix, num = m.group(1), m.group(2)
                add_err(
                    idx,
                    b.location,
                    "standards",
                    m.group(0),
                    f"{prefix}-{num}",
                    "Medium",
                    f"P&ID instrument/valve tag missing hyphen; probable format '{prefix}-{num}'.",
                )


    # --- 10. Duplicate Content & Cross-Block Integrity Engine ---
    if "duplicate_content" in active:
        seen_blocks: dict[str, tuple[int, str]] = {}
        for idx, block in enumerate(blocks):
            normalized = re.sub(r"\s+", " ", block.text).strip().casefold()
            # Ignore very short/common fragments to reduce false positives.
            if len(normalized) < 45:
                continue
            if normalized in seen_blocks:
                prev_idx, prev_loc = seen_blocks[normalized]
                add_err(
                    idx,
                    block.location,
                    "duplicate_content",
                    block.text,
                    None,
                    "Medium",
                    f"Near-exact duplicate block also appears at {prev_loc} (block {prev_idx + 1}). Review whether repetition is intentional.",
                )
            else:
                seen_blocks[normalized] = (idx, block.location)

    # Context-aware document-wide checks shared by every supported file format.
    # These checks supplement the profile/rule-driven engines above; they do not
    # replace standards-specific validation or claim to understand hidden content.
    if active and include_intelligence:
        for finding in run_intelligence_checks(blocks, validation_profile=template_profile):
            category = finding["category"]
            # Map shared checks onto the existing engine toggles, then run them
            # only when that corresponding engine is active.
            mapped_engine = {
                "numeric_validation": "unit_param",
                "cross_reference": "toc_table",
            }.get(category, category)
            if mapped_engine not in active:
                continue
            add_err(
                finding["block_idx"],
                blocks[finding["block_idx"]].location if blocks and 0 <= finding["block_idx"] < len(blocks) else "Document",
                mapped_engine,
                finding["original"],
                finding["suggestion"],
                finding["severity"],
                finding["reason"],
            )

    return errors


def run_all_engines_with_report(
    blocks: List[DocBlock],
    enabled_engines: set[str] | None = None,
    template_profile: dict | None = None,
) -> dict:
    """Run engines independently and return per-engine execution diagnostics.

    This diagnostic path intentionally runs each enabled engine in isolation so
    one engine exception cannot hide the status of the others. Normal production
    callers should keep using run_all_engines() for a single-pass run.
    """
    import time
    started = time.perf_counter()
    active = set(ENGINE_NAMES if enabled_engines is None else enabled_engines)
    combined = []
    report = {}
    for name in sorted(ENGINE_NAMES):
        if name not in active:
            report[name] = {"status": "skipped", "blocks_scanned": 0, "findings": 0, "elapsed_ms": 0.0}
            continue
        engine_started = time.perf_counter()
        try:
            engine_findings = run_all_engines(blocks, {name}, template_profile=template_profile)
            # Each isolated pass starts its local ID sequence at E001; assign a
            # unique sequence to the combined diagnostic result.
            for finding in engine_findings:
                finding.error_id = f"E{len(combined) + 1:04d}"
                combined.append(finding)
            report[name] = {
                "status": "executed", "blocks_scanned": len(blocks),
                "findings": len(engine_findings),
                "elapsed_ms": round((time.perf_counter() - engine_started) * 1000, 2),
            }
        except Exception as exc:
            report[name] = {
                "status": "failed", "blocks_scanned": 0, "findings": 0,
                "elapsed_ms": round((time.perf_counter() - engine_started) * 1000, 2),
                "error": f"{type(exc).__name__}: {exc}",
            }
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    failed = [name for name, data in report.items() if data["status"] == "failed"]
    return {
        "status": "partial_failure" if failed else "completed",
        "blocks_received": len(blocks),
        "findings_total": len(combined),
        "elapsed_ms": elapsed_ms,
        "failed_engines": failed,
        "engines": report,
        "findings": combined,
    }
