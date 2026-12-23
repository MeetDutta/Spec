"""Structured logging with secret redaction for SpecGuard v2."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_SECRET_PATTERN = re.compile(
    r"(?i)\b(password|passwd|secret|cookie|set-cookie|csrf_token|session_id|authorization|key)\s*[:=]\s*([^\s,;\"']+)"
)


class SecretRedactionFilter(logging.Filter):
    """Redacts accidental secret-like key/value pairs from log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = _SECRET_PATTERN.sub(r"\1=[REDACTED]", msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


class StructuredFormatter(logging.Formatter):
    """Formats logs as single-line JSON for offline auditability."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(logs_dir: Optional[Path] = None, level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger("specguard_app")
    logger.setLevel(level)
    if logger.handlers:
        return logger

    redactor = SecretRedactionFilter()
    formatter = StructuredFormatter()

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(redactor)
    logger.addHandler(stream_handler)

    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(logs_dir / "specguard_v2.jsonl", encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redactor)
        logger.addHandler(file_handler)

    logger.propagate = False
    return logger
