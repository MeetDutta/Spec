from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class DocBlock:
    block_id: str
    location: str
    text: str
    meta: dict = field(default_factory=dict)


@dataclass
class DetectedError:
    error_id: str
    block_idx: int
    location: str
    err_type: str
    original: str
    probable: Optional[str]
    confidence: str
    reason: str
    decision: str = "pending"
    final_text: Optional[str] = None


class DocumentSession:
    def __init__(self, source_path: Path, blocks: List[DocBlock]):
        self.source_path = source_path
        self.blocks = blocks
        self.errors: List[DetectedError] = []

    def confirm_probable(self, error_id: str) -> None:
        err = self._find(error_id)
        if err and err.probable is not None:
            err.final_text = err.probable
            err.decision = "confirmed"

    def apply_manual(self, error_id: str, custom_val: str) -> None:
        err = self._find(error_id)
        if err:
            err.final_text = custom_val
            err.decision = "manual"

    def ignore_error(self, error_id: str) -> None:
        err = self._find(error_id)
        if err:
            err.final_text = err.original
            err.decision = "ignored"

    def rendered_blocks(self) -> List[str]:
        texts = [b.text for b in self.blocks]
        for err in self.errors:
            if err.decision in ("confirmed", "manual") and err.final_text is not None:
                i = err.block_idx
                if err.original in texts[i]:
                    texts[i] = texts[i].replace(err.original, err.final_text, 1)
        return texts

    def _find(self, error_id: str) -> Optional[DetectedError]:
        return next((e for e in self.errors if e.error_id == error_id), None)
