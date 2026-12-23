from pathlib import Path

from models import DocBlock, DetectedError, DocumentSession


def test_reviewed_preview_updates_without_mutating_original():
    source = Path("source.txt")
    blocks = [DocBlock("B1", "Story L1", "Sensor TI102 was adequate. The the value was recorded.")]
    session = DocumentSession(source, blocks)
    session.errors = [
        DetectedError("E001", 0, "Story L1", "standards", "TI102", "TI-102", "High", "Missing hyphen"),
        DetectedError("E002", 0, "Story L1", "grammar", "adequate", "sufficient", "Medium", "Style suggestion"),
        DetectedError("E003", 0, "Story L1", "grammar", "The the", "The", "High", "Repeated word"),
    ]

    original_before = session.blocks[0].text
    session.confirm_probable("E001")
    session.apply_manual("E002", "sufficient")
    session.confirm_probable("E003")

    assert session.rendered_blocks()[0] == "Sensor TI-102 was sufficient. The value was recorded."
    assert session.blocks[0].text == original_before


def test_ignored_issue_stays_original_in_live_preview():
    session = DocumentSession(
        Path("source.txt"),
        [DocBlock("B1", "Story L1", "The result is adequate.")]
    )
    session.errors = [
        DetectedError("E001", 0, "Story L1", "grammar", "adequate", "sufficient", "Medium", "Style")
    ]
    session.ignore_error("E001")
    assert session.rendered_blocks()[0] == "The result is adequate."
