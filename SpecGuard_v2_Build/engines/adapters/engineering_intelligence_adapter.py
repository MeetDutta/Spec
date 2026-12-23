"""Phase 6 Engineering Intelligence & Tolerance Verification Adapter.

Pure Python + preserved `specguard.analyzers.engineering.UnitNormalizer`.
Works across ALL 7 formats via `EngineInput.blocks` (never invents standard
clauses, editions, limits, or acceptable numerical ranges).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

from engines.adapters.base import EngineAdapter
from engines.schemas import (
    DocBlockView,
    EngineInput,
    NormalizedFinding,
    ProvenanceStatus,
)
from specguard.analyzers.engineering import UnitNormalizer

# Well-known universal abbreviations / SI tokens / common doc codes not flagged as undefined
_KNOWN_ACRONYMS = {
    "AC", "AI", "ANSI", "API", "ASME", "ASTM", "CAD", "CPU", "CSV", "DC", "DIN",
    "DOC", "DOCX", "EPA", "EU", "FAQ", "GB", "HTML", "HTTP", "HTTPS", "HVAC",
    "ID", "IEC", "IEEE", "ISO", "JSON", "KB", "LAN", "LCD", "LED", "MB", "MD",
    "ML", "NEMA", "NFPA", "NI", "NO", "NTP", "OCR", "OK", "OS", "OSHA", "PDF",
    "PID", "PLC", "PM", "QA", "QC", "RAM", "RPM", "SCADA", "SHA", "SI", "SQL",
    "SS", "TCP", "TOC", "TXT", "UI", "UK", "UPS", "URL", "US", "USA", "USB",
    "UTC", "VFD", "XLS", "XLSX", "XML",
}

_UNIT_CANON_RE = re.compile(
    r"([+-]?\d+(?:\.\d+)?)\s*(MPa|kPa|Pa|bar|psi|kV|mV|V|kA|mA|A|kW|MW|W|kHz|MHz|Hz|mm|cm|m|μm|um|in|°C|°F|K|deg\s*C|deg\s*F|RPM|Nm|kg|g|s|ms|%)",
    re.IGNORECASE,
)

# Parenthetical unit conversion: e.g. "10 bar (100 psi)" or "50 mm (2.0 in)"
_PAREN_CONV_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(MPa|kPa|bar|psi|kV|mV|V|kA|mA|A|kW|MW|W|kHz|Hz|mm|cm|m|μm|um|in|°C|°F)\s*"
    r"\(\s*(\d+(?:\.\d+)?)\s*(MPa|kPa|bar|psi|kV|mV|V|kA|mA|A|kW|MW|W|kHz|Hz|mm|cm|m|μm|um|in|°C|°F)\s*\)",
    re.IGNORECASE,
)

# Named specification assignment: "Design Pressure: 12 bar" or "Bolt Torque = 120.50 Nm"
_NAMED_SPEC_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9 _/-]{2,40}?)\s*(?::|=|\bis\b)\s*"
    r"([+-]?\d+(?:\.\d+)?)"
    r"(?:\s*(?:±|\+/-)\s*([+-]?\d+(?:\.\d+)?))?"
    r"(?:\s*(MPa|kPa|Pa|bar|psi|kV|mV|V|kA|mA|A|kW|MW|W|kHz|MHz|Hz|mm|cm|m|μm|um|in|°C|°F|K|Nm|kg|g|s|ms|%))?(?=$|[\s,.;)\]])",
    re.IGNORECASE,
)

# Parameters that logically require physical units when given a bare number
_UNIT_REQUIRED_PARAM_TOKENS = (
    "pressure", "temperature", "voltage", "current", "frequency", "power",
    "torque", "diameter", "length", "width", "height", "thickness", "clearance",
    "tolerance", "roughness", "velocity", "speed", "flow", "weight", "mass",
)

# Competing unit/term variants for deterministic terminology consistency
_VARIANT_GROUPS: List[Tuple[str, List[Tuple[str, str]]]] = [
    ("celsius_symbol", [(r"\bdeg(?:rees?)?\s*C\b", "deg C"), (r"°C", "°C")]),
    ("fahrenheit_symbol", [(r"\bdeg(?:rees?)?\s*F\b", "deg F"), (r"°F", "°F")]),
    ("volt_unit", [(r"\b\d+\s*volts?\b", "volts"), (r"\b\d+\s*V\b", "V")]),
    ("millimeter_unit", [(r"\b\d+\s*millimet(?:er|re)s?\b", "millimeters"), (r"\b\d+\s*mm\b", "mm")]),
    ("ampere_unit", [(r"\b\d+\s*amps?\b", "amps"), (r"\b\d+\s*amperes?\b", "amperes"), (r"\b\d+\s*A\b", "A")]),
]

# Cross-reference definition vs in-text citation patterns
_DEF_PATTERNS = {
    "Figure": re.compile(r"^\s*(?:Figure|Fig\.?)\s+(\d+(?:\.\d+)?)\s*(?:[:.\-—]|$)", re.IGNORECASE),
    "Table": re.compile(r"^\s*Table\s+(\d+(?:\.\d+)?|[IVX]+)\s*(?:[:.\-—]|$)", re.IGNORECASE),
    "Equation": re.compile(r"(?:^\s*Equation\s+(\d+(?:\.\d+)?)\s*(?:[:.\-—]|$)|\(\s*Eq\.?\s*(\d+(?:\.\d+)?)\s*\)\s*$)", re.IGNORECASE),
    "Section": re.compile(r"^\s*(?:Section\s+)?(\d+(?:\.\d+)*)\s+[A-Z][A-Za-z0-9 ,\-()/:]{2,}$"),
    "Appendix": re.compile(r"^\s*Appendix\s+([A-Z])\s*(?:[:.\-—]|\s+[A-Z]|$)", re.IGNORECASE),
}

_REF_PATTERNS = {
    "Figure": re.compile(r"\b(?:see|refer\s+to|in|per|as\s+shown\s+in)\s+(?:Figure|Fig\.?)\s+(\d+(?:\.\d+)?)\b", re.IGNORECASE),
    "Table": re.compile(r"\b(?:see|refer\s+to|in|per|from|as\s+listed\s+in)\s+Table\s+(\d+(?:\.\d+)?|[IVX]+)\b", re.IGNORECASE),
    "Equation": re.compile(r"\b(?:see|from|using|per|in|by)\s+(?:Equation|Eq\.?)\s*\(?(\d+(?:\.\d+)?)\)?", re.IGNORECASE),
    "Section": re.compile(r"\b(?:see|refer\s+to|in|per)\s+Section\s+(\d+(?:\.\d+)*)\b", re.IGNORECASE),
    "Appendix": re.compile(r"\b(?:see|refer\s+to|in|per)\s+Appendix\s+([A-Z])\b", re.IGNORECASE),
}

_INVALID_TOL_PATTERNS = [
    (re.compile(r"±\s*-\s*\d"), "Negative sign directly after '±' is invalid tolerance notation."),
    (re.compile(r"±\s*0+(?:\.0+)?(?=\s|[a-zA-Z,.;)]|$)"), "Zero bilateral tolerance '±0' is invalid or degenerate."),
    (re.compile(r"\+\s*(\d+(?:\.\d+)?)\s*/\s*\+\s*(\d+(?:\.\d+)?)"), "Check asymmetric upper/lower tolerance ordering."),
]


def _normalize_value_with_temp(val: float, unit: str) -> Tuple[float, str, bool]:
    """Normalize physical value using preserved UnitNormalizer (+ °C/°F conversion)."""
    u_raw = unit.strip()
    u_low = u_raw.lower().replace(" ", "")
    if u_low in {"°c", "degc"}:
        return val, "°C", True
    if u_low in {"°f", "degf"}:
        return (val - 32.0) * 5.0 / 9.0, "°C", True
    if u_low == "k":
        return val - 273.15, "°C", True
    norm_val, norm_unit = UnitNormalizer.normalize(val, u_raw)
    known = norm_unit != u_raw or u_low in {
        "v", "kv", "mv", "a", "ka", "ma", "hz", "khz", "w", "kw", "mw",
        "bar", "mpa", "kpa", "psi", "mm", "m", "cm", "um", "μm", "in",
    }
    return norm_val, norm_unit, known


def _decimal_places(num_str: str) -> int:
    if "." not in num_str:
        return 0
    return len(num_str.split(".", 1)[1])


def _extract_location_fields(block: DocBlockView, idx: int) -> Tuple[Optional[int], Optional[Dict[str, float]], Dict[str, Any]]:
    meta = block.meta or {}
    page = meta.get("page_number")
    page_num = int(page) if isinstance(page, int) and page >= 1 else None
    bbox = meta.get("bbox") if isinstance(meta.get("bbox"), dict) else None
    span: Dict[str, Any] = {"block_idx": idx, "block_id": block.block_id}
    if meta.get("sheet_name"):
        span["sheet"] = meta["sheet_name"]
    if meta.get("coordinate"):
        span["coordinate"] = meta["coordinate"]
    return page_num, bbox, span


def _make_finding(
    fid: str,
    rule_id: str,
    document_id: str,
    title: str,
    description: str,
    severity: str,
    category: str,
    block: DocBlockView,
    idx: int,
    detected_value: Optional[str] = None,
    expected_value: Optional[str] = None,
    evidence: Optional[str] = None,
    suggested_correction: Optional[str] = None,
    verification_method: str = "deterministic_check",
    required_evidence: str = "document text span",
    requirement_class: str = "RECOMMENDATION",
    provenance_status: str = ProvenanceStatus.DETERMINISTIC_RULE.value,
    is_contextual: bool = False,
    confidence: Optional[float] = 0.9,
) -> NormalizedFinding:
    page_num, bbox, span = _extract_location_fields(block, idx)
    return NormalizedFinding(
        finding_id=fid,
        rule_id=rule_id,
        engine_id="sg.engineering_intelligence",
        document_id=document_id,
        title=title,
        description=description,
        severity=severity,
        category=category,
        page_number=page_num,
        location=block.location or block.block_id,
        bbox=bbox,
        source_span=span,
        detected_value=detected_value,
        expected_value=expected_value,
        evidence=evidence or detected_value or block.text[:140],
        source_excerpt=block.text[:240],
        confidence=confidence,
        suggested_correction=suggested_correction,
        standard_reference=None,  # Never invent standard references
        standard_edition=None,
        standard_clause=None,
        verification_method=verification_method,
        required_evidence=required_evidence,
        requirement_class=requirement_class,
        provenance_source="SpecGuard Phase 6 Engineering Intelligence (reusing UnitNormalizer)",
        provenance_status=provenance_status,
        is_demo=False,
        is_contextual=is_contextual,
        engine_version="1.0.0",
    )


class EngineeringIntelligenceAdapter(EngineAdapter):
    """Unified Phase 6 Engineering Intelligence & Tolerance Verification Engine."""

    engine_id = "sg.engineering_intelligence"
    engine_name = "SpecGuard Engineering Intelligence & Tolerance Engine"
    engine_version = "1.0.0"
    source_suite = "engineering_p6"
    supported_doc_types = ("docx", "pdf", "xlsx", "csv", "txt", "md", "json")
    required_capabilities = ("blocks",)
    required = True

    def _execute(self, engine_input: EngineInput) -> Tuple[List[NormalizedFinding], int]:
        blocks = engine_input.blocks
        doc_id = engine_input.document_id
        findings: List[NormalizedFinding] = []
        seq = 1

        def next_id() -> str:
            nonlocal seq
            out = f"ENG-{seq:04d}"
            seq += 1
            return out

        full_text = "\n".join(b.text for b in blocks)

        # --- A. TECHNICAL TERMINOLOGY ---
        self._check_terminology(blocks, full_text, doc_id, findings, next_id)

        # --- B. NUMERICAL, UNIT & CONVERSION CONSISTENCY ---
        self._check_numerical_and_tolerance(blocks, doc_id, findings, next_id, engine_input.template_profile)

        # --- C. CROSS-REFERENCE INTELLIGENCE (Figure, Table, Equation, Section, Appendix) ---
        self._check_cross_references(blocks, doc_id, findings, next_id)

        # --- D. STRUCTURAL CONSISTENCY (Heading Depth, Sequence Gaps, Caption Prefix) ---
        self._check_structure(blocks, doc_id, findings, next_id)

        return findings, len(blocks)

    def _check_terminology(self, blocks: List[DocBlockView], full_text: str, doc_id: str, findings: List[NormalizedFinding], next_id) -> None:
        # A1. Undefined repeated acronyms (conservative: >= 2 uses, len 2..6, not in known list)
        acronym_counts: Counter = Counter()
        first_seen: Dict[str, Tuple[int, DocBlockView]] = {}
        for idx, b in enumerate(blocks):
            for m in re.finditer(r"\b([A-Z]{2,6})\b", b.text):
                acr = m.group(1)
                if acr in _KNOWN_ACRONYMS:
                    continue
                acronym_counts[acr] += 1
                first_seen.setdefault(acr, (idx, b))

        for acr, cnt in acronym_counts.items():
            if cnt < 2:
                continue
            # Check if expanded inline anywhere: "Full Words (ACR)" or "ACR (Full Words)" or "ACR -"
            defined = bool(
                re.search(rf"[A-Za-z][A-Za-z0-9\s\-]{{3,60}}\(\s*{re.escape(acr)}\s*\)", full_text)
                or re.search(rf"\b{re.escape(acr)}\s*\(\s*[A-Za-z][A-Za-z0-9\s\-]{{3,60}}\)", full_text)
            )
            if not defined:
                idx, b = first_seen[acr]
                findings.append(_make_finding(
                    next_id(), "ENG-TERM-001", doc_id,
                    f"Undefined engineering acronym '{acr}'",
                    f"Acronym '{acr}' appears {cnt} times without an inline definition (e.g., 'Full Term ({acr})').",
                    "Low", "Consistency", b, idx,
                    detected_value=acr,
                    expected_value=f"First use: '<Full Term> ({acr})'",
                    suggested_correction=f"Define '{acr}' on first occurrence.",
                    verification_method="deterministic_regex",
                    required_evidence="acronym count >= 2 with no inline expansion",
                    requirement_class="RECOMMENDATION",
                    confidence=0.82,
                ))

        # A2. Competing unit/term variants
        for group_name, variants in _VARIANT_GROUPS:
            matched: List[Tuple[str, int, DocBlockView]] = []
            for pat_str, label in variants:
                pat = re.compile(pat_str)
                for idx, b in enumerate(blocks):
                    if pat.search(b.text):
                        matched.append((label, idx, b))
                        break
            if len(matched) >= 2:
                labels = [m[0] for m in matched]
                _, idx, b = matched[1]
                findings.append(_make_finding(
                    next_id(), "ENG-TERM-002", doc_id,
                    f"Inconsistent term/unit representation ({' vs '.join(labels)})",
                    f"Document mixes competing representations for '{group_name}': {', '.join(labels)}.",
                    "Low", "Engineering Terminology", b, idx,
                    detected_value=labels[1],
                    expected_value=labels[0],
                    evidence=f"Found both '{labels[0]}' and '{labels[1]}'",
                    suggested_correction=f"Standardize on one representation (e.g., '{labels[0]}').",
                    verification_method="deterministic_dictionary",
                    required_evidence="competing representation tokens in same document",
                    requirement_class="RECOMMENDATION",
                    confidence=0.92,
                ))

        # A3. Inconsistent hyphenation (e.g., "non-return" vs "nonreturn")
        hyphen_forms: Dict[str, Dict[str, Tuple[int, DocBlockView]]] = defaultdict(dict)
        for idx, b in enumerate(blocks):
            for m in re.finditer(r"\b([a-z]{3,14})-([a-z]{3,14})\b", b.text, re.IGNORECASE):
                closed = (m.group(1) + m.group(2)).lower()
                hyphen_forms[closed][m.group(0).lower()] = (idx, b)
        for closed, forms in hyphen_forms.items():
            if re.search(rf"\b{re.escape(closed)}\b", full_text, re.IGNORECASE):
                h_form, (idx, b) = next(iter(forms.items()))
                findings.append(_make_finding(
                    next_id(), "ENG-TERM-003", doc_id,
                    f"Inconsistent hyphenation ('{h_form}' vs '{closed}')",
                    f"Document uses both hyphenated '{h_form}' and closed '{closed}'.",
                    "Low", "Engineering Terminology", b, idx,
                    detected_value=closed,
                    expected_value=h_form,
                    suggested_correction=f"Choose one consistent spelling ('{h_form}' or '{closed}').",
                    verification_method="deterministic_token_pair",
                    required_evidence="both hyphenated and closed forms present",
                    requirement_class="RECOMMENDATION",
                    confidence=0.80,
                ))

    def _check_numerical_and_tolerance(
        self,
        blocks: List[DocBlockView],
        doc_id: str,
        findings: List[NormalizedFinding],
        next_id,
        template_profile: Optional[Dict[str, Any]],
    ) -> None:
        # Track named specs across document
        specs_by_key: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

        for idx, b in enumerate(blocks):
            text = b.text

            # E1. Invalid tolerance notation
            for pat, msg in _INVALID_TOL_PATTERNS:
                m = pat.search(text)
                if m:
                    if "+" in m.group(0) and "/" in m.group(0):
                        u1, u2 = float(m.group(1)), float(m.group(2))
                        if u1 >= u2:
                            continue  # +0.5/+0.2 is normal descending order
                    findings.append(_make_finding(
                        next_id(), "ENG-TOL-001", doc_id,
                        "Invalid or malformed tolerance notation",
                        f"{msg} Detected: '{m.group(0)}'.",
                        "High", "Tolerance Verification", b, idx,
                        detected_value=m.group(0),
                        suggested_correction="Verify and correct the tolerance sign/bounds notation.",
                        verification_method="deterministic_syntax_check",
                        required_evidence="tolerance expression span",
                        requirement_class="INTERNAL_TEMPLATE_REQUIREMENT",
                        confidence=0.95,
                    ))

            # B3. Suspicious parenthetical conversions
            for m in _PAREN_CONV_RE.finditer(text):
                v1, u1, v2, u2 = float(m.group(1)), m.group(2), float(m.group(3)), m.group(4)
                n1, nu1, k1 = _normalize_value_with_temp(v1, u1)
                n2, nu2, k2 = _normalize_value_with_temp(v2, u2)
                if k1 and k2 and nu1 == nu2 and nu1 != "" and abs(n1) > 1e-9:
                    rel_err = abs(n1 - n2) / max(abs(n1), abs(n2))
                    if rel_err > 0.05:
                        findings.append(_make_finding(
                            next_id(), "ENG-NUM-003", doc_id,
                            f"Suspicious unit conversion: {m.group(0)}",
                            f"Parenthetical conversion '{v1} {u1} ({v2} {u2})' differs by {rel_err * 100:.1f}% after SI normalization ({n1:.3g} {nu1} vs {n2:.3g} {nu2}).",
                            "High", "Engineering Parameter", b, idx,
                            detected_value=m.group(0),
                            expected_value=f"Normalized values should agree within 5% ({nu1})",
                            suggested_correction="Recalculate the parenthetical unit conversion.",
                            verification_method="unit_conversion_math",
                            required_evidence="explicit parenthetical numeric conversion pair",
                            requirement_class="INTERNAL_TEMPLATE_REQUIREMENT",
                            confidence=0.97,
                        ))

            # Named specifications extraction
            for m in _NAMED_SPEC_RE.finditer(text):
                raw_name = re.sub(r"\s+", " ", m.group(1).strip())
                # Skip section numbering / dates / pure labels
                if len(raw_name) < 3 or re.fullmatch(r"[\d.\s-]+", raw_name):
                    continue
                if raw_name.lower() in {"figure", "fig", "table", "section", "page", "rev", "version", "item", "appendix", "equation", "eq", "step"}:
                    continue
                val_str = m.group(2)
                tol_str = m.group(3)
                unit_str = (m.group(4) or "").strip()
                norm_key = re.sub(r"\s+", " ", raw_name.lower())

                # E4. Missing unit on obviously physical parameter
                if not unit_str and any(tok in norm_key for tok in _UNIT_REQUIRED_PARAM_TOKENS):
                    # Skip counts or percentage-less generic headings
                    findings.append(_make_finding(
                        next_id(), "ENG-TOL-004", doc_id,
                        f"Missing unit for '{raw_name}'",
                        f"Specification '{m.group(0).strip()}' assigns a numeric value without an explicit engineering unit.",
                        "Medium", "Tolerance Verification", b, idx,
                        detected_value=m.group(0).strip(),
                        expected_value="Numeric value accompanied by explicit unit",
                        suggested_correction="Append the explicit physical unit (e.g., mm, bar, °C, V).",
                        verification_method="parameter_unit_check",
                        required_evidence="named physical parameter assignment with no unit",
                        requirement_class="RECOMMENDATION",
                        confidence=0.82,
                    ))
                    continue

                if unit_str:
                    n_val, n_unit, known = _normalize_value_with_temp(float(val_str), unit_str)
                    specs_by_key[norm_key].append({
                        "raw_name": raw_name,
                        "val_str": val_str,
                        "val": float(val_str),
                        "tol_str": tol_str,
                        "tol": float(tol_str) if tol_str is not None else None,
                        "unit": unit_str,
                        "norm_val": n_val,
                        "norm_unit": n_unit,
                        "known": known,
                        "precision": _decimal_places(val_str),
                        "block": b,
                        "idx": idx,
                        "match": m.group(0).strip(),
                    })

        # Cross-document consistency on repeated named specs
        for norm_key, entries in specs_by_key.items():
            if len(entries) < 2:
                continue
            first = entries[0]
            # B2. Unit mismatch (different unit tokens)
            units = {e["unit"] for e in entries}
            norm_units = {e["norm_unit"] for e in entries if e["known"]}
            if len(norm_units) > 1:
                other = next(e for e in entries[1:] if e["norm_unit"] != first["norm_unit"])
                findings.append(_make_finding(
                    next_id(), "ENG-NUM-002", doc_id,
                    f"Incompatible units for '{first['raw_name']}'",
                    f"'{first['raw_name']}' uses incompatible unit dimensions: '{first['unit']}' ({first['location'] if 'location' in first else first['block'].location}) vs '{other['unit']}' ({other['block'].location}).",
                    "High", "Engineering Parameter", other["block"], other["idx"],
                    detected_value=other["match"],
                    expected_value=f"Compatible with {first['unit']}",
                    suggested_correction="Verify parameter naming and unit dimensions.",
                    verification_method="unit_dimension_check",
                    required_evidence="same parameter with differing unit dimensions",
                    requirement_class="INTERNAL_TEMPLATE_REQUIREMENT",
                    confidence=0.93,
                ))
            else:
                if len(units) > 1:
                    other = next(e for e in entries[1:] if e["unit"] != first["unit"])
                    findings.append(_make_finding(
                        next_id(), "ENG-NUM-002", doc_id,
                        f"Mixed units for '{first['raw_name']}' ({', '.join(sorted(units))})",
                        f"'{first['raw_name']}' is specified in mixed units: '{first['match']}' vs '{other['match']}'.",
                        "Medium", "Engineering Parameter", other["block"], other["idx"],
                        detected_value=other["match"],
                        expected_value=f"Consistent unit ({first['unit']})",
                        suggested_correction=f"Standardize '{first['raw_name']}' units to '{first['unit']}'.",
                        verification_method="unit_dimension_check",
                        required_evidence="same parameter with multiple unit spellings",
                        requirement_class="RECOMMENDATION",
                        confidence=0.88,
                    ))

                # B1. Conflicting SI-normalized numeric values
                for e in entries[1:]:
                    if first["known"] and e["known"] and first["norm_unit"] == e["norm_unit"]:
                        denom = max(1.0, abs(first["norm_val"]), abs(e["norm_val"]))
                        if abs(first["norm_val"] - e["norm_val"]) / denom > 0.01:
                            findings.append(_make_finding(
                                next_id(), "ENG-NUM-001", doc_id,
                                f"Conflicting value for '{first['raw_name']}'",
                                f"'{first['raw_name']}' is '{first['match']}' ({first['norm_val']:.4g} {first['norm_unit']}) at {first['block'].location}, but '{e['match']}' ({e['norm_val']:.4g} {e['norm_unit']}) at {e['block'].location}.",
                                "High", "Engineering Parameter", e["block"], e["idx"],
                                detected_value=e["match"],
                                expected_value=first["match"],
                                suggested_correction="Reconcile conflicting repeated specification values.",
                                verification_method="unit_normalized_comparison",
                                required_evidence="same parameter with differing SI-normalized values",
                                requirement_class="INTERNAL_TEMPLATE_REQUIREMENT",
                                confidence=0.95,
                            ))
                            break

                # E2. Conflicting tolerances
                tol_entries = [e for e in entries if e["tol"] is not None]
                if len(tol_entries) >= 2:
                    t0 = tol_entries[0]
                    for te in tol_entries[1:]:
                        if abs(te["tol"] - t0["tol"]) > 1e-9:
                            findings.append(_make_finding(
                                next_id(), "ENG-TOL-002", doc_id,
                                f"Conflicting tolerance for '{first['raw_name']}'",
                                f"'{first['raw_name']}' specifies tolerance ±{t0['tol_str']} {t0['unit']} at {t0['block'].location}, vs ±{te['tol_str']} {te['unit']} at {te['block'].location}.",
                                "High", "Tolerance Verification", te["block"], te["idx"],
                                detected_value=te["match"],
                                expected_value=t0["match"],
                                suggested_correction="Reconcile conflicting tolerances for the same feature/parameter.",
                                verification_method="tolerance_comparison",
                                required_evidence="repeated parameter with differing tolerance bounds",
                                requirement_class="INTERNAL_TEMPLATE_REQUIREMENT",
                                confidence=0.94,
                            ))
                            break

                # E3. Inconsistent decimal precision (only when unit & approx value match)
                same_unit = [e for e in entries if e["unit"] == first["unit"]]
                precs = {e["precision"] for e in same_unit}
                if len(same_unit) >= 2 and len(precs) > 1:
                    other = next(e for e in same_unit[1:] if e["precision"] != first["precision"])
                    findings.append(_make_finding(
                        next_id(), "ENG-TOL-003", doc_id,
                        f"Inconsistent decimal precision for '{first['raw_name']}'",
                        f"'{first['raw_name']}' uses {first['precision']} decimal(s) ('{first['val_str']} {first['unit']}') vs {other['precision']} decimal(s) ('{other['val_str']} {other['unit']}').",
                        "Low", "Tolerance Verification", other["block"], other["idx"],
                        detected_value=other["match"],
                        expected_value=f"{first['precision']} decimal place(s)",
                        suggested_correction="Align decimal precision for consistency.",
                        verification_method="precision_format_check",
                        required_evidence="repeated parameter numeric literals with differing decimal counts",
                        requirement_class="RECOMMENDATION",
                        confidence=0.80,
                    ))

        # E5. Explicit NOT_EVALUATED when numeric specs exist but no verified profile limits supplied
        has_verified_limits = bool(template_profile and template_profile.get("numeric_limits"))
        if specs_by_key and not has_verified_limits:
            first_entry = next(iter(specs_by_key.values()))[0]
            findings.append(_make_finding(
                next_id(), "ENG-TOL-005", doc_id,
                "Specification tolerance limits not evaluated",
                f"Detected {len(specs_by_key)} named specification parameter(s), but no verified numeric limit specification is configured in the active profile. Returned NOT_EVALUATED rather than inventing acceptable ranges.",
                "Informational", "Tolerance Verification", first_entry["block"], first_entry["idx"],
                detected_value=f"{len(specs_by_key)} parameter(s)",
                expected_value="Verified profile numeric_limits specification",
                suggested_correction="Attach an approved profile with verified numeric limits if limit compliance checking is required.",
                verification_method="profile_limit_gate",
                required_evidence="absent verified limit rule in selected profile",
                requirement_class="NOT_EVALUATED",
                provenance_status=ProvenanceStatus.NOT_EVALUATED.value,
                is_contextual=True,
                confidence=1.0,
            ))

    def _check_cross_references(self, blocks: List[DocBlockView], doc_id: str, findings: List[NormalizedFinding], next_id) -> None:
        defined: Dict[str, Dict[str, List[Tuple[int, DocBlockView]]]] = {k: defaultdict(list) for k in _DEF_PATTERNS}
        referenced: Dict[str, List[Tuple[str, int, DocBlockView]]] = {k: [] for k in _REF_PATTERNS}

        for idx, b in enumerate(blocks):
            txt = b.text.strip()
            for kind, pat in _DEF_PATTERNS.items():
                if kind == "Section" and b.meta.get("kind") not in {"heading", None} and not re.match(r"^\s*Section\s+\d", txt):
                    continue
                m = pat.match(txt) or (pat.search(txt) if kind == "Equation" else None)
                if m:
                    lbl = next((g for g in m.groups() if g is not None), None)
                    if lbl:
                        # Avoid matching plain decimal numbers as section defs unless heading
                        if kind == "Section" and "." not in lbl and len(lbl) > 2:
                            continue
                        defined[kind][lbl.upper()].append((idx, b))

            for kind, pat in _REF_PATTERNS.items():
                for m in pat.finditer(txt):
                    lbl = m.group(1).upper()
                    referenced[kind].append((lbl, idx, b))

        # C1. Duplicate asset labels (Figure, Table, Equation, Appendix)
        for kind in ("Figure", "Table", "Equation", "Appendix"):
            for lbl, occ in defined[kind].items():
                if len(occ) >= 2:
                    idx, b = occ[1]
                    findings.append(_make_finding(
                        next_id(), "ENG-XREF-003", doc_id,
                        f"Duplicate {kind} label '{lbl}'",
                        f"{kind} {lbl} is defined {len(occ)} times (first at {occ[0][1].location}, repeated at {b.location}).",
                        "High", "Cross-Reference", b, idx,
                        detected_value=f"{kind} {lbl}",
                        expected_value="Unique sequential label",
                        suggested_correction=f"Renumber duplicate {kind} {lbl}.",
                        verification_method="document_graph_check",
                        required_evidence="two or more definitions with identical label",
                        requirement_class="INTERNAL_TEMPLATE_REQUIREMENT",
                        confidence=0.95,
                    ))

        # C2. Broken / dangling references (all 5 types)
        seen_broken = set()
        for kind, refs in referenced.items():
            for lbl, idx, b in refs:
                if lbl not in defined[kind]:
                    key = (kind, lbl, idx)
                    if key in seen_broken:
                        continue
                    seen_broken.add(key)
                    findings.append(_make_finding(
                        next_id(), "ENG-XREF-001", doc_id,
                        f"Broken {kind} reference '{kind} {lbl}'",
                        f"Text references {kind} {lbl} at {b.location}, but no corresponding {kind} {lbl} definition/caption was found.",
                        "High", "Cross-Reference", b, idx,
                        detected_value=f"{kind} {lbl}",
                        expected_value=f"Defined {kind} {lbl}",
                        suggested_correction=f"Add missing {kind} {lbl} or update the reference.",
                        verification_method="document_graph_check",
                        required_evidence="in-text citation without matching target definition",
                        requirement_class="INTERNAL_TEMPLATE_REQUIREMENT",
                        confidence=0.90,
                    ))

        # C3. Unreferenced assets (only when at least one ref of that kind exists OR asset is Fig/Table/Eq/Appendix)
        for kind in ("Figure", "Table", "Equation", "Appendix"):
            ref_labels = {lbl for lbl, _, _ in referenced[kind]}
            for lbl, occ in defined[kind].items():
                if lbl not in ref_labels:
                    idx, b = occ[0]
                    findings.append(_make_finding(
                        next_id(), "ENG-XREF-002", doc_id,
                        f"Unreferenced {kind} '{kind} {lbl}'",
                        f"{kind} {lbl} is defined at {b.location} but never cited in document text.",
                        "Low", "Cross-Reference", b, idx,
                        detected_value=f"{kind} {lbl}",
                        expected_value=f"At least one in-text reference to {kind} {lbl}",
                        suggested_correction=f"Cite {kind} {lbl} in text or verify whether it should be removed.",
                        verification_method="document_graph_check",
                        required_evidence="defined asset with zero matching citations",
                        requirement_class="RECOMMENDATION",
                        is_contextual=True,
                        confidence=0.80,
                    ))

    def _check_structure(self, blocks: List[DocBlockView], doc_id: str, findings: List[NormalizedFinding], next_id) -> None:
        # D1. Heading depth jumps (H1 -> H3)
        prev_lvl: Optional[int] = None
        for idx, b in enumerate(blocks):
            lvl = b.meta.get("heading_level")
            if isinstance(lvl, int) and lvl >= 1:
                if prev_lvl is not None and lvl > prev_lvl + 1:
                    findings.append(_make_finding(
                        next_id(), "ENG-STR-001", doc_id,
                        f"Heading hierarchy jump (H{prev_lvl} → H{lvl})",
                        f"Heading '{b.text[:60]}' jumps from level {prev_lvl} to level {lvl}.",
                        "Medium", "Structure", b, idx,
                        detected_value=f"H{lvl}",
                        expected_value=f"H{prev_lvl + 1} or shallower",
                        suggested_correction=f"Promote heading to level {prev_lvl + 1} or add an intermediate heading.",
                        verification_method="outline_sequence_check",
                        required_evidence="consecutive heading_level metadata",
                        requirement_class="RECOMMENDATION",
                        confidence=0.93,
                    ))
                prev_lvl = lvl

        # D2. Sequence gaps for Figure, Table, Equation, and Appendix
        seq_items: Dict[str, List[Tuple[int, int, DocBlockView]]] = defaultdict(list)
        app_items: List[Tuple[int, str, int, DocBlockView]] = []
        fig_prefixes: Dict[str, Tuple[int, DocBlockView]] = {}

        for idx, b in enumerate(blocks):
            txt = b.text.strip()
            fm = re.match(r"^\s*(Figure|Fig\.?)\s+(\d+)\b", txt, re.IGNORECASE)
            if fm:
                pref = "Fig." if fm.group(1).lower().startswith("fig.") or fm.group(1).lower() == "fig" else "Figure"
                fig_prefixes.setdefault(pref, (idx, b))
                seq_items["Figure"].append((int(fm.group(2)), idx, b))
            tm = re.match(r"^\s*Table\s+(\d+)\b", txt, re.IGNORECASE)
            if tm:
                seq_items["Table"].append((int(tm.group(1)), idx, b))
            em = re.search(r"(?:^\s*Equation\s+(\d+)\s*(?:[:.\-—]|$)|\(\s*Eq\.?\s*(\d+)\s*\)\s*$)", txt, re.IGNORECASE)
            if em:
                num = int(em.group(1) or em.group(2))
                seq_items["Equation"].append((num, idx, b))
            am = re.match(r"^\s*Appendix\s+([A-Z])\s*(?:[:.\-—]|\s+[A-Z]|$)", txt, re.IGNORECASE)
            if am:
                ch = am.group(1).upper()
                app_items.append((ord(ch) - ord("A") + 1, ch, idx, b))

        for kind, items in seq_items.items():
            seen_nums = sorted({n for n, _, _ in items})
            if len(seen_nums) >= 2:
                for a, bnum in zip(seen_nums, seen_nums[1:]):
                    if bnum > a + 1:
                        target = next((idx, blk) for n, idx, blk in items if n == bnum)
                        findings.append(_make_finding(
                            next_id(), "ENG-STR-002", doc_id,
                            f"{kind} numbering gap ({a} → {bnum})",
                            f"{kind} sequence jumps from {a} to {bnum} (missing {kind} {a + 1}).",
                            "Medium", "Structure", target[1], target[0],
                            detected_value=f"{kind} {bnum}",
                            expected_value=f"{kind} {a + 1}",
                            suggested_correction=f"Insert missing {kind} {a + 1} or renumber sequentially.",
                            verification_method="sequence_gap_check",
                            required_evidence="ordered numeric asset labels",
                            requirement_class="RECOMMENDATION",
                            confidence=0.92,
                        ))

        if len(app_items) >= 2:
            sorted_app = sorted({ord_i for ord_i, _, _, _ in app_items})
            for a, bnum in zip(sorted_app, sorted_app[1:]):
                if bnum > a + 1:
                    _, ch, idx, blk = next(x for x in app_items if x[0] == bnum)
                    expected_ch = chr(ord("A") + a)
                    findings.append(_make_finding(
                        next_id(), "ENG-STR-002", doc_id,
                        f"Appendix lettering gap ({chr(ord('A') + a - 1)} → {ch})",
                        f"Appendix sequence skips '{expected_ch}' before 'Appendix {ch}'.",
                        "Medium", "Structure", blk, idx,
                        detected_value=f"Appendix {ch}",
                        expected_value=f"Appendix {expected_ch}",
                        suggested_correction=f"Verify Appendix lettering sequence.",
                        verification_method="sequence_gap_check",
                        required_evidence="ordered Appendix labels",
                        requirement_class="RECOMMENDATION",
                        confidence=0.92,
                    ))

        # D3. Mixed caption prefix ("Fig." vs "Figure")
        if len(fig_prefixes) >= 2:
            keys = sorted(fig_prefixes.keys())
            idx, b = fig_prefixes[keys[0]]
            findings.append(_make_finding(
                next_id(), "ENG-STR-003", doc_id,
                f"Mixed figure caption prefixes ({' vs '.join(keys)})",
                f"Document mixes abbreviated and full figure caption prefixes: {', '.join(keys)}.",
                "Low", "Formatting", b, idx,
                detected_value=keys[0],
                expected_value=keys[1],
                suggested_correction="Standardize figure captions on one prefix ('Figure' or 'Fig.').",
                verification_method="caption_style_check",
                required_evidence="figure captions across document",
                requirement_class="RECOMMENDATION",
                confidence=0.94,
            ))
