"""PBKDF2-HMAC-SHA256 password hashing and policy checks (stdlib only)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Tuple

DEFAULT_ITERATIONS = 310_000
MIN_PASSWORD_LENGTH = 12


def validate_password_strength(password: str, min_length: int = MIN_PASSWORD_LENGTH) -> Tuple[bool, str]:
    if not isinstance(password, str) or len(password) < min_length:
        return False, f"Password must be at least {min_length} characters long."
    if password.strip() != password or not password.strip():
        return False, "Password must not be blank or start/end with whitespace."
    has_lower = any(c.islower() for c in password)
    has_upper = any(c.isupper() for c in password)
    has_digit = any(c.isdigit() for c in password)
    has_symbol = any(not c.isalnum() for c in password)
    classes = sum((has_lower, has_upper, has_digit, has_symbol))
    if classes < 3:
        return False, "Password must contain at least 3 of: lowercase, uppercase, digits, symbols."
    return True, "ok"


def hash_password(password: str, iterations: int = DEFAULT_ITERATIONS, salt: bytes | None = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with an explicit work factor."""
    if not password:
        raise ValueError("Password cannot be empty.")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))
    return f"pbkdf2_sha256${int(iterations)}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password in constant time against a stored PBKDF2 hash."""
    if not password or not stored_hash:
        return False
    try:
        parts = stored_hash.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        iterations = int(parts[1])
        if iterations < 10_000:
            return False
        salt = bytes.fromhex(parts[2])
        expected_hex = parts[3]
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()
        return hmac.compare_digest(candidate, expected_hex)
    except (ValueError, TypeError):
        return False
