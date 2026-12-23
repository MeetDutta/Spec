"""CSPRNG signing key store with key rotation (stdlib only, no hardcoded secrets)."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class SigningKeyManager:
    """Manages versioned HMAC signing keys stored outside source control.

    Supports rotation while keeping retired keys readable for verifying
    existing cookies until they expire or are explicitly retired.
    """

    def __init__(
        self,
        keys_path: Path,
        env_secret: Optional[str] = None,
        max_retained_keys: int = 5,
    ):
        self.keys_path = Path(keys_path).resolve()
        self._env_secret = env_secret.strip() if env_secret and env_secret.strip() else None
        self.max_retained_keys = max(1, int(max_retained_keys))
        self._lock = threading.Lock()
        self._ensure_loaded()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _derive_key_bytes(secret_text: str) -> bytes:
        return hashlib.sha256(secret_text.encode("utf-8")).digest()

    def _read_store(self) -> dict:
        if not self.keys_path.exists():
            return {"active_kid": "", "keys": []}
        data = json.loads(self.keys_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            raise ValueError("Invalid signing key store format.")
        return data

    def _write_store_atomic(self, payload: dict) -> None:
        self.keys_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.keys_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.keys_path)
        try:
            os.chmod(self.keys_path, 0o600)
        except OSError:
            pass

    def _ensure_loaded(self) -> None:
        with self._lock:
            if self._env_secret:
                return
            store = self._read_store()
            if not store.get("active_kid") or not store.get("keys"):
                kid = "k_" + secrets.token_hex(6)
                secret_val = secrets.token_urlsafe(48)
                store = {
                    "active_kid": kid,
                    "keys": [{"kid": kid, "secret": secret_val, "created_at": self._now_iso(), "status": "active"}],
                }
                self._write_store_atomic(store)

    def active_key(self) -> Tuple[str, bytes]:
        """Return (kid, key_bytes) for signing new session cookies."""
        if self._env_secret:
            return "env", self._derive_key_bytes(self._env_secret)
        with self._lock:
            store = self._read_store()
            active_kid = store.get("active_kid", "")
            for entry in store.get("keys", []):
                if entry.get("kid") == active_kid and entry.get("secret"):
                    return active_kid, self._derive_key_bytes(entry["secret"])
            raise RuntimeError("No active signing key available.")

    def get_key(self, kid: str) -> Optional[bytes]:
        """Return key bytes for verification by key ID (supports rotated keys)."""
        if self._env_secret:
            if kid == "env":
                return self._derive_key_bytes(self._env_secret)
            return None
        with self._lock:
            store = self._read_store()
            for entry in store.get("keys", []):
                if entry.get("kid") == kid and entry.get("secret"):
                    return self._derive_key_bytes(entry["secret"])
            return None

    def rotate_key(self, drop_previous: bool = False) -> Dict[str, object]:
        """Rotate signing key. Keeps retired keys unless drop_previous=True."""
        if self._env_secret:
            raise RuntimeError("Cannot rotate env-supplied SPECGUARD_SECRET; update the environment variable instead.")
        with self._lock:
            store = self._read_store()
            new_kid = "k_" + secrets.token_hex(6)
            new_entry = {
                "kid": new_kid,
                "secret": secrets.token_urlsafe(48),
                "created_at": self._now_iso(),
                "status": "active",
            }
            existing: List[dict] = []
            if not drop_previous:
                for entry in store.get("keys", []):
                    updated = dict(entry)
                    updated["status"] = "retired"
                    existing.append(updated)
            keys = [new_entry] + existing[: self.max_retained_keys - 1]
            new_store = {"active_kid": new_kid, "keys": keys}
            self._write_store_atomic(new_store)
            return {
                "active_kid": new_kid,
                "retained_key_ids": [k["kid"] for k in keys],
                "dropped_previous": bool(drop_previous),
            }

    def public_status(self) -> Dict[str, object]:
        """Return non-secret key metadata suitable for health checks and admin UI."""
        if self._env_secret:
            return {"source": "env", "active_kid": "env", "total_keys": 1, "key_ids": ["env"]}
        with self._lock:
            store = self._read_store()
            return {
                "source": "file",
                "active_kid": store.get("active_kid", ""),
                "total_keys": len(store.get("keys", [])),
                "key_ids": [
                    {"kid": k.get("kid"), "status": k.get("status"), "created_at": k.get("created_at")}
                    for k in store.get("keys", [])
                ],
            }
