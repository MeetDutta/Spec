"""Context-aware, offline document checks shared by web and desktop workflows.

The checks here deliberately separate deterministic defects from advisory signals.
They use document-wide context where possible and avoid inferring engineering limits
that are not supplied by a selected standard/profile.
"""
from __future__ import annotations

import re
from datetime import date
from collections import defaultdict
from typing import Iterable

_UNIT = r"(?:%|°\s?[CF]|K|m(?:m|cm)?|km|kg|mg|g|ms|s|min|h|V|mV|kV|A|mA|W|kW|MW|J|kJ|N|kN|Pa|kPa|MPa|GPa|bar|Hz|kHz|MHz|GHz|rpm|dB|dBm|L|mL)"
_NUM = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?"


def _add(out, idx, category, original, suggestion, severity, reason):
    out.append({
        "block_idx": idx, "category": category, "original": original,
        "suggestion": suggestion, "severity": severity, "reason": reason,
    })


def _iter_text(blocks):
    for i, block in enumerate(blocks):
        yield i, str(getattr(block, "text", "") or "")


def _canonical_number(value: str) -> float:
    return float(value.replace(",", ""))


def _normal_key(value: str) -> str:
    value = re.sub(r"\b(?:the|a|an|was|were|is|are|measured|recorded|reported|listed|noted|set|at|as|to)\b", " ", value, flags=re.I)
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def run_intelligence_checks(blocks, validation_profile: dict | None = None) -> list[dict]:
    """Run reusable document-wide checks. No sample-specific phrases are embedded."""
    out: list[dict] = []
    texts = list(_iter_text(blocks))
    full_text = "\n".join(text for _, text in texts)

    # 1. Calendar validity: supports common numeric and ISO date forms.
    date_patterns = (
        re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b"),
        re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    )
    for idx, text in texts:
        for pattern in date_patterns:
            for match in pattern.finditer(text):
                a, b, c = map(int, match.groups())
                try:
                    if pattern is date_patterns[0]:
                        # Numeric slash dates can be day/month or month/day. Only
                        # flag when neither interpretation is a real calendar date.
                        valid = False
                        for month, day in ((b, a), (a, b)):
                            try:
                                date(c, month, day)
                                valid = True
                                break
                            except ValueError:
                                pass
                        if not valid:
                            _add(out, idx, "numeric_validation", match.group(0), None, "High",
                                 "Invalid calendar date: neither common month/day ordering forms a valid date.")
                    else:
                        date(a, b, c)
                except ValueError:
                    _add(out, idx, "numeric_validation", match.group(0), None, "High",
                         "Invalid calendar date: the day/month combination does not exist.")

    # 2. Context-bound percentage limits. Only bounded quantities are checked.
    bounded_percent_context = re.compile(
        r"\b(duty\s*cycle|efficiency|probability|confidence|completion|utili[sz]ation|"
        r"occupancy|success\s+rate|error\s+rate|availability|capacity\s+factor)\b", re.I)
    for idx, text in texts:
        for match in re.finditer(rf"({_NUM})\s*%", text):
            left = text[max(0, match.start() - 65):match.start()]
            right = text[match.end():match.end() + 35]
            context = left + " " + right
            value = _canonical_number(match.group(1))
            if value > 100 and bounded_percent_context.search(context):
                _add(out, idx, "numeric_validation", match.group(0), None, "High",
                     "This percentage exceeds 100% for a quantity that is normally bounded; verify the measurement, denominator, or definition.")
            elif value < 0 and bounded_percent_context.search(context):
                _add(out, idx, "numeric_validation", match.group(0), None, "Medium",
                     "A negative percentage is unusual for this bounded quantity; verify its definition and sign convention.")

    # 2b. Profile-defined numeric constraints. The engine never invents a
    # permissible engineering range: limits must come from a selected profile.
    profile_rules = (validation_profile or {}).get("validation_rules", {}) if isinstance(validation_profile, dict) else {}
    for rule in profile_rules.get("numeric_limits", []) if isinstance(profile_rules, dict) else []:
        terms = rule.get("terms", [])
        units = rule.get("units", [])
        lower = rule.get("min")
        upper = rule.get("max")
        if not terms or (lower is None and upper is None):
            continue
        term_re = re.compile(r"(?:" + "|".join(re.escape(str(term)) for term in terms) + r")", re.I)
        unit_re = re.compile(r"(?:" + "|".join(re.escape(str(unit)) for unit in units) + r")", re.I) if units else re.compile(_UNIT, re.I)
        for idx, text in texts:
            for m in re.finditer(rf"({_NUM})\s*({unit_re.pattern})\b", text, re.I):
                context = text[max(0, m.start() - 80):min(len(text), m.end() + 80)]
                if not term_re.search(context):
                    continue
                value = _canonical_number(m.group(1))
                below = lower is not None and value < float(lower)
                above = upper is not None and value > float(upper)
                if below or above:
                    bound = f"minimum {lower}" if below else f"maximum {upper}"
                    _add(out, idx, "numeric_validation", m.group(0), None, str(rule.get("severity", "High")).title(),
                         f"Value is outside the selected profile's configured {bound} for {', '.join(map(str, terms))}. Verify the applicable operating condition and source specification.")

    # 3. Figure/table cross-reference validation across the whole extracted document.
    caption_patterns = [
        re.compile(r"^\s*(Figure|Fig\.?|Table)\s+(\d+(?:\.\d+)*)\s*(?:[:.\-–—]|\s{2,})", re.I),
        re.compile(r"^\s*(\d+(?:\.\d+)*)\s+(Figure|Fig\.?|Table)\b", re.I),
    ]
    captioned = set()
    for _, text in texts:
        for line in text.splitlines() or [text]:
            for pidx, pattern in enumerate(caption_patterns):
                m = pattern.search(line)
                if m:
                    kind, number = (m.group(1), m.group(2)) if pidx == 0 else (m.group(2), m.group(1))
                    captioned.add(("figure" if kind.lower().startswith("fig") else "table", number))
    refs = defaultdict(list)
    ref_pattern = re.compile(r"\b(Figure|Fig\.?|Table)\s+(\d+(?:\.\d+)*)\b", re.I)
    for idx, text in texts:
        for m in ref_pattern.finditer(text):
            kind = "figure" if m.group(1).lower().startswith("fig") else "table"
            refs[(kind, m.group(2))].append((idx, m.group(0)))
    for key, occurrences in refs.items():
        if key not in captioned:
            idx, original = occurrences[0]
            _add(out, idx, "cross_reference", original, None, "Medium",
                 f"No matching {key[0]} caption/label was found in the extracted document. Verify that the referenced item exists and is included.")

    # 4. General numeric consistency: named quantities in prose/key-value form.
    measurements = defaultdict(list)
    measure_re = re.compile(rf"(?P<number>{_NUM})\s*(?P<unit>{_UNIT})\b", re.I)
    key_prefix = re.compile(
        r"(?P<key>[A-Za-z][A-Za-z0-9 /_-]{2,42}?)\s+"
        r"(?:(?:was|were|is|are|has|have)\s+)?"
        r"(?:(?:measured|recorded|reported|listed|noted|estimated|calculated|specified)\s+)?"
        r"(?:as|at|of|to)?\s*$", re.I)
    for idx, text in texts:
        active_key = None
        # Clause boundaries retain the last named quantity across contrastive
        # continuations such as "but later recorded as ...".
        for clause in re.split(r"(?<=[.;!?])\s+|\b(?:but|whereas|however|subsequently)\b", text, flags=re.I):
            clause_measurements = list(measure_re.finditer(clause))
            if not clause_measurements:
                continue
            for m in clause_measurements:
                prefix = clause[max(0, m.start() - 85):m.start()]
                kv_match = re.search(r"([A-Za-z][A-Za-z0-9 _/-]{1,42})\s*[:=]\s*$", prefix)
                key_match = key_prefix.search(prefix)
                raw_key = kv_match.group(1) if kv_match else (key_match.group("key") if key_match else None)
                key = _normal_key(raw_key) if raw_key else None
                non_entity = {"value", "result", "reading", "total", "number", "later", "subsequently", "reported", "recorded", "listed", "measured", "estimated", "calculated"}
                if key and len(key) >= 3 and not all(token in non_entity for token in key.split()):
                    active_key = key
                elif active_key and re.search(r"\b(?:later|subsequently|in\s+(?:the\s+)?summary|reported|recorded|listed)\b", prefix, re.I):
                    key = active_key
                if not key:
                    continue
                value = _canonical_number(m.group("number"))
                unit = (m.group("unit") or "").casefold()
                measurements[key].append((idx, m.group(0), value, unit, clause.strip()))
    for key, values in measurements.items():
        distinct = {(round(v[2], 10), v[3]) for v in values}
        if len(distinct) > 1:
            first = values[0]
            for current in values[1:]:
                if (round(current[2], 10), current[3]) != (round(first[2], 10), first[3]):
                    _add(out, current[0], "consistency", current[4], first[4], "Medium",
                         f"The named quantity '{key}' has differing numeric values in the document ({first[1]} versus {current[1]}). Check whether these refer to the same condition, revision, or measurement.")
                    break

    # 5. Language/typography rules: context-independent mechanical defects.
    for idx, text in texts:
        for m in re.finditer(r"(?<=[.!?])(?=[A-Z])", text):
            # Missing whitespace between sentence terminator and next capital letter.
            _add(out, idx, "grammar_vocab", text[m.start()-1:m.start()+1], text[m.start()-1] + " " + text[m.start()], "Medium",
                 "A sentence-ending punctuation mark is immediately followed by a capital letter without spacing.")
        for m in re.finditer(r"\b(a|an)\s+([A-Za-z]+)", text, re.I):
            article, following = m.group(1), m.group(2)
            vowel_sound_hint = following[0].lower() in "aeiou"
            if (article.lower() == "a" and vowel_sound_hint) or (article.lower() == "an" and not vowel_sound_hint):
                # Conservative heuristic: skip common silent-h / hard-vowel exceptions.
                exceptions = {"a": {"university", "user", "unit", "unique", "european", "one"},
                              "an": {"hour", "honest", "honor", "heir"}}
                if following.lower() not in exceptions.get(article.lower(), set()):
                    replacement = "an" if article.lower() == "a" else "a"
                    _add(out, idx, "grammar_vocab", article + " " + following,
                         replacement + " " + following, "Low",
                         "Possible article mismatch based on the following word's initial sound; verify pronunciation and context.")

    # 5b. Conservative offline grammar constructions. These are reusable
    # grammatical patterns, not document-specific replacement strings.
    grammar_rules = [
        (r"\btheir\s+(is|are|was|were)\b", "there", "Possessive 'their' cannot serve as the existential subject here; 'there' is likely intended."),
        (r"\bthere\s+(is|was)\s+(many|several|numerous|few|multiple|these|those)\b", "are", "Possible subject–verb disagreement: a plural subject normally takes 'are/were'."),
        (r"\bthere\s+(are|were)\s+(a|an|one|each|every)\b", "is", "Possible subject–verb disagreement: a singular subject normally takes 'is/was'."),
        (r"\b(?:is|are|was|were|have|has)\s+to\s+(many|much|few|little)\b", "too", "Possible confusion between the preposition 'to' and the adverb 'too' before a quantity word."),
        (r"\b(he|she|it)\s+(are|were|have|do)\b", None, "Possible subject–verb disagreement with a singular subject pronoun."),
        (r"\b(they|we|you)\s+(is|was|has|does)\b", None, "Possible subject–verb disagreement with a plural/second-person subject pronoun."),
        (r"\b(each|every|everyone|everybody|someone|somebody|nobody|anyone)\s+(are|were|have)\b", None, "Indefinite singular subjects normally take singular verbs."),
    ]
    for idx, text in texts:
        for pattern, replacement, explanation in grammar_rules:
            for m in re.finditer(pattern, text, re.I):
                original = m.group(0)
                if replacement == "there":
                    suggestion = re.sub(r"^their", "there", original, flags=re.I)
                elif replacement == "too":
                    suggestion = re.sub(r"\bto\b", "too", original, count=1, flags=re.I)
                elif replacement in {"are", "is"}:
                    suggestion = re.sub(r"\b(?:is|are|was|were)\b", replacement, original, count=1, flags=re.I)
                else:
                    suggestion = None
                _add(out, idx, "grammar_vocab", original, suggestion, "Medium", explanation)

    # Singular demonstrative/definite noun phrases followed by common base-form
    # verbs are a frequent agreement defect. Only emit a low-confidence suggestion
    # when the head noun is morphologically singular and the verb has a clear form.
    regular_third_person = {
        "lose": "loses", "use": "uses", "require": "requires", "cause": "causes",
        "show": "shows", "indicate": "indicates", "remain": "remains", "fail": "fails",
        "operate": "operates", "produce": "produces", "drop": "drops", "increase": "increases",
        "decrease": "decreases", "change": "changes", "support": "supports", "contain": "contains",
        "provide": "provides", "affect": "affects", "occur": "occurs", "appear": "appears",
        "include": "includes", "result": "results", "lead": "leads", "cause": "causes",
    }
    subject_verb = re.compile(
        r"\b(the|this|that)\s+((?:[A-Za-z][A-Za-z-]*\s+){0,2})([A-Za-z][A-Za-z-]*)\s+"
        r"(" + "|".join(map(re.escape, regular_third_person)) + r")\b", re.I)
    for idx, text in texts:
        for m in subject_verb.finditer(text):
            head = m.group(3).casefold()
            verb = m.group(4).casefold()
            if head.endswith("s") and not head.endswith(("ss", "us", "is")):
                continue
            corrected = regular_third_person[verb]
            if m.group(4)[0].isupper():
                corrected = corrected.capitalize()
            suggestion = m.group(0)[:-len(m.group(4))] + corrected
            _add(out, idx, "grammar_vocab", m.group(0), suggestion, "Low",
                 "Possible subject–verb agreement issue: a singular noun phrase appears with a base-form verb. Verify the grammatical subject and intended tense.")

    # 6. Unit spacing and number formatting. No physical validity assumptions here.
    for idx, text in texts:
        for m in re.finditer(rf"(?<![A-Za-z])({_NUM})({_UNIT})\b", text):
            _add(out, idx, "unit_param", m.group(0), m.group(1) + " " + m.group(2), "Medium",
                 "Insert a separating space between the numeric value and its unit where the selected style requires SI-style spacing.")

    # 7. Acronym/term casing consistency (only flag when multiple case variants recur).
    variants = defaultdict(lambda: defaultdict(list))
    for idx, text in texts:
        for m in re.finditer(r"\b[A-Za-z]{2,8}\b", text):
            token = m.group(0)
            variants[token.casefold()][token].append((idx, token))
    for normalized, forms in variants.items():
        if len(forms) > 1 and sum(len(v) for v in forms.values()) >= 3:
            preferred = max(forms.items(), key=lambda item: sum(1 for _ in item[1]))[0]
            for form, occurrences in forms.items():
                if form != preferred and form.isupper() != preferred.isupper():
                    idx, original = occurrences[0]
                    _add(out, idx, "consistency", original, preferred, "Low",
                         f"The same term appears with inconsistent capitalization; most frequent form is '{preferred}'.")

    # 8. Structural numbering: detect jumps in same-level numbered headings.
    section_re = re.compile(r"^\s*(\d+(?:\.\d+)*)(?:\.?\s+|\s+)([A-Z][^.!?]{2,100})$")
    previous_by_parent = {}
    for idx, text in texts:
        candidate = text.strip().splitlines()[0] if text.strip() else ""
        m = section_re.match(candidate)
        if not m:
            continue
        number = m.group(1)
        parts = number.split(".")
        parent = tuple(parts[:-1])
        try:
            current = int(parts[-1])
        except ValueError:
            continue
        previous = previous_by_parent.get(parent)
        if previous is not None and current > previous + 1:
            expected = ".".join(parts[:-1] + [str(previous + 1)])
            _add(out, idx, "hierarchy", number, expected, "Medium",
                 f"Numbered headings at the same hierarchy level jump from {previous} to {current}; verify whether section {expected} is missing.")
        previous_by_parent[parent] = current

    # 9. Whitespace from raw source is preserved by parsers where the format exposes it.
    for idx, block in enumerate(blocks):
        raw = getattr(block, "meta", {}).get("raw_text")
        if isinstance(raw, str):
            for line_no, line in enumerate(raw.splitlines() or [raw], start=1):
                if line.endswith((" ", "\t")):
                    _add(out, idx, "formatting", line[-1], "", "Low",
                         f"Trailing whitespace detected on source line {line_no}.")
                    break

    # Stable de-duplication: same block/category/original/reason should appear once.
    unique = []
    seen = set()
    for item in out:
        key = (item["block_idx"], item["category"], item["original"], item["reason"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique
