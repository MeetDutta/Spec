# Detection engine rebuild — architecture and verification

## What changed

- Added `engines/intelligence.py`: shared document-wide checks for calendar validity, context-bound percentage limits, cross-references, repeated named measurements, conservative grammar constructions, mechanical typography, SI-style number/unit spacing, acronym casing, section numbering, source whitespace and profile-defined numeric limits.
- `engines/suite.py` retains the existing ten-engine API and adds the shared contextual checks. Existing desktop and web callers can continue calling `run_all_engines(blocks, enabled_engines)`.
- Added `run_all_engines_with_report(...)` for isolated per-engine diagnostics. It reports executed/skipped/failed, blocks scanned, findings and elapsed time.
- `parsers.py` preserves source text in `DocBlock.meta['raw_text']` where the source format exposes it. This allows whitespace checks without changing normalized display text.
- Web upload now matches the document profile before scanning and passes that profile into the engine. The reference-layout web UI is retained.
- Template requirements are no longer imposed globally. Required headings and numeric limits are checked only when supplied by the selected profile.

## Profile-defined engineering limits

A selected format profile may include this optional section:

```json
{
  "validation_rules": {
    "numeric_limits": [
      {
        "terms": ["chamber pressure", "inlet pressure"],
        "units": ["bar"],
        "min": 0,
        "max": 12,
        "severity": "High"
      }
    ]
  }
}
```

Limits must come from an authoritative document, approved engineering profile, or applicable standard. The engine deliberately does not invent a safe pressure/temperature/voltage range from the value alone.

## Diagnostics

From the project root:

```cmd
.verify_venv\Scripts\python.exe tools\diagnose_document.py "D:\path\to\document.docx"
```

This uses the same parser and detection functions as the application, then executes each engine independently to show its status, blocks scanned, finding count, elapsed time and any exception.

## Tests

```cmd
.verify_venv\Scripts\python.exe -m pytest -q
```

The regression suite includes positive and negative cases: impossible dates, contextual percentage limits, cross-document captions, named numeric consistency, grammar patterns, unit spacing, source whitespace, profile-specific limits, and guards against flagging unbounded percentages or context-dependent negative pressure as definite errors.

## Scope and limitations

- The deterministic core is offline and does not require an LLM or cloud API.
- Grammar checks are conservative offline rules, not a full human-level grammar model. Broader language coverage requires a separately packaged, locally installed language engine and its dictionaries/models.
- Cross-reference checks operate on extracted text/captions. A figure embedded as an image without an extractable caption may be reported for manual verification.
- Named-measurement consistency is a heuristic. Similar names can refer to different operating conditions; findings are review prompts, not automatic corrections.
- Engineering limits are only validated when explicitly configured in the selected profile.
- PDF extraction cannot recover all layout/whitespace semantics from every PDF. Scanned PDFs need a separately installed offline OCR engine.
- No checker can guarantee every semantic or domain-specific defect in every document. Validate against a representative, labelled corpus before operational deployment.
