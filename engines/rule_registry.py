"""Centralized, provenance-tracked Rule Registry for SpecGuard Phase 3.

Every rule carries a unique stable ID, explicit source/provenance, version,
applicable document types, and clear DEMO_UNVERIFIED tagging. Never invents
engineering limits, standard editions, clauses, or compliance thresholds.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from engines.schemas import ProvenanceStatus

ALL_DOC_TYPES = ("docx", "pdf", "xlsx", "csv", "txt", "md", "json")
RICH_DOC_TYPES = ("pdf", "docx")


@dataclass
class RuleDefinition:
    rule_id: str
    name: str
    description: str
    engine_id: str
    category: str
    severity: str
    applicable_doc_types: Tuple[str, ...]
    applicable_templates: Tuple[str, ...]
    required_capabilities: Tuple[str, ...]
    rule_version: str
    source: str
    provenance_status: str = ProvenanceStatus.DETERMINISTIC_RULE.value
    standard_edition: Optional[str] = None
    standard_clause: Optional[str] = None
    scope: Optional[str] = None
    thresholds: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    is_demo: bool = False
    is_contextual: bool = False
    authoritative: bool = False
    verification_method: Optional[str] = None
    required_evidence: Optional[str] = None
    requirement_class: str = "UNVERIFIED_RULE"
    diagnostic_meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["applicable_doc_types"] = list(self.applicable_doc_types)
        d["applicable_templates"] = list(self.applicable_templates)
        d["required_capabilities"] = list(self.required_capabilities)
        return d


class RuleRegistry:
    """Thread-safe registry enforcing unique rule IDs and explicit provenance."""

    def __init__(self) -> None:
        self._rules: Dict[str, RuleDefinition] = {}

    def register(self, rule: RuleDefinition) -> None:
        if not rule.rule_id or not rule.rule_id.strip():
            raise ValueError("Rule ID must be non-empty.")
        if rule.rule_id in self._rules:
            raise ValueError(f"Duplicate rule ID detected: '{rule.rule_id}'.")
        if not rule.source or not rule.source.strip():
            raise ValueError(f"Rule '{rule.rule_id}' must declare an identifiable source.")
        if rule.is_demo and rule.authoritative:
            raise ValueError(f"DEMO rule '{rule.rule_id}' cannot be marked authoritative.")
        self._rules[rule.rule_id] = rule

    def get(self, rule_id: str) -> Optional[RuleDefinition]:
        return self._rules.get(rule_id)

    def set_enabled(self, rule_id: str, enabled: bool) -> bool:
        rule = self._rules.get(rule_id)
        if not rule:
            return False
        rule.enabled = bool(enabled)
        return True

    def all_rules(self, include_demo: bool = True, enabled_only: bool = False) -> List[RuleDefinition]:
        items = list(self._rules.values())
        if not include_demo:
            items = [r for r in items if not r.is_demo]
        if enabled_only:
            items = [r for r in items if r.enabled]
        return sorted(items, key=lambda r: r.rule_id)

    def by_engine(self, engine_id: str, include_demo: bool = True) -> List[RuleDefinition]:
        return [r for r in self.all_rules(include_demo=include_demo) if r.engine_id == engine_id]

    def summary(self) -> Dict[str, Any]:
        all_r = list(self._rules.values())
        return {
            "total_rules": len(all_r),
            "enabled_rules": sum(1 for r in all_r if r.enabled),
            "demo_unverified_rules": sum(1 for r in all_r if r.is_demo),
            "authoritative_rules": sum(1 for r in all_r if r.authoritative),
            "contextual_rules": sum(1 for r in all_r if r.is_contextual),
            "verified_requirements": sum(1 for r in all_r if r.requirement_class == "VERIFIED_REQUIREMENT"),
            "internal_template_requirements": sum(1 for r in all_r if r.requirement_class == "INTERNAL_TEMPLATE_REQUIREMENT"),
            "recommendations": sum(1 for r in all_r if r.requirement_class == "RECOMMENDATION"),
            "unverified_rules": sum(1 for r in all_r if r.requirement_class == "UNVERIFIED_RULE"),
            "not_evaluated_rules": sum(1 for r in all_r if r.requirement_class == "NOT_EVALUATED"),
        }


def build_default_registry(standards_dir: Optional[Path] = None) -> RuleRegistry:
    """Populate the canonical registry with verified provenance & DEMO tags."""
    reg = RuleRegistry()

    # --- 10 Reference Deterministic Engine Rules (DocReady Offline v2.2.0) ---
    ref_rules = [
        ("REF-FMT-001", "Font Size & Whitespace Consistency", "Detects font-size outliers >= 3pt vs dominant size and leading/trailing whitespace.", "ref.formatting", "Formatting", "Medium", ALL_DOC_TYPES, ("blocks",), "DocReady Offline v2.2.0 engines/suite.py (formatting)", ProvenanceStatus.DETERMINISTIC_RULE.value, {"font_size_delta_pt": 3.0}, False),
        ("REF-HIER-001", "Numeric Major Section Sequence", "Detects jumps in N.0 top-level numbered headings.", "ref.hierarchy", "Structure", "Medium", ALL_DOC_TYPES, ("blocks",), "DocReady Offline v2.2.0 engines/suite.py (hierarchy)", ProvenanceStatus.DETERMINISTIC_RULE.value, {}, False),
        ("REF-TOC-001", "TOC Page & Table Column Alignment", "Compares dotted TOC page numbers against detected heading pages and checks table column counts.", "ref.toc_table", "Table of Contents", "Medium", ALL_DOC_TYPES, ("blocks",), "DocReady Offline v2.2.0 engines/suite.py (toc_table)", ProvenanceStatus.DETERMINISTIC_RULE.value, {}, False),
        ("REF-GRM-001", "Technical Typos, Duplicate Words & Punctuation", "Detects repeated consecutive words, repeated punctuation, multiple spaces, and offline_rules.json typos.", "ref.grammar_vocab", "Grammar & Spelling", "High", ALL_DOC_TYPES, ("blocks", "rules:offline_rules.json"), "DocReady Offline v2.2.0 engines/suite.py (grammar_vocab) + offline_rules.json", ProvenanceStatus.DETERMINISTIC_RULE.value, {}, False),
        ("REF-UNIT-001", "Unit Spacing & Imperial Temperature Advisory", "Detects missing space before SI/engineering units and notes °F to °C equivalents.", "ref.unit_param", "Engineering Parameter", "High", ALL_DOC_TYPES, ("blocks",), "DocReady Offline v2.2.0 engines/suite.py (unit_param)", ProvenanceStatus.DETERMINISTIC_RULE.value, {}, False),
        ("REF-TMPL-001", "Profile-Defined Required Sections", "Checks headings required strictly by a caller-supplied format profile (never imposes global headings).", "ref.template", "Template Compliance", "High", ALL_DOC_TYPES, ("blocks", "template_profile"), "DocReady Offline v2.2.0 engines/suite.py (template)", ProvenanceStatus.TEMPLATE_PROFILE.value, {}, False),
        ("REF-AMB-001", "Ambiguous / Unmeasurable Terminology", "Flags vague terms listed in offline_rules.json for manual engineering clarification.", "ref.ambiguity", "Semantic Ambiguity", "Medium", ALL_DOC_TYPES, ("blocks", "rules:offline_rules.json"), "DocReady Offline v2.2.0 engines/suite.py (ambiguity) + offline_rules.json", ProvenanceStatus.DETERMINISTIC_RULE.value, {}, True),
        ("REF-CON-001", "Key-Value Parameter Consistency", "Detects conflicting numeric assignments for the same parameter key across blocks.", "ref.consistency", "Logical Consistency", "Medium", ALL_DOC_TYPES, ("blocks",), "DocReady Offline v2.2.0 engines/suite.py (consistency)", ProvenanceStatus.DETERMINISTIC_RULE.value, {}, True),
        ("REF-STD-001", "IEEE Abstract Em-Dash & P&ID Hyphen Format", "Flags 'Abstract--' and P&ID tags missing hyphens (e.g. TI101 -> TI-101).", "ref.standards", "Standards Notation", "Medium", ALL_DOC_TYPES, ("blocks",), "DocReady Offline v2.2.0 engines/suite.py (standards) — heuristic style convention (not verified clause)", ProvenanceStatus.LEGACY_SPEC_HEURISTIC.value, {}, False),
        ("REF-DUP-001", "Duplicate Block Integrity", "Flags near-exact repeated blocks >= 45 characters across the document.", "ref.duplicate_content", "Duplicate Content", "Medium", ALL_DOC_TYPES, ("blocks",), "DocReady Offline v2.2.0 engines/suite.py (duplicate_content)", ProvenanceStatus.DETERMINISTIC_RULE.value, {"min_block_chars": 45}, False),
    ]
    for rid, name, desc, eng, cat, sev, dtypes, caps, src, prov, thresh, ctx in ref_rules:
        reg.register(RuleDefinition(
            rule_id=rid, name=name, description=desc, engine_id=eng, category=cat, severity=sev,
            applicable_doc_types=dtypes, applicable_templates=("*",), required_capabilities=caps,
            rule_version="2.2.0", source=src, provenance_status=prov, thresholds=thresh,
            is_contextual=ctx, is_demo=False, authoritative=False,
        ))

    # --- Contextual Intelligence Rules (DocReady engines/intelligence.py) ---
    ctx_rules = [
        ("CTX-DATE-001", "Calendar Date Validity", "Flags impossible ISO/numeric calendar dates across all ordering conventions.", "numeric_validation", "High"),
        ("CTX-PCT-001", "Bounded Percentage Check", "Flags >100% or <0% only when tied to bounded quantity terms (efficiency, duty cycle, probability, etc.).", "numeric_validation", "High"),
        ("CTX-LIMIT-001", "Profile-Configured Numeric Limits", "Evaluates numeric limits ONLY when explicitly supplied by the selected profile.", "numeric_validation", "High"),
        ("CTX-XREF-001", "Figure/Table Cross-Reference Check", "Checks in-text Fig./Table references against extracted captions across the whole document.", "cross_reference", "Medium"),
        ("CTX-MEAS-001", "Named Measurement Consistency", "Flags differing numeric values for the same named quantity in prose/key-value clauses.", "consistency", "Medium"),
        ("CTX-GRAM-001", "Conservative Grammar & Typography", "Checks missing post-sentence space, articles, and conservative subject-verb patterns.", "grammar_vocab", "Medium"),
        ("CTX-CASE-001", "Acronym / Term Casing Consistency", "Flags inconsistent capitalization forms when multiple variants recur >= 3 times.", "consistency", "Low"),
        ("CTX-NUM-001", "Same-Level Heading Numbering Jump", "Checks gaps between sibling numbered headings (e.g. 2.1 -> 2.3).", "hierarchy", "Medium"),
        ("CTX-WS-001", "Source Trailing Whitespace", "Checks raw source lines for trailing spaces/tabs where preserved by parser.", "formatting", "Low"),
    ]
    for rid, name, desc, cat, sev in ctx_rules:
        reg.register(RuleDefinition(
            rule_id=rid, name=name, description=desc, engine_id="ref.contextual_intelligence",
            category=cat, severity=sev, applicable_doc_types=ALL_DOC_TYPES, applicable_templates=("*",),
            required_capabilities=("blocks",), rule_version="2.2.0",
            source="DocReady Offline v2.2.0 engines/intelligence.py",
            provenance_status=ProvenanceStatus.HEURISTIC_CONTEXTUAL.value,
            is_contextual=True, is_demo=False, authoritative=False,
        ))

    # --- 16 Preserved SpecGuard Analyzer Rules ---
    sg_rules = [
        ("SG-FMT-001", "SpecGuard Formatting Analyzer", "Font consistency, font-size outliers, heading typefaces, margins, and line spacing.", "sg.formatting", "Formatting", "Medium"),
        ("SG-STR-001", "SpecGuard Structure Analyzer", "Multi-level outline tree (numeric/Roman/letter), depth jumps, duplicate headers, mandatory profile sections.", "sg.structure", "Structure", "Medium"),
        ("SG-TOC-001", "SpecGuard TOC Analyzer", "Multi-level TOC parsing, page drift, numbering gaps, and list-vs-TOC discrimination.", "sg.toc", "Table of Contents", "Medium"),
        ("SG-TBL-001", "SpecGuard Table Analyzer", "Empty required cells, jagged rows, duplicates, unit columns, caption placement, split tables.", "sg.tables", "Table", "Medium"),
        ("SG-FIG-001", "SpecGuard Figure Analyzer", "Figure caption sequence, duplicates, uncaptioned graphics, and placement.", "sg.figures", "Figure", "Medium"),
        ("SG-EQ-001", "SpecGuard Equation Analyzer", "Display equation numbering sequence, duplicate labels, and expression extraction.", "sg.equations", "Equation", "Medium"),
        ("SG-XREF-001", "SpecGuard Cross-Reference Analyzer", "Document-wide citation & cross-reference graph (dangling refs & unreferenced assets).", "sg.cross_references", "Cross-Reference", "Medium"),
        ("SG-IEEE-001", "SpecGuard IEEE Analyzer", "Title, abstract, keywords, two-column layout, Roman table numbering, IEEE citations.", "sg.ieee", "IEEE Compliance", "Medium"),
        ("SG-GRM-001", "SpecGuard Technical Grammar Analyzer", "Grammar & spelling checks using 500+ term engineering whitelist.", "sg.grammar", "Grammar & Spelling", "Low"),
        ("SG-ENG-001", "SpecGuard Engineering Parameter Analyzer", "Mechanical/Electrical/Chemical parameter extraction & SI UnitNormalizer.", "sg.engineering", "Engineering Parameter", "Medium"),
        ("SG-SEM-001", "SpecGuard Semantic Analyzer", "Ambiguous datums (gauge/absolute pressure), missing phase configurations.", "sg.semantic", "Semantic Inconsistency", "Medium"),
        ("SG-LOG-001", "SpecGuard Logical Analyzer", "Cross-page parameter contradictions & Min > Max boundary inversions.", "sg.logical", "Logical Contradiction", "High"),
        ("SG-STD-001", "SpecGuard Standards Analyzer", "Evaluates extracted parameters against local JSON standards (DEMO rules gated).", "sg.standards", "Standards Deviation", "High"),
        ("SG-TMPL-001", "SpecGuard Fixed Template Analyzer", "Validates sections/subsections/parameters against fixed domain template.", "sg.template", "Structure", "High"),
        ("SG-CTMPL-001", "SpecGuard Custom Template Drift Analyzer", "Evaluates document layout/typography/structure drift against custom template profile.", "sg.custom_template", "Formatting", "Medium"),
        ("SG-SEV-001", "SpecGuard Severity Priority Ranker", "Computes multi-factor priority score to surface safety-critical findings first.", "sg.severity", "Prioritization", "Informational"),
    ]
    for rid, name, desc, eng, cat, sev in sg_rules:
        reg.register(RuleDefinition(
            rule_id=rid, name=name, description=desc, engine_id=eng, category=cat, severity=sev,
            applicable_doc_types=RICH_DOC_TYPES, applicable_templates=("*",),
            required_capabilities=("document_model",), rule_version="1.0.0",
            source=f"Preserved SpecGuard specguard/analyzers ({eng})",
            provenance_status=ProvenanceStatus.LEGACY_SPEC_HEURISTIC.value,
            is_demo=False, authoritative=False,
        ))

    # --- Load existing DEMO standards JSONs explicitly tagged DEMO_UNVERIFIED ---
    std_root = Path(standards_dir) if standards_dir else (Path(__file__).resolve().parent.parent / "standards")
    if std_root.exists():
        for json_path in sorted(std_root.rglob("*.json")):
            try:
                data = json.loads(json_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            std_name = str(data.get("standard_name", json_path.stem))
            version = str(data.get("version", "unverified"))
            domain = str(data.get("domain", json_path.parent.name))
            is_demo_file = ("demo" in json_path.stem.lower()) or ("demo" in std_name.lower()) or ("demo" in version.lower())
            for r in data.get("rules", []):
                raw_id = str(r.get("rule_id", "")).strip()
                if not raw_id:
                    continue
                rid = f"STD-DEMO-{raw_id}" if is_demo_file else f"STD-{raw_id}"
                if reg.get(rid):
                    continue
                thresholds = {
                    k: r[k]
                    for k in ("operator", "max_value", "min_value", "allowed_values", "unit", "parameter")
                    if k in r
                }
                reg.register(RuleDefinition(
                    rule_id=rid,
                    name=f"{'[DEMO — UNVERIFIED] ' if is_demo_file else ''}{r.get('parameter', raw_id)}",
                    description=str(r.get("description", "")),
                    engine_id="sg.standards",
                    category="Standards Deviation",
                    severity=str(r.get("severity", "High")),
                    applicable_doc_types=RICH_DOC_TYPES,
                    applicable_templates=(domain,),
                    required_capabilities=("document_model", "parameters"),
                    rule_version=version,
                    source=f"{json_path.name} ({std_name})",
                    provenance_status=ProvenanceStatus.DEMO_UNVERIFIED.value if is_demo_file else ProvenanceStatus.LEGACY_SPEC_HEURISTIC.value,
                    standard_edition=version,
                    standard_clause=str(r.get("reference", "")) or None,
                    scope=f"domain={domain} ({'UNVERIFIED DEMO — do not enforce as authoritative standard' if is_demo_file else 'local configured rule'})",
                    thresholds=thresholds,
                    enabled=not is_demo_file,  # DEMO rules disabled by default!
                    is_demo=is_demo_file,
                    authoritative=False,
                    verification_method="unit_normalized_threshold_check",
                    required_evidence="extracted parameter value, unit, and source location",
                    requirement_class="UNVERIFIED_RULE",
                ))

    # --- Phase 6 Engineering Intelligence & Tolerance Rules (Zero Invented Limits) ---
    p6_rules = [
        ("ENG-TERM-001", "Undefined Engineering Acronym", "Flags repeated uppercase engineering acronyms lacking inline definition.", "Consistency", "Low", "deterministic_regex", "acronyms occurring >= 2 times without inline expansion", "RECOMMENDATION", False),
        ("ENG-TERM-002", "Inconsistent Unit / Term Representation", "Flags mixed unit or terminology variants for the same concept (e.g. 'deg C' vs '°C', 'volts' vs 'V').", "Engineering Terminology", "Low", "deterministic_dictionary", "two or more competing unit/term spellings in the same document", "RECOMMENDATION", False),
        ("ENG-TERM-003", "Inconsistent Hyphenation", "Flags mixed hyphenated vs unhyphenated technical compounds (e.g. 'non-return' vs 'nonreturn').", "Engineering Terminology", "Low", "deterministic_token_pair", "both hyphenated and closed forms present", "RECOMMENDATION", False),
        ("ENG-NUM-001", "Cross-Unit Numerical Value Conflict", "Normalizes repeated named specifications via UnitNormalizer and flags conflicting magnitudes.", "Engineering Parameter", "High", "unit_normalized_comparison", "same named parameter with differing SI-normalized values", "INTERNAL_TEMPLATE_REQUIREMENT", False),
        ("ENG-NUM-002", "Unit Mismatch on Repeated Specification", "Flags the same named specification reported in incompatible or mixed units without explicit conversion.", "Engineering Parameter", "Medium", "unit_dimension_check", "same named parameter using differing units", "RECOMMENDATION", False),
        ("ENG-NUM-003", "Suspicious Parenthetical Unit Conversion", "Checks inline 'X unitA (Y unitB)' conversions using UnitNormalizer (>5% relative error).", "Engineering Parameter", "High", "unit_conversion_math", "explicit numeric pair in parenthetical conversion", "INTERNAL_TEMPLATE_REQUIREMENT", False),
        ("ENG-XREF-001", "Broken Figure/Table/Equation/Section/Appendix Reference", "Detects dangling references whose numbered label is never defined in the document.", "Cross-Reference", "High", "document_graph_check", "in-text reference and complete set of extracted target labels", "INTERNAL_TEMPLATE_REQUIREMENT", False),
        ("ENG-XREF-002", "Unreferenced Document Asset", "Notes defined Figures, Tables, Equations, or Appendices that are never referenced in text.", "Cross-Reference", "Low", "document_graph_check", "defined asset label with zero in-text citations", "RECOMMENDATION", True),
        ("ENG-XREF-003", "Duplicate Asset Label", "Flags duplicate Figure, Table, Equation, or Appendix labels.", "Cross-Reference", "High", "document_graph_check", "two or more definitions sharing identical normalized label", "INTERNAL_TEMPLATE_REQUIREMENT", False),
        ("ENG-STR-001", "Heading Hierarchy Depth Jump", "Flags heading depth skips (e.g., H1 -> H3) across structured blocks.", "Structure", "Medium", "outline_sequence_check", "consecutive heading_level metadata", "RECOMMENDATION", False),
        ("ENG-STR-002", "Asset / Appendix Numbering Gap", "Flags non-sequential Figure, Table, Equation, or Appendix numbering.", "Structure", "Medium", "sequence_gap_check", "ordered sequence of defined asset numbers", "RECOMMENDATION", False),
        ("ENG-STR-003", "Mixed Caption Prefix Style", "Flags mixing abbreviated ('Fig.') and full ('Figure') caption prefixes.", "Formatting", "Low", "caption_style_check", "defined figure captions across document", "RECOMMENDATION", False),
        ("ENG-TOL-001", "Invalid Tolerance Notation", "Flags malformed tolerance syntax (e.g. '±-0.5', '±0', inverted asymmetric '+0.1/+0.5').", "Tolerance Verification", "High", "deterministic_syntax_check", "tolerance expression text span", "INTERNAL_TEMPLATE_REQUIREMENT", False),
        ("ENG-TOL-002", "Conflicting Tolerances for Repeated Feature", "Flags differing tolerance bands assigned to the same named parameter/feature.", "Tolerance Verification", "High", "tolerance_comparison", "same named parameter with differing tolerance magnitudes", "INTERNAL_TEMPLATE_REQUIREMENT", False),
        ("ENG-TOL-003", "Inconsistent Decimal Precision", "Flags differing decimal place counts for the same named parameter (e.g. '12.50 mm' vs '12.5 mm').", "Tolerance Verification", "Low", "precision_format_check", "repeated parameter numeric literals with same unit", "RECOMMENDATION", False),
        ("ENG-TOL-004", "Missing Unit on Parameter Specification", "Flags explicit engineering parameter assignments missing a unit.", "Tolerance Verification", "Medium", "parameter_unit_check", "parameter assignment with numeric value and no unit token", "RECOMMENDATION", False),
        ("ENG-TOL-005", "Specification Limit Not Evaluated", "Reports NOT_EVALUATED when no verified profile numeric limit exists (never invents ranges).", "Tolerance Verification", "Informational", "profile_limit_gate", "absent verified limit rule in selected profile", "NOT_EVALUATED", True),
        ("ML-ADV-001", "Optional Offline ML/ONNX Advisory Signal", "Advisory-only domain/anomaly/similarity signal; disabled by default, never overrides deterministic rules.", "ML Advisory", "Informational", "optional_offline_ml_cpu", "local model artifact + SHA-256 checksum + runtime availability", "RECOMMENDATION", True),
    ]
    for rid, name, desc, cat, sev, vmethod, req_ev, rcls, is_ctx in p6_rules:
        is_ml = rid.startswith("ML-")
        reg.register(RuleDefinition(
            rule_id=rid,
            name=name,
            description=desc,
            engine_id="ml.advisory" if is_ml else "sg.engineering_intelligence",
            category=cat,
            severity=sev,
            applicable_doc_types=ALL_DOC_TYPES,
            applicable_templates=("*",),
            required_capabilities=("blocks",),
            rule_version="1.0.0",
            source="SpecGuard Phase 6 (intelligence/ml_intelligence.py)" if is_ml else "SpecGuard Phase 6 (engines/adapters/engineering_intelligence_adapter.py + UnitNormalizer)",
            provenance_status=ProvenanceStatus.NOT_EVALUATED.value if rcls == "NOT_EVALUATED" else (ProvenanceStatus.HEURISTIC_CONTEXTUAL.value if is_ctx else ProvenanceStatus.DETERMINISTIC_RULE.value),
            thresholds={"relative_conversion_error_pct": 5.0} if rid == "ENG-NUM-003" else {},
            enabled=not is_ml,  # ML advisory disabled by default
            is_demo=False,
            is_contextual=is_ctx,
            authoritative=False,
            verification_method=vmethod,
            required_evidence=req_ev,
            requirement_class=rcls,
        ))

    # --- Audit legacy rules/{domain}/rules.json strictly read-only as UNVERIFIED_RULE ---
    rules_root = Path(__file__).resolve().parent.parent / "rules"
    for dom in ("mechanical", "electrical", "chemical"):
        rfile = rules_root / dom / "rules.json"
        if not rfile.is_file():
            continue
        try:
            items = json.loads(rfile.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            raw_id = str(item.get("rule_id", "")).strip()
            if not raw_id:
                continue
            rid = f"LEGACY-UNVERIFIED-{raw_id}"
            if reg.get(rid):
                continue
            reg.register(RuleDefinition(
                rule_id=rid,
                name=f"[UNVERIFIED] {item.get('parameter', raw_id)} ({dom})",
                description=str(item.get('description', '')),
                engine_id="sg.standards",
                category="Standards Deviation",
                severity=str(item.get("severity", "Medium")),
                applicable_doc_types=RICH_DOC_TYPES,
                applicable_templates=(dom,),
                required_capabilities=("document_model", "parameters"),
                rule_version="legacy-unverified",
                source=f"rules/{dom}/rules.json (unverified clause/scope provenance)",
                provenance_status=ProvenanceStatus.UNVERIFIED_RULE.value,
                standard_edition=None,  # Do NOT assert unverified edition
                standard_clause=str(item.get("reference", "")) or None,
                scope=f"domain={dom} — UNVERIFIED legacy rule; disabled by default until clause, edition & threshold are independently verified",
                thresholds={k: item[k] for k in ("operator", "expected_value", "allowed_range", "allowed_values", "unit") if k in item},
                enabled=False,  # Strictly disabled until independently verified!
                is_demo=False,
                authoritative=False,
                verification_method="unverified_legacy_threshold",
                required_evidence="independent clause verification and extracted parameter value",
                requirement_class="UNVERIFIED_RULE",
            ))

    return reg
