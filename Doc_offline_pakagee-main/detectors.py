import json
import re
from collections import Counter
from typing import List
from models import DocBlock, DetectedError

TECH_TYPOS = {
    "teh": "the",
    "recieve": "receive",
    "occured": "occurred",
    "seperate": "separate",
    "algoritm": "algorithm",
    "algoritms": "algorithms",
    "paramter": "parameter",
    "paramters": "parameters",
    "caliberation": "calibration",
    "acuracy": "accuracy",
    "thresold": "threshold",
    "resposne": "response",
    "significiant": "significant",
    "celcius": "Celsius",
    "systeme": "system",
    "temprature": "temperature",
}


def run_detection(blocks: List[DocBlock]) -> List[DetectedError]:
    errors: List[DetectedError] = []
    n = 1

    num_lengths = [
        len(m.group(1))
        for b in blocks
        for m in re.finditer(r"\b(\d+)(?:\.\d+)?\b", b.text)
    ]
    common_len = Counter(num_lengths).most_common(1)[0][0] if num_lengths else None

    for idx, block in enumerate(blocks):
        txt = block.text

        # 1. Grammar: repeated consecutive words
        for m in re.finditer(r"\b([A-Za-z]+)\s+\1\b", txt, flags=re.IGNORECASE):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="grammar",
                original=m.group(0),
                probable=m.group(1),
                confidence="High",
                reason="Repeated consecutive word.",
            ))
            n += 1

        # 2. Grammar: repeated punctuation marks (e.g., "..", ",,", "!!")
        for m in re.finditer(r"([.,!?;:])\1+", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="grammar",
                original=m.group(0),
                probable=m.group(1),
                confidence="High",
                reason="Repeated punctuation mark.",
            ))
            n += 1

        # 3. Grammar: missing space after comma
        for m in re.finditer(r",([^\s\d])", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="grammar",
                original=m.group(0),
                probable=f", {m.group(1)}",
                confidence="High",
                reason="Missing space after comma.",
            ))
            n += 1

        # 4. Grammar: missing space after sentence-ending period before uppercase letter
        for m in re.finditer(r"\.([A-Z])", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="grammar",
                original=m.group(0),
                probable=f". {m.group(1)}",
                confidence="High",
                reason="Missing space after period before new sentence/token.",
            ))
            n += 1

        # 5. Grammar: lowercase word immediately after period + space
        for m in re.finditer(r"\.\s+([a-z]{2,})\b", txt):
            word = m.group(1)
            cap_word = word[0].upper() + word[1:]
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="grammar",
                original=word,
                probable=cap_word,
                confidence="Medium",
                reason="Lowercase word after period; confirm if a new sentence starts.",
            ))
            n += 1

        # 6. Formatting: space before comma or period
        for m in re.finditer(r"\s+([,.])", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="formatting",
                original=m.group(0),
                probable=m.group(1),
                confidence="High",
                reason="Unwanted space before punctuation.",
            ))
            n += 1

        # 7. Formatting: multiple spaces inside text
        for m in re.finditer(r"(?<!^)[ ]{2,}", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="formatting",
                original=m.group(0),
                probable=" ",
                confidence="High",
                reason="Multiple consecutive spaces; normalize to single space.",
            ))
            n += 1

        # 8. Formatting: leading or trailing whitespace
        if txt != txt.strip():
            trimmed = txt.strip()
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="formatting",
                original=txt,
                probable=trimmed,
                confidence="High",
                reason="Leading or trailing whitespace detected.",
            ))
            n += 1

        # 9. Formatting: missing space between number and unit
        for m in re.finditer(r"\b(\d+(?:\.\d+)?)(°C|°F|K|mm|cm|m|kg|g|ml|L|bar|Pa|kPa|MPa|ms|s|Hz|kHz|MHz|GHz)\b", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="formatting",
                original=m.group(0),
                probable=f"{m.group(1)} {m.group(2)}",
                confidence="Medium",
                reason="Missing space between numeric value and unit.",
            ))
            n += 1

        # 10. Formatting: missing space before opening parenthesis
        for m in re.finditer(r"([A-Za-z0-9])\(", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="formatting",
                original=m.group(0),
                probable=f"{m.group(1)} (",
                confidence="Medium",
                reason="Missing space before opening parenthesis.",
            ))
            n += 1

        # 11. Formatting: unmatched parentheses/brackets check
        for open_ch, close_ch, pair_name in [("(", ")", "parentheses"), ("[", "]", "square brackets"), ("{", "}", "curly braces")]:
            if txt.count(open_ch) != txt.count(close_ch):
                errors.append(DetectedError(
                    error_id=f"E{n:03d}",
                    block_idx=idx,
                    location=block.location,
                    err_type="formatting",
                    original=open_ch if txt.count(open_ch) > txt.count(close_ch) else close_ch,
                    probable=None,
                    confidence="High",
                    reason=f"Unmatched {pair_name} count in block ({txt.count(open_ch)} open vs {txt.count(close_ch)} close).",
                ))
                n += 1

        # 12. Technical spelling & probable corrections
        for m in re.finditer(r"\b([A-Za-z]+)\b", txt):
            word = m.group(1)
            low = word.lower()
            if low in TECH_TYPOS:
                fix = TECH_TYPOS[low]
                if word.istitle() and fix.islower():
                    fix = fix.capitalize()
                errors.append(DetectedError(
                    error_id=f"E{n:03d}",
                    block_idx=idx,
                    location=block.location,
                    err_type="probable_value",
                    original=word,
                    probable=fix,
                    confidence="High",
                    reason=f"Likely spelling/terminology typo; confirm '{fix}'.",
                ))
                n += 1

        # 13. Probable value: placeholder tokens
        for m in re.finditer(r"\b(TBD|tbd|N/A|n/a|\?\?\?)\b", txt):
            errors.append(DetectedError(
                error_id=f"E{n:03d}",
                block_idx=idx,
                location=block.location,
                err_type="probable_value",
                original=m.group(0),
                probable=None,
                confidence="Medium",
                reason="Placeholder token found; enter verified value manually.",
            ))
            n += 1

        # 14. Probable value: extra trailing zero vs typical peer digit count
        if common_len and common_len >= 2:
            for m in re.finditer(r"\b(\d{3,})\b", txt):
                digits = m.group(1)
                if len(digits) == common_len + 1 and digits.endswith("0"):
                    cand = digits[:-1]
                    errors.append(DetectedError(
                        error_id=f"E{n:03d}",
                        block_idx=idx,
                        location=block.location,
                        err_type="probable_value",
                        original=digits,
                        probable=cand,
                        confidence="Medium",
                        reason=f"Extra trailing zero vs typical {common_len}-digit entries; confirm if {cand} is intended.",
                    ))
                    n += 1

        # 15. JSON syntax check if block is JSON
        if block.meta.get("kind") == "json":
            try:
                json.loads(txt)
            except Exception as exc:
                errors.append(DetectedError(
                    error_id=f"E{n:03d}",
                    block_idx=idx,
                    location=block.location,
                    err_type="formatting",
                    original=txt[:40],
                    probable=None,
                    confidence="High",
                    reason=f"JSON parse issue: {exc}",
                ))
                n += 1

    return errors
