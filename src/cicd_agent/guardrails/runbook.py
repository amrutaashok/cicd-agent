"""Loads and validates the runbook.yaml configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from cicd_agent.models import ApprovalMode, Precondition, RiskLevel, RunbookAction


class RunbookLoader:
    def __init__(self, path: Path | str = "runbook.yaml") -> None:
        self._path = Path(path)
        self._actions: dict[str, RunbookAction] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            raise FileNotFoundError(f"Runbook not found at '{self._path}'")

        with open(self._path) as f:
            data = yaml.safe_load(f)

        # Validate before loading
        from cicd_agent.guardrails.runbook_validator import validate_runbook
        errors = validate_runbook(data)
        if errors:
            raise ValueError(
                f"Runbook at '{self._path}' has {len(errors)} error(s):\n"
                + "\n".join(f"  - {e}" for e in errors)
            )

        for entry in data.get("actions", []):
            action = RunbookAction(
                id=entry["id"],
                description=entry["description"],
                applies_to=entry["applies_to"],
                risk_level=RiskLevel(entry["risk_level"]),
                approval_mode=ApprovalMode(entry["approval_mode"]),
                max_attempts=entry["max_attempts"],
                preconditions=[Precondition(**p) for p in entry.get("preconditions", [])],
                parameters=entry.get("parameters", {}),
                follow_up=entry.get("follow_up", []),
                kind=entry.get("kind", "remediate"),
            )
            self._actions[action.id] = action

    def get(self, action_id: str) -> RunbookAction | None:
        return self._actions.get(action_id)

    def get_actions_for_failure_type(self, failure_type: str) -> list[RunbookAction]:
        return [a for a in self._actions.values() if failure_type in a.applies_to]

    @property
    def all_action_ids(self) -> list[str]:
        return list(self._actions.keys())
