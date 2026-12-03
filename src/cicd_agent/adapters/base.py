"""Abstract base class that every adapter must implement."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from cicd_agent.models import ConnectivityResult, FailureEvent, SystemName


class BaseAdapter(ABC):
    """
    Contract for a CI/CD system adapter.

    Each adapter is responsible for:
    - Checking connectivity to its system
    - Detecting current failures
    - Fetching read-only investigation data (logs, commits, history)
    - Executing remediation actions (re-run, rollback, clear task, etc.)
    - Validating that a fix worked
    """

    system: SystemName  # must be set by subclass

    @abstractmethod
    async def check_connectivity(self) -> ConnectivityResult:
        """Return whether the system is reachable and how long it took."""
        ...

    @abstractmethod
    async def detect_failures(self) -> list[FailureEvent]:
        """Return all current failures detected from this system."""
        ...

    @abstractmethod
    async def fetch_investigation_data(self, event: FailureEvent) -> dict[str, Any]:
        """
        Return read-only data to assist the AI model's investigation.

        The returned dict is passed directly to the model — secrets must be
        redacted and log content trimmed to AGENT_LOG_MAX_BYTES before returning.
        """
        ...

    @abstractmethod
    async def execute_action(
        self, action_id: str, params: dict[str, Any], dry_run: bool = True
    ) -> dict[str, Any]:
        """
        Execute a runbook action against this system.

        When dry_run=True, log what would happen but make no real changes.
        Returns a dict describing the outcome.
        """
        ...

    @abstractmethod
    async def validate_fix(self, event: FailureEvent) -> dict[str, Any]:
        """
        Poll the system to check whether the failure has been resolved.

        Returns a dict with at least {"healthy": bool, "state": str}.
        """
        ...
