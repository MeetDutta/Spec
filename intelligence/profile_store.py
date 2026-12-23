"""Versioned Template Profile Store & Editable Profile Preview Workflow.

Safeguards:
- Approved profile versions are immutable; updates ALWAYS create a new version.
- Editing a profile preview NEVER silently activates it.
- Explicit approve()/reject() transitions record approver identity & change history.
- Version comparison identifies added, removed, and changed characteristics.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from intelligence.document_model import ComplianceClass

VALID_CLASSIFICATIONS = {c.value for c in ComplianceClass}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip()).strip("_").lower() or "profile"


class EditableProfilePreview:
    """In-memory editable staging object before saving a new draft profile version."""

    def __init__(self, base_profile: Dict[str, Any]):
        self.working: Dict[str, Any] = copy.deepcopy(base_profile)
        self.edits: List[Dict[str, Any]] = []

    def _find_char(self, key: str) -> Dict[str, Any]:
        for ch in self.working.get("characteristics", []):
            if ch.get("key") == key:
                return ch
        raise KeyError(f"Characteristic '{key}' not found in profile preview.")

    def inspect_characteristics(self) -> List[Dict[str, Any]]:
        return copy.deepcopy(self.working.get("characteristics", []))

    def edit_value(self, key: str, new_value: Any, editor: str, reason: str = "") -> None:
        ch = self._find_char(key)
        old_val = ch.get("proposed_value")
        ch["proposed_value"] = new_value
        ch["rationale"] = f"Edited by {editor}: {reason}".strip()
        self.edits.append({"action": "edit_value", "key": key, "old": old_val, "new": new_value, "editor": editor, "reason": reason, "timestamp": _utc_now()})

    def set_classification(self, key: str, classification: str, editor: str, reason: str = "") -> None:
        cls = classification.upper().strip()
        if cls not in VALID_CLASSIFICATIONS:
            raise ValueError(f"Invalid classification '{classification}'. Must be one of {sorted(VALID_CLASSIFICATIONS)}.")
        ch = self._find_char(key)
        old_cls = ch.get("classification")
        ch["classification"] = cls
        ch["rationale"] = f"Reclassified {old_cls} -> {cls} by {editor}: {reason}".strip()
        self.edits.append({"action": "reclassify", "key": key, "old": old_cls, "new": cls, "editor": editor, "reason": reason, "timestamp": _utc_now()})

    def set_accepted(self, key: str, accepted: bool, editor: str, reason: str = "") -> None:
        ch = self._find_char(key)
        ch["accepted"] = bool(accepted)
        self.edits.append({"action": "accept" if accepted else "reject_rule", "key": key, "editor": editor, "reason": reason, "timestamp": _utc_now()})

    def to_draft_dict(self) -> Dict[str, Any]:
        out = copy.deepcopy(self.working)
        out["approval_status"] = "DRAFT"
        out["updated_at"] = _utc_now()
        # Synchronize structure required/optional headings & columns from accepted characteristics
        req_h, opt_h, req_c, opt_c = [], [], [], []
        for ch in out.get("characteristics", []):
            if not ch.get("accepted", True):
                continue
            key = str(ch.get("key", ""))
            val = ch.get("proposed_value")
            if key.startswith("section:"):
                (req_h if ch.get("classification") == ComplianceClass.MANDATORY.value else opt_h).append(val)
            elif key.startswith("column:"):
                (req_c if ch.get("classification") == ComplianceClass.MANDATORY.value else opt_c).append(val)
        st = out.setdefault("structure", {})
        st["required_headings"] = req_h
        st["optional_headings"] = opt_h
        st["required_columns"] = req_c
        st["optional_columns"] = opt_c
        out.setdefault("pending_edits", []).extend(self.edits)
        return out


def compare_profile_versions(profile_a: Dict[str, Any], profile_b: Dict[str, Any]) -> Dict[str, Any]:
    """Compare two profile versions and report added, removed, and modified rules."""
    map_a = {c["key"]: c for c in profile_a.get("characteristics", [])}
    map_b = {c["key"]: c for c in profile_b.get("characteristics", [])}

    added = [map_b[k] for k in sorted(set(map_b) - set(map_a))]
    removed = [map_a[k] for k in sorted(set(map_a) - set(map_b))]
    changed = []
    for k in sorted(set(map_a) & set(map_b)):
        ca, cb = map_a[k], map_b[k]
        diffs = {}
        for field in ("proposed_value", "classification", "accepted"):
            if ca.get(field) != cb.get(field):
                diffs[field] = {"from": ca.get(field), "to": cb.get(field)}
        if diffs:
            changed.append({"key": k, "diffs": diffs})

    return {
        "profile_id": profile_a.get("profile_id"),
        "version_a": profile_a.get("version"),
        "version_b": profile_b.get("version"),
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged_count": len(set(map_a) & set(map_b)) - len(changed),
    }


class VersionedProfileStore:
    """File-backed immutable versioned profile store under rules/profiles/ (or temp dir)."""

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _version_path(self, profile_id: str, version: int) -> Path:
        return self.base_dir / f"{_slug(profile_id)}_v{int(version)}.json"

    def list_versions(self, profile_id: str) -> List[int]:
        prefix = f"{_slug(profile_id)}_v"
        versions = []
        for p in self.base_dir.glob(f"{prefix}*.json"):
            m = re.fullmatch(re.escape(prefix) + r"(\d+)\.json", p.name)
            if m:
                versions.append(int(m.group(1)))
        return sorted(versions)

    def save_new_version(self, profile_data: Dict[str, Any], author: str, note: str = "") -> Dict[str, Any]:
        """Save a new immutable version (never overwrites an existing approved version)."""
        pid = str(profile_data["profile_id"])
        existing = self.list_versions(pid)
        next_ver = (max(existing) + 1) if existing else 1
        data = copy.deepcopy(profile_data)
        data["version"] = next_ver
        data["approval_status"] = "DRAFT"
        data["updated_at"] = _utc_now()
        history = data.setdefault("change_history", [])
        history.append({
            "version": next_ver,
            "timestamp": _utc_now(),
            "action": "saved_draft_version",
            "author": author,
            "note": note,
        })
        path = self._version_path(pid, next_ver)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return data

    def load_version(self, profile_id: str, version: int) -> Dict[str, Any]:
        path = self._version_path(profile_id, version)
        if not path.is_file():
            raise FileNotFoundError(f"Profile '{profile_id}' version {version} not found.")
        return json.loads(path.read_text(encoding="utf-8"))

    def load_latest_approved(self, profile_id: str) -> Optional[Dict[str, Any]]:
        for ver in reversed(self.list_versions(profile_id)):
            prof = self.load_version(profile_id, ver)
            if prof.get("approval_status") == "APPROVED":
                return prof
        return None

    def approve_version(self, profile_id: str, version: int, approver: str, note: str = "") -> Dict[str, Any]:
        """Approve a DRAFT profile version (cannot re-mutate an already APPROVED version)."""
        if not (approver or "").strip():
            raise ValueError("Approver identity is required.")
        data = self.load_version(profile_id, version)
        if data.get("approval_status") == "APPROVED":
            raise ValueError(f"Profile '{profile_id}' v{version} is already APPROVED and immutable.")
        data["approval_status"] = "APPROVED"
        data["approved_by"] = approver
        data["approved_at"] = _utc_now()
        data["updated_at"] = _utc_now()
        data.setdefault("change_history", []).append({
            "version": version,
            "timestamp": _utc_now(),
            "action": "approved",
            "approver": approver,
            "note": note,
        })
        self._version_path(profile_id, version).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return data

    def reject_version(self, profile_id: str, version: int, reviewer: str, reason: str = "") -> Dict[str, Any]:
        data = self.load_version(profile_id, version)
        if data.get("approval_status") == "APPROVED":
            raise ValueError(f"Profile '{profile_id}' v{version} is already APPROVED; create a new version instead.")
        data["approval_status"] = "REJECTED"
        data["rejected_by"] = reviewer
        data["rejected_at"] = _utc_now()
        data["updated_at"] = _utc_now()
        data.setdefault("change_history", []).append({
            "version": version,
            "timestamp": _utc_now(),
            "action": "rejected",
            "reviewer": reviewer,
            "reason": reason,
        })
        self._version_path(profile_id, version).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return data

    def promote_profile_version(
        self,
        profile_id: str,
        version: int,
        approver: str,
        approver_role: str,
        note: str = "",
        allow_single_sample_mandatory: bool = False,
    ) -> Dict[str, Any]:
        """Promote a DRAFT version to APPROVED strictly by an administrator."""
        if (approver_role or "").strip().lower() != "admin":
            raise PermissionError("Administrator role is required to promote a template profile.")
        data = self.load_version(profile_id, version)
        if not allow_single_sample_mandatory:
            single_mandatory = [
                ch.get("key")
                for ch in data.get("characteristics", [])
                if ch.get("accepted", True)
                and ch.get("classification") == ComplianceClass.MANDATORY.value
                and int(ch.get("support_count", 0)) < 2
            ]
            if single_mandatory:
                raise ValueError(
                    f"Cannot promote single-sample characteristic(s) to MANDATORY without explicit override: "
                    f"{', '.join(str(k) for k in single_mandatory)}"
                )
        return self.approve_version(profile_id, version, approver=approver, note=note or "admin_promoted")
