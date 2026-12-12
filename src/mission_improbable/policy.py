"""Workspace containment, read-only default, and digest-bound ActionIntent policy."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class PolicyError(RuntimeError):
    """Raised when a workspace, containment, or approval policy is violated."""


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@dataclass(frozen=True)
class ActionIntent:
    """Digest-bound operator approval for a mutating mission action."""

    intent_id: str
    action: str
    target_path: str
    plan_digest: str
    parameters: dict[str, Any] = field(default_factory=dict)
    issued_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    approved_by: str = "operator"
    digest: str = ""

    def compute_digest(self) -> str:
        payload = {
            "action": self.action,
            "target_path": self.target_path,
            "plan_digest": self.plan_digest,
            "parameters": self.parameters,
        }
        return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()

    def verify(self, expected_plan_digest: str) -> bool:
        if not self.digest:
            return False
        if self.plan_digest != expected_plan_digest:
            return False
        return self.digest == self.compute_digest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "action": self.action,
            "target_path": self.target_path,
            "plan_digest": self.plan_digest,
            "parameters": self.parameters,
            "issued_at": self.issued_at,
            "approved_by": self.approved_by,
            "digest": self.digest,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ActionIntent":
        return cls(
            intent_id=str(data["intent_id"]),
            action=str(data["action"]),
            target_path=str(data["target_path"]),
            plan_digest=str(data["plan_digest"]),
            parameters=dict(data.get("parameters", {})),
            issued_at=str(data.get("issued_at", "")),
            approved_by=str(data.get("approved_by", "operator")),
            digest=str(data.get("digest", "")),
        )


@dataclass
class WorkspacePolicy:
    """Enforces read-only defaults and strict path containment within workspace root."""

    root_dir: Path
    read_only: bool = True
    allow_shell_exec: bool = False
    max_budget: float = 200.0
    max_makespan: float = 240.0

    def __post_init__(self) -> None:
        self.root_dir = self.root_dir.resolve()

    def resolve_contained(self, path_str: str) -> Path:
        """Resolve a path and verify it stays strictly inside root_dir."""
        candidate = Path(path_str)
        if not candidate.is_absolute():
            resolved = (self.root_dir / candidate).resolve()
        else:
            resolved = candidate.resolve()
        try:
            resolved.relative_to(self.root_dir)
        except ValueError as exc:
            raise PolicyError(
                f"Path containment violation: '{path_str}' resolves to '{resolved}', "
                f"outside workspace root '{self.root_dir}'."
            ) from exc
        return resolved


class ApprovalGate:
    """Gates mutating actions behind dry-run or a verified digest-bound ActionIntent."""

    @staticmethod
    def create_intent(
        action: str,
        target_path: str,
        plan_digest: str,
        parameters: dict[str, Any] | None = None,
        approved_by: str = "operator",
    ) -> ActionIntent:
        params = dict(parameters or {})
        draft = ActionIntent(
            intent_id="",
            action=action,
            target_path=target_path,
            plan_digest=plan_digest,
            parameters=params,
            approved_by=approved_by,
        )
        digest = draft.compute_digest()
        return ActionIntent(
            intent_id=f"intent-{digest[:12]}",
            action=action,
            target_path=target_path,
            plan_digest=plan_digest,
            parameters=params,
            issued_at=draft.issued_at,
            approved_by=approved_by,
            digest=digest,
        )

    @staticmethod
    def authorize(
        intent: ActionIntent | None,
        expected_plan_digest: str,
        mutating: bool = True,
        dry_run: bool = False,
        read_only: bool = True,
    ) -> tuple[bool, str]:
        if not mutating or dry_run:
            return True, "Authorized in read-only / dry-run simulation mode."
        if read_only and intent is None:
            return (
                False,
                "Blocked by read-only default: pass --dry-run to simulate or supply a "
                "digest-bound ActionIntent via 'mission approve' / '--approve'.",
            )
        if intent is None:
            return False, "Missing ActionIntent for mutating execution."
        if not intent.verify(expected_plan_digest):
            return (
                False,
                f"ActionIntent '{intent.intent_id}' failed digest verification against "
                f"active plan digest '{expected_plan_digest[:12]}...'.",
            )
        return True, f"Authorized by ActionIntent '{intent.intent_id}' ({intent.approved_by})."
